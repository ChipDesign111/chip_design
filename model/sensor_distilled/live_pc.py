"""Real Windows sensor input -> RTL-checked integer reference -> live display.

This is functional integer simulation, not execution of the SoC RTL simulator.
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

LABELS = ('走路', '上楼', '下楼', '坐姿', '站姿', '躺姿')


class LiveEngine:
    """Exact deployed integer rules; reset the past window on invalid input/gaps."""
    def __init__(self):
        meta = json.loads((HERE/'six_results.json').read_text(encoding='utf-8'))['native_quant']
        with np.load(HERE/'export6/deployment.npz') as d:
            self.mult, self.bias = coefficients(d['mean'], d['std'], meta['input_scale'])
        with np.load(HERE/'export6/weights_int8.npz') as w:
            self.weights = tuple(w[k].copy() for k in ('_0_weight','_0_bias','_2_weight','_2_bias'))
        self.native_mult, self.native_shift = meta['mult'], meta['shift']
        self.total = 0
        self.reset()

    def reset(self):
        self.stream = ReferenceStream(self.mult, self.bias)
        self.last_time = None
        self.prediction = None

    def push(self, axes, timestamp):
        try:
            timestamp = float(timestamp)
            if not np.isfinite(timestamp):
                raise ValueError('Invalid timestamp')
            raw = encode(axes)
            if raw.shape != (6,):
                raise ValueError('Expected exactly six axes')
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
        result = dict(samples=self.stream.samples, total=self.total, gap=gap, prediction=None)
        if feature is not None:
            start = time.perf_counter()
            hidden, scores = native_network(feature, *self.weights, self.native_mult, self.native_shift)
            self.prediction = dict(label=int(np.argmax(scores))+1, scores=scores.tolist(),
                                   features=feature.tolist(), hidden=hidden.tolist(),
                                   sample=self.stream.samples,
                                   feature_compute_ms=(feature_done-compute_start)*1000,
                                   network_compute_ms=(time.perf_counter()-start)*1000,
                                   host_compute_ms=(time.perf_counter()-compute_start)*1000)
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
    def __init__(self, root, reader=None):
        import tkinter as tk
        from tkinter import ttk
        self.root, self.tk, self.ttk = root, tk, ttk
        self.phone = reader is not None
        root.title('六轴动作识别 · '+('USB手机后台采集' if self.phone else '电脑实时传感器测试'))
        root.geometry('1040x790')
        root.minsize(900, 720)
        ttk.Style().configure('TLabel', font=('Microsoft YaHei UI', 10))
        frame = ttk.Frame(root, padding=22)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text='真实传感器 → 64维整数特征 → 64→32→6',
                  font=('Microsoft YaHei UI', 19, 'bold')).pack(anchor='w')
        ttk.Label(frame, text='整数功能仿真 · 规则已与完整 SoC RTL 核对 · 本窗口不运行 RTL/计时仿真',
                  foreground='#555555').pack(anchor='w', pady=(6, 14))
        self.status = tk.StringVar(value='正在连接 USB 手机…' if self.phone else '正在检测 Windows 运动传感器…')
        ttk.Label(frame, textvariable=self.status, wraplength=960, foreground='#a24c00').pack(anchor='w')
        self.prediction = tk.StringVar(value='等待真实六轴输入')
        ttk.Label(frame, textvariable=self.prediction, font=('Microsoft YaHei UI', 30, 'bold')).pack(pady=(16, 6))
        self.stats = tk.StringVar(value='采样 0 组 · 首窗需要128组（2.56秒），之后每16组（0.32秒）更新')
        ttk.Label(frame, textvariable=self.stats).pack()
        self.latency = tk.StringVar(value='窗口2.56秒 · 每0.32秒更新 · 等待计算延迟测量')
        ttk.Label(frame,textvariable=self.latency,foreground='#555555').pack(pady=(4,0))
        self.progress = ttk.Progressbar(frame, maximum=128)
        self.progress.pack(fill='x', pady=(10, 14))
        self.axes = tk.StringVar(value='加速度 [g]：— / — / —       角速度 [rad/s]：— / — / —')
        ttk.Label(frame, textvariable=self.axes, font=('Consolas', 11)).pack(anchor='w')
        self.canvas = tk.Canvas(frame, height=175, background='#f4f6f8', highlightthickness=0)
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
        self.light = tk.StringVar(value=('手机仅后台订阅加速度计和陀螺仪；无前台页面，关闭本窗口后停止并清理临时采集器。'
                                       if self.phone else '光照传感器：检测中（仅作设备诊断，不输入动作模型）'))
        ttk.Label(frame, textvariable=self.light, wraplength=960).pack(anchor='w', pady=(8, 8))
        ttk.Label(frame, text=('模型训练场景是腰部佩戴；手机需固定在腰部，当前佩戴方向未经校准。'
                  if self.phone else '模型训练场景是腰部佩戴。移动电脑只验证输入/计算链路；电脑姿态与佩戴位置未经校准，')+
                  '预测不能作为动作识别准确率。缺失轴不会补零；断流会清空滑窗。',
                  foreground='#666666', wraplength=960).pack(anchor='w')
        controls=ttk.Frame(frame)
        controls.pack(fill='x',pady=(10,0))
        ttk.Button(controls, text='重新预热滑窗', command=self.reset).pack(side='right')
        if self.phone:
            ttk.Button(controls,text='重新连接手机',command=self.reconnect).pack(side='right',padx=8)
        self.engine = LiveEngine()
        self.history = deque(maxlen=250)
        self.last_sample = None
        self.sensor_ready = False
        self.reader = reader if reader is not None else SensorReader()
        self.reader.start()
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.after(50, self.poll)

    def reset(self):
        self.engine.reset()
        self.history.clear()
        self.progress['value'] = 0
        self.prediction.set('等待128组新采样')
        for value in self.score_text:
            value.set('—')

    def reconnect(self):
        from phone_input import PhoneReader
        previous=self.reader
        previous.close()
        self.reader=PhoneReader(previous.adb,previous.dex)
        self.sensor_ready=False
        self.last_sample=None
        self.reset()
        self.status.set('正在重新连接手机…')
        self.reader.start()

    def event(self, event):
        kind = event.get('kind')
        if kind == 'status':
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
            result = self.engine.push(event['axes'], event['time_s'])
            self.last_sample = time.monotonic()
            if result['gap']:
                self.reset_display('输入中断超过60 ms，重新积累128组采样。')
            self.history.append(event['axes'])
            x = event['axes']
            self.axes.set('加速度 [g]：%+.3f / %+.3f / %+.3f       角速度 [rad/s]：%+.3f / %+.3f / %+.3f' % tuple(x))
            self.progress['value'] = min(128, result['samples'])
            self.stats.set(f"当前连续采样 {result['samples']} 组 · 总采样 {result['total']} 组 · 每16组更新一次")
            prediction = result['prediction']
            if prediction:
                self.prediction.set(LABELS[prediction['label']-1]+'（模型输出）')
                for value, score in zip(self.score_text, prediction['scores']):
                    value.set(str(score))
                self.status.set(f"整数功能仿真 · 当前窗口结束于第 {prediction['sample']} 组 · 输入50 Hz · 未做佩戴方向校准")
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
        self.history.clear()
        self.prediction.set('输入无效 · 等待重新预热')
        self.progress['value'] = 0
        self.status.set(message)
        self.latency.set('旧结果已撤销；真实数据恢复后，重新积累128组再预测')
        for value in self.score_text:
            value.set('—')

    def draw(self):
        c = self.canvas
        c.delete('all')
        width = max(800, c.winfo_width())
        colors = ('#2a72bd','#269878','#d27c27')
        for group, title in ((0, '加速度 g'), (3, '角速度 rad/s')):
            left = 12+(width/2)*(group//3)
            c.create_text(left, 12, anchor='w', text=title+'    X / Y / Z', fill='#444444')
            mid, span = left+width/4-15, width/2-30
            c.create_line(left, 94, left+span, 94, fill='#d2d7dc')
            if len(self.history)<2:
                c.create_text(mid, 90, text='等待真实六轴采样', fill='#888888')
                continue
            values = np.asarray(self.history)
            scale = max(1.0, float(np.max(np.abs(values[:, group:group+3]))))
            for axis in range(3):
                points = []
                for i, sample in enumerate(values):
                    points += [left+i*span/249, 94-float(sample[group+axis])*65/scale]
                c.create_line(*points, fill=colors[axis], width=2)
            c.create_text(left+span, 160, anchor='e', text=f'纵轴 ±{scale:.2f}', fill='#777777')

    def poll(self):
        for _ in range(256):
            try:
                event = self.reader.events.get_nowait()
            except queue.Empty:
                break
            try:
                self.event(event)
            except (ValueError, TypeError, KeyError, OverflowError) as exc:
                self.engine.reset()
                self.reset_display('无效采样，已撤销结果：'+str(exc))
        if self.sensor_ready and self.last_sample is not None and time.monotonic()-self.last_sample > 0.2:
            self.engine.reset()
            self.reset_display('六轴采样已断流，旧结果已撤销。')
            self.last_sample = None
        self.draw()
        self.root.after(50, self.poll)

    def close(self):
        self.reader.close()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--probe', action='store_true', help='Print real Windows sensor availability and exit')
    parser.add_argument('--headless', type=float, metavar='SECONDS', help='Read real sensor messages without a GUI')
    parser.add_argument('--phone',action='store_true',help='Authorized temporary background Android USB sensor reader')
    parser.add_argument('--adb',type=Path,help='ADB executable, for --phone')
    parser.add_argument('--dex',type=Path,help='Built sensor-reader.zip, for --phone')
    args = parser.parse_args()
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
        Window(root,PhoneReader(args.adb,args.dex))
    else:
        Window(root)
    root.mainloop()


if __name__ == '__main__':
    main()
