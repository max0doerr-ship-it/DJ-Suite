"""Practice stats: what you actually play, and where your library is thin.

Everything comes from Serato's history (each session file is a set you played) and the
library. A history entry often lacks the key, genre or energy tag, so each one borrows
what's missing from the library copy of the same track.

Gaps compare what you play with what you have: a favourite key whose neighbours on the
Camelot wheel have few tracks, a tempo or genre you play a lot but own little of, tracks
Serato hasn't analysed yet, and tracks you've never played.
"""

from __future__ import annotations

import datetime as _dt
from collections import Counter
from typing import Any

from .learning import track_id
from .matching import _genre_tokens, camelot_str, energy_of, norm_path, to_bpm, to_camelot

PERIODS = {"all": None, "90d": 90}  # plus "last": the latest set
BPM_BIN = 4  # tempo ranges are 4 BPM wide, e.g. 124-128
MIN_PLAYS = 5  # fewer plays than this is too little to talk about habits


def _played(session: list[dict]) -> list[dict]:
    """Tracks actually played in a set; if Serato marked none, everything loaded.

    Serato often logs one play as two or three entries in a row (seen in real SoundCloud
    sessions, at the same second), so a repeat of the track just before it within a minute
    counts once."""
    out: list[dict] = []
    for e in [e for e in session if e.get("played")] or list(session):
        if out and track_id(out[-1]) and track_id(out[-1]) == track_id(e):
            a, b = _when(out[-1]), _when(e)
            if a is None or b is None or abs((b - a).total_seconds()) < 60:
                continue
        out.append(e)
    return out


def _when(e: dict) -> _dt.datetime | None:
    t = e.get("start_time")
    return t if isinstance(t, _dt.datetime) else None


