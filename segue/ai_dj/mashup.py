"""Mashup finder: tracks that can play on top of the one that's loaded, not after it.

Two tracks playing at once need a tighter key match than a transition, and they need
room for each other: an acapella over an instrumental works, two vocals fight. So each
track gets a role from its title, comment or grouping tag:

- "vocal": acapellas ("Acapella", "A Cappella", "Acap", "Vocals Only", "Vox Only")
- "instrumental": instrumentals, dubs, beats and drum tools ("Instrumental", "Dub Mix",
  "Drum Tool", "Beat Only", "No Vocals")
- "full": everything else

Keys must be the same, relative major/minor, or one step round the Camelot wheel. If
they aren't, Serato's key shift (Pitch 'n Time, in semitones) can often fix it, so a
shift of one or two semitones on the other track is suggested instead, scored lower.
BPM uses the same tolerance as suggestions, with half and double time. Energy, genre
and style don't apply: they're about what comes next, not what plays together.

A track is never paired with its own acapella or instrumental, since that's just the
original song again.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

from .matching import _Seen, _same_track, camelot_str, energy_of, to_bpm, to_camelot

_VOCAL = re.compile(
    r"\b(a[\s-]?cap+el+a|acap|acc?apel+a|(?:vocals?|vox)[\s-]+only|vocal\s+stem|vox\s+stem)\b", re.IGNORECASE
)
_INSTRUMENTAL = re.compile(
    r"\b(instrumental|inst|(?:drum|beat|perc(?:ussion)?|dj)\s+tool|(?:drums?|beat)\s+only|"
    r"no\s+vocals?|without\s+vocals?|beat\s+stem|instr?\s+stem|dub\s+(?:mix|version|edit))\b",
    re.IGNORECASE,
)
# Words that are only a version marker inside brackets or after " - ", so "Dub Be Good To Me"
# or a band called Tool stay full tracks.
_VERSION_ONLY = re.compile(r"\b(dub|tool|beats?|drums)\b", re.IGNORECASE)


def _version_part(name: str) -> str:
    """'Song (Dub) [Tool]' -> 'Dub Tool'; 'Song - Dub' -> 'Dub'."""
    parts = re.findall(r"[\(\[]([^\)\]]*)[\)\]]", name)
    if " - " in name:
        parts.append(name.split(" - ", 1)[1])
    return " ".join(parts)


ROLE_LABEL = {"vocal": "Acapella", "instrumental": "Instrumental", "full": "Full track"}

# How well two roles share the floor. Missing pairs (two vocals) are left out.
_ROLE_FIT = {
    frozenset(("vocal", "instrumental")): 1.0,
    frozenset(("vocal", "full")): 0.65,  # ride the acapella over the full track's breakdowns
    frozenset(("instrumental",)): 0.6,  # layer two beats
    frozenset(("instrumental", "full")): 0.45,
    frozenset(("full",)): 0.3,  # needs EQ work, so only shown when keys and tempo line up
}
_KEY_FIT = {"same key": 1.0, "relative key": 0.9, "next key": 0.6}
_SHIFT_FIT = {1: 0.75, 2: 0.55}  # same/relative key after shifting this many semitones
_WEIGHTS = {"role": 0.35, "key": 0.4, "bpm": 0.25}
FULL_PAIR_MIN = 0.85  # two full tracks only when key and BPM both fit this well


def role_of(track: dict[str, Any]) -> str:
    """'vocal', 'instrumental' or 'full', from what's written on the track."""
    name = (track.get("title") or "") or str(track.get("path") or "").replace("\\", "/").rsplit("/", 1)[-1]
    text = " ".join(str(track.get(f) or "") for f in ("comment", "grouping"))
    return _role(name, text)


@lru_cache(maxsize=65536)
def _role(name: str, text: str) -> str:
    """role_of's answer, remembered: the mashup tab asks it of the whole library on every new track."""
    for source in (name, text):  # the title wins over a stray word in a comment
        if _VOCAL.search(source):
            return "vocal"
        if _INSTRUMENTAL.search(source):
            return "instrumental"
    if _VERSION_ONLY.search(_version_part(name)):
        return "instrumental"
    return "full"


def _base_title(track: dict) -> str:
    """The song name without any version: 'Song (Acapella)' and 'Song - Dub Mix' -> 'song'."""
    t = (track.get("title") or "").lower()
    t = re.sub(r"[\(\[].*?[\)\]]", " ", t)
    t = re.split(r"\s+-\s+", t)[0]
    return " ".join(re.findall(r"[a-z0-9]+", t))


def _same_song(a: dict, b: dict) -> bool:
    ba, bb = _base_title(a), _base_title(b)
    if not ba or ba != bb:
        return False
    aa, ab = (a.get("artist") or "").lower().strip(), (b.get("artist") or "").lower().strip()
    return not aa or not ab or aa == ab


def _key_relation(ca: tuple[int, str], cb: tuple[int, str]) -> str | None:
    if ca == cb:
        return "same key"
    if ca[0] == cb[0]:
        return "relative key"
    step = (cb[0] - ca[0]) % 12
    if ca[1] == cb[1] and min(step, 12 - step) == 1:
        return "next key"
    return None


