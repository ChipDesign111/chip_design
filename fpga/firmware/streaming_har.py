"""Build a resident HAR image with a single-slot SRAM mailbox.

The image is loaded once.  A host then writes 64 signed INT8 feature bytes to
INPUT_ADDRESS and commits a nonzero request sequence at MAILBOX_ADDRESS + 8.
The CPU runs the existing 64 -> 32 -> 6 NPU task, copies hidden activations,
six INT32 scores and the class back to SRAM, then publishes response_seq last.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TEST_DIR = ROOT / "test" / "int8"
if str(TEST_DIR) not in sys.path:
    sys.path.insert(0, str(TEST_DIR))

from assembler import Assembler  # noqa: E402
from run import make_case  # noqa: E402


BASE = 0x80000000
NPU_BASE = 0x70000000
W1_ADDRESS = BASE + 0x1000
W2_ADDRESS = BASE + 0x1800
BIAS1_ADDRESS = BASE + 0x1900
BIAS2_ADDRESS = BASE + 0x1980
INPUT_ADDRESS = BASE + 0x1A00
OUTPUT_ADDRESS = BASE + 0x1B00
MAILBOX_ADDRESS = BASE + 0x1FC0

MAGIC = 0x48415231  # "HAR1"
VERSION = 1
COMMAND_INFER = 1
INPUT_BYTES = 64
OUTPUT_WORDS = 15
OUTPUT_BYTES = 60

REQUEST_SEQ = 8
RESPONSE_SEQ = 12
COMMAND = 16
REQUEST_BYTES = 20
STATUS = 24
ERROR = 28
CYCLES = 32
EXECUTIONS = 36
CLASS = 40
OUTPUT_BYTES_FIELD = 44
INPUT_ADDRESS_FIELD = 48
OUTPUT_ADDRESS_FIELD = 52
PACKAGE_TAG_LOW = 56
PACKAGE_TAG_HIGH = 60

READY = 1
BUSY = 2
DONE = 3
FAILED = 4
BAD_COMMAND = 1
BAD_LENGTH = 2
NPU_FAILURE = 3


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _pack_words(values: list[int]) -> list[int]:
    if len(values) % 4:
        raise ValueError("Packing requires a multiple of four bytes")
    return [
        sum((values[index + lane] & 0xFF) << (lane * 8) for lane in range(4))
        for index in range(0, len(values), 4)
    ]


def _zero_region(memory: list[int], start: int, end: int) -> None:
    if start % 4 or end % 4 or start > end:
        raise ValueError("Mailbox regions must be word aligned")
    memory[start // 4 : end // 4] = [0] * ((end - start) // 4)


def _copy_bias(a: Assembler, source: int, destination: int, count: int) -> None:
    a.li(5, source)
    a.li(6, NPU_BASE + destination)
    for index in range(count):
        a.lw(8, 5, index * 4)
        a.sw(8, 6, index * 4)


def _copy_loop(
    a: Assembler,
    label: str,
    source_register: int,
    destination_register: int,
    count_register: int,
) -> None:
    a.label(label)
    a.lw(8, source_register)
    a.sw(8, destination_register)
    a.addi(source_register, source_register, 4)
    a.addi(destination_register, destination_register, 4)
    a.addi(count_register, count_register, -1)
    a.branch("bne", count_register, 0, label)


def _program(mult: int, shift: int, package_tag: int) -> Assembler:
    a = Assembler()
    a.compact_li = True
    tag_low = package_tag & 0xFFFFFFFF
    tag_high = (package_tag >> 32) & 0xFFFFFFFF

    # Configure the existing MODE=0 HAR NPU once.  Only the input and request
    # sequence change between later runs.
    a.li(20, NPU_BASE)
    a.li(21, MAILBOX_ADDRESS)
    a.li(5, W1_ADDRESS)
    a.sw(5, 20, 0x20)
    a.li(5, W2_ADDRESS)
    a.sw(5, 20, 0x24)
    a.li(5, mult)
    a.sw(5, 20, 0x10)
    a.li(5, shift)
    a.sw(5, 20, 0x14)
    a.li(5, 1)
    a.sw(5, 20, 0x18)
    a.li(5, 0)
    a.sw(5, 20, 0x3C)
    _copy_bias(a, BIAS1_ADDRESS, 0x9C0, 32)
    _copy_bias(a, BIAS2_ADDRESS, 0xA40, 6)

    # Publish immutable identity and software-owned defaults.  request_seq and
    # response_seq remain zero in the loaded image.
    def put(offset: int, value: int) -> None:
        a.li(5, value)
        a.sw(5, 21, offset)

    put(0, MAGIC)
    put(4, VERSION)
    put(COMMAND, COMMAND_INFER)
    put(REQUEST_BYTES, INPUT_BYTES)
    put(ERROR, 0)
    put(CYCLES, 0)
    put(EXECUTIONS, 0)
    put(CLASS, 0)
    put(OUTPUT_BYTES_FIELD, OUTPUT_BYTES)
    put(INPUT_ADDRESS_FIELD, INPUT_ADDRESS)
    put(OUTPUT_ADDRESS_FIELD, OUTPUT_ADDRESS)
    put(PACKAGE_TAG_LOW, tag_low)
    put(PACKAGE_TAG_HIGH, tag_high)
    # CV32E40P can reset with cycle counting inhibited. Clear
    # mcountinhibit.CY (bit 0) while inhibiting the other optional counters.
    a.li(5, -2)
    a.emit(
        (0x320 << 20) | (5 << 15) | (1 << 12) | 0x73,
        "csrw mcountinhibit, x5 # enable mcycle",
    )
    a.emit(0x0FF0000F, "fence iorw, iorw")
    put(STATUS, READY)
    a.li(22, 0)

    a.label("wait_request")
    a.lw(23, 21, REQUEST_SEQ)
    a.branch("beq", 23, 22, "wait_request")
    a.branch("beq", 23, 0, "wait_request")
    a.lw(5, 21, COMMAND)
    a.li(6, COMMAND_INFER)
    a.branch("bne", 5, 6, "bad_command")
    a.lw(5, 21, REQUEST_BYTES)
    a.li(6, INPUT_BYTES)
    a.branch("bne", 5, 6, "bad_length")

    a.li(5, BUSY)
    a.sw(5, 21, STATUS)
    a.li(5, 0)
    a.sw(5, 21, ERROR)
    a.rdcycle(10)

    # Copy one 64-byte feature vector from SRAM into the NPU input window.
    a.li(5, INPUT_ADDRESS)
    a.li(6, NPU_BASE + 0x40)
    a.li(7, 16)
    _copy_loop(a, "copy_input", 5, 6, 7)
    a.li(5, 1)
    a.sw(5, 20, 0)

    a.label("poll_npu")
    a.lw(5, 20, 4)
    a.addi(0, 0, 0)
    a.addi(0, 0, 0)
    a.andi(6, 5, 1)
    a.branch("bne", 6, 0, "npu_done")
    a.andi(6, 5, 4)
    a.branch("bne", 6, 0, "npu_failure")
    a.jump("poll_npu")
    a.label("npu_done")
    a.li(6, 1)
    a.branch("bne", 5, 6, "npu_failure")

    # The NPU output format is eight hidden words, six score words and class.
    a.li(5, NPU_BASE + 0xA80)
    a.li(6, OUTPUT_ADDRESS)
    a.li(7, 8)
    _copy_loop(a, "copy_hidden", 5, 6, 7)
    a.li(5, NPU_BASE + 0xB00)
    a.li(6, OUTPUT_ADDRESS + 32)
    a.li(7, 6)
    _copy_loop(a, "copy_scores", 5, 6, 7)
    a.lw(5, 20, 8)
    a.li(6, OUTPUT_ADDRESS)
    a.sw(5, 6, 56)
    a.sw(5, 21, CLASS)

    # Acknowledge DONE so the next request starts from a clean NPU status.
    a.li(5, 2)
    a.sw(5, 20, 0)
    a.lw(5, 21, EXECUTIONS)
    a.addi(5, 5, 1)
    a.sw(5, 21, EXECUTIONS)
    a.rdcycle(11)
    a.sub(11, 11, 10)
    a.sw(11, 21, CYCLES)
    a.li(5, DONE)
    a.sw(5, 21, STATUS)
    a.emit(0x0FF0000F, "fence iorw, iorw")
    a.sw(23, 21, RESPONSE_SEQ)
    a.addi(22, 23, 0)
    a.jump("wait_request")

    a.label("bad_command")
    a.li(9, BAD_COMMAND)
    a.jump("publish_error")
    a.label("bad_length")
    a.li(9, BAD_LENGTH)
    a.jump("publish_error")
    a.label("npu_failure")
    a.li(5, 2)
    a.sw(5, 20, 0)
    a.li(9, NPU_FAILURE)

    a.label("publish_error")
    a.sw(9, 21, ERROR)
    a.li(5, FAILED)
    a.sw(5, 21, STATUS)
    a.emit(0x0FF0000F, "fence iorw, iorw")
    a.sw(23, 21, RESPONSE_SEQ)
    a.addi(22, 23, 0)
    a.jump("wait_request")
    a.resolve()
    return a


def build_package(directory: str | Path) -> dict:
    """Create a complete streaming image and fixture files."""
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)

    memory = make_case(10000)
    if memory[0x1F0C // 4] != W1_ADDRESS:
        raise RuntimeError("Trained model must use the canonical W1 address")
    mult = memory[0x1F00 // 4]
    shift = memory[0x1F04 // 4]
    if (mult, shift) != (1064, 20):
        raise RuntimeError("Unexpected trained requantization parameters")

    weights_bytes = (ROOT / "model/export/weights_int8.npz").read_bytes()
    quant_bytes = (ROOT / "model/export/quant_params.json").read_bytes()
    package_tag = int.from_bytes(
        hashlib.sha256(weights_bytes + quant_bytes).digest()[:8], "little"
    )

    _zero_region(memory, 0x1A00, 0x2000)
    _zero_region(memory, 0x18C0, 0x1900)
    program = _program(mult, shift, package_tag)
    code = struct.pack("<%dI" % len(program.words), *program.words)
    if len(code) > 0x1000:
        raise RuntimeError(f"Streaming program is {len(code)} bytes, limit is 4096")
    memory[: len(program.words)] = program.words
    image = struct.pack("<2048I", *memory)

    fixture = json.loads((TEST_DIR / "har_uci24.json").read_text(encoding="utf-8"))
    inputs = fixture["x_int8"]
    rounds = []
    input_words: list[int] = []
    expected_words: list[int] = []
    classes: list[int] = []
    input_dir = directory / "inputs"
    input_dir.mkdir(exist_ok=True)
    simulation_rounds = len(inputs)
    for index, values in enumerate(inputs):
        if len(values) != INPUT_BYTES:
            raise RuntimeError(f"Fixture {index} is not 64-dimensional")
        source = make_case(10000 + index // 4)
        sample = index % 4
        golden = source[0x1C00 // 4 + sample * 16 : 0x1C00 // 4 + sample * 16 + 15]
        hidden = source[0x1C00 // 4 + sample * 16 : 0x1C00 // 4 + sample * 16 + 8]
        scores = source[0x1C00 // 4 + sample * 16 + 8 : 0x1C00 // 4 + sample * 16 + 14]
        category = source[0x1C00 // 4 + sample * 16 + 14]
        packed_input = _pack_words(values)
        input_words.extend(packed_input)
        expected_words.extend(golden)
        classes.append(category)
        (input_dir / f"{index:03d}.bin").write_bytes(bytes(value & 0xFF for value in values))
        rounds.append(
            {
                "fixture": index,
                "input_words": packed_input,
                "hidden_words": hidden,
                "scores": scores,
                "class": category,
                "output_words": golden,
            }
        )

    (directory / "firmware.bin").write_bytes(image)
    (directory / "firmware.hex").write_text(
        "".join(f"{word:08x}\n" for word in struct.unpack("<2048I", image)),
        encoding="ascii",
        newline="\n",
    )
    (directory / "firmware.S").write_text(
        "\n".join(program.listing) + "\n", encoding="utf-8", newline="\n"
    )
    (directory / "tb_inputs.hex").write_text(
        "".join(f"{word:08x}\n" for word in input_words), encoding="ascii", newline="\n"
    )
    (directory / "tb_expected.hex").write_text(
        "".join(f"{word:08x}\n" for word in expected_words),
        encoding="ascii",
        newline="\n",
    )
    (directory / "tb_classes.hex").write_text(
        "".join(f"{word:08x}\n" for word in classes), encoding="ascii", newline="\n"
    )
    (directory / "vectors.json").write_text(
        json.dumps(
            {
                "source": "test/int8/har_uci24.json",
                "input_int8": inputs,
                "rounds": rounds,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    source_files = (
        "fpga/firmware/streaming_har.py",
        "test/int8/assembler.py",
        "test/int8/run.py",
        "test/int8/har_uci24.json",
        "model/export/weights_int8.npz",
        "model/export/quant_params.json",
    )
    metadata = {
        "format": "resident HAR ABI 1, 2048 x 32-bit little-endian words",
        "mode": "HAR batch=1 streaming mailbox",
        "architecture": "64->32->6",
        "code_bytes": len(code),
        "code_limit_bytes": 0x1000,
        "terminal_pc": program.labels["wait_request"],
        "image_sha256": _sha256(image),
        "package_tag": f"{package_tag:016x}",
        "source_sha256": {
            name: _sha256((ROOT / name).read_bytes()) for name in source_files
        },
        "mailbox": {
            "address": MAILBOX_ADDRESS,
            "magic": MAGIC,
            "version": VERSION,
            "input_address": INPUT_ADDRESS,
            "output_address": OUTPUT_ADDRESS,
            "input_bytes": INPUT_BYTES,
            "output_bytes": OUTPUT_BYTES,
            "fields": {
                "magic": 0,
                "version": 4,
                "request_seq": REQUEST_SEQ,
                "response_seq": RESPONSE_SEQ,
                "command": COMMAND,
                "input_bytes": REQUEST_BYTES,
                "status": STATUS,
                "error": ERROR,
                "cycles": CYCLES,
                "executions": EXECUTIONS,
                "class": CLASS,
                "output_bytes": OUTPUT_BYTES_FIELD,
                "input_address": INPUT_ADDRESS_FIELD,
                "output_address": OUTPUT_ADDRESS_FIELD,
                "package_tag_low": PACKAGE_TAG_LOW,
                "package_tag_high": PACKAGE_TAG_HIGH,
            },
            "status": {"ready": READY, "busy": BUSY, "done": DONE, "error": FAILED},
            "errors": {
                "bad_command": BAD_COMMAND,
                "bad_length": BAD_LENGTH,
                "npu_failure": NPU_FAILURE,
            },
        },
        "fixtures": len(rounds),
        "simulation_rounds": simulation_rounds,
        "clock_hz": 20_000_000,
        "cycle_scope": "mcycle from accepted input request to result publication",
    }
    (directory / "manifest.json").write_text(
        json.dumps(metadata, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT.parent / "fpga_workspace" / "firmware" / "streaming_har",
    )
    args = parser.parse_args()
    metadata = build_package(args.output)
    print(json.dumps(metadata["mailbox"], indent=2))
    print(f"Image: {args.output / 'firmware.bin'}")
    print(f"SHA-256: {metadata['image_sha256']}")


if __name__ == "__main__":
    main()
