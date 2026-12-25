"""SoundCloud tracks streamed in Serato DJ Pro: find their sections and write hotcues for them.

A streamed track has no file to tag. Serato keeps what it knows about each one in
  %USERPROFILE%\\Music\\_Serato_\\Metadata\\SoundCloud\\<track id>.xml   BPM, key, beat grid (TempoMap), hotcues
  %USERPROFILE%\\Music\\_Serato_\\Metadata\\SoundCloud\\<track id>.ovb   overview waveform (240 columns x 16 bytes)
and the title, artist and length in %LOCALAPPDATA%\\Serato\\Library\\soundcloud.sqlite.

QueSet never touches the audio. It reads Serato's overview waveform and beat grid, finds where the energy changes
(drops, breakdowns, outro), puts each change on the nearest bar of Serato's grid, and writes the hotcues into the
track's .xml the way Serato does (<Markers><Marker type="1" index="N">...). Serato must be closed while QueSet
writes, or it saves its own copy over ours.
"""

from __future__ import annotations

import base64
import html
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .analysis import BARS_PER_PHRASE, BEATS_PER_BAR, MAX_BPM, MIN_BPM, Analysis, Section
from .tempogrid import TempoGrid

PREFIX = "streaming://soundcloud/"
OVERVIEW_COLUMNS = 240
XML_BACKUP_KEY = "__soundcloud_xml__"     # key in a BackupLog entry that holds a whole .xml


# --------------------------------------------------------------------------------------------------------------------
# where Serato keeps things
# --------------------------------------------------------------------------------------------------------------------

def metadata_dir() -> Path:
    return Path(os.path.expanduser("~")) / "Music" / "_Serato_" / "Metadata" / "SoundCloud"


def library_db() -> Path:
    if sys.platform == "darwin":      # the same two places Segue looks for Serato's library
        home = Path.home()
        places = [home / "Library" / "Application Support" / "Serato" / "Library", home / "Music" / "Serato" / "Library"]
        return next((p / "soundcloud.sqlite" for p in places if (p / "soundcloud.sqlite").is_file()),
                    places[0] / "soundcloud.sqlite")
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "Serato" / "Library" / "soundcloud.sqlite"


def is_soundcloud_path(path: str | Path) -> bool:
    p = Path(path)
    return p.suffix.lower() == ".xml" and p.parent.name.lower() == "soundcloud" and p.stem.isdigit()


@dataclass
class SCTrack:
    track_id: str
    title: str
    artist: str
    bpm: float | None
    length_ms: int | None
    xml: Path

    @property
    def display(self) -> str:
        if self.artist and self.artist.lower() not in self.title.lower():
            return f"{self.artist} - {self.title}"
        return self.title or self.track_id


def _read_db(db: Path) -> dict[str, dict]:
    """Track id -> title, artist, bpm, length. Reads a copy, so Serato can keep the database open."""
    if not db.exists():
        return {}
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "soundcloud.sqlite"
        shutil.copy2(db, copy)
        for ext in ("-wal", "-shm"):
            side = db.with_name(db.name + ext)
            if side.exists():
                shutil.copy2(side, copy.with_name(copy.name + ext))
        con = sqlite3.connect(str(copy))
        try:
            con.create_collation("serato_asset_string_comparator", lambda a, b: (a > b) - (a < b))
            rows = con.execute("SELECT portable_id, name, artist, bpm, length_ms FROM asset "
                               "WHERE portable_id LIKE ?", (PREFIX + "%",)).fetchall()
        finally:
            con.close()
    out = {}
    for pid, name, artist, bpm, length_ms in rows:
        out[pid[len(PREFIX):]] = {"title": name or "", "artist": artist or "", "bpm": bpm, "length_ms": length_ms}
    return out


def _clean_name(name: str) -> str:
    # Serato appends a private-use character and a digit to streamed playlist names
    name = re.sub(r"[\U000F0000-\U0010FFFF]\d*$", "", name or "")
    return "".join(ch for ch in name if not (0xF0000 <= ord(ch) <= 0x10FFFF)).strip()


