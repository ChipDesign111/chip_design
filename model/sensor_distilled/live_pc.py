"""Real USB/Wi-Fi/Windows sensors -> genuine SoC RTL -> live display.

Python integer reference is available only through --backend reference.
Missing accelerometer/gyrometer data never produce an activity prediction.
"""
import argparse
from collections import deque
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from integer_features import ReferenceStream, coefficients, encode, native_network
from calibration import StandingCalibration, PoseCapture
from app_paths import state_dir

LABELS = ('走路', '上楼', '下楼', '坐姿', '站姿', '躺姿')


class LiveEngine:
    """Exact deployed integer rules; reset the past window on invalid input/gaps."""
    def __init__(self, calibration=None):
        meta = json.loads((HERE/'six_results.json').read_text(encoding='utf-8'))['native_quant']
        normalizer=HERE/'export6/normalization.npz'
        with np.load(normalizer if normalizer.exists() else HERE/'export6/deployment.npz') as d:
            self.mult, self.bias = coefficients(d['mean'], d['std'], meta['input_scale'])
        with np.load(HERE/'export6/weights_int8.npz') as w:
            self.weights = tuple(w[k].copy() for k in ('_0_weight','_0_bias','_2_weight','_2_bias'))
        self.native_mult, self.native_shift = meta['mult'], meta['shift']
        self.calibration = calibration
        self.total = 0
        self.reset()

    def reset(self):
        self.stream = ReferenceStream(self.mult, self.bias)
        self.last_time = None
        self.prediction = None

    def invalidate_results(self):
        self.prediction=None

    def push(self, axes, timestamp):
        try:
            timestamp = float(timestamp)
            if not np.isfinite(timestamp):
                raise ValueError('Invalid timestamp')
            raw = encode(axes)
            if raw.shape != (6,):
                raise ValueError('Expected exactly six axes')
            calibration_start = time.perf_counter()
            if self.calibration is not None:
                raw = self.calibration.apply_q8(raw)
            calibration_ms = (time.perf_counter()-calibration_start)*1000
            if self.last_time is not None and timestamp <= self.last_time:
                raise ValueError('Sensor timestamps must increase')
        except (ValueError, TypeError, OverflowError):
            self.reset()
            raise
        gap = self.last_time is not None and timestamp-self.last_time > 0.06
        if gap:
            self.reset()
        self.last_time = timestamp
        compute_start = time.perf_counter()
        feature = self.stream.push(raw)
        feature_done = time.perf_counter()
        self.total += 1
        result = dict(samples=self.stream.samples, total=self.total, gap=gap, prediction=None,
                      model_axes=(raw.astype(np.float64)/256).tolist())
        if feature is not None:
            start = time.perf_counter()
            hidden, scores = native_network(feature, *self.weights, self.native_mult, self.native_shift)
            self.prediction = dict(label=int(np.argmax(scores))+1, scores=scores.tolist(),
                                   features=feature.tolist(), hidden=hidden.tolist(),
                                   sample=self.stream.samples,
                                   feature_compute_ms=(feature_done-compute_start)*1000,
                                   network_compute_ms=(time.perf_counter()-start)*1000,
                                   calibration_compute_ms=calibration_ms,
                                   host_compute_ms=(time.perf_counter()-compute_start)*1000+calibration_ms)
            result['prediction'] = self.prediction
        return result


