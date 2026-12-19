"""Readers for Serato DJ Pro 2.x/3.x binary files.

Serato stores its library ("database V2") and play history ("History/Sessions/*.session")
as nested tag-length-value records: a 4-byte ASCII tag, a 4-byte big-endian length,
then the value. The first letter of a tag tells its type: 'o'/'r' nested records,
't'/'p' UTF-16-BE text, 'u' unsigned int, 's' short, 'b' bool.

Session entries ('oent') hold an 'adat' block of numbered fields instead of named tags.
Field numbers follow the reverse engineering in whats-now-playing (MIT).
"""

from __future__ import annotations

import datetime as _dt
import struct
from pathlib import Path
from typing import Any, Iterator


def _text(b: bytes) -> str:
    return b.decode("utf-16-be", errors="replace").rstrip("\x00")


def _uint(b: bytes) -> int:
    if len(b) == 4:
        return struct.unpack(">I", b)[0]
    if len(b) == 8:
        return struct.unpack(">Q", b)[0]
    return int.from_bytes(b, "big") if b else 0


def iter_records(data: bytes) -> Iterator[tuple[str, bytes]]:
    i = 0
    while i + 8 <= len(data):
        tag = data[i : i + 4].decode("ascii", errors="replace")
        length = struct.unpack(">I", data[i + 4 : i + 8])[0]
        yield tag, data[i + 8 : i + 8 + length]
        i += 8 + length


# ---------------------------------------------------------------- database V2

_DB_TEXT_FIELDS = {
    "pfil": "path",
    "tsng": "title",
    "tart": "artist",
    "talb": "album",
    "tgen": "genre",
    "tbpm": "bpm",
    "tkey": "key",
    "tcom": "comment",  # Serato labels this tag inconsistently; comment is the usual content
    "tcmt": "comment",
    "tgrp": "grouping",
    "tlbl": "label",
    "trmx": "remixer",
}


def read_database_v2(path: str | Path) -> list[dict[str, Any]]:
    """Parse a Serato 'database V2' file into a list of track dicts."""
    data = Path(path).read_bytes()
    tracks: list[dict[str, Any]] = []
    for tag, value in iter_records(data):
        if tag != "otrk":
            continue
        track: dict[str, Any] = {}
        for ftag, fval in iter_records(value):
            name = _DB_TEXT_FIELDS.get(ftag)
            if name and (ftag[0] in "tp"):
                track.setdefault(name, _text(fval))
            elif ftag == "bmis":
                track["missing"] = bool(fval and fval[0])
        if track.get("path"):
            tracks.append(track)
    return tracks


# ---------------------------------------------------------------- sessions

_ADAT_FIELDS: dict[int, tuple[str, str]] = {
    2: ("path", "t"),
    4: ("filename", "t"),
    6: ("title", "t"),
    7: ("artist", "t"),
    8: ("album", "t"),
    9: ("genre", "t"),
    15: ("bpm", "u"),
    17: ("comment", "t"),
    19: ("grouping", "t"),
    28: ("start_time", "ts"),
    29: ("end_time", "ts"),
    31: ("deck", "u"),
    50: ("played", "b"),
    51: ("key", "t"),
}


def _timestamp(secs: int) -> _dt.datetime | None:
    """A Serato time, or None when it's unset (0, e.g. the track still playing) or garbled.
    Windows can't turn times near 1970 into local time west of UTC and raises instead."""
    if not secs:
        return None
    try:
        return _dt.datetime.fromtimestamp(secs)
    except (OverflowError, OSError, ValueError):
        return None


def _decode_adat(data: bytes) -> dict[str, Any]:
    out: dict[str, Any] = {}
    i = 0
    while i + 8 <= len(data):
        field = struct.unpack(">I", data[i : i + 4])[0]
        length = struct.unpack(">I", data[i + 4 : i + 8])[0]
        raw = data[i + 8 : i + 8 + length]
        i += 8 + length
        spec = _ADAT_FIELDS.get(field)
        if not spec:
            continue
        name, kind = spec
        if kind == "t":
            out[name] = _text(raw)
        elif kind == "u":
            out[name] = _uint(raw)
        elif kind == "b":
            out[name] = bool(raw and raw[0])
        elif kind == "ts":
            out[name] = _timestamp(_uint(raw))
    if not out.get("path") and out.get("filename"):
        out["path"] = out["filename"]
    return out


def read_session(path: str | Path) -> list[dict[str, Any]]:
    """Parse a Serato .session file into history entries, oldest first."""
    data = Path(path).read_bytes()
    entries = []
    for tag, value in iter_records(data):
        if tag != "oent":
            continue
        for sub, subval in iter_records(value):
            if sub == "adat":
                entries.append(_decode_adat(subval))
    entries.sort(key=lambda e: e.get("start_time") or _dt.datetime.min)
    return entries
