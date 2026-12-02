"""Export the frozen six-class board handoff outside Git; no FPGA access."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'model/sensor_distilled')]
from fpga.workspace import external


def export(out):
    import numpy as np
    from integer_features import encode
    from live_pc import LiveEngine
    from rtl_runtime import RtlProcess
    out=external(out);out.mkdir(parents=True,exist_ok=False)
    assets=ROOT/'tools/local';meta=json.loads((assets/'desktop_rtl/firmware.json').read_text())
    blob=(assets/'desktop_rtl/firmware.bin').read_bytes()
    if len(blob)!=8192 or hashlib.sha256(blob).hexdigest()!=meta['firmware_sha256']:raise ValueError('Firmware identity mismatch')
    for name in ('runtime.c','start.S','runtime.ld'):
        if hashlib.sha256((ROOT/'model/sensor_distilled'/name).read_bytes()).hexdigest()!=meta['generated_sha256'][name]:
            raise ValueError('Resident firmware source changed: '+name)
    for name in ('firmware.bin','firmware.json','rtl_manifest.json'):shutil.copyfile(assets/'desktop_rtl'/name,out/name)
    # Preserve source and image digests without disclosing a private SSH alias.
    public_meta=dict(meta)
    if 'build_host' in public_meta:public_meta['build_host']='external-build-host'
    (out/'firmware.json').write_text(json.dumps(public_meta,indent=2)+'\n',encoding='utf-8')
    with np.load(ROOT/'model/sensor_distilled/export6/replay.npz') as z:raw=encode(z['samples'][:160])
    reference=LiveEngine();rtl=RtlProcess();frames=[]
    try:
        for i,row in enumerate(raw):
            actual=rtl.step(row);expected=reference.push(row.astype(float)/256,i/50)['prediction']
            if actual['new_prediction']:
                for key in ('features','hidden','scores','label'):
                    if actual[key]!=expected[key]:raise RuntimeError('Reference/RTL mismatch')
                frames.append({k:actual[k] for k in ('features','hidden','scores','label')})
    finally:rtl.close()
    if len(frames)!=3:raise RuntimeError('Expected three fixture frames')
    (out/'replay160.json').write_text(json.dumps(dict(source='Public HAPT; expected tensors captured from current SoC RTL and compared with integer reference',raw=raw.tolist(),frames=frames),indent=2)+'\n')
    files=['DEMO.md','fpga/sensor_demo.py','fpga/firmware_batch.py','fpga/workspace.py',
           'fpga/SENSOR_DEMO.md','fpga/SENSOR_DEMO_INTERFACE.md','model/sensor_distilled/DEMO_TUTORIAL.md',
           'fpga/config/board.json','fpga/config/cv32e40p.cfg','fpga/src/fpga_top.xdc']
    files+=['model/sensor_distilled/'+name for name in ('phone_input.py','wifi_input.py','app_paths.py','integer_features.py','calibration.py','standing_reference.json','export6/weights_int8.npz','android/SensorStream.java')]
    for name in files:
        target=out/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/name,target)
    android=out/'android';android.mkdir()
    for name in ('sensor-reader.zip','sensor-reader.json','sensor-stream-app.apk','sensor-stream-app.json'):
        shutil.copyfile(assets/'android'/name,android/name)
    for name in ('adb.exe','AdbWinApi.dll','AdbWinUsbApi.dll','NOTICE.txt'):
        target=android/'platform-tools'/name;target.parent.mkdir(exist_ok=True)
        if (assets/'android/platform-tools'/name).exists():shutil.copyfile(assets/'android/platform-tools'/name,target)
    (out/'README.md').write_text('# 六轴识别 Demo 运行包\n\n首次接手请读[操作入口](DEMO.md)。\n\n- [电脑图形 Demo 部署](model/sensor_distilled/DEMO_TUTORIAL.md)：桌面 EXE 与校验清单另行交付。\n- [FPGA 从零接入](fpga/SENSOR_DEMO.md)：包含工具安装、硬件构建、接线、验板和手机输入。\n\n将本目录放到 `C:\\work\\sensor_demo` 后按教程执行。FPGA bitstream、Vivado、OpenOCD 单独准备；该次传感器 Demo 尚待实板验收。\n',encoding='utf-8')
    hashes={p.relative_to(out).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in out.rglob('*') if p.is_file()}
    (out/'delivery.json').write_text(json.dumps(dict(firmware_sha256=meta['firmware_sha256'],classes=6,files=hashes,
        fixture_rtl_verified=True,physical_fpga_verified=False,contains_personal_calibration=False),indent=2)+'\n')
    print('EXPORTED',out,flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',type=Path,required=True)
    export(p.parse_args().out)
