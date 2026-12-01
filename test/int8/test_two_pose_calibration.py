"""Rigid alignment safety; synthetic geometry does not establish accuracy."""
from pathlib import Path
import sys
import unittest
import numpy as np

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'model/sensor_distilled'))
from calibration import StandingCalibration
from fit_two_pose import basis,fit
from integer_features import encode


class TwoPoseTests(unittest.TestCase):
    def clips(self,angle=20):
        a=np.array([0.,0,1,0,0,0]);theta=np.radians(angle)
        b=np.array([np.sin(theta),0,np.cos(theta),0,0,0])
        profile=StandingCalibration.fit(np.tile(a,(250,1)))
        def clip(sample,label,name):
            return dict(path=Path(name),raw=encode(np.tile(sample,(400,1))),label=label,profile=profile)
        return clip(a,5,'standing.npz'),clip(b,4,'sitting.npz')

    def test_proper_fixed_rotation_preserves_personal_pose_angle(self):
        standing,sitting=self.clips()
        original=dict(standing['profile'].document)
        profile=fit(standing,sitting);r=profile.rotation/32768
        np.testing.assert_allclose(r@r.T,np.eye(3),atol=1e-4)
        self.assertAlmostEqual(np.linalg.det(r),1,delta=1e-4)
        a=standing['raw'][0,:3].astype(float);b=sitting['raw'][0,:3].astype(float)
        before=float((a@b)/(np.linalg.norm(a)*np.linalg.norm(b)))
        a=r@a;b=r@b
        self.assertAlmostEqual(before,float((a@b)/(np.linalg.norm(a)*np.linalg.norm(b))),delta=1e-4)
        self.assertEqual(profile.document['fit_recordings'],['standing.npz','sitting.npz'])
        self.assertEqual(standing['profile'].document,original)

    def test_nearly_identical_poses_cannot_determine_direction(self):
        standing,sitting=self.clips(angle=2)
        with self.assertRaises(ValueError):fit(standing,sitting)

    def test_moving_clip_is_not_a_calibration_pose(self):
        standing,sitting=self.clips();standing['raw'][:,3]=64
        with self.assertRaises(ValueError):fit(standing,sitting)

    def test_labels_are_required_and_basis_does_not_mutate_inputs(self):
        a=np.array([0.,0,2]);b=np.array([1.,0,2]);old=a.copy();basis(a,b)
        np.testing.assert_array_equal(a,old)
        standing,sitting=self.clips();sitting['label']=5
        with self.assertRaises(ValueError):fit(standing,sitting)


if __name__=='__main__':unittest.main()
