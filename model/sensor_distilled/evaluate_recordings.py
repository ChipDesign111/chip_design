"""Replay local labeled IMU clips through the current complete SoC RTL.

Every window is simulated, with no latest-window skipping. The independent
integer model only checks every returned tensor; reported labels/scores are
the SRAM values read from RTL. Personal recordings/results remain local.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor,as_completed
import hashlib
import json
from pathlib import Path
import sys
import time

import numpy as np

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from calibration import StandingCalibration
from live_pc import LiveEngine
from rtl_runtime import RtlProcess
from app_paths import state_dir


def validate(path):
    with np.load(path) as z:
        raw=z['raw_q8'].copy();timestamps=z['timestamps'].copy();label=int(z['label'])
        document=json.loads(str(z['profile_json']))
    if raw.ndim!=2 or raw.shape[1]!=6 or len(raw)!=len(timestamps) or len(raw)<128:
        raise ValueError('Invalid recording shape: '+str(path))
    if raw.dtype!=np.int16 or np.any(np.abs(raw.astype(np.int32))>4095) or label not in (4,5):
        raise ValueError('Invalid recording values/label: '+str(path))
    dt=np.diff(timestamps)
    if not np.isfinite(timestamps).all() or not np.allclose(dt,.02,atol=1e-6):
        raise ValueError('Recording is not a continuous 50Hz stream: '+str(path))
    profile=StandingCalibration(document)
    return dict(path=path,raw=raw,timestamps=timestamps,label=label,profile=profile,
                quality=dict(samples=len(raw),dt_min_ms=float(dt.min()*1000),dt_max_ms=float(dt.max()*1000),
                    accel_mean_g=(raw[:,:3].astype(float)/256).mean(0).tolist(),
                    gyro_rms_rad_s=float(np.sqrt(np.mean(np.sum((raw[:,3:].astype(float)/256)**2,axis=1))))))


def replay(clip,profile):
    start=time.perf_counter();native=RtlProcess();oracle=LiveEngine(profile)
    frames=[]
    try:
        for i,(raw,timestamp) in enumerate(zip(clip['raw'],clip['timestamps'])):
            physical=raw.astype(float)/256
            expected=oracle.push(physical,timestamp)['prediction']
            actual=native.step(profile.apply_q8(raw) if profile is not None else raw)
            if bool(expected)!=actual['new_prediction']:raise RuntimeError('RTL hop mismatch')
            if expected is not None:
                for name in ('features','hidden','scores'):
                    if expected[name]!=actual[name]:raise RuntimeError(f'RTL tensor mismatch: {name}, sample {i+1}')
                if expected['label']!=actual['label']:raise RuntimeError('RTL label mismatch')
                frames.append(dict(sample=i+1,label=actual['label'],scores=actual['scores'],
                    service_cycles=actual['service_cycles'],feature_cycles=actual['feature_cycles'],network_cycles=actual['network_cycles']))
        labels=np.array([r['label'] for r in frames]);counts=np.bincount(labels,minlength=7)[1:]
        return dict(passed=True,backend='soc-rtl',windows=len(frames),correct_windows=int((labels==clip['label']).sum()),
                    class_counts=counts.tolist(),majority_class=int(counts.argmax()+1),
                    majority_correct=bool(counts.argmax()+1==clip['label']),
                    all_features_hidden_scores_match=True,seconds=time.perf_counter()-start,frames=frames)
    finally:native.close()


def evaluate(directory,out,profile_path,workers=2,only_profile=False):
    clips=[validate(p) for p in sorted(Path(directory).glob('*.npz'))]
    if not clips:raise ValueError('No recordings found')
    current=StandingCalibration.load(profile_path) if profile_path and Path(profile_path).exists() else None
    plans=[];tasks={}
    for index,clip in enumerate(clips):
        variants={} if only_profile else {'uncalibrated':None,'saved_profile':clip['profile']}
        if current is not None:variants['current_profile']=current
        if not variants:raise ValueError('A valid profile is required for --only-profile')
        keys={}
        for name,profile in variants.items():
            transformed=(np.asarray([profile.apply_q8(r) for r in clip['raw']]) if profile else clip['raw'])
            key=(index,hashlib.sha256(transformed.tobytes()).hexdigest())
            keys[name]=key;tasks.setdefault(key,(clip,profile))
        plans.append(keys)
    actual={}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending={pool.submit(replay,*task):key for key,task in tasks.items()}
        for future in as_completed(pending):
            key=pending[future];result=future.result();actual[key]=result
            print('RTL_DONE',json.dumps(dict(file=clips[key[0]]['path'].name,correct=result['correct_windows'],
                       windows=result['windows'],counts=result['class_counts']),ensure_ascii=True),flush=True)
    records=[]
    for clip,keys in zip(clips,plans):
        records.append(dict(file=clip['path'].name,label=clip['label'],quality=clip['quality'],
                            saved_profile_created=clip['profile'].document['created_local'],
                            used_to_fit_current_profile=bool(current and clip['path'].name in current.document.get('fit_recordings',[])),
                            variants={name:actual[key] for name,key in keys.items()}))
    report=dict(passed=True,backend='current-full-soc-rtl',records=records,
                current_profile_created=(current.document['created_local'] if current else None),
                recordings=len(records),unique_rtl_replays=len(tasks),
                scope='User-labeled local clips; every window executed in SoC RTL. Overlapping windows are not independent trials; no model training or data upload.')
    out=Path(out);out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('RTL_EVALUATION_SAVED',out,flush=True)
    return report


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--recordings',type=Path,default=state_dir()/'calibration_samples')
    p.add_argument('--profile',type=Path,default=state_dir()/'calibration.json')
    p.add_argument('--out',type=Path,default=state_dir()/'recording_rtl_evaluation.json')
    p.add_argument('--workers',type=int,choices=(1,2),default=2)
    p.add_argument('--only-profile',action='store_true',help='Only simulate the supplied profile, avoiding repeated baselines')
    a=p.parse_args();evaluate(a.recordings,a.out,a.profile,a.workers,a.only_profile)
