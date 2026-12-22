"""What QueSet's two faces share: a track in the list, finding tracks in folders, and writing one track's cues.

The window (app.py, Tkinter) and the DJ Suite tab (web.py, a page in the suite) both use these, so a track gets the
same cues, the same "needs a look" flags and the same backups whichever one wrote it. Nothing here needs Tk.
"""

from __future__ import annotations

import os
from pathlib import Path

from . import review, serato, written as written_log
from . import quantize as quantize_mod
from .audio import SUPPORTED_EXTENSIONS


def is_soundcloud_path(path) -> bool:
    """The same test as soundcloud.is_soundcloud_path, without loading the analysis code (scipy) to make it: adding
    tracks right after QueSet opens waited a second or two for that import."""
    p = Path(path)
    return p.suffix.lower() == ".xml" and p.parent.name.lower() == "soundcloud" and p.stem.isdigit()


def write_error_text(exc: BaseException, path) -> str:
    """Why a write failed, in words: shown in the track's row and its detail panel."""
    ext = Path(path).suffix.lstrip(".").upper()
    if exc.args and isinstance(exc.args[0], OSError):
        exc = exc.args[0]       # mutagen wraps "not there", "locked" and "drive full" in an error of its own
    if isinstance(exc, FileNotFoundError):
        return "the file isn't there any more (moved, renamed, or the drive was unplugged)"
    if isinstance(exc, PermissionError):
        return "the file is read-only or open in another program"
    try:
        from mutagen import MutagenError
        if isinstance(exc, MutagenError):
            return f"it isn't really {ext} audio (wrong file extension?), or it's damaged"
    except ImportError:
        pass
    if isinstance(exc, OSError) and getattr(exc, "errno", None) == 28:
        return "the drive is full"
    if isinstance(exc, (RuntimeError, ValueError)):
        return str(exc)
    return f"{type(exc).__name__}: {exc}"


def walk_tracks(folder: str) -> list[str]:
    """Every track in a folder and its subfolders, folder by folder in name order."""
    found = []
    for dirpath, dirs, names in os.walk(folder):
        dirs.sort()
        for n in sorted(names):
            if Path(n).suffix.lower() in SUPPORTED_EXTENSIONS and not n.startswith("._"):
                found.append(os.path.join(dirpath, n))
    return found


class Track:
    def __init__(self, path: Path, title: str | None = None):
        self.path = path
        self.title = title or path.stem
        self.soundcloud = is_soundcloud_path(path)
        self.result: dict | None = None
        self.status = "Not analyzed"
        self.written = False          # written in this session, with the cues shown now
        self.written_at = written_log.when(path)     # last time QueSet wrote this track (any session)
        self.edited = False
        self.checked = False          # you looked at it and said it's fine: no "needs a look" flag
        self.write_error = ""         # why the last write to this track failed
        self._reasons = None          # (result, grid setting, reasons): worked out once, not on every click

    def look_reasons(self, use_serato_grid: bool = True) -> list[str]:
        """Why QueSet is unsure about this track's cues (empty: it isn't, or you checked or edited them)."""
        if self.checked or self.edited or not self.result:
            return []
        cached = self._reasons
        if cached is None or cached[0] is not self.result or cached[1] != use_serato_grid:
            cached = self._reasons = (self.result, use_serato_grid,
                                      review.review_reasons(self.result, use_serato_grid))
        return cached[2]


def settings_sig(cfg: dict) -> str:
    """The settings an analysis depends on: a track analyzed with other ones is analyzed again."""
    return repr((cfg["max_cues"], cfg["fill_phrases"], cfg["phrase_spacing_bars"], cfg.get("use_serato_grid"),
                 cfg.get("intro_loop_bars", 8), cfg.get("outro_loop_bars", 8), 3,
                 sorted((k, v["name"], v["color"]) for k, v in cfg["cue_types"].items())))


def looks_like_queset(cues, settings: dict) -> bool:
    """The hotcues carry QueSet's names (Intro, Drop 2, Bar 49…): QueSet wrote them, not you."""
    if not cues:
        return False
    from .settings import defaults
    names = {v["name"].strip().lower() for v in settings["cue_types"].values()}
    names |= {v["name"].strip().lower() for v in defaults()["cue_types"].values()}
    hits = sum(1 for c in cues if c.name.strip().lower().rstrip("0123456789").strip() in names)
    return hits >= 2 and hits >= len(cues) * 0.6


def write_track(t: Track, res: dict, sig: str, backup: "serato.BackupLog", check_serato: bool = True) -> None:
    """Writes one analyzed track's cues (and loops) into its file, or into Serato's SoundCloud XML. The tags it
    replaces go into `backup` first, so Undo last write can put them back. Raises if the write fails."""
    from . import worker
    # quantize: onto Serato's grid as it is in the track right now
    grid = quantize_mod.serato_grid(t.path)
    if grid is not None:
        quantize_mod.quantize(res, grid, by_hand=t.edited)
    if t.soundcloud:
        from . import soundcloud
        cues = [soundcloud.XmlCue(c["pad"], c["position_ms"], c["color"], c["name"]) for c in res["cues"]]
        backup.add(t.path, soundcloud.write_xml_cues(t.path, cues, check_serato=check_serato))
    else:
        cues = [serato.Cue(c["pad"], c["position_ms"], c["color"], c["name"]) for c in res["cues"]]
        loops = None
        if "loops" in res:      # results from before loops existed leave the file's loops alone
            loops = [serato.Loop(0, lp["start_ms"], lp["end_ms"], lp["name"]) for lp in res["loops"]]
        backup.add(t.path, serato.write_cues(t.path, cues, loops))
    if not t.edited:
        # the tags changed the file's date, not its audio: keep the analysis cached under the new date, or every
        # written track was analyzed all over again the next time
        worker.restamp(str(t.path), sig, res)
    try:
        written_log.mark([t.path])
    except OSError:
        pass