def list_playlists(db: Path | None = None) -> list[tuple[str, list[str]]]:
    """Your SoundCloud playlists (and Liked Tracks) as Serato synced them: (name, track ids in playlist order)."""
    db = db or library_db()
    if not db.exists():
        return []
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "soundcloud.sqlite"
        shutil.copy2(db, copy)
        for ext in ("-wal", "-shm"):
            side = db.with_name(db.name + ext)
            if side.exists():
                shutil.copy2(side, copy.with_name(copy.name + ext))
        con = sqlite3.connect(str(copy))
        try:
            con.create_collation("serato_asset_string_comparator", lambda a, b: (a > b) - (a < b))
            conts = con.execute("SELECT c.id, c.name, p.name FROM container c LEFT JOIN container p "
                                "ON c.parent_id = p.id WHERE c.parent_id IS NOT NULL AND c.name NOT IN "
                                "('root', 'SoundCloud root', 'Playlists') ORDER BY p.name = 'Playlists' DESC, "
                                "c.list_order").fetchall()
            out = []
            for cid, name, _ in conts:
                ids = [r[0][len(PREFIX):] for r in con.execute(
                    "SELECT a.portable_id FROM container_asset ca JOIN space_asset sa ON ca.space_asset_id = sa.id "
                    "JOIN asset a ON sa.asset_id = a.id WHERE ca.container_id = ? AND a.portable_id LIKE ? "
                    "ORDER BY ca.list_order, ca.id", (cid, PREFIX + "%"))]
                if ids:
                    out.append((_clean_name(name), ids))
        finally:
            con.close()
    return out


def list_tracks(folder: Path | None = None, db: Path | None = None) -> list[SCTrack]:
    """Every SoundCloud track Serato has analyzed (it has a waveform), with its name from Serato's library."""
    folder = folder or metadata_dir()
    if not folder.is_dir():
        return []
    try:
        info = _read_db(db or library_db())
    except (OSError, sqlite3.Error):
        info = {}
    tracks = []
    for xml in folder.glob("*.xml"):
        tid = xml.stem
        if not tid.isdigit() or not xml.with_suffix(".ovb").exists():
            continue
        i = info.get(tid, {})
        tracks.append(SCTrack(tid, i.get("title") or f"SoundCloud {tid}", i.get("artist", ""), i.get("bpm"),
                              i.get("length_ms"), xml))
    tracks.sort(key=lambda t: t.display.lower())
    return tracks


def track_info(xml: Path) -> dict:
    try:
        return _read_db(library_db()).get(xml.stem, {})
    except (OSError, sqlite3.Error):
        return {}


# --------------------------------------------------------------------------------------------------------------------
# Serato's per-track data
# --------------------------------------------------------------------------------------------------------------------

def _tag(text: str, name: str) -> str | None:
    m = re.search(rf"<{name}>(.*?)</{name}>", text, re.S)
    return m.group(1).strip() if m else None


def parse_tempo_map(data: bytes) -> list[tuple[float, float]]:
    """Markers (time s, bpm) of a TempoMap. Serato DJ Pro 3/4 write one marker:
    02 | count (3 bytes) | f64 time | 00 00 00 01 | f64 0 | f64 bpm | f64 0.25 | 01 | 8 x 00
    Serato DJ Pro 5 can write several. The record size is worked out from the length, so either a 36-byte record
    plus a 9-byte tail or a 45-byte record per marker is read; anything else is refused rather than guessed."""
    if len(data) < 32 or data[0] != 2:
        raise ValueError("unknown TempoMap version")
    n = int.from_bytes(data[1:4], "big")
    if n < 1 or n > 4096:
        raise ValueError("bad TempoMap marker count")
    if len(data) == 4 + 36 * n + 9:
        size = 36
    elif len(data) == 4 + 45 * n:
        size = 45
    else:
        raise ValueError("unknown TempoMap layout")
    out = []
    for k in range(n):
        i = 4 + k * size
        t = struct.unpack(">d", data[i:i + 8])[0]
        bpm = struct.unpack(">d", data[i + 20:i + 28])[0]
        note = struct.unpack(">d", data[i + 28:i + 36])[0]
        if not (20 <= bpm <= 400 and -60 <= t <= 7200 and 0 < note <= 1):
            raise ValueError("TempoMap values out of range")
        if out and t <= out[-1][0]:
            raise ValueError("TempoMap markers out of order")
        out.append((t, bpm))
    return out


