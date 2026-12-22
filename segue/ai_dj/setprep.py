"""Set prep: reads a Serato crate and orders it into a set that flows.

Every pair of tracks in the crate is scored with the same rules as live suggestions
(key, BPM, energy, genre and, if switched on, your own mixing style). A switched-on
filter that a pair fails makes that transition a "clash" and heavily penalised rather
than impossible, because a crate doesn't always contain a perfect path.

On top of that the set follows an energy arc: warm up, build to a peak about three
quarters of the way in, then ease off ("peak"), or just keep rising ("build"), or no arc
("flow"). Energy comes from Mixed In Key style tags; when most tracks don't have one,
BPM stands in for it.

The order is found by simulated annealing (seeded, so the same crate and settings give
the same set every time).

Crates live in `_Serato_/Subcrates/*.crate` (and on external drives in their own
`_Serato_/Subcrates`). Nested crates are named `Parent%%Child.crate`. A crate file is
the same tag-length-value format as 'database V2': a 'vrsn' header, column layout
records, then one 'otrk' per track holding its path in 'ptrk'.

Export only ever creates a new crate file. It never opens an existing file for writing.
"""

from __future__ import annotations

import math
import os
import random
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

from .learning import key_move
from .matching import Settings, _known, energy_of, norm_path, score_track, to_bpm
from .serato import stream_service
from .serato_binary import _text, iter_records

MAX_TRACKS = 250  # pair scoring is n², and a set longer than this isn't really a set
CLASH_PENALTY = 1.0
ARC_WEIGHT = 0.6
MAX_RUN = 8
UNKNOWN_LEVEL_MISS = 0.3
ARCS = ("peak", "build", "flow")


# ---------------------------------------------------------------- crates


def crate_name(f: Path) -> str:
    return f.stem.replace("%%", " / ")


def _crate_files(serato_dirs: list[Path]) -> dict[str, list[Path]]:
    """Crate name -> its files. Serato shows a crate that exists on several drives as one."""
    out: dict[str, list[Path]] = {}
    for d in serato_dirs:
        sub = d / "Subcrates"
        try:
            files = sorted(sub.glob("*.crate"))
        except OSError:
            continue
        for f in files:
            out.setdefault(crate_name(f), []).append(f)
    return out


def read_crate(path: Path) -> list[str]:
    """Track paths in a crate file, in crate order, as Serato stored them."""
    paths = []
    for tag, value in iter_records(Path(path).read_bytes()):
        if tag != "otrk":
            continue
        for sub, v in iter_records(value):
            if sub == "ptrk":
                paths.append(_text(v))
    return paths


def list_crates(serato_dirs: list[Path]) -> list[dict[str, Any]]:
    out = []
    for name, files in sorted(_crate_files(serato_dirs).items(), key=lambda kv: kv[0].lower()):
        count = 0
        for f in files:
            try:
                count += len(read_crate(f))
            except (OSError, ValueError):
                pass
        out.append({"name": name, "count": count})
    return out


def crate_tracks(serato_dirs: list[Path], name: str, library: list[dict]) -> list[dict[str, Any]]:
    """The crate's tracks, each a library track dict plus where it came from:
    '_dir' (the _Serato_ folder whose crate lists it) and '_raw' (its path as stored)."""
    by_path = {}
    for t in library:
        p = norm_path(t.get("path"))
        if p:
            by_path.setdefault(p, t)
    out, seen = [], set()
    for f in _crate_files(serato_dirs).get(name, []):
        try:
            raw_paths = read_crate(f)
        except (OSError, ValueError):
            continue
        serato_dir = f.parent.parent
        # External drives store paths relative to the drive, and the library has them
        # with the drive root in front (see SeratoSource.load_library).
        external = serato_dirs and serato_dir != serato_dirs[0]
        for raw in raw_paths:
            key = norm_path(str(serato_dir.parent / raw) if external else raw)
            if not key or key in seen:
                continue
            seen.add(key)
            t = by_path.get(key)
            if t is None:
                t = {"path": raw, "title": re.sub(r"\.[^.]+$", "", raw.replace("\\", "/").rsplit("/", 1)[-1]),
                     "stream": stream_service(raw)}
            out.append({**t, "_dir": serato_dir, "_raw": raw})
    return out


STREAM_PREFIX = "stream:"


def list_streams(library: list[dict]) -> list[dict[str, Any]]:
    """Streaming services you've loaded tracks from, as sources next to the crates.
    SoundCloud doesn't let apps read your playlists, so this is every stream Serato has
    logged in your history (the same catalog live suggestions use)."""
    counts: dict[str, int] = {}
    for t in library:
        if t.get("stream") and t.get("path") and _analyzed(t):
            counts[t["stream"]] = counts.get(t["stream"], 0) + 1
    return [{"name": STREAM_PREFIX + svc, "label": f"All {svc} tracks", "count": n, "stream": svc}
            for svc, n in sorted(counts.items())]


