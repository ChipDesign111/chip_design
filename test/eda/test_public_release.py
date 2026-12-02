"""Public text transforms must preserve quoting, JSON, links and numeric evidence."""
import argparse
import gzip
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import unittest

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('release',ROOT/'tools/public_release.py')
release=importlib.util.module_from_spec(spec);spec.loader.exec_module(release)


class PublicReleaseTests(unittest.TestCase):
    def setUp(self):self.args=argparse.Namespace(identity=['exampleperson'],host_map=[['examplehost','eda-server']])
    def test_shell_quote_preserved(self):
        text=b"Set-Location 'C:\\Users\\exampleperson\\Desktop\\advanced_chip_study\\tmp\\work'\n"
        self.assertEqual(release.transform(text,self.args),b"Set-Location '<PROJECT_ROOT>'\n")
    def test_json_and_measurement_preserved(self):
        raw=json.dumps(dict(path=r'C:\Users\exampleperson\project',setup=.194,hold=.069)).encode()
        doc=json.loads(release.transform(raw,self.args))
        self.assertEqual((doc['setup'],doc['hold']),(.194,.069));self.assertNotIn('exampleperson',doc['path'])
    def test_package_names_are_not_ssh_aliases(self):
        text=b'org.examplehost.sensor ssh examplehost'
        self.assertEqual(release.transform(text,self.args),b'org.examplehost.sensor ssh eda-server')
    def test_doc_link_destinations_preserved(self):
        text='[讲义](讲义34步与文件对照.md)'.encode()
        result=release.transform(text,self.args,True).decode()
        self.assertIn('](讲义34步与文件对照.md)',result)
    def test_archive_is_sanitized_without_extracting(self):
        buf=io.BytesIO();data=b'/home/exampleperson/design setup=0.194 hold=0.069\n'
        with tarfile.open(fileobj=buf,mode='w:') as tar:
            member=tarfile.TarInfo('timing.log');member.size=len(data);member.uname='exampleperson';member.uid=123
            tar.addfile(member,io.BytesIO(data))
        original=gzip.compress(buf.getvalue());public=release.archive(original,self.args)
        with tarfile.open(fileobj=io.BytesIO(public),mode='r:gz') as tar:
            member=tar.getmember('timing.log');self.assertEqual(member.uname,'');self.assertEqual(member.uid,0)
            self.assertIn(b'setup=0.194 hold=0.069',tar.extractfile(member).read())
        self.assertEqual(release.archive(public,self.args),public)
    def test_legal_attribution_kept(self):
        text=b'Copyright Holder <author@example.org> SPDX-License-Identifier: Apache-2.0\n'
        self.assertEqual(release.transform(text,self.args),text)
    def test_inline_home_placeholders_keep_surrounding_prose(self):
        text='路径为`/home/USER`或`C:/Users/USER`，按实际环境替换。'.encode()
        self.assertEqual(release.transform(text,self.args,True),text)


if __name__=='__main__':unittest.main()
