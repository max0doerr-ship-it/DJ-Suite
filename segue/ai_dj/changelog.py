"""Reads CHANGELOG.md, which ships next to the app: one "## <version>" section per release."""

from __future__ import annotations

import re
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
# Releases ship a copy inside the package folder too, because older updaters only replace that
# folder and wouldn't bring the top-level file along.
CHANGELOG = next(
    (p for p in (Path(__file__).resolve().parent / "CHANGELOG.md", APP_DIR / "CHANGELOG.md") if p.exists()),
    APP_DIR / "CHANGELOG.md",
)
SEEN_FILE = APP_DIR / "seen-version.txt"


def sections(text: str) -> dict[str, str]:
    """{"0.6.0": "- line\\n- line", ...} in file order."""
    out: dict[str, str] = {}
    parts = re.split(r"^## +v?(\d+(?:\.\d+)*)\s*$", text, flags=re.M)
    for version, body in zip(parts[1::2], parts[2::2]):
        out[version] = body.strip()
    return out


def notes_for(version: str, path: Path = CHANGELOG) -> str:
    try:
        return sections(path.read_text(encoding="utf-8")).get(version, "")
    except OSError:
        return ""


def whats_new(
    version: str, path: Path = CHANGELOG, seen_file: Path = SEEN_FILE, app_dir: Path = APP_DIR
) -> str | None:
    """Notes to show once after an update. None on a fresh install or once dismissed."""
    try:
        seen = seen_file.read_text(encoding="utf-8").strip()
    except OSError:
        # No record yet. The updater keeps the replaced copy as ai_dj.old, so that tells an
        # update (from a version before this feature) apart from a fresh install.
        if not (app_dir / "ai_dj.old").exists():
            mark_seen(version, seen_file)
            return None
        seen = ""
    if seen == version:
        return None
    return notes_for(version, path) or None


def mark_seen(version: str, seen_file: Path = SEEN_FILE) -> None:
    try:
        seen_file.write_text(version, encoding="utf-8")
    except OSError:
        pass
