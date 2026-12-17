"""Turns detected sections into at most 8 hotcues: named, colored, and on Serato's pads in time order."""

from __future__ import annotations

from dataclasses import dataclass

from .analysis import BARS_PER_PHRASE, Analysis
from .cuetypes import DEFAULT_CUE_TYPES, CueType

MAX_PADS = 8


@dataclass
class PlannedCue:
    pad: int            # 0..7
    kind: str
    name: str
    color: str          # hex RGB
    time: float         # seconds, decoded audio time
    bar: int
    position_ms: int = 0  # Serato position, set by the writer's offset


@dataclass
class PlanSettings:
    max_cues: int = MAX_PADS
    fill_phrases: bool = True           # use spare pads for phrase starts
    phrase_spacing_bars: int = 16       # spacing of phrase cues (8, 16 or 32)
    cue_types: dict[str, CueType] | None = None
    skip_kinds: tuple[str, ...] = ("outro",)    # sections that get no hotcue


def plan_cues(analysis: Analysis, settings: PlanSettings | None = None) -> list[PlannedCue]:
    settings = settings or PlanSettings()
    types = settings.cue_types or DEFAULT_CUE_TYPES
    max_cues = max(1, min(MAX_PADS, settings.max_cues))

    # no Outro hotcue (Max's call: the outro gets a saved loop instead); the section still counts for spacing
    sections = [s for s in analysis.sections if s.kind not in settings.skip_kinds]
    # a cue 8 bars (32 beats) before every drop, unless another cue (often the build-up) already sits there
    if "predrop" in types:
        from .analysis import Section
        taken = {s.bar for s in sections}
        for d in [s for s in sections if s.kind == "drop"]:
            b = d.bar - 8
            if b >= 1 and b not in taken and b - 1 < len(analysis.bar_times) and analysis.bar_times[b - 1] >= 0:
                sections.append(Section("predrop", b, float(analysis.bar_times[b - 1])))
                taken.add(b)
    # one cue per bar (sections from older results, or a pre-drop that another kind already covers)
    from .analysis import dedupe_sections
    sections = dedupe_sections(sections)
    # number repeated kinds in time order: Drop 1, Drop 2 ...
    counts: dict[str, int] = {}
    for s in sections:
        counts[s.kind] = counts.get(s.kind, 0) + 1
    seen: dict[str, int] = {}
    nth: dict[int, int] = {}        # id(section) -> 1 for the first of its kind, 2 for the second ...
    for s in sections:
        seen[s.kind] = seen.get(s.kind, 0) + 1
        nth[id(s)] = seen[s.kind]
        base = types[s.kind].name
        s.label = f"{base} {seen[s.kind]}" if counts[s.kind] > 1 else base

    # keep the most important sections when there are more than pads (from the count, not the name: a name the
    # user chose can end in a digit, like "Intro1")
    def rank(s):
        return (types[s.kind].priority + (nth[id(s)] - 1) * 2.5, s.time)

    chosen = sorted(sections, key=rank)[:max_cues]

    # spare pads: phrase starts, spread out as evenly as possible
    if settings.fill_phrases and len(chosen) < max_cues:
        step = max(BARS_PER_PHRASE, settings.phrase_spacing_bars)
        taken = [s.bar for s in chosen]
        min_gap = max(8, step // 2)
        # count phrases from each section start, so a fill or a short section doesn't push them off the music
        n_bars = len(analysis.bar_times)
        starts = sorted({1} | {sec.bar for sec in analysis.sections if sec.bar >= 1})
        candidates = []
        for i, st in enumerate(starts):
            end = starts[i + 1] if i + 1 < len(starts) else n_bars + 1
            # a SoundCloud grid starts up to 7 bars before the track: no cue before 0:00
            candidates += [b for b in range(st, end, step) if b <= n_bars and analysis.bar_times[b - 1] >= -0.01]
        candidates = [b for b in candidates if all(abs(b - t) >= min_gap for t in taken)]
        while candidates and len(chosen) < max_cues:
            # farthest from every cue already placed
            b = max(candidates, key=lambda c: (min(abs(c - t) for t in taken), -c))
            taken.append(b)
            idx = b - 1
            from .analysis import Section
            chosen.append(Section("phrase", b, float(analysis.bar_times[idx]), f"{types['phrase'].name} {b}"))
            candidates = [c for c in candidates if abs(c - b) >= min_gap]

    chosen.sort(key=lambda s: s.time)
    return [
        PlannedCue(pad=i, kind=s.kind, name=s.label, color=types[s.kind].color, time=s.time, bar=s.bar)
        for i, s in enumerate(chosen)
    ]


@dataclass
class PlannedLoop:
    kind: str           # intro or outro
    name: str
    time: float         # start, seconds, decoded audio time
    end: float
    bar: int


def plan_loops(analysis: Analysis, intro_bars: int = 8, outro_bars: int = 8) -> list[PlannedLoop]:
    """Saved loops for mixing: one on the intro, one on the outro, each a whole number of bars on the grid.

    The intro loop starts at the intro (the first downbeat with music). The outro loop starts at the outro; a
    track with no outro section gets it on the last phrase start that still has the whole loop before the end."""
    bars = [float(t) for t in analysis.bar_times]
    n = len(bars)
    out: list[PlannedLoop] = []

    def bar_end(i: int, k: int) -> float | None:
        """End of a loop of k bars starting at bar index i (0-based)."""
        if i + k < n:
            return bars[i + k]
        if n >= 2:
            # past the last listed bar: carry on at the last bar's length
            step = bars[-1] - bars[-2]
            end = bars[-1] + (i + k - (n - 1)) * step
            return end if end <= analysis.duration + 1e-3 else None
        return None

    def add(kind: str, name: str, i: int, k: int):
        if k <= 0 or not 0 <= i < n or bars[i] < -1e-3:
            return
        end = bar_end(i, k)
        if end is None or end > analysis.duration + 1e-3:
            return
        out.append(PlannedLoop(kind, name, max(0.0, bars[i]), end, i + 1))

    intro = next((s for s in analysis.sections if s.kind == "intro"), None)
    if intro_bars and intro is not None:
        i = max(0, intro.bar - 1)
        # the intro cue can sit a beat or two into its bar (music starts late); the loop starts where the cue is
        k = intro_bars
        end = bar_end(i, k)
        if end is not None:
            start = float(intro.time)
            length = end - bars[i]
            if start + length <= analysis.duration + 1e-3:
                out.append(PlannedLoop("intro", "Intro loop", max(0.0, start), max(0.0, start) + length, i + 1))
    if outro_bars:
        outro = next((s for s in analysis.sections if s.kind == "outro"), None)
        if outro is not None:
            add("outro", "Outro loop", outro.bar - 1, outro_bars)
        else:
            phrases = [b - 1 for b in analysis.phrase_bars if bar_end(b - 1, outro_bars) is not None]
            last_drop = max((s.time for s in analysis.sections if s.kind == "drop"), default=-1.0)
            phrases = [i for i in phrases if 0 <= i < n and bars[i] > last_drop]
            if phrases:
                add("outro", "Outro loop", phrases[-1], outro_bars)
    # two loops never overlap (a very short track)
    if len(out) == 2 and out[1].time < out[0].end - 1e-3:
        out.pop()
    return out
