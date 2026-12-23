"""Scores how well a candidate track mixes out of the track that's playing.

Each criterion (key, bpm, energy, genre) gives a 0..1 score. A criterion that is
switched on as a filter also drops candidates that score 0 on it, and for key and BPM,
candidates where the value is unknown. Criteria whose
value is unknown on the playing track are skipped rather than failing everything.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

# ------------------------------------------------------------------ key

_NOTE = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
# Pitch class -> Camelot number, for major (B) and minor (A) keys.
_MAJOR_TO_CAMELOT = {0: 8, 7: 9, 2: 10, 9: 11, 4: 12, 11: 1, 6: 2, 1: 3, 8: 4, 3: 5, 10: 6, 5: 7}
_MINOR_TO_CAMELOT = {9: 8, 4: 9, 11: 10, 6: 11, 1: 12, 8: 1, 3: 2, 10: 3, 5: 4, 0: 5, 7: 6, 2: 7}


def to_camelot(key: str | None) -> tuple[int, str] | None:
    """Accepts 'Am', 'F#', 'Bbm', 'A minor', '8A', or Open Key '1m'/'1d'."""
    if not key:
        return None
    return _camelot(key)


# A library only has a few dozen distinct key spellings, and every suggestion and set plan
# reads them thousands of times, so each spelling is worked out once.
@lru_cache(maxsize=1024)
def _camelot(key: str) -> tuple[int, str] | None:
    k = key.strip().replace("♯", "#").replace("♭", "b")
    m = re.fullmatch(r"(\d{1,2})\s*([ABab])", k)
    if m and 1 <= int(m.group(1)) <= 12:
        return int(m.group(1)), m.group(2).upper()
    m = re.fullmatch(r"(\d{1,2})\s*([mdMD])", k)
    if m and 1 <= int(m.group(1)) <= 12:
        return (int(m.group(1)) + 6) % 12 + 1, "A" if m.group(2).lower() == "m" else "B"
    m = re.fullmatch(r"([A-Ga-g])\s*([#b]?)\s*(m|min|minor|maj|major)?", k, re.IGNORECASE)
    if not m:
        return None
    pc = _NOTE[m.group(1).upper()] + {"#": 1, "b": -1, "": 0}[m.group(2)]
    minor = (m.group(3) or "").lower() in ("m", "min", "minor")
    table = _MINOR_TO_CAMELOT if minor else _MAJOR_TO_CAMELOT
    return table[pc % 12], "A" if minor else "B"


def camelot_str(key: str | None) -> str | None:
    c = to_camelot(key)
    return f"{c[0]}{c[1]}" if c else None


def key_score(a: str | None, b: str | None) -> float | None:
    ca, cb = to_camelot(a), to_camelot(b)
    if not ca or not cb:
        return None
    step = (cb[0] - ca[0]) % 12
    step = min(step, 12 - step)
    if ca == cb:
        return 1.0
    if ca[1] == cb[1] and step == 1:
        return 0.9  # adjacent on the wheel
    if ca[0] == cb[0]:
        return 0.85  # relative major/minor
    if ca[1] == cb[1] and step == 2:
        return 0.5  # energy boost, works but more audible
    if ca[1] != cb[1] and step == 1:
        return 0.4  # diagonal move
    return 0.0


# ------------------------------------------------------------------ bpm


def to_bpm(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if 0 < f < 10_000 else None  # no infinity: a page can't read an answer with one in it


def bpm_score(a: Any, b: Any, tolerance_pct: float) -> float | None:
    fa, fb = to_bpm(a), to_bpm(b)
    if not fa or not fb:
        return None
    # Allow half/double time mixes (e.g. 87 into 174).
    diff = min(abs(fb * mult - fa) / fa * 100 for mult in (0.5, 1, 2))
    if diff > tolerance_pct:
        return 0.0
    return 1.0 - diff / tolerance_pct * 0.7


# ------------------------------------------------------------------ energy

_ENERGY_RE = re.compile(r"energy\s*[:\-]?\s*(\d{1,2})", re.IGNORECASE)
_MIK_RE = re.compile(r"^\s*\d{1,2}[AB]\s*-\s*(\d{1,2})\b")


def energy_of(track: dict[str, Any]) -> int | None:
    """Energy 1-10 if known: an explicit 'energy' field, or Mixed In Key style text
    ('Energy 6', or '8A - 6') in the comment or grouping tag."""
    if track.get("energy") not in (None, ""):
        try:
            return int(track["energy"])
        except (TypeError, ValueError):
            pass
    for f in ("comment", "grouping"):
        e = _tag_energy(track.get(f) or "")
        if e is not None:
            return e
    return None


@lru_cache(maxsize=8192)
def _tag_energy(text: str) -> int | None:
    m = _ENERGY_RE.search(text) or _MIK_RE.search(text)
    return int(m.group(1)) if m and 1 <= int(m.group(1)) <= 10 else None


def energy_score(a: dict, b: dict, max_step: int) -> float | None:
    ea, eb = energy_of(a), energy_of(b)
    if ea is None or eb is None:
        return None
    d = abs(ea - eb)
    if d > max_step:
        return 0.0
    return 1.0 - d / (max_step + 1)


# ------------------------------------------------------------------ genre


def _genre_tokens(g: str | None) -> frozenset[str]:
    return _genre_set(g) if g else frozenset()


@lru_cache(maxsize=1024)
def _genre_set(g: str) -> frozenset[str]:
    return frozenset({t for t in re.split(r"[^a-z0-9]+", g.lower()) if t and t not in {"and", "music"}})


def genre_score(a: str | None, b: str | None) -> float | None:
    ta, tb = _genre_tokens(a), _genre_tokens(b)
    if not ta or not tb:
        return None
    if ta == tb:
        return 1.0
    return 0.6 if ta & tb else 0.0


# ------------------------------------------------------------------ suggest


@dataclass
class Settings:
    filters: dict[str, bool] = field(
        default_factory=lambda: {"key": True, "bpm": True, "energy": True, "genre": True}
    )
    weights: dict[str, float] = field(
        default_factory=lambda: {"key": 3.0, "bpm": 3.0, "energy": 2.0, "genre": 1.0, "style": 2.5}
    )
    use_style: bool = True  # blend in what's learned from your past sets
    history_boost: float = 2.5  # how much your sets lift a track (tuned on Max's history)
    bpm_tolerance_pct: float = 6.0
    energy_max_step: int = 2
    limit: int = 25


def score_track(playing: dict, cand: dict, s: Settings, style=None, recent: list[dict] = ()) -> dict[str, Any] | None:
    scores = {
        "key": key_score(playing.get("key"), cand.get("key")),
        "bpm": bpm_score(playing.get("bpm"), cand.get("bpm"), s.bpm_tolerance_pct),
        "energy": energy_score(playing, cand, s.energy_max_step),
        "genre": genre_score(playing.get("genre"), cand.get("genre")),
    }
    proven = style is not None and s.use_style and style.played_near(playing, cand)
    for crit, on in s.filters.items():
        if not on or (proven and crit in ("bpm", "key")):
            continue  # you've mixed these two before, so tempo and key evidently work for you
        playing_known = scores[crit] is not None or _known(playing, crit)
        if not playing_known:
            continue  # can't filter on something the playing track doesn't have
        if scores[crit] == 0.0:
            return None
        # Key and BPM decide whether a mix works at all, so an unknown one rules a track out.
        # Energy and genre are often missing (streams rarely carry them), so unknown passes.
        if scores[crit] is None and crit in ("key", "bpm"):
            return None
    reason = hist = None
    if style is not None and s.use_style:
        scores["style"], reason = style.score(playing, cand)
        hist, why = style.history(playing, cand, recent)
        if why and not style.times_followed(playing, cand):
            reason = why
    # How much key counts, and the key-move habits with it, follows how much you mix in key.
    care = style.key_care if style is not None and s.use_style else 1.0
    total = weight = 0.0
    for crit, val in scores.items():
        if crit == "style":
            if val is not None:
                total += val * s.weights["style"] * care
                weight += s.weights["style"] * care
            continue
        if val is None:
            if not _known(playing, crit):
                continue
            val = 0.6  # unknown on the candidate: neutral, so it can't outrank a confirmed match
        w = s.weights.get(crit, 1.0) * (care if crit == "key" else 1.0)
        total += val * w
        weight += w
    if not weight and not hist:
        return None  # nothing known to compare them on (an unanalysed track with no history here)
    final = total / weight if weight else 0.0
    if style is not None and s.use_style:
        final = min(1.0, final + style.pair_bonus(playing, cand))
    rank = final
    if hist:
        # What your sets say lifts a track on top of its match score, so a track your sets don't
        # know keeps the score it would have had.
        rank = final + hist * s.history_boost
        scores["history"] = hist
    return {"score": round(min(1.0, rank), 3), "rank": rank, "parts": scores, "reason": reason}


def _shown(rank: float) -> float:
    """The match % to show: the score itself up to 90%, then easing toward 100% so tracks your
    sets lift well past 1 still come out in order."""
    return rank if rank <= 0.9 else 0.9 + 0.1 * (1 - math.exp(-(rank - 0.9) / 1.2))


def _known(track: dict, crit: str) -> bool:
    if crit == "key":
        return to_camelot(track.get("key")) is not None
    if crit == "bpm":
        return to_bpm(track.get("bpm")) is not None
    if crit == "energy":
        return energy_of(track) is not None
    return bool(_genre_tokens(track.get("genre")))


def _name(t: dict) -> tuple[str, ...]:  # ignore case and spacing, e.g. a stream vs. the file
    return tuple(" ".join((t.get(k) or "").lower().split()) for k in ("title", "artist"))


def _same_path(pa: str, pb: str) -> bool:
    # Whole folder names only, so stream '123.scd' isn't taken for '9123.scd'.
    return bool(pa and pb) and (pa == pb or pa.endswith("/" + pb) or pb.endswith("/" + pa))


def _same_track(a: dict, b: dict) -> bool:
    if _same_path(norm_path(a.get("path")), norm_path(b.get("path"))):
        return True
    return bool(a.get("title")) and _name(a) == _name(b)


class _Seen:
    """Tracks to leave out, prepared once so checking a big library stays quick.
    Same answers as _same_track against each of them."""

    def __init__(self, tracks):
        self.paths = {p for p in (norm_path(t.get("path")) for t in tracks) if p}
        # Every tail of a seen path that starts after a '/', so "ends with /<candidate>" is
        # one set lookup instead of a check against each seen track.
        self.tails = {p[i + 1:] for p in self.paths for i, c in enumerate(p) if c == "/"}
        self.names = {_name(t) for t in tracks if t.get("title")}

    def __contains__(self, cand: dict) -> bool:
        return self.has(norm_path(cand.get("path")), _name(cand))

    def has(self, pc: str, name: tuple[str, ...]) -> bool:
        """The same check, from the candidate's path (norm_path) and _name, worked out once."""
        if pc and (pc in self.paths or pc in self.tails
                   or any(c == "/" and pc[i + 1:] in self.paths for i, c in enumerate(pc))):
            return True
        return name in self.names


