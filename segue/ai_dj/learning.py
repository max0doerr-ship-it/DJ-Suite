"""Learns how you mix from your own past sets.

Every Serato session file is a set you played. Each pair of tracks played back to back is
a transition you chose. From those transitions this learns:

- which tracks you've actually followed which (strongest signal: you've done it before),
- how you like to move around the key wheel (some DJs stay in key, some jump +2),
- how big a BPM jump you usually make,
- how much you shift energy.

A candidate gets a "your style" score for how closely its move matches your habits, and
a bonus on top if you've played that exact transition before.

It also learns which tracks belong together in your sets: what you play right before and
after a track, which tracks share sets, what's in your recent sets, and what goes with the
last few tracks tonight. Recent sets count more than old ones. Replaying Max's own history,
this is what predicts the track he actually plays next; key and energy barely do.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any

from .matching import energy_of, key_score, norm_path, to_bpm, to_camelot

MIN_TRANSITIONS = 8  # below this there isn't enough history to say anything about style
HALF_LIFE = 10  # sets: a set this many sets ago counts half as much as the latest one
NEAR = 5  # tracks either side of a track in a set that count as "played near it"


def track_id(t: dict) -> str:
    title = (t.get("title") or "").strip().lower()
    if title:
        return title + "\0" + (t.get("artist") or "").strip().lower()
    return norm_path(t.get("path"))


def key_move(a: dict, b: dict) -> str | None:
    ca, cb = to_camelot(a.get("key")), to_camelot(b.get("key"))
    if not ca or not cb:
        return None
    step = (cb[0] - ca[0]) % 12  # 1 = clockwise, 11 = anticlockwise
    if ca == cb:
        return "same key"
    if ca[1] == cb[1] and step in (1, 11):
        return "one step"
    if ca[0] == cb[0]:
        return "major/minor swap"
    if ca[1] == cb[1] and step in (2, 10):
        return "two steps"
    if ca[1] != cb[1] and step in (1, 11):
        return "diagonal"
    return "key clash"


def bpm_jump(a: dict, b: dict) -> str | None:
    fa, fb = to_bpm(a.get("bpm")), to_bpm(b.get("bpm"))
    if not fa or not fb:
        return None
    pct = min(abs(fb * m - fa) / fa * 100 for m in (0.5, 1, 2))
    if pct < 1.5:
        return "same tempo"
    if pct < 4:
        return "small tempo change"
    if pct < 8:
        return "medium tempo change"
    return "big tempo change"


def energy_shift(a: dict, b: dict) -> str | None:
    ea, eb = energy_of(a), energy_of(b)
    if ea is None or eb is None:
        return None
    d = eb - ea
    return "energy up" if d > 0 else "energy down" if d < 0 else "energy level"


_PHRASE = {
    "one step": "one key step",
    "two steps": "+2 key jump",
    "diagonal": "diagonal key move",
    "major/minor swap": "major/minor swap",
    "energy up": "energy lift",
    "energy down": "energy drop",
    "energy level": "steady energy",
}

_ROUGH = {"key clash", "big tempo change"}

_ASPECTS = {"key": key_move, "bpm": bpm_jump, "energy": energy_shift}


def _key_care(in_key: int, keyed: int, key_use: Counter) -> float:
    """0.25..1: how much you mix in key, from how much more often your transitions are in key
    than two of your tracks picked at random would be. A DJ who always mixes in key gets 1;
    Max's sets are in key barely more often than chance, so key counts for little for him."""
    total = sum(key_use.values())
    if keyed < 30 or not total:
        return 1.0  # not enough to tell: assume key matters
    chance = sum(
        ca * cb for a, ca in key_use.items() for b, cb in key_use.items()
        if key_score(f"{a[0]}{a[1]}", f"{b[0]}{b[1]}") >= 0.85
    ) / total ** 2
    lift = (in_key / keyed) / chance if chance else 1.0
    return round(min(1.0, max(0.25, (lift - 1) / 1.5)), 2)


