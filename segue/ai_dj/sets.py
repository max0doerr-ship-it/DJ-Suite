"""Sets made on the set builder website, and playing through one in the panel.

The website (ai_dj/builder.html) works from a copy of the tracks you've played in Serato,
since SoundCloud lets no app browse its catalog. Segue hands that copy over as a "tracks
file" (or, when the website is opened from Segue itself, directly). A finished set comes
back as a small JSON "set file":

    {"segue_set": 1, "id": "...", "name": "Friday warm-up", "updated": "2026-10-11T21:00:00Z",
     "tracks": [{"title": ..., "artist": ..., "bpm": ..., "key": ..., "energy": ..., "stream": ..., "path": ...}]}

Set files live in a "sets" folder next to the app, which updates leave alone. Any set file
that lands in your Downloads folder is picked up from there too, so saving a set from the
website on this computer is all it takes.

While a set is playing, each track of it you load onto a deck is ticked off and the next
unplayed one becomes "up next". Tracks are matched by name, because the same SoundCloud
track can be logged under slightly different ids.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
import secrets
import threading
from collections import Counter
from pathlib import Path
from typing import Any

from .matching import camelot_str, energy_of, to_bpm

APP_DIR = Path(__file__).resolve().parent.parent
SETS_DIR = APP_DIR / "sets"
PROGRESS_FILE = "progress.json"
SUFFIX = ".segue-set.json"
FORMAT = 1
MAX_SET = 300
MAX_FILE = 2_000_000  # bytes; a set file is a few KB, so anything bigger isn't one

_TRACK_FIELDS = ("title", "artist", "bpm", "key", "camelot", "energy", "genre", "stream", "path", "length")
_NUMBERS = ("bpm", "energy", "length")


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def downloads_dir() -> Path:
    """The Downloads folder: where Windows really keeps it, which may be moved to another drive
    or into OneDrive, not just the usual place in the user folder."""
    if os.environ.get("SEGUE_DOWNLOADS"):
        return Path(os.environ["SEGUE_DOWNLOADS"])
    return _windows_downloads() or Path.home() / "Downloads"


def _windows_downloads() -> Path | None:
    if os.name != "nt":
        return None
    try:
        import ctypes
        import uuid

        guid = uuid.UUID("374DE290-123F-4565-9164-39C4925E467B").bytes_le  # FOLDERID_Downloads
        out = ctypes.c_wchar_p()
        shell32, ole32 = ctypes.windll.shell32, ctypes.windll.ole32
        shell32.SHGetKnownFolderPath.argtypes = [ctypes.c_char_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p)]
        if shell32.SHGetKnownFolderPath(guid, 0, None, ctypes.byref(out)) != 0:
            return None
        try:
            return Path(out.value) if out.value else None
        finally:
            ole32.CoTaskMemFree(out)
    except Exception:
        return None


# ---------------------------------------------------------------- tracks file


def catalog(library: list[dict]) -> list[dict[str, Any]]:
    """The tracks the website can build sets from: everything with a name, streams first,
    since those are what you play."""
    out, seen = [], set()
    for t in sorted(library, key=lambda t: not t.get("stream")):
        title = (t.get("title") or "").strip()
        if not title:
            continue
        ident = name_key(t)
        if ident in seen:
            continue
        seen.add(ident)
        out.append({
            "title": title,
            "artist": (t.get("artist") or "").strip(),
            "bpm": round(b, 2) if (b := to_bpm(t.get("bpm"))) else None,
            "key": t.get("key") or None,
            "camelot": camelot_str(t.get("key")),
            "energy": energy_of(t),
            "genre": t.get("genre") or "",
            "stream": t.get("stream"),
            "path": t.get("path") if t.get("stream") else None,
        })
    return out


def tracks_file(library: list[dict]) -> dict[str, Any]:
    return {"segue_tracks": 1, "made": now_iso(), "tracks": catalog(library)}


def save_tracks_file(library: list[dict], folder: Path | None = None, data: dict | None = None) -> Path:
    folder = folder or downloads_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "segue-tracks.json"
    path.write_text(json.dumps(data or tracks_file(library), ensure_ascii=False), encoding="utf-8")
    return path


# ---------------------------------------------------------------- set files


def _norm(s: str | None) -> str:
    s = (s or "").lower()
    s = re.sub(r"[\(\[][^\)\]]*(original mix|free d(ownload|l)|out now|premiere)[^\)\]]*[\)\]]", " ", s)
    return " ".join(re.sub(r"[^\w]+", " ", s).split())


def name_key(t: dict) -> str:
    return _norm(t.get("title")) + "\0" + _norm(t.get("artist"))


def same_track(a: dict, b: dict) -> bool:
    """Same track by name. SoundCloud uploads often put the artist in the title
    ("Artist - Track") or leave the artist out, so either form matches."""
    ta, tb = _norm(a.get("title")), _norm(b.get("title"))
    if not ta or not tb:
        return False
    aa, ab = _norm(a.get("artist")), _norm(b.get("artist"))
    if ta == tb:
        return not aa or not ab or aa == ab
    full_a, full_b = f"{aa} {ta}".strip(), f"{ab} {tb}".strip()
    return full_a == tb or full_b == ta or full_a == full_b


def _clean_track(t: Any) -> dict[str, Any] | None:
    if not isinstance(t, dict):
        return None
    out = {}
    for k in _TRACK_FIELDS:
        v = t.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            if not abs(v) < 1e12:
                continue  # NaN or Infinity: the panel can't read an answer with one in it
            v = v if k in _NUMBERS else str(v)  # a title that is just a number, say 1999
        if isinstance(v, (str, int, float)) and not isinstance(v, bool):
            out[k] = v if not isinstance(v, str) else v[:300]
    if not str(out.get("title", "")).strip():
        return None
    return out


def _safe_id(v: Any) -> str:
    s = re.sub(r"[^A-Za-z0-9_-]", "", str(v or ""))[:40]
    return s or secrets.token_hex(6)


def validate(data: Any) -> dict[str, Any]:
    """A clean set from untrusted JSON, or ValueError with a message for the panel."""
    if not isinstance(data, dict) or data.get("segue_set") is None or not isinstance(data.get("tracks"), list):
        raise ValueError("That isn't a Segue set file.")
    tracks = [c for t in data["tracks"][:MAX_SET] if (c := _clean_track(t))]
    if not tracks:
        raise ValueError("That set has no tracks in it.")
    name = " ".join(str(data.get("name") or "").split())[:80] or "Untitled set"
    updated = str(data.get("updated") or "")[:30] or now_iso()
    return {"segue_set": FORMAT, "id": _safe_id(data.get("id")), "name": name, "updated": updated, "tracks": tracks}


def _a_moment_after(updated: str) -> str:
    try:
        t = _dt.datetime.fromisoformat(updated.replace("Z", "+00:00")).astimezone(_dt.timezone.utc)
        return (t + _dt.timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OverflowError):
        return now_iso()


def _locked(fn):
    """One change at a time: the panel's poll and a tap on a track can both write progress."""
    def run(self, *a, **k):
        with self._lock:
            return fn(self, *a, **k)
    run.__name__, run.__doc__ = fn.__name__, fn.__doc__
    return run


