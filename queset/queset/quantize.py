"""Quantize: every cue and loop goes exactly onto Serato's own beat grid, read from the track right before
writing. QueSet's sections are found on a grid it may have worked out itself (the track wasn't analyzed in Serato
yet, or the analysis is older than Serato's grid); Serato draws its bar lines from its own grid, so that is the grid
the cues have to sit on.

Cues go to the nearest bar line of Serato's grid (bars count from its first marker, as in Serato); the intro and
cues the DJ placed by hand go to the nearest beat. A loop's start goes where its cue goes and it keeps its length
in beats.
"""

from __future__ import annotations

from pathlib import Path

from .tempogrid import TempoGrid

BEATS_PER_BAR = 4


def serato_grid(path: str | Path) -> TempoGrid | None:
    """Serato's grid for a file or a SoundCloud track, in Serato time (what the cue positions are in)."""
    from .soundcloud import is_soundcloud_path
    try:
        if is_soundcloud_path(path):
            from .soundcloud import read_tempo_grid
            got = read_tempo_grid(Path(path).read_text(encoding="utf-8", errors="replace"))
            if got is None or "can't read" in got[1]:
                return None
            # a grid made only from the BPM tag has no real anchor
            if "<TempoMap>" not in Path(path).read_text(encoding="utf-8", errors="replace"):
                return None
            return got[0]
        from .serato import read_tempo_grid
        return read_tempo_grid(path)
    except (OSError, ValueError):
        return None


def _snap_ms(grid: TempoGrid, ms: float, unit_beats: int) -> int:
    b = grid.beat_at(ms / 1000.0)
    snapped = round(b / unit_beats) * unit_beats
    t = grid.time_at(snapped)
    if t < 0:
        t = grid.time_at(snapped + unit_beats * max(1, -int(snapped // unit_beats)))
    return max(0, int(round(t * 1000)))


def quantize(res: dict, grid: TempoGrid, by_hand: bool = False) -> int:
    """Moves res's cues and loops onto `grid`. Returns how many moved. `by_hand`: the DJ edited this track, so
    every cue snaps to the nearest beat (they may have put one between bar lines on purpose)."""
    off = float(res.get("offset_ms", 0.0))
    moved = 0
    new_pos: dict[str, int] = {}
    for c in res.get("cues", []):
        unit = 1 if by_hand or c.get("kind") == "intro" else BEATS_PER_BAR
        pos = _snap_ms(grid, c["position_ms"], unit)
        if pos != c["position_ms"]:
            moved += 1
        c["position_ms"] = pos
        c["time"] = round((pos - off) / 1000.0, 4)
        new_pos.setdefault(c.get("kind", ""), pos)
    for lp in res.get("loops", []) or []:
        beats = max(1, round(grid.beat_at(lp["end_ms"] / 1000.0) - grid.beat_at(lp["start_ms"] / 1000.0)))
        start = new_pos.get(lp.get("kind", ""))
        if start is None:
            start = _snap_ms(grid, lp["start_ms"], 1 if lp.get("kind") == "intro" else BEATS_PER_BAR)
        end = int(round(grid.time_at(grid.beat_at(start / 1000.0) + beats) * 1000))
        if (start, end) != (lp["start_ms"], lp["end_ms"]):
            moved += 1
        lp["start_ms"], lp["end_ms"] = start, end
        lp["time"], lp["end"] = round((start - off) / 1000.0, 4), round((end - off) / 1000.0, 4)
    return moved
