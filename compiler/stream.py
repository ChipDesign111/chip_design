"""Validate resident repeated inference on full SoC RTL via Debug SBA requests."""
import csv
import hashlib
import json
from pathlib import Path
import re
import struct
import time

import numpy as np

from .compiler import quantize
from .runtime import BASE, ROOT
from .sim import execute, words


def simulate_stream(package, inputs, directory, *, vsim='vsim', timeout=7200):
    meta = package.metadata
    for name, digest in meta['source_sha256'].items():
        if hashlib.sha256((ROOT/name).read_bytes()).hexdigest() != digest:
            raise ValueError('Source changed after compilation: '+name)
    testbench_digest = hashlib.sha256((ROOT/'test/int8/tb_resident_stream.sv').read_bytes()).hexdigest()
    if not meta.get('resident') or meta['input_shape'][0] != 1:
        raise ValueError('Resident batch-one package required')
    inputs = np.asarray(inputs, dtype=np.float32)
    if inputs.ndim != 2 or list(inputs.shape[1:]) != meta['input_shape'][1:]:
        raise ValueError('Input stream shape mismatch')
    if not len(inputs) or not np.isfinite(inputs).all():
        raise ValueError('Nonempty finite input stream required')
    directory = Path(directory).resolve(); directory.mkdir(parents=True, exist_ok=False)
    package.write(directory, inputs[:1])
    work = directory/'simulation'; work.mkdir()
    (work/'firmware.hex').write_bytes((directory/'firmware.hex').read_bytes())
    tensor = meta['tensors'][meta['input']]
    input_words = tensor['stride']//4
    packed = []
    addresses, masks = {}, {}
    for name, t in meta['tensors'].items():
        for i in range(t['shape'][1]):
            addr = t['address']+i
            masks[addr & -4] = masks.get(addr & -4, 0) | (255 << ((addr & 3)*8))
    addresses = sorted(masks)
    expected = []
    for x in inputs:
        q = quantize(x, tensor['scale']).tobytes().ljust(input_words*4, b'\0')
        packed.extend(struct.unpack('<%dI' % input_words, q))
        image = bytearray(8192)
        for name, value in package.reference(x[None]).items():
            start = meta['tensors'][name]['address']-BASE
            image[start:start+value.size] = value.tobytes()
        expected.extend(struct.unpack_from('<I', image, a-BASE)[0] for a in addresses)
    protected = np.zeros(8192, dtype=np.uint8)
    protected[:meta['code_bytes']] = 1
    for item in meta['allocations']:
        if item['name'].startswith('tensor:') or item['name'] == 'cpu_int32_accumulators':
            continue
        start = item['address']-BASE
        protected[start:start+item['bytes']] = 1
    protect_words = [sum(int(protected[i+j]) << j for j in range(4)) for i in range(0, 8192, 4)]
    words(work/'config.hex', [len(inputs), tensor['address'], input_words, len(addresses), meta['npu_core_starts'], 0, 0, 0])
    words(work/'inputs.hex', packed); words(work/'expected.hex', expected)
    words(work/'addresses.hex', addresses); words(work/'masks.hex', [masks[a] for a in addresses])
    words(work/'protect.hex', protect_words)
    sources = []
    for line in (ROOT/'rtl/filelist.f').read_text().splitlines():
        line = line.strip()
        if line and not line.startswith('//'):
            sources.append('+incdir+'+(ROOT/line[8:]).as_posix() if line.startswith('+incdir+') else (ROOT/line).as_posix())
    sources.append((ROOT/'test/int8/tb_resident_stream.sv').as_posix())
    (work/'soc.f').write_text('\n'.join(sources)+'\n')
    (work/'run.do').write_text('onerror {quit -code 1}\nonbreak {resume}\nvlib work\nvmap work work\nvlog -sv -f soc.f\nvsim -suppress 12110 -onfinish stop work.tb_resident_stream\nrun -all\nquit -code 0\n')
    text, seconds = execute([vsim, '-c', '-do', 'do run.do'], work, 'soc.log', timeout)
    match = re.search(r'RESIDENT_STREAM_PASS ([^\r\n]+)', text)
    if not match:
        raise RuntimeError('No resident stream PASS')
    with (work/'readback.csv').open() as handle:
        rows = [{k: int(v) for k, v in r.items()} for r in csv.DictReader(handle)]
    if len(rows) != len(inputs)+min(3, len(inputs)):
        raise RuntimeError('Incomplete stream readback')
    result = dict(passed=True, frames=len(inputs), counters={k: int(v) for k,v in re.findall(r'(\w+)=(\d+)', match[1])},
                  measured=rows, elapsed_seconds=seconds, firmware_sha256=hashlib.sha256((directory/'firmware.bin').read_bytes()).hexdigest(),
                  input_sha256=hashlib.sha256(inputs.tobytes()).hexdigest(),
                  testbench_sha256=testbench_digest,
                  scope='Full SoC RTL, actual CPU/NPU arithmetic, all tensor SBA readback, resident weights, compressed idle time; no JTAG bit-rate or sensor I/O validation')
    (directory/'stream_result.json').write_text(json.dumps(result, indent=2)+'\n')
    return result
