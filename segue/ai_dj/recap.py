"""Gig recap: a set you played, in numbers, from Serato's history.

Each Serato session file is one gig (one run of Serato). A recap shows how long it ran, how
many tracks you played, the tempo over the night and how the mixes went, and it can be saved
as a set in the Sets tab or as a share card. Past gigs are listed as your gig history, and a
gig can be given a name, like the venue, so the list says what you played where.

Serato logs one play as two or three entries, so plays are deduped the same way as in Stats.
Streams often have no key or BPM in the history, so each play borrows them from the library
copy of the same track (which, for SoundCloud, includes Serato's saved analysis).

When Serato closes after a gig, the panel offers the recap once. Names and which recaps were
already offered live in a small file next to the app, which updates leave alone.
"""

from __future__ import annotations

import base64
import datetime as _dt
import json
import os
import platform
import re
from pathlib import Path
from typing import Any, Callable

from . import sets
from .learning import track_id
from .matching import bpm_score, camelot_str, energy_of, key_score, norm_path, to_bpm
from .serato import stream_service

APP_DIR = Path(__file__).resolve().parent.parent
RECAPS_DIR = APP_DIR / "recaps"
MIN_TRACKS = 3  # fewer plays than this is Serato opened to check something, not a gig
MIN_SPAN = _dt.timedelta(minutes=10)  # nor is flicking through a few tracks in a minute
MIN_PLAY = 30  # seconds: a track on the deck for less than this was a preview or a cue check
REPEAT_WITHIN = 180  # seconds: the same track again this soon is still the same play
GAP = _dt.timedelta(hours=2)  # Serato left open between nights: a gap this long starts a new gig
LAST_TRACK = _dt.timedelta(minutes=15)  # Serato marks a track's end only when it leaves the deck
POP_WITHIN = _dt.timedelta(hours=12)  # only offer a recap for a gig that just ended
TEMPO_PCT = 6.0  # a change of tempo bigger than this is a jump
MAX_CARD = 15_000_000  # bytes; a share card is a few hundred KB


def gig_id(path: Path | str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "", Path(path).stem)[:60] or "gig"


def _when(e: dict) -> _dt.datetime | None:
    t = e.get("start_time")
    return t if isinstance(t, _dt.datetime) else None


def _end(e: dict) -> _dt.datetime | None:
    t = e.get("end_time")
    return t if isinstance(t, _dt.datetime) else None


def _enricher(library: list[dict]) -> Callable[[dict], dict]:
    by_path = {norm_path(t.get("path")): t for t in library if t.get("path")}
    by_name = {tid: t for t in library if (tid := track_id(t))}

    def enrich(e: dict) -> dict:
        lib = by_path.get(norm_path(e.get("path"))) or by_name.get(track_id(e))
        out = dict(lib or {})
        out.update({k: v for k, v in e.items() if v not in (None, "", 0)})
        out["stream"] = stream_service(out.get("path"))
        return out

    return enrich


def _short(e: dict) -> bool:
    a, b = _when(e), _end(e)
    return bool(a and b and (b - a).total_seconds() < MIN_PLAY)


def plays(entries: list[dict], library: list[dict], enrich: Callable[[dict], dict] | None = None) -> list[dict]:
    """The tracks played in one session, once each, with what the library knows about them.

    Only what Serato marked as played, without previews (on a deck under MIN_PLAY seconds).
    Serato logs one play as two or three entries, and checking another track in between
    (A, B, A) is still one play of A, so the same track again within REPEAT_WITHIN counts once."""
    enrich = enrich or _enricher(library)  # gigs() makes it once for every session
    out: list[dict] = []
    for e in entries:
        if not e.get("played") or _short(e):
            continue
        if out and track_id(out[-1]) and track_id(out[-1]) == track_id(e):
            a, b = _when(out[-1]), _when(e)
            if a is None or b is None or abs((b - a).total_seconds()) < REPEAT_WITHIN:
                continue
        out.append(e)
    return [enrich(e) for e in out]


def _times(p: list[dict]) -> tuple[_dt.datetime | None, _dt.datetime | None]:
    """When the gig started and ended. A track's end time is when it left the deck, which for
    the last ones is when Serato closed, maybe days later, so no track counts past LAST_TRACK."""
    starts = [w for e in p if (w := _when(e))]
    if not starts:
        return None, None
    ends = [min(_end(e), w + LAST_TRACK) if _end(e) and _end(e) > w else w for e in p if (w := _when(e))]
    return min(starts), max(ends)