def read_tempo_grid(xml_text: str) -> tuple[TempoGrid, str] | None:
    """Serato's beat grid for the track, and a warning ("" if none). Falls back to the BPM tag with a beat at 0."""
    bpm_tag = _tag(xml_text, "BPM")
    tm = _tag(xml_text, "TempoMap")
    warning = ""
    if tm:
        data = b""
        try:
            data = base64.b64decode(re.sub(r"\s+", "", tm))
            grid = TempoGrid(tuple(parse_tempo_map(data)))
            if 40 <= grid.main_bpm() <= 300:
                return grid, ""
        except (ValueError, struct.error):
            warning = ("QueSet can't read this track's Serato beat grid (made by a newer Serato?). "
                       "Its cues follow the BPM only; check them in Serato.")
            # the first marker is still where it always was
            try:
                if len(data) >= 32 and data[0] == 2:
                    anchor = struct.unpack(">d", data[4:12])[0]
                    bpm = struct.unpack(">d", data[24:32])[0]
                    if 40 <= bpm <= 300 and -60 <= anchor <= 3600:
                        return TempoGrid.steady(bpm, anchor), warning
            except struct.error:
                pass
    if bpm_tag:
        try:
            bpm = float(bpm_tag)
            if 40 <= bpm <= 300:
                return TempoGrid.steady(bpm, 0.0), warning
        except ValueError:
            pass
    return None


def read_grid(xml_text: str) -> tuple[float, float] | None:
    """(BPM, time in s of a beat on the grid) of the grid's first marker."""
    got = read_tempo_grid(xml_text)
    if got is None:
        return None
    t, bpm = got[0].markers[0]
    return bpm, t


def read_overview(ovb: Path) -> np.ndarray:
    """Loudness of each of the 240 overview columns (0 = silence)."""
    data = ovb.read_bytes()
    if len(data) < 2 + OVERVIEW_COLUMNS * 16:
        raise ValueError("Serato's waveform for this track is incomplete; load it in Serato once")
    cols = np.frombuffer(data[2:2 + OVERVIEW_COLUMNS * 16], dtype=np.uint8).reshape(OVERVIEW_COLUMNS, 16)
    return np.maximum(cols.astype(float) - 1.0, 0.0).sum(axis=1)


# --------------------------------------------------------------------------------------------------------------------
# sections from the overview
# --------------------------------------------------------------------------------------------------------------------

def _changes(e: np.ndarray) -> list[tuple[float, float]]:
    """Big level changes between columns: (position in columns, size). A column that is partly loud says where in
    the column the change happened."""
    out = []
    for i in range(1, len(e) - 1):
        lo, hi = e[i - 1], e[i + 1]
        size = abs(hi - lo)
        if size > 0.45 and (e[i] - lo) * (hi - e[i]) >= 0:
            f = (e[i] - lo) / (hi - lo)
            out.append((i + 1 - f, size))
    return out


def fit_duration(e: np.ndarray, length_s: float, bpm: float, anchor: float) -> float:
    """Serato lists SoundCloud lengths in whole seconds, and its overview can run a little longer than that. The
    length that puts the waveform's level changes on bar lines of the grid is the real one."""
    changes = _changes(e)
    if len(changes) < 3:
        return length_s + 0.5
    bar = BEATS_PER_BAR * 60.0 / bpm
    best = (float("inf"), length_s + 0.5)
    for d in np.arange(length_s - 0.5, length_s + 1.75, 0.01):
        w = d / OVERVIEW_COLUMNS
        err = wt = 0.0
        for c, s in changes:
            k = (c * w - anchor) / bar
            off = (k - round(k)) * bar
            err += s * min(off * off, 0.36)
            wt += s
        err = err / wt
        if err < best[0] - 1e-9:
            best = (err, float(d))
    return best[1]


