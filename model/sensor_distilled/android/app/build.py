"""Build/sign the auditable sensor-only APK locally; never installs or launches.

Uses official Android SDK platform31/build-tools34 and the existing D8 jar.
The generated local demo signing key is not a user's signing credential.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import zipfile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[3]


def build(sdk,d8,out):
    sdk=Path(sdk).resolve();d8=Path(d8).resolve();out=Path(out).resolve()
    android=next(sdk.rglob('android.jar'));aapt=next(sdk.rglob('aapt2.exe'))
    signer=next(sdk.rglob('apksigner.jar'));zipalign=next(sdk.rglob('zipalign.exe'))
    sources=[HERE/'AndroidManifest.xml',HERE/'MainActivity.java',HERE/'SensorService.java',HERE.parent/'SensorStream.java']
    hashes={p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sources}
    fingerprint=hashlib.sha256(json.dumps(hashes,sort_keys=True).encode()).hexdigest()
    out.parent.mkdir(parents=True,exist_ok=True)
    keystore=out.parent/'sensor-demo.jks'
    if not keystore.exists():
        subprocess.run(['keytool','-genkeypair','-keystore',str(keystore),'-alias','sensor-demo',
            '-keyalg','RSA','-keysize','2048','-validity','3650','-dname','CN=AdvancedChipStudy local sensor demo',
            '-storepass','android','-keypass','android','-noprompt'],check=True)
    with tempfile.TemporaryDirectory(prefix='apk_',dir=out.parent) as directory:
        work=Path(directory);classes=work/'classes';classes.mkdir();dex=work/'dex';dex.mkdir()
        info=work/'BuildInfo.java'
        info.write_text('package org.chipdesign.sensorstream; public final class BuildInfo { public static final String SOURCE_SHA256="'+fingerprint+'"; }\n')
        subprocess.run(['javac','--release','8','-encoding','UTF-8','-classpath',str(android),'-d',str(classes),
            str(info),*[str(p) for p in sources if p.suffix=='.java']],check=True)
        subprocess.run(['java','-cp',str(d8),'com.android.tools.r8.D8','--min-api','26','--lib',str(android),
            '--output',str(dex),*[str(p) for p in classes.rglob('*.class')]],check=True)
        unsigned=work/'unsigned.apk';aligned=work/'aligned.apk'
        subprocess.run([str(aapt),'link','--manifest',str(HERE/'AndroidManifest.xml'),'-I',str(android),'-o',str(unsigned)],check=True)
        with zipfile.ZipFile(unsigned,'a',compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(dex/'classes.dex','classes.dex')
        subprocess.run([str(zipalign),'-f','4',str(unsigned),str(aligned)],check=True)
        subprocess.run(['java','-jar',str(signer),'sign','--ks',str(keystore),'--ks-key-alias','sensor-demo',
            '--ks-pass','pass:android','--key-pass','pass:android','--out',str(out),str(aligned)],check=True)
        subprocess.run(['java','-jar',str(signer),'verify','--verbose',str(out)],check=True)
    manifest=dict(package='org.chipdesign.sensorstream',source_sha256=fingerprint,source_files=hashes,
        apk_sha256=hashlib.sha256(out.read_bytes()).hexdigest(),bytes=out.stat().st_size,
        permissions=['android.permission.INTERNET','android.permission.FOREGROUND_SERVICE'],
        scope='Built and signature-verified only; no install or phone execution by this build script')
    out.with_suffix('.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print('BUILT_NOT_INSTALLED',out,'bytes',out.stat().st_size)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sdk',type=Path,required=True)
    parser.add_argument('--d8',type=Path,required=True)
    parser.add_argument('--out',type=Path,default=ROOT/'tools/local/android/sensor-stream-app.apk')
    args=parser.parse_args();build(args.sdk,args.d8,args.out)
