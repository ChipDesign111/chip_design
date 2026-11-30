"""Prepare a separate, supervised rigid orientation candidate; never activate it.

Standing and sitting supply two noncollinear gravity directions. The same
proper rotation applies to all later acceleration/gyro samples. Fitting clips
must not be reported as independent validation; gyro bias uses standing only.
"""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path

import numpy as np

from calibration import StandingCalibration
from evaluate_recordings import validate

HERE=Path(__file__).resolve().parent


def basis(first,second):
    a=np.array(first,dtype=float,copy=True);b=np.array(second,dtype=float,copy=True)
    if a.shape!=(3,) or b.shape!=(3,) or not np.isfinite([a,b]).all() or min(np.linalg.norm(a),np.linalg.norm(b))<1e-9:
        raise ValueError('Invalid gravity direction')
    a/=np.linalg.norm(a);b/=np.linalg.norm(b)
    angle=float(np.degrees(np.arccos(np.clip(a@b,-1,1))))
    if not 7<=angle<=70:raise ValueError('Two gravity directions must be separated by 7..70 degrees')
    e=b-a*(a@b);e/=np.linalg.norm(e)
    return np.column_stack([a,e,np.cross(a,e)]),angle


def fit(standing,sitting):
    if standing['label']!=5 or sitting['label']!=4:raise ValueError('Explicit standing and sitting recordings required')
    if standing['profile'].document['rotation_q15']!=sitting['profile'].document['rotation_q15']:
        raise ValueError('Choose recordings from the same mounting/calibration session')
    quality={}
    for name,clip in [('standing',standing),('sitting',sitting)]:
        x=clip['raw'].astype(float)/256;acc=x[:,:3];mean=acc.mean(0)
        norm=float(np.linalg.norm(mean));dynamic=float(np.sqrt(np.mean(np.sum((acc-mean)**2,axis=1))))
        gyro=float(np.sqrt(np.mean(np.sum(x[:,3:]**2,axis=1))))
        if not .85<=norm<=1.15 or dynamic>.04 or gyro>.08:
            raise ValueError(name+': not a stationary calibration recording')
        quality[name]=dict(samples=len(x),gravity_norm_g=norm,dynamic_accel_rms_g=dynamic,gyro_rms_rad_s=gyro)
    reference=json.loads((HERE/'two_pose_reference.json').read_text())
    source,personal_angle=basis(standing['raw'][:,:3].mean(0),sitting['raw'][:,:3].mean(0))
    target,training_angle=basis(reference['standing_direction'],reference['sitting_direction'])
    rotation=target@source.T
    doc=dict(standing['profile'].document)
    doc.update(created_local=datetime.now().isoformat(timespec='seconds'),method='two-pose-rigid-orientation',
        rotation_q15=np.rint(rotation*32768).astype(np.int32).tolist(),
        gyro_bias_q8=np.rint(standing['raw'][:,3:].mean(0)).astype(np.int32).tolist(),
        quality=quality,personal_pose_angle_deg=personal_angle,training_pose_angle_deg=training_angle,
        two_pose_reference_sha256=hashlib.sha256((HERE/'two_pose_reference.json').read_bytes()).hexdigest(),
        fit_recordings=[standing['path'].name,sitting['path'].name],
        limitation='Fits a rigid orientation using two user-labeled poses. Fit recordings are not independent validation; acceleration offset/scale and neural weights unchanged.')
    return StandingCalibration(doc)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--standing',type=Path,required=True)
    p.add_argument('--sitting',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True,help='A separate candidate path, not the active calibration.json')
    a=p.parse_args()
    if a.out.name=='calibration.json':p.error('Do not overwrite the active profile; use a candidate filename')
    profile=fit(validate(a.standing),validate(a.sitting));profile.save(a.out)
    print('SAVED_CANDIDATE_NOT_ACTIVATED',a.out,flush=True)
