"""Numerical and layout contracts for CPU features plus native split NPU."""
import importlib.util
from pathlib import Path
import re
import sys
import unittest

import numpy as np
import torch

ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from compiler import compile_model
from compiler.sensor import header


def load(name):
    spec=importlib.util.spec_from_file_location('onchip_'+name,ROOT/'model/sensor_distilled'/(name+'.py'))
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod


class OnchipFeatures(unittest.TestCase):
    def test_six_class_native_layout(self):
        model=load('model').build_model().eval();torch.manual_seed(21)
        x=torch.randn(1,64);package=compile_model(model,x,[x])
        h=header(package,np.ones(64,dtype=np.int32),np.zeros(64,dtype=np.int32))
        self.assertIn('fc2_weights[192]',h);self.assertIn('CLASS_COUNT 6',h);self.assertIn('NATIVE_GROUPS 1',h)
        f=load('integer_features');first,_,last=package.nodes
        mult=int(re.search(r'NATIVE_MULT (\d+)',h)[1]);shift=int(re.search(r'NATIVE_SHIFT (\d+)',h)[1])
        _,out=f.native_network(np.zeros(64,dtype=np.int8),first['qweight'],first['qbias'],last['qweight'],last['qbias'],mult,shift)
        self.assertEqual(out.shape,(6,))

    def test_physical_units_and_invalid_samples(self):
        f=load('integer_features')
        np.testing.assert_array_equal(f.encode([[1,-1,.5,0,0,0]]),[[256,-256,128,0,0,0]])
        for bad in ([[np.nan]*6],[[16]*6],[[1]*5]):
            with self.assertRaises(ValueError):f.encode(bad)
        self.assertEqual(f.encode([[4095/256]*6]).max(),4095)

    def test_constant_statistics_and_correlation(self):
        f=load('integer_features');x=np.zeros((128,6),dtype=np.int16);x[:,0]=256
        y=f.extract_integer(x)
        self.assertEqual(y[0],4096);self.assertEqual(y[6],0)
        self.assertEqual(y[24],4096);self.assertEqual(y[60],4096);self.assertEqual(y[61],0)
        x[:,0]=np.arange(128);x[:,1]=x[:,0];x[:,2]=-x[:,0]
        y=f.extract_integer(x)
        np.testing.assert_array_equal(y[54:57],[4096,-4096,-4096])

    def test_live_window_warmup_hop_and_wrap(self):
        f=load('integer_features');state=f.ReferenceStream(np.full(64,256,dtype=np.int32),np.zeros(64,dtype=np.int32))
        rng=np.random.default_rng(23);raw=rng.integers(-1000,1001,size=(400,6),dtype=np.int16)
        frames=0
        for i,sample in enumerate(raw):
            q=state.push(sample);ready=i+1>=128 and (i+1-128)%16==0
            self.assertEqual(q is not None,ready)
            if ready:
                np.testing.assert_array_equal(q,f.quantized_features(raw[i+1-128:i+1],state.mult,state.bias));frames+=1
        self.assertEqual(frames,18)

    def test_unpadded_layout_and_split_scores(self):
        model=load('model').student().eval();directory=ROOT/'model/sensor_distilled/export'
        model.load_state_dict(torch.load(directory/'student_kd.pt',weights_only=True))
        z=np.load(directory/'deployment.npz');cal=[torch.tensor(x[None]) for x in z['calibration']]
        package=compile_model(model,cal[0],cal);f=load('integer_features')
        m,b=f.coefficients(z['mean'],z['std'],package.graph['tensors'][package.graph['input']]['scale'])
        h=header(package,m,b)
        self.assertIn('fc1_weights[2048]',h);self.assertIn('fc2_weights[384]',h);self.assertNotIn('fc2_bank',h)
        mult=int(re.search(r'NATIVE_MULT (\d+)',h)[1]);shift=int(re.search(r'NATIVE_SHIFT (\d+)',h)[1])
        first,_,last=package.nodes;q=np.clip(np.rint(z['test_x'][:32]/(6/127)),-127,127).astype(np.int8)
        hidden,output=f.native_network(q,first['qweight'],first['qbias'],last['qweight'],last['qbias'],mult,shift)
        separate=[]
        for group in range(2):
            separate.append([[int(last['qbias'][i])+sum(int(v)*int(w) for v,w in zip(row,last['qweight'][i]))
                              for i in range(group*6,group*6+6)] for row in hidden])
        np.testing.assert_array_equal(output,np.concatenate(separate,axis=1))


if __name__=='__main__':unittest.main()
