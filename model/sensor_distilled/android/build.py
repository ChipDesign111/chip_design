"""Build the temporary sensor reader using local javac and official Google D8.

Example: python model/sensor_distilled/android/build.py --d8 tools/local/android/r8.jar
Dependencies are not downloaded by this script; no phone is accessed.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[3]


def build(d8, out, source=None):
    d8, out = Path(d8).resolve(), Path(out).resolve()
    source = Path(source).resolve() if source else Path(__file__).with_name('SensorStream.java')
    out.parent.mkdir(parents=True, exist_ok=True)
    # Isolate each build so removed anonymous classes cannot enter the new dex.
    with tempfile.TemporaryDirectory(prefix='collector_',dir=out.parent) as directory:
        classes=Path(directory)
        subprocess.run(['javac','--release','8','-Xlint:-options','-d',str(classes),str(source)], check=True)
        subprocess.run(['java','-cp',str(d8),'com.android.tools.r8.D8','--min-api','26',
                        '--output',str(out),*[str(p) for p in classes.rglob('*.class')]], check=True)
    meta = {name:hashlib.sha256(path.read_bytes()).hexdigest() for name,path in
            (('source_sha256',source),('d8_sha256',d8),('dex_sha256',out))}
    out.with_suffix('.json').write_text(json.dumps(meta,indent=2)+'\n', encoding='utf-8')
    print('Built',out,'bytes',out.stat().st_size)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--d8',type=Path,required=True)
    p.add_argument('--out',type=Path,default=ROOT/'tools/local/android/sensor-reader.zip')
    p.add_argument('--source',type=Path,help='Optional standalone Java diagnostic source')
    a = p.parse_args()
    build(a.d8,a.out,a.source)
