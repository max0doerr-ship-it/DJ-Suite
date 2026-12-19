"""QueSet: automatic, phrase-aware hotcues for Serato DJ Pro."""

__version__ = "0.9.0"

import sys as _sys
from pathlib import Path


def base_dir() -> Path:
    """Where assets/ is: next to the queset package (also when DJ Suite.exe runs QueSet's code from
    DJ Suite's queset folder), or inside QueSet.exe's bundle."""
    here = Path(__file__).resolve().parents[1]
    if (here / "assets").is_dir():
        return here
    return Path(getattr(_sys, "_MEIPASS", here))


def is_queset_exe() -> bool:
    """Running as QueSet.exe itself, not as Python or inside DJ Suite.exe (which also says frozen)."""
    return bool(getattr(_sys, "frozen", False)) and Path(_sys.executable.replace("\\", "/")).stem.lower() == "queset"