def source_tracks(serato_dirs: list[Path], name: str, library: list[dict]) -> list[dict[str, Any]]:
    """Tracks of a crate, or of a streaming service when name is 'stream:<service>'.
    Streams go into a crate on the main drive, with their path exactly as Serato logged it."""
    if not name.startswith(STREAM_PREFIX):
        return crate_tracks(serato_dirs, name, library)
    svc = name[len(STREAM_PREFIX):]
    out = [{**t, "_dir": serato_dirs[0], "_raw": t["path"]}
           for t in library if t.get("stream") == svc and t.get("path") and serato_dirs and _analyzed(t)]
    return out[::-1]  # the catalog is oldest first; keep the most recent if it gets cut


def _analyzed(t: dict) -> bool:
    """A stream Serato never analyzed has no BPM or key, so it can't be placed in a set."""
    return to_bpm(t.get("bpm")) is not None and _known(t, "key")


# ---------------------------------------------------------------- ordering


def _levels(tracks: list[dict]) -> tuple[list[float | None], str]:
    """Each track's place in the crate from calm (0) to intense (1), as a rank so the arc
    spans the crate's own range. Energy tags when most tracks have one, else BPM."""
    energies = [energy_of(t) for t in tracks]
    if sum(e is not None for e in energies) * 2 >= len(tracks):
        raw, basis = energies, "energy"
    else:
        raw, basis = [to_bpm(t.get("bpm")) for t in tracks], "bpm"
    known = sorted(v for v in raw if v is not None)
    if len(known) < 2 or known[0] == known[-1]:
        return [None] * len(tracks), "none"
    out: list[float | None] = []
    for v in raw:
        if v is None:
            out.append(None)
            continue
        lo = sum(k < v for k in known)
        hi = sum(k <= v for k in known) - 1
        out.append((lo + hi) / 2 / (len(known) - 1))  # ties share the middle rank
    return out, basis


def arc_target(arc: str, x: float) -> float | None:
    """Target level at fraction x (0..1) through the set."""
    if arc == "build":
        return 0.05 + 0.9 * x
    if arc == "peak":
        if x <= 0.75:
            return 0.1 + 0.9 * (x / 0.75) ** 1.3
        return 1.0 - 0.35 * (x - 0.75) / 0.25
    return None


def pair_tables(tracks: list[dict], s: Settings, style) -> tuple[list[list[float]], list[list[bool]], list[list[dict]]]:
    soft = replace(s, filters={k: False for k in s.filters})
    n = len(tracks)
    score = [[0.0] * n for _ in range(n)]
    clash = [[False] * n for _ in range(n)]
    parts: list[list[dict]] = [[{}] * n for _ in range(n)]
    for i, a in enumerate(tracks):
        known = {c: _known(a, c) for c in s.filters}
        for j, b in enumerate(tracks):
            if i == j:
                continue
            r = score_track(a, b, soft, style)
            if r is None:  # nothing known about a (not analysed, no tags): shown as a rough mix
                continue
            score[i][j] = r["score"]
            parts[i][j] = r["parts"]
            for crit, on in s.filters.items():
                v = r["parts"][crit]
                if on and known[crit] and (v == 0.0 or (v is None and crit in ("key", "bpm"))):
                    clash[i][j] = True
                    break
    return score, clash, parts