def _phrase_phase(bar_level: np.ndarray, ks: np.ndarray) -> int:
    """Bar phase (0..7, counted from the grid's anchor) that the track's phrases start on: where the level changes.
    Changes land on 4-bar lines; of the two 8-bar phases that share them, the one with the bigger changes wins."""
    n = len(bar_level)
    change = np.zeros(n)
    for i in range(1, n):
        change[i] = abs(bar_level[i:i + 2].mean() - bar_level[max(0, i - 2):i].mean())
    mods = ks % BARS_PER_PHRASE
    s8 = np.array([change[mods == p].sum() for p in range(BARS_PER_PHRASE)])
    s4 = s8[:4] + s8[4:]
    q = int(np.argmax(s4 + np.array([0.05 * s4.max(), 0, 0, 0])))   # ties go to the anchor's phase
    a, b = s8[q], s8[q + 4]
    return q if a >= b * 0.9 else q + 4


def analyze_overview(e: np.ndarray, duration: float, bpm: float, anchor: float) -> Analysis:
    """Sections of a track from Serato's overview loudness and beat grid, on 4-bar lines of the phrase grid."""
    period = 60.0 / bpm
    while 60 / period < MIN_BPM:
        period /= 2
    while 60 / period > MAX_BPM:
        period *= 2
    bar_len = BEATS_PER_BAR * period
    top = float(np.percentile(e, 90)) or 1.0
    level = np.clip(e / top, 0, 1.5)
    col_w = duration / OVERVIEW_COLUMNS
    centers = (np.arange(OVERVIEW_COLUMNS) + 0.5) * col_w

    # every whole bar of the grid inside the track; k counts bars from the grid's anchor
    k_first = int(np.ceil((-0.05 - anchor) / bar_len))
    k_last = int(np.floor((duration - anchor) / bar_len)) - 1
    ks = np.arange(k_first, k_last + 1)
    if len(ks) < 16:
        raise ValueError("track too short to find phrases (needs at least 16 bars)")
    times = anchor + ks * bar_len
    offs = np.linspace(0, bar_len, 9)[:-1] + bar_len / 16
    bar_level = np.array([np.interp(t + offs, centers, level).mean() for t in times])

    phase = _phrase_phase(bar_level, ks)
    k_origin = k_first - ((k_first - phase) % BARS_PER_PHRASE)     # phrase start at or before the track start

    def t_of(k: int) -> float:
        return anchor + k * bar_len

    def bar_no(k: int) -> int:
        return k - k_origin + 1

    # 4-bar blocks on the phrase grid: loud (2) / in between (1) / quiet (0)
    blocks_k = list(range(k_origin, k_last + 1, 4))
    blevel = []
    for k in blocks_k:
        sel = bar_level[(ks >= k) & (ks < k + 4)]
        blevel.append(float(sel.mean()) if len(sel) else 0.0)
    blevel = np.array(blevel)
    cls = np.where(blevel >= 0.62, 2, np.where(blevel < 0.32, 0, 1))
    runs = _merge_equal(_merge_short(_runs(cls), min_len=2))

    sections: list[Section] = []
    # intro: the first beat of the grid where the music is playing
    sounding = np.nonzero(level > 0.05)[0]
    first_t = centers[sounding[0]] - col_w / 2 if len(sounding) else 0.0
    first_beat = anchor - np.floor((anchor + 0.01) / period) * period
    beat0 = max(first_beat, anchor + np.ceil((first_t - period / 2 - anchor) / period) * period)
    sections.append(Section("intro", max(1, bar_no(int(np.floor((beat0 - anchor) / bar_len + 1e-6)))),
                            float(beat0)))

    loud = [r for r in runs if r[0] == 2]
    last_loud_end = loud[-1][2] if loud else len(blocks_k)
    for ri, (c, s, _) in enumerate(runs):
        if s == 0:
            continue
        prev = runs[ri - 1][0]
        k = blocks_k[s]
        if c == 2:
            sections.append(Section("drop", bar_no(k), t_of(k)))
            build = _build_before(runs[ri - 1], blevel, s)
            if build is not None:
                kb = blocks_k[build]
                sections.append(Section("build", bar_no(kb), t_of(kb)))
        elif c == 0 and s < last_loud_end:
            sections.append(Section("breakdown", bar_no(k), t_of(k)))
        elif c == 1 and prev == 0 and s < last_loud_end:
            sections.append(Section("groove", bar_no(k), t_of(k)))

    # outro: where the last loud part ends, or 32 bars before the end
    if loud and last_loud_end < len(blocks_k) and k_last + 1 - blocks_k[last_loud_end] >= 8:
        k = blocks_k[last_loud_end]
        sections.append(Section("outro", bar_no(k), t_of(k)))
    elif len(ks) >= 64:
        k = k_last + 1 - 32
        k -= (k - k_origin) % BARS_PER_PHRASE
        last_drop = max((s.time for s in sections if s.kind == "drop"), default=-1.0)
        if t_of(k) > last_drop + bar_len:
            sections.append(Section("outro", bar_no(k), t_of(k)))

    # one cue per bar: intro first, then the order above
    seen, unique = set(), []
    for sec in sorted(sections, key=lambda s: (s.time, s.kind != "intro")):
        key = round(sec.time / bar_len)
        if key not in seen:
            seen.add(key)
            unique.append(sec)

    bar_times = anchor + np.arange(k_origin, k_last + 1) * bar_len
    labels = []
    for j in range(0, len(blocks_k), 2):
        lv = float(blevel[j:j + 2].mean())
        labels.append("full" if lv >= 0.62 else ("low" if lv < 0.32 else "mid"))
    padded = np.concatenate([np.zeros(k_first - k_origin), bar_level])
    return Analysis(
        bpm=round(60.0 / period, 2),
        beat_period=period,
        first_beat=float(first_beat),
        downbeat_phase=0,
        phrase_phase=0,
        duration=duration,
        bar_times=bar_times,
        bar_level=padded,
        block_labels=labels,
        sections=unique,
        # phrase starts inside the track (spare pads go there)
        phrase_bars=[b + 1 for b in range(0, len(bar_times), BARS_PER_PHRASE) if bar_times[b] >= -0.05],
    )


