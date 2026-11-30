"""Read-only bundled resources and persistent user data are separate."""
import os
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
FROZEN=bool(getattr(sys,'frozen',False))
ROOT=HERE.parents[1] if not FROZEN else HERE


def tool_assets():
    return HERE/'tools' if FROZEN else ROOT/'tools/local'


def state_dir():
    if FROZEN:
        return Path(os.environ.get('LOCALAPPDATA',Path.home()/'AppData/Local'))/'AdvancedChipStudy/SensorHAR'
    return ROOT/'tools/local/sensor_distilled'
