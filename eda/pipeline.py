#!/usr/bin/env python3
"""One project entry: RTL regression -> implementation -> TT SDF -> layout signoff.

--only layout-signoff uploads the same complete source bundle and binds existing physical
results. No implicit rerun of earlier tools and no automatic retry of mutations.
"""
import argparse
import hashlib
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]


def command(script,*args,capture=False):
    argv=[sys.executable,str(ROOT/script)]+list(map(str,args))
    if capture:
        # Only read-only status queries may retry a transient SSH failure.
        for attempt in range(6):
            try:
                return subprocess.check_output(argv,cwd=str(ROOT),text=True,timeout=60)
            except (subprocess.CalledProcessError,subprocess.TimeoutExpired):
                if attempt==5:raise
                time.sleep(5*(attempt+1))
    subprocess.run(argv,cwd=str(ROOT),check=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('command',choices=['run'])
    p.add_argument('--only',choices=['all','layout-signoff'],default='all')
    p.add_argument('--start-at',choices=['rtl','implementation'],default='rtl',help='implementation retains source checks and starts fresh synthesis; skips unchanged RTL regression')
    p.add_argument('--all-corners',action='store_true',help='Run TT, SS125, FF-40 and FF0 SDF on the same four-corner physical database')
    p.add_argument('--strict-reset-timing',action='store_true',help='Require zero initial, active and final-reset dynamic timing violations')
    p.add_argument('--host',default='eda-server')
    p.add_argument('--eda-upload',help='Required when selecting only layout-signoff')
    p.add_argument('--rtl-regression-result',type=Path,help='Reuse a completed full-SoC regression only after verifying every recorded RTL/test source SHA against this checkout')
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    if a.only!='all' and (a.all_corners or a.strict_reset_timing):
        raise ValueError('Corner and reset-timing flags require the full pipeline')
    if a.all_corners:
        cfg=json.loads((ROOT/'eda/server/config/design.json').read_text())
        if not cfg['analysis_profile'].startswith('matched_'):
            raise ValueError('--all-corners requires matched PVT implementation configuration')
    if a.output.exists() and any(a.output.iterdir()):
        raise ValueError('Use a new empty output directory')
    if a.only=='layout-signoff':
        if not a.eda_upload:raise ValueError('--only layout-signoff requires explicit --eda-upload')
        command('eda/signoff.py','run','--host',a.host,'--eda-upload',a.eda_upload,'--output',a.output)
        return
    if a.eda_upload:raise ValueError('Full flow starts fresh; existing physical input is only for --only layout-signoff')
    a.output.mkdir(parents=True,exist_ok=True)
    journal={'scope':'New RTL-to-layout-signoff execution; '+('four-corner SDF' if a.all_corners else 'TT SDF only'),'stages':[],'all_corners':a.all_corners,'strict_reset_timing':a.strict_reset_timing}
    def stage(name):
        journal['stages'].append({'name':name,'started_utc':datetime.now(timezone.utc).isoformat()})
        (a.output/'pipeline.json').write_text(json.dumps(journal,indent=2),encoding='utf-8')
    try:
        stage('rtl_check_and_regression')
        command('tools/project.py','check')
        if a.rtl_regression_result:
            report=a.rtl_regression_result.resolve()
            result=json.loads(report.read_text(encoding='utf-8'))
            manifest=report.with_name('source_manifest.json')
            sources=json.loads(manifest.read_text(encoding='utf-8'))
            expected={p.relative_to(ROOT).as_posix() for folder in ['rtl','test/int8'] for p in (ROOT/folder).rglob('*') if p.is_file() and 'runs' not in p.parts and '__pycache__' not in p.parts}
            expected.add('model/reference/tile_layout.py')
            if not result.get('passed') or not result.get('soc') or set(sources)!=expected:
                raise ValueError('Incomplete full-SoC regression or source inventory')
            for name,digest in sources.items():
                source=(ROOT/name).resolve()
                source.relative_to(ROOT)
                if hashlib.sha256(source.read_bytes()).hexdigest()!=digest:
                    raise ValueError('RTL/test changed after regression: '+name)
            journal['rtl_regression']={'status':'passed_before_deployment','report':str(report),'report_sha256':hashlib.sha256(report.read_bytes()).hexdigest(),'source_manifest_sha256':hashlib.sha256(manifest.read_bytes()).hexdigest(),'source_files_verified':len(sources),'result':result}
        elif a.start_at=='rtl':
            command('tools/project.py','test','--soc')
        else:
            journal['rtl_regression']='Not rerun: explicit implementation start; source provenance checks still executed'
        stage('synthesis_and_implementation')
        command('eda/remote.py','run','--host',a.host,'--output',a.output/'implementation')
        physical=json.loads((ROOT/'eda/dist/last_upload.json').read_text())['upload']
        modes=['tt','pvt-max','pvt-min','ff0-min'] if a.all_corners else ['tt']
        for mode in modes:
            stage('postsim_'+mode)
            command('eda/postsim.py','run','--host',a.host,'--eda-upload',physical,'--simulator','vcs','--sdf-mode',mode)
            simulation=json.loads((ROOT/'eda/dist/last_postsim.json').read_text())['upload']
            idle=0
            while True:
                state=json.loads(command('eda/postsim.py','status','--host',a.host,'--upload',simulation,capture=True))
                if state['complete']:break
                idle=0 if state['running'] else idle+1
                if idle>=3:raise RuntimeError('No active SDF simulation and no completed result: '+mode)
                time.sleep(20)
            if mode=='tt':
                stage('sram_half_cycle_timing')
                command('eda/postsim.py','timing','--host',a.host,'--upload',simulation)
            command('eda/postsim.py','fetch','--host',a.host,'--upload',simulation,'--output',a.output/('postsim_'+mode))
            audit=json.loads((a.output/('postsim_'+mode)/'audit.json').read_text())
            if audit.get('normal_postsim_pass') is not True:
                raise RuntimeError('SDF functional/binding/dynamic timing acceptance failed: '+mode)
            if a.strict_reset_timing and audit.get('all_phase_dynamic_timing_clean') is not True:
                raise RuntimeError('Initial/active/final reset timing violation: '+mode)
            if a.all_corners and audit.get('negative_path_delay_support_complete') is not True:
                raise RuntimeError('Incomplete negative path delay support: '+mode)
        stage('layout_signoff')
        command('eda/signoff.py','run','--host',a.host,'--eda-upload',physical,'--output',a.output/'layout_signoff')
        journal['status']='completed'
    except Exception as e:
        journal['status']='failed_or_review_required'
        journal['error']=str(e)
        raise
    finally:
        (a.output/'pipeline.json').write_text(json.dumps(journal,indent=2),encoding='utf-8')


if __name__=='__main__':
    main()