class _Planner:
    """Positions 0..length-1 are the set. With a length shorter than the pool, the tracks
    in the positions after it are left out, so the same moves also pick which tracks play."""

    def __init__(self, score, clash, levels, arc, n, length):
        self.n, self.L = n, length
        self.edge = [[(1.0 - score[i][j]) + (CLASH_PENALTY if clash[i][j] else 0.0) for j in range(n)] for i in range(n)]
        targets = [arc_target(arc, p / (length - 1)) if length > 1 and p < length else None for p in range(n)]
        self.place = [[self._place(levels[i], targets[p]) for p in range(n)] for i in range(n)]
        self.targets = targets[:length]

    @staticmethod
    def _place(level, target):
        if target is None:
            return 0.0
        if level is None:
            return ARC_WEIGHT * UNKNOWN_LEVEL_MISS  # so unknown energy isn't a free pass
        return ARC_WEIGHT * abs(level - target)

    def cost(self, order: list[int], lo: int = 0, hi: int | None = None) -> float:
        """Cost of positions lo..hi plus the transitions into, within and out of them."""
        hi = self.n - 1 if hi is None else hi
        place, edge = self.place, self.edge
        c = 0
        for p in range(lo, hi + 1):
            c += place[order[p]][p]
        for p in range(max(lo - 1, 0), min(hi, self.L - 2) + 1):
            c += edge[order[p]][order[p + 1]]
        return c

    def greedy(self, first: int) -> list[int]:
        order, left = [first], set(range(self.n)) - {first}
        while left:
            p, last = len(order), order[-1]
            nxt = min(left, key=lambda j: (self.edge[last][j] + self.place[j][p], j))
            order.append(nxt)
            left.remove(nxt)
        return order

    def _swap_cost(self, order: list[int], p: int, q: int) -> float:
        place, edge, last = self.place, self.edge, self.L - 1
        c = place[order[p]][p] + place[order[q]][q]
        for e in {p - 1, p, q - 1, q}:
            if 0 <= e < last:
                c += edge[order[e]][order[e + 1]]
        return c

    def anneal(self, order: list[int], fixed_first: bool, rng: random.Random, iters: int) -> list[int]:
        """Swaps any two tracks, or reverses / shifts a short run (up to MAX_RUN), keeping a
        worse order now and then while 'hot' so it doesn't get stuck on the first decent set."""
        n, first = self.n, 1 if fixed_first else 0
        if n - first < 2 or self.L - first < 1:
            return order
        best, best_cost = order[:], self.cost(order)
        cur_cost = best_cost
        t0, t1 = 0.25, 0.002
        # rng.randrange(a, b) is a + rng._randbelow(b - a); calling that directly draws exactly
        # the same numbers (so the same set comes out) without randrange's checks each time.
        below, random_, exp, L = rng._randbelow, rng.random, math.exp, self.L
        for it in range(iters):
            temp = t0 * (t1 / t0) ** (it / iters)
            move = random_()
            if move < 0.5:
                p, q = first + below(L - first), first + below(n - first)
                if p == q:
                    continue
                p, q = min(p, q), max(p, q)
                before = self._swap_cost(order, p, q)
                order[p], order[q] = order[q], order[p]
                delta = self._swap_cost(order, p, q) - before
                if delta <= 0 or random_() < exp(-delta / temp):
                    cur_cost += delta
                else:
                    order[p], order[q] = order[q], order[p]
            else:
                p = first + below(max(first + 1, L - 1) - first)
                q = min(n - 1, p + 1 + below(MAX_RUN))
                old = order[p : q + 1]
                before = self.cost(order, p, q)
                if move < 0.7:
                    order[p : q + 1] = old[::-1]
                elif move < 0.85:
                    order[p : q + 1] = old[1:] + old[:1]
                else:
                    order[p : q + 1] = old[-1:] + old[:-1]
                delta = self.cost(order, p, q) - before
                if delta <= 0 or random_() < exp(-delta / temp):
                    cur_cost += delta
                else:
                    order[p : q + 1] = old
            if cur_cost < best_cost - 1e-9:
                best, best_cost = order[:], cur_cost
        return best


def _transition(a: dict, b: dict, score: float, clash: bool, parts: dict) -> dict[str, Any]:
    ba, bb = to_bpm(a.get("bpm")), to_bpm(b.get("bpm"))
    ea, eb = energy_of(a), energy_of(b)
    quality = "clash" if clash else "smooth" if score >= 0.8 else "ok" if score >= 0.6 else "rough"
    # Compare at half or double time when that's closer (62 into 124 is the same tempo).
    mult = min((0.5, 1, 2), key=lambda m: abs(bb * m - ba)) if ba and bb else 1
    return {
        "score": round(score, 3),
        "quality": quality,
        "key_move": key_move(a, b),
        "bpm_change": round(bb * mult - ba, 1) if ba and bb else None,
        "tempo": {0.5: "double time", 2: "half time"}.get(mult),
        "energy_change": eb - ea if ea is not None and eb is not None else None,
        "parts": parts,
    }


def plan_set(
    tracks: list[dict], s: Settings, style=None, arc: str = "peak", start: int | None = None, seed: int = 0,
    length: int | None = None, tables: tuple | None = None,
) -> dict[str, Any]:
    """Orders tracks into a set, or with a length, picks that many and orders them.
    Returns the order (indices into tracks), each transition, and the arc aimed for.
    tables: pair_tables(tracks, s, style) if already worked out (they don't depend on the arc,
    length or first track, so trying those out doesn't need them again)."""
    n = len(tracks)
    if n == 0:
        return {"order": [], "transitions": [], "levels": [], "targets": [], "basis": "none"}
    arc = arc if arc in ARCS else "peak"
    levels, basis = _levels(tracks)
    score, clash, parts = tables or pair_tables(tracks, s, style)
    length = n if not length or length > n else max(length, 2 if n > 1 else 1)
    pl = _Planner(score, clash, levels, arc, n, length)
    rng = random.Random(seed)
    if start is not None and 0 <= start < n:
        order = pl.greedy(start)
    else:
        # Open with each of the calmest few tracks and keep the cheapest greedy set.
        calm = sorted(range(n), key=lambda i: (levels[i] if levels[i] is not None else 0.5, i))[:5]
        order = min((pl.greedy(f) for f in calm), key=pl.cost)
    order = pl.anneal(order, start is not None, rng, iters=min(400_000, max(80_000, 2500 * n)))[:length]
    return {
        "order": order,
        "transitions": [
            _transition(tracks[a], tracks[b], score[a][b], clash[a][b], parts[a][b]) for a, b in zip(order, order[1:])
        ],
        "levels": [levels[i] for i in order],
        "targets": pl.targets,
        "basis": basis,
    }


