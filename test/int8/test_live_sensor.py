"""Freeze the live loader against three already-verified full-SoC score vectors."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'model/sensor_distilled'))
from live_pc import LiveEngine,Window


class LiveSensorTests(unittest.TestCase):
    def test_delivery_pause_withdraws_result_but_retains_real_window(self):
        engine=LiveEngine()
        for i in range(128):engine.push([0,0,1,0,0,0],i/50)
        window=Window.__new__(Window);window.engine=engine
        for name in ('cancel_capture','prediction','status','latency','reader'):setattr(window,name,Mock())
        window.score_text=[Mock() for _ in range(6)]
        window.wait_for_input()
        self.assertIsNone(engine.prediction);self.assertEqual(engine.stream.samples,128)
        for i in range(128,144):result=engine.push([0,0,1,0,0,0],i/50)
        self.assertIsNotNone(result['prediction']);self.assertEqual(result['samples'],144)
        result=engine.push([0,0,1,0,0,0],10)
        self.assertTrue(result['gap']);self.assertEqual(result['samples'],1)

    def test_frozen_soc_scores_and_causal_schedule(self):
        with np.load(ROOT/'model/sensor_distilled/export6/replay.npz') as z:
            samples = z['samples'][:160]
        engine = LiveEngine()
        frames = []
        for i, axes in enumerate(samples):
            r = engine.push(axes, i/50)
            if r['prediction'] is not None:
                frames.append((i+1, r['prediction']['scores']))
        self.assertEqual(frames, [
            (128, [-5669,5325,-9914,900,3087,-2248]),
            (144, [-4546,7412,-10819,-2627,5270,-3067]),
            (160, [-5238,8921,-11830,-2292,4758,-2933]),
        ])

    def test_gap_restarts_warmup_and_invalidates_old_result(self):
        engine = LiveEngine()
        for i in range(128):
            engine.push([0,0,1,0,0,0], i/50)
        self.assertIsNotNone(engine.prediction)
        r = engine.push([0,0,1,0,0,0], 4.0)
        self.assertTrue(r['gap'])
        self.assertEqual(r['samples'], 1)
        self.assertIsNone(engine.prediction)

    def test_invalid_or_missing_axes_never_form_a_window(self):
        for axes in ([0]*3, [0]*5, [0]*7, [0,0,float('nan'),0,0,0], [0,0,1,0,0,99]):
            engine = LiveEngine()
            engine.push([0,0,1,0,0,0], 0)
            with self.assertRaises(ValueError):
                engine.push(axes, 0.02)
            self.assertEqual(engine.stream.samples, 0)
            self.assertIsNone(engine.prediction)

    def test_duplicate_time_invalidates_window(self):
        engine = LiveEngine()
        engine.push([0,0,1,0,0,0], 1)
        with self.assertRaises(ValueError):
            engine.push([0,0,1,0,0,0], 1)
        self.assertEqual(engine.stream.samples, 0)


if __name__ == '__main__':
    unittest.main()