def _split(p: list[dict]) -> list[list[dict]]:
    """One Serato run left open for days holds several gigs: split where nothing played for GAP."""
    parts: list[list[dict]] = [[]]
    last = None
    for e in p:
        w = _when(e)
        if w and last and w - last > GAP and parts[-1]:
            parts.append([])
        parts[-1].append(e)
        last = w or last
    return parts


def _bpms(p: list[dict]) -> list[float | None]:
    """Each track's BPM, with half-time readings (a 128 house track that Serato read as 64)
    doubled, so they don't drag the range and the tempo line down."""
    raw = [to_bpm(e.get("bpm")) for e in p]
    known = sorted(b for b in raw if b)
    if not known:
        return raw
    median = known[len(known) // 2]
    return [b * 2 if b and b < 0.6 * median else b for b in raw]


def day_label(t: _dt.datetime | None) -> str:
    return f"{t:%a} {t.day} {t:%b %Y}" if t else "Unknown date"


def default_name(t: _dt.datetime | None) -> str:
    """'Saturday night' for a gig that started at 22:00 on a Saturday. A gig that starts after
    midnight still counts as the night before."""
    if not t:
        return "Gig"
    if t.hour < 5:
        return f"{(t - _dt.timedelta(days=1)):%A} night"
    part = "morning" if t.hour < 12 else "afternoon" if t.hour < 17 else "evening" if t.hour < 21 else "night"
    return f"{t:%A} {part}"


def mix(a: dict, b: dict) -> str:
    """How one track went into the next: smooth (same or a neighbouring key, close tempo),
    key change, tempo jump, or unknown when Serato has no key or BPM for one of them."""
    bs = bpm_score(a.get("bpm"), b.get("bpm"), TEMPO_PCT)
    ks = key_score(a.get("key"), b.get("key"))
    if bs == 0.0:
        return "tempo"
    if ks is not None and ks < 0.85:
        return "key"
    if ks is None or bs is None:
        return "unknown"
    return "smooth"


def _track(e: dict, start: _dt.datetime | None) -> dict[str, Any]:
    w = _when(e)
    return {
        "title": e.get("title") or str(e.get("path", "")).replace("\\", "/").rsplit("/", 1)[-1],
        "artist": e.get("artist") or "",
        "bpm": round(b, 2) if (b := to_bpm(e.get("bpm"))) else None,
        "key": e.get("key") or None,
        "camelot": camelot_str(e.get("key")),
        "energy": energy_of(e),
        "genre": e.get("genre") or "",
        "stream": e.get("stream"),
        "path": e.get("path") if e.get("stream") else None,
        "time": f"{w:%H:%M}" if w else None,
        "at": round((w - start).total_seconds() / 60, 1) if w and start else None,
    }


def summary(gid: str, p: list[dict], names: dict[str, str]) -> dict[str, Any]:
    """One line of the gig history."""
    start, end = _times(p)
    bpms = [b for b in _bpms(p) if b]
    return {
        "id": gid,
        "name": names.get(gid) or default_name(start),
        "named": gid in names,
        "date": day_label(start),
        "start": f"{start:%H:%M}" if start else None,
        "end": f"{end:%H:%M}" if end else None,
        "minutes": round((end - start).total_seconds() / 60) if start and end else 0,
        "tracks": len(p),
        "bpm_low": round(min(bpms)) if bpms else None,
        "bpm_high": round(max(bpms)) if bpms else None,
        "iso": start.isoformat() if start else "",
    }


def build(gid: str, p: list[dict], names: dict[str, str]) -> dict[str, Any]:
    """The full recap of one gig."""
    out = summary(gid, p, names)
    start, _ = _times(p)
    tracks = [_track(e, start) for e in p]
    for t, b in zip(tracks, _bpms(p)):
        t["tempo"] = round(b, 2) if b else None  # for the range and the line; "bpm" stays as Serato has it
    mixes = [mix(a, b) for a, b in zip(p, p[1:])]
    counts = {k: mixes.count(k) for k in ("smooth", "key", "tempo", "unknown")}
    bpms = [t["tempo"] for t in tracks if t["tempo"]]
    out.update({
        "tracks_list": tracks,
        "bpm_avg": round(sum(bpms) / len(bpms)) if bpms else None,
        "curve": [{"at": t["at"], "bpm": t["tempo"]} for t in tracks if t["tempo"] and t["at"] is not None],
        "mixes": counts,
        "mix_total": len(mixes),
        "streamed": sum(1 for t in tracks if t["stream"]),
    })
    return out


# ---------------------------------------------------------------- saved names and offers


class Recaps:
    """Gig names and which recaps the panel has already offered."""

    def __init__(self, folder: Path = RECAPS_DIR, serato_running: Callable[[], bool | None] | None = None):
        self.folder = Path(folder)
        self.serato_running = serato_running or serato_is_running
        self.saw_serato = False  # Serato was open at some point while Segue was

    def _file(self) -> Path:
        return self.folder / "gigs.json"

    def _read(self) -> dict:
        try:
            data = json.loads(self._file().read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = self._file().with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self._file())

    def names(self) -> dict[str, str]:
        n = self._read().get("names")
        return {str(k): str(v) for k, v in n.items()} if isinstance(n, dict) else {}

    def rename(self, gid: str, name: str) -> None:
        data = self._read()
        names = data.get("names") if isinstance(data.get("names"), dict) else {}
        name = " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", str(name or "")).split())[:80]  # no control characters
        if name:
            names[gid_safe(gid)] = name
        else:
            names.pop(gid_safe(gid), None)  # back to "Saturday night"
        data["names"] = names
        self._write(data)

    def seen(self) -> set[str]:
        s = self._read().get("seen")
        return {str(x) for x in s} if isinstance(s, list) else set()

    def mark_seen(self, gid: str) -> None:
        data = self._read()
        seen = [x for x in data.get("seen", []) if isinstance(x, str)] if isinstance(data.get("seen"), list) else []
        if gid_safe(gid) not in seen:
            seen.append(gid_safe(gid))
        data["seen"] = seen[-200:]
        self._write(data)

    def pending(self, gigs: list[tuple[str, list[dict]]], now: _dt.datetime | None = None) -> str | None:
        """The gig whose recap to offer: the latest one, once Serato has closed after it."""
        running = self.serato_running()
        if running is None:
            return None  # can't tell (not Windows)
        if running:
            self.saw_serato = True
            return None
        if not self.saw_serato or not gigs:
            return None
        gid, p = gigs[-1]
        _, end = _times(p)
        now = now or _dt.datetime.now()
        if not end or now - end > POP_WITHIN or gid in self.seen():
            return None
        return gid


