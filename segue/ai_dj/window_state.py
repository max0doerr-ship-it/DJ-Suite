"""Remember where the panel was and how big it was, so it opens there next time."""

from __future__ import annotations

import json
import os
from pathlib import Path

# Next to segue.log, in the install folder, which updates leave alone.
FILE = Path(__file__).resolve().parent.parent / "segue-window.json"
MIN_W, MIN_H = 300, 200  # smaller than this is the folded bar or a broken value: not worth keeping


def load(screens: list[tuple[int, int, int, int]], file: Path = FILE) -> dict | None:
    """The saved spot as {x, y, width, height} in screen points, or None if there isn't one or it
    would land off screen (say the second monitor it was on is unplugged)."""
    try:
        d = json.loads(file.read_text(encoding="utf-8"))
        x, y, w, h = (int(d[k]) for k in ("x", "y", "width", "height"))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if w < MIN_W or h < MIN_H:
        return None
    # The title bar has to be on a screen, so the panel can be grabbed and moved.
    for sx, sy, sw, sh in screens:
        if sx <= x + 40 and x + w - 40 <= sx + sw and sy <= y and y + 30 <= sy + sh:
            w, h = min(w, sw), min(h, sh)
            # Never hang off the bottom: lift it until it fits on that screen.
            return {"x": x, "y": max(sy, min(y, sy + sh - h)), "width": w, "height": h}
    return None


def load_dock(file: Path = FILE) -> tuple[int, int] | None:
    """The size (width, height in points) the panel last had while docked, or None."""
    try:
        d = json.loads(file.read_text(encoding="utf-8"))
        w, h = int(d["dock_width"]), int(d["dock_height"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return (w, h) if w >= MIN_W and h >= MIN_H else None


def load_strip(file: Path = FILE) -> tuple[int, int, int, int] | None:
    """Where the strip (Segue as one line in Serato's bottom bar) was last time: x, y, width,
    height in points, or None."""
    try:
        d = json.loads(file.read_text(encoding="utf-8"))
        return tuple(int(d["strip_" + k]) for k in ("x", "y", "width", "height"))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def forget_strip(file: Path = FILE) -> None:
    """Drop the strip's spot, so it goes back to its standard place next time."""
    try:
        d = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(d, dict) and any(k.startswith("strip_") for k in d):
        _write({k: v for k, v in d.items() if not k.startswith("strip_")}, file)


def save_strip(x: int, y: int, width: int, height: int, file: Path = FILE) -> None:
    """Remember the strip's spot, leaving the panel's own spot as it is."""
    try:
        d = json.loads(file.read_text(encoding="utf-8"))
        d = d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        d = {}
    d.update(strip_x=int(x), strip_y=int(y), strip_width=int(width), strip_height=int(height))
    _write(d, file)


def save(x: int, y: int, width: int, height: int, file: Path = FILE, bottom: bool = False, docked: bool = False) -> None:
    """Store the panel's spot. While folded up, keep the unfolded height from last time.

    bottom: the panel is docked, so it folds down into the bottom corner. Then the spot kept is
    where the unfolded panel's top goes, or it would reopen hanging off the bottom of the screen.
    docked: it sits in the corner, so its size is also the one to dock at next time."""
    try:
        old = json.loads(file.read_text(encoding="utf-8"))
        old = old if isinstance(old, dict) else {}
    except (OSError, ValueError):
        old = {}
    d = {k: v for k, v in old.items() if k not in ("x", "y", "width", "height")}  # the docked and strip sizes
    d.update(x=int(x), y=int(y))
    if width >= MIN_W and height >= MIN_H:
        d.update(width=int(width), height=int(height))
        if docked:
            d.update(dock_width=int(width), dock_height=int(height))
    else:
        try:
            d.update(width=int(old["width"]), height=int(old["height"]))
        except (KeyError, TypeError, ValueError):
            return  # no unfolded size known yet: nothing useful to save
        if bottom:
            d["y"] = int(y) + int(height) - d["height"]
    _write(d, file)


def _write(d: dict, file: Path) -> None:
    try:
        tmp = file.with_name(file.name + ".tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        os.replace(tmp, file)
    except OSError as exc:
        print(f"Window spot: {exc}")
