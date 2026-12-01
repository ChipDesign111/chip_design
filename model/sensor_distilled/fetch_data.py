"""Download the frozen CC BY 4.0 UCI HAPT archive outside tracked model files."""
import argparse
import hashlib
from pathlib import Path
import urllib.request
import zipfile

URL = 'https://archive.ics.uci.edu/static/public/341/smartphone+based+recognition+of+human+activities+and+postural+transitions.zip'
SHA256 = '4ac4ae064227c07045a99551876b54d204837e995e298b6488559e209b3deb09'


def fetch(directory):
    directory = Path(directory).resolve(); directory.mkdir(parents=True, exist_ok=True)
    archive = directory/'hapt.zip'
    if not archive.exists():
        urllib.request.urlretrieve(URL, archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != SHA256:
        raise ValueError('HAPT archive differs from frozen dataset')
    root = directory/'hapt'; root.mkdir(exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        for item in z.infolist():
            if not (root/item.filename).resolve().is_relative_to(root):
                raise ValueError('Unsafe archive entry')
        z.extractall(root)
    return root


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    print(fetch(parser.parse_args().out))