def sensor_command(probe=False, seconds=0):
    if os.name != 'nt':
        raise RuntimeError('The local sensor reader requires Windows.')
    ps = Path(os.environ['WINDIR'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    command = [str(ps), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
               '-File', str(HERE/'windows_sensors.ps1')]
    if probe:
        command.append('-ProbeOnly')
    if seconds:
        command += ['-DurationSeconds', str(seconds)]
    return command


class SensorReader:
    def __init__(self):
        self.events = queue.Queue(maxsize=256)
        self.stop_event = threading.Event()
        self.process = None

    def start(self):
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            self.process = subprocess.Popen(sensor_command(), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            for line in self.process.stdout:
                if self.stop_event.is_set():
                    break
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    event = dict(kind='error', message=line.strip())
                while not self.stop_event.is_set():
                    try:
                        self.events.put(event, timeout=0.1)
                        break
                    except queue.Full:
                        continue
            if not self.stop_event.is_set():
                self.events.put(dict(kind='error', message='Windows sensor reader stopped.'))
        except Exception as exc:
            self.events.put(dict(kind='error', message=str(exc)))

    def close(self):
        self.stop_event.set()
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()


class Window:
    def __init__(self, root, reader=None, calibration_path=None, backend='rtl'):
        import tkinter as tk
        from tkinter import ttk
        self.root, self.tk, self.ttk = root, tk, ttk
        self.phone = reader is not None
        self.reconnect_pending=False
        self.rtl = backend=='rtl'
        self.calibration_path = Path(calibration_path or state_dir()/'calibration.json')
        self.profile = None
        self.capture = None
        self.record_profile = None
        self.calibration_enabled = tk.BooleanVar(value=False)
        root.title('六轴动作识别 · '+('USB / Wi-Fi 手机采集' if self.phone else '电脑实时传感器测试')+
                   (' · SoC RTL' if self.rtl else ' · Python参考'))
        root.geometry('1040x790')
        root.minsize(900, 720)
        ttk.Style().configure('TLabel', font=('Microsoft YaHei UI', 10))
        frame = ttk.Frame(root, padding=22)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text='真实传感器 → 64维整数特征 → 64→32→6',
                  font=('Microsoft YaHei UI', 19, 'bold')).pack(anchor='w')
        title=('当前SoC RTL：CPU提特征、NPU算FC；最新128组快照，仿真较慢时会跳过中间窗口'
               if self.rtl else 'Python整数参考模型 · 不是硬件RTL仿真')
        ttk.Label(frame, text=title,foreground='#245a32' if self.rtl else '#a24c00').pack(anchor='w', pady=(6,14))
        self.status = tk.StringVar(value='正在连接 USB 手机…' if self.phone else '正在检测 Windows 运动传感器…')
        ttk.Label(frame, textvariable=self.status, wraplength=960, foreground='#a24c00').pack(anchor='w')
        self.prediction = tk.StringVar(value='等待真实六轴输入')
        ttk.Label(frame, textvariable=self.prediction, font=('Microsoft YaHei UI', 30, 'bold')).pack(pady=(16, 6))
        self.stats = tk.StringVar(value='采样 0 组 · 首窗需要128组（2.56秒），之后每16组（0.32秒）更新')
        ttk.Label(frame, textvariable=self.stats).pack()
        self.latency = tk.StringVar(value=('等待真实RTL结果；校准在电脑端，特征/FC由模拟SoC执行' if self.rtl
                                          else '窗口2.56秒 · 每0.32秒更新 · 等待计算延迟测量'))
        ttk.Label(frame,textvariable=self.latency,foreground='#555555').pack(pady=(4,0))
        self.progress = ttk.Progressbar(frame, maximum=128)
        self.progress.pack(fill='x', pady=(10, 14))
        self.axes = tk.StringVar(value='加速度 [g]：— / — / —       角速度 [rad/s]：— / — / —')
        ttk.Label(frame, textvariable=self.axes, font=('Consolas', 11)).pack(anchor='w')
        self.canvas = tk.Canvas(frame, height=120, background='#f4f6f8', highlightthickness=0)
        self.canvas.pack(fill='x', pady=(8, 12))
        ttk.Label(frame, text='六类 INT22 原始分数（不是概率）').pack(anchor='w')
        scores = ttk.Frame(frame)
        scores.pack(fill='x', pady=(6, 8))
        self.score_text = []
        for i, name in enumerate(LABELS):
            cell = ttk.Frame(scores, padding=8)
            cell.grid(row=0, column=i, sticky='ew')
            scores.columnconfigure(i, weight=1)
            ttk.Label(cell, text=name).pack()
            value = tk.StringVar(value='—')
            ttk.Label(cell, textvariable=value, font=('Consolas', 14, 'bold')).pack()
            self.score_text.append(value)
        self.light = tk.StringVar(value=('手机仅后台读取加速度计和陀螺仪；关闭电脑窗口结束采集。App模式可从通知栏停止，App本身保留。'
                                       if self.phone else '光照传感器：检测中（仅作设备诊断，不输入动作模型）'))
        ttk.Label(frame, textvariable=self.light, wraplength=960).pack(anchor='w', pady=(8, 8))
        ttk.Label(frame, text=('模型训练场景是腰部佩戴；手机需固定在腰部。站立校准仅校正倾角与陀螺零偏，绕重力轴方向仍未知。'
                  if self.phone else '模型训练场景是腰部佩戴。移动电脑只验证输入/计算链路；电脑姿态与佩戴位置未经校准，')+
                  '预测不能作为动作识别准确率。缺失轴不会补零；断流会清空滑窗。',
                  foreground='#666666', wraplength=960).pack(anchor='w')
        calibration_panel=ttk.LabelFrame(frame,text='本机校准与站坐验证',padding=6)
        calibration_panel.pack(fill='x',pady=(6,0))
        row=ttk.Frame(calibration_panel)
        row.pack(fill='x')
        ttk.Button(row,text='站立校准（7秒）',command=lambda:self.begin_capture('calibrate')).pack(side='left')
        ttk.Checkbutton(row,text='启用固定校准',variable=self.calibration_enabled,
                        command=self.toggle_calibration).pack(side='left',padx=8)
        ttk.Button(row,text='记录站立（10秒）',command=lambda:self.begin_capture('record',5)).pack(side='left',padx=4)
        ttk.Button(row,text='记录坐姿（10秒）',command=lambda:self.begin_capture('record',4)).pack(side='left',padx=4)
        ttk.Button(row,text='取消采集',command=self.cancel_capture).pack(side='right')
        self.calibration_state=tk.StringVar(value='未校准；记录按钮会将带标签的真实样本保存到本电脑忽略目录，供校准前后比较。')
        ttk.Label(calibration_panel,textvariable=self.calibration_state,wraplength=940).pack(anchor='w',pady=(4,0))
        controls=ttk.Frame(frame)
        controls.pack(fill='x',pady=(10,0))
        ttk.Button(controls, text='重新预热滑窗', command=self.reset).pack(side='right')
        if self.phone:
            self.transport=tk.StringVar(value=getattr(reader,'transport','USB'))
            ttk.Combobox(controls,textvariable=self.transport,values=('USB','Wi-Fi','Wi-Fi App'),
                         state='readonly',width=11).pack(side='left')
            ttk.Label(controls,text='先接USB启动；拔线需Wi-Fi App模式（安装前需批准）').pack(side='left',padx=8)
            ttk.Button(controls,text='重新连接手机',command=self.reconnect).pack(side='right',padx=8)
        if self.rtl:
            from rtl_runtime import RtlWindowEngine
            self.engine=RtlWindowEngine()
        else:self.engine = LiveEngine()
        self.history = deque(maxlen=250)
        self.last_sample = None
        self.sensor_ready = False
        try:
            if self.calibration_path.exists():
                self.profile=StandingCalibration.load(self.calibration_path)
                self.calibration_enabled.set(True)
                self.engine.calibration=self.profile
                self.calibration_state.set('已加载上次站立校准；设备或佩戴改变请重新校准，绕重力轴方向仍未知。')
        except (ValueError,OSError,KeyError,TypeError) as exc:
            self.calibration_state.set('校准文件未启用：'+str(exc))
        self.reader = reader if reader is not None else SensorReader()
        self.reader.start()
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.after(50, self.poll)

    def reset(self):
        self.cancel_capture()
        self.engine.reset()
        self.history.clear()
        self.progress['value'] = 0
        self.prediction.set('等待128组新采样')
        for value in self.score_text:
            value.set('—')

    def cancel_capture(self):
        if self.capture is not None:
            self.capture=None
            self.calibration_state.set('采集已取消，原校准参数保留。')

    def toggle_calibration(self):
        self.reset()
        if self.calibration_enabled.get() and self.profile is None:
            self.calibration_enabled.set(False)
            self.calibration_state.set('请先完成站立校准。')
            self.engine.calibration=None
            return
        self.engine.calibration=self.profile if self.calibration_enabled.get() else None
        self.calibration_state.set('已启用固定校准；请重新预热。' if self.engine.calibration else '校准已关闭，正在使用原模型输入。')

    def begin_capture(self,purpose,label=None):
        if not self.sensor_ready or self.last_sample is None or time.monotonic()-self.last_sample>.3:
            self.calibration_state.set('没有连续六轴输入，请先连接并等待采样恢复。')
            return
        if purpose=='record' and self.profile is None:
            self.calibration_state.set('请先完成站立校准，再记录站姿/坐姿以比较校准前后效果。')
            return
        if self.capture is not None:
            self.calibration_state.set('已有采集正在进行，请等待或先取消。')
            return
        self.reset()
        self.capture=PoseCapture(purpose,label)
        self.record_profile=self.profile
        pose='站立' if purpose=='calibrate' or label==5 else '坐姿'
        self.calibration_state.set(f'请保持{pose}并固定手机：先准备2秒，再静止采样。')
        if purpose=='calibrate':self.prediction.set('站立校准中 · 请保持静止')

    def finish_capture(self,capture):
        if capture.purpose=='calibrate':
            profile=StandingCalibration.fit(capture.samples)
            profile.save(self.calibration_path)
            self.profile=profile
            self.calibration_enabled.set(True)
            self.engine.calibration=profile
            self.engine.reset()
            self.history.clear()
            self.progress['value']=0
            self.prediction.set('校准完成 · 等待128组新采样')
            self.calibration_state.set('站立校准已保存并固定；可记录站立/坐姿验证，仍不能保证区分两者。')
            return
        if getattr(self,'rtl',False):
            from datetime import datetime
            directory=self.calibration_path.parent/'calibration_samples'
            directory.mkdir(parents=True,exist_ok=True)
            path=directory/(datetime.now().strftime('%Y%m%d_%H%M%S_%f')+f'_label{capture.label}.npz')
            np.savez_compressed(path,raw_q8=encode(capture.samples),timestamps=capture.timestamps,
                label=capture.label,profile_json=json.dumps(self.record_profile.document,ensure_ascii=False),
                scope='User-labeled recording for offline RTL validation; no Python classification')
            self.calibration_state.set(f'{LABELS[capture.label-1]}400组已保存，待离线RTL对照；未用Python分数代替硬件结果。')
            return
        # Independent, fresh windows within this user-labeled recording. Do not
        # count preparation or the preceding calibration window as validation.
        baseline=LiveEngine()
        calibrated=LiveEngine(self.record_profile)
        base_scores=[];cal_scores=[]
        for axes,timestamp in zip(capture.samples,capture.timestamps):
            a=baseline.push(axes,timestamp)['prediction']
            b=calibrated.push(axes,timestamp)['prediction']
            if a is not None:
                base_scores.append(a['scores']);cal_scores.append(b['scores'])
        base_scores=np.asarray(base_scores,dtype=np.int32)
        cal_scores=np.asarray(cal_scores,dtype=np.int32)
        before=int((base_scores.argmax(1)+1==capture.label).sum())
        after=int((cal_scores.argmax(1)+1==capture.label).sum())
        from datetime import datetime
        directory=self.calibration_path.parent/'calibration_samples'
        directory.mkdir(parents=True,exist_ok=True)
        path=directory/(datetime.now().strftime('%Y%m%d_%H%M%S_%f')+f'_label{capture.label}.npz')
        np.savez_compressed(path,raw_q8=encode(capture.samples),timestamps=capture.timestamps,
            label=capture.label,baseline_scores=base_scores,calibrated_scores=cal_scores,
            profile_json=json.dumps(self.record_profile.document,ensure_ascii=False),
            scope='User-labeled local recording; overlapping windows, not an independent test set')
        self.calibration_state.set(f'{LABELS[capture.label-1]}片段已保存：原始{before}/{len(base_scores)}，校准后{after}/{len(cal_scores)}；仅本次重叠窗口，非独立测试准确率。')

    def show_axes(self,axes,calibrated=False):
        self.history.append(axes)
        prefix='校准后' if calibrated else '原始'
        self.axes.set(prefix+'加速度[g]：%+.3f / %+.3f / %+.3f    角速度[rad/s]：%+.3f / %+.3f / %+.3f' % tuple(axes))

    def reconnect(self):
        if self.reconnect_pending:return
        previous=self.reader;mode=self.transport.get()
        self.reconnect_pending=True
        def check_usb():
            try:
                previous.usb_device();message=None
            except Exception:
                message='重新启动采集器需要先接回 USB；当前连接已保留，请勿反复重连。'
            previous.emit(dict(kind='reconnect_preflight',reader=previous,mode=mode,message=message))
        threading.Thread(target=check_usb,daemon=True).start()

    def connect_phone(self,mode):
        from phone_input import PhoneReader
        from wifi_input import WifiPhoneReader,WifiAppPhoneReader
        previous=self.reader
        previous.close()
        reader_type={'Wi-Fi':WifiPhoneReader,'Wi-Fi App':WifiAppPhoneReader}.get(mode,PhoneReader)
        self.reader=reader_type(previous.adb,previous.dex)
        if self.rtl:
            from rtl_runtime import RtlWindowEngine
            self.engine.close()
            self.engine=RtlWindowEngine(self.profile if self.calibration_enabled.get() else None)
        self.sensor_ready=False
        self.last_sample=None
        self.reset()
        self.status.set('正在重新连接手机…')
        self.reader.start()

    def event(self, event):
        kind = event.get('kind')
        if kind=='reconnect_preflight':
            self.reconnect_pending=False
            if event['reader'] is not self.reader:return
            if event['message']:
                self.light.set(event['message'])
            else:
                self.light.set('手机仅后台读取加速度计和陀螺仪；关闭电脑窗口结束采集。App模式可从通知栏停止，App本身保留。')
                self.connect_phone(event['mode'])
        elif kind == 'status':
            self.sensor_ready = bool(event['ready'])
            if event.get('source') == 'phone':
                self.status.set(event['message'])
            elif self.sensor_ready:
                self.status.set('已连接真实加速度计和陀螺仪，50 Hz 采集；正在预热。')
            elif event.get('reason') == 'sensor_rate_below_50hz':
                self.status.set('运动传感器不支持当前50 Hz输入，停止识别；不能冒充已满足采样率。')
            else:
                a = '有' if event['accelerometer'] else '无'
                g = '有' if event['gyrometer'] else '无'
                self.status.set(f'当前 Windows：加速度计{a}、陀螺仪{g}。缺少完整六轴输入，移动电脑无法进行此模型的识别。')
                self.prediction.set('六轴输入不可用 · 不生成预测')
        elif kind == 'light':
            self.light.set(f"实时光照：{event['lux']:.1f} lux（光照不能替代加速度与角速度，不输入动作模型）")
        elif kind == 'reset':
            self.engine.reset()
            self.last_sample=None
            self.reset_display(event['message'])
        elif kind == 'sample':
            self.last_sample = time.monotonic()
            capture=self.capture
            if capture is not None:
                done=capture.push(event['axes'],event['time_s'])
                self.calibration_state.set(capture.progress)
                if done:
                    self.capture=None
                    try:
                        self.finish_capture(capture)
                    except (ValueError,OSError,KeyError,TypeError) as exc:
                        self.calibration_state.set('采集未应用：'+str(exc))
                if capture.purpose=='calibrate':
                    if done:self.history.clear()
                    else:self.show_axes(event['axes'])
                    return
            result = self.engine.push(event['axes'], event['time_s'])
            if result['gap']:
                self.reset_display('输入中断超过60 ms，重新积累128组采样。')
            self.show_axes(result['model_axes'] if self.engine.calibration else event['axes'],
                           self.engine.calibration is not None)
            self.progress['value'] = min(128, result['samples'])
            rate='每16组提交最新窗口，输出取决于RTL仿真速度' if self.rtl else '每16组更新一次'
            self.stats.set(f"当前连续采样 {result['samples']} 组 · 总采样 {result['total']} 组 · {rate}")
            prediction = result['prediction']
            if prediction:
                self.prediction.set(LABELS[prediction['label']-1]+'（模型输出）')
                for value, score in zip(self.score_text, prediction['scores']):
                    value.set(str(score))
                mode='固定倾角/零偏校准' if self.engine.calibration else '未校准'
                self.status.set(f"整数功能仿真 · 当前窗口结束于第 {prediction['sample']} 组 · 输入50 Hz · {mode}")
                queue_ms=((time.perf_counter()-event['host_received_at'])*1000
                          if 'host_received_at' in event else None)
                text=f"窗口2.56秒 · 更新0.32秒 · PC计算 {prediction['host_compute_ms']:.2f}ms"
                if queue_ms is not None:
                    text+=f' · 收到数据至处理 {queue_ms:.1f}ms（不含USB传输）'
                self.latency.set(text)
        elif kind == 'error':
            self.sensor_ready = False
            self.engine.reset()
            self.reset_display('传感器读取错误：'+event.get('message', 'unknown'))

    def reset_display(self, message):
        self.cancel_capture()
        self.history.clear()
        self.prediction.set('输入无效 · 等待重新预热')
        self.progress['value'] = 0
        self.status.set(message)
        self.latency.set('旧结果已撤销；真实数据恢复后，重新积累128组再预测')
        for value in self.score_text:
            value.set('—')

    def wait_for_input(self):
        self.cancel_capture()
        self.engine.invalidate_results()
        self.prediction.set('输入延迟 · 等待新数据')
        self.status.set('超过200 ms未收到新数据，旧预测已撤销；测量时间戳连续时保留滑窗，确认缺样才重新预热。')
        self.latency.set('等待真实输入恢复，不用旧预测冒充实时结果')
        for value in self.score_text:value.set('—')
        if hasattr(self.reader,'log'):self.reader.log('host_input_delayed')
        self.last_sample=None

    def draw(self):
        c = self.canvas
        c.delete('all')
        width = max(800, c.winfo_width())
        height=max(100,c.winfo_height());center=(height+8)/2;amplitude=max(20,(height-48)/2)
        colors = ('#2a72bd','#269878','#d27c27')
        for group, title in ((0, '加速度 g'), (3, '角速度 rad/s')):
            left = 12+(width/2)*(group//3)
            c.create_text(left, 12, anchor='w', text=title+'    X / Y / Z', fill='#444444')
            mid, span = left+width/4-15, width/2-30
            c.create_line(left, center, left+span, center, fill='#d2d7dc')
            if len(self.history)<2:
                c.create_text(mid, center, text='等待真实六轴采样', fill='#888888')
                continue
            values = np.asarray(self.history)
            scale = max(1.0, float(np.max(np.abs(values[:, group:group+3]))))
            for axis in range(3):
                points = []
                for i, sample in enumerate(values):
                    points += [left+i*span/249, center-float(sample[group+axis])*amplitude/scale]
                c.create_line(*points, fill=colors[axis], width=2)
            c.create_text(left+span, height-8, anchor='e', text=f'纵轴 ±{scale:.2f}', fill='#777777')

    def poll(self):
        for _ in range(256):
            try:
                event = self.reader.events.get_nowait()
            except queue.Empty:
                break
            try:
                self.event(event)
            except (ValueError, TypeError, KeyError, OverflowError) as exc:
                if hasattr(self.reader,'log'):self.reader.log('ui_input_error',reason=str(exc))
                self.engine.reset()
                self.reset_display('无效采样，已撤销结果：'+str(exc))
        if self.sensor_ready and self.last_sample is not None and time.monotonic()-self.last_sample > 0.2:
            self.wait_for_input()
        if self.rtl:
            for _ in range(32):
                try:result=self.engine.results.get_nowait()
                except queue.Empty:break
                if 'error' in result:
                    self.reset_display('RTL仿真失败：'+result['error'])
                    continue
                if result['generation']!=self.engine.generation:continue
                self.prediction.set(LABELS[result['label']-1]+'（SoC RTL输出）')
                for value,score in zip(self.score_text,result['scores']):value.set(str(score))
                age=max(0,(self.engine.last_time or result['source_time'])-result['source_time'])
                self.status.set(f"SoC RTL已算第{result['sample']}组结束的窗口；现场已采{self.engine.samples}组；跳过{result['skipped_windows']}个中间窗口")
                self.latency.set(f"RTL墙钟耗时{result['rtl_wall_ms']/1000:.2f}s · 结果落后采样{age:.2f}s · 末组SoC处理{result['service_cycles']}拍")
        self.draw()
        self.root.after(50, self.poll)

    def close(self):
        self.reader.close()
        if self.rtl:self.engine.close()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--probe', action='store_true', help='Print real Windows sensor availability and exit')
    parser.add_argument('--headless', type=float, metavar='SECONDS', help='Read real sensor messages without a GUI')
    parser.add_argument('--phone',action='store_true',help='Authorized temporary background Android USB sensor reader')
    parser.add_argument('--wifi',action='store_true',help='USB bootstrap, then pinned TLS sensor input over local Wi-Fi')
    parser.add_argument('--wifi-app',action='store_true',help='Explicitly installed read-only sensor app; USB session setup, then wireless collection')
    parser.add_argument('--adb',type=Path,help='ADB executable, for --phone')
    parser.add_argument('--dex',type=Path,help='Built sensor-reader.zip, for --phone')
    parser.add_argument('--calibration',type=Path,help='Local calibration profile (ignored tools/local default)')
    parser.add_argument('--backend',choices=('rtl','reference'),default='rtl',help='Default actual SoC RTL; reference must be requested explicitly')
    args = parser.parse_args()
    if args.wifi or args.wifi_app:args.phone=True
    if args.phone and (args.probe or args.headless is not None):
        parser.error('--phone uses the live GUI; --probe/--headless are Windows-reader options')
    if args.probe or args.headless is not None:
        if args.headless is not None and args.headless <= 0:
            parser.error('--headless requires a positive duration')
        process = subprocess.Popen(sensor_command(probe=args.probe, seconds=args.headless or 0),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8',
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            for line in process.stdout:
                print(line.rstrip(), flush=True)
            raise SystemExit(process.wait())
        finally:
            if process.poll() is None:
                process.terminate()
    import tkinter as tk
    root = tk.Tk()
    if args.phone:
        from phone_input import PhoneReader
        from wifi_input import WifiPhoneReader,WifiAppPhoneReader
        reader_type=WifiAppPhoneReader if args.wifi_app else WifiPhoneReader if args.wifi else PhoneReader
        Window(root,reader_type(args.adb,args.dex),args.calibration,args.backend)
    else:
        Window(root,calibration_path=args.calibration,backend=args.backend)
    root.mainloop()


if __name__ == '__main__':
    main()
