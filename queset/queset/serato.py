"""Reading and writing Serato DJ's hotcues (the `Serato Markers2` tag) in MP3, WAV, AIFF, FLAC and M4A files.

Format notes (from Mixxx's reverse engineering, src/track/serato/markers2.cpp, and the serato-tools project):
  payload  = 01 01, then entries (NAME\\0, u32 big-endian length, data), then a 00 byte
  ID3      = (MP3, AIFF, WAV) GEOB "Serato Markers2": 01 01 + base64(payload) in 72-char lines, null-padded to >= 470 bytes
  MP4/FLAC = base64 of ("application/octet-stream\\0\\0Serato Markers2\\0" + 01 01 + base64(payload), padded to >= 470)
  CUE      = 00, pad index, u32 position in ms, 00, RGB, 00 00, UTF-8 name, 00

Every other entry in the tag (loops, flips, track color, beatgrid lock) is kept as it was.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import struct
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from mutagen.aiff import AIFF
from mutagen.flac import FLAC
from mutagen.id3 import GEOB, ID3, ID3NoHeaderError
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, MP4FreeForm, AtomDataType
from mutagen.wave import WAVE

from .tempogrid import TempoGrid, from_serato_beatgrid

GEOB_V2 = "Serato Markers2"
GEOB_V1 = "Serato Markers_"
MP4_V2 = "----:com.serato.dj:markersv2"
MP4_V1 = "----:com.serato.dj:markers"
FLAC_V2 = "SERATO_MARKERS_V2"
FLAC_V1 = "SERATO_MARKERS"
ENVELOPE_PREFIX = b"application/octet-stream\x00\x00Serato Markers2\x00"
MIN_SIZE = 470

ID3_EXT = (".mp3", ".aiff", ".aif", ".wav")
MP4_EXT = (".m4a", ".mp4", ".alac")
FLAC_EXT = (".flac",)


@dataclass
class Entry:
    name: str
    data: bytes


@dataclass
class Cue:
    pad: int            # 0..7
    position_ms: int
    color: str          # hex RGB
    name: str


# --------------------------------------------------------------------------------------------------------------------
# payload encoding
# --------------------------------------------------------------------------------------------------------------------

def _b64_lines(data: bytes, chop: bool) -> bytes:
    """Base64 without '=' padding, a newline every 72 characters. With `chop`, Serato's dropped last character."""
    enc = base64.b64encode(data).rstrip(b"=")
    if chop and len(data) % 3:
        enc = enc[:-1]
    return b"\n".join(enc[i:i + 72] for i in range(0, len(enc), 72))


def _b64_decode_loose(text: bytes) -> bytes:
    text = text.split(b"\x00", 1)[0].replace(b"\n", b"").replace(b"\r", b"").strip()
    if len(text) % 4 == 1:
        text = text[:-1]
    return base64.b64decode(text + b"=" * (-len(text) % 4))


def parse_payload(payload: bytes) -> list[Entry]:
    if payload[:2] != b"\x01\x01":
        raise ValueError("unknown Serato Markers2 version")
    entries, i = [], 2
    while i < len(payload):
        end = payload.index(b"\x00", i)
        name = payload[i:end].decode("utf-8", "replace")
        i = end + 1
        if not name:
            break
        (length,) = struct.unpack(">I", payload[i:i + 4])
        i += 4
        entries.append(Entry(name, payload[i:i + length]))
        i += length
    return entries


def build_payload(entries: list[Entry]) -> bytes:
    out = [b"\x01\x01"]
    for e in entries:
        out.append(e.name.encode() + b"\x00" + struct.pack(">I", len(e.data)) + e.data)
    out.append(b"\x00")
    return b"".join(out)


def cue_entry(cue: Cue) -> Entry:
    if not 0 <= cue.pad <= 7:
        raise ValueError("Serato has 8 hotcue pads (0-7)")
    rgb = bytes.fromhex(cue.color)
    pos = max(0, min(int(round(cue.position_ms)), 0xFFFFFFFF))
    data = struct.pack(">cBIc3s2s", b"\x00", cue.pad, pos, b"\x00", rgb, b"\x00\x00")
    return Entry("CUE", data + cue.name.encode("utf-8") + b"\x00")


