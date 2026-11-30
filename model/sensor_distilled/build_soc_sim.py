"""Build a native executable from the current full SoC RTL (no arithmetic model)."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

ROOT=Path(__file__).resolve().parents[2]


def build(verilator,include,cxx,out,firmware=None):
    out=Path(out).resolve();obj=out/'obj';obj.mkdir(parents=True,exist_ok=True)
    if firmware is not None:
        package=Path(firmware).resolve();meta=json.loads((package/'manifest.json').read_text())
        if meta.get('classes')!=6:raise ValueError('Desktop RTL requires the six-class firmware')
        blob=(package/'firmware.bin').read_bytes()
        if len(blob)!=8192 or hashlib.sha256(blob).hexdigest()!=meta['firmware_sha256']:
            raise ValueError('Firmware size/SHA mismatch')
        for name in ('runtime.c','start.S','runtime.ld'):
            if hashlib.sha256((ROOT/'model/sensor_distilled'/name).read_bytes()).hexdigest()!=meta['generated_sha256'][name]:
                raise ValueError('Firmware source changed: '+name)
        meta['model_sha256']=hashlib.sha256((ROOT/'model/sensor_distilled/export6/weights_int8.npz').read_bytes()).hexdigest()
        shutil.copyfile(package/'firmware.bin',out/'firmware.bin')
        (out/'firmware.json').write_text(json.dumps(meta,indent=2)+'\n')
    if not (out/'firmware.json').exists():
        raise ValueError('Build the sensor firmware first and pass --firmware <directory>')
    env=dict(os.environ,VERILATOR_ROOT=str(Path(include).parent),
             PATH=str(Path(cxx).parent)+os.pathsep+os.environ['PATH'])
    command=[str(verilator),'--cc','-DCOMMON_CELLS_ASSERTS_OFF','-Wno-fatal','-Wno-BLKANDNBLK',
             '--top-module','soc_sensor_bridge','-f','rtl/filelist.f','test/int8/soc_sensor_bridge.sv',
             '--Mdir',str(obj),'--output-split','0','--output-split-cfuncs','0']
    with (out/'verilate.log').open('w') as log:
        subprocess.run(command,cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
    sources=list(obj.glob('*.cpp'))+[Path(include)/'verilated.cpp',ROOT/'test/int8/soc_sensor_host.cpp']
    def compile(source):
        target=obj/(source.stem+'.o')
        args=[str(cxx),'-O3','-std=c++17','-I'+str(obj),'-I'+str(include),'-I'+str(Path(include)/'vltstd'),
              '-c',str(source),'-o',str(target)]
        r=subprocess.run(args,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        if r.returncode:raise RuntimeError(r.stdout.decode(errors='replace'))
        return target
    with ThreadPoolExecutor(max_workers=4) as pool:objects=list(pool.map(compile,sources))
    subprocess.run([str(cxx),'-static',*[str(p) for p in objects],'-o',str(out/'soc_sensor.exe')],env=env,check=True)
    files=[]
    for line in (ROOT/'rtl/filelist.f').read_text().splitlines():
        if line and not line.startswith(('+','//')):files.append(ROOT/line)
    files+=list((ROOT/'rtl/include').rglob('*.svh'))+[ROOT/'rtl/filelist.f',ROOT/'test/int8/soc_sensor_bridge.sv',ROOT/'test/int8/soc_sensor_host.cpp']
    manifest=dict(backend='soc-rtl',tool=subprocess.check_output([str(verilator),'--version'],env=env,text=True).strip(),
        scope='Current full SoC RTL, Debug SBA boundary; untimed two-state functional simulation; no gate/SDF or physical JTAG claim',
        compatibility_flags=['COMMON_CELLS_ASSERTS_OFF','Wno-BLKANDNBLK'],
        source_sha256={p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
        executable_sha256=hashlib.sha256((out/'soc_sensor.exe').read_bytes()).hexdigest())
    (out/'rtl_manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print('Built actual SoC RTL executable:',out/'soc_sensor.exe',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--verilator',type=Path,default=Path('C:/oss-cad-suite/oss-cad-suite/bin/verilator_bin.exe'))
    p.add_argument('--include',type=Path,default=Path('C:/oss-cad-suite/oss-cad-suite/share/verilator/include'))
    p.add_argument('--cxx',type=Path,default=Path('C:/msys64/mingw64/bin/g++.exe'))
    p.add_argument('--out',type=Path,default=ROOT/'tools/local/desktop_rtl')
    p.add_argument('--firmware',type=Path,help='Directory produced by run_onchip.py; required on a clean checkout')
    a=p.parse_args();build(a.verilator,a.include,a.cxx,a.out,a.firmware)
