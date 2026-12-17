"""Synthesizes house-style test tracks with a known structure, so detection can be checked against ground truth."""

from __future__ import annotations

import numpy as np

SR = 44100


def _env(n, attack, decay):
    t = np.arange(n) / SR
    return np.minimum(1, t / max(attack, 1e-4)) * np.exp(-t / decay)


def kick(rng):
    n = int(0.35 * SR)
    t = np.arange(n) / SR
    f = 50 + 110 * np.exp(-t / 0.03)
    ph = 2 * np.pi * np.cumsum(f) / SR
    return np.sin(ph) * _env(n, 0.001, 0.12) * 0.9


def hat(rng):
    n = int(0.06 * SR)
    noise = rng.standard_normal(n)
    noise = np.diff(np.concatenate([[0], noise]))  # crude high-pass
    return noise * _env(n, 0.0005, 0.015) * 0.12


def clap(rng):
    n = int(0.2 * SR)
    noise = rng.standard_normal(n)
    return noise * _env(n, 0.001, 0.05) * 0.25


def bass_note(freq, dur):
    n = int(dur * SR)
    t = np.arange(n) / SR
    s = np.sign(np.sin(2 * np.pi * freq * t)) * 0.5 + np.sin(2 * np.pi * freq * t)
    return s * _env(n, 0.005, dur * 0.6) * 0.18


def chord(freqs, dur, amp=0.08):
    n = int(dur * SR)
    t = np.arange(n) / SR
    s = sum(np.sin(2 * np.pi * fr * t) + 0.3 * np.sin(4 * np.pi * fr * t) for fr in freqs)
    return s * _env(n, 0.01, dur * 0.8) * amp


def make_track(bpm=124.0, structure=None, lead_in=0.15, seed=0):
    """structure: list of (bars, set_of_elements). Elements: kick, hat, bass, clap, chords, pad, snareroll, riser.

    Returns (audio float32 at 44.1k, list of section start times in seconds, beat period).
    """
    rng = np.random.default_rng(seed)
    if structure is None:
        structure = HOUSE
    beat = 60.0 / bpm
    total_bars = sum(b for b, _ in structure)
    n = int((lead_in + total_bars * 4 * beat + 2.0) * SR)
    out = np.zeros(n)
    K, H, C = kick(rng), hat(rng), clap(rng)

    def add(sig, t):
        i = int(round(t * SR))
        if i >= n:
            return
        m = min(len(sig), n - i)
        out[i:i + m] += sig[:m]

    bar0 = 0
    starts = []
    roots = [55.0, 55.0, 49.0, 65.4]
    for bars, els in structure:
        starts.append(lead_in + bar0 * 4 * beat)
        for b in range(bars):
            bar_idx = bar0 + b
            for q in range(4):
                t = lead_in + (bar_idx * 4 + q) * beat
                if "kick" in els:
                    add(K, t)
                if "hat" in els:
                    add(H, t + beat / 2)
                if "clap" in els and q in (1, 3):
                    add(C, t)
                if "bass" in els:
                    root = roots[(bar_idx // 2) % 4]
                    add(bass_note(root, beat * 0.45), t + beat / 2)
                if "snareroll" in els:
                    # density doubles every 2 bars across the section
                    level = 1 + (b * 4 + q) // 8
                    sub = min(8, 2 ** min(3, level - 1))
                    for s in range(sub):
                        add(C * (0.3 + 0.7 * b / bars), t + s * beat / sub)
            if "chords" in els:
                root = roots[(bar_idx // 2) % 4] * 4
                for q in (0, 1.5, 2.5):
                    add(chord([root, root * 1.26, root * 1.5], beat * 0.8, amp=0.2), lead_in + (bar_idx * 4 + q) * beat)
            if "pad" in els:
                root = roots[(bar_idx // 2) % 4] * 4
                add(chord([root, root * 1.26, root * 1.5, root * 2], 4 * beat, amp=0.05), lead_in + bar_idx * 4 * beat)
            if "riser" in els:
                t = lead_in + bar_idx * 4 * beat
                m = int(4 * beat * SR)
                noise = np.diff(np.concatenate([[0], rng.standard_normal(m)]))
                add(noise * 0.04 * (b + np.arange(m) / m) / bars, t)
        bar0 += bars
    out /= np.max(np.abs(out)) * 1.05
    return out.astype(np.float32), starts, beat


HOUSE = [
    (16, {"kick", "hat"}),                                 # intro, bar 1
    (16, {"kick", "hat", "bass", "clap"}),                 # groove, bar 17
    (16, {"kick", "hat", "bass", "clap", "chords"}),       # drop 1, bar 33
    (16, {"pad", "hat"}),                                  # breakdown, bar 49
    (8, {"pad", "snareroll", "riser"}),                    # build, bar 65
    (32, {"kick", "hat", "bass", "clap", "chords"}),       # drop 2, bar 73
    (16, {"kick", "hat"}),                                 # outro, bar 105
]
HOUSE_EXPECTED = {"intro": [1], "drop": [33, 73], "breakdown": [49], "build": [65], "outro": [105]}


def write_file(path, audio, codec_args):
    import subprocess
    import tempfile

    import soundfile as sf
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        sf.write(tmp.name, audio, SR)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", tmp.name, *codec_args, str(path)], check=True)
