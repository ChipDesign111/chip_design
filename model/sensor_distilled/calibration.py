"""Optional fixed Q15 tilt rotation and Q8 gyro bias, ahead of the frozen model.

One stationary standing pose identifies tilt, not yaw or accelerometer bias.
Both triads use the SAME proper rotation. Gravity is retained. User recordings
and calibration parameters are local ignored artifacts; nothing is uploaded.
"""
from datetime import datetime
import hashlib
import json
from pathlib import Path

import numpy as np

from integer_features import encode, RAW_LIMIT

HERE=Path(__file__).resolve().parent


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def rotation_between(source,target):
    a=np.asarray(source,dtype=np.float64);b=np.asarray(target,dtype=np.float64)
    if a.shape!=(3,) or b.shape!=(3,) or not np.isfinite([a,b]).all() or min(np.linalg.norm(a),np.linalg.norm(b))<1e-9:
        raise ValueError('Invalid gravity directions')
    a=a/np.linalg.norm(a);b=b/np.linalg.norm(b)
    c=float(np.clip(a@b,-1,1));v=np.cross(a,b)
    if c < -1+1e-10:
        basis=np.eye(3)[int(np.argmin(np.abs(a)))]
        axis=np.cross(a,basis);axis/=np.linalg.norm(axis)
        return 2*np.outer(axis,axis)-np.eye(3)
    k=np.array([[0,-v[2],v[1]],[v[2],0,-v[0]],[-v[1],v[0],0]])
    return np.eye(3)+k+k@k/(1+c)


class StandingCalibration:
    def __init__(self,document):
        if document.get('version')!=1 or document.get('model_sha256')!=digest(HERE/'export6/weights_int8.npz'):
            raise ValueError('校准文件与当前模型不匹配')
        if document.get('reference_sha256')!=digest(HERE/'standing_reference.json'):
            raise ValueError('校准参考版本不匹配')
        r=np.asarray(document['rotation_q15']);b=np.asarray(document['gyro_bias_q8'])
        if r.shape!=(3,3) or b.shape!=(3,) or r.dtype.kind not in 'iu' or b.dtype.kind not in 'iu':
            raise ValueError('校准整数参数格式错误')
        if np.any(np.abs(r.astype(np.float64))>32768) or np.any(np.abs(b.astype(np.float64))>32):
            raise ValueError('校准参数超出范围')
        real=r.astype(np.float64)/32768
        if not np.allclose(real@real.T,np.eye(3),atol=1e-4) or abs(np.linalg.det(real)-1)>1e-4:
            raise ValueError('校准矩阵不是有效的固定旋转')
        self.document=document
        self.rotation=r.astype(np.int64);self.gyro_bias=b.astype(np.int64)

    @classmethod
    def fit(cls,samples):
        x=np.asarray(samples,dtype=np.float64)
        if x.shape!=(250,6) or not np.isfinite(x).all():
            raise ValueError('站立校准需要250组真实六轴数据')
        encode(x)
        acc=x[:,:3];gyro=x[:,3:]
        mean=acc.mean(0);norm=float(np.linalg.norm(mean))
        acc_rms=float(np.sqrt(np.mean(np.sum((acc-mean)**2,axis=1))))
        gyro_rms=float(np.sqrt(np.mean(np.sum(gyro**2,axis=1))))
        if not .85<=norm<=1.15:
            raise ValueError('重力模长异常，请检查单位和采样')
        if acc_rms>.04 or gyro_rms>.08:
            raise ValueError('校准期间有明显运动，请站立静止后重试')
        reference=json.loads((HERE/'standing_reference.json').read_text(encoding='utf-8'))
        rotation=rotation_between(mean,reference['standing_gravity_direction'])
        return cls(dict(version=1,created_local=datetime.now().isoformat(timespec='seconds'),
            model_sha256=digest(HERE/'export6/weights_int8.npz'),
            reference_sha256=digest(HERE/'standing_reference.json'),
            rotation_q15=np.rint(rotation*32768).astype(np.int32).tolist(),
            gyro_bias_q8=np.rint(gyro.mean(0)*256).astype(np.int32).tolist(),
            quality=dict(samples=250,gravity_norm_g=norm,accel_dynamic_rms_g=acc_rms,gyro_rms_rad_s=gyro_rms),
            limitation='Single-pose tilt only; yaw, accelerometer offset and scale are not calibrated'))

    def apply_q8(self,raw):
        x=np.asarray(raw)
        if x.shape!=(6,) or x.dtype.kind not in 'iu' or np.any(np.abs(x.astype(np.int64))>RAW_LIMIT):
            raise ValueError('校准输入必须是有效的六轴Q8整数')
        x=x.astype(np.int64)
        transformed=np.concatenate((self.rotation@x[:3],self.rotation@(x[3:]-self.gyro_bias)))
        q=transformed>>15;rem=transformed-q*32768
        q+=((rem>16384)|((rem==16384)&((q&1)!=0)))
        if np.any(np.abs(q)>RAW_LIMIT):
            raise ValueError('旋转后的真实测量超出模型输入范围')
        return q.astype(np.int16)

    def save(self,path):
        path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
        temporary=path.with_suffix('.tmp')
        temporary.write_text(json.dumps(self.document,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        temporary.replace(path)

    @classmethod
    def load(cls,path):
        return cls(json.loads(Path(path).read_text(encoding='utf-8')))


class PoseCapture:
    """User-asserted pose; two seconds preparation, then a contiguous segment."""
    def __init__(self,purpose,label=None):
        if purpose not in ('calibrate','record') or (purpose=='record' and label not in (4,5)):
            raise ValueError('Unsupported calibration/validation pose')
        self.purpose=purpose;self.label=label
        self.required=250 if purpose=='calibrate' else 400
        self.start=None;self.last=None;self.samples=[];self.timestamps=[]

    def push(self,axes,timestamp):
        timestamp=float(timestamp)
        if not np.isfinite(timestamp):
            raise ValueError('采样时间戳无效')
        if self.last is not None and not 0<timestamp-self.last<=.06:
            raise ValueError('采集期间断流，请重新开始')
        encode(axes)
        if np.asarray(axes).shape!=(6,):
            raise ValueError('六轴输入不完整')
        if self.start is None:self.start=timestamp
        self.last=timestamp
        if timestamp-self.start>=2-1e-8:
            self.samples.append(list(axes));self.timestamps.append(timestamp)
        return len(self.samples)>=self.required

    @property
    def progress(self):
        if self.start is None:return '等待真实六轴输入'
        if self.last-self.start<2:return f'准备中，约{2-(self.last-self.start):.1f}秒后开始'
        return f'采集中：{len(self.samples)}/{self.required}组'