def _runs(cls: np.ndarray) -> list[list[int]]:
    runs, s = [], 0
    for i in range(1, len(cls) + 1):
        if i == len(cls) or cls[i] != cls[s]:
            runs.append([int(cls[s]), s, i])
            s = i
    return runs


def _merge_equal(runs):
    out = []
    for r in runs:
        if out and out[-1][0] == r[0]:
            out[-1][2] = r[2]
        else:
            out.append(list(r))
    return out


def _merge_short(runs, min_len: int):
    """Runs shorter than min_len blocks take the class of the run before them (the first run: the one after)."""
    runs = [list(r) for r in runs]
    changed = True
    while changed and len(runs) > 1:
        changed = False
        for i, r in enumerate(runs):
            if r[2] - r[1] < min_len:
                r[0] = runs[i - 1 if i > 0 else i + 1][0]
                runs = _merge_equal(runs)
                changed = True
                break
    return runs


def _build_before(prev_run, blevel, drop_block) -> int | None:
    """The block where a build-up into a drop starts: the 8 (or 4) bars before the drop are clearly louder than
    the quieter part before them."""
    c, ps, pe = prev_run
    if c == 2:
        return None
    for n in (2, 1):
        start = drop_block - n
        if start - ps >= 2 and blevel[start:drop_block].mean() - blevel[ps:start].mean() >= 0.12:
            return start
    return None


# --------------------------------------------------------------------------------------------------------------------
# one track, start to finish (same result shape as pipeline.analyze_file)
# --------------------------------------------------------------------------------------------------------------------

def overview_for_display(e: np.ndarray) -> dict:
    peak = np.clip(e / (float(np.percentile(e, 99.5)) or 1.0), 0, 1)
    third = [round(1 / 3, 3)] * len(e)
    return {"peak": np.round(peak, 3).tolist(), "low": third, "mid": third, "high": third}