SEEN_FILE = "downloads-seen.json"


class SetStore:
    """The sets folder, plus which tracks of each set have been played."""

    def __init__(self, folder: Path = SETS_DIR, downloads: Path | None = None):
        self.folder = Path(folder)
        self.downloads = downloads
        self._lock = threading.RLock()
        # Set files in Downloads already taken in, kept on disk so a set you deleted in Segue
        # doesn't come back from its old file in Downloads the next time Segue opens.
        try:
            seen = json.loads((self.folder / SEEN_FILE).read_text(encoding="utf-8"))
            self._seen_downloads: dict[str, float] = {str(k): v for k, v in seen.items()} if isinstance(seen, dict) else {}
        except (OSError, ValueError):
            self._seen_downloads = {}

    # --- files

    def _path(self, set_id: str) -> Path:
        return self.folder / f"{_safe_id(set_id)}{SUFFIX}"

    @_locked
    def save(self, data: Any, base: str | None = None) -> dict[str, Any]:
        """base: the 'updated' of the copy the set builder was changing. If the set was changed
        somewhere else since (the phone, another tab), both are kept: this one gets a new name."""
        s = validate(data)
        old = self.get(s["id"])
        if old and base is not None:
            if base != old["updated"]:
                s.update(id=secrets.token_hex(6), name=f"{s['name'][:76]} (2)")
                old = None
            elif s["updated"] <= old["updated"]:  # last changed on a device whose clock is ahead
                s["updated"] = _a_moment_after(old["updated"])
        elif old and old["updated"] > s["updated"]:
            return old  # already have a newer copy of this set
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = self._path(s["id"]).with_suffix(".tmp")
        tmp.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self._path(s["id"]))
        if old and [name_key(t) for t in old["tracks"]] != [name_key(t) for t in s["tracks"]]:
            self._order_changed(old, s)
        return s

    def get(self, set_id: str) -> dict[str, Any] | None:
        try:
            raw = self._path(set_id).read_text(encoding="utf-8")
            return validate(json.loads(raw))
        except (OSError, ValueError):
            return None

    @_locked
    def delete(self, set_id: str) -> None:
        try:
            self._path(set_id).unlink()
        except OSError:
            pass
        self.reset(set_id)

    def list(self) -> list[dict[str, Any]]:
        self.pick_up_downloads()
        out = []
        try:
            files = list(self.folder.glob("*" + SUFFIX))
        except OSError:
            files = []
        progress = self._progress()
        for f in files:
            s = self.get(f.name[: -len(SUFFIX)])
            if not s:
                continue
            p = progress.get(s["id"], {})
            out.append({
                "id": s["id"], "name": s["name"], "updated": s["updated"], "count": len(s["tracks"]),
                "played": len(p.get("done", [])), "active": bool(p.get("active")),
            })
        out.sort(key=lambda s: s["updated"], reverse=True)
        return out

    @_locked
    def pick_up_downloads(self) -> list[str]:
        """Copy set files saved from the website into Downloads. Only looks at files that are
        new or changed since the last look."""
        d = self.downloads
        if d is None:
            return []
        try:
            files = [f for f in d.iterdir() if f.name.lower().endswith(".json") and "segue-set" in f.name.lower()]
        except OSError:
            return []
        got, before = [], dict(self._seen_downloads)
        for f in files:
            try:
                st = f.stat()
                if self._seen_downloads.get(str(f)) == st.st_mtime or st.st_size > MAX_FILE:
                    continue
                try:
                    got.append(self.save(json.loads(f.read_text(encoding="utf-8")))["id"])
                except ValueError:
                    pass  # not a set, or not all there yet: then it changes, and gets another look
                self._seen_downloads[str(f)] = st.st_mtime
            except OSError:
                continue  # in use (a virus scan, the browser): try again at the next look
        if self._seen_downloads != before:
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                tmp = self.folder / (SEEN_FILE + ".tmp")
                tmp.write_text(json.dumps(self._seen_downloads), encoding="utf-8")
                os.replace(tmp, self.folder / SEEN_FILE)
            except OSError:
                pass
        return got

    # --- playing through a set

    def _progress(self) -> dict[str, dict]:
        try:
            data = json.loads((self.folder / PROGRESS_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        # Only what follow() can use: Live asks for it all the time, so an odd value in here
        # would keep Live from answering until the file was gone.
        kept = {"done": int, "baseline": str}
        return {k: {**v, **{f: [x for x in v[f] if type(x) is kind] if isinstance(v[f], list) else []
                            for f, kind in kept.items() if f in v}}
                for k, v in data.items() if isinstance(v, dict)}

    def _write_progress(self, data: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = self.folder / (PROGRESS_FILE + ".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, self.folder / PROGRESS_FILE)

    @_locked
    def start(self, set_id: str, loaded: list[dict]) -> None:
        """Play this set from here. Whatever is already loaded this session doesn't count, so a
        track you played earlier tonight isn't ticked off by mistake."""
        data = self._progress()
        for p in data.values():
            p["active"] = False
        p = data.setdefault(_safe_id(set_id), {"done": []})
        p.update(active=True, baseline=sorted(name_key(t) for t in loaded))
        self._write_progress(data)

    @_locked
    def stop(self) -> None:
        data = self._progress()
        for p in data.values():
            p["active"] = False
        self._write_progress(data)

    @_locked
    def reset(self, set_id: str) -> None:
        data = self._progress()
        if data.pop(_safe_id(set_id), None) is not None:
            self._write_progress(data)

    def _order_changed(self, old: dict, new: dict) -> None:
        """A set you're playing goes on, and what you've played of it stays ticked off wherever it
        is now. Any other set starts fresh."""
        data = self._progress()
        p = data.get(new["id"], {})
        if not p.get("active"):
            self.reset(new["id"])
            return
        played = [name_key(old["tracks"][i]) for i in p.get("done", []) if i < len(old["tracks"])]
        done = []
        for i, t in enumerate(new["tracks"]):
            if name_key(t) in played:
                played.remove(name_key(t))  # in the set twice, played once: only the first is ticked off
                done.append(i)
        p["done"] = done
        self._write_progress(data)

    @_locked
    def mark(self, set_id: str, index: int, done: bool) -> None:
        s = self.get(set_id)
        if not s or not 0 <= index < len(s["tracks"]):
            raise ValueError("That track isn't in the set.")
        data = self._progress()
        p = data.setdefault(_safe_id(set_id), {"done": []})
        marks = set(p.get("done", []))
        marks.add(index) if done else marks.discard(index)
        p["done"] = sorted(marks)
        self._write_progress(data)

    def active_id(self) -> str | None:
        return next((k for k, p in self._progress().items() if p.get("active")), None)

    @_locked
    def follow(self, set_id: str, loaded: list[dict]) -> dict[str, Any] | None:
        """The set with each track's state, ticking off tracks loaded since it was started."""
        s = self.get(set_id)
        if not s:
            return None
        data = self._progress()
        p = data.get(s["id"], {"done": []})
        done = set(p.get("done", []))
        if p.get("active"):
            before = Counter(p.get("baseline", []))
            fresh = []
            for t in loaded:
                k = name_key(t)
                if before[k]:
                    before[k] -= 1  # loaded before Play; loading it again after Play does count
                else:
                    fresh.append(t)
            newly = {i for i, t in enumerate(s["tracks"]) if i not in done and any(same_track(t, l) for l in fresh)}
            if newly:
                done |= newly
                p["done"] = sorted(done)
                data[s["id"]] = p
                try:
                    self._write_progress(data)
                except OSError:  # disk full or file in use: Live goes on, the next look tries again
                    pass
        n = len(s["tracks"])
        last = max(done) if done else -1
        up_next = next((i for i in range(last + 1, n) if i not in done), None)
        if up_next is None:
            up_next = next((i for i in range(n) if i not in done), None)
        return {**s, "active": bool(p.get("active")), "done": sorted(done), "up_next": up_next}
