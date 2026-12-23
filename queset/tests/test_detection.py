"""Detection checks on synthesized tracks with known structure."""

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from synth import HOUSE, HOUSE_EXPECTED, SR, make_track  # noqa: E402
from queset.analysis import analyze  # noqa: E402
from queset.audio import ANALYSIS_SR, DecodedAudio  # noqa: E402


def to_audio(x):
    from scipy.signal import resample_poly
    y = resample_poly(x, 1, 2).astype(np.float32)   # 44.1k -> 22.05k
    return DecodedAudio(y, ANALYSIS_SR, SR, "pcm")


EDM = [
    (16, {"kick", "hat", "bass"}),                          # intro 1
    (16, {"pad", "hat"}),                                   # breakdown 17
    (16, {"pad", "snareroll", "riser"}),                    # build 33
    (32, {"kick", "hat", "bass", "clap", "chords"}),        # drop 49
    (16, {"pad"}),                                          # breakdown 81
    (8, {"pad", "snareroll", "riser"}),                     # build 97
    (32, {"kick", "hat", "bass", "clap", "chords"}),        # drop 105
    (16, {"kick", "hat"}),                                  # outro 137
]
EDM_EXPECTED = {"intro": [1], "breakdown": [17, 81], "build": [33, 97], "drop": [49, 105], "outro": [137]}

CASES = [
    ("house124", HOUSE, HOUSE_EXPECTED, 124.0, 0.15),
    ("house120_late", HOUSE, HOUSE_EXPECTED, 120.0, 0.83),
    ("house128_tight", HOUSE, HOUSE_EXPECTED, 128.0, 0.0),
    ("edm128", EDM, EDM_EXPECTED, 128.0, 0.31),
    ("edm150", EDM, EDM_EXPECTED, 150.0, 0.05),
]


@pytest.mark.parametrize("name,structure,expected,bpm,lead", CASES, ids=[c[0] for c in CASES])
def test_structure(name, structure, expected, bpm, lead):
    x, starts, beat = make_track(bpm=bpm, structure=structure, lead_in=lead, seed=sum(map(ord, name)))
    a = analyze(to_audio(x))
    assert abs(a.bpm - bpm) < 0.05
    off = (a.first_beat - lead) % a.beat_period
    assert min(off, a.beat_period - off) < 0.006
    got = {}
    for s in a.sections:
        got.setdefault(s.kind, []).append(s.bar)
    assert got == expected, (name, got)
    intro = [s for s in a.sections if s.kind == "intro"][0]
    assert abs(intro.time - lead) < 0.006


def _noisy(x, seed):
    """Realism: noise floor, a wandering mid-range 'vocal' that comes and goes, slow gain changes."""
    rng = np.random.default_rng(seed)
    t = np.arange(len(x)) / SR
    voc = 0.05 * np.sin(2 * np.pi * (440 + 20 * np.sin(2 * np.pi * 5 * t)) * t) * (np.sin(2 * np.pi * t / 37) > 0.3)
    x = x + voc + 0.01 * rng.standard_normal(len(x))
    return (x * (1 + 0.1 * np.sin(2 * np.pi * t / 23))).astype(np.float32)


NOISY = [(i, (HOUSE, HOUSE_EXPECTED) if i % 2 == 0 else (EDM, EDM_EXPECTED), bpm, lead)
         for i, (bpm, lead) in enumerate([(128.5, 0.97), (130.5, 0.65), (140.0, 0.56), (126.0, 0.24), (125.5, 0.16),
                                          (124.5, 0.37), (118.0, 0.91), (122.0, 1.15)])]


@pytest.mark.parametrize("seed,case,bpm,lead", NOISY, ids=[f"noisy{n[0]}" for n in NOISY])
def test_structure_noisy(seed, case, bpm, lead):
    structure, expected = case
    x, _, _ = make_track(bpm=bpm, structure=structure, lead_in=lead, seed=seed)
    a = analyze(to_audio(_noisy(x, seed)))
    assert abs(a.bpm - bpm) < 0.05
    off = (a.first_beat - lead) % a.beat_period
    assert min(off, a.beat_period - off) < 0.006
    got = {}
    for s in a.sections:
        got.setdefault(s.kind, []).append(s.bar)
    assert got == expected


D = {"kick", "hat", "bass", "clap", "chords"}
HARD = {
    "pad_intro": ([(8, {"pad"}), (8, {"kick", "hat"}), (16, {"kick", "hat", "bass", "clap"}), (32, D),
                   (16, {"pad"}), (8, {"pad", "snareroll", "riser"}), (32, D), (16, {"kick", "hat"})],
                  {"intro": [1], "drop": [33, 89], "breakdown": [65], "build": [81], "outro": [121]}),
    "drop_gap": ([(16, {"kick", "hat", "bass"}), (16, {"pad", "hat"}), (15, {"pad", "snareroll", "riser"}),
                  (1, set()), (32, D), (16, {"pad"}), (8, {"pad", "snareroll", "riser"}), (32, D),
                  (16, {"kick", "hat"})],
                 {"intro": [1], "breakdown": [17, 81], "build": [33, 97], "drop": [49, 105], "outro": [137]}),
    "short_intro": ([(8, {"kick", "hat"}), (24, {"kick", "hat", "bass", "clap"}), (32, D), (16, {"pad"}),
                     (16, {"pad", "snareroll", "riser"}), (32, D), (16, {"kick", "hat"})],
                    {"intro": [1], "drop": [33, 97], "breakdown": [65], "build": [81], "outro": [129]}),
    "chord_breakdown": ([(16, {"kick", "hat"}), (16, {"kick", "hat", "bass", "clap"}), (32, D), (16, {"chords"}),
                         (8, {"chords", "snareroll", "riser"}), (32, D), (16, {"kick", "hat"})],
                        {"intro": [1], "drop": [33, 89], "breakdown": [65], "build": [81], "outro": [121]}),
    "switch_up": ([(16, {"kick", "hat"}), (16, {"kick", "hat", "bass", "clap"}), (16, D), (16, D - {"clap"}),
                   (16, {"pad"}), (8, {"pad", "snareroll", "riser"}), (32, D), (16, {"kick", "hat"})],
                  {"intro": [1], "drop": [33, 89], "breakdown": [65], "build": [81], "outro": [121]}),
}
HARD_CASES = [(name, noisy) for name in HARD for noisy in (False, True)]


