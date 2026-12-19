"""Compares QueSet's cues with cues set by hand (in Serato), to measure and tune accuracy."""

from __future__ import annotations

import bisect


def bar_position(bars: list[float], t: float) -> float:
    """Fractional bar number (1-based) of time t on the analysed grid."""
    if len(bars) < 2:
        return 0.0
    i = bisect.bisect_right(bars, t) - 1
    if i < 0:
        period = bars[1] - bars[0]
        return 1 + (t - bars[0]) / period
    if i >= len(bars) - 1:
        period = bars[-1] - bars[-2]
        return len(bars) + (t - bars[-1]) / period
    return i + 1 + (t - bars[i]) / (bars[i + 1] - bars[i])


def compare(hand: list[dict], result: dict) -> dict:
    """hand: [{"name", "position_ms"}] read from the file. result: QueSet's analysis of the same track."""
    offset = float(result.get("offset_ms", 0.0))
    bars = result.get("bars") or []
    ours = result.get("cues") or []
    bar_ms = (bars[-1] - bars[0]) / max(1, len(bars) - 1) * 1000 if len(bars) > 1 else 0.0
    # bars that start a phrase: the analysis's 8-bar blocks (a track with a lead-in has them on 5, 13, 21 ...)
    phrase_bars = {round(bar_position(bars, b[0])) for b in (result.get("blocks") or []) if bars}
    rows = []
    for h in sorted(hand, key=lambda c: c["position_ms"]):
        t = (h["position_ms"] - offset) / 1000.0
        pos = bar_position(bars, t)
        near = min(ours, key=lambda c: abs(c["position_ms"] - h["position_ms"])) if ours else None
        d = (near["position_ms"] - h["position_ms"]) if near else None
        rows.append({
            "hand_name": h["name"], "hand_ms": h["position_ms"], "hand_bar": round(pos, 3),
            "on_bar_line_ms": round((pos - round(pos)) * bar_ms, 1) if bar_ms else None,
            "phrase_bar": (round(pos) in phrase_bars) if phrase_bars else ((round(pos) - 1) % 8 == 0),
            "nearest_queset": near["name"] if near else None,
            "delta_ms": d,
            "delta_bars": round(d / bar_ms, 2) if (d is not None and bar_ms) else None,
        })
    beat_ms = bar_ms / 4 if bar_ms else 0.0
    matched = [r for r in rows if r["delta_ms"] is not None and beat_ms and abs(r["delta_ms"]) <= beat_ms / 2]
    grid_err = [abs(r["on_bar_line_ms"]) for r in rows if r["on_bar_line_ms"] is not None
                and abs(r["on_bar_line_ms"]) < beat_ms / 2]
    return {
        "bpm": result.get("bpm"), "grid_source": result.get("grid_source"), "offset_ms": offset,
        "hand_cues": len(rows), "matched_within_half_beat": len(matched),
        "median_grid_error_ms": (sorted(grid_err)[len(grid_err) // 2] if grid_err else None),
        "rows": rows,
        "queset_cues": [{"name": c["name"], "ms": c["position_ms"], "bar": c.get("bar"), "kind": c.get("kind")}
                        for c in ours],
        "blocks": result.get("blocks"),
    }
