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
import time
import uuid
from app_paths import tool_assets,state_dir,FROZEN

ROOT = Path(__file__).resolve().parents[2]
CLASS = 'org.chipdesign.sensor.SensorStream'
PERIOD_NS = 20_000_000


class SixAxisSampler:
    """Align two timestamped streams to 50 Hz; no missing axes or extrapolation.

Interpolation waits until both real streams bracket a timestamp. A source gap
    over 60 ms discards the old window. Sensor timestamps, not callback order,
    define the time grid. Bounded delivery skew is buffered, not called a sensor
    failure. A genuinely slow/interrupted stream resets warmup and can recover.
"""
    def __init__(self):
        self.reset()

    def reset(self, epoch_ns=None, reason=None):
        self.buffers = {1:deque(),4:deque()}
        self.times = {1:deque(maxlen=32),4:deque(maxlen=32)}
        self.next_ns = None
        self.epoch_ns = epoch_ns
        self.last_reason = reason

    def push(self, event):
        kind, timestamp = event['type'], event['time_ns']
        values = event['values']
        if kind not in (1,4) or not isinstance(timestamp,int) or timestamp<0:
            raise ValueError('Invalid physical sensor type or timestamp')
        if len(values)!=3 or not all(isinstance(v,(int,float)) and math.isfinite(v) for v in values):
            raise ValueError('Expected three finite physical sensor values')
        # After a real gap, the other sensor may still deliver pre-gap callbacks.
        if self.epoch_ns is not None and timestamp<self.epoch_ns:
            return False,[]
        history = self.times[kind]
        gap = False
        if history:
            delta = timestamp-history[-1]
            if delta<=0:
                cutoff=max(timestamp,*(h[-1] for h in self.times.values() if h))
                self.reset(cutoff,'传感器时间戳重复或倒退，重新预热')
                return True,[]
            if delta>60_000_000:
                self.reset(timestamp,f'传感器{kind}测量时间戳缺口{delta/1e6:.1f}ms，重新预热')
                gap = True
        self.times[kind].append(timestamp)
        history = self.times[kind]
        if len(history)>=16 and (history[-1]-history[0])/(len(history)-1)>22_500_000:
            self.reset(timestamp,'物理采样率不足，等待恢复后重新预热')
            return True,[]
        # Android acceleration is m/s^2, gyro already rad/s.
        scale = 1/9.80665 if kind==1 else 1.0
        self.buffers[kind].append((timestamp,[float(v)*scale for v in values]))
        # Android can deliver one sensor's batch before the other batch, even
        # though both timestamp sequences are continuous. Never infer a gap by
        # comparing the two most recently DELIVERED timestamps. Bound storage.
        if len(self.buffers[kind])>128:
            self.reset(timestamp,'等待另一路传感器超时，清空缓冲并等待恢复')
            self.times[kind].append(timestamp)
            self.buffers[kind].append((timestamp,[float(v)*scale for v in values]))
            return True,[]
        a,g = self.buffers[1],self.buffers[4]
        if not a or not g:
            return gap,[]
        if self.next_ns is None:
            start = max(a[0][0],g[0][0])
            self.next_ns = ((start+PERIOD_NS-1)//PERIOD_NS)*PERIOD_NS
        output = []
        while a[-1][0]>=self.next_ns and g[-1][0]>=self.next_ns:
            axes = []
            available_ns=self.next_ns
            for buf in (a,g):
                while len(buf)>1 and buf[1][0]<=self.next_ns:
                    buf.popleft()
                t0,v0 = buf[0]
                if t0>self.next_ns:
                    self.reset(max(a[-1][0],g[-1][0]),'缺少同一时刻的六轴测量，重新预热')
                    return True,[]
                if t0==self.next_ns:
                    axes.extend(v0)
                else:
                    if len(buf)<2:
                        return gap,output
                    t1,v1 = buf[1]
                    available_ns=max(available_ns,t1)
                    fraction = (self.next_ns-t0)/(t1-t0)
                    axes.extend(x+(y-x)*fraction for x,y in zip(v0,v1))
            output.append(dict(kind='sample',time_s=self.next_ns/1e9,axes=axes,
                               alignment_ms=(available_ns-self.next_ns)/1e6))
            self.next_ns += PERIOD_NS
        return gap,output


class PhoneReader:
    def __init__(self, adb=None, dex=None):
        default = tool_assets()/'android/platform-tools/adb.exe'
        if FROZEN and adb is None:
            # ADB's shared daemon can outlive this GUI. Keep its files outside
            # PyInstaller's temporary extraction directory; never kill a shared
            # ADB server or overwrite an executable that another task is using.
            version=hashlib.sha256(default.read_bytes()).hexdigest()[:16]
            persistent=state_dir()/'tools'/('adb_'+version)
            persistent.mkdir(parents=True,exist_ok=True)
            for filename in ('adb.exe','AdbWinApi.dll','AdbWinUsbApi.dll'):
                source=default.parent/filename;target=persistent/filename
                if not target.exists():target.write_bytes(source.read_bytes())
                if hashlib.sha256(target.read_bytes()).digest()!=hashlib.sha256(source.read_bytes()).digest():
                    raise ValueError('Persistent ADB asset mismatch: '+filename)
            default=persistent/'adb.exe'
        self.adb = str(adb or (default if default.exists() else shutil.which('adb') or default))
        self.dex = Path(dex or tool_assets()/'android/sensor-reader.zip').resolve()
        self.events = queue.Queue(maxsize=512)
        self.stop_event = threading.Event()
        self.process = None
        self.session_id=uuid.uuid4().hex[:12]
        self.remote = '/data/local/tmp/chipdesign_sensor_'+self.session_id+'.zip'
        self.device = None
        self.pid = None
        self.thread = None
        self.raw_counts = {1:0,4:0}
        self.raw_times = {1:[],4:[]}
        self.reset_count = 0
        self.sampler = SixAxisSampler()
        self.source_seq={}
        self.transport_metrics={}
        self.diagnostics_path = state_dir()/'phone_diagnostics.jsonl'

    def log(self,event,**fields):
        """Bounded host diagnostics: timing/errors only, no axes or phone ID."""
        try:
            self.diagnostics_path.parent.mkdir(parents=True,exist_ok=True)
            if self.diagnostics_path.exists() and self.diagnostics_path.stat().st_size>262144:
                return
            with self.diagnostics_path.open('a',encoding='utf-8') as handle:
                handle.write(json.dumps(dict(host_monotonic=time.monotonic(),event=event,reader_id=self.session_id,
                                             **fields),ensure_ascii=False)+'\n')
        except OSError:
            pass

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

    def prepare(self):
        manifest = json.loads(self.dex.with_suffix('.json').read_text())
        source = Path(__file__).parent/'android/SensorStream.java'
        if hashlib.sha256(source.read_bytes()).hexdigest()!=manifest['source_sha256']:
            raise ValueError('Collector source changed; rebuild android/build.py first')
        if hashlib.sha256(self.dex.read_bytes()).hexdigest()!=manifest['dex_sha256']:
            raise ValueError('Collector package SHA-256 mismatch')
        self.device=self.usb_device()
        if not self.stop_event.is_set():
            self.command('push',str(self.dex),self.remote,timeout=30)

    def usb_device(self):
        listing = self.command('devices').stdout.splitlines()[1:]
        devices = [line.split()[0] for line in listing if len(line.split())>=2
                   and line.split()[1]=='device' and ':' not in line.split()[0]]
        if len(devices)!=1:
            raise RuntimeError('启动采集器需要且仅支持一台已授权的 USB 手机；Wi-Fi 模式也需先接 USB 启动一次。')
        return devices[0]

    def handle(self,event,transport='USB'):
        if event.get('kind')=='error':
            raise RuntimeError('手机采集器：'+str(event.get('message','unknown')))
        if event.get('kind')=='heartbeat':
            self.transport_metrics={k:event[k] for k in ('queue_peak','accel_count','gyro_count')
                                    if isinstance(event.get(k),int) and event[k]>=0}
        elif event.get('kind')=='ready':
            pid = event['pid']
            if not isinstance(pid,int) or pid<=1:
                raise ValueError('Invalid collector PID')
            self.pid = pid
            self.log('collector_ready',transport=transport)
            hint=('；现在可以拔掉 USB 线' if transport=='Wi-Fi App' else
                  '；免安装模式在本机需保留 USB' if transport=='Wi-Fi' else '')
            self.emit(dict(kind='status',source='phone',ready=True,
                message=transport+' 已接通：真实六轴输入50 Hz'+hint+'；正在积累128组。'))
        elif event.get('kind')=='sensor':
            received=time.perf_counter()
            typ = event['type']
            skipped=False
            if 'seq' in event:
                seq=event['seq'];previous=self.source_seq.get(typ)
                if not isinstance(seq,int) or seq<1 or (previous is not None and seq<=previous):
                    raise ValueError('Invalid callback sequence')
                skipped=previous is not None and seq!=previous+1
                if skipped:self.sampler.reset(event['time_ns'],'手机回调序号缺失，重新预热')
                self.source_seq[typ]=seq
            gap,rows = self.sampler.push(event)
            gap=gap or skipped
            self.raw_counts[typ] += 1
            self.raw_times[typ].append(event['time_ns'])
            self.raw_times[typ] = self.raw_times[typ][-256:]
            if gap:
                self.reset_count+=1
                callback=event.get('callback_ns')
                lag=(callback-event['time_ns'])/1e6 if isinstance(callback,int) else None
                self.log('sampling_reset',reason=self.sampler.last_reason,source_type=typ,
                         source_time_ns=event['time_ns'],reset_count=self.reset_count,
                         callback_lag_ms=lag,callback_sequence=event.get('seq'),
                         sender_metrics=self.transport_metrics)
                self.emit(dict(kind='reset',message=self.sampler.last_reason or '采样断流，重新积累128组。'))
            for row in rows:
                row['host_received_at']=received
                self.emit(row)

    def _read(self):
        diagnostics = []
        try:
            self.emit(dict(kind='status',source='phone',ready=False,
                           message='正在连接 USB 手机后台六轴采集器…'))
            self.prepare()
            if self.stop_event.is_set():
                return
            self.process = subprocess.Popen([self.adb,'-s',self.device,'exec-out','env',
                'CLASSPATH='+self.remote,'app_process','/system/bin',CLASS],stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace',
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            for line in self.process.stdout:
                if self.stop_event.is_set():
                    break
                try:
                    event = json.loads(line)
                except ValueError:
                    diagnostics = (diagnostics+[line.strip()])[-4:]
                    continue
                self.handle(event)
            if not self.stop_event.is_set():
                raise RuntimeError('USB 采集进程已停止。'+' '.join(diagnostics))
        except Exception as exc:
            self.log('reader_error',reason=str(exc))
            if not self.stop_event.is_set():
                try:
                    self.emit(dict(kind='error',message=str(exc)))
                except queue.Full:
                    pass
        finally:
            self._cleanup()
            self.log('reader_stopped',reset_count=self.reset_count)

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