@dataclass
class Loop:
    index: int          # saved-loop slot, 0-7
    start_ms: int
    end_ms: int
    name: str
    color: str = "27AAE1"   # Serato's loop blue
    locked: bool = False


QUESET_LOOP_NAMES = ("Intro loop", "Outro loop")


def loop_entry(loop: Loop) -> Entry:
    if not 0 <= loop.index <= 7:
        raise ValueError("Serato has 8 saved-loop slots (0-7)")
    start = max(0, min(int(round(loop.start_ms)), 0xFFFFFFFF))
    end = max(start + 1, min(int(round(loop.end_ms)), 0xFFFFFFFF))
    data = (struct.pack(">BBII", 0, loop.index, start, end) + b"\xff\xff\xff\xff" + b"\x00"
            + bytes.fromhex(loop.color) + b"\x00" + bytes([1 if loop.locked else 0]))
    return Entry("LOOP", data + loop.name.encode("utf-8") + b"\x00")


def parse_loop(entry: Entry) -> Loop:
    _, index, start, end = struct.unpack(">BBII", entry.data[:10])
    color = entry.data[15:18].hex().upper()
    locked = bool(entry.data[19]) if len(entry.data) > 19 else False
    name = entry.data[20:].split(b"\x00", 1)[0].decode("utf-8", "replace")
    return Loop(index, start, end, name, color, locked)


def merge_loops(existing: list[Entry], loops: list[Loop]) -> list[Entry]:
    """The file's loops with QueSet's new ones: loops QueSet wrote before (by name) are replaced, the DJ's own loops
    stay where they are, and QueSet's go in the free slots."""
    names = set(QUESET_LOOP_NAMES) | {lp.name for lp in loops}
    kept = []
    for e in existing:
        try:
            if parse_loop(e).name in names:
                continue
        except (struct.error, IndexError):
            pass
        kept.append(e)
    used = set()
    for e in kept:
        try:
            used.add(parse_loop(e).index)
        except (struct.error, IndexError):
            pass
    free = [i for i in range(8) if i not in used]
    new = []
    for lp, slot in zip(loops, free):
        new.append(Loop(slot, lp.start_ms, lp.end_ms, lp.name, lp.color, lp.locked))
    entries = kept + [loop_entry(lp) for lp in new]

    def slot(e):
        try:
            return parse_loop(e).index
        except (struct.error, IndexError):
            return 99
    return sorted(entries, key=slot)


def read_loops(path: str | Path) -> list[Loop]:
    out = []
    for e in read_entries(path):
        if e.name == "LOOP":
            try:
                out.append(parse_loop(e))
            except (struct.error, IndexError):
                pass        # a damaged loop entry: skip it, keep the rest
    return out


def parse_cue(entry: Entry) -> Cue:
    _, pad, pos, _, rgb, _ = struct.unpack(">cBIc3s2s", entry.data[:12])
    name = entry.data[12:].split(b"\x00", 1)[0].decode("utf-8", "replace")
    return Cue(pad, pos, rgb.hex().upper(), name)


