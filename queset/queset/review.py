"""Which analyzed tracks deserve a look before their cues go to Serato.

QueSet is usually right on 4/4 house with a clear structure. These checks catch the tracks where it is more likely to
be off (no drop found, no clear sections, a doubtful tempo, a beat grid it had to guess), so you check those few and
trust the rest. Each reason is one short sentence for the track's detail panel.
"""

from __future__ import annotations


def review_reasons(res: dict | None, use_serato_grid: bool = True) -> list[str]:
    """Why this track needs a look, most important first. Empty when the cues look trustworthy."""
    if not res or not res.get("ok"):
        return []
    reasons: list[str] = []
    cues = res.get("cues") or []
    kinds = [c.get("kind") for c in cues]
    duration = float(res.get("duration") or 0)
    bpm = float(res.get("bpm") or 0)

    warning = res.get("warning") or ""
    if res.get("unwritable"):
        reasons.append("QueSet can't write cues to this file (see below).")
    clarity = res.get("beat_clarity")
    if clarity is not None and clarity < 1.5:
        reasons.append("No steady beat found, so the bars and sections are a guess.")
    if "can't read" in warning:
        reasons.append("QueSet couldn't read Serato's beat grid, so it used its own.")
    elif res.get("tempo_changes"):
        reasons.append("The tempo changes in this track.")
    if use_serato_grid and not res.get("soundcloud") and res.get("grid_source") != "Serato":
        reasons.append("Not analyzed in Serato yet, so the beat grid is QueSet's own guess.")
    if bpm and not 100 <= bpm <= 150:
        reasons.append(f"Unusual tempo ({bpm:.0f} BPM): it may be half or double the real one.")
    if "drop" not in kinds:
        reasons.append("No drop found.")
    labels = [b[1] for b in (res.get("blocks") or []) if len(b) > 1]
    if len(labels) >= 4 and len(set(labels)) == 1:
        reasons.append("The energy hardly changes, so the sections are hard to tell apart.")
    if duration > 0:
        first_drop = next((c for c in cues if c.get("kind") == "drop"), None)
        if first_drop is not None and first_drop.get("position_ms", 0) / 1000 > 0.6 * duration:
            reasons.append("The first drop comes very late.")
        intro = next((c for c in cues if c.get("kind") == "intro"), None)
        if intro is not None and intro.get("position_ms", 0) / 1000 > max(20.0, 0.12 * duration):
            reasons.append("The beat starts late (a long intro without a beat, or a quiet start).")
    named = [k for k in kinds if k != "phrase"]
    if len(cues) and len(named) < 3:
        reasons.append("Only a few sections found.")
    return reasons


def needs_look(res: dict | None, use_serato_grid: bool = True) -> bool:
    return bool(review_reasons(res, use_serato_grid))
