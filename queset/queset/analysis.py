"""Beat grid, phrase grid and song-structure detection for 4/4 dance music (house, techno, EDM).

Pipeline:
  1. spectrogram -> onset envelopes (all bands, kick band)
  2. tempo by autocorrelation, refined by a comb fit over the whole track, then a least-squares beat grid
  3. bar and phrase phase from where the music changes (novelty peaks land on phrase starts)
  4. 8-bar blocks labelled by energy (kick, bass, overall level) -> intro / build / drop / breakdown / outro
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.ndimage import uniform_filter1d
from scipy.signal import butter, sosfiltfilt

from .audio import DecodedAudio

N_FFT = 2048
HOP = 256
BEATS_PER_BAR = 4
BARS_PER_PHRASE = 8
MIN_BPM, MAX_BPM = 85.0, 175.0


# --------------------------------------------------------------------------------------------------------------------
# Results
# --------------------------------------------------------------------------------------------------------------------

@dataclass
class Section:
    kind: str           # intro, build, drop, breakdown, outro, groove, phrase
    bar: int            # 1-based bar number, counted from the first downbeat of the track's phrase grid
    time: float         # seconds (decoded audio time)
    label: str = ""     # filled in by the cue planner (e.g. "Drop 2")


@dataclass
class Analysis:
    bpm: float
    beat_period: float          # seconds
    first_beat: float           # seconds, first beat of the grid (may be before the music starts)
    downbeat_phase: int         # beat index (in the grid) of the first downbeat
    phrase_phase: int           # beat index of the first phrase start
    duration: float
    bar_times: np.ndarray       # start time of every bar
    bar_level: np.ndarray       # 0..1 energy level per bar
    block_labels: list[str]     # label per 8-bar block: full / mid / low
    sections: list[Section] = field(default_factory=list)
    phrase_bars: list[int] = field(default_factory=list)   # bar numbers that start a phrase
    block_starts: list[int] | None = None   # first bar (0-based) of each block; None = every 8 bars
    beat_clarity: float | None = None       # beats against off-beats in the onsets: below ~1.5 there's no steady beat

    def beat_time(self, beat_index: float) -> float:
        return self.first_beat + beat_index * self.beat_period


# --------------------------------------------------------------------------------------------------------------------
# Spectral features
# --------------------------------------------------------------------------------------------------------------------

def _band_edges(sr: int) -> np.ndarray:
    # 24 log-spaced bands from 30 Hz to 11 kHz
    return np.geomspace(30.0, min(11000.0, sr / 2 - 1), 25)


@dataclass
class _Features:
    fps: float
    flux_all: np.ndarray        # spectral flux over all bins
    flux_low: np.ndarray        # spectral flux 30-150 Hz (kick)
    flux_high: np.ndarray       # spectral flux 2-11 kHz (hats, snares, risers)
    band_db: np.ndarray         # (frames, 24) band energy in dB
    low_db: np.ndarray          # 30-150 Hz energy dB
    mid_db: np.ndarray          # 150 Hz-4 kHz energy dB (chords, vocals, claps, leads)
    high_db: np.ndarray         # 4-11 kHz energy dB
    total_db: np.ndarray        # full-band energy dB


def _features(x: np.ndarray, sr: int) -> _Features:
    window = np.hanning(N_FFT).astype(np.float32)
    pad = N_FFT // 2
    x = np.pad(x, (pad, pad))
    n_frames = 1 + (len(x) - N_FFT) // HOP
    freqs = np.fft.rfftfreq(N_FFT, 1.0 / sr)
    edges = _band_edges(sr)
    band_idx = np.digitize(freqs, edges) - 1     # -1 or 24 = outside
    low_mask = (freqs >= 30) & (freqs < 150)
    high_flux_mask = (freqs >= 2000) & (freqs < 11000)
    high_mask = (freqs >= 4000) & (freqs < 11000)
    mid_mask = (freqs >= 150) & (freqs < 4000)
    valid = (band_idx >= 0) & (band_idx < 24)
    # one matrix sums power bins into the 24 bands plus the low / high / mid / total sums, another the flux sums
    nb = len(freqs)
    pow_matrix = np.zeros((nb, 28), dtype=np.float32)
    pow_matrix[np.nonzero(valid)[0], band_idx[valid]] = 1.0
    pow_matrix[:, 24], pow_matrix[:, 25], pow_matrix[:, 26], pow_matrix[:, 27] = low_mask, high_mask, mid_mask, 1.0
    flux_matrix = np.stack([np.ones(nb), low_mask, high_flux_mask], 1).astype(np.float32)

    from scipy import fft as sfft

    flux = np.zeros((n_frames, 3), np.float32)
    pows = np.zeros((n_frames, 28), np.float32)
    chunk = 1024          # frames per FFT block: ~35 MB of working memory instead of ~140 MB, as fast
    prev_log = None
    strides = np.lib.stride_tricks.sliding_window_view(x.astype(np.float32, copy=False), N_FFT)[::HOP]
    for start in range(0, n_frames, chunk):
        frames = strides[start:start + chunk] * window
        mag = np.abs(sfft.rfft(frames, axis=1))
        power = mag * mag
        logmag = np.log1p(1000.0 * mag)
        prev = np.empty_like(logmag)
        prev[1:] = logmag[:-1]
        prev[0] = logmag[0] if prev_log is None else prev_log
        np.subtract(logmag, prev, out=prev)
        np.maximum(prev, 0.0, out=prev)
        prev_log = logmag[-1].copy()
        sl = slice(start, start + len(frames))
        flux[sl] = prev @ flux_matrix
        pows[sl] = power @ pow_matrix
    flux_all, flux_low, flux_high = flux[:, 0].copy(), flux[:, 1].copy(), flux[:, 2].copy()
    band_pow = pows[:, :24]
    low_pow, high_pow, mid_pow, total_pow = pows[:, 24], pows[:, 25], pows[:, 26], pows[:, 27]

    eps = 1e-10
    return _Features(
        fps=sr / HOP,
        flux_all=flux_all,
        flux_low=flux_low,
        flux_high=flux_high,
        band_db=10 * np.log10(band_pow + eps),
        low_db=10 * np.log10(low_pow + eps),
        mid_db=10 * np.log10(mid_pow + eps),
        high_db=10 * np.log10(high_pow + eps),
        total_db=10 * np.log10(total_pow + eps),
    )


def _normalize(v: np.ndarray) -> np.ndarray:
    scale = np.percentile(v, 99) or 1.0
    return v / scale


def _onset_envelope(f: _Features) -> np.ndarray:
    env = 0.6 * _normalize(f.flux_low) + 0.4 * _normalize(f.flux_all)
    local_mean = uniform_filter1d(env, size=int(f.fps * 0.5))
    return np.maximum(env - local_mean, 0.0)


# --------------------------------------------------------------------------------------------------------------------
# Tempo and beat grid
# --------------------------------------------------------------------------------------------------------------------

def _coarse_tempo(env: np.ndarray, fps: float) -> float:
    n = len(env)
    e = env - env.mean()
    spec = np.fft.rfft(e, 2 * n)
    ac = np.fft.irfft(spec * np.conj(spec))[:n]
    ac /= ac[0] or 1.0

    def ac_at(lag: float) -> float:
        if lag >= n - 1:
            return 0.0
        i = int(lag)
        frac = lag - i
        return float(ac[i] * (1 - frac) + ac[i + 1] * frac)

    bpms = np.arange(MIN_BPM, MAX_BPM, 0.1)
    scores = []
    for bpm in bpms:
        lag = 60.0 * fps / bpm
        s = ac_at(lag) + 0.5 * ac_at(2 * lag) + 0.5 * ac_at(4 * lag) + 0.25 * ac_at(8 * lag)
        # gentle prior around house tempo
        s *= np.exp(-0.5 * (np.log2(bpm / 125.0) / 0.5) ** 2) * 0.3 + 0.7
        scores.append(s)
    return float(bpms[int(np.argmax(scores))])


def _comb_score(env: np.ndarray, period: float, bins_per_frame: int = 4) -> tuple[float, float]:
    """Best phase (frames) and its score for a beat period in frames, folding the envelope onto one beat."""
    nbins = max(8, int(round(period * bins_per_frame)))
    t = np.arange(len(env))
    phase = (t % period) / period
    idx = np.minimum((phase * nbins).astype(int), nbins - 1)
    hist = np.bincount(idx, weights=env, minlength=nbins)
    # spread each frame over ~1 frame width so the score is smooth in phase
    k = max(1, bins_per_frame)
    padded = np.concatenate([hist[-k:], hist, hist[:k]])
    smooth = uniform_filter1d(padded, size=k)[k:-k]
    best = int(np.argmax(smooth))
    return (best + 0.5) / nbins * period, float(smooth[best] / len(env) * period)


def _beat_grid(env: np.ndarray, kick_env: np.ndarray, fps: float, duration: float) -> tuple[float, float]:
    """Returns (beat period in seconds, time of beat 0 in seconds)."""
    bpm0 = _coarse_tempo(env, fps)
    # refine bpm with a comb fit across the whole track (constant tempo)
    best = (-1.0, bpm0, 0.0)
    for bpm in np.arange(bpm0 - 1.5, bpm0 + 1.5, 0.01):
        period = 60.0 * fps / bpm
        phase, score = _comb_score(env, period)
        if score > best[0]:
            best = (score, bpm, phase)
    _, bpm, phase_frames = best
    period_s = 60.0 / bpm
    t0 = phase_frames / fps

    # least-squares fit on the kick-band onset peaks near each predicted beat
    n_beats = int((duration - t0) / period_s) + 1
    idx = np.arange(n_beats)
    predicted = t0 + idx * period_s
    radius = int(0.06 * fps)
    found_t, found_i, weights = [], [], []
    for i, tp in zip(idx, predicted):
        c = int(round(tp * fps))
        lo, hi = max(1, c - radius), min(len(kick_env) - 1, c + radius + 1)
        if hi - lo < 3:
            continue
        seg = kick_env[lo:hi]
        j = int(np.argmax(seg))
        peak = seg[j]
        if peak <= 0:
            continue
        k = lo + j
        # parabolic interpolation for sub-frame accuracy
        a, b, cc = kick_env[k - 1], kick_env[k], kick_env[min(k + 1, len(kick_env) - 1)]
        denom = a - 2 * b + cc
        offs = 0.5 * (a - cc) / denom if denom != 0 else 0.0
        found_t.append((k + np.clip(offs, -0.5, 0.5)) / fps)
        found_i.append(i)
        weights.append(peak)
    if len(found_t) >= 16:
        ft, fi, w = np.array(found_t), np.array(found_i, float), np.array(weights)
        strong = w >= np.percentile(w, 40)       # only clear kicks
        ft, fi, w = ft[strong], fi[strong], w[strong]
        for _ in range(4):
            slope, icpt = np.polyfit(fi, ft, 1, w=np.sqrt(w))
            resid = np.abs(ft - (icpt + slope * fi))
            keep = resid < max(0.012, 2.5 * np.median(resid))
            if keep.all() or keep.sum() < 16:
                break
            ft, fi, w = ft[keep], fi[keep], w[keep]
        if abs(slope - period_s) / period_s < 0.01:
            period_s, t0 = float(slope), float(icpt)
    # move beat 0 to the first beat at or after the start of the audio
    while t0 - period_s >= -0.02:
        t0 -= period_s
    while t0 < -0.02:
        t0 += period_s
    return period_s, t0


def _attacks(x: np.ndarray, sr: int, band: tuple[float, float], start: float, period: float) -> float:
    """How hard the sound in `band` (Hz) strikes on the beats of a grid: the biggest rise within 15 ms, near each."""
    kind = {"btype": "low", "Wn": band[1]} if not band[0] else {"btype": "band", "Wn": band}
    y = sosfiltfilt(butter(4, fs=sr, output="sos", **kind), x)
    env = np.sqrt(np.maximum(uniform_filter1d(y * y, size=max(1, int(0.004 * sr))), 0.0))
    pre, post, step = int(0.03 * sr), int(0.09 * sr), int(0.015 * sr)
    rises = []
    for i in range(int((len(x) / sr - start) / period)):
        c = int(round((start + i * period) * sr))
        if c - pre < 0 or c + post > len(env):
            continue
        seg = env[c - pre:c + post]
        rises.append((seg[step:] - seg[:-step]).max())
    return float(np.percentile(rises, 70)) if rises else 0.0


def _refine_phase(x: np.ndarray, sr: int, period: float, t0: float) -> float:
    """Moves the grid onto the kick's attack, measured in the waveform at 1 ms resolution.

    The spectrogram sees an attack up to half a window early, so the phase from the onset envelope is only close:
    the attack is right there or a little later, hardly ever earlier.
    """
    # the onset grid can lock onto off-beats: a rolling bass there can be as loud as the kick, but the kick and the
    # clap also strike in the mids (the hats that sit on the off-beat are higher up)
    kick, mids = ([_attacks(x, sr, band, start, period) for start in (t0, t0 + period / 2)]
                  for band in ((0, 160), (1000, 5000)))
    faint = 0.15 * max(kick)        # mids this quiet say nothing
    if kick[1] * (mids[1] + faint) > kick[0] * (mids[0] + faint):
        t0 += period / 2

    # the kick's hit, not its boom: that swells up 20 ms later, and a bass line can ring right over it
    sos = butter(4, (200, 8000), btype="band", fs=sr, output="sos")
    y = sosfiltfilt(sos, x)
    env = np.sqrt(np.maximum(uniform_filter1d(y * y, size=max(1, int(0.002 * sr))), 0.0))
    before, after = int(0.03 * sr), int(0.08 * sr)
    beats = []
    for i in range(int((len(x) / sr - t0) / period)):
        c = int(round((t0 + i * period) * sr))
        if c - before >= 0 and c + after <= len(env):
            beats.append(env[c - before:c + after])
    if len(beats) < 16:
        return t0
    beats = np.array(beats)
    rises = beats.max(axis=1) - beats.min(axis=1)
    # the typical strong beat: what isn't on every one of them (vocals, a bass line) drops out
    seg = np.median(beats[rises >= np.percentile(rises, 50)], axis=0)
    pk = int(np.argmax(seg))
    dip = int(np.argmin(seg[: pk + 1]))         # what rings on from before (bass) ends here
    # attack = where it first gets halfway up from the dip to the peak
    attack = dip + int(np.argmax(seg[dip:pk + 1] >= seg[dip] + 0.5 * (seg[pk] - seg[dip])))
    return t0 + (attack - before) / sr


# --------------------------------------------------------------------------------------------------------------------
# Bars, phrases and sections
# --------------------------------------------------------------------------------------------------------------------

def _per_beat(values: np.ndarray, beat_frames: np.ndarray, reduce=np.mean) -> np.ndarray:
    out = []
    for a, b in zip(beat_frames[:-1], beat_frames[1:]):
        b = max(b, a + 1)
        out.append(reduce(values[a:b], axis=0))
    return np.array(out)


def _db_mean(db: np.ndarray, axis=0):
    return 10 * np.log10(np.mean(10 ** (db / 10), axis=axis) + 1e-10)


def _novelty(feat: np.ndarray, w: int) -> np.ndarray:
    """Difference between the `w` beats after and before each beat (a change detector)."""
    n = len(feat)
    out = np.zeros(n)
    csum = np.vstack([np.zeros((1, feat.shape[1])), np.cumsum(feat, axis=0)])
    for b in range(w, n - w + 1):
        after = (csum[b + w] - csum[b]) / w
        before = (csum[b] - csum[b - w]) / w
        out[b] = np.linalg.norm(after - before)
    return out


def _robust_minmax(v: np.ndarray) -> np.ndarray:
    lo, hi = np.percentile(v, 5), np.percentile(v, 95)
    if hi - lo < 1e-6:
        return np.full_like(v, 0.5, dtype=float)
    return np.clip((v - lo) / (hi - lo), 0.0, 1.0)


def analyze(audio: DecodedAudio, grid: tuple[float, float] | None = None) -> Analysis:
    """`grid` = (beat period s, a beat's time s in decoded-audio time), e.g. Serato's own beat grid: used as is.
    That beat is taken as a downbeat, as Serato counts its bars from its first grid marker: the cues then land on
    the bar lines the DJ sees in Serato."""
    x, sr = audio.samples, audio.sr
    if not len(x) or float(np.max(np.abs(x))) < 1e-3:       # quieter than -60 dBFS all the way through
        raise ValueError("the track is silent")
    f = _features(x, sr)
    env = _onset_envelope(f)
    kick_env = _normalize(f.flux_low)
    duration = audio.duration
    grid_downbeat = None
    if grid is not None and 60 / MAX_BPM * 0.5 <= grid[0] <= 60 / MIN_BPM * 2:
        period, t0 = grid
        grid_downbeat = t0
        # Serato may grid a track at half or double time; keep the dance-music range
        while 60 / period < MIN_BPM:
            period /= 2
        while 60 / period > MAX_BPM:
            period *= 2
    else:
        period, t0 = _beat_grid(env, kick_env, f.fps, duration)
        t0 = _refine_phase(x, sr, period, t0)
    while t0 - period >= -0.005:
        t0 -= period
    while t0 < -0.005:
        t0 += period
    bpm = 60.0 / period

    n_beats = int((duration - t0) / period)
    if n_beats < 64:
        raise ValueError("track too short to find phrases (needs at least 16 bars)")
    beat_times = t0 + np.arange(n_beats + 1) * period
    beat_frames = np.clip(np.round(beat_times * f.fps).astype(int), 0, len(env) - 1)

    # per-beat features
    beat_bands = _per_beat(f.band_db, beat_frames, _db_mean)            # (n_beats, 24) dB
    beat_low = _per_beat(f.low_db, beat_frames, _db_mean)
    beat_high = _per_beat(f.high_db, beat_frames, _db_mean)
    beat_mid = _per_beat(f.mid_db, beat_frames, _db_mean)
    beat_total = _per_beat(f.total_db, beat_frames, _db_mean)
    # kick: kick-band onset right at the beat
    half = max(1, int(0.03 * f.fps))
    beat_kick = np.array([kick_env[max(0, c - half):c + half + 1].max() for c in beat_frames[:-1]])
    beat_hi_flux = _per_beat(_normalize(f.flux_high), beat_frames, np.mean)

    # where the music starts: first beat within 30 dB of the loud part
    loud_ref = np.percentile(beat_total, 90)
    sounding = np.nonzero(beat_total > loud_ref - 30)[0]
    first_sound = int(sounding[0]) if len(sounding) else 0

    # --- bar phase and phrase phase from novelty ---
    feat = np.clip(beat_bands - loud_ref, -60, 0)
    nov1 = _novelty(feat, 1)
    nov4 = _novelty(feat, 4)
    nov16 = _novelty(feat, 16)
    kick_change = np.abs(np.diff(np.concatenate([[0], beat_kick])))

    def mean_at(v, start, step):
        sel = v[start::step]
        return float(sel.mean()) if len(sel) else 0.0

    bar_scores = []
    for p in range(BEATS_PER_BAR):
        s = mean_at(nov1, p, 4) / (nov1.mean() + 1e-9) + 2 * mean_at(nov4, p, 4) / (nov4.mean() + 1e-9)
        s += mean_at(kick_change, p, 4) / (kick_change.mean() + 1e-9)
        s += 0.5 * float(p == first_sound % 4)
        bar_scores.append(s)
    downbeat_phase = int(np.argmax(bar_scores))
    if grid_downbeat is not None:
        # Serato's bars, not a guess: a drop a beat off Serato's bar line looks wrong in Serato
        downbeat_phase = int(round((grid_downbeat - t0) / period)) % BEATS_PER_BAR

    phrase_len = BEATS_PER_BAR * BARS_PER_PHRASE
    phrase_scores = []
    for j in range(BARS_PER_PHRASE):
        o = downbeat_phase + BEATS_PER_BAR * j
        s = 2 * mean_at(nov16, o, phrase_len) / (nov16.mean() + 1e-9)
        s += mean_at(nov4, o, phrase_len) / (nov4.mean() + 1e-9)
        s += 0.5 * mean_at(nov16, o % 16, 16) / (nov16.mean() + 1e-9)
        # most dance tracks start on a phrase
        s += 0.75 * float((first_sound - o) % phrase_len < BEATS_PER_BAR)
        phrase_scores.append(s)
    phrase_phase = downbeat_phase + BEATS_PER_BAR * int(np.argmax(phrase_scores))
    # earliest phrase start in the grid (bar numbering starts here)
    grid_start = phrase_phase % phrase_len
    # phrases that start before the music are skipped (a phrase start up to a bar before the music still counts:
    # a pickup or a soft first beat). A silent or very quiet lead-in used to leave bar 1 up to 8 bars before the
    # music, with cues in the silence
    while grid_start < first_sound - BEATS_PER_BAR:
        grid_start += phrase_len
    # whole bars of music before that phrase start (a 4-bar lead-in, or a track whose later phrases are shifted
    # by a fill) still count: bar 1 is the first downbeat with music, and the first block is a short one
    lead_bars = max(0, (grid_start - first_sound + 2) // BEATS_PER_BAR)
    grid_start -= lead_bars * BEATS_PER_BAR
    while grid_start < 0:
        grid_start += BEATS_PER_BAR
        lead_bars -= 1

    # --- bars (only while the music plays) ---
    last_sound = int(sounding[-1]) if len(sounding) else n_beats - 1
    bar_starts = np.arange(grid_start, min(n_beats, last_sound + 1) - BEATS_PER_BAR + 1, BEATS_PER_BAR)
    if len(bar_starts) < 16:
        raise ValueError("track too short to find phrases (needs at least 16 bars)")

    def bar_reduce(v, fn=np.mean):
        return np.array([fn(v[b:b + BEATS_PER_BAR]) for b in bar_starts])

    bar_low = bar_reduce(beat_low)
    bar_mid = bar_reduce(beat_mid)
    bar_high = bar_reduce(beat_high)
    bar_total = bar_reduce(beat_total)
    bar_kick = bar_reduce(beat_kick)
    bar_hiflux = bar_reduce(beat_hi_flux)

    # energy level 0..1 per bar: bass weight first, then the rest of the spectrum
    bar_level = (0.35 * _robust_minmax(bar_low) + 0.30 * _robust_minmax(bar_mid)
                 + 0.15 * _robust_minmax(bar_high) + 0.20 * _robust_minmax(bar_total))
    low_ref = np.percentile(bar_low, 90)
    # no kick/bass: the low end falls well below the main sections
    bar_nolow = bar_low < low_ref - 9

    # --- 8-bar blocks ---
    n_bars = len(bar_starts)
    boff = lead_bars % BARS_PER_PHRASE
    block_start = ([0] if boff else []) + list(range(boff, n_bars, BARS_PER_PHRASE))
    n_blocks = len(block_start)
    block_level, block_nolow = [], []
    for k in range(n_blocks):
        sl = slice(block_start[k], block_start[k + 1] if k + 1 < n_blocks else n_bars)
        block_level.append(float(np.mean(bar_level[sl])))
        block_nolow.append(float(np.mean(bar_nolow[sl])))
    block_level = np.array(block_level)
    top = np.percentile(block_level, 90)
    labels = []
    for lv, nl in zip(block_level, block_nolow):
        if nl >= 0.5:
            labels.append("low")
        elif lv >= top - 0.12:
            labels.append("full")
        else:
            labels.append("mid")

    bar_times = beat_times[bar_starts]

    def block_time(k):
        return float(bar_times[block_start[k]])

    def block_bar(k):
        return block_start[k] + 1

    sections: list[Section] = []
    # intro: first downbeat with music
    first_bar = int(np.argmax(bar_total > loud_ref - 30))
    sections.append(Section("intro", first_bar + 1, float(bar_times[first_bar])))

    # runs of equal labels
    runs = []  # (label, start_block, end_block_exclusive)
    k = 0
    while k < n_blocks:
        j = k
        while j + 1 < n_blocks and labels[j + 1] == labels[k]:
            j += 1
        runs.append((labels[k], k, j + 1))
        k = j + 1

    full_runs = [r for r in runs if r[0] == "full"]
    last_full_end = full_runs[-1][2] if full_runs else n_blocks

    # Sections are found on the 8-bar grid, then each boundary is moved to the bar where the change really
    # happens (up to 4 bars either way): tracks often have a 4-bar fill or a 12- or 28-bar section that shifts
    # everything after it off the 8-bar grid, and DJs cue the real change.
    low_db = bar_low - low_ref
    lvl = bar_level

    def contrast(b, kind, w=4):
        if b - 2 < 0 or b + 2 > n_bars:
            return -np.inf
        a0, a1 = max(0, b - w), min(n_bars, b + w)
        before, after = slice(a0, b), slice(b, a1)
        if kind == "drop":          # everything comes in
            return float(lvl[after].mean() - lvl[before].mean()) + 0.03 * float(low_db[after].mean()
                                                                               - low_db[before].mean())
        if kind == "breakdown":     # kick and bass go
            return float(low_db[before].mean() - low_db[after].mean()) / 9.0 + float(lvl[before].mean()
                                                                                  - lvl[after].mean())
        if kind == "groove":        # kick and bass come back
            return float(low_db[after].mean() - low_db[before].mean()) / 9.0
        return float(lvl[before].mean() - lvl[after].mean())      # outro: the energy steps down

    def place(block, kind, lo_bar=0, hi_bar=None):
        b0 = block_start[block] if block < n_blocks else n_bars
        hi_bar = n_bars - 2 if hi_bar is None else hi_bar
        cands = [b for b in (b0 - 4, b0, b0 + 4) if lo_bar + 2 <= b <= hi_bar]     # sections come in 4-bar units
        if not cands:
            return b0
        scores = {b: contrast(b, kind) for b in cands}
        best = max(cands, key=lambda b: (scores[b] - 0.004 * abs(b - b0), -abs(b - b0)))
        # only move when the change is clearly sharper there
        return best if scores[best] > scores.get(b0, -np.inf) + 0.02 else b0

    placed = []          # (kind, bar0, run index)
    for ri, (lab, s_, e_) in enumerate(runs):
        if s_ == 0:
            continue
        prev_lab = runs[ri - 1][0]
        prev_bar = placed[-1][1] if placed else first_bar
        if lab == "full":
            placed.append(("drop", place(s_, "drop", prev_bar), ri))
        elif lab == "low" and s_ < last_full_end:
            placed.append(("breakdown", place(s_, "breakdown", prev_bar), ri))
        elif lab == "mid" and prev_lab == "low" and s_ < last_full_end:
            placed.append(("groove", place(s_, "groove", prev_bar), ri))

    for i, (kind, b, ri) in enumerate(placed):
        sections.append(Section(kind, b + 1, float(bar_times[b])))
        if kind == "drop":
            prev_lab = runs[ri - 1][0]
            run_start = placed[i - 1][1] if i > 0 else block_start[runs[ri - 1][1]]
            build = _find_build(run_start, b, bar_hiflux, bar_high, prev_lab)
            if build is not None:
                sections.append(Section("build", build + 1, float(bar_times[build])))

    # outro: where the last full section ends, or 32 bars before the end
    if full_runs and last_full_end < n_blocks and n_bars - block_start[last_full_end] >= 8:
        ob = place(last_full_end, "outro", placed[-1][1] if placed else 0)
        sections.append(Section("outro", ob + 1, float(bar_times[ob])))
    elif n_bars >= 64:
        ob = boff + ((n_bars - 32 - boff) // BARS_PER_PHRASE) * BARS_PER_PHRASE
        last_drop_bar = max((sec.bar - 1 for sec in sections if sec.kind == "drop"), default=0)
        if ob > last_drop_bar:
            sections.append(Section("outro", ob + 1, float(bar_times[ob])))

    # one section per bar: a build that lands on a breakdown or groove start replaces it (a short breakdown that is
    # all build-up, or the kick coming back as the build starts), so two pads never sit on the same spot
    sections = dedupe_sections(sections)

    phrase_bars = [b + 1 for b in block_start]
    # how clearly the beat stands out: the onsets right on the grid's beats against those a 16th later (a track
    # with a kick on every beat scores in the tens or more; a drone, noise or free-time intro stays near 1)
    offbeat_frames = np.clip(np.round((beat_times[:-1] + period / 4) * f.fps).astype(int), 0, len(env) - 1)
    on = np.array([env[max(0, c - half):c + half + 1].max() for c in beat_frames[:-1]])
    off = np.array([env[max(0, c - half):c + half + 1].max() for c in offbeat_frames])
    beat_clarity = float(np.median(on) / (np.median(off) + 1e-6))
    return Analysis(
        bpm=round(bpm, 2),
        beat_period=period,
        first_beat=t0,
        downbeat_phase=downbeat_phase,
        phrase_phase=grid_start,
        duration=duration,
        bar_times=bar_times,
        bar_level=bar_level,
        block_labels=labels,
        sections=sections,
        phrase_bars=phrase_bars,
        block_starts=block_start,
        beat_clarity=round(min(beat_clarity, 1000.0), 2),
    )


# which section keeps the bar when two land on the same one
SAME_BAR_ORDER = ("intro", "drop", "build", "predrop", "breakdown", "groove", "outro", "phrase")


def dedupe_sections(sections: list[Section]) -> list[Section]:
    """One section per bar, the most important kind first, in time order."""
    rank = {k: i for i, k in enumerate(SAME_BAR_ORDER)}
    best: dict[int, Section] = {}
    for sec in sections:
        cur = best.get(sec.bar)
        if cur is None or rank.get(sec.kind, len(rank)) < rank.get(cur.kind, len(rank)):
            best[sec.bar] = sec
    return sorted(best.values(), key=lambda sec: sec.time)


def _find_build(run_start_bar, drop_bar, bar_hiflux, bar_high, prev_lab) -> int | None:
    """The bar (0-based) where the build-up into a drop starts, or None.

    Builds in dance music start on a phrase: 8 or 16 bars before the drop (4 for short fills). The activity is the
    high band's level plus its onset density in dB, which risers, noise sweeps and snare rolls all push up.
    """
    if drop_bar - run_start_bar < 4:
        return None
    dens = 10 * np.log10(np.maximum(bar_hiflux, 1e-6))
    act = np.clip(bar_high - np.median(bar_high), -20.0, 30.0) + np.clip(dens - np.median(dens), -20.0, 20.0)
    # what the section sounded like before any build: the start of the run (or the section before a short run)
    lo = run_start_bar if drop_bar - run_start_bar >= 12 else max(0, run_start_bar - 8)

    def baseline(ref_end):
        ref = act[lo:ref_end]
        # the calm level before the build; a quantile, so a vocal coming in doesn't count as the baseline
        return float(np.percentile(ref, 25)) if len(ref) else None

    def step(start, end, ref_end):
        base = baseline(ref_end)
        return float(act[start:end].mean() - base) if base is not None and end > start else 0.0

    def slope(start, end):
        seg = act[start:end]
        return float(np.polyfit(np.arange(len(seg)), seg, 1)[0] * len(seg)) if len(seg) > 1 else 0.0

    def rising(start):
        return slope(start, drop_bar)

    need = 4.0 if prev_lab == "low" else 6.0
    c8, c16, c4 = drop_bar - 8, drop_bar - 16, drop_bar - 4
    best = None
    if c8 - lo >= 4 and step(c8, drop_bar, c8) >= need:
        best = c8
        # did the rise already start 8 bars earlier? Its first bars must already lift off the baseline and keep
        # climbing (a vocal coming in is a step, not a climb)
        if c16 - lo >= 4 and c16 >= run_start_bar:
            base = baseline(c16)
            # the climb must show in the first 6 of those 8 bars: something coming in just before the 8-bar
            # build (a vocal, a fill) is not a 16-bar build
            seg = act[c16:c8 - 1]
            total = float(seg[-1] - seg[0])
            biggest_jump = float(np.max(np.diff(seg))) if len(seg) > 1 else 0.0
            climbs = total > 0 and biggest_jump <= 0.6 * total
            if act[c16:c16 + 4].mean() - base >= 1.0 and slope(c16, c8 - 2) >= need * 0.5 and climbs:
                best = c16
    elif c4 - lo >= 4 and step(c4, drop_bar, c4) >= need:
        best = c4
    if best is not None and prev_lab != "low" and rising(best) < 6.0:
        return None   # straight out of a groove: only a real riser counts, not a new hi-hat line
    return best
