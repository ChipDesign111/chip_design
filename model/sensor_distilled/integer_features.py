"""Integer specification for CPU raw preprocessing; physical input is Q8.

This is an explicit new frontend numerical contract. The FC quantization and
every graph boundary remain unchanged. Compare its accuracy to float features.
"""
from math import isqrt
import numpy as np

RAW_SCALE = 256
RAW_LIMIT = 4095
FEATURE_SCALE = 4096


def encode(samples):
    a=np.asarray(samples,dtype=np.float64)
    if a.shape[-1:] != (6,) or not np.isfinite(a).all():
        raise ValueError('Expected finite six-axis samples')
    q=np.rint(a*RAW_SCALE)
    if np.any(np.abs(q)>RAW_LIMIT):
        axis=int(np.argwhere(np.abs(q)>RAW_LIMIT)[0][-1])
        raise ValueError('加速度超出当前Q8输入范围（约±16 g）' if axis<3 else
                         '角速度超出当前Q8输入范围（约±16 rad/s）')
    return q.astype(np.int16)


def divide(a,b):
    return (abs(int(a))//int(b))*(-1 if a<0 else 1)


def coefficients(mean,std,input_scale):
    ratio=1/(np.asarray(std,dtype=np.float64)*input_scale)
    m=np.rint(ratio*256).astype(np.int64)
    b=np.rint(-np.asarray(mean,dtype=np.float64)*ratio*(1<<20)).astype(np.int64)
    if np.any(np.abs(b)>=(1<<31)) or np.any(np.abs(m)>=(1<<31)):
        raise ValueError('Normalizer coefficients do not fit INT32')
    return m.astype(np.int32),b.astype(np.int32)


def extract_integer(window):
    x=np.asarray(window,dtype=np.int64)
    if x.shape != (128,6) or np.any(np.abs(x)>RAW_LIMIT):
        raise ValueError('Expected in-range 128x6 raw Q8 window')
    f=np.zeros(64,dtype=np.int64)
    sums=x.sum(0); squares=(x*x).sum(0)
    roots=[isqrt(int(128*squares[a]-sums[a]*sums[a])) for a in range(6)]
    for a in range(6):
        v=x[:,a]; d=np.diff(v)
        values=[divide(sums[a],8),roots[a]//8,int(v.min())*16,int(v.max())*16,
                isqrt(int(squares[a]*2)),int(np.abs(d).sum())*16//127,
                isqrt(int(127*(d*d).sum()-d.sum()**2))*16//127,
                divide(v[:32].sum(),2),divide(v[-32:].sum(),2)]
        for i,value in enumerate(values): f[i*6+a]=value
    index=54
    for base in (0,3):
        for a,b in ((base,base+1),(base,base+2),(base+1,base+2)):
            cov=int(128*(x[:,a]*x[:,b]).sum()-sums[a]*sums[b]); den=roots[a]*roots[b]
            while den>262143: den>>=1; cov>>=1
            f[index]=max(-4096,min(4096,divide(cov*4096,den) if den else 0)); index+=1
        mags=[]
        for row in x[:,base:base+3]:
            v=int((row*row).sum()); r=isqrt(v); mags.append(r+(v-r*r>r))
        total=sum(mags); square=sum(v*v for v in mags)
        f[60+base//3*2]=total//8
        f[61+base//3*2]=isqrt(128*square-total*total)//8
    return f.astype(np.int32)


def quantized_features(window,mult,bias):
    f=extract_integer(window).astype(np.int64)
    value=f*np.asarray(mult,dtype=np.int64)+bias
    q=value>>20; remainder=value-q*(1<<20)
    q+=((remainder>524288)|((remainder==524288)&((q&1)!=0)))
    return np.clip(q,-127,127).astype(np.int8)


class ReferenceStream:
    def __init__(self,mult,bias):
        self.mult,self.bias=mult,bias;self.raw=[];self.samples=0

    def push(self,sample):
        sample=np.asarray(sample)
        if sample.shape!=(6,) or np.any(np.abs(sample.astype(np.int64))>RAW_LIMIT):
            raise ValueError('Invalid six-axis raw Q8 sample')
        self.raw.append(sample.copy());self.raw=self.raw[-128:];self.samples+=1
        if self.samples>=128 and self.samples%16==0:
            return quantized_features(self.raw,self.mult,self.bias)
        return None


def native_network(features,first_weight,first_bias,last_weight,last_bias,mult,shift):
    acc=np.asarray(features,dtype=np.int64) @ np.asarray(first_weight,dtype=np.int64).T+first_bias
    hidden=np.minimum(127,(np.maximum(acc,0)*mult+((1<<(shift-1)) if shift else 0))>>shift).astype(np.uint8)
    scores=hidden.astype(np.int64) @ np.asarray(last_weight,dtype=np.int64).T+last_bias
    if np.any(np.abs(acc)>=(1<<21)) or np.any(np.abs(scores)>=(1<<21)):
        raise ValueError('Native INT22 overflow')
    return hidden,scores.astype(np.int32)
