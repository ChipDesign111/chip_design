"""Actual full-SoC RTL outputs. No reference feature extraction or FC here.

The simulator may be slower than acquisition. Keep one latest pending snapshot,
explicitly count skipped windows, and show source time/age. Each 128-sample
snapshot boots the same firmware and is ingested by the real simulated CPU.
"""
from collections import deque
import hashlib
import json
from pathlib import Path
import queue
import subprocess
import threading
import time

import numpy as np

from app_paths import HERE,ROOT,FROZEN,tool_assets
from integer_features import encode


class RtlProcess:
    def __init__(self,directory=None):
        self.directory=Path(directory or tool_assets()/'desktop_rtl')
        meta=json.loads((self.directory/'firmware.json').read_text())
        rtl=json.loads((self.directory/'rtl_manifest.json').read_text())
        self.meta=meta
        for filename,digest in [('soc_sensor.exe',rtl['executable_sha256']),('firmware.bin',meta['firmware_sha256'])]:
            if hashlib.sha256((self.directory/filename).read_bytes()).hexdigest()!=digest:
                raise ValueError('RTL asset SHA mismatch: '+filename)
        if meta['model_sha256']!=hashlib.sha256((HERE/'export6/weights_int8.npz').read_bytes()).hexdigest():
            raise ValueError('Firmware and model weights do not match')
        if not FROZEN:
            for name,digest in rtl['source_sha256'].items():
                if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=digest:
                    raise ValueError('RTL changed; rebuild simulator: '+name)
        addresses=[str(meta['symbols'][k]['address']) for k in
                   ('sensor_sample','feature_input','hidden_output','output_scores')]
        self.process=subprocess.Popen([str(self.directory/'soc_sensor.exe'),str(self.directory/'firmware.bin'),*addresses],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,
            encoding='utf-8',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        try:
            if self.receive().get('kind')!='booted':raise RuntimeError('RTL did not boot')
        except Exception:
            self.close();raise

    def receive(self):
        line=self.process.stdout.readline()
        if not line:raise RuntimeError('RTL process stopped')
        try:return json.loads(line)
        except ValueError:raise RuntimeError('RTL diagnostic: '+line[:500]) from None

    def reboot(self):
        self.process.stdin.write('B\n');self.process.stdin.flush()
        if self.receive().get('kind')!='booted':raise RuntimeError('RTL reboot failed')

    def step(self,raw):
        self.process.stdin.write('S '+' '.join(str(int(v)) for v in raw)+'\n')
        self.process.stdin.flush()
        result=self.receive()
        if result.get('kind')!='result':raise RuntimeError('Invalid RTL response')
        return result

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:self.process.kill()
        for stream in (self.process.stdin,self.process.stdout):
            try:stream.close()
            except (OSError,ValueError):pass


class RtlWindowEngine:
    """Nonblocking newest-window simulation; source acquisition stays responsive."""
    def __init__(self,calibration=None):
        self.calibration=calibration
        self.total=0;self.generation=0;self.skipped=0
        self.results=queue.Queue();self.lock=threading.Lock();self.wake=threading.Event()
        self.stop=threading.Event();self.pending=None;self.native=None
        self.raw=deque(maxlen=128);self.samples=0;self.last_time=None;self.prediction=None
        self.thread=threading.Thread(target=self._work,daemon=True);self.thread.start()

    def reset(self):
        with self.lock:
            self.generation+=1;self.pending=None
        self.raw.clear();self.samples=0;self.last_time=None;self.prediction=None

    def invalidate_results(self):
        """Withdraw stale output, retain real history until timestamp continuity is known."""
        with self.lock:
            self.generation+=1;self.pending=None
        self.prediction=None

    def push(self,axes,timestamp):
        try:
            timestamp=float(timestamp);raw=encode(axes)
            if not np.isfinite(timestamp) or raw.shape!=(6,):raise ValueError('Invalid six-axis sample')
            if self.last_time is not None and timestamp<=self.last_time:raise ValueError('Non-monotonic sample')
            if self.calibration is not None:raw=self.calibration.apply_q8(raw)
        except (ValueError,TypeError,OverflowError):self.reset();raise
        gap=self.last_time is not None and timestamp-self.last_time>.06
        if gap:self.reset()
        self.last_time=timestamp;self.raw.append(raw.copy());self.samples+=1;self.total+=1
        if len(self.raw)==128 and self.samples%16==0:
            job=dict(generation=self.generation,raw=np.asarray(self.raw),sample=self.samples,
                     source_time=timestamp,submitted=time.perf_counter())
            with self.lock:
                if self.pending is not None:self.skipped+=1
                self.pending=job
            self.wake.set()
        return dict(samples=self.samples,total=self.total,gap=gap,prediction=None,
                    model_axes=(raw.astype(float)/256).tolist())

    def _work(self):
        try:
            self.native=RtlProcess()
            while not self.stop.is_set():
                self.wake.wait(.1)
                with self.lock:
                    job=self.pending;self.pending=None;self.wake.clear()
                if job is None:continue
                started=time.perf_counter();self.native.reboot()
                result=None
                for raw in job['raw']:
                    if self.stop.is_set():return
                    result=self.native.step(raw)
                finished=time.perf_counter()
                if not result or not result['new_prediction']:raise RuntimeError('RTL window did not produce a prediction')
                if job['generation']!=self.generation:continue
                result.update(backend='soc-rtl',sample=job['sample'],rtl_sample=128,
                              source_time=job['source_time'],generation=job['generation'],
                              rtl_wall_ms=(finished-started)*1000,submitted=job['submitted'],
                              finished=finished,skipped_windows=self.skipped)
                self.results.put(result)
        except Exception as exc:
            if not self.stop.is_set():self.results.put(dict(error=str(exc)))
        finally:
            if self.native is not None:self.native.close()

    def close(self):
        self.stop.set();self.wake.set()
        if self.native is not None:self.native.close()
        self.thread.join(timeout=2)