def encode_id3(payload: bytes, old_size: int = 0) -> bytes:
    content = b"\x01\x01" + _b64_lines(payload, chop=True)
    size = max(MIN_SIZE, old_size)
    if len(content) + 2 > size:
        size = MIN_SIZE + -(-(len(content) + 2 - MIN_SIZE) // 512) * 512
    return content.ljust(size, b"\x00")


def decode_id3(data: bytes) -> bytes:
    if data[:2] != b"\x01\x01":
        raise ValueError("unknown Serato Markers2 tag version")
    return _b64_decode_loose(data[2:])


def encode_envelope(payload: bytes, flac: bool = False, last_flac_char: bytes = b"A") -> str:
    outer = ENVELOPE_PREFIX + b"\x01\x01" + _b64_lines(payload, chop=True)
    outer = outer.ljust(max(MIN_SIZE, len(outer) + 1), b"\x00")
    text = _b64_lines(outer, chop=False)
    if flac:
        text = text[:-1] + last_flac_char
    return text.decode("ascii")


def decode_envelope(text: str | bytes) -> bytes:
    if isinstance(text, str):
        text = text.encode("ascii", "ignore")
    outer = _b64_decode_loose(text) if b"\x00" not in text else _b64_decode_loose(text)
    if not outer.startswith(ENVELOPE_PREFIX):
        raise ValueError("not a Serato Markers2 envelope")
    inner = outer[len(ENVELOPE_PREFIX):]
    if inner[:2] != b"\x01\x01":
        raise ValueError("unknown Serato Markers2 tag version")
    return _b64_decode_loose(inner[2:])


# --------------------------------------------------------------------------------------------------------------------
# files
# --------------------------------------------------------------------------------------------------------------------

def _kind(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in ID3_EXT:
        return "id3"
    if ext in MP4_EXT:
        return "mp4"
    if ext in FLAC_EXT:
        return "flac"
    raise ValueError(f"unsupported file type: {ext}")


def _open(path: Path, copy: Path | None = None):
    """The tags of `path`, or of `copy`, a copy of it under another name."""
    kind, ext = _kind(path), path.suffix.lower()
    path = copy or path
    if kind == "id3":
        # WAV: Serato keeps an ID3 tag in a lowercase "id3 " RIFF chunk, which is what mutagen writes
        cls = AIFF if ext in (".aiff", ".aif") else WAVE if ext == ".wav" else MP3
        f = cls(str(path))
        if f.tags is None:
            f.add_tags()
        elif f.tags.version[1] == 3:
            f = cls(str(path), translate=False)     # the frames as they are, not turned into their v2.4 versions
        return kind, f
    if kind == "mp4":
        f = MP4(str(path))
        if f.tags is None:
            f.add_tags()
        return kind, f
    f = FLAC(str(path))
    if f.tags is None:
        f.add_tags()
    return kind, f


def _save(kind, f) -> None:
    """Saves the tags. An ID3 tag keeps its version: mutagen would turn every ID3v2.3 tag (what most music
    software writes) into v2.4, which older players, car stereos and Windows 7's Explorer can't read. Its other
    frames stay as they were (the year is TYER in v2.3, TDRC in v2.4; several artists stay several)."""
    if kind == "id3" and getattr(f.tags, "version", (2, 4, 0))[1] == 3:
        f.save(v2_version=3, v23_sep=None)
    else:
        f.save()


def _change(path: Path, change, before_swap=None) -> None:
    """Changes a track's tags with `change(kind, f)`, which returns the frame that must be in the file afterwards (or
    None). The change is made in a copy, and only a finished, checked copy takes the track's place: an unplugged USB
    stick, a full drive or a crash halfway through leaves the track as it was. (New tags often move all the audio in
    the file, so a save cut short there ruined the track.)"""
    real = Path(os.path.realpath(path))
    before = os.stat(real)
    with open(real, "r+b"):             # read-only or locked: say so before doing anything
        pass
    _remove_leftovers(real.parent)
    copy = None
    try:
        fd, copy = tempfile.mkstemp(prefix="queset-", suffix=".tmp", dir=real.parent)
        os.close(fd)
        shutil.copy2(real, copy)
        kind, f = _open(path, Path(copy))
        must_have = change(kind, f)
        _save(kind, f)
        if must_have and must_have not in _raw_frames(*_open(path, Path(copy))).values():
            raise ValueError("cues can't be saved in this file, its header is damaged. Convert it to a new file")
        with open(copy, "r+b") as fh:
            os.fsync(fh.fileno())       # really on the drive before it replaces the track
        now = os.stat(real)
        if (now.st_size, now.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
            raise RuntimeError("another program changed the file just now: write it again")
        if before_swap:
            before_swap()
        try:
            os.replace(copy, real)
        except PermissionError:
            # open in another program (Serato, with the track on a deck) that lets it be changed, not replaced
            kind, f = _open(path)
            change(kind, f)
            _save(kind, f)
    finally:
        if copy and os.path.exists(copy):
            os.unlink(copy)


_looked_in: set[Path] = set()


def _remove_leftovers(folder: Path) -> None:
    """Copies left behind when QueSet was stopped in the middle of a write (looked for once in each folder)."""
    if folder in _looked_in:
        return
    _looked_in.add(folder)
    for old in folder.glob("queset-*.tmp"):
        try:
            if old.stat().st_mtime < time.time() - 3600 and old.stat().st_ctime < time.time() - 3600:
                old.unlink()
        except OSError:
            pass


def _raw_frames(kind, f) -> dict[str, str]:
    """The Serato marker frames as they are now, base64 text, for backup and undo."""
    out = {}
    if kind == "id3":
        for key in (GEOB_V2, GEOB_V1):
            frame = f.tags.get(f"GEOB:{key}")
            if frame is not None:
                out[key] = base64.b64encode(frame.data).decode()
    elif kind == "mp4":
        for key in (MP4_V2, MP4_V1):
            if key in f.tags:
                out[key] = base64.b64encode(bytes(f.tags[key][0])).decode()
    else:
        for key in (FLAC_V2, FLAC_V1):
            if key in f.tags:
                out[key] = base64.b64encode(f.tags[key][0].encode()).decode()
    return out


def read_entries(path: str | Path) -> list[Entry]:
    path = Path(path)
    kind, f = _open(path)
    try:
        if kind == "id3":
            frame = f.tags.get(f"GEOB:{GEOB_V2}")
            return parse_payload(decode_id3(frame.data)) if frame else []
        if kind == "mp4":
            return parse_payload(decode_envelope(bytes(f.tags[MP4_V2][0]))) if MP4_V2 in f.tags else []
        return parse_payload(decode_envelope(f.tags[FLAC_V2][0])) if FLAC_V2 in f.tags else []
    except (ValueError, struct.error, IndexError):
        return []


GEOB_GRID = "Serato BeatGrid"
MP4_GRID = "----:com.serato.dj:beatgrid"
FLAC_GRID = "SERATO_BEATGRID"
GRID_PREFIX = b"application/octet-stream\x00\x00Serato BeatGrid\x00"
# Serato DJ Pro 5 keeps its grid here. It no longer makes the BeatGrid tag, and leaves an old one as it was.
GEOB_TEMPO = "Serato Tempo Map"
MP4_TEMPO = "----:com.serato.dj:tempomap"
FLAC_TEMPO = "SERATO_TEMPOMAP"
TEMPO_PREFIX = b"application/octet-stream\x00\x00Serato Tempo Map\x00"


def _parse_grid(data: bytes) -> list[tuple[float, float | int]]:
    """Markers as (position s, beats to next marker) and a last (position s, bpm)."""
    if data[:2] != b"\x01\x00":
        raise ValueError("unknown Serato BeatGrid version")
    (n,) = struct.unpack(">I", data[2:6])
    out, i = [], 6
    for k in range(n):
        pos = struct.unpack(">f", data[i:i + 4])[0]
        if k == n - 1:
            out.append((pos, struct.unpack(">f", data[i + 4:i + 8])[0]))
        else:
            out.append((pos, struct.unpack(">I", data[i + 4:i + 8])[0]))
        i += 8
    return out


def _grid_data(path: Path) -> tuple[bytes | None, bytes | None]:
    """The data of Serato's Tempo Map tag (Serato 5) and of its BeatGrid tag (older)."""
    kind, f = _open(path)
    if f.tags is None:
        return None, None
    if kind == "id3":
        frames = [f.tags.get(f"GEOB:{name}") for name in (GEOB_TEMPO, GEOB_GRID)]
        return tuple(frame.data if frame else None for frame in frames)
    keys = (MP4_TEMPO, MP4_GRID) if kind == "mp4" else (FLAC_TEMPO, FLAC_GRID)
    out = []
    for key, prefix in zip(keys, (TEMPO_PREFIX, GRID_PREFIX)):
        raw = f.tags.get(key)
        outer = b""
        if raw:
            outer = _b64_decode_loose(bytes(raw[0]) if kind == "mp4" else raw[0].encode("ascii", "ignore"))
        out.append(outer[len(prefix):] if outer.startswith(prefix) else None)
    return tuple(out)


def read_tempo_grid(path: str | Path) -> TempoGrid | None:
    """Serato's beat grid (in Serato time), with every tempo marker. None if the track has no grid; ValueError if
    it has one QueSet can't read."""
    from .soundcloud import parse_tempo_map
    try:
        tempo_map, beatgrid = _grid_data(Path(path))
    except Exception:
        return None
    error = None
    # the Tempo Map first: it is the grid Serato 5 shows, the other one can be years old
    for data, parse in ((tempo_map, lambda d: TempoGrid(tuple(parse_tempo_map(d)))),
                        (beatgrid, lambda d: from_serato_beatgrid(_parse_grid(d)))):
        if data:
            try:
                return parse(data)
            except (ValueError, struct.error) as exc:
                error = error or exc
    if error:
        raise ValueError(f"unreadable Serato beat grid: {error}") from None
    return None


def read_beatgrid(path: str | Path) -> tuple[float, float] | None:
    """Serato's beat grid as (beat period s, first marker s in Serato time), if the track has a steady one."""
    try:
        grid = read_tempo_grid(path)
    except ValueError:
        return None
    if grid is None or not grid.is_steady:
        return None
    bpm = grid.markers[-1][1]
    if not 40 <= bpm <= 300:
        return None
    return 60.0 / bpm, float(grid.anchor)


def read_cues(path: str | Path) -> list[Cue]:
    out = []
    for e in read_entries(path):
        if e.name == "CUE":
            try:
                out.append(parse_cue(e))
            except (struct.error, IndexError):
                pass        # a damaged cue entry (cut short): skip it, keep the rest
    return out


def write_cues(path: str | Path, cues: list[Cue], loops: list[Loop] | None = None,
               log: BackupLog | None = None) -> dict[str, str]:
    """Replaces every hotcue in the file with `cues`; keeps flips and the rest. With `loops`, QueSet's saved loops
    are replaced by these (the DJ's own loops stay); without, loops are left alone. Returns the old frames,
    which go into `log` before the file changes: a track whose old cues can't be kept for Undo isn't written."""
    path = Path(path)
    kind, f = _open(path)
    backup = _raw_frames(kind, f)
    try:
        existing = read_entries(path)
    except Exception:
        existing = []
    others = [e for e in existing if e.name != "CUE"]
    if not existing:
        # what Serato writes for a freshly analysed track
        others = [Entry("COLOR", b"\x00\xff\xff\xff"), Entry("BPMLOCK", b"\x00")]
    color = [e for e in others if e.name == "COLOR"]
    rest = [e for e in others if e.name != "COLOR"]
    # Serato's order: COLOR, CUEs, LOOPs, then the rest
    loop_entries = [e for e in rest if e.name == "LOOP"]
    if loops is not None:
        loop_entries = merge_loops(loop_entries, loops)
    tail = [e for e in rest if e.name != "LOOP"]
    entries = color + [cue_entry(c) for c in sorted(cues, key=lambda c: c.pad)] + loop_entries + tail
    payload = build_payload(entries)

    def change(kind, f) -> str:
        if kind == "id3":
            old = f.tags.get(f"GEOB:{GEOB_V2}")
            data = encode_id3(payload, len(old.data) if old else 0)
            f.tags.delall(f"GEOB:{GEOB_V2}")
            f.tags.add(GEOB(encoding=0, mime="application/octet-stream", desc=GEOB_V2, data=data))
            # a stale v1 tag can make Serato show the old cues
            f.tags.delall(f"GEOB:{GEOB_V1}")
        elif kind == "mp4":
            data = encode_envelope(payload).encode()
            f.tags[MP4_V2] = [MP4FreeForm(data, dataformat=AtomDataType.UTF8)]
            f.tags.pop(MP4_V1, None)
        else:
            last = b"A"
            if FLAC_V2 in f.tags and f.tags[FLAC_V2][0]:
                old = f.tags[FLAC_V2][0][-1:]
                # only a base64 character: a damaged tag must not make the track impossible to write
                if old.isascii() and (old.isalnum() or old in "+/"):
                    last = old.encode()
            f.tags[FLAC_V2] = encode_envelope(payload, flac=True, last_flac_char=last)
            data = f.tags[FLAC_V2][0].encode()
            if FLAC_V1 in f.tags:
                del f.tags[FLAC_V1]
        return base64.b64encode(data).decode()

    _change(path, change, lambda: log.add(path, backup) if log else None)
    return backup


def restore_frames(path: str | Path, frames: dict[str, str]) -> None:
    """Puts the Serato marker frames back exactly as `write_cues` found them."""
    def change(kind, f) -> None:
        if kind == "id3":
            for key in (GEOB_V2, GEOB_V1):
                f.tags.delall(f"GEOB:{key}")
                if key in frames:
                    f.tags.add(GEOB(encoding=0, mime="application/octet-stream", desc=key,
                                    data=base64.b64decode(frames[key])))
        elif kind == "mp4":
            for key in (MP4_V2, MP4_V1):
                f.tags.pop(key, None)
                if key in frames:
                    f.tags[key] = [MP4FreeForm(base64.b64decode(frames[key]), dataformat=AtomDataType.UTF8)]
        else:
            for key in (FLAC_V2, FLAC_V1):
                if key in f.tags:
                    del f.tags[key]
                if key in frames:
                    f.tags[key] = base64.b64decode(frames[key]).decode()

    _change(Path(path), change)


# --------------------------------------------------------------------------------------------------------------------
# backups (one JSON file per run, so a whole run can be undone)
# --------------------------------------------------------------------------------------------------------------------

class BackupLog:
    def __init__(self, folder: Path):
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("run-%Y%m%d-%H%M%S")
        # two runs in the same second must not share a file (the second would overwrite the first's backups)
        self.path, n = folder / f"{stamp}.json", 1
        while self.path.exists() or self.path.with_suffix(".undone").exists():
            n += 1
            self.path = folder / f"{stamp}_{n:02d}.json"   # sorts after {stamp}.json
        self.items: list[dict] = []

    def add(self, track: Path, frames: dict[str, str]) -> None:
        """Saved right away (a crash mid-run still leaves every track so far undoable). Each track is appended, so
        a run over a few thousand tracks doesn't rewrite the whole file every time."""
        item = {"path": str(track), "frames": frames}
        self.items.append(item)
        data = json.dumps(item, ensure_ascii=False).encode("utf-8")
        if len(self.items) == 1 or not self.path.exists():
            self.path.write_bytes(b"[\n" + b",\n".join(json.dumps(i, ensure_ascii=False).encode("utf-8")
                                                       for i in self.items) + b"\n]")
            return
        with open(self.path, "r+b") as fh:
            fh.seek(-2, os.SEEK_END)          # before the closing "\n]"
            fh.write(b",\n" + data + b"\n]")
            fh.flush()
            os.fsync(fh.fileno())             # on the drive before the track itself changes


def latest_backup(folder: Path) -> Path | None:
    runs = sorted(folder.glob("run-*.json")) if folder.exists() else []
    return runs[-1] if runs else None


def backup_has_soundcloud(backup_file: Path) -> bool:
    from .soundcloud import XML_BACKUP_KEY
    try:
        return any(XML_BACKUP_KEY in item["frames"] for item in read_backup(backup_file))
    except OSError:
        return False


def read_backup(backup_file: Path) -> list[dict]:
    """The tracks of a run and their old tags. Of a file cut short by a crash or a full drive, every whole line."""
    text = backup_file.read_text(encoding="utf-8", errors="replace")
    try:
        items = json.loads(text)
    except ValueError:
        items = []
        for line in text.splitlines():
            try:
                items.append(json.loads(line.rstrip(",")))
            except ValueError:
                pass
    return [i for i in items if isinstance(i, dict) and isinstance(i.get("path"), str)
            and isinstance(i.get("frames"), dict)] if isinstance(items, list) else []


def undo_backup(backup_file: Path) -> tuple[int, list[str]]:
    """Puts a run's old tags back. Tracks that couldn't be reached (a USB stick that isn't in) stay in the backup, so
    Undo can be clicked again; if none of them can be reached that time either, the run is closed."""
    items = read_backup(backup_file)
    if not items:
        backup_file.replace(backup_file.with_suffix(".undone"))     # out of the way of the older ones
        raise ValueError("it's damaged")
    errors, done, left = [], 0, []
    for item in reversed(items):        # a track written twice in the run gets its first tags back
        try:
            from .soundcloud import XML_BACKUP_KEY, restore_xml
            if XML_BACKUP_KEY in item["frames"]:
                restore_xml(item["path"], item["frames"])
            else:
                restore_frames(item["path"], item["frames"])
            done += 1
        except Exception as exc:  # keep going, report at the end
            errors.append(f"{item['path']}: {exc}")
            left.insert(0, {**item, "tried": True})
    if left and (done or not all(i.get("tried") for i in items)):
        tmp = backup_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(left, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, backup_file)
    else:
        backup_file.replace(backup_file.with_suffix(".undone"))
    return done, errors
