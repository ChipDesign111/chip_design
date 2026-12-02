"""Mailbox/order/error tests only; no physical board or fake accuracy claims."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from fpga.sensor_demo import SensorBoard


class Bus:
    def __init__(self):self.calls=[];self.boot_status=0;self.mail=[0]*10;self.scores=[1,2,3,4,9,0xfffffffb]
    def command(self,text):self.calls.append(text)
    def reset_halt(self):self.calls.append('reset');self.boot_status=0
    def load(self,image):self.calls.append('load');self.boot_status=0x800
    def resume(self,address):self.calls.append(('resume',address));self.mail[2]=1
    def write_word(self,address,value):
        self.calls.append((address,value))
        if address==0x1003c:self.boot_status=0x2800
        elif address==0x80001fc8:
            computed=value>=128 and value%16==0
            self.mail=[value,150000,1,148000,1533,max(0,(value-128)//16+1),5,value,int(computed),value]
    def read_words(self,address,count):
        if address==0x1003c:return [self.boot_status]
        if address==0x80001fd4:return [self.mail[2]]
        if address==0x80001fcc:return self.mail[:count]
        if address==0x80000200:return self.scores
        raise AssertionError(hex(address))


class BoardMailboxTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)
        blob=bytes(8192);(self.path/'firmware.bin').write_bytes(blob)
        self.meta=dict(classes=6,firmware_sha256=hashlib.sha256(blob).hexdigest(),symbols={
            'sensor_sample':{'address':0x80000100},'output_scores':{'address':0x80000200}})
        (self.path/'firmware.json').write_text(json.dumps(self.meta));self.bus=Bus();self.board=SensorBoard(self.bus,self.path)
    def tearDown(self):self.temp.cleanup()
    def test_boot_order_and_sysbus(self):
        self.board.boot();self.assertEqual(self.bus.calls[:3],['reset','riscv set_mem_access sysbus','load'])
        self.assertEqual(self.bus.calls[-2:],[(0x1003c,0xb007c0de),('resume',0x10000)])
    def test_packing_and_publish_after_payload(self):
        self.board.boot();result=self.board.step([-1,-2,3,-4,5,-6])
        self.assertIn('0xfffeffff',self.bus.calls[-2]);self.assertEqual(self.bus.calls[-1],(0x80001fc8,1))
        self.assertFalse(result['new_prediction'])
    def test_first_inference_and_signed_scores(self):
        self.board.boot()
        for _ in range(128):result=self.board.step([0]*6)
        self.assertEqual(result['label'],5);self.assertEqual(result['scores'][-1],-5)
    def test_invalid_input_does_not_publish(self):
        self.board.boot();before=len(self.bus.calls)
        with self.assertRaises(ValueError):self.board.step([0,0,0,0,0,4096])
        self.assertEqual(len(self.bus.calls),before)
    def test_bad_image_rejected_before_access(self):
        (self.path/'firmware.bin').write_bytes(bytes(8))
        with self.assertRaises(ValueError):SensorBoard(self.bus,self.path)
        self.assertEqual(self.bus.calls,[])


if __name__=='__main__':unittest.main()
