"""Evaluate the raw integer frontend, keeping the original held-out people.

Optional native shared library executes exactly runtime.c's feature function;
it is checked against the independent Python integer specification first.
"""
import argparse
import ctypes
import hashlib
import json
from pathlib import Path

import numpy as np

from integer_features import coefficients,encode,quantized_features,native_network


def scores(logits,labels):
    predicted=logits.argmax(1); matrix=np.zeros((logits.shape[1],logits.shape[1]),dtype=int)
    np.add.at(matrix,(labels,predicted),1)
    recall=matrix.diagonal()/np.maximum(matrix.sum(1),1)
    precision=matrix.diagonal()/np.maximum(matrix.sum(0),1)
    f1=2*precision*recall/np.maximum(precision+recall,1e-12)
    return dict(accuracy=float((predicted==labels).mean()),macro_f1=float(f1.mean()),
                samples=len(labels),per_class_recall=recall.tolist(),confusion=matrix.tolist())


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data',type=Path,required=True);p.add_argument('--artifacts',type=Path,required=True)
    p.add_argument('--weights',type=Path,required=True);p.add_argument('--runtime',type=Path,required=True)
    p.add_argument('--library',type=Path);p.add_argument('--out',type=Path,required=True)
    a=p.parse_args();a.out.mkdir(parents=True,exist_ok=True)
    z=np.load(a.artifacts/'deployment.npz');w=np.load(a.weights);meta=json.loads(a.runtime.read_text())
    scale=meta.get('input_scale',6/127)
    mult,bias=coefficients(z['mean'],z['std'],scale)
    function=None
    if a.library:
        lib=ctypes.CDLL(str(a.library.resolve()));function=lib.host_features
        function.argtypes=[ctypes.POINTER(ctypes.c_int16),ctypes.POINTER(ctypes.c_int8)]
    def feature(raw):
        raw=np.ascontiguousarray(raw,dtype=np.int16)
        if function:
            output=np.zeros(64,dtype=np.int8)
            function(raw.ctypes.data_as(ctypes.POINTER(ctypes.c_int16)),output.ctypes.data_as(ctypes.POINTER(ctypes.c_int8)))
            return output
        return quantized_features(raw,mult,bias)
    rng=np.random.default_rng(20261130)
    probes=[np.zeros((128,6),dtype=np.int16),np.full((128,6),4095,dtype=np.int16),
            np.full((128,6),-4095,dtype=np.int16),np.tile(np.array([4095,-4095],dtype=np.int16),384).reshape(128,6)]
    probes += [rng.integers(-4095,4096,size=(128,6),dtype=np.int16) for _ in range(64)]
    for raw in probes:np.testing.assert_array_equal(feature(raw),quantized_features(raw,mult,bias))
    all_features=[];checked_real=0;max_raw=np.zeros(6)
    for exp in sorted(set(z['test_exp'])):
        path=next((a.data/'RawData').glob('acc_exp%02d_user*.txt'%exp))
        raw=np.concatenate([np.loadtxt(path),np.loadtxt(path.with_name(path.name.replace('acc_','gyro_')))],axis=1)
        max_raw=np.maximum(max_raw,np.abs(raw).max(0));raw=encode(raw)
        for index in np.flatnonzero(z['test_exp']==exp):
            end=int(z['test_end'][index]);window=raw[end-128:end];q=feature(window)
            if index%223==0:
                np.testing.assert_array_equal(q,quantized_features(window,mult,bias));checked_real+=1
            all_features.append((int(index),q))
    all_features.sort(key=lambda p:p[0]);features=np.asarray([q for _,q in all_features])
    def infer(q):return native_network(q,w['_0_weight'],w['_0_bias'],w['_2_weight'],w['_2_bias'],meta['native_mult'],meta['native_shift'])[1]
    original=np.clip(np.rint(z['test_x']/scale),-127,127).astype(np.int8)
    output=infer(features);baseline=infer(original)
    replay=np.load(a.artifacts/'replay.npz');raw=encode(replay['samples']);q=[];ends=[];labels=[]
    intervals=replay['intervals']
    for end in range(128,len(raw)+1,16):
        q.append(feature(raw[end-128:end]));ends.append(end)
        match=intervals[(intervals[:,3]<=end)&(intervals[:,4]>=end)]
        labels.append(int(match[0,2]-1) if len(match) and match[0,2]<=w['_2_weight'].shape[0] else -1)
    replay_output=infer(np.asarray(q));labels=np.asarray(labels);valid=labels>=0
    report=dict(passed=True,contract=meta['integer_contract'],native_mult=meta['native_mult'],native_shift=meta['native_shift'],
        cpu_integer_features=scores(output,z['test_y']),native_network_float_features=scores(baseline,z['test_y']),
        python_c_boundary_probes=len(probes),python_c_real_windows=checked_real,
        test_people=sorted(int(v) for v in set(z['test_people'])),raw_max_abs=max_raw.tolist(),
        changed_feature_bytes=int((features!=original).sum()),changed_classifications=int((output.argmax(1)!=baseline.argmax(1)).sum()),
        replay=dict(samples=len(raw),frames=len(q),scored_frames=int(valid.sum()),metrics=scores(replay_output[valid],labels[valid])),
        runtime_source_sha256=hashlib.sha256(Path(__file__).with_name('runtime.c').read_bytes()).hexdigest())
    np.savez_compressed(a.out/'integer_test.npz',features=features,labels=z['test_y'],scores=output)
    np.savez_compressed(a.out/'integer_replay.npz',features=q,scores=replay_output,end_samples=ends,labels=labels)
    (a.out/'evaluation.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({k:report[k] for k in ('cpu_integer_features','native_network_float_features','replay')},indent=2),flush=True)


if __name__=='__main__':main()
