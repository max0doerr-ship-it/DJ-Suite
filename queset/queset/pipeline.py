"""One track, start to finish: decode, analyze, plan cues. Runs in worker processes, so it only passes plain data."""

from __future__ import annotations

import sys
import traceback
from dataclasses import asdict
from pathlib import Path

from .analysis import analyze
from .audio import decode, overview, serato_offset_ms
from .cuetypes import CueType
from .planner import PlanSettings, plan_cues, plan_loops


def friendly_error(exc: BaseException, path: str = "") -> str:
    """One sentence for the track list and the detail panel, instead of a Python exception's text."""
    import av

    ext = Path(path).suffix.lstrip(".").upper() or "audio"
    if isinstance(exc, FileNotFoundError):
        return "The file isn't there any more (moved, renamed, or the drive was unplugged)."
    if isinstance(exc, PermissionError):
        if sys.platform == "darwin":
            return "Your Mac won't let this file be opened (System Settings > Privacy & Security > Files & Folders)."
        return "Windows won't let QueSet open this file (is it open in another program, or read-only?)."
    if isinstance(exc, av.error.InvalidDataError):
        return f"QueSet can't read this file: it's empty, damaged, or not really {ext} audio."
    if isinstance(exc, ValueError) and not isinstance(exc, UnicodeError):
        text = str(exc)
        return text[:1].upper() + text[1:] + ("" if text.endswith((".", "?", ")")) else ".")
    return f"{type(exc).__name__}: {exc}"


def _writable_warning(path: str) -> str:
    """Can QueSet write tags to this file? A file with the wrong extension (an MP3 named .flac) plays fine but
    can't take Serato's tags: better to say so now than fail at Write."""
    from .serato import _open
    try:
        _open(Path(path))
    except Exception:
        return (f"QueSet can't write cues to this file: it isn't really {Path(path).suffix.lstrip('.').upper()} "
                "audio (wrong file extension?), or it's damaged. Convert it, or fix the extension, then add it again.")
    return ""


def _plan(result, settings: dict):
    types = {k: CueType(**v) for k, v in settings["cue_types"].items()}
    return plan_cues(result, PlanSettings(
        max_cues=settings["max_cues"],
        fill_phrases=settings["fill_phrases"],
        phrase_spacing_bars=settings["phrase_spacing_bars"],
        cue_types=types,
    ))


def _quantize(path: str, res: dict) -> None:
    """Cues and loops exactly on Serato's grid when the track has one (the writer does it again before writing)."""
    from .quantize import quantize, serato_grid
    grid = serato_grid(path)
    if grid is not None:
        quantize(res, grid)
        res["quantized"] = True


def analyze_soundcloud(path: str, settings: dict) -> dict:
    """A SoundCloud track streamed in Serato: Serato's own waveform and grid instead of the audio."""
    from . import soundcloud

    try:
        length = (settings.get("sc_lengths") or {}).get(Path(path).stem)
        result, e, info = soundcloud.analyze_track(path, length)
        cues = []
        for c in _plan(result, settings):
            d = asdict(c)
            d["position_ms"] = int(round(c.time * 1000))
            cues.append(d)
        blocks = []
        for k, label in enumerate(result.block_labels):
            i = k * 8
            if i < len(result.bar_times):
                blocks.append([max(0.0, float(result.bar_times[i])), label])
        # every bar of the phrase grid, also the few before 0:00, so bar numbers on the waveform and in reports
        # are the ones on the pads
        bars = [round(float(t), 3) for t in result.bar_times]
        out = {
            "path": path, "ok": True, "bpm": result.bpm, "duration": result.duration, "cues": cues,
            "waveform": soundcloud.overview_for_display(e),
            "bars": bars,
            "blocks": blocks,
            "grid_source": "Serato",
            "offset_ms": 0,
            "soundcloud": True,
            "warning": info.get("warning", ""),
            "tempo_changes": bool(info.get("tempo_changes")),
        }
        _quantize(path, out)
        return out
    except Exception as exc:
        return {"path": path, "ok": False, "error": friendly_error(exc, path), "trace": traceback.format_exc()}


def analyze_file(path: str, settings: dict) -> dict:
    from .soundcloud import is_soundcloud_path

    if is_soundcloud_path(path):
        return analyze_soundcloud(path, settings)
    try:
        audio = decode(path)
        offset = serato_offset_ms(audio)
        grid = None
        serato_grid = None      # Serato's own grid in decoded time, when it has one
        warning = ""
        if settings.get("use_serato_grid", True):
            from .serato import read_tempo_grid
            try:
                sg = read_tempo_grid(path)
            except ValueError:
                sg = None
                warning = ("QueSet can't read this track's Serato beat grid (made by a newer Serato?), so it used "
                           "its own. Check the cues in Serato.")
            if sg is not None:
                serato_grid = sg.shifted(-offset / 1000.0)      # Serato time -> decoded time
                if sg.is_steady:
                    grid = (60.0 / sg.markers[-1][1], serato_grid.anchor)
                else:
                    warning = ("Serato's beat grid changes tempo in this track. QueSet found the sections with one "
                               "tempo and put each cue on the nearest beat of Serato's grid.")
        result = analyze(audio, grid)
        plan = _plan(result, settings)
        if serato_grid is not None and grid is None:
            for c in plan:
                snapped = serato_grid.nearest_beat(c.time)
                if abs(snapped - c.time) < 0.5 * result.beat_period:
                    c.time = max(0.0, snapped)
        cues = []
        for c in plan:
            d = asdict(c)
            d["position_ms"] = int(round(c.time * 1000 + offset))
            cues.append(d)
        loops = []
        for lp in plan_loops(result, int(settings.get("intro_loop_bars", 8) or 0),
                             int(settings.get("outro_loop_bars", 8) or 0)):
            if serato_grid is not None and grid is None:
                lp.time = max(0.0, serato_grid.nearest_beat(lp.time))
                lp.end = serato_grid.nearest_beat(lp.end)
            d = asdict(lp)
            d["start_ms"] = int(round(lp.time * 1000 + offset))
            d["end_ms"] = int(round(lp.end * 1000 + offset))
            loops.append(d)
        blocks = []
        starts = result.block_starts or [k * 8 for k in range(len(result.block_labels))]
        for i, label in zip(starts, result.block_labels):
            if i < len(result.bar_times):
                blocks.append([float(result.bar_times[i]), label])
        out = {
            "path": path, "ok": True, "bpm": result.bpm, "duration": result.duration, "cues": cues,
            "waveform": overview(audio),
            "bars": [round(float(t), 3) for t in result.bar_times],
            "blocks": blocks,
            "grid_source": "Serato" if serato_grid is not None else "QueSet",
            "offset_ms": offset,
            "loops": loops,
            "warning": warning,
            "tempo_changes": serato_grid is not None and grid is None,
            "beat_clarity": result.beat_clarity,
        }
        unwritable = _writable_warning(path)
        if unwritable:
            out["warning"], out["unwritable"] = unwritable, True
        _quantize(path, out)
        return out
    except Exception as exc:
        return {"path": path, "ok": False, "error": friendly_error(exc, path), "trace": traceback.format_exc()}
