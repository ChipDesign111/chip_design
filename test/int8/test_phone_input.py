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
        resets=0
        for i in range(140):
            gap,rows=s.push(self.event(1,i*20_000_000,[0,0,9.80665]))
            resets+=gap
            self.assertEqual(rows,[])
        self.assertGreater(resets,0)
        self.assertLessEqual(len(s.buffers[1]),128)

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
        resets=0
        for i in range(20):
            resets+=s.push(self.event(1,i*40_000_000,[0,0,9.80665]))[0]
            resets+=s.push(self.event(4,i*40_000_000,[0,0,0]))[0]
        self.assertGreater(resets,0)

    def test_batch_delivery_skew_preserves_identical_measurements(self):
        def run(batch):
            s=SixAxisSampler();out=[]
            for first in range(0,2000,batch):
                for kind in (1,4):
                    for i in range(first,min(first+batch,2000)):
                        values=[i/1000,0,9.80665] if kind==1 else [0,i/2000,0]
                        gap,rows=s.push(self.event(kind,i*20_000_000+(2_000_000 if kind==4 else 0),values))
                        self.assertFalse(gap)
                        out.extend(rows)
            return out
        ordered=run(1)
        batched=run(32)
        self.assertEqual(len(batched),1999)
        self.assertEqual(batched,ordered)

    def test_real_gap_discards_older_callbacks_then_recovers(self):
        s=SixAxisSampler()
        for i in range(3):
            for kind in (1,4):
                s.push(self.event(kind,i*20_000_000,[0,0,0]))
        gap,rows=s.push(self.event(1,200_000_000,[0,0,9.80665]))
        self.assertTrue(gap)
        self.assertEqual(rows,[])
        self.assertEqual(s.push(self.event(4,60_000_000,[0,0,99]))[1],[])
        rows=s.push(self.event(4,200_000_000,[0,0,0]))[1]
        self.assertEqual(len(rows),1)
        self.assertAlmostEqual(rows[0]['time_s'],.2)
        self.assertAlmostEqual(rows[0]['axes'][2],1)

    def test_duplicate_timestamp_resets_without_killing_reader(self):
        s=SixAxisSampler()
        s.push(self.event(1,0,[0,0,9.80665]))
        gap,rows=s.push(self.event(1,0,[0,0,9.80665]))
        self.assertTrue(gap)
        self.assertEqual(rows,[])


if __name__=='__main__':
    unittest.main()
