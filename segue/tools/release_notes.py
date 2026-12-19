"""Prints the CHANGELOG.md section for one version, for the GitHub release notes.

Usage: python tools/release_notes.py 0.7.0"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ai_dj.changelog import sections  # noqa: E402

text = (Path(__file__).resolve().parent.parent / "CHANGELOG.md").read_text(encoding="utf-8")
notes = sections(text).get(sys.argv[1].lstrip("v"))
if not notes:
    sys.exit(f"CHANGELOG.md has no section for {sys.argv[1]}")
print(notes)