class StyleModel:
    SCALE = 5.0  # how fast the history score saturates (tuned on Max's sets)
    def __init__(self, sessions: list[list[dict[str, Any]]]):
        self.follows: dict[str, Counter] = defaultdict(Counter)
        self.habits: dict[str, Counter] = {k: Counter() for k in _ASPECTS}
        self.transitions = 0
        self.sets = 0
        in_key = keyed = 0  # your transitions where both keys are known, and how many were in key
        key_use = Counter()  # how often each key comes up in your sets
        # Recent-weighted: what came right after a track, what was played near it, which sets
        # it was in, and the last set it was in.
        self.next_w: dict[str, Counter] = defaultdict(Counter)
        self.near: dict[str, Counter] = defaultdict(Counter)
        self.in_sets: dict[str, set[int]] = defaultdict(set)
        self.last_set: dict[str, int] = {}
        sets = []
        for session in sessions:
            played = sorted(
                (e for e in session if e.get("played")),
                key=lambda e: str(e.get("start_time") or ""),
            )
            if len(played) >= 2:
                self.sets += 1
            ids = []
            for a, b in zip(played, played[1:]):
                ia, ib = track_id(a), track_id(b)
                if not ia or not ib or ia == ib:
                    continue
                self.transitions += 1
                self.follows[ia][ib] += 1
                k = key_score(a.get("key"), b.get("key"))
                if k is not None:
                    keyed += 1
                    in_key += k >= 0.85
                for name, fn in _ASPECTS.items():
                    move = fn(a, b)
                    if move:
                        self.habits[name][move] += 1
            # One entry per play: Serato often logs a play two or three times in a row.
            for e in played:
                i = track_id(e)
                if i and (not ids or ids[-1] != i):
                    ids.append(i)
                    c = to_camelot(e.get("key"))
                    if c:
                        key_use[c] += 1
            if ids:
                sets.append(ids)
        self.set_count = len(sets)
        self.key_care = _key_care(in_key, keyed, key_use)
        for n, ids in enumerate(sets):
            w = 0.5 ** ((len(sets) - 1 - n) / HALF_LIFE)
            for i, a in enumerate(ids):
                self.in_sets[a].add(n)
                self.last_set[a] = n
                if i + 1 < len(ids):
                    self.next_w[a][ids[i + 1]] += w
                for d in range(1, NEAR + 1):
                    if i + d < len(ids):
                        self.near[a][ids[i + d]] += w / d
                        self.near[ids[i + d]][a] += w / d / 2  # played before it: counts, less

    def knows(self, track: dict) -> bool:
        """Whether this track is in any of your past sets."""
        return track_id(track) in self.in_sets

    def played_near(self, playing: dict, cand: dict) -> bool:
        """Whether you've played this track within a few tracks of the playing one before."""
        around = self.near.get(track_id(playing))
        return bool(around) and track_id(cand) in around

    def history(self, playing: dict, cand: dict, recent: list[dict] = ()) -> tuple[float | None, str | None]:
        """(0..1 how much your sets say this track goes next, short reason) or (None, None)
        when there's no history at all. Weights come from replaying Max's own sets."""
        if not self.set_count:
            return None, None
        ip, ic = track_id(playing), track_id(cand)
        if ic not in self.in_sets:
            return 0.0, None  # never in a set of yours: nothing to say (and set prep asks a lot)
        after = self.next_w.get(ip)
        nxt = after.get(ic, 0.0) if after else 0.0
        around = self.near.get(ip)
        near = around.get(ic, 0.0) if around else 0.0
        sa, sc = self.in_sets.get(ip), self.in_sets.get(ic)
        shared = len(sa & sc) / math.sqrt(len(sa) * len(sc)) if sa and sc else 0.0
        tonight = 0.0
        for t in recent:
            it = track_id(t)
            if it != ip and it in self.near:
                tonight += self.near[it].get(ic, 0.0)
        last = self.last_set.get(ic)
        fresh = math.exp(-(self.set_count - 1 - last) / 3) if last is not None else 0.0
        z = (0.9 * math.log1p(nxt) + 1.6 * math.log1p(near) + 2.0 * shared
             + 1.4 * math.log1p(tonight) + 2.4 * fresh)
        reason = None
        if near >= 0.5 or shared >= 0.3:
            reason = "Often in your sets with this"
        elif tonight >= 0.5:
            reason = "Goes with tonight's tracks"
        elif fresh >= 0.7:
            reason = "In your recent sets"
        return round(1 - math.exp(-z / self.SCALE), 3), reason

    @property
    def has_style(self) -> bool:
        return self.transitions >= MIN_TRANSITIONS

    def times_followed(self, playing: dict, cand: dict) -> int:
        after = self.follows.get(track_id(playing))
        return after.get(track_id(cand), 0) if after else 0

    def _habit_fit(self, aspect: str, move: str | None) -> float | None:
        counts = self.habits[aspect]
        total = sum(counts.values())
        if move is None or total < MIN_TRANSITIONS:
            return None
        # Clashing keys and big tempo jumps are never something to aim for, even when they're
        # common in your sets (they are for many DJs who don't mix in key yet).
        if move in _ROUGH:
            return 0.0
        # Relative to your most common smooth move, so your favourite one scores 1.0.
        best = max((c for m, c in counts.items() if m not in _ROUGH), default=0)
        return counts[move] / best if best else None

    def score(self, playing: dict, cand: dict) -> tuple[float | None, str | None]:
        """(0..1 style score, short reason to show) or (None, None) without enough history."""
        n = self.times_followed(playing, cand)
        pair_reason = (f"You've played this next {n}×" if n > 1 else "You've played this next before") if n else None
        if not self.has_style:
            return None, pair_reason
        fits = {a: self._habit_fit(a, fn(playing, cand)) for a, fn in _ASPECTS.items()}
        known = {a: f for a, f in fits.items() if f is not None}
        if not known:
            return None, pair_reason
        value = sum(known.values()) / len(known)
        best = max(known, key=known.get)
        reason = None
        move = _ASPECTS[best](playing, cand)
        if known[best] >= 0.75 and move not in ("key clash", "big tempo change"):
            reason = f"Your usual: {_PHRASE.get(move, move)}"
        return round(value, 3), pair_reason or reason

    def pair_bonus(self, playing: dict, cand: dict) -> float:
        """Extra score for a transition you've actually played: +0.08 per time, up to +0.15."""
        return min(0.15, 0.08 * self.times_followed(playing, cand))

    def summary(self) -> dict[str, Any]:
        def top(aspect: str) -> list[tuple[str, int]]:
            total = sum(self.habits[aspect].values())
            return [(m, round(c * 100 / total)) for m, c in self.habits[aspect].most_common(3)] if total else []

        return {
            "sets": self.sets,
            "transitions": self.transitions,
            "key_moves": top("key"),
            "bpm_jumps": top("bpm"),
            "energy_shifts": top("energy"),
        }
