"""QueSet as a page: the Cues tab of Setwing, and a browser version of QueSet on its own.

`QueSet --web` (or `python main.py --web`) serves the page at http://127.0.0.1:8767/. Setwing shows it in its Cues tab,
the way it shows Segue and fxbox. Everything that touches files (analysis, writing, backups, Undo) is the same code
the QueSet window uses (core.py, worker.py, serato.py), so the two give the same cues and share one cache, one
"written" log and one set of backups.

Only this computer can reach it (127.0.0.1, and requests must name 127.0.0.1 or localhost), and changes come only as
JSON, which a plain form on some web page can't send.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import socket
import socketserver
import subprocess
import sys
import threading
import time
import wave
import webbrowser
from concurrent.futures import ProcessPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import __version__, base_dir, core, is_queset_exe, serato, settings as settings_mod, updater, worker, written as written_log
from .audio import SUPPORTED_EXTENSIONS
from .core import Track
from .cuetypes import SERATO_COLORS

PORT = 8767                 # fxbox 8765, Segue 8766, QueSet 8767, Setwing 8770
POOL_IDLE = 180.0           # seconds without analysis before the worker processes are let go (memory back)
QUIT_IDLE = 20 * 60.0       # an empty QueSet nobody has looked at for this long closes itself
SERATO_EVERY = 4.0          # seconds between two looks for Serato DJ Pro
KIND_ORDER = ["intro", "build", "predrop", "drop", "breakdown", "groove", "outro", "phrase"]
KIND_HELP = {
    "intro": "first downbeat of the track",
    "build": "start of the build-up into a drop",
    "predrop": "8 bars (32 beats) before each drop",
    "drop": "the drop / main section",
    "breakdown": "kick and bass drop out",
    "groove": "kick back after a breakdown, before the drop",
    "outro": "where the track winds down (mix out here)",
    "phrase": "spare pads on phrase starts",
}


def _plain(v):
    """numpy arrays and numbers as JSON."""
    if hasattr(v, "tolist"):
        return v.tolist()
    raise TypeError(type(v).__name__)


def _compact(res: dict) -> dict:
    """Waveform columns as float32 arrays: ~8x less memory per track than lists of Python floats (3000 tracks)."""
    wf = res.get("waveform") if isinstance(res, dict) else None
    if wf and isinstance(wf.get("peak"), list):
        import numpy as np
        res["waveform"] = {k: np.asarray(v, np.float32) for k, v in wf.items()}
    return res


def _wave_json(wf: dict | None) -> dict | None:
    """The waveform for the page, three decimals a column (it's drawn a pixel high at most)."""
    if not wf:
        return None
    import numpy as np
    return {k: np.round(np.asarray(v, np.float32), 3).tolist() for k, v in wf.items()}


def _clean_name(name) -> str:
    # no control characters: Serato's tag ends a name at a zero byte, and a tab or newline shows as a box
    return "".join(ch for ch in str(name or "") if ch.isprintable()).strip()[:30]


class Session:
    """One QueSet: the track list and the work on it. Every method may be called from any request thread."""

    def __init__(self):
        self.settings = settings_mod.load()
        self.tracks: dict[str, Track] = {}
        self.lock = threading.RLock()
        self.rev = 0                          # goes up whenever the list or a track changes
        self.busy = False
        self.stop_flag = threading.Event()
        self.phase = ""
        self.progress = [0, 0]
        self.message = ("", "idle")           # the last thing that happened, for the status line
        self.pending_write: dict[str, Track] = {}
        self.writes = False                   # the job that keeps QueSet busy writes files (not just analysis)
        self.quit_when_idle = False           # Setwing closed: close once no write is waiting or running
        self.quit_now = threading.Event()
        self.sc_lengths: dict[str, int] = {}
        self._jobs: list = []
        self._pool: ProcessPoolExecutor | None = None
        self._pool_lock = threading.Lock()
        self._pool_used = 0.0
        self._serato = (0.0, False)
        self._serato_waiting = False
        self._picking = threading.Lock()
        self.last_seen = time.time()

    # ------------------------------------------------------------------------------------------------ state
    def _bump(self):
        self.rev += 1

    def _say(self, text: str, kind: str = "info"):
        self.message = (text, kind)
        self._bump()

    def grid_on(self) -> bool:
        return bool(self.settings.get("use_serato_grid", True))

    def serato_open(self, now: bool = False) -> bool:
        """now: look again, not a few seconds ago (before anything is written)."""
        at, running = self._serato
        if now or time.time() - at > SERATO_EVERY:
            try:
                from .soundcloud import serato_running
                running = serato_running()
            except Exception:
                running = False
            self._serato = (time.time(), running)
        return running

    def row(self, t: Track) -> dict:
        r = t.result
        key = str(t.path)
        before = f"Written {written_log.label(t.written_at)}".strip() if t.written_at else ""
        bpm, cues = None, None
        if r and r.get("ok"):
            bpm, cues = round(float(r["bpm"]), 1), len(r["cues"])
            if t.write_error:
                status, dot = "Write failed", "err"
            elif t.edited and not t.written:
                status, dot = "Edited, not written", "edited"
            elif key in self.pending_write:
                status, dot = "Waiting for Serato to close", "wait"
            elif t.written or t.written_at:
                status, dot = (before or "Written"), "done"
            elif t.look_reasons(self.grid_on()):
                status, dot = "Needs a look", "look"
            else:
                status, dot = "Ready to write", "ready"
        elif r:
            status, dot = "Couldn't analyze", "err"
        elif before:
            status, dot = before, "done"
        else:
            status, dot = t.status, "idle"
        return {"key": key, "title": t.title, "format": self.kind_label(t), "bpm": bpm, "cues": cues,
                "status": status, "dot": dot}

    @staticmethod
    def kind_label(t: Track) -> str:
        return "SoundCloud" if t.soundcloud else (t.path.suffix.lstrip(".").upper() or "File")

    def counts(self) -> dict:
        ts = list(self.tracks.values())
        on = self.grid_on()
        return {
            "total": len(ts),
            "analyzed": sum(1 for t in ts if t.result and t.result.get("ok")),
            "failed": sum(1 for t in ts if t.result and not t.result.get("ok")),
            "look": sum(1 for t in ts if t.result and t.result.get("ok") and not (t.written or t.written_at)
                        and t.look_reasons(on)),
            "written": sum(1 for t in ts if t.written or t.written_at),
            "waiting": len(self.pending_write),
        }

    def status_line(self, c: dict) -> tuple[str, str]:
        if self.busy:
            return self.phase or "Working…", "info"
        text, kind = self.message
        if text:
            return text, kind
        n = c["total"]
        if not n:
            return "Add tracks to get started: Add folder, or pick files.", "idle"
        if c["waiting"]:
            return f"Waiting for Serato DJ Pro to close: {c['waiting']} track(s) get their cues then.", "warn"
        if c["analyzed"] + c["failed"] < n:
            return (f"{n - c['analyzed'] - c['failed']} of {n} tracks not analyzed yet. Click one to preview it, "
                    "or Analyze all."), "idle"
        if c["look"]:
            return (f"All tracks analyzed. {c['look']} need{'s' if c['look'] == 1 else ''} a look (orange): check "
                    f"{'it' if c['look'] == 1 else 'those'}, then Write all."), "info"
        if c["failed"]:
            return f"{c['failed']} track(s) couldn't be read (red): click one to see why.", "warn"
        return "All tracks analyzed. Check the cues, then Write all.", "info"

    def state(self, since: int | None = None) -> dict:
        self.last_seen = time.time()
        with self.lock:
            c = self.counts()
            text, kind = self.status_line(c)
            try:
                undo = serato.latest_backup(settings_mod.app_dir() / "backups") is not None
            except OSError:
                undo = True
            out = {
                "app": "queset", "version": __version__, "rev": self.rev, "busy": self.busy,
                "progress": self.progress, "status": text, "status_kind": kind, "counts": c, "undo": undo,
                "serato": self.serato_open(),
                "recent": [f for f in self.settings.get("recent_folders", []) if isinstance(f, str)][:8],
            }
            if since != self.rev:
                out["rows"] = [self.row(t) for t in self.tracks.values()]
            return out

    def detail(self, key: str) -> dict:
        with self.lock:
            t = self.tracks.get(key)
            if t is None:
                return {"ok": False, "message": "That track isn't in the list any more."}
            r = t.result
            out = {"ok": True, "key": key, "title": t.title, "format": self.kind_label(t), "row": self.row(t),
                   "edited": t.edited, "soundcloud": t.soundcloud, "analyzed": bool(r), "busy": self.busy}
            if not r:
                out["sub"] = "Analyzing…" if self.busy else "Not analyzed yet."
            elif not r.get("ok"):
                out["sub"] = f"{self.kind_label(t)}  ·  couldn't be analyzed"
                out["error"] = r.get("error") or "Couldn't analyze this track."
            else:
                dur = float(r["duration"])
                if t.edited and not t.written:
                    state = "edited, not written yet"
                elif key in self.pending_write:
                    state = "written when Serato closes"
                elif t.written or t.written_at:
                    state = f"written {written_log.label(t.written_at)}".strip()
                else:
                    state = "not written yet"
                grid = r.get("grid_source", "QueSet") + (" grid with tempo changes" if r.get("tempo_changes")
                                                         else " grid")
                out["sub"] = (f"{self.kind_label(t)}  ·  {float(r['bpm']):.2f} BPM  ·  {int(dur // 60)}:"
                              f"{int(dur % 60):02d}  ·  {grid}  ·  {state}")
                out["reasons"] = t.look_reasons(self.grid_on()) if not (t.written or t.written_at) else []
                out["warning"] = r.get("warning") or ""
                out["write_error"] = t.write_error
                out["result"] = {k: r.get(k) for k in ("bpm", "duration", "cues", "loops", "bars", "blocks",
                                                       "offset_ms", "grid_source")}
                wf = r.get("waveform")
            if not r:
                out["existing"] = None
        if r and r.get("ok"):
            out["result"]["waveform"] = _wave_json(wf)
        elif not r:
            # the pads in the file now (read outside the lock: a USB stick can be slow)
            try:
                if t.soundcloud:
                    from .soundcloud import read_xml_cues
                    cues = read_xml_cues(t.path)
                else:
                    cues = serato.read_cues(t.path)
                out["existing"] = [{"pad": c.pad, "name": c.name, "color": c.color, "position_ms": c.position_ms}
                                   for c in cues]
            except Exception:
                out["existing"] = []
        return out

    def options(self) -> dict:
        s = self.settings
        return {
            "max_cues": s["max_cues"], "fill_phrases": s["fill_phrases"],
            "phrase_spacing_bars": s["phrase_spacing_bars"], "use_serato_grid": s.get("use_serato_grid", True),
            "intro_loop_bars": s.get("intro_loop_bars", 8), "outro_loop_bars": s.get("outro_loop_bars", 8),
            "cue_types": {k: {"name": s["cue_types"][k]["name"], "color": s["cue_types"][k]["color"],
                              "help": KIND_HELP[k]} for k in KIND_ORDER if k in s["cue_types"]},
            "colors": SERATO_COLORS,
        }

    # ------------------------------------------------------------------------------------------------ the list
    def add_paths(self, paths: list[str]) -> int:
        added = 0
        with self.lock:
            have = {os.path.normcase(k) for k in self.tracks}
            for p in paths:
                p = Path(os.path.normpath(p))
                key = str(p)
                if p.name.startswith("._") or os.path.normcase(key) in have:
                    continue
                if p.suffix.lower() in SUPPORTED_EXTENSIONS:
                    have.add(os.path.normcase(key))
                    self.tracks[key] = Track(p)
                    added += 1
            self._mark_twins()
            self._bump()
        self._scan_written()
        return added

    def _mark_twins(self):
        """The MP3 and the FLAC of one track look the same in the list: those get their format after the name."""
        by_stem: dict[str, list[Track]] = {}
        for t in self.tracks.values():
            if not t.soundcloud:
                by_stem.setdefault(os.path.normcase(t.path.stem), []).append(t)
        for twins in by_stem.values():
            for t in twins:
                t.title = f"{t.path.stem}  ·  {self.kind_label(t)}" if len(twins) > 1 else t.path.stem

    def _scan_written(self):
        """Tracks written before QueSet kept a log are found by their cues (QueSet's names on the pads)."""
        with self.lock:
            todo = [t for t in self.tracks.values() if not t.written_at and not getattr(t, "_scanned", False)]
            for t in todo:
                t._scanned = True
        if not todo:
            return

        def run():
            found = []
            for t in todo:
                try:
                    if t.soundcloud:
                        from .soundcloud import read_xml_cues
                        cues = read_xml_cues(t.path)
                    else:
                        cues = serato.read_cues(t.path)
                    if core.looks_like_queset(cues, self.settings):
                        found.append((t, os.path.getmtime(t.path)))
                except Exception:
                    pass
                time.sleep(0.005)          # gentle on a USB stick
            if found:
                with self.lock:
                    for t, ts in found:
                        t.written_at = t.written_at or ts
                    self._bump()
                try:
                    written_log.mark_at([(t.path, ts) for t, ts in found])
                except OSError:
                    pass
        threading.Thread(target=run, daemon=True).start()

    def remember_folder(self, folder: str):
        folder = os.path.normpath(folder)
        recent = [f for f in self.settings.get("recent_folders", []) if os.path.normcase(f) != os.path.normcase(folder)]
        self.settings["recent_folders"] = [folder] + recent[:7]
        self.settings["last_folder"] = folder
        self._save_settings()

    def _save_settings(self):
        try:
            # the window may have changed other settings meanwhile (its own size, watched folders): keep those
            disk = settings_mod.load()
            for k in ("max_cues", "fill_phrases", "phrase_spacing_bars", "use_serato_grid", "intro_loop_bars",
                      "outro_loop_bars", "cue_types", "recent_folders", "last_folder"):
                disk[k] = self.settings[k]
            settings_mod.save(disk)
        except OSError as exc:
            updater.log(f"web: saving settings failed: {exc!r}")

    def add(self, folders: list[str], files: list[str]) -> dict:
        folders = [f for f in folders if isinstance(f, str) and f.strip()]
        files = [f for f in files if isinstance(f, str) and f.strip()]
        missing = [f for f in folders if not os.path.isdir(f)]
        if missing and not files and len(missing) == len(folders):
            name = missing[0]
            return {"ok": False, "message": f"{name} isn't there. Is the USB stick plugged in?"}
        folders = [f for f in folders if os.path.isdir(f)]
        for f in folders:
            self.remember_folder(f)
        if folders:
            with self.lock:
                self._say(f"Looking for tracks in {Path(folders[0]).name or folders[0]}…")

        def run():
            found = [f for f in files if os.path.isfile(f)]
            for folder in folders:
                try:
                    found += core.walk_tracks(folder)
                except OSError as exc:
                    updater.log(f"web: folder walk failed: {exc!r}")
            n = self.add_paths(found)
            with self.lock:
                if n:
                    self._say(f"Added {n} track(s). Click one to preview it, or Analyze all.", "ok")
                else:
                    self._say("Nothing new to add: no MP3, WAV, AIFF, FLAC or M4A files there "
                              "(or they're already in the list).", "warn")
        threading.Thread(target=run, daemon=True).start()
        return {"ok": True}

    def pick(self, what: str) -> dict:
        """Windows' own folder or file dialog (the page can't see paths on the computer)."""
        if not self._picking.acquire(blocking=False):
            return {"ok": False, "message": "A window to choose tracks is already open (it may be behind this one)."}
        try:
            chosen = ask_paths(what, self.settings.get("last_folder") or "")
        finally:
            self._picking.release()
        if not chosen:
            return {"ok": True, "message": ""}
        if what == "folder":
            return self.add(chosen, [])
        self.settings["last_folder"] = str(Path(chosen[0]).parent)
        self._save_settings()
        return self.add([], chosen)

    def soundcloud_list(self) -> dict:
        try:
            from . import soundcloud
            tracks = {t.track_id: t for t in soundcloud.list_tracks()}
            playlists = soundcloud.list_playlists()
        except Exception as exc:
            return {"ok": False, "message": f"Couldn't read Serato's SoundCloud library: {exc}"}
        if not tracks:
            return {"ok": False, "message": "No SoundCloud tracks found. Log in to SoundCloud in Serato DJ Pro and "
                                            "load or analyze some tracks first."}
        entries = [("All analyzed SoundCloud tracks", list(tracks))] + playlists
        out = []
        for name, ids in entries:
            ready = sum(1 for i in ids if i in tracks)
            done = sum(1 for i in ids if i in tracks and written_log.when(tracks[i].xml))
            if ids and done == len(ids):
                note = "all written"
            elif done:
                note = f"{done} of {len(ids)} written, {ready - done} ready"
            else:
                note = f"{ready} of {len(ids)} ready"
            out.append({"name": name, "note": note})
        return {"ok": True, "playlists": out}

    def soundcloud_add(self, picks: list[int]) -> dict:
        from . import soundcloud
        tracks = {t.track_id: t for t in soundcloud.list_tracks()}
        entries = [("all", list(tracks))] + soundcloud.list_playlists()
        chosen, missing, seen = [], 0, set()
        for idx in picks:
            if not isinstance(idx, int) or not 0 <= idx < len(entries):
                continue
            for i in entries[idx][1]:
                if i in seen:
                    continue
                seen.add(i)
                if i in tracks:
                    chosen.append(tracks[i])
                else:
                    missing += 1
        with self.lock:
            for sc in chosen:
                key = str(sc.xml)
                if sc.length_ms:
                    self.sc_lengths[sc.track_id] = sc.length_ms
                if key not in self.tracks:
                    self.tracks[key] = Track(sc.xml, title=sc.display)
            msg = f"Added {len(chosen)} SoundCloud track(s)."
            if missing:
                msg += f" {missing} skipped: Serato hasn't analyzed them yet."
            self._say(msg, "ok")
        self._scan_written()
        return {"ok": True, "message": msg}

    def remove(self, keys: list[str]) -> dict:
        with self.lock:
            if self.busy:
                return {"ok": False, "message": "Wait for the analysis or write to finish (or Stop it)."}
            for k in keys:
                self.tracks.pop(k, None)
                self.pending_write.pop(k, None)
            self.message = ("", "idle")
            self._bump()
        return {"ok": True}

    def clear(self) -> dict:
        return self.remove(list(self.tracks))

    def mark_fine(self, keys: list[str]) -> dict:
        with self.lock:
            for k in keys:
                if k in self.tracks:
                    self.tracks[k].checked = True
            self._bump()
        return {"ok": True}

    def edit(self, key: str, cues, loops) -> dict:
        """The cues as you moved, renamed, added or deleted them on the waveform."""
        if not isinstance(cues, list) or len(cues) > 8:
            return {"ok": False, "message": "Serato DJ Pro has 8 hotcue pads."}
        with self.lock:
            t = self.tracks.get(key)
            if t is None or not t.result or not t.result.get("ok"):
                return {"ok": False, "message": "That track isn't analyzed."}
            dur = float(t.result["duration"])
            off = float(t.result.get("offset_ms") or 0.0)
            kinds = set(self.settings["cue_types"])
            clean = []
            for i, c in enumerate(sorted((c for c in cues if isinstance(c, dict)), key=lambda c: float(c["time"]))):
                tm = max(0.0, min(dur, float(c["time"])))
                kind = c.get("kind") if c.get("kind") in kinds else "phrase"
                color = str(c.get("color") or self.settings["cue_types"][kind]["color"]).upper()
                if color not in SERATO_COLORS.values():
                    color = self.settings["cue_types"][kind]["color"]
                d = {"pad": i, "kind": kind, "color": color, "name": _clean_name(c.get("name")) or kind.title(),
                     "time": round(tm, 4), "position_ms": int(round(tm * 1000 + off)), "bar": int(c.get("bar") or 0)}
                if c.get("custom"):
                    d["custom"] = True
                clean.append(d)
            t.result = dict(t.result)
            t.result["cues"] = clean
            if isinstance(loops, list) and "loops" in t.result:
                lps = []
                for lp in loops:
                    if not isinstance(lp, dict):
                        continue
                    a = max(0.0, min(dur, float(lp["time"])))
                    b = max(a, min(dur, float(lp["end"])))
                    lps.append({**{k: lp[k] for k in ("kind", "name", "bar") if k in lp}, "time": round(a, 4),
                                "end": round(b, 4), "start_ms": int(round(a * 1000 + off)),
                                "end_ms": int(round(b * 1000 + off))})
                t.result["loops"] = lps
            t.edited, t.written, t.write_error = True, False, ""
            self._bump()
        return {"ok": True}

    def reset(self, key: str) -> dict:
        with self.lock:
            t = self.tracks.get(key)
            if t is None or self.busy:
                return {"ok": False, "message": "Wait for the analysis or write to finish."}
            t.edited, t.result = False, None
            self._bump()
        return self.analyze([key])

    # ------------------------------------------------------------------------------------------------ work
    def _cfg(self) -> dict:
        cfg = dict(self.settings)
        cfg["sc_lengths"] = dict(self.sc_lengths)
        return cfg

    def _get_pool(self) -> ProcessPoolExecutor:
        with self._pool_lock:
            if self._pool is None:
                # half the cores: analysis stays quick and Serato stays smooth
                workers = max(1, min((os.cpu_count() or 2) // 2, 4))
                self._pool = ProcessPoolExecutor(max_workers=workers, initializer=worker.init_process)
            self._pool_used = time.time()
            return self._pool

    def let_go_of_pool(self) -> bool:
        """Idle for a while: the worker processes (~100 MB each with the analysis code) close."""
        with self._pool_lock:
            if self._pool is None or self.busy or time.time() - self._pool_used < POOL_IDLE:
                return False
            pool, self._pool = self._pool, None
        pool.shutdown(wait=False, cancel_futures=True)
        return True

    def analyze(self, keys: list[str] | None = None) -> dict:
        with self.lock:
            if self.busy:
                return {"ok": False, "message": "Already working. Stop it first, or wait."}
            targets = [self.tracks[k] for k in (keys if keys is not None else list(self.tracks)) if k in self.tracks]
            if not targets:
                return {"ok": False, "message": "No tracks to analyze."}
            self._start(False, targets)
        return {"ok": True}

    def stop(self) -> dict:
        self.stop_flag.set()
        with self.lock:
            self.phase = "Stopping…"
            self._bump()
        return {"ok": True}

    def write(self, keys: list[str] | None, only_new: bool = False, when: str = "") -> dict:
        """when: "" asks first if Serato is open, "now" writes anyway, "wait" writes once Serato closes."""
        with self.lock:
            if self.busy:
                return {"ok": False, "message": "Wait for the analysis to finish (or Stop it)."}
            targets = [self.tracks[k] for k in (keys if keys is not None else list(self.tracks)) if k in self.tracks]
            if only_new:
                targets = [t for t in targets if not (t.written or t.written_at)]
            if not targets:
                return {"ok": False, "message": "No tracks to write."}
        if when != "now" and self.serato_open(now=True):
            if when != "wait":
                return {"ok": False, "serato": True, "soundcloud": any(t.soundcloud for t in targets)}
            if when == "wait":
                self._wait_for_serato(targets)
                return {"ok": True, "message": f"{len(targets)} track(s) get their cues when Serato DJ Pro closes."}
        if when == "now" and any(t.soundcloud for t in targets) and self.serato_open(now=True):
            return {"ok": False, "message": "SoundCloud tracks have to wait for Serato to close: Serato keeps their "
                                            "cues in memory and would save over the new ones."}
        with self.lock:
            if self.busy:
                return {"ok": False, "message": "Already working."}
            self._start(True, targets)
        return {"ok": True}

    def _wait_for_serato(self, targets: list[Track]):
        with self.lock:
            for t in targets:
                self.pending_write[str(t.path)] = t
            self.message = ("", "idle")
            self._bump()
            if self._serato_waiting:
                return
            self._serato_waiting = True
        threading.Thread(target=self._serato_watch, daemon=True).start()

    def _serato_watch(self):
        """Once Serato has been gone for two looks (it saves its library while it closes), the tracks are written."""
        gone = 0
        try:
            while self.pending_write:
                time.sleep(3)
                self._serato = (0.0, False)
                gone = 0 if self.serato_open() else gone + 1
                if gone >= 2:
                    self._flush_pending()
                    break
        finally:
            self._serato_waiting = False

    def _flush_pending(self):
        with self.lock:
            targets = [t for k, t in self.pending_write.items() if k in self.tracks]
            self.pending_write.clear()
            self._bump()
            if not targets:
                return
            self.phase = f"Serato is closed. Writing {len(targets)} track(s)…"
            if self.busy:
                self._jobs.append(lambda: self._start(True, targets))
            else:
                self._start(True, targets)

    def writing(self) -> bool:
        """Cues are being written, or wait for Serato to close to be written: closing now would lose them."""
        with self.lock:
            return bool(self.pending_write) or (self.busy and self.writes)

    def quit(self, when_idle: bool) -> dict:
        """Setwing is closing (or updating). A write in progress or waiting for Serato is finished first,
        then QueSet closes by itself: {"held": true}. An analysis is just stopped."""
        if when_idle and self.writing():
            self.quit_when_idle = True
            updater.log("web: asked to close: closing once the cues are written")
            return {"ok": True, "held": True}
        self.stop_flag.set()
        self.quit_now.set()
        updater.log("web: asked to close")
        return {"ok": True}

    def cancel_wait(self) -> dict:
        with self.lock:
            self.pending_write.clear()
            self.message = ("", "idle")
            self._bump()
        return {"ok": True}

    def _start(self, write: bool, targets: list[Track]):
        """Called with the lock held."""
        self.busy = True
        self.writes = write
        self.stop_flag.clear()
        self.progress = [0, len(targets)]
        self.message = ("", "idle")
        self._bump()
        threading.Thread(target=self._worker, args=(targets, self._cfg(), write), daemon=True).start()

    def _worker(self, targets: list[Track], cfg: dict, write: bool):
        written, failed, broke = 0, 0, False
        try:
            written, failed = self._work(targets, cfg, write)
        except Exception as exc:     # never stay stuck on "busy"
            broke = True
            updater.log(f"web: worker failed: {exc!r}")
            with self.lock:
                self._say(f"Something went wrong: {type(exc).__name__}: {exc}", "err")
        finally:
            with self.lock:
                stopped = self.stop_flag.is_set()
                self.busy = False
                self.phase = ""
                self.progress = [0, 0]
                if stopped:
                    self._jobs.clear()
                    self._say("Stopped.", "idle")
                elif write and not broke:       # broke: what went wrong is already there
                    msg = f"Wrote cues to {written} track(s)."
                    if failed:
                        msg += f" {failed} failed."
                    msg += (" Serato shows them when it loads a track (if one shows old cues, select it and use "
                            "Rescan ID3 Tags).")
                    self._say(msg, "warn" if failed else "ok")
                self._bump()
                while self._jobs and not self.busy:
                    self._jobs.pop(0)()

    def _work(self, targets: list[Track], cfg: dict, write: bool) -> tuple[int, int]:
        backup = serato.BackupLog(settings_mod.app_dir() / "backups") if write else None
        sig = core.settings_sig(cfg)
        cfg["_sig"] = sig
        todo = [t for t in targets if not t.edited and
                (t.result is None or not t.result.get("ok") or t.result.get("_sig") != sig)]
        results: dict[str, dict] = {}

        def got(t: Track, res: dict, n: int):
            res["_sig"] = sig
            results[str(t.path)] = res
            with self.lock:
                self.progress[0] = n
                if t.edited:
                    return          # cues edited while this analysis ran: the edits win
                t.result, t.written, t.write_error = _compact(res), False, ""
                t.status = "Ready to write" if res.get("ok") else "Couldn't analyze"
                self._bump()

        if todo:
            with self.lock:
                self.phase = f"Analyzing {len(todo)} track(s)…"
                self.progress = [0, len(todo)]
                self._bump()
            done = 0
            rest = []
            for t in todo:
                hit = worker.cached(str(t.path), sig)
                if hit is None:
                    rest.append(t)
                    continue
                done += 1
                got(t, hit, done)
            if rest and not self.stop_flag.is_set():
                try:
                    pool = self._get_pool()
                    futs = {pool.submit(worker.analyze, str(t.path), cfg): t for t in rest}
                except Exception:          # a broken pool (a worker crashed): start a fresh one
                    with self._pool_lock:
                        self._pool = None
                    pool = self._get_pool()
                    futs = {pool.submit(worker.analyze, str(t.path), cfg): t for t in rest}
                for fut in as_completed(futs):
                    if self.stop_flag.is_set():
                        for f in futs:
                            f.cancel()
                        break
                    t = futs[fut]
                    try:
                        res = fut.result()
                    except Exception as exc:
                        res = {"path": str(t.path), "ok": False, "error": f"{type(exc).__name__}: {exc}"}
                        with self._pool_lock:
                            self._pool = None
                    done += 1
                    got(t, res, done)
                    self._pool_used = time.time()
        written, failed = 0, 0
        if write and not self.stop_flag.is_set():
            with self.lock:
                self.phase = "Writing cues…"
                self.progress = [0, len(targets)]
                self._bump()
            sc_checked = -1
            for i, t in enumerate(targets, start=1):
                if self.stop_flag.is_set():
                    break
                res = results.get(str(t.path)) or t.result
                if not res or not res.get("ok"):
                    failed += 1
                    continue
                try:
                    check = t.soundcloud and (sc_checked < 0 or i - sc_checked >= 25)
                    if check:
                        sc_checked = i
                    core.write_track(t, res, sig, backup, check_serato=check)
                    written += 1
                    with self.lock:
                        t.written, t.write_error = True, ""
                        t.written_at = written_log.when(t.path)
                        self.progress[0] = i
                        self._bump()
                except Exception as exc:
                    failed += 1
                    updater.log(f"web: write failed: {t.path}: {exc!r}")
                    with self.lock:
                        t.write_error = core.write_error_text(exc, t.path)
                        self._bump()
        return written, failed

    def undo(self) -> dict:
        with self.lock:
            if self.busy:
                return {"ok": False, "message": "Wait for the analysis or write to finish."}
            last = serato.latest_backup(settings_mod.app_dir() / "backups")
            if not last:
                return {"ok": False, "message": "There is no write to undo."}
            if serato.backup_has_soundcloud(last) and self.serato_open(now=True):
                return {"ok": False, "message": "Serato DJ Pro is open. Close it, then click Undo again: Serato keeps "
                                                "SoundCloud cues in memory and would save over the old ones."}
            self.busy = True
            self.writes = True
            self.phase = "Putting back the hotcues from before the last write…"
            self._bump()
            keep = [(str(t.path), t.result["_sig"], t.result) for t in self.tracks.values()
                    if t.result and t.result.get("ok") and t.result.get("_sig") and not t.edited]

        def run():
            msg, kind = "", "ok"
            try:
                restored = [item["path"] for item in serato.read_backup(last)]
                done, errors = serato.undo_backup(last)
                left = {item["path"] for item in serato.read_backup(last)} if last.exists() else set()
                restored = [p for p in restored if p not in left]
                try:
                    written_log.forget(restored)
                except OSError:
                    pass
                back = {os.path.normcase(p) for p in restored}
                for path, sig, res in keep:
                    if os.path.normcase(path) in back:
                        worker.restamp(path, sig, res)
                msg = f"Restored {done} track(s)."
                if errors:
                    msg += f" {len(errors)} couldn't be restored: " + "; ".join(errors[:3])
                    if left:
                        msg += ". If the drive is unplugged, plug it in and click Undo again."
                    kind = "warn"
            except Exception as exc:
                msg, kind = f"Undo failed: couldn't read the backup {last.name}: {exc}", "err"
            with self.lock:
                for t in self.tracks.values():
                    if t.written or t.written_at:
                        t.written = False
                        t.written_at = written_log.when(t.path)
                self.busy = False
                self.phase = ""
                self._say(msg, kind)
        threading.Thread(target=run, daemon=True).start()
        return {"ok": True}

    def set_options(self, body: dict) -> dict:
        with self.lock:
            if self.busy:
                return {"ok": False, "message": "Wait for the analysis or write to finish."}
            s = self.settings
            try:
                s["max_cues"] = min(8, max(1, int(body.get("max_cues", s["max_cues"]))))
                s["fill_phrases"] = bool(body.get("fill_phrases", s["fill_phrases"]))
                sp = int(body.get("phrase_spacing_bars", s["phrase_spacing_bars"]))
                s["phrase_spacing_bars"] = sp if sp in (8, 16, 32) else s["phrase_spacing_bars"]
                s["use_serato_grid"] = bool(body.get("use_serato_grid", s.get("use_serato_grid", True)))
                for k in ("intro_loop_bars", "outro_loop_bars"):
                    v = int(body.get(k, s.get(k, 8)))
                    s[k] = v if v in (0, 4, 8, 16, 32) else s.get(k, 8)
            except (TypeError, ValueError):
                return {"ok": False, "message": "Those settings don't look right."}
            types = body.get("cue_types")
            if isinstance(types, dict):
                colors = set(SERATO_COLORS.values())
                for k, v in types.items():
                    if k in s["cue_types"] and isinstance(v, dict):
                        name = _clean_name(v.get("name"))
                        if name:
                            s["cue_types"][k]["name"] = name
                        color = str(v.get("color") or "").upper()
                        if color in colors:
                            s["cue_types"][k]["color"] = color
            self._save_settings()
            self._bump()
        return {"ok": True, "message": "Saved. Tracks are analyzed again with these settings (edited ones keep "
                                       "your edits)."}

    # ------------------------------------------------------------------------------------------------ listening
    def clip(self, key: str, start: float) -> bytes:
        """A few seconds of the track from `start`, as a WAV the page plays (every format, AIFF too)."""
        from .player import LENGTH, SR, _segment
        t = self.tracks.get(key)
        if t is None or t.soundcloud:
            raise LookupError(key)
        seg = _segment(str(t.path), max(0.0, start), LENGTH)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(seg.tobytes())
        return buf.getvalue()

    def reveal(self, key: str) -> dict:
        t = self.tracks.get(key)
        if t is None or t.soundcloud or not (os.name == "nt" or sys.platform == "darwin"):
            return {"ok": False, "message": ""}
        try:
            subprocess.Popen(["/usr/bin/open", "-R", str(t.path)] if sys.platform == "darwin" else
                             ["explorer", "/select,", str(t.path)])
        except OSError as exc:
            return {"ok": False, "message": f"Couldn't open the folder: {exc}"}
        return {"ok": True}

    def open_window(self) -> dict:
        """The QueSet window, for what the page doesn't do (watching folders, Compare with my cues)."""
        try:
            if is_queset_exe():
                cmd = [sys.executable]
            else:
                exe = Path(sys.executable)
                w = exe.with_name("pythonw.exe")
                cmd = [str(w if os.name == "nt" and w.is_file() else exe), str(base_dir() / "main.py")]
            kw: dict = dict(cwd=str(base_dir()), close_fds=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if os.name == "nt":
                kw["creationflags"] = 0x8 | 0x200
            else:
                kw["start_new_session"] = True
            subprocess.Popen(cmd, **kw)
        except Exception as exc:
            return {"ok": False, "message": f"Couldn't open the QueSet window: {exc}"}
        return {"ok": True, "message": "The QueSet window is opening."}


def _mac_paths(what: str, start: str) -> list[str]:
    """The Mac's own dialog, through osascript: Tk outside the main thread would end QueSet there."""
    at = " default location (POSIX file (item 1 of argv))" if start and os.path.isdir(start) else ""
    choose = (f'set picked to {{choose folder with prompt "Choose a music folder (subfolders included)"{at}}}'
              if what == "folder" else
              f'set picked to choose file with prompt "Choose tracks" of type {{"public.audio", "public.mpeg-4"}}{at}'
              " with multiple selections allowed")
    script = ["on run argv", "activate", choose, 'set out to ""', "repeat with p in picked",
              "set out to out & POSIX path of p & linefeed", "end repeat", "return out", "end run"]
    try:
        r = subprocess.run(["/usr/bin/osascript", *(x for line in script for x in ("-e", line)), start],
                           capture_output=True, timeout=1800, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return []
    return [p for p in r.stdout.decode("utf-8", "replace").splitlines() if p] if r.returncode == 0 else []


def ask_paths(what: str, start: str) -> list[str]:
    """The system's own dialog, on top of everything: a folder, or tracks."""
    if sys.platform == "darwin":
        return _mac_paths(what, start)
    try:
        import tkinter as tk
        from tkinter import filedialog
    except ImportError:
        return []
    result: list = []

    def run():
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            if what == "folder":
                f = filedialog.askdirectory(parent=root, title="Choose a music folder (subfolders included)",
                                            initialdir=start or None, mustexist=True)
                result.extend([f] if f else [])
            else:
                exts = " ".join(f"*{e}" for e in SUPPORTED_EXTENSIONS)
                fs = filedialog.askopenfilenames(parent=root, title="Choose tracks", initialdir=start or None,
                                                 filetypes=[("Audio", exts), ("All files", "*.*")])
                result.extend(root.tk.splitlist(fs) if isinstance(fs, str) else list(fs or []))
        finally:
            root.destroy()

    t = threading.Thread(target=run, daemon=True)     # Tk wants a thread of its own here
    t.start()
    t.join(1800)
    return [p for p in result if isinstance(p, str) and p]


# ---------------------------------------------------------------------------------------------------- the server
def make_handler(session: Session):
    page_file = base_dir() / "assets" / "web.html"

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 60

        def log_message(self, *a):
            pass

        def _send(self, code: int, body, ctype: str = "application/json", extra: dict | None = None):
            if isinstance(body, (dict, list)):
                body = json.dumps(body, default=_plain).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _safely(self, route):
            try:
                route()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                self.close_connection = True
            except Exception as exc:
                updater.log(f"web: {self.command} {self.path}: {exc!r}")
                self.close_connection = True
                try:
                    self._send(500, {"ok": False, "message": f"Something went wrong in QueSet: {exc}"})
                except OSError:
                    pass

        def _local(self) -> bool:
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            return host in ("127.0.0.1", "localhost", "::1")

        def do_GET(self):
            self._safely(self._get)

        def do_POST(self):
            self._safely(self._post)

        def _get(self):
            if not self._local():
                return self._send(403, {"error": "forbidden"})
            u = urlparse(self.path)
            q = parse_qs(u.query)
            p = u.path
            if p == "/":
                return self._send(200, page_file.read_bytes(), "text/html; charset=utf-8")
            if p in ("/icon.png", "/favicon.ico"):
                f = base_dir() / "assets" / ("icon.png" if p == "/icon.png" else "icon.ico")
                return self._send(200, f.read_bytes(), "image/png" if p == "/icon.png" else "image/x-icon")
            if p == "/api/whoami":
                return self._send(200, {"app": "queset", "version": __version__,
                                        "edition": os.environ.get("DJSUITE_EDITION", "")})
            if p == "/api/state":
                since = q.get("rev", [""])[0]
                return self._send(200, session.state(int(since) if since.lstrip("-").isdigit() else None))
            if p == "/api/track":
                return self._send(200, session.detail(q.get("key", [""])[0]))
            if p == "/api/options":
                return self._send(200, session.options())
            if p == "/api/soundcloud":
                return self._send(200, session.soundcloud_list())
            if p == "/api/clip":
                try:
                    data = session.clip(q.get("key", [""])[0], float(q.get("t", ["0"])[0]))
                except LookupError:
                    return self._send(404, {"error": "not found"})
                except Exception as exc:
                    return self._send(422, {"ok": False, "message": f"Couldn't play it: {exc}"})
                return self._send(200, data, "audio/wav")
            return self._send(404, {"error": "not found"})

        def _post(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if not 0 <= n <= 2_000_000:
                self.close_connection = True
                return self._send(400, {"error": "bad length"})
            raw = self.rfile.read(n)
            if not self._local() or (
                    self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
                return self._send(403, {"error": "forbidden"})
            try:
                b = json.loads(raw or b"{}")
            except ValueError:
                return self._send(400, {"error": "bad json"})
            if not isinstance(b, dict):
                return self._send(400, {"error": "bad json"})
            p = urlparse(self.path).path
            keys = b.get("keys")
            keys = [k for k in keys if isinstance(k, str)] if isinstance(keys, list) else None
            routes = {
                "/api/pick": lambda: session.pick("folder" if b.get("what") == "folder" else "files"),
                "/api/add": lambda: session.add(list(b.get("folders") or []), list(b.get("files") or [])),
                "/api/soundcloud": lambda: session.soundcloud_add(list(b.get("picks") or [])),
                "/api/analyze": lambda: session.analyze(keys),
                "/api/stop": session.stop,
                "/api/write": lambda: session.write(keys, bool(b.get("only_new")), str(b.get("when") or "")),
                "/api/wait/cancel": session.cancel_wait,
                "/api/undo": session.undo,
                "/api/edit": lambda: session.edit(str(b.get("key")), b.get("cues"), b.get("loops")),
                "/api/reset": lambda: session.reset(str(b.get("key"))),
                "/api/fine": lambda: session.mark_fine(keys or []),
                "/api/remove": lambda: session.remove(keys or []),
                "/api/clear": session.clear,
                "/api/options": lambda: session.set_options(b),
                "/api/reveal": lambda: session.reveal(str(b.get("key"))),
                "/api/window": session.open_window,
                "/api/quit": lambda: session.quit(bool(b.get("when_idle", True))),
            }
            if p not in routes:
                return self._send(404, {"error": "not found"})
            return self._send(200, routes[p]())

    return H


class _Server(ThreadingHTTPServer):
    # On Windows, Python's address reuse lets two programs listen on one port; never share it.
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # Not HTTPServer's own: it looks this computer's name up first, which can take half a minute on a Mac
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def _already_here(port: int) -> bool:
    import urllib.request
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/api/whoami", timeout=2) as r:
            return json.loads(r.read(2000)).get("app") == "queset"
    except Exception:
        return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="QueSet --web", description="QueSet as a page (Setwing's Cues tab)")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--no-browser", action="store_true", help="don't open a browser (Setwing shows the page)")
    ap.add_argument("--stay", action="store_true", help="never close by itself when idle")
    a = ap.parse_args(argv)
    url = f"http://127.0.0.1:{a.port}/"
    if _already_here(a.port):
        if not a.no_browser:
            webbrowser.open(url)
        return 0
    session = Session()
    try:
        srv = _Server(("127.0.0.1", a.port), make_handler(session))
    except OSError as exc:
        updater.log(f"web: can't open port {a.port}: {exc!r}")
        return 1
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    updater.log(f"web: QueSet {__version__} at {url}")
    if not a.no_browser:
        webbrowser.open(url)
    try:
        while not session.quit_now.wait(5):
            if session.quit_when_idle and not session.writing():
                updater.log("web: the cues are written, closing as Setwing asked")
                break
            session.let_go_of_pool()
            # Nothing in the list, nothing to do, and no page has asked for a while: close, so an unused QueSet
            # doesn't sit in memory. A list of tracks is never thrown away like this.
            idle = time.time() - session.last_seen > QUIT_IDLE
            if idle and not a.stay and not session.tracks and not session.busy and not session.pending_write:
                updater.log("web: idle with an empty list, closing")
                break
    except KeyboardInterrupt:
        pass
    srv.shutdown()
    with session._pool_lock:
        if session._pool is not None:
            session._pool.shutdown(wait=False, cancel_futures=True)
    return 0