def norm_path(p: str | None) -> str:
    """Serato stores library paths without the leading '/' or drive letter."""
    return _norm_path(p) if p else ""


@lru_cache(maxsize=65536)
def _norm_path(p: str) -> str:
    p = p.replace("\\", "/").lower()
    p = re.sub(r"^[a-z]:", "", p)
    if "/" not in p:  # a stream: history writes '_123.scd', the library '123.scd'
        return p.lstrip("_")
    return p.lstrip("/")


def suggest(
    playing: dict, library: list[dict], s: Settings, already_played: list[dict] = (), style=None
) -> list[dict]:
    out = []
    seen = _Seen(already_played)
    recent = list(already_played)[-6:]  # what's gone before tonight, for "goes with tonight's tracks"
    # The playing track's path and name, worked out once rather than for every track.
    pp = norm_path(playing.get("path"))
    pn = _name(playing) if playing.get("title") else None
    for cand in library:
        if cand.get("missing"):
            continue
        pc, cn = norm_path(cand.get("path")), _name(cand)
        if _same_path(pp, pc) or cn == pn or seen.has(pc, cn):  # same as _same_track, and `in seen`
            continue
        r = score_track(playing, cand, s, style, recent)
        if r is None:
            continue
        out.append(
            {
                "title": cand.get("title") or cand.get("path", "").rsplit("/", 1)[-1],
                "artist": cand.get("artist") or "",
                "bpm": to_bpm(cand.get("bpm")),
                "key": cand.get("key"),
                "camelot": camelot_str(cand.get("key")),
                "energy": energy_of(cand),
                "genre": cand.get("genre") or "",
                "stream": cand.get("stream"),
                "file": None if cand.get("stream") else cand.get("path"),  # what the panel drags into Serato
                "score": round(_shown(r["rank"]), 3),
                "rank": r["rank"],
                "parts": r["parts"],
                "reason": r["reason"],
            }
        )
    out.sort(key=lambda x: x.pop("rank"), reverse=True)
    return out[: s.limit]
