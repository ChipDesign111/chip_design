"""Physical sensor units, asynchronous alignment and freshness protections."""
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'model/sensor_distilled'))
from phone_input import SixAxisSampler


class PhoneInputTests(unittest.TestCase):
    def event(self,kind,t,values):
        return dict(type=kind,time_ns=t,values=values)

    def test_async_streams_use_real_brackets_and_units(self):
        s=SixAxisSampler()
        self.assertEqual(s.push(self.event(1,0,[0,0,9.80665]))[1],[])
        self.assertEqual(s.push(self.event(4,10_000_000,[0,1,2]))[1],[])
        self.assertEqual(s.push(self.event(1,20_000_000,[9.80665,0,9.80665]))[1],[])
        rows=s.push(self.event(4,30_000_000,[2,3,4]))[1]
        self.assertEqual(len(rows),1)
        self.assertAlmostEqual(rows[0]['time_s'],.02)
        for actual,wanted in zip(rows[0]['axes'],[1,0,1,1,2,3]):
            self.assertAlmostEqual(actual,wanted)

    def test_one_missing_sensor_never_emits_six_axes(self):
        s=SixAxisSampler()
        for i in range(16):
            self.assertEqual(s.push(self.event(1,i*20_000_000,[0,0,9.80665]))[1],[])
        with self.assertRaises(ValueError):
            s.push(self.event(1,16*20_000_000,[0,0,9.80665]))

    def test_gaps_require_both_new_streams(self):
        s=SixAxisSampler()
        s.push(self.event(1,0,[0,0,9.80665]))
        s.push(self.event(4,0,[0,0,0]))
        gap,rows=s.push(self.event(1,100_000_000,[0,0,9.80665]))
        self.assertTrue(gap)
        self.assertEqual(rows,[])
        self.assertFalse(s.buffers[4])

    def test_sustained_low_source_rate_is_rejected(self):
        s=SixAxisSampler()
        with self.assertRaises(ValueError):
            for i in range(20):
                s.push(self.event(1,i*40_000_000,[0,0,9.80665]))
                s.push(self.event(4,i*40_000_000,[0,0,0]))


if __name__=='__main__':
    unittest.main()
