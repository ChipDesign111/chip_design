"""Executable integration: current CPU/AXI/SRAM/DMA/NPU, never a mock FC."""
from pathlib import Path
import queue
import sys
import time
import unittest

import numpy as np

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'model/sensor_distilled'))
from integer_features import encode
from live_pc import LiveEngine
from rtl_runtime import RtlProcess,RtlWindowEngine


@unittest.skipUnless((ROOT/'tools/local/desktop_rtl/firmware.json').exists(),'Build native SoC RTL assets first')
class DesktopRtlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with np.load(ROOT/'model/sensor_distilled/export6/replay.npz') as z:cls.raw=encode(z['samples'][:160])
        ref=LiveEngine();cls.frames=[]
        for i,raw in enumerate(cls.raw):
            result=ref.push(raw.astype(float)/256,i/50)['prediction']
            if result:cls.frames.append(result)

    def compare(self,result,expected):
        for key in ('features','hidden','scores'):self.assertEqual(result[key],expected[key])
        self.assertEqual(result['label'],expected['label'])

    def test_continuous_cpu_ingress_and_snapshot_equivalence(self):
        p=RtlProcess();frames=[]
        try:
            for raw in self.raw:
                result=p.step(raw)
                if result['new_prediction']:frames.append(result)
            self.assertEqual(len(frames),3)
            for a,b in zip(frames,self.frames):self.compare(a,b)
            self.assertEqual(frames[-1]['npu_starts'],3)
            self.assertEqual(frames[-1]['dma_descriptors'],108)
            self.assertEqual(frames[-1]['dma_bytes'],6720)
            p.reboot()
            for raw in self.raw[-128:]:result=p.step(raw)
            self.compare(result,self.frames[-1])
            self.assertEqual(result['npu_starts'],1)
        finally:p.close()

    def test_async_result_is_read_from_rtl(self):
        engine=RtlWindowEngine()
        try:
            for i,raw in enumerate(self.raw):engine.push(raw.astype(float)/256,i/50)
            deadline=time.monotonic()+30;last=None
            while time.monotonic()<deadline:
                try:result=engine.results.get(timeout=.2)
                except queue.Empty:continue
                self.assertNotIn('error',result)
                last=result
                if result['sample']==160:break
            self.assertIsNotNone(last)
            self.assertEqual(last['backend'],'soc-rtl')
            self.assertEqual(last['sample'],160)
            self.compare(last,self.frames[-1])
        finally:engine.close()

    def test_delayed_delivery_preserves_window_and_discards_stale_rtl(self):
        engine=RtlWindowEngine()
        try:
            for i,raw in enumerate(self.raw[:128]):engine.push(raw.astype(float)/256,i/50)
            generation=engine.generation;engine.invalidate_results()
            self.assertGreater(engine.generation,generation)
            self.assertEqual(len(engine.raw),128);self.assertEqual(engine.samples,128)
            for i in range(128,160):engine.push(self.raw[i].astype(float)/256,i/50)
            deadline=time.monotonic()+30;last=None
            while time.monotonic()<deadline:
                try:result=engine.results.get(timeout=.2)
                except queue.Empty:continue
                self.assertNotIn('error',result)
                if result['generation']==engine.generation and result['sample']==160:last=result;break
            self.assertIsNotNone(last);self.compare(last,self.frames[-1])
            result=engine.push(self.raw[0].astype(float)/256,10)
            self.assertTrue(result['gap']);self.assertEqual(engine.samples,1)
        finally:engine.close()


if __name__=='__main__':unittest.main()
