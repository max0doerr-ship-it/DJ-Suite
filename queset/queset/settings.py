"""User settings, kept in %APPDATA%\\QueSet\\settings.json (or ~/.queset on other systems).
Inside DJ Suite they are in DJ Suite's own folder (QUESET_DATA), so Dev and Beta don't share them."""

from __future__ import annotations

import json
import os
from dataclasses import asdict
from pathlib import Path

from .cuetypes import DEFAULT_CUE_TYPES


def app_dir() -> Path:
    base = os.environ.get("APPDATA")
    own = os.environ.get("QUESET_DATA")
    path = Path(own) if own else Path(base) / "QueSet" if base else Path.home() / ".queset"
    path.mkdir(parents=True, exist_ok=True)
    return path


def defaults() -> dict:
    return {
        "max_cues": 8,
        "fill_phrases": True,
        "phrase_spacing_bars": 16,
        "cue_types": {k: asdict(v) for k, v in DEFAULT_CUE_TYPES.items()},
        "last_folder": "",
        "use_serato_grid": True,
        "intro_loop_bars": 8,       # saved loop on the intro (0 = none)
        "outro_loop_bars": 8,       # saved loop on the outro (0 = none)
        "recent_folders": [],
        "window": {},          # size, place and maximized state of the main window, restored at start
        "watch_folders": [],        # folders QueSet keeps an eye on: new tracks there get cued
        "watch_playlists": [],      # SoundCloud playlists (names as Serato synced them) watched the same way
        "auto_write": True,         # watched tracks that look right are written without a click
        "start_with_windows": False,
        "tour_done": False,         # the first-run tour was shown
    }


def _valid(key: str, value, default):
    """The saved value if it has the right type and range, else the default. A settings file from an older build,
    edited by hand or half-damaged must never make every analysis fail (a max_cues of "8" did)."""
    if isinstance(default, bool):
        return value if isinstance(value, bool) else default
    if isinstance(default, int):
        if not isinstance(value, int) or isinstance(value, bool):
            return default
        if key == "max_cues":
            return min(8, max(1, value))
        if key == "phrase_spacing_bars":
            return value if value in (8, 16, 32) else default
        if key.endswith("_loop_bars"):
            return value if value in (0, 4, 8, 16, 32) else default
        return value
    if isinstance(default, str):
        return value if isinstance(value, str) else default
    if isinstance(default, list):
        return [v for v in value if isinstance(v, str)] if isinstance(value, list) else default
    if isinstance(default, dict):
        return value if isinstance(value, dict) else default
    return value


def load() -> dict:
    s = defaults()
    try:
        saved = json.loads((app_dir() / "settings.json").read_text(encoding="utf-8"))
        if not isinstance(saved, dict):
            raise ValueError("settings file isn't a JSON object")
        from .cuetypes import SERATO_COLORS
        colors = set(SERATO_COLORS.values())
        for k in s:
            if k not in saved:
                continue
            if k == "cue_types":
                if not isinstance(saved[k], dict):
                    continue
                for t, v in saved[k].items():
                    if t in s[k] and isinstance(v, dict):
                        name, color = v.get("name"), v.get("color")
                        if isinstance(name, str) and name.strip():
                            s[k][t]["name"] = name.strip()[:30]
                        if isinstance(color, str) and color.upper() in colors:
                            s[k][t]["color"] = color.upper()
            else:
                s[k] = _valid(k, saved[k], s[k])
    except (OSError, ValueError, AttributeError, TypeError):
        # a damaged settings file: start from the defaults rather than not start at all
        s = defaults()
    return s


def save(s: dict) -> None:
    # write a copy, then swap it in: a crash or full disk mid-write must not lose every setting
    path = app_dir() / "settings.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=2), encoding="utf-8")
    os.replace(tmp, path)
