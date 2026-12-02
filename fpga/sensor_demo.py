"""Physical FPGA sensor demo through an existing OpenOCD Tcl service.

Loads the native six-class resident firmware once. Never uses Python FC or RTL
simulation as a result source. Replay can run slower than real time for bringup;
phone modes reject excessive host backlog rather than silently dropping samples.
"""
import argparse
import hashlib
import json
from pathlib import Path
import queue
import struct
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from fpga.firmware_batch import OpenOcdTarget

LABELS=('walking','upstairs','downstairs','sitting','standing','lying')


class SensorBoard:
    def __init__(self,target,package,timeout=30):
        self.target=target;self.package=Path(package);self.timeout=timeout
        self.meta=json.loads((self.package/'firmware.json').read_text())
        self.image=(self.package/'firmware.bin').read_bytes()
        if self.meta.get('classes')!=6 or len(self.image)!=8192 or hashlib.sha256(self.image).hexdigest()!=self.meta['firmware_sha256']:
            raise ValueError('Six-class firmware size/SHA mismatch')
        self.sequence=0;self.inferences=0

    def address(self,name):return self.meta['symbols'][name]['address']

    def wait(self,address,value):
        end=time.monotonic()+self.timeout
        while self.target.read_words(address,1)[0]!=value:
            if time.monotonic()>end:raise TimeoutError('FPGA boot/mailbox timeout')
            time.sleep(.001)

    def boot(self):
        t=self.target;t.reset_halt();t.command('riscv set_mem_access sysbus')
        if t.read_words(0x1003c,1)[0]!=0:raise RuntimeError('Use runtime bitstream, with empty boot controller after reset')
        t.load(self.image)
        if t.read_words(0x1003c,1)[0]!=0x800:raise RuntimeError('8KiB image not accepted in address order')
        t.write_word(0x1003c,0xb007c0de)
        if t.read_words(0x1003c,1)[0]!=0x2800:raise RuntimeError('Boot commit failed')
        t.resume(0x10000);self.wait(0x80001fd4,1)
        self.wait(0x80001fcc,0);self.sequence=0;self.inferences=0

    def step(self,raw,details=False):
        if len(raw)!=6 or any(type(v) is not int or not -4095<=v<=4095 for v in raw):
            raise ValueError('Expected six signed Q8 integers in [-4095,4095]')
        started=time.perf_counter();t=self.target
        words=[(raw[i]&65535)|((raw[i+1]&65535)<<16) for i in (0,2,4)]
        t.command('write_memory 0x%08x 32 {%s}' % (self.address('sensor_sample'),' '.join(hex(v) for v in words)))
        self.sequence+=1;t.write_word(0x80001fc8,self.sequence)
        deadline=time.monotonic()+self.timeout
        while True:
            m=t.read_words(0x80001fcc,10)
            if m[2]==0xdeadbeef:raise RuntimeError('Firmware error; reset and reload required')
            if m[0]==self.sequence and m[2]==1:break
            if time.monotonic()>deadline:raise TimeoutError('FPGA sample ACK timeout')
            time.sleep(.001)
        computed=self.sequence>=128 and self.sequence%16==0
        if m[7]!=self.sequence or m[5]!=self.inferences+int(computed):raise RuntimeError('Sample/inference mailbox mismatch')
        self.inferences=m[5]
        result=dict(backend='physical-fpga',sample=self.sequence,new_prediction=computed,
                    service_cycles=m[1],feature_cycles=m[3],network_cycles=m[4])
        if computed:
            if m[8]!=1 or m[9]!=self.sequence:raise RuntimeError('Output invalid or stale')
            scores=[v if v<0x80000000 else v-0x100000000 for v in t.read_words(self.address('output_scores'),6)]
            if m[6]!=scores.index(max(scores))+1:raise RuntimeError('FPGA label/score mismatch')
            result.update(label=m[6],activity=LABELS[m[6]-1],scores=scores)
            if details:
                f=struct.pack('<16I',*t.read_words(self.address('feature_input'),16))
                h=struct.pack('<8I',*t.read_words(self.address('hidden_output'),8))
                result.update(features=list(struct.unpack('<64b',f)),hidden=list(h))
        result['transaction_ms']=(time.perf_counter()-started)*1000
        return result