# ---------------------------------------------------------------- export

_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f%]')


_RESERVED = re.compile(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)$")  # Windows device names, not files


def _safe_name(name: str) -> str:
    name = re.sub(r"\s+", " ", _BAD_CHARS.sub(" ", name)).strip(" .")[:80].strip(" .") or "AI DJ set"
    return f"{name} set" if _RESERVED.match(name) else name


def _rec(tag: str, value: bytes) -> bytes:
    return tag.encode("ascii") + len(value).to_bytes(4, "big") + value


def _crate_bytes(paths: list[str], header_from: Path | None) -> bytes:
    """A crate file listing paths in order. The version and column layout are copied from
    the source crate, so the new one looks like the one it came from. Its sort setting
    isn't copied, so Serato doesn't re-sort the set by BPM or key."""
    head = b""
    if header_from is not None:
        try:
            for tag, value in iter_records(header_from.read_bytes()):
                if tag in ("vrsn", "ovct"):
                    head += _rec(tag, value)
        except OSError:
            head = b""
    if not head.startswith(b"vrsn"):
        head = _rec("vrsn", "1.0/Serato ScratchLive Crate".encode("utf-16-be")) + head
    body = b"".join(_rec("otrk", _rec("ptrk", p.encode("utf-16-be"))) for p in paths)
    return head + body


def export_crate(ordered: list[dict], source_name: str, serato_dirs: list[Path], name: str | None = None) -> dict[str, Any]:
    """Saves the set as a brand-new crate. Tracks are written into the crate on the drive
    whose crate listed them (Serato merges same-named crates across drives). Only new
    files are created: if the name is taken it picks 'name 2', 'name 3', ...

    Streamed tracks are left out: Serato doesn't keep SoundCloud (or other streaming)
    tracks in crates."""
    streams = [t for t in ordered if t.get("stream")]
    ordered = [t for t in ordered if not t.get("stream")]
    if not ordered:
        raise ValueError("Serato crates can't hold streamed tracks, so there's nothing to save.")
    files = _crate_files(serato_dirs)
    source_files = files.get(source_name, [])
    label = source_name[len(STREAM_PREFIX):] if source_name.startswith(STREAM_PREFIX) else source_name
    base = _safe_name(name or f"{label.replace(' / ', ' - ')} (set)")
    by_dir: dict[Path, list[str]] = {}
    for t in ordered:
        by_dir.setdefault(Path(t["_dir"]), []).append(t["_raw"])
    taken = set(files)
    final = base
    i = 2
    while final in taken or any((d / "Subcrates" / f"{final}.crate").exists() for d in by_dir):
        final, i = f"{base} {i}", i + 1
    for d in by_dir:  # every drive first, so a missing one doesn't leave half a set behind
        if not (d / "Subcrates").is_dir():
            raise FileNotFoundError(f"No Subcrates folder in {d}")
    written: list[Path] = []
    try:
        for d, paths in by_dir.items():
            written.append(_write_crate(d / "Subcrates", final, paths, source_files, files))
    except BaseException:
        for f in written:  # all or nothing: take back the crates already made
            try:
                f.unlink()
            except OSError:
                pass
        raise
    return {"name": final, "files": [str(f) for f in written], "tracks": len(ordered), "skipped_streams": len(streams)}


def _write_crate(sub: Path, final: str, paths: list[str], source_files: list[Path], files: dict) -> Path:
    # Header from the source crate, else any crate already there, so columns look familiar.
    header = next((f for f in source_files if f.parent == sub), source_files[0] if source_files else None)
    header = header or next((f for fs in files.values() for f in fs if f.parent == sub), None)
    target = sub / f"{final}.crate"
    data = _crate_bytes(paths, header)
    # Written under another name, then put in place, so Serato never sees half a crate (a full
    # disk, say). Neither way of putting it in place overwrites a crate that's there already.
    tmp = sub / f".{final}.crate.segue-tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o644)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        try:
            os.link(tmp, target)
        except FileExistsError:
            raise
        except OSError:  # a USB drive formatted exFAT or FAT32 has no links
            if target.exists():
                raise FileExistsError(target) from None
            os.rename(tmp, target)  # on Windows, rename never replaces a file
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    return target