def gid_safe(gid: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "", str(gid))[:60]


def serato_is_running() -> bool | None:
    """Whether Serato's window is open; None where Segue can't tell."""
    if platform.system() != "Windows":
        return None
    try:  # by its program, like the watcher: a browser tab titled "Serato DJ Pro" isn't Serato
        from .follow_serato import serato_running

        return serato_running()
    except Exception:
        return None


# ---------------------------------------------------------------- the panel's calls


def gigs(session_files: list[tuple[Path, list[dict]]], library: list[dict]) -> list[tuple[str, list[dict]]]:
    """Every gig, oldest first: (id, plays)."""
    out = []
    enrich = _enricher(library)  # indexing a big library per session took seconds for each
    for f, entries in session_files:
        for n, p in enumerate(_split(plays(entries, library, enrich)), 1):
            start, end = _times(p)
            if len(p) >= MIN_TRACKS and start and end and end - start >= MIN_SPAN:
                out.append((gig_id(f) + (f"-{n}" if n > 1 else ""), p))
    return out


def history(all_gigs: list[tuple[str, list[dict]]], names: dict[str, str]) -> list[dict[str, Any]]:
    return [summary(gid, p, names) for gid, p in reversed(all_gigs)]


def as_set(recap: dict[str, Any]) -> dict[str, Any]:
    """The gig as a set for the Sets tab, to play again or rework on the set builder."""
    keep = ("title", "artist", "bpm", "key", "camelot", "energy", "genre", "stream", "path")
    return {
        "segue_set": sets.FORMAT,
        "id": "gig-" + recap["id"],
        "name": recap["name"] if recap.get("named") else f"{recap['name']}, {recap['date']}",
        "updated": sets.now_iso(),
        "tracks": [{k: t[k] for k in keep if t.get(k) not in (None, "")} for t in recap["tracks_list"]],
    }


def _file_name(recap: dict[str, Any]) -> str:
    # The start time too: two gigs on one day would otherwise save over each other's card.
    raw = f"Segue {recap['name']} {recap['date']} {str(recap.get('start') or '').replace(':', '')}"
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", raw).strip(" .")[:100] + ".png"


def save_card(recap: dict[str, Any], data_url: str, folder: Path | None = None) -> Path:
    """Save the share card the panel drew (a PNG data URL) to Downloads."""
    head, _, b64 = str(data_url).partition(",")
    if head != "data:image/png;base64" or len(b64) > MAX_CARD * 4 // 3 + 4:
        raise ValueError("That isn't a share card.")
    try:
        png = base64.b64decode(b64, validate=True)
    except ValueError:
        raise ValueError("That isn't a share card.") from None
    if not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("That isn't a share card.")
    folder = folder or sets.downloads_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / _file_name(recap)
    path.write_bytes(png)
    return path