def replay(board,package):
    fixture=json.loads((package/'replay160.json').read_text());expected=iter(fixture['frames']);count=0;maximum=0
    for raw in fixture['raw']:
        result=board.step(raw,details=True);maximum=max(maximum,result['transaction_ms'])
        if result['new_prediction']:
            ref=next(expected)
            for key in ('features','hidden','scores','label'):
                if result[key]!=ref[key]:raise RuntimeError('Board replay mismatch: '+key)
            count+=1;print(json.dumps(result),flush=True)
    if count!=3:raise RuntimeError('Expected three inferences')
    print(json.dumps(dict(passed=True,backend='physical-fpga',samples=160,inferences=count,
        all_tensors_match=True,max_transaction_ms=maximum,real_time_50hz_verified=False)),flush=True)


def phone(board,args):
    sys.path.insert(0,str(ROOT/'model/sensor_distilled'))
    from phone_input import PhoneReader
    from wifi_input import WifiAppPhoneReader
    from integer_features import encode
    from calibration import StandingCalibration
    assets=args.package/'android'
    class KitWifiReader(WifiAppPhoneReader):
        def prepare(self):
            self.device=self.usb_device()
            self.app_manifest=json.loads((assets/'sensor-stream-app.json').read_text())
            if not self.command('shell','pm','path','org.chipdesign.sensorstream').stdout.startswith('package:'):
                raise RuntimeError('Install the supplied approved sensor APK first; this script never installs apps')
    cls=KitWifiReader if args.source=='phone-wifi' else PhoneReader
    reader=cls(args.adb or assets/'platform-tools/adb.exe',assets/'sensor-reader.zip')
    calibration=StandingCalibration.load(args.calibration) if args.calibration else None
    reader.start();end=time.monotonic()+args.seconds;last=None;maximum=0
    try:
        while time.monotonic()<end:
            try:event=reader.events.get(timeout=.5)
            except queue.Empty:continue
            kind=event.get('kind')
            if kind=='error':raise RuntimeError(event['message'])
            if kind=='reset':raise RuntimeError('Source gap: '+event['message']+'; restart session after source recovers')
            if kind!='sample':
                if kind=='status':print(json.dumps(event,ensure_ascii=False),flush=True)
                continue
            if time.perf_counter()-event['host_received_at']>.2:raise RuntimeError('FPGA link backlog >200ms; improve link throughput before real-time demo')
            if last is not None and event['time_s']-last>.06:raise RuntimeError('Input timestamp gap')
            last=event['time_s'];raw=encode(event['axes'])
            if calibration is not None:raw=calibration.apply_q8(raw)
            result=board.step([int(v) for v in raw]);maximum=max(maximum,result['transaction_ms'])
            if result['new_prediction']:print(json.dumps(result,ensure_ascii=False),flush=True)
        print(json.dumps(dict(backend='physical-fpga',samples=board.sequence,inferences=board.inferences,
            max_transaction_ms=maximum,scope='Live trial; inspect worst-case link latency and source gaps separately')),flush=True)
    finally:reader.close()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--package',type=Path,required=True)
    p.add_argument('--source',choices=('replay','phone-usb','phone-wifi'),default='replay')
    p.add_argument('--host',default='127.0.0.1');p.add_argument('--port',type=int,default=6666)
    p.add_argument('--timeout',type=float,default=30);p.add_argument('--seconds',type=float,default=60)
    p.add_argument('--adb',type=Path);p.add_argument('--calibration',type=Path)
    args=p.parse_args();target=OpenOcdTarget(args.host,args.port)
    if args.seconds<=0 or args.timeout<=0:p.error('Durations must be positive')
    board=SensorBoard(target,args.package,args.timeout)
    try:
        target.preflight(args.timeout);board.boot()
        if args.source=='replay':replay(board,args.package)
        else:phone(board,args)
    finally:
        for error in target.cleanup():print(error,file=sys.stderr)


if __name__=='__main__':main()