def _bin(bpm: float) -> int:
    return int(bpm // BPM_BIN * BPM_BIN)


_GENRE_NAMES: dict[str, str] = {}


def _genre(t: dict) -> str | None:
    """Genre counted case-insensitively; shown as first seen ('deep house' -> 'Deep House')."""
    g = " ".join((t.get("genre") or "").split())
    if not _genre_tokens(g):
        return None
    _GENRE_NAMES.setdefault(g.lower(), g.title() if g.islower() else g)
    return g.lower()


def _neighbours(c: tuple[int, str]) -> list[tuple[int, str]]:
    n, letter = c
    return [((n % 12) + 1, letter), ((n - 2) % 12 + 1, letter), (n, "B" if letter == "A" else "A")]


def _share(counter: Counter, key: Any) -> float:
    total = sum(counter.values())
    return counter[key] / total if total else 0.0


def _brief(t: dict, **extra: Any) -> dict[str, Any]:
    return {
        "title": t.get("title") or str(t.get("path", "")).replace("\\", "/").rsplit("/", 1)[-1],
        "artist": t.get("artist") or "",
        "bpm": to_bpm(t.get("bpm")),
        "camelot": camelot_str(t.get("key")),
        "key": t.get("key"),
        "stream": t.get("stream"),
        **extra,
    }


def build(
    library: list[dict],
    sessions: list[list[dict]],
    period: str = "all",
    now: _dt.datetime | None = None,
) -> dict[str, Any]:
    now = now or _dt.datetime.now()
    library = [t for t in library if not t.get("missing")]
    by_path = {norm_path(t.get("path")): t for t in library if t.get("path")}
    by_name = {track_id(t): t for t in library}

    def enrich(e: dict) -> dict:
        lib = by_path.get(norm_path(e.get("path"))) or by_name.get(track_id(e))
        if not lib:
            return e
        merged = dict(lib)
        merged.update({k: v for k, v in e.items() if v not in (None, "", 0)})
        return merged

    sets = [[enrich(e) for e in _played(s)] for s in sessions if s]
    sets = [s for s in sets if s]
    every_play = [e for s in sets for e in s]

    if period == "last":
        chosen = sets[-1:] if sets else []
    elif PERIODS.get(period):
        cutoff = now - _dt.timedelta(days=PERIODS[period])
        chosen = [[e for e in s if (_when(e) or _dt.datetime.min) >= cutoff] for s in sets]
        chosen = [s for s in chosen if s]
    else:
        chosen = sets
    plays = [e for s in chosen for e in s]

    # ---------------------------------------------------------------- what you play
    keys, bpms, genres, energies = Counter(), Counter(), Counter(), Counter()
    times: Counter = Counter()
    sample: dict[str, dict] = {}
    for e in plays:
        if c := camelot_str(e.get("key")):
            keys[c] += 1
        if b := to_bpm(e.get("bpm")):
            bpms[_bin(b)] += 1
        if g := _genre(e):
            genres[g] += 1
        if (en := energy_of(e)) is not None:
            energies[en] += 1
        tid = track_id(e)
        if tid:
            times[tid] += 1
            sample[tid] = e

    # ---------------------------------------------------------------- what you have
    lib_keys, lib_bpms, lib_genres = Counter(), Counter(), Counter()
    for t in library:
        if c := camelot_str(t.get("key")):
            lib_keys[c] += 1
        if b := to_bpm(t.get("bpm")):
            lib_bpms[_bin(b)] += 1
        if g := _genre(t):
            lib_genres[g] += 1

    ever_played = {track_id(e) for e in every_play} | {norm_path(e.get("path")) for e in every_play}
    files = [t for t in library if not t.get("stream")]
    unplayed = [t for t in files if track_id(t) not in ever_played and norm_path(t.get("path")) not in ever_played]
    unanalysed = [t for t in files if not to_camelot(t.get("key")) or not to_bpm(t.get("bpm"))]

    # Favourites you've drifted away from: played 3+ times, but not in the last 60 days.
    last_seen: dict[str, _dt.datetime] = {}
    all_times: Counter = Counter()
    for e in every_play:
        tid = track_id(e)
        all_times[tid] += 1
        sample.setdefault(tid, e)
        if (w := _when(e)) and (tid not in last_seen or w > last_seen[tid]):
            last_seen[tid] = w
    lately = now - _dt.timedelta(days=60)
    forgotten = sorted(
        (tid for tid, n in all_times.items() if n >= 3 and tid in last_seen and last_seen[tid] < lately),
        key=lambda tid: (-all_times[tid], last_seen[tid]),
    )[:5]

    return {
        "period": period,
        "sets": len(chosen),
        "plays": len(plays),
        "unique": len(times),
        "library": len(files),
        "played_share": round(1 - len(unplayed) / len(files), 3) if files else None,
        "keys": [{"camelot": k, "plays": n, "library": lib_keys[k]} for k, n in keys.most_common()],
        "library_keys": dict(lib_keys),
        "bpm": [
            {"from": b, "to": b + BPM_BIN, "plays": bpms[b], "library": lib_bpms[b],
             "share": round(_share(bpms, b), 3), "library_share": round(_share(lib_bpms, b), 3)}
            for b in _bpm_range(bpms, lib_bpms)
        ],
        "genres": [
            {"genre": _GENRE_NAMES.get(g, g), "plays": n, "share": round(n / sum(genres.values()), 3), "library_share": round(_share(lib_genres, g), 3)}
            for g, n in genres.most_common(6)
            if n / sum(genres.values()) >= 0.01
        ],
        "energy": [{"level": lv, "plays": energies[lv]} for lv in range(1, 11)] if sum(energies.values()) >= MIN_PLAYS else [],
        "top_tracks": [_brief(sample[tid], plays=n) for tid, n in times.most_common(5) if n > 1],
        "forgotten": [
            _brief(sample[tid], plays=all_times[tid], last=last_seen[tid].strftime("%b %Y")) for tid in forgotten
        ],
        "gaps": gaps(keys, bpms, genres, lib_keys, lib_bpms, lib_genres, len(unplayed), len(files), len(unanalysed)),
    }


def _bpm_range(bpms: Counter, lib_bpms: Counter) -> list[int]:
    """The tempo bins worth drawing: around what you play, or the library if no plays."""
    src = bpms or lib_bpms
    if not src:
        return []
    total = sum(src.values())
    # Trim stray outliers (a 60 BPM intro, a 200 BPM edit) so the chart stays readable.
    kept = [b for b in src if src[b] / total >= 0.02] or list(src)
    return list(range(min(kept), max(kept) + BPM_BIN, BPM_BIN))


def gaps(keys, bpms, genres, lib_keys, lib_bpms, lib_genres, unplayed, files, unanalysed) -> list[dict[str, str]]:
    """Plain-language notes on where the library is thin compared with how you play."""
    out: list[dict[str, str]] = []
    plays = sum(keys.values())
    if plays >= MIN_PLAYS and lib_keys:
        avg = sum(lib_keys.values()) / 24
        seen = set()
        for fav, _ in keys.most_common(3):
            c = to_camelot(fav)
            for nb in _neighbours(c):
                name = f"{nb[0]}{nb[1]}"
                have = lib_keys[name]
                if name in seen or keys[name] > keys[fav] or have >= max(4, avg * 0.6):
                    continue
                seen.add(name)
                out.append({
                    "kind": "key",
                    "title": f"Few tracks in {name}",
                    "text": f"You play a lot in {fav}, and {name} is right next to it on the wheel, "
                            f"but you only have {have} track{'' if have == 1 else 's'} there. More {name} gives you more ways out of {fav}.",
                })
                if len([g for g in out if g["kind"] == "key"]) >= 2:
                    break
            if len([g for g in out if g["kind"] == "key"]) >= 2:
                break

    total = sum(bpms.values())
    if total >= MIN_PLAYS and lib_bpms:
        for b, n in bpms.most_common(2):
            play_share, lib_share = n / total, _share(lib_bpms, b)
            if play_share >= 0.2 and lib_share < play_share / 2:
                out.append({
                    "kind": "bpm",
                    "title": f"Short on {b}–{b + BPM_BIN} BPM",
                    "text": f"{round(play_share * 100)}% of what you play is {b}–{b + BPM_BIN} BPM, "
                            f"but only {round(lib_share * 100)}% of your library is.",
                })

    total = sum(genres.values())
    if total >= MIN_PLAYS and lib_genres:
        for g, n in genres.most_common(2):
            play_share, lib_share = n / total, _share(lib_genres, g)
            if play_share >= 0.2 and lib_share < play_share / 2:
                g = _GENRE_NAMES.get(g, g)
                out.append({
                    "kind": "genre",
                    "title": f"Room for more {g}",
                    "text": f"{g} is {round(play_share * 100)}% of what you play, "
                            f"but only {round(lib_share * 100)}% of your library.",
                })

    if unanalysed:
        out.append({
            "kind": "tags",
            "title": f"{unanalysed:,} track{'' if unanalysed == 1 else 's'} without key or BPM",
            "text": "Segue can't suggest these yet. Select them in Serato and press Analyze Files to fix it.",
        })
    if files and unplayed / files >= 0.3:
        out.append({
            "kind": "unplayed",
            "title": f"{unplayed:,} tracks never played",
            "text": f"That's {round(unplayed / files * 100)}% of your library. Set prep can build a set from a crate of them.",
        })
    return out
