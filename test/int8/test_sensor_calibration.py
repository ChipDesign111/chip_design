"""Tilt/gyro correction geometry and fixed-point rules, not accuracy claims."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

import numpy as np

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'model/sensor_distilled'))
from calibration import StandingCalibration,PoseCapture,rotation_between
from integer_features import encode,quantized_features
from live_pc import LiveEngine,Window


class CalibrationTests(unittest.TestCase):
    def fit(self):
        return StandingCalibration.fit(np.tile([0,0,1,2/256,-1/256,0],(250,1)))

    def test_rotation_keeps_gravity_and_removes_only_gyro_offset(self):
        p=self.fit()
        output=p.apply_q8(encode([0,0,1,2/256,-1/256,0]))
        target=np.array(json.loads((ROOT/'model/sensor_distilled/standing_reference.json').read_text())['standing_gravity_direction'])
        np.testing.assert_allclose(output[:3]/256,target,atol=1/256)
        self.assertAlmostEqual(np.linalg.norm(output[:3]/256),1,delta=.005)
        np.testing.assert_array_equal(output[3:],[0,0,0])

    def test_transform_is_fixed_and_shared_by_both_triads(self):
        p=StandingCalibration.fit(np.tile([0,0,1,0,0,0],(250,1)))
        before=p.rotation.copy()
        output=p.apply_q8(encode([1,0,0,1,0,0]))
        np.testing.assert_array_equal(output[:3],output[3:])
        np.testing.assert_array_equal(before,p.rotation)
        # An orthogonal new pose must remain orthogonal, not get re-aligned upright.
        a=p.apply_q8(encode([0,0,1,0,0,0]))[:3].astype(float)
        b=output[:3].astype(float)
        self.assertLess(abs(a@b)/(np.linalg.norm(a)*np.linalg.norm(b)),.01)

    def test_rejects_motion_and_wrong_units(self):
        moved=np.tile([0,0,1,0,0,0.2],(250,1))
        with self.assertRaises(ValueError):StandingCalibration.fit(moved)
        with self.assertRaises(ValueError):StandingCalibration.fit(np.tile([0,0,9.8,0,0,0],(250,1)))

    def test_antiparallel_rotation_is_proper(self):
        r=rotation_between([0,0,1],[0,0,-1])
        np.testing.assert_allclose(r@[0,0,1],[0,0,-1],atol=1e-8)
        self.assertAlmostEqual(np.linalg.det(r),1)

    def test_profile_roundtrip_and_model_binding(self):
        p=self.fit()
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'calibration.json';p.save(path)
            np.testing.assert_array_equal(StandingCalibration.load(path).rotation,p.rotation)
        doc=dict(p.document);doc['model_sha256']='0'*64
        with self.assertRaises(ValueError):StandingCalibration(doc)

    def test_capture_excludes_preparation_and_detects_gaps(self):
        c=PoseCapture('calibrate')
        for i in range(100):self.assertFalse(c.push([0,0,1,0,0,0],i/50))
        self.assertEqual(c.samples,[])
        for i in range(100,350):done=c.push([0,0,1,0,0,0],i/50)
        self.assertTrue(done)
        self.assertEqual(len(c.samples),250)
        c=PoseCapture('record',5);c.push([0,0,1,0,0,0],0)
        with self.assertRaises(ValueError):c.push([0,0,1,0,0,0],.2)

    def test_calibrated_live_engine_uses_same_integer_fc_path(self):
        profile=self.fit();engine=LiveEngine(profile)
        sample=[0,0,1,2/256,-1/256,0]
        for i in range(128):result=engine.push(sample,i/50)
        expected=quantized_features(np.tile(profile.apply_q8(encode(sample)),(128,1)),engine.mult,engine.bias)
        np.testing.assert_array_equal(result['prediction']['features'],expected)
        self.assertEqual(result['prediction']['label'],int(np.argmax(result['prediction']['scores']))+1)

    def test_labeled_record_is_separate_and_does_not_force_its_label(self):
        capture=PoseCapture('record',4)
        for i in range(500):
            capture.push([0,0,1,2/256,-1/256,0],i/50)
        class Text:
            def set(self,value):self.value=value
        with tempfile.TemporaryDirectory() as directory:
            view=SimpleNamespace(record_profile=self.fit(),calibration_path=Path(directory)/'calibration.json',
                                 calibration_state=Text())
            Window.finish_capture(view,capture)
            paths=list((Path(directory)/'calibration_samples').glob('*.npz'))
            self.assertEqual(len(paths),1)
            with np.load(paths[0]) as result:
                self.assertEqual(result['raw_q8'].shape,(400,6))
                self.assertAlmostEqual(result['timestamps'][0],2.0)
                self.assertEqual(result['calibrated_scores'].shape,(18,6))
                self.assertEqual(int(result['label']),4)
                # A user-entered label is ground truth metadata, not a rule to
                # overwrite predictions. These synthetic static inputs remain
                # model errors for label 4 even after geometric calibration.
                self.assertTrue(np.all(result['calibrated_scores'].argmax(1)+1!=4))
            self.assertIn('校准后0/18',view.calibration_state.value)


if __name__=='__main__':unittest.main()