def analyze_track(xml_path: str | Path, length_ms: int | None = None) -> tuple[Analysis, np.ndarray, dict]:
    xml = Path(xml_path)
    text = xml.read_text(encoding="utf-8", errors="replace")
    got = read_tempo_grid(text)
    if got is None:
        raise ValueError("Serato hasn't analyzed this track yet (no BPM). Load it in Serato or use Analyze Files.")
    grid, warning = got
    e = read_overview(xml.with_suffix(".ovb"))
    if length_ms is None:
        length_ms = track_info(xml).get("length_ms")
    if not length_ms:
        raise ValueError("track length not found in Serato's library")
    bpm = grid.main_bpm(length_ms / 1000.0)
    info = {"bpm": bpm, "anchor": grid.anchor, "warning": warning, "tempo_changes": not grid.is_steady}
    if grid.is_steady:
        anchor = grid.anchor
        duration = fit_duration(e, length_ms / 1000.0, bpm, anchor)
        return analyze_overview(e, duration, bpm, anchor), e, info
    duration = length_ms / 1000.0 + 0.5
    return analyze_with_tempo_changes(e, duration, grid), e, info


def analyze_with_tempo_changes(e: np.ndarray, duration: float, grid: TempoGrid) -> Analysis:
    """A track whose Serato grid changes tempo (Serato DJ Pro 5). The waveform is stretched so every beat of the
    grid has the same length, analyzed like a steady track, and the results are mapped back onto the real grid."""
    bpm = grid.main_bpm(duration)
    period = 60.0 / bpm
    b_start = grid.beat_at(0.0)

    def to_virtual(t):
        return (grid.beat_at(t) - b_start) * period

    def to_real(v):
        return grid.time_at(np.asarray(v, dtype=float) / period + b_start)

    v_dur = float(to_virtual(duration))
    n = len(e)
    real_centers = (np.arange(n) + 0.5) * duration / n
    v_centers = (np.arange(n) + 0.5) * v_dur / n
    e_v = np.interp(to_real(v_centers), real_centers, e)
    an = analyze_overview(e_v, v_dur, bpm, float(to_virtual(grid.anchor)))

    for sec in an.sections:
        sec.time = float(to_real(sec.time))
    an.bar_times = np.asarray(to_real(an.bar_times), dtype=float)
    an.first_beat = float(to_real(an.first_beat))
    an.duration = duration
    an.bpm = round(bpm, 2)
    return an


# --------------------------------------------------------------------------------------------------------------------
# cues in the .xml
# --------------------------------------------------------------------------------------------------------------------

@dataclass
class XmlCue:
    pad: int
    position_ms: int
    color: str      # hex RGB
    name: str


_MARKERS_RE = re.compile(r"[ \t]*<Markers\s*/>[ \t]*\n?|[ \t]*<Markers>.*?</Markers>[ \t]*\n?", re.S)
_MARKER_RE = re.compile(r"<Marker\b([^>]*)>(.*?)</Marker>", re.S)


def read_xml_cues(xml_path: str | Path) -> list[XmlCue]:
    text = Path(xml_path).read_text(encoding="utf-8", errors="replace")
    m = _MARKERS_RE.search(text)
    if not m:
        return []
    cues = []
    for attrs, body in _MARKER_RE.findall(m.group(0)):
        t = re.search(r'type="(\d+)"', attrs)
        i = re.search(r'index="(\d+)"', attrs)
        if not t or t.group(1) != "1" or not i:
            continue
        pos = _tag(body, "Position")
        col = _tag(body, "Color")
        lab = _tag(body, "Label") or ""
        try:
            cues.append(XmlCue(int(i.group(1)), int(float(pos)), f"{int(col or 0) & 0xFFFFFF:06X}",
                               html.unescape(lab)))
        except (TypeError, ValueError):
            continue
    return sorted(cues, key=lambda c: c.pad)


def _marker_xml(c: XmlCue, indent: str) -> str:
    label = f"<Label>{html.escape(c.name, quote=False)}</Label>" if c.name else "<Label/>"
    i2, i3 = indent * 2, indent * 3
    return (f'{i2}<Marker type="1" index="{c.pad}">\n'
            f"{i3}<Position>{max(0, int(c.position_ms))}</Position>\n"
            f"{i3}<Color>{int(c.color, 16)}</Color>\n"
            f"{i3}<LpPos>-1</LpPos>\n"
            f"{i3}{label}\n"
            f"{i2}</Marker>\n")


