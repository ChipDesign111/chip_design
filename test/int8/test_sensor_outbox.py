"""Execute the actual Android callback outbox on a local JVM, no phone writes."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[2]


class SensorOutboxTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'),'JDK required')
    def test_callback_snapshot_order_and_explicit_overflow(self):
        with tempfile.TemporaryDirectory() as directory:
            subprocess.run(['javac','--release','8','-Xlint:-options','-d',directory,
                str(ROOT/'model/sensor_distilled/android/app/SensorOutbox.java'),
                str(ROOT/'test/int8/java/SensorOutboxTest.java')],capture_output=True,check=True)
            result=subprocess.run(['java','-cp',directory,'SensorOutboxTest'],capture_output=True,text=True,check=True,timeout=5)
        event=json.loads(result.stdout)
        self.assertEqual(event['values'],[1,2,3]);self.assertEqual(event['seq'],1)
        self.assertEqual(event['time_ns'],20000000);self.assertEqual(event['callback_ns'],21000000)


if __name__=='__main__':unittest.main()
