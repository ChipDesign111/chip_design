"""Audit/sanitize tracked public text and compressed reports without extracting archives.

Preserves RTL, model/fixture binaries and legal attribution. Hashes embedded in
historical evidence keep their original meaning; the ledger binds public copies.
Local identities are supplied on the command line and never saved in the ledger.
"""
import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tarfile

ROOT=Path(__file__).resolve().parents[1]
LEDGER=ROOT/'report/public_release_redactions.json'


def sha(data):return hashlib.sha256(data).hexdigest()


def public_bytes(path,data):
    """Hash the public Git representation, respecting -text evidence paths."""
    attribute=subprocess.check_output(['git','check-attr','text','--',str(path.relative_to(ROOT))],cwd=ROOT).decode()
    if attribute.rstrip().endswith(': unset') or b'\0' in data:return data
    return data.replace(b'\r\n',b'\n')


def tracked():
    return [ROOT/p for p in subprocess.check_output(['git','ls-files','-z'],cwd=ROOT).decode().split('\0') if p]


def transform(data,args,prose=False):
    if b'\0' in data:return data
    try:text=data.decode('utf-8')
    except UnicodeError:return data
    # Normalize environmental paths, including JSON-escaped Windows separators.
    text=re.sub(r'(?i)\b[A-Z]:[\\/]+(?:[^\s\"\x27\x60<>\r\n,;{}\[\]]+[\\/])*(?:advanced_chip_study|chip_design)(?:[\\/]+chip_design)?(?:[\\/]+tmp[\\/]+[^\\/\s\"\x27\x60<>\r\n,;{}\[\]]+)?',
                '<PROJECT_ROOT>',text)
    text=re.sub(r'/mnt/[a-z]/[^\s\"\x27\x60<>\r\n,;{}\[\]]*?/(?:chip_design/chip_design|chip_design)(?=/)',
                '/path/to/project',text)
    text=re.sub(r'(?i)\b[A-Z]:[\\/]+Users[\\/]+[^\\/\s\"\x27\x60<>\r\n]+','C:/Users/USER',text)
    text=re.sub(r'/(?:data/home|public/home|home)/[^/\s\"\x27\x60<>\r\n,;{}\[\]]+','/home/USER',text)
    text=re.sub(r'(?i)(?<![A-Za-z0-9])s[0-9]{10}(?![A-Za-z0-9])','EDA_USER',text)
    text=re.sub(r'\btc-[0-9a-fA-F]{12}\b','eda-host',text)
    text=re.sub(r'\b([0-9]{3,5})@[A-Za-z0-9_.-]+',r'\1@license-server',text)
    text=re.sub(r'GPU-[0-9a-fA-F-]{32,}','GPU-UUID',text)
    for old,new in args.host_map:
        # Do not rewrite application package names or public repository URLs.
        text=re.sub(r'(?<![.A-Za-z0-9_/])'+re.escape(old)+r'(?![.A-Za-z0-9_])',lambda m:new,text)
    for identity in args.identity:
        text=re.sub(r'(?<![A-Za-z0-9])'+re.escape(identity)+r'(?![A-Za-z0-9])','CONTRIBUTOR',text,flags=re.I)
    text=text.replace('CONTRIBUTOR','development')
    text=text.replace('development_int8_tiled_tsmc180','har_int8_tiled_tsmc180').replace('development_rtl_tsmc180_lab4','har_rtl_tsmc180_lab4')
    if prose:
        destinations=[]
        def protect(match):
            destinations.append(match[1]);return '](__PUBLIC_LINK_'+str(len(destinations)-1)+'__)'
        text=re.sub(r'\]\(([^)\n]+)\)',protect,text)
        for old,new in [('课程残项','参考流程残项'),('课程','参考流程'),('讲义','参考流程文档'),
                        ('本机','本地'),('本轮','该次验证'),('本次','该次'),('我会','流程将'),
                        ('我们','本项目'),('你可以','可'),('你需要','需要'),('你的','所用'),
                        ('FPGA 同学','FPGA 集成者'),('板级同学','板级集成者'),('同学负责','板级集成'),
                        ('同学解压','解压'),('用户本地完整回归','本地完整回归'),
                        ('经用户确认后','经设备所有者授权后'),('用户确认失效后主动停止/重连','测试期间在失效后手动停止或重连')]:
            text=text.replace(old,new)
        for i,destination in enumerate(destinations):text=text.replace('__PUBLIC_LINK_'+str(i)+'__',destination)
    return text.encode('utf-8')


def archive(data,args):
    raw=gzip.decompress(data)
    if tarfile.is_tarfile(io.BytesIO(raw)):
        output=io.BytesIO();changed=False
        with tarfile.open(fileobj=io.BytesIO(raw),mode='r:') as source,tarfile.open(fileobj=output,mode='w:') as dest:
            for member in source:
                name=transform(member.name.encode(),args).decode()
                link=transform(member.linkname.encode(),args).decode()
                content=source.extractfile(member).read() if member.isfile() else None
                public=transform(content,args,member.name.endswith('.md')) if content is not None else None
                changed|=name!=member.name or link!=member.linkname or content!=public or bool(member.uname or member.gname or member.uid or member.gid)
                member.name=name;member.linkname=link;member.uname='';member.gname='';member.uid=0;member.gid=0;member.mtime=0
                if public is not None:member.size=len(public)
                dest.addfile(member,io.BytesIO(public) if public is not None else None)
        return gzip.compress(output.getvalue(),mtime=0) if changed else data
    public=transform(raw,args)
    return gzip.compress(public,mtime=0) if public!=raw else data


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--apply',action='store_true');p.add_argument('--identity',action='append',default=[])
    p.add_argument('--host-map',action='append',default=[])
    args=p.parse_args();args.host_map=[pair.split('=',1) for pair in args.host_map]
    ledger=json.loads(LEDGER.read_text(encoding='utf-8')) if LEDGER.exists() else {'schema_version':1,'scope':'Working-tree public copies; Git history is not rewritten. Embedded historical digests refer to original artifacts, not redacted bytes.','files':{}}
    changed=[]
    for path in tracked():
        relative=path.relative_to(ROOT).as_posix()
        if relative.startswith('rtl/') or path==LEDGER or relative in ('tools/public_release.py','test/eda/test_public_release.py'):continue
        original=path.read_bytes()
        public=archive(original,args) if path.suffix=='.gz' else transform(original,args,path.suffix=='.md')
        if public==original:continue
        changed.append(relative)
        if args.apply:
            path.write_bytes(public)
            previous=ledger['files'].get(relative,{})
            entry=dict(previous)
            entry.update(original_sha256=previous.get('original_sha256',sha(original)),public_sha256=sha(public_bytes(path,public)))
            ledger['files'][relative]=entry
    if args.apply:
        LEDGER.write_text(json.dumps(ledger,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    print(json.dumps({'mode':'apply' if args.apply else 'check','files':len(changed),'paths':changed},ensure_ascii=False))
    return 0 if args.apply or not changed else 1


if __name__=='__main__':raise SystemExit(main())
