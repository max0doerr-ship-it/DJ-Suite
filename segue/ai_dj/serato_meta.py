"""What Serato saved about a SoundCloud track: its waveform, beatgrid and cue points.

Serato DJ Pro keeps these per stream in `_Serato_/Metadata/SoundCloud/<track id>.*`, the same
id it logs in history as `_<track id>.scd`:
- `<id>.xml`: length, BPM, key, beatgrid markers (seconds) and cue points (milliseconds).
- `<id>.ovb`: the overview waveform Serato draws above the decks. Two header bytes, then 240
  columns of 16 brightness values (1 = empty); a column's total is how loud that slice is.
- `<id>.jpg`: the track's artwork.
Only tracks loaded in Serato have them. Everything is read-only. The library (serato.py) uses
read_tags for BPM and key; the set builder uses track_meta, lengths and covers from here too.
"""
from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

_ID = re.compile(r"^\d{1,20}$")
_SC_PATH = re.compile(r"(\d{3,20})(?:\.(?:scd|sc))?$", re.I)
_TAG = {k: re.compile(rf"<{k}>([^<]*)</{k}>".encode()) for k in ("Length", "PlayCount")}
_COLUMNS, _ROWS = 240, 16


def _num(text: str | None) -> float | None:
    try:
        return float(text) if text not in (None, "") else None
    except ValueError:
        return None


def _length(text: str | None) -> float | None:
    m = re.fullmatch(r"(?:(\d+):)?(\d+):(\d+(?:\.\d+)?)", (text or "").strip())
    if not m:
        return None
    h, mins, s = m.groups()
    return int(h or 0) * 3600 + int(mins) * 60 + float(s)


def overview(data: bytes) -> list[float] | None:
    """Loudness of each of the 240 slices of the track, 0..1."""
    body = data[2:]
    if len(body) != _COLUMNS * _ROWS:
        return None
    sums = [sum(max(b - 1, 0) for b in body[i:i + _ROWS]) for i in range(0, len(body), _ROWS)]
    top = max(sums) or 1
    return [round(s / top, 3) for s in sums]


_TAGS = (("Name", "title"), ("Artist", "artist"), ("Genre", "genre"), ("BPM", "bpm"),
         ("Key", "key"), ("Comments", "comment"), ("Grouping", "grouping"))
_TAG_TEXT = {k: re.compile(rf"<{k}>([^<&]*)</{k}>".encode()) for k, _ in _TAGS}


def _plain_tags(raw: bytes) -> dict[str, str] | None:
    """The fields straight from the text, or None when that isn't safe: a value with an escaped
    character, a missing field, or a file that isn't UTF-8."""
    if raw.startswith(b"<?xml"):
        declared = raw[:raw.find(b"?>")].lower()
        if b"encoding" in declared and b"utf-8" not in declared:
            return None
    # The flat fields come first; beatgrid markers further down have a BPM of their own.
    cut = [i for i in (raw.find(b"<AlbumArt"), raw.find(b"<BeatGrid"), raw.find(b"<Markers")) if i >= 0]
    head = raw[:min(cut)] if cut else raw
    out = {}
    for tag, name in _TAGS:
        m = _TAG_TEXT[tag].search(head)
        if not m:
            return None
        try:  # line breaks as an XML reader gives them
            out[name] = m.group(1).replace(b"\r\n", b"\n").replace(b"\r", b"\n").decode("utf-8")
        except UnicodeDecodeError:
            return None
    return out


def read_tags(path: Path) -> dict[str, Any]:
    """The track details in an `<id>.xml`: title, artist, genre, comment, grouping, and the BPM
    and key Serato found when the track was loaded, which the history often leaves at 0.

    Segue reads all of them at start, often over a thousand, so plain values are picked out
    directly; a file with anything fancier (an escaped '&', say) goes through the XML reader."""
    raw = path.read_bytes()
    found = _plain_tags(raw)
    if found is None:
        root = ET.fromstring(raw)
        found = {name: root.findtext(tag) or "" for tag, name in _TAGS}
    out: dict[str, Any] = {}
    for _, name in _TAGS:
        v = found[name].strip()
        if v and not (name == "bpm" and not (_num(v) or 0) > 0):
            out[name] = v
    return out


def track_meta(serato_dir: Path | None, sc_id: str) -> dict[str, Any] | None:
    """Waveform, beatgrid and cues for a SoundCloud track id, or None if Serato has nothing."""
    if not serato_dir or not _ID.match(sc_id or ""):
        return None
    folder = Path(serato_dir) / "Metadata" / "SoundCloud"
    try:
        root = ET.fromstring((folder / f"{sc_id}.xml").read_bytes())
    except (OSError, ET.ParseError):
        return None
    grid = [{"pos": p, "bpm": b} for m in root.iter("BeatGridMarker")
            if (p := _num(m.findtext("Position"))) is not None and (b := _num(m.findtext("BPM")))]
    cues = []
    for m in root.iter("Marker"):
        ms = _num(m.findtext("Position"))
        if m.get("type") != "1" or ms is None or ms < 0:
            continue
        color = int(_num(m.findtext("Color")) or 0)
        cues.append({"index": int(m.get("index") or 0), "pos": ms / 1000, "color": f"#{color & 0xFFFFFF:06x}",
                     "label": m.findtext("Label") or ""})
    try:
        wave = overview((folder / f"{sc_id}.ovb").read_bytes())
    except OSError:
        wave = None
    out = {"id": sc_id, "length": _length(root.findtext("Length")), "bpm": _num(root.findtext("BPM")),
           "grid": grid, "cues": cues, "wave": wave}
    return out if out["length"] and (wave or grid or cues) else None


def sc_id(track: dict) -> str | None:
    """The SoundCloud track id of a stream Serato logged as '_<id>.scd'."""
    if track.get("stream") != "SoundCloud":
        return None
    m = _SC_PATH.search(str(track.get("path") or ""))
    return m.group(1) if m else None


def art_file(serato_dir: Path | None, sc_id: str) -> Path | None:
    if not serato_dir or not _ID.match(sc_id or ""):
        return None
    p = Path(serato_dir) / "Metadata" / "SoundCloud" / f"{sc_id}.jpg"
    return p if p.is_file() else None


_cache: dict[str, tuple[float, dict]] = {}


def summaries(serato_dir: Path | None) -> dict[str, dict[str, Any]]:
    """Length (seconds), Serato's play count and whether there's artwork, for every SoundCloud
    track Serato has metadata for, by track id. Files are only re-read when they change."""
    folder = Path(serato_dir) / "Metadata" / "SoundCloud" if serato_dir else None
    out: dict[str, dict[str, Any]] = {}
    try:
        entries = list(os.scandir(folder)) if folder else []
    except OSError:
        return out
    arts = {e.name[:-4] for e in entries if e.name.endswith(".jpg")}
    for e in entries:
        if not e.name.endswith(".xml") or not _ID.match(e.name[:-4]):
            continue
        try:
            mtime = e.stat().st_mtime
            hit = _cache.get(e.path)
            if not hit or hit[0] != mtime:
                raw = Path(e.path).read_bytes()
                vals = {k: (m.group(1).decode("utf-8", "replace") if (m := r.search(raw)) else None) for k, r in _TAG.items()}
                hit = (mtime, {"length": _length(vals["Length"]), "plays": int(_num(vals["PlayCount"]) or 0)})
                _cache[e.path] = hit
        except OSError:
            continue
        sid = e.name[:-4]
        out[sid] = {**hit[1], "art": sid in arts}
    return out
