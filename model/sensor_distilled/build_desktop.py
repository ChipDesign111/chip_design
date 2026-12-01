"""Package a portable Windows EXE with the actual compiled SoC RTL backend."""
import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(HERE))


def build(out):
    work=ROOT/'tools/local/desktop_package';stage=work/'assets'
    stage.mkdir(parents=True,exist_ok=True)
    model=stage/'export6';model.mkdir(exist_ok=True)
    with np.load(HERE/'export6/deployment.npz') as z:
        np.savez_compressed(model/'normalization.npz',mean=z['mean'],std=z['std'])
    shutil.copyfile(HERE/'export6/weights_int8.npz',model/'weights_int8.npz')
    from live_pc import LiveEngine
    from integer_features import encode
    with np.load(HERE/'export6/replay.npz') as z:raw=encode(z['samples'][:160])
    engine=LiveEngine();frames=[]
    for i,sample in enumerate(raw):
        result=engine.push(sample.astype(float)/256,i/50)
        if result['prediction'] is not None:frames.append(result['prediction'])
    np.savez_compressed(stage/'desktop_selftest.npz',raw=raw,
        **{k:np.asarray([r[k] for r in frames]) for k in ('features','hidden','scores')})
    for filename in ('six_results.json','standing_reference.json','windows_sensors.ps1'):
        shutil.copyfile(HERE/filename,stage/filename)
    (stage/'android').mkdir(exist_ok=True)
    shutil.copyfile(HERE/'android/SensorStream.java',stage/'android/SensorStream.java')
    android=stage/'tools/android';(android/'platform-tools').mkdir(parents=True,exist_ok=True)
    for filename in ('sensor-reader.zip','sensor-reader.json','sensor-stream-app.json'):
        shutil.copyfile(ROOT/'tools/local/android'/filename,android/filename)
    for filename in ('adb.exe','AdbWinApi.dll','AdbWinUsbApi.dll','NOTICE.txt'):
        source=ROOT/'tools/local/android/platform-tools'/filename
        if source.exists():shutil.copyfile(source,android/'platform-tools'/filename)
    rtl=stage/'tools/desktop_rtl';rtl.mkdir(parents=True,exist_ok=True)
    for filename in ('soc_sensor.exe','firmware.bin','firmware.json','rtl_manifest.json'):
        shutil.copyfile(ROOT/'tools/local/desktop_rtl'/filename,rtl/filename)
    command=[sys.executable,'-m','PyInstaller','--noconfirm','--onefile','--windowed',
             '--name','SensorHAR_RTL','--distpath',str(work/'dist'),'--workpath',str(work/'build'),
             '--specpath',str(work),'--paths',str(HERE),'--add-data',str(stage)+':.',
             '--exclude-module','torch','--exclude-module','matplotlib',str(HERE/'desktop_entry.py')]
    with (work/'pyinstaller.log').open('w',encoding='utf-8') as log:
        subprocess.run(command,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True)
    executable=work/'dist/SensorHAR_RTL.exe'
    report=work/'packaged_selftest.json'
    subprocess.run([str(executable),'--self-test',str(report)],check=True,timeout=120)
    result=json.loads(report.read_text())
    if not result['passed']:raise RuntimeError('Packaged RTL self-test failed')
    out=Path(out).resolve();out.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(executable,out)
    metadata=dict(passed=True,backend='soc-rtl',pyinstaller=importlib.metadata.version('pyinstaller'),
        executable=str(out),bytes=out.stat().st_size,sha256=hashlib.sha256(out.read_bytes()).hexdigest(),
        cryptography=importlib.metadata.version('cryptography'),
        selftest=result,source_sha256={p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
            for p in [HERE/name for name in ('live_pc.py','rtl_runtime.py','calibration.py','phone_input.py',
                                             'wifi_input.py','desktop_entry.py','app_paths.py','integer_features.py')]})
    out.with_suffix('.json').write_text(json.dumps(metadata,indent=2)+'\n',encoding='utf-8')
    print('BUILT_AND_RTL_TESTED',out,'bytes',out.stat().st_size,flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out',type=Path,default=ROOT/'tools/local/desktop_dist/SensorHAR_RTL.exe')
    build(p.parse_args().out)
