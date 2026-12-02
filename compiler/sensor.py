"""Build a model-specific freestanding RV32IMC raw sensor firmware, unchanged RTL.

The C compiler may run on the user's explicitly configured SSH build host.
Generated artifacts stay in the requested directory, outside source folders.
"""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import uuid

import numpy as np

from .runtime import BASE,ROOT,source_hashes


def header(package,mult,bias):
    first,activation,last=package.nodes
    classes=last['qweight'].shape[0]
    if first['qweight'].shape!=(32,64) or last['qweight'].shape!=(classes,32) or classes not in (6,12) or activation['op']!='relu':
        raise ValueError('This model frontend requires 64->32->6/12 with ReLU')
    qw=last['qweight']
    from .runtime import pack_layer,Layer
    w1=pack_layer(Layer(first['qweight'].tolist(),first['qbias'].tolist()))[0]
    w2=bytes(int(qw[g*6+o,k])&255 for g in range(classes//6) for k in range(32) for o in range(6))
    if first['accumulator_bound']>=(1<<21) or np.max(np.abs(last['qbias'].astype(np.int64))+127*np.abs(qw.astype(np.int64)).sum(1))>=(1<<21):
        raise ValueError('Native INT22 accumulation could overflow')
    ratio=package.graph['tensors'][package.graph['input']]['scale']*first['weight_scale']/package.graph['tensors'][activation['name']]['scale']
    for shift in range(31,-1,-1):
        multiplier=int(round(ratio*(1<<shift)))
        if 0<multiplier<=65535:break
    arrays=[('int8_t','fc1_weights',np.frombuffer(w1,dtype=np.int8),True),
            ('int8_t','fc2_weights',np.frombuffer(w2,dtype=np.int8),True),
            ('int32_t','fc1_bias',first['qbias'],True),('int32_t','fc2_bias',last['qbias'],True),
            ('int32_t','norm_mult',mult,True),('int32_t','norm_bias',bias,True)]
    text=['/* Generated model data; no golden feature or output values. */']
    for typ,name,values,const in arrays:
        text.append('static %s%s %s[%d] __attribute__((aligned(8))) = {%s};' %
                    ('const ' if const else '',typ,name,len(values),','.join(str(int(v)) for v in values)))
    text+=['#define NATIVE_MULT %d'%multiplier,'#define NATIVE_SHIFT %d'%shift,
           '#define CLASS_COUNT %d'%classes,'#define NATIVE_GROUPS %d'%(classes//6)]
    return '\n'.join(text)+'\n'


def build(package,mult,bias,directory,*,host='compute-server'):
    directory=Path(directory).resolve();directory.mkdir(parents=True,exist_ok=False)
    for name in ('runtime.c','start.S','runtime.ld'):
        (directory/name).write_bytes((ROOT/'model/sensor_distilled'/name).read_bytes())
    (directory/'model_params.h').write_bytes(header(package,mult,bias).encode())
    # Fixed project-owned remote path; no user data are inserted into shell code.
    remote='advanced_chip_study_sensor_distilled/cpu_build/'+uuid.uuid4().hex[:12]
    def run(cmd):
        r=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,check=False)
        if r.returncode: raise RuntimeError(r.stdout.decode(errors='replace'))
        return r.stdout.decode(errors='replace')
    run(['ssh',host,'mkdir -p ~/'+remote])
    for name in ('runtime.c','start.S','runtime.ld','model_params.h'):
        run(['scp',str(directory/name),host+':'+remote+'/'+name])
    command='cd ~/'+remote+' && clang --target=riscv32-unknown-elf -march=rv32imc_zicsr -mabi=ilp32 -Oz -ffreestanding -fno-builtin -fno-strict-aliasing -msmall-data-limit=0 -nostdlib -Wl,-T,runtime.ld -Wl,-Map,runtime.map start.S runtime.c -o runtime.elf && llvm-nm -S --defined-only runtime.elf > symbols.txt'
    log=run(['ssh',host,command]);(directory/'build.log').write_text(log)
    for name in ('runtime.elf','runtime.map','symbols.txt'):
        run(['scp',host+':'+remote+'/'+name,str(directory/name)])
    elf=(directory/'runtime.elf').read_bytes()
    if elf[:5]!=b'\x7fELF\x01': raise ValueError('Expected ELF32')
    phoff=struct.unpack_from('<I',elf,28)[0];phsize,phnum=struct.unpack_from('<HH',elf,42)
    image=bytearray(8192)
    for i in range(phnum):
        kind,off,addr,_,size,memsize,_,_=struct.unpack_from('<8I',elf,phoff+i*phsize)
        if kind!=1:continue
        if not BASE<=addr or addr+memsize>BASE+8192:raise ValueError('ELF exceeds physical SRAM')
        image[addr-BASE:addr-BASE+size]=elf[off:off+size]
    symbols={}
    for line in (directory/'symbols.txt').read_text().splitlines():
        words=line.split()
        if len(words)==4: symbols[words[3]]=dict(address=int(words[0],16),bytes=int(words[1],16))
        elif len(words)==3: symbols[words[2]]=dict(address=int(words[0],16),bytes=0)
    for key in ('sensor_sample','feature_input','output_scores','hidden_output','history','fc1_weights','fc2_weights','__bss_end','__stack_bottom'):
        if key not in symbols:raise ValueError('Missing firmware symbol '+key)
    image[symbols['__stack_bottom']['address']-BASE:symbols['__stack_top']['address']-BASE]=b'\xa5'*256
    native_mult=int((directory/'model_params.h').read_text().split('#define NATIVE_MULT ')[1].splitlines()[0])
    native_shift=int((directory/'model_params.h').read_text().split('#define NATIVE_SHIFT ')[1].splitlines()[0])
    classes=package.nodes[-1]['qweight'].shape[0]
    meta=dict(target='sensor-native-q8-v1',classes=classes,input_scale=package.graph['tensors'][package.graph['input']]['scale'],input='six INT16 Q8 values per request',sample_hz=50,window=128,hop=16,
        fc_npu_starts=classes//6,symbols=symbols,free_bytes=symbols['__stack_bottom']['address']-symbols['__bss_end']['address'],stack_bytes=256,
        native_mult=native_mult,native_shift=native_shift,stored_weight_bytes=2048+classes*32,weight_dma_bytes_per_inference=2240*(classes//6),
        integer_contract='Q8 raw -> Q12 integer features -> ties-even affine INT8 -> native one-step UINT16 requant+ReLU -> %d native 6-output INT22 score groups; '%(classes//6)+('NPU argmax' if classes==6 else 'global argmax on CPU'),
        source_sha256=source_hashes(),firmware_sha256=hashlib.sha256(image).hexdigest(),
        compiler='clang RV32IMC_Zicsr -Oz freestanding, no floating point',build_host=host)
    meta['generated_sha256']={name:hashlib.sha256((directory/name).read_bytes()).hexdigest()
                              for name in ('runtime.c','start.S','runtime.ld','model_params.h','runtime.elf')}
    for name in ('runtime.c','start.S','runtime.ld','integer_features.py'):
        path=ROOT/'model/sensor_distilled'/name;meta['source_sha256'][path.relative_to(ROOT).as_posix()]=hashlib.sha256(path.read_bytes()).hexdigest()
    (directory/'firmware.bin').write_bytes(image)
    (directory/'firmware.hex').write_text(''.join('%08x\n'%v for v in struct.unpack('<2048I',image)))
    (directory/'manifest.json').write_text(json.dumps(meta,indent=2)+'\n')
    return meta


def simulate(directory,raw_samples,frames,*,vsim='vsim',timeout=14400,prepare_only=False):
    """One complete six-axis sample per request. All features computed by CPU."""
    import csv
    import re
    from .sim import words,execute
    directory=Path(directory).resolve();meta=json.loads((directory/'manifest.json').read_text())
    for name,digest in meta['source_sha256'].items():
        if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=digest:raise ValueError('Source changed: '+name)
    raw_samples=np.asarray(raw_samples)
    if raw_samples.dtype!=np.int16 or raw_samples.ndim!=2 or raw_samples.shape[1]!=6 or len(raw_samples)<160:
        raise ValueError('At least 160 complete INT16 raw samples required')
    if np.any(np.abs(raw_samples.astype(np.int32))>4095):raise ValueError('Raw samples out of range')
    work=directory/'simulation';work.mkdir(exist_ok=False)
    image=(directory/'firmware.bin').read_bytes()
    if hashlib.sha256(image).hexdigest()!=meta['firmware_sha256']:raise ValueError('Image identity mismatch')
    (work/'firmware.hex').write_bytes((directory/'firmware.hex').read_bytes())
    symbols=meta['symbols'];address=lambda name:symbols[name]['address']
    protected=np.zeros(8192,dtype=np.uint8)
    protected[:address('__bss_start')-BASE]=1
    protected[address('__bss_end')-BASE:address('__stack_bottom')-BASE]=1
    words(work/'protect.hex',[sum(int(protected[i+j])<<j for j in range(4)) for i in range(0,8192,4)])
    classes=meta.get('classes',12)
    config=[len(raw_samples),address('sensor_sample'),address('feature_input'),address('hidden_output'),address('output_scores'),
            address('history'),address('__stack_bottom'),address('__stack_top'),400000,0,0,0,address('fc1_weights'),address('fc2_weights'),classes,classes//6]
    words(work/'config.hex',config)
    words(work/'samples.hex',struct.unpack('<%dI'%(raw_samples.size//2),raw_samples.astype('<i2').tobytes()))
    expected=[]
    for feature,hidden,scores in frames:
        expected.extend(struct.unpack('<16I',feature.tobytes()))
        expected.extend(struct.unpack('<8I',hidden.tobytes()))
        expected.extend(int(v)&0xffffffff for v in scores)
        expected.append(int(np.argmax(scores))+1)
    if len(expected)//(25+classes)!=(len(raw_samples)-128)//16+1:raise ValueError('Reference frame count mismatch')
    words(work/'expected.hex',expected)
    sources=[]
    for line in (ROOT/'rtl/filelist.f').read_text().splitlines():
        line=line.strip()
        if line and not line.startswith('//'):
            sources.append('+incdir+'+(ROOT/line[8:]).as_posix() if line.startswith('+incdir+') else (ROOT/line).as_posix())
    tb=ROOT/'test/int8/tb_sensor_raw.sv';sources.append(tb.as_posix())
    (work/'soc.f').write_text('\n'.join(sources)+'\n')
    (work/'run.do').write_text('onerror {quit -code 1}\nonbreak {resume}\nvlib work\nvmap work work\nvlog -sv -f soc.f\nvsim -suppress 12110 -onfinish stop work.tb_sensor_raw\nrun -all\nquit -code 0\n')
    if prepare_only:return dict(prepared=True,primary_samples=len(raw_samples),primary_inferences=len(frames))
    text,seconds=execute([vsim,'-c','-do','do run.do'],work,'soc.log',timeout)
    match=re.search(r'RAW_SENSOR_PASS ([^\r\n]+)',text)
    if not match:raise RuntimeError('Missing full raw sensor PASS')
    with (work/'raw_cycles.csv').open() as handle:rows=[{k:int(v) for k,v in r.items()} for r in csv.DictReader(handle)]
    expected_count=len(frames)+3
    if len(rows)!=expected_count:raise RuntimeError('Incomplete raw stream')
    result=dict(passed=True,counters={k:int(v) for k,v in re.findall(r'(\w+)=(\d+)',match[1])},
                primary_samples=len(raw_samples),primary_inferences=len(frames),measured=rows,elapsed_seconds=seconds,
                firmware_sha256=meta['firmware_sha256'],raw_input_sha256=hashlib.sha256(raw_samples.tobytes()).hexdigest(),
                testbench_sha256=hashlib.sha256(tb.read_bytes()).hexdigest(),
                scope=f'Full SoC raw INT16 sample ingress; CPU sliding window, integer features and normalization; {classes//6} native NPU execution(s) with no padding; SBA readback of every feature, hidden value and INT22 score; compressed idle, 20MHz sample deadline checked')
    (directory/'raw_result.json').write_text(json.dumps(result,indent=2)+'\n')
    return result


def verilate(directory,*,host='compute-server',timeout=14400):
    """Cross-check 160 raw samples, then the full record, using identical RTL/TB.

    Requires a project-local Verilator installation on the requested host.
    This is functional two-state RTL simulation, not gate-level/SDF evidence.
    """
    import csv
    import re
    import tarfile
    from .sim import execute
    directory=Path(directory).resolve();work=directory/'simulation'
    meta=json.loads((directory/'manifest.json').read_text())
    for name,digest in meta['source_sha256'].items():
        if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=digest:raise ValueError('Source changed: '+name)
    remote='advanced_chip_study_sensor_distilled/rtl_validation/'+uuid.uuid4().hex[:12]
    sources=(ROOT/'rtl/filelist.f').read_text().splitlines()+['test/int8/tb_sensor_raw.sv']
    (directory/'sources.f').write_text('\n'.join(sources)+'\n')
    script='''set -eu
tool="$HOME/advanced_chip_study_sensor_distilled/tools/verilator_install/bin/verilator"
tar -xf snapshot.tar
"$tool" --version > tool_version.txt
if ! "$tool" --binary --timing --assert -Wno-fatal -j 4 --top-module tb_sensor_raw -f sources.f --Mdir obj_dir > build.log 2>&1; then tail -80 build.log;exit 1;fi
cd run
cp config.hex full_config.hex
sed '1s/.*/000000a0/' full_config.hex > config.hex
../obj_dir/Vtb_sensor_raw > smoke.log 2>&1
cp raw_cycles.csv smoke_cycles.csv
cp full_config.hex config.hex
../obj_dir/Vtb_sensor_raw > full.log 2>&1
'''
    (directory/'run_fast.sh').write_bytes(script.encode())
    archive=directory/'snapshot.tar'
    with tarfile.open(archive,'w') as tar:
        tar.add(ROOT/'rtl',arcname='rtl')
        tar.add(ROOT/'test/int8/tb_sensor_raw.sv',arcname='test/int8/tb_sensor_raw.sv')
        tar.add(directory/'sources.f',arcname='sources.f')
        for name in ('config.hex','firmware.hex','protect.hex','samples.hex','expected.hex'):
            tar.add(work/name,arcname='run/'+name)
    execute(['ssh',host,'mkdir -p ~/'+remote],directory,'remote_mkdir.log',60)
    for name in ('snapshot.tar','run_fast.sh'):
        execute(['scp',str(directory/name),host+':'+remote+'/'+name],directory,'upload_'+name+'.log',180)
    _,seconds=execute(['ssh',host,'cd ~/'+remote+' && sh run_fast.sh'],directory,'remote_run.log',timeout)
    for name in ('build.log','tool_version.txt','run/smoke.log','run/smoke_cycles.csv','run/full.log','run/raw_cycles.csv'):
        execute(['scp',host+':'+remote+'/'+name,str(directory/Path(name).name)],directory,'fetch_'+Path(name).name+'.log',180)
    text=(directory/'full.log').read_text();match=re.search(r'RAW_SENSOR_PASS ([^\r\n]+)',text)
    if not match or re.search(r'%Error|Assertion failed|\$fatal',text):raise RuntimeError('Remote raw RTL failed')
    with (directory/'raw_cycles.csv').open() as handle:rows=[{k:int(v) for k,v in r.items()} for r in csv.DictReader(handle)]
    count=int((work/'config.hex').read_text().splitlines()[0],16);frames=(count-128)//16+1
    if len(rows)!=frames+3:raise RuntimeError('Incomplete full record')
    result=dict(passed=True,primary_samples=count,primary_inferences=frames,measured=rows,
        counters={k:int(v) for k,v in re.findall(r'(\w+)=(\d+)',match[1])},elapsed_seconds=seconds,
        tool_version=(directory/'tool_version.txt').read_text().strip(),remote_directory=remote,
        firmware_sha256=meta['firmware_sha256'],testbench_sha256=hashlib.sha256((ROOT/'test/int8/tb_sensor_raw.sv').read_bytes()).hexdigest(),
        scope='Identical full SoC RTL and raw sensor testbench on Verilator; two-state functional simulation, no gate-level/SDF claim')
    (directory/'raw_result.json').write_text(json.dumps(result,indent=2)+'\n')
    return result
