"""Build and validate the CPU raw frontend plus unpadded native NPU runtime."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np
import torch

ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from compiler import compile_model
from compiler.sensor import build,simulate,verilate
from integer_features import coefficients,encode,ReferenceStream,native_network
from model import student


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--artifacts',type=Path,default=Path(__file__).parent/'export6')
    p.add_argument('--samples',type=int,default=512,help='0 means entire record')
    p.add_argument('--build-host',default='compute-server')
    p.add_argument('--simulate',action='store_true')
    p.add_argument('--prepare-only',action='store_true')
    p.add_argument('--verilator',action='store_true')
    args=p.parse_args();z=np.load(args.artifacts/'deployment.npz')
    state=torch.load(args.artifacts/'student_kd.pt',weights_only=True)
    model=student(state['2.weight'].shape[0]).eval();model.load_state_dict(state)
    calibration=[torch.tensor(x[None]) for x in z['calibration']]
    package=compile_model(model,calibration[0],calibration)
    mult,bias=coefficients(z['mean'],z['std'],package.graph['tensors'][package.graph['input']]['scale'])
    meta=build(package,mult,bias,args.out,host=args.build_host)
    raw=encode(np.load(args.artifacts/'replay.npz')['samples'])
    if args.samples:raw=raw[:args.samples]
    reference=ReferenceStream(mult,bias);frames=[];first,_,last=package.nodes
    for sample in raw:
        feature=reference.push(sample)
        if feature is not None:
            hidden,scores=native_network(feature,first['qweight'],first['qbias'],last['qweight'],last['qbias'],meta['native_mult'],meta['native_shift'])
            frames.append((feature,hidden,scores))
    np.savez_compressed(args.out/'reference.npz',raw=raw,features=np.asarray([r[0] for r in frames]),
                        hidden=np.asarray([r[1] for r in frames]),scores=np.asarray([r[2] for r in frames]))
    print('RAW_NATIVE_BUILD',meta['free_bytes'],'free bytes',len(raw),'samples',len(frames),'inferences',flush=True)
    if args.simulate or args.prepare_only or args.verilator:
        r=simulate(args.out,raw,frames,prepare_only=args.prepare_only or args.verilator)
        if args.verilator:r=verilate(args.out,host=args.build_host)
        print('RAW_NATIVE_PASS' if r.get('passed') else 'RAW_NATIVE_PREPARED',r.get('counters',r),flush=True)


if __name__=='__main__':main()
