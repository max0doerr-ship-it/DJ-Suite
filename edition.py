"""Which build of Setwing this is. One codebase, two builds that install side by side:

  dev   Setwing Dev: Max's own copy. Everything in it, FX included, and new builds first.
  beta  Setwing Beta: what testers get. The FX tab says "Coming later", and its code isn't there.

Each has its own folder, settings, shortcuts, icon and updates. installer/build.ps1 writes
edition.txt into the finished folder; a git checkout has none and counts as dev.

The app was called DJ Suite before, and up to 0.5.4 it was one app with just that name. Neither build replaces it: both copy its
settings the first time they open (djsuite.first_start) and leave it as it was.

Standard library only, and no imports from the suite but mac.py: djsuite_exe.py needs it before anything else.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import mac

NAMES = {"dev": "Setwing Dev", "beta": "Setwing Beta"}
OLD_NAME = "DJ Suite"  # up to 0.5.4
# The folder in %APPDATA%. Dev's was made when the app was still called DJ Suite Dev (0.6.0): it keeps
# that name, so an update never has to move settings.
FOLDERS = {"dev": "DJ Suite Dev", "beta": "Setwing Beta"}


def read(here: Path) -> str:
    try:
        e = (here / "edition.txt").read_text(encoding="utf-8").strip().lower()
    except (OSError, ValueError):
        e = ""
    if e in NAMES:
        return e
    # No (or a broken) edition.txt: a copy without FX must never start taking Dev's updates
    return "dev" if (here / "fxbox").is_dir() else "beta"


HERE = mac.packed_dir() if mac.PACKED else \
    Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
EDITION = read(HERE)
NAME = NAMES[EDITION]
HAS_FX = EDITION == "dev"
APP_ID = "Setwing." + EDITION.capitalize()  # the taskbar's id, the same one the setup's shortcuts carry


def roaming() -> Path:
    if mac.MAC and not os.environ.get("APPDATA"):  # (the tests set it)
        return Path.home() / "Library" / "Application Support"
    return Path(os.environ.get("APPDATA") or Path.home() / ".config")


def data_dir() -> Path:
    """Settings, logs and downloaded updates of this build."""
    return roaming() / FOLDERS[EDITION]