def key_fit(a: str | None, b: str | None) -> tuple[float, str, int] | None:
    """How well b's key sits on top of a's: (score, what, semitones to shift b).

    One semitone up moves 7 steps round the Camelot wheel, in the same letter."""
    ca, cb = to_camelot(a), to_camelot(b)
    if not ca or not cb:
        return None
    best = None
    rel = _key_relation(ca, cb)
    if rel:
        best = (_KEY_FIT[rel], rel, 0)
    for shift in (1, -1, 2, -2):
        shifted = ((cb[0] - 1 + 7 * shift) % 12 + 1, cb[1])
        rel = _key_relation(ca, shifted)
        if rel in ("same key", "relative key"):
            score = _SHIFT_FIT[abs(shift)] * _KEY_FIT[rel]
            if not best or score > best[0]:
                best = (round(score, 3), rel, shift)
    return best


def bpm_fit(a: Any, b: Any, tolerance_pct: float) -> tuple[float, float] | None:
    """(score, BPM to play b at so it locks to a), allowing half and double time."""
    fa, fb = to_bpm(a), to_bpm(b)
    if not fa or not fb:
        return None
    mult = min((0.5, 1, 2), key=lambda m: abs(fb * m - fa))
    diff = abs(fb * mult - fa) / fa * 100
    if diff > tolerance_pct:
        return None
    return 1.0 - diff / tolerance_pct * 0.6, fa / mult


def _how(playing_role: str, role: str, key: tuple, bpm_b: float, play_at: float) -> str:
    """Short hint for the panel, e.g. 'Vocal on top · key shift −1 · +3.3%'."""
    if role == "vocal":
        bits = ["Vocal on top"]
    elif playing_role == "vocal":
        bits = ["Under your vocal"]
    elif role == playing_role == "instrumental":
        bits = ["Layer the beats"]
    elif role == "instrumental":
        bits = ["Beat underneath"]
    elif playing_role == "instrumental":
        bits = ["Over your beat"]
    else:
        bits = ["Blend with EQ"]
    _, what, shift = key
    bits.append(f"key shift {'+' if shift > 0 else '−'}{abs(shift)}" if shift else what)
    pct = (play_at - bpm_b) / bpm_b * 100
    if abs(pct) >= 0.5:
        bits.append(f"{'+' if pct > 0 else '−'}{abs(pct):.1f}%")
    return " · ".join(bits)


def score_pair(playing: dict, cand: dict, tolerance_pct: float = 6.0) -> dict[str, Any] | None:
    # Key and tempo first: they're quick and rule out most of a library.
    key = key_fit(playing.get("key"), cand.get("key"))
    if not key:
        return None
    bpm = bpm_fit(playing.get("bpm"), cand.get("bpm"), tolerance_pct)
    if not bpm:
        return None
    pr, cr = role_of(playing), role_of(cand)
    role = _ROLE_FIT.get(frozenset((pr, cr)))
    if role is None or _same_song(playing, cand):
        return None
    if pr == cr == "full" and (key[0] < FULL_PAIR_MIN or bpm[0] < FULL_PAIR_MIN or key[2]):
        return None
    score = role * _WEIGHTS["role"] + key[0] * _WEIGHTS["key"] + bpm[0] * _WEIGHTS["bpm"]
    return {
        "score": round(score, 3),
        "role": cr,
        "key_shift": key[2],
        "play_bpm": round(bpm[1], 1),
        "how": _how(pr, cr, key, to_bpm(cand.get("bpm")), bpm[1]),
    }


def find_mashups(
    playing: dict, library: list[dict], on_decks: list[dict] = (), tolerance_pct: float = 6.0, limit: int = 25
) -> list[dict]:
    """Best tracks to play on top of `playing`. Played-earlier tracks are allowed (a familiar
    hook over a new beat is half the point); the tracks on the decks aren't."""
    out = []
    decks = _Seen(on_decks)  # same answers as _same_track against each deck, prepared once
    for cand in library:
        if cand.get("missing") or _same_track(playing, cand):
            continue
        r = score_pair(playing, cand, tolerance_pct)
        if r is not None and cand in decks:
            continue
        if r is None:
            continue
        out.append(
            {
                "title": cand.get("title") or str(cand.get("path", "")).rsplit("/", 1)[-1],
                "artist": cand.get("artist") or "",
                "bpm": to_bpm(cand.get("bpm")),
                "key": cand.get("key"),
                "camelot": camelot_str(cand.get("key")),
                "energy": energy_of(cand),
                "genre": cand.get("genre") or "",
                "stream": cand.get("stream"),
                "file": None if cand.get("stream") else cand.get("path"),
                **r,
                # Only tag the role when the title doesn't already say it (e.g. it came from a comment).
                "role_label": "" if role_of({"title": cand.get("title")}) == r["role"] else ROLE_LABEL[r["role"]],
            }
        )
    out.sort(key=lambda x: x["score"], reverse=True)
    return out[:limit]


def library_roles(library: list[dict]) -> dict[str, int]:
    """How many acapellas and instrumentals the library has, for the panel's hint."""
    counts = {"vocal": 0, "instrumental": 0}
    for t in library:
        r = role_of(t)
        if r in counts:
            counts[r] += 1
    return counts