def build_xml(text: str, cues: list[XmlCue]) -> str:
    """The .xml with its hotcues replaced by `cues`; markers of other types and everything else stay as they were."""
    if "\r\n" in text:    # keep the file's own line endings
        return build_xml(text.replace("\r\n", "\n"), cues).replace("\n", "\r\n")
    indent = "    "
    keep = []
    m = _MARKERS_RE.search(text)
    if m:
        for attrs, body in _MARKER_RE.findall(m.group(0)):
            t = re.search(r'type="(\d+)"', attrs)
            if t and t.group(1) != "1":
                keep.append(f"{indent * 2}<Marker{attrs}>{body}</Marker>\n")
    inner = "".join(_marker_xml(c, indent) for c in sorted(cues, key=lambda c: c.pad)) + "".join(keep)
    block = f"{indent}<Markers>\n{inner}{indent}</Markers>\n" if inner else f"{indent}<Markers/>\n"
    if m:
        return text[:m.start()] + block + text[m.end():]
    # Serato puts <Markers> after <AlbumArt>, before <CueLoops>
    for anchor in ("<CueLoops", "<Loops", "<Flips", "<PlayCount", "</SSLMetadata>"):
        pos = text.find(anchor)
        if pos >= 0:
            line_start = text.rfind("\n", 0, pos) + 1
            return text[:line_start] + block + text[line_start:]
    raise ValueError("not a Serato metadata file")


def write_xml_cues(xml_path: str | Path, cues: list[XmlCue], check_serato: bool = True, log=None) -> dict[str, str]:
    """Writes the hotcues; returns the backup entry that undo_xml puts back, which goes into `log` (a BackupLog)
    before the file changes. `check_serato=False` for the next
    tracks of a run: the last answer counts for two seconds (the check runs tasklist, about a third of a second,
    too slow to repeat for every track)."""
    if _serato_open(0.0 if check_serato else 2.0):
        raise RuntimeError("Serato DJ Pro is open. Close it first, or it saves over the new cues.")
    path = Path(xml_path)
    raw = path.read_bytes()
    text = raw.decode("utf-8", errors="replace")
    new = build_xml(text, cues)
    tmp = path.with_suffix(".xml.queset-tmp")
    tmp.write_bytes(new.encode("utf-8"))
    old = {XML_BACKUP_KEY: base64.b64encode(raw).decode("ascii")}
    if log:
        log.add(path, old)
    os.replace(tmp, path)
    return old


def restore_xml(xml_path: str | Path, frames: dict[str, str]) -> None:
    path = Path(xml_path)
    tmp = path.with_suffix(".xml.queset-tmp")
    tmp.write_bytes(base64.b64decode(frames[XML_BACKUP_KEY]))
    os.replace(tmp, path)       # never a half-written file Serato can't read


_last_look: tuple[float, bool] = (float("-inf"), False)      # when serato_running was asked, and its answer


def _serato_open(max_age: float) -> bool:
    global _last_look
    if time.monotonic() - _last_look[0] >= max_age:
        _last_look = (time.monotonic(), serato_running())
    return _last_look[1]


def serato_running() -> bool:
    if sys.platform == "darwin":
        try:
            out = subprocess.run(["/bin/ps", "-axo", "comm="], capture_output=True, timeout=10, check=True).stdout
        except (OSError, subprocess.SubprocessError):
            return True      # can't tell: never write to Serato's files on a guess
        names = [n.strip().rsplit("/", 1)[-1].lower() for n in out.decode("utf-8", "replace").splitlines()]
        return any(n.startswith("serato dj") for n in names)
    if os.name != "nt":
        return False
    try:
        # bytes, decoded loosely: tasklist writes in the console's code page, and a process with an accented name
        # made the strict decode raise (Write did nothing at all)
        raw = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, timeout=10,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    out = (raw or b"").decode("ascii", "replace").lower()
    return "serato dj pro.exe" in out or "serato dj lite.exe" in out or "serato dj.exe" in out
