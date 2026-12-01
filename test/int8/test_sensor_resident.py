"""Contracts that protect trained sensor deployment and legacy compilation."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from compiler import compile_model
from compiler.stream import simulate_stream


def load(name):
    spec = importlib.util.spec_from_file_location('sensor_'+name, ROOT/'model/sensor_distilled'/(name+'.py'))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


class SensorContracts(unittest.TestCase):
    def test_causal_window_and_sampling_boundary(self):
        features = load('features')
        rng = np.random.default_rng(71)
        raw = rng.normal(size=(250, 6)).astype(np.float32)
        stream = features.SensorStream(np.zeros(64), np.ones(64))
        for i, sample in enumerate(raw):
            observed = stream.push(sample)
            expected = i+1 >= 128 and (i+1-128) % 16 == 0
            self.assertEqual(observed is not None, expected)
            if expected:
                np.testing.assert_array_equal(observed, features.normalize(features.extract(raw[i+1-128:i+1]), np.zeros(64), np.ones(64)))
        with self.assertRaises(ValueError): stream.push([float('nan')]*6)
        with self.assertRaises(ValueError): stream.push([0]*5)

    def test_resident_preserves_integer_contract_and_memory(self):
        directory = ROOT/'model/sensor_distilled/export'
        data = np.load(directory/'deployment.npz')
        net = load('model').student().eval()
        net.load_state_dict(torch.load(directory/'student_kd.pt', weights_only=True))
        calibration = [torch.tensor(x[None]) for x in data['calibration']]
        example = calibration[0]
        normal = compile_model(net, example, calibration)
        resident = compile_model(net, example, calibration, resident=True)
        cpu = compile_model(net, example, calibration, force_cpu=True, resident=True)
        padded = compile_model(net, example, calibration, resident=True, tail_policy='npu')
        self.assertNotIn('resident', normal.metadata)
        self.assertEqual(resident.metadata['resident']['request'], 0x80001fc8)
        self.assertEqual(resident.metadata['npu_core_starts'], 1)
        self.assertEqual(cpu.metadata['npu_core_starts'], 0)
        self.assertEqual(padded.metadata['npu_core_starts'], 2)
        self.assertEqual(sum(n.get('cpu_macs', 0) for n in padded.nodes), 0)
        self.assertEqual(sum(n.get('weight_bytes', 0) for n in padded.nodes), 4096)
        self.assertGreater(padded.metadata['free_bytes'], 2000)
        self.assertGreater(resident.metadata['free_bytes'], 3000)
        self.assertEqual(sum(n.get('weight_bytes', 0) for n in resident.nodes), 2432)
        for x in data['test_x'][::203]:
            for name, value in normal.reference(x[None]).items():
                np.testing.assert_array_equal(value, resident.reference(x[None])[name])
                np.testing.assert_array_equal(value, cpu.reference(x[None])[name])
                np.testing.assert_array_equal(value, padded.reference(x[None])[name])
        with tempfile.TemporaryDirectory() as tmp:
            for bad in (np.empty((0, 64)), np.full((1, 64), np.nan), np.zeros((2, 63))):
                with self.assertRaises(ValueError): simulate_stream(resident, bad, Path(tmp)/'invalid')

    def test_padded_tail_shape_and_multi_sample_layout(self):
        for k,n,batch in ((1,1,1),(17,7,2),(63,31,3)):
            torch.manual_seed(18)
            net = torch.nn.Linear(k,n).eval(); x = torch.randn(batch,k)
            normal = compile_model(net,x,[x])
            padded = compile_model(net,x,[x],tail_policy='npu')
            self.assertEqual(padded.metadata['npu_core_starts'],batch)
            self.assertFalse(padded.metadata['batch_weight_reuse'])
            self.assertEqual(padded.metadata['tensors'][padded.graph['input']]['stride'],64)
            self.assertGreaterEqual(padded.metadata['accumulator_scratch_bytes'],128)
            for name,value in normal.reference(x.numpy()).items():
                np.testing.assert_array_equal(value,padded.reference(x.numpy())[name])
        with self.assertRaises(ValueError): compile_model(net,x,[x],tail_policy='guess')

    @unittest.skipUnless(os.environ.get('SENSOR_TAIL_SOC') == '1','Set SENSOR_TAIL_SOC=1 for full SoC tail tests')
    def test_padded_tails_on_full_soc(self):
        from compiler.sim import simulate
        out = ROOT/'test/int8/runs'/('sensor_tail_soc_%d' % time.time_ns())
        results = []
        for k,n,batch in ((1,1,1),(17,7,2),(63,31,3)):
            torch.manual_seed(18)
            net = torch.nn.Linear(k,n).eval(); x = torch.randn(batch,k)
            package = compile_model(net,x,[x],tail_policy='npu')
            directory = out/('%dx%d_batch%d' % (n,k,batch))
            package.write(directory,x.numpy())
            result = simulate(directory)
            self.assertEqual(result['counters']['tiles'],batch)
            results.append(dict(k=k,n=n,batch=batch,**result))
        (out/'result.json').write_text(json.dumps(dict(passed=True,cases=results),indent=2)+'\n')
        print('SENSOR_TAIL_SOC_PASS',out,flush=True)


if __name__ == '__main__':
    unittest.main()
