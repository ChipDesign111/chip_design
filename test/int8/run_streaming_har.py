"""Build and simulate the resident multi-request HAR FPGA image."""
from __future__ import annotations

import argparse
import datetime
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from fpga.firmware.streaming_har import build_package  # noqa: E402


def execute(command: list[str], directory: Path, name: str, marker: str) -> str:
    result = subprocess.run(
        command,
        cwd=directory,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=600,
    )
    (directory / f"{name}.log").write_text(result.stdout, encoding="utf-8")
    if result.returncode or marker not in result.stdout:
        print(result.stdout[-10000:])
        raise RuntimeError(f"{name} failed")
    print(f"{name}: PASS", flush=True)
    return result.stdout


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vsim", default="vsim")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    out = (args.out or HERE / "runs" / f"streaming_har_{stamp}").resolve()
    out.mkdir(parents=True, exist_ok=False)
    metadata = build_package(out)

    sources: list[str] = []
    for line in (ROOT / "rtl/filelist.f").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("+incdir+"):
            sources.append("+incdir+" + (ROOT / line[8:]).as_posix())
        elif line and not line.startswith("//"):
            sources.append((ROOT / line).as_posix())
    sources.append((HERE / "tb_streaming_har.sv").as_posix())
    (out / "soc.f").write_text("\n".join(sources) + "\n", encoding="utf-8")
    (out / "compile.do").write_text(
        "onerror {quit -code 1}\n"
        "vlib work\n"
        "vmap work work\n"
        "vlog -sv -f soc.f\n"
        "quit -code 0\n",
        encoding="ascii",
    )
    (out / "run.do").write_text(
        "onerror {quit -code 1}\n"
        "onbreak {resume}\n"
        "vsim -suppress 12110 -novopt -onfinish stop work.tb_streaming_har\n"
        "run -all\n"
        "quit -code 0\n",
        encoding="ascii",
    )
    execute([args.vsim, "-c", "-do", "do compile.do"], out, "compile", "Errors: 0")
    output = execute(
        [args.vsim, "-c", "-do", "do run.do"],
        out,
        "simulate",
        "STREAMING_HAR_PASS",
    )
    match = re.search(r"STREAMING_HAR_PASS ([^\r\n]+)", output)
    result = {
        "status": "PASS",
        "image_sha256": metadata["image_sha256"],
        "package_tag": metadata["package_tag"],
        "code_bytes": metadata["code_bytes"],
        "fixtures": metadata["fixtures"],
        "simulation": match.group(1) if match else "",
        "scope": (
            "Full CV32E40P/AXI/SRAM/DMA/NPU RTL; Debug SBA host boundary; "
            f"{metadata['simulation_rounds']} sequential requests"
        ),
    }
    (out / "result.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Results: {out}")


if __name__ == "__main__":
    main()
