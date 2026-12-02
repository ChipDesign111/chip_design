#!/usr/bin/env python3
"""Fresh isolated gate/SDF simulation of an existing completed EDA version."""
import argparse
from datetime import datetime
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tarfile
import remote

ROOT=Path(__file__).resolve().parents[1]
DIST=ROOT/'eda/dist'

def html_page(markdown):
    spec=importlib.util.spec_from_file_location('postsim_renderer',ROOT/'eda/server/tools/workspace.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return '<!doctype html><meta charset="utf-8"><title>SDF后仿</title><style>body{font-family:sans-serif;max-width:1100px;margin:32px auto;padding:24px;line-height:1.8}table{border-collapse:collapse}td{border:1px solid #ccd;padding:8px}pre{white-space:pre-wrap;overflow-wrap:anywhere}p,code{overflow-wrap:anywhere}</style>'+module.render_markdown(markdown)

def build_firmware(directory):
    """Build legacy HAR, dynamic RAW, prepacked and paired-benchmark cases."""
    sys.path.insert(0,str(ROOT/'test/int8'))
    from firmware import build as build_legacy
    from generic_firmware import build as build_generic
    from generic_runtime import TILE_N, tiles
    from har_benchmark import build as build_har_benchmark
    from optimized_firmware import build as build_optimized
    from run_gemv_benchmark import cases as benchmark_cases
    from run_generic_soc import fixtures

    directory.mkdir(parents=True)
    reset_sweep=[]
    for seed in list(range(10000,10006))+[1,3,5,7,9,11,13,15,17,19]:
        p=directory/str(seed);p.mkdir();build_legacy(p,seed)
        name='firmware.hex' if seed==10000 else 'firmware_%d.hex'%seed
        (directory/name).write_bytes((p/'firmware.hex').read_bytes())
        if seed!=10000:reset_sweep.append(name)

    raw_fixture=next(item for item in fixtures() if item[0]=='tail_33x65')
    fixture,layers,inputs=raw_fixture
    if len(layers)!=1:raise ValueError('RAW post-sim fixture must contain one layer')
    raw_directory=directory/('raw_'+fixture)
    metadata=build_generic(raw_directory,layers,inputs,backend='raw',benchmark=True)
    raw_file='raw_'+fixture+'.hex'
    (directory/raw_file).write_bytes((raw_directory/'firmware.hex').read_bytes())
    outputs=len(layers[0].weights)
    raw_reads=sum(min(TILE_N,outputs-nb) for nb,_,_,_ in tiles(outputs,len(inputs)))
    raw_cases=[{'name':'raw_tail_33x65','kind':'raw_dynamic','fixture':fixture,
                'firmware':raw_file,'tiles':metadata['tile_count'],
                'outputs':outputs,'inputs':len(inputs),'reads':raw_reads,
                'w1_base':metadata['work_address'],'dma_ranges':[],
                'backend':'raw','model_case':fixture,'benchmark':True}]

    # Fixed-weight image generation permutes complete 32x64 hardware blocks.
    # Cover no fringe, both fringes and an interleaved CPU->RAW->CPU sequence.
    benchmark_by_name={item[0]:item for item in benchmark_cases()}
    for case_name in ('full_32x64','tail_33x65','hybrid_layers'):
        name,case_layers,case_inputs=benchmark_by_name[case_name]
        target=directory/('optimized_'+name)
        meta=build_optimized(target,case_layers,case_inputs,benchmark=True)
        raw_dispatch=[item for item in meta.get('layer_dispatch',[])
                      if item.get('raw_tiles',0)]
        if not raw_dispatch or meta.get('tile_count',0)<=0:
            raise ValueError('Optimized RAW scenario has no complete hardware block: '+name)
        flat_name='raw_optimized_'+name+'.hex'
        (directory/flat_name).write_bytes((target/'firmware.hex').read_bytes())
        first=raw_dispatch[0]
        raw_cases.append({
            'name':'raw_optimized_'+name,'kind':'raw_optimized','fixture':name,
            'firmware':flat_name,'tiles':meta['tile_count'],
            'outputs':first['outputs'],'inputs':first['inputs'],
            'reads':32*meta['tile_count'],'w1_base':meta['work_address'],
            'dma_ranges':meta.get('dma_ranges',[]),
            'layer_dispatch':meta.get('layer_dispatch',[]),
            'backend':'optimized','model_case':name,'benchmark':True})

    soc_cases=[]
    for case_name in ('full_32x64','tail_33x65','hybrid_layers','three_layers'):
        name,cpu_layers,cpu_inputs=benchmark_by_name[case_name]
        cpu_directory=directory/('benchmark_cpu_'+name)
        build_generic(cpu_directory,cpu_layers,cpu_inputs,
                      backend='cpu',benchmark=True)
        cpu_file='soc_benchmark_cpu_'+name+'.hex'
        (directory/cpu_file).write_bytes((cpu_directory/'firmware.hex').read_bytes())
        soc_cases.append({'name':'benchmark_cpu_'+name,'kind':'cpu_only',
                          'firmware':cpu_file,'tiles':0,
                          'backend':'cpu','model_case':name,'benchmark':True,
                          'layer_dispatch':[]})

    # Exercise the paired speedup fixtures under SDF. This checks gate-level
    # function; it does not turn the 20ns SDF run into a new speedup claim.
    for backend in ('cpu','npu'):
        target=directory/('har_benchmark_'+backend)
        build_har_benchmark(target,seed=10000,batch=4,backend=backend)
        flat_name='soc_har_benchmark_'+backend+'_batch4.hex'
        (directory/flat_name).write_bytes((target/'firmware.hex').read_bytes())
        soc_cases.append({'name':'har_benchmark_'+backend+'_batch4',
                          'kind':'har_benchmark','firmware':flat_name,'tiles':0,
                          'backend':backend,'model_case':'har_seed10000_batch4',
                          'benchmark':True})

    generators={}
    for name in ('firmware.py','generic_firmware.py','generic_runtime.py',
                 'optimized_firmware.py','run_gemv_benchmark.py',
                 'har_benchmark.py','run_generic_soc.py'):
        path=ROOT/'test/int8'/name
        generators['test/int8/'+name]=hashlib.sha256(path.read_bytes()).hexdigest()
    manifest={
        'schema':3,
        'legacy':{'primary':'firmware.hex','gate_unit':'firmware.hex','reset_sweep':reset_sweep},
        'raw':raw_cases,
        'soc':soc_cases,
        'benchmark_protocol':{
            'address':0x80001fc0,
            'begin_word':1,
            'end_word':2,
            'timing':'accepted SRAM BEGIN to END stores; golden checks after END',
            'clock_period_ns':20
        },
        'generators':generators
    }
    (directory/'scenarios.json').write_text(json.dumps(manifest,indent=2)+'\n')
    return manifest

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=['run','status','fetch','timing'])
    parser.add_argument('--host',default='eda-server')
    parser.add_argument('--eda-upload',help='Completed physical upload; defaults to last_upload.json')
    parser.add_argument('--output',type=Path)
    parser.add_argument('--simulator',choices=['vcs','xcelium'],default='vcs')
    parser.add_argument('--upload',help='An existing isolated post-simulation upload for status/fetch/timing')
    parser.add_argument('--sdf-mode',choices=['tt','pvt-min','pvt-max','ff0-min'],default='tt')
    parser.add_argument('--timing-tag',default='native',help='Unique identifier for a fresh read-only timing report directory; retains earlier analysis')
    args=parser.parse_args()
    if args.command=='run':
        eda=remote.valid_upload(args.eda_upload or json.loads((DIST/'last_upload.json').read_text())['upload'])
        if not remote.status(args.host,eda)['ready']:raise ValueError('Physical EDA must be complete')
        firmware=DIST/('postsim_firmware_'+datetime.now().strftime('%Y%m%d_%H%M%S'))
        scenarios=build_firmware(firmware)
        subprocess.run([sys.executable,str(ROOT/'eda/package_server.py')],cwd=ROOT,check=True)
        parent=str(Path(eda).parent).replace('\\','/')
        name=datetime.now().strftime('%Y%m%d_%H%M%S')+'_postsim_'+args.simulator+'_'+args.sdf_mode+'_'+subprocess.check_output(['git','rev-parse','--short','HEAD'],cwd=ROOT).decode().strip()
        upload=remote.valid_upload(parent+'/'+name)
        remote.ssh(args.host,'set -e\nmkdir '+shlex.quote(upload)+'\n')
        remote.scp(args.host,[DIST/'chip_design_eda.tar.gz',DIST/'chip_design_eda.tar.gz.sha256'],upload+'/')
        public=str(Path(parent).parent).replace('\\','/')
        remote.scp(args.host,[ROOT/'eda/unpack.sh'],public+'/unpack.sh')
        remote.ssh(args.host,'bash '+shlex.quote(public+'/unpack.sh')+' '+shlex.quote(upload)+'\n',capture=False)
        raw_summary='\n'.join('- `%s`：%d 个 RAW tile、%d 次 RAW 数据读回' %
                              (raw['name'],raw['tiles'],raw['reads']) for raw in scenarios['raw'])
        soc_summary='\n'.join('- `%s`：%s' % (soc['name'],soc['kind'])
                              for soc in scenarios.get('soc',[]))
        guide='# 本次是已完成版图的后仿运行\n\n物理输入：`'+eda+'`。后仿目录：`'+upload+'`。不重新运行34步，原work不修改。\n\n本矩阵同时执行动态 RAW、预打包 RAW、成对 CPU benchmark 及 HAR 加速比固件的门级场景：\n\n'+raw_summary+'\n'+soc_summary+'\n\nRAW、CPU 与 HAR benchmark 都使用与前仿相同的 BEGIN/END marker。后仿额外报告门级 BEGIN→END 周期和 CPU/后端加速比；20 ns 是版后 SDF 约束，不把后仿墙钟时间当作频率签核。\n\n'+(ROOT/'eda/docs/后仿真操作指南.md').read_text(encoding='utf-8')
        ui=firmware/'gui';ui.mkdir();(ui/'README.md').write_text(guide,encoding='utf-8');(ui/'README.html').write_text(html_page(guide),encoding='utf-8')
        remote.scp(args.host,[ui/'README.md',ui/'README.html'],upload+'/')
        remote.scp(args.host,list(firmware.glob('*.hex'))+[firmware/'scenarios.json'],upload+'/configs/')
        remote.save(DIST/'last_postsim.json',{'host':args.host,'upload':upload,'eda_upload':eda,'simulator':args.simulator,'sdf_mode':args.sdf_mode})
        cmd='python3 -u deploy/server/postsim/run.py --eda-work '+shlex.quote(eda+'/work')+' --run-root '+shlex.quote(upload+'/postsim')+' --firmware '+shlex.quote(upload+'/configs/firmware.hex')+' --scenario-manifest '+shlex.quote(upload+'/configs/scenarios.json')+' --simulator '+args.simulator+' --sdf-mode '+args.sdf_mode
        print(remote.ssh(args.host,'set -e\nsource /etc/profile.d/eda.sh\ncd '+shlex.quote(upload)+'\nnohup '+cmd+' >logs/postsim.log 2>&1 < /dev/null &\necho $! >logs/postsim.pid\ncat logs/postsim.pid\n'))
        print('Postsim upload: '+upload);return
    state=json.loads((DIST/'last_postsim.json').read_text());upload=remote.valid_upload(args.upload or state['upload'])
    if args.command=='timing':
        # Run only after simulation, keeping heavy server tools sequential.
        bound=json.loads(remote.ssh(args.host,'cat '+shlex.quote(upload+'/postsim/input_manifest.json')+'\n'))['eda_work']
        if not isinstance(bound,str) or not bound.endswith('/work'):raise ValueError('Invalid simulation physical binding')
        eda=remote.valid_upload(bound[:-5])
        tool=ROOT/'eda/server/postsim/sram_timing.tcl'
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*',args.timing_tag):raise ValueError('Use an ASCII timing tag')
        output=upload+'/postsim/sram_timing'+('' if args.timing_tag=='native' else '_'+args.timing_tag)
        remote.ssh(args.host,'set -e\ntest -f '+shlex.quote(upload+'/postsim/results.json')+'\ntest ! -e '+shlex.quote(output)+'\nmkdir '+shlex.quote(output)+'\n')
        remote.scp(args.host,[tool],output+'/')
        driver='set eda_work {'+eda+'/work}\nset timing_output {'+output+'}\nsource {'+output+'/sram_timing.tcl}\n'
        local=DIST/'sram_timing_driver.tcl';local.write_text(driver,encoding='utf-8')
        remote.scp(args.host,[local],output+'/driver.tcl')
        print(remote.ssh(args.host,'set -e\nsource /etc/profile.d/eda.sh\ncd '+shlex.quote(output)+'\ninnovus -batch -files driver.tcl -log timing >tool.log 2>&1\ngrep SRAM_PORT_TIMING_REPORTED_NO_ECO tool.log\n'))
        remote.save(DIST/'last_sram_timing.json',{'upload':upload,'eda_upload':eda,'output':output,'script_sha256':remote.digest(tool)})
        print('Read-only SRAM timing reports: '+output);return
    if args.command=='status':
        script='''source /etc/profile.d/eda.sh
python3 - <<'PY'
from pathlib import Path
import json
p=Path(UPLOAD)
q=p/'postsim/results.json'
pid=int((p/'logs/postsim.pid').read_text())
live=Path('/proc/%d/cmdline'%pid)
running=live.exists() and b'postsim/run.py' in live.read_bytes()
logs=list((p/'postsim').glob('*/simulation.log'))
count=sum('FUNCTIONAL_PASS' in f.read_text(errors='replace') for f in logs)
plan=p/'postsim/run_plan.json'
print(json.dumps({'upload':str(p),'running':running,'functional_passes':count,
 'expected_cases':len(json.loads(plan.read_text())) if plan.is_file() else 3+len(list((p/'configs').glob('firmware_*.hex'))),
 'complete':q.exists(),'results':json.loads(q.read_text()) if q.exists() else None,
 'last_log':(p/'logs/postsim.log').read_text(errors='replace')[-2000:]}))
PY
'''.replace('UPLOAD',repr(upload))
        print(remote.ssh(args.host,script));return
    output=args.output
    if output is None:raise ValueError('fetch requires an empty --output directory')
    if output.exists() and any(output.iterdir()):raise ValueError('Use an empty output directory')
    output.mkdir(parents=True,exist_ok=True)
    # Version the evaluator in generated analysis space, leaving frozen deploy
    # and original simulation inputs unchanged. The report records its SHA.
    evaluator=upload+'/postsim/analysis_tools'
    remote.ssh(args.host,'set -e\nmkdir -p '+shlex.quote(evaluator)+'\n')
    remote.scp(args.host,[ROOT/'eda/server/postsim/collect.py'],evaluator+'/')
    remote.ssh(args.host,'set -e\nsource /etc/profile.d/eda.sh\npython3 '+shlex.quote(evaluator+'/collect.py')+' '+shlex.quote(upload+'/postsim')+'\n',capture=False)
    remote.scp(args.host,[upload+'/postsim/review.tar.gz',upload+'/postsim/review_manifest.json'],output,download=True)
    manifest=json.loads((output/'review_manifest.json').read_text())
    if remote.digest(output/'review.tar.gz')!=manifest['archive_sha256']:raise ValueError('Archive SHA mismatch')
    with tarfile.open(output/'review.tar.gz','r:gz') as tar:
        for member in tar.getmembers():
            if not member.isfile() or member.name not in manifest['files']:raise ValueError('Unsafe member')
            p=(output/member.name).resolve();p.relative_to(output.resolve());data=tar.extractfile(member).read()
            if hashlib.sha256(data).hexdigest()!=manifest['files'][member.name]:raise ValueError('File SHA mismatch')
            p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
    audit=json.loads((output/'audit.json').read_text());results=json.loads((output/'results.json').read_text())
    md='# SDF完整SoC后仿结果\n\n服务器：`'+upload+'`。本包'+str(len(manifest['files']))+'个文件已核验SHA。\n\n功能通过 '+str(sum(v['functional_pass'] for v in results.values()))+'/'+str(len(results))+'；回标error '+str(audit['annotation_errors'])+'，缺失实例 '+str(audit['missing_instances'])+'，缺失检查 '+str(audit['unmatched_timing_checks'])+'。\n\n工作窗口检查：'+str(audit['active_window_dynamic_timing_clean'])+'。原始复位事件及负IOPATH截零限制仍须查看，不等于全程无违规。\n\n- [完整审核](audit.json)\n- [全部功能结果](results.json)\n- [输入身份](input_manifest.json)\n- [回标原文](build/sdf.log)\n- [SDF运行](sdf_max/simulation.log)\n- [unit-delay功能对照](gate_unit/simulation.log)\n\n大网表、SDF、授权模型和编译数据库仅留服务器。本轮不宣称独立签核。\n'
    raw_cases=sorted(name for name in results if name.startswith('sdf_raw_'))
    other_cases=sorted(name for name,v in results.items()
                       if v.get('kind') in ('cpu_only','har_benchmark'))
    links=[]
    if raw_cases:
        links.append('RAW/预打包门级场景：\n'+'\n'.join(
            '- [%s](%s/simulation.log)'%(name,name) for name in raw_cases))
    if other_cases:
        links.append('CPU-only/HAR benchmark固件场景：\n'+'\n'.join(
            '- [%s](%s/simulation.log)'%(name,name) for name in other_cases))
    if links:
        md=md.replace('\n大网表、SDF、授权模型和编译数据库仅留服务器。',
                      '\n'+'\n\n'.join(links)+'\n\n大网表、SDF、授权模型和编译数据库仅留服务器。')
    quality='正常后仿验收（功能、绑定、实际动态时序）：'+str(audit.get('normal_postsim_pass','旧审核未给出此字段'))+'。已定位工具/模型Warning保留说明，不要求所有Warning为零。\n\n绑定完整性：'+str(audit['binding_complete_for_instances_and_checks'])+'；负路径延时支持完整：'+str(audit.get('negative_path_delay_support_complete',False))+'。后者单独说明模型能力，不作为额外的零Warning门槛。\n\n'
    md=md.replace('# SDF完整SoC后仿结果\n\n','# SDF完整SoC后仿结果\n\n'+quality)
    if not (output/'build/sdf.log').is_file():
        md=md.replace('- [回标原文](build/sdf.log)','- 大型回标原文保留在本次服务器postsim/build/sdf.log；本包保留[编译回标摘要](build/compile.log)')
    (output/'README.md').write_text(md,encoding='utf-8');(output/'README.html').write_text(html_page(md),encoding='utf-8')
    print('Verified post-simulation reports: '+str(output))

if __name__=='__main__':main()
