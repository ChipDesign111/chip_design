"""Authorized temporary Android sensor subscriber over USB; no installed APK/UI.

Only physical accelerometer (including gravity) and calibrated gyroscope data
are read. The device file/process are scoped to this reader and cleaned on exit.
"""
from collections import deque
import hashlib
import json
import math
from pathlib import Path
import queue
import shutil
import subprocess
import threading
import uuid

ROOT = Path(__file__).resolve().parents[2]
CLASS = 'org.chipdesign.sensor.SensorStream'
PERIOD_NS = 20_000_000


class SixAxisSampler:
    """Align two timestamped streams to 50 Hz; no missing axes or extrapolation.

Interpolation waits until both real streams bracket a timestamp. A source gap
over 60 ms discards the old window. Sensor timestamps, not USB arrival times,
define the time grid. Less than 44.4 Hz sustained source input is rejected.
"""
    def __init__(self):
        self.reset()

    def reset(self):
        self.buffers = {1:deque(),4:deque()}
        self.times = {1:deque(maxlen=32),4:deque(maxlen=32)}
        self.next_ns = None

    def push(self, event):
        kind, timestamp = event['type'], event['time_ns']
        values = event['values']
        if kind not in (1,4) or not isinstance(timestamp,int) or timestamp<0:
            raise ValueError('Invalid physical sensor type or timestamp')
        if len(values)!=3 or not all(isinstance(v,(int,float)) and math.isfinite(v) for v in values):
            raise ValueError('Expected three finite physical sensor values')
        history = self.times[kind]
        gap = False
        if history:
            delta = timestamp-history[-1]
            if delta<=0:
                self.reset()
                raise ValueError('Non-monotonic physical sensor timestamp')
            if delta>60_000_000:
                self.reset()
                gap = True
        self.times[kind].append(timestamp)
        history = self.times[kind]
        if len(history)>=16 and (history[-1]-history[0])/(len(history)-1)>22_500_000:
            self.reset()
            raise ValueError('Physical sensor source rate is below the supported rate')
        # Android acceleration is m/s^2, gyro already rad/s.
        scale = 1/9.80665 if kind==1 else 1.0
        self.buffers[kind].append((timestamp,[float(v)*scale for v in values]))
        other = self.buffers[4 if kind==1 else 1]
        if (len(self.buffers[kind])>16 and not other) or (other and timestamp-other[-1][0]>60_000_000):
            self.reset()
            raise ValueError('One of the two physical sensors stopped')
        a,g = self.buffers[1],self.buffers[4]
        if not a or not g:
            return gap,[]
        if self.next_ns is None:
            start = max(a[0][0],g[0][0])
            self.next_ns = ((start+PERIOD_NS-1)//PERIOD_NS)*PERIOD_NS
        output = []
        while a[-1][0]>=self.next_ns and g[-1][0]>=self.next_ns:
            axes = []
            for buf in (a,g):
                while len(buf)>1 and buf[1][0]<=self.next_ns:
                    buf.popleft()
                t0,v0 = buf[0]
                if t0>self.next_ns:
                    self.reset()
                    raise ValueError('Missing physical samples at the common time grid')
                if t0==self.next_ns:
                    axes.extend(v0)
                else:
                    if len(buf)<2:
                        return gap,output
                    t1,v1 = buf[1]
                    fraction = (self.next_ns-t0)/(t1-t0)
                    axes.extend(x+(y-x)*fraction for x,y in zip(v0,v1))
            output.append(dict(kind='sample',time_s=self.next_ns/1e9,axes=axes))
            self.next_ns += PERIOD_NS
        return gap,output


class PhoneReader:
    def __init__(self, adb=None, dex=None):
        default = ROOT/'tools/local/android/platform-tools/adb.exe'
        self.adb = str(adb or shutil.which('adb') or default)
        self.dex = Path(dex or ROOT/'tools/local/android/sensor-reader.zip').resolve()
        self.events = queue.Queue(maxsize=512)
        self.stop_event = threading.Event()
        self.process = None
        self.remote = '/data/local/tmp/chipdesign_sensor_'+uuid.uuid4().hex[:12]+'.zip'
        self.device = None
        self.pid = None
        self.thread = None
        self.raw_counts = {1:0,4:0}
        self.raw_times = {1:[],4:[]}

    def command(self,*args,timeout=10):
        prefix = [self.adb]+(['-s',self.device] if self.device else [])
        return subprocess.run([*prefix,*args],capture_output=True,text=True,encoding='utf-8',
                              errors='replace',timeout=timeout,check=True,
                              creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))

    def emit(self,event):
        if not self.stop_event.is_set():
            self.events.put(event,timeout=0.5)

    def start(self):
        self.thread = threading.Thread(target=self._read,daemon=True)
        self.thread.start()

    def _read(self):
        diagnostics = []
        try:
            self.emit(dict(kind='status',source='phone',ready=False,
                           message='正在连接 USB 手机后台六轴采集器…'))
            manifest = json.loads(self.dex.with_suffix('.json').read_text())
            source = Path(__file__).parent/'android/SensorStream.java'
            if hashlib.sha256(source.read_bytes()).hexdigest()!=manifest['source_sha256']:
                raise ValueError('Collector source changed; rebuild android/build.py first')
            if hashlib.sha256(self.dex.read_bytes()).hexdigest()!=manifest['dex_sha256']:
                raise ValueError('Collector package SHA-256 mismatch')
            listing = self.command('devices').stdout.splitlines()[1:]
            devices = [line.split()[0] for line in listing if len(line.split())>=2 and line.split()[1]=='device']
            if len(devices)!=1:
                raise RuntimeError('需要且仅支持一台已授权的 USB 调试手机，请检查手机授权状态。')
            self.device = devices[0]
            if self.stop_event.is_set():
                return
            self.command('push',str(self.dex),self.remote,timeout=30)
            if self.stop_event.is_set():
                return
            self.process = subprocess.Popen([self.adb,'-s',self.device,'exec-out','env',
                'CLASSPATH='+self.remote,'app_process','/system/bin',CLASS],stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace',
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            sampler = SixAxisSampler()
            for line in self.process.stdout:
                if self.stop_event.is_set():
                    break
                try:
                    event = json.loads(line)
                except ValueError:
                    diagnostics = (diagnostics+[line.strip()])[-4:]
                    continue
                if event.get('kind')=='ready':
                    pid = event['pid']
                    if not isinstance(pid,int) or pid<=1:
                        raise ValueError('Invalid collector PID')
                    self.pid = pid
                    self.emit(dict(kind='status',source='phone',ready=True,
                        message='USB 已接通：后台读取真实加速度和角速度，统一到50 Hz；正在积累128组。'))
                elif event.get('kind')=='sensor':
                    typ = event['type']
                    gap,rows = sampler.push(event)
                    self.raw_counts[typ] += 1
                    self.raw_times[typ].append(event['time_ns'])
                    self.raw_times[typ] = self.raw_times[typ][-256:]
                    if gap:
                        self.emit(dict(kind='reset',message='手机传感器时间戳断流，重新积累128组。'))
                    for row in rows:
                        self.emit(row)
            if not self.stop_event.is_set():
                raise RuntimeError('USB 采集进程已停止。'+' '.join(diagnostics))
        except Exception as exc:
            if not self.stop_event.is_set():
                try:
                    self.emit(dict(kind='error',message=str(exc)))
                except queue.Full:
                    pass
        finally:
            self._cleanup()

    def _cleanup(self):
        if self.device and self.pid:
            try:
                cmd = self.command('shell','cat','/proc/'+str(self.pid)+'/cmdline',timeout=3).stdout
                if CLASS in cmd:
                    self.command('shell','kill',str(self.pid),timeout=3)
            except (subprocess.SubprocessError,OSError):
                pass
            self.pid = None
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
        if self.device:
            try:
                # Exact generated task file only; never enumerate/delete phone data.
                self.command('shell','rm','-f',self.remote,timeout=3)
            except (subprocess.SubprocessError,OSError):
                pass

    def close(self):
        self.stop_event.set()
        self._cleanup()
        if self.thread is not None:
            self.thread.join(timeout=1)