@pytest.mark.parametrize("name,noisy", HARD_CASES, ids=[f"{n}{'_noisy' if z else ''}" for n, z in HARD_CASES])
def test_harder_structures(name, noisy):
    """Pad-only intros, a silent bar before the drop, 8-bar intros, chord breakdowns, a drop that changes half way."""
    structure, expected = HARD[name]
    bpm, lead = 126.5, 0.7
    x, _, _ = make_track(bpm=bpm, structure=structure, lead_in=lead, seed=sum(map(ord, name)))
    if noisy:
        x = _noisy(x, 3)
    a = analyze(to_audio(x))
    assert abs(a.bpm - bpm) < 0.05
    off = (a.first_beat - lead) % a.beat_period
    assert min(off, a.beat_period - off) < 0.006
    got = {}
    for s in a.sections:
        if s.kind != "groove":
            got.setdefault(s.kind, []).append(s.bar)
    assert got == expected, (name, got)


IRREGULAR = {
    "breakdown12": ([(16, {"kick", "hat"}), (16, {"kick", "hat", "bass", "clap"}), (32, D), (12, {"pad"}),
                     (8, {"pad", "snareroll", "riser"}), (32, D), (16, {"kick", "hat"})],
                    {"intro": [1], "drop": [33, 85], "breakdown": [65], "build": [77], "outro": [117]}),
    "fill4": ([(16, {"kick", "hat"}), (16, {"kick", "hat", "bass", "clap"}), (4, {"kick", "hat"}), (32, D),
               (16, {"pad"}), (8, {"pad", "snareroll", "riser"}), (32, D), (16, {"kick", "hat"})],
              {"intro": [1], "drop": [37, 93], "breakdown": [69], "build": [85], "outro": [125]}),
    "drop28": ([(16, {"kick", "hat"}), (16, {"kick", "hat", "bass", "clap"}), (28, D), (16, {"pad"}),
                (8, {"pad", "snareroll", "riser"}), (32, D), (16, {"kick", "hat"})],
               {"intro": [1], "drop": [33, 85], "breakdown": [61], "build": [77], "outro": [117]}),
}


@pytest.mark.parametrize("name", list(IRREGULAR))
def test_irregular_sections(name):
    """A 4-bar fill or a 12/28-bar section shifts everything after it off the 8-bar grid: cues must follow."""
    structure, expected = IRREGULAR[name]
    bpm, lead = 125.0, 0.4
    x, _, _ = make_track(bpm=bpm, structure=structure, lead_in=lead, seed=sum(map(ord, name)))
    a = analyze(to_audio(_noisy(x, 4)))
    bar = 4 * 60.0 / bpm
    got = {}
    for s in a.sections:
        if s.kind != "groove":
            got.setdefault(s.kind, []).append(round((s.time - lead) / bar) + 1)
    assert got == expected, (name, got)


@pytest.mark.parametrize("bpm,lead", [(128.0, 0.31), (124.0, 0.6)])
def test_loud_rolling_bass(bpm, lead):
    """A bass between the kicks, louder than them and ringing right up to the next one: cues came 50 ms early or half
    a beat off."""
    parts = [(16, {"kick", "hat"}), (32, {"kick", "hat", "clap"}), (16, {"pad"}), (32, {"kick", "hat", "clap"}),
             (16, {"kick", "hat"})]
    x, _, beat = make_track(bpm=bpm, structure=parts, lead_in=lead, seed=1)
    x = x.astype(float)
    t = np.arange(int(0.5 * beat * SR)) / SR
    bass = 0.6 * np.sin(2 * np.pi * 55 * t) * np.minimum(1, t / 0.004) * np.minimum(1, (t[-1] - t) / 0.01)
    t = np.arange(int(0.02 * SR)) / SR
    click = 0.3 * np.sin(2 * np.pi * 2500 * t) * np.exp(-t / 0.005)     # what a real kick's beater adds
    for q in [q for q in range(448) if not 192 <= q < 256]:
        i = int((lead + q * beat) * SR)
        x[i:i + len(click)] += click
        i = int((lead + (q + 0.5) * beat) * SR)
        x[i:i + len(bass)] += bass
    a = analyze(to_audio((x / np.abs(x).max() * 0.95).astype(np.float32)))
    off = (a.first_beat - lead) % a.beat_period
    assert min(off, a.beat_period - off) < 0.006
