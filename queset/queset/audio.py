"""Decoding audio files to mono float32 with PyAV (bundled FFmpeg, no install needed on Windows)."""

import re
from dataclasses import dataclass
from pathlib import Path

import av
import numpy as np

ANALYSIS_SR = 22050
MAX_MINUTES = 30        # longer files are DJ mixes or recordings: no phrase grid, and they'd take gigabytes

SUPPORTED_EXTENSIONS = (".mp3", ".wav", ".aiff", ".aif", ".flac", ".m4a", ".mp4", ".alac")


@dataclass
class DecodedAudio:
    samples: np.ndarray     # mono float32 at ANALYSIS_SR
    sr: int                 # always ANALYSIS_SR
    source_sr: int          # the file's own sample rate
    codec: str              # e.g. "mp3", "flac", "aac"
    lead: int = 0           # samples (at source_sr) that Serato plays before the first one here

    @property
    def duration(self) -> float:
        return len(self.samples) / self.sr


# an MP3's first frame can hold only facts about the file (its length, the encoder) instead of sound
_INFO_FRAME = re.compile(rb"\xff[\xe2-\xff]...{0,38}(?:Xing|Info|VBRI)", re.S)


def _mp3_lead(path: str | Path, stream, first_packet: int | None, source_sr: int) -> int:
    """How many samples Serato plays that FFmpeg leaves out. Serato plays every frame of an MP3 from the very start;
    FFmpeg skips the info frame, and the silence the encoder put in front (0, 12 or 25 ms, depending on the file)."""
    lead = 0
    if stream.start_time and stream.time_base:
        lead = max(0, round(float(stream.start_time * stream.time_base) * source_sr))
    if first_packet:
        with open(path, "rb") as f:
            f.seek(max(0, first_packet - 1500))
            before = f.read(min(1500, first_packet))
        if _INFO_FRAME.search(before):
            lead += 1152 if source_sr >= 32000 else 576
    return lead


def decode(path: str | Path) -> DecodedAudio:
    with av.open(str(path)) as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise ValueError("the file has no audio")
        seconds = (float(stream.duration * stream.time_base) if stream.duration and stream.time_base
                   else (container.duration or 0) / av.time_base)
        if seconds > MAX_MINUTES * 60:
            raise ValueError(f"{int(seconds // 60)} minutes long: QueSet cues single tracks, not mixes "
                             f"(up to {MAX_MINUTES} minutes)")
        source_sr = stream.codec_context.sample_rate or stream.rate or 44100
        codec = stream.codec_context.name
        resampler = av.AudioResampler(format="flt", layout="mono", rate=ANALYSIS_SR)
        chunks: list[np.ndarray] = []
        # a file whose header gives no length (or a wrong one) is still stopped at the limit, instead of decoding
        # a two-hour recording into gigabytes
        limit, have = int((MAX_MINUTES * 60 + 1) * ANALYSIS_SR), 0
        first = None
        for packet in container.demux(stream):
            if first is None:
                first = packet.pos
            for frame in packet.decode():
                for out in resampler.resample(frame):
                    chunks.append(out.to_ndarray().reshape(-1))
                    have += len(chunks[-1])
                if have > limit:
                    raise ValueError(f"over {MAX_MINUTES} minutes long: QueSet cues single tracks, not mixes")
        for out in resampler.resample(None):
            chunks.append(out.to_ndarray().reshape(-1))
        lead = _mp3_lead(path, stream, first, int(source_sr)) if codec.startswith("mp3") else 0
    if not chunks:
        raise ValueError("file decoded to no audio")
    samples = np.concatenate(chunks).astype(np.float32, copy=False)
    return DecodedAudio(samples, ANALYSIS_SR, int(source_sr), codec, lead)


def serato_offset_ms(audio: DecodedAudio) -> float:
    """Milliseconds to add to a position in `audio` to get Serato's position. Only MP3s differ, each by its own
    amount: see _mp3_lead."""
    return audio.lead / audio.source_sr * 1000.0


def overview(audio: DecodedAudio, columns: int | None = None) -> dict:
    """A compact waveform for display: per column the peak level and the share of bass, mids and highs. About 25
    columns a second (one every 40 ms), so the waveform stays sharp when it is zoomed in."""
    from scipy.signal import butter, sosfilt

    x = audio.samples
    sr = audio.sr
    if columns is None:
        columns = int(np.clip(len(x) / sr * 25, 1600, 24000))
    n = len(x) // columns
    if n < 1:
        columns, n = len(x), 1
    sos_low = butter(2, 200, "low", fs=sr, output="sos")
    sos_high = butter(2, 3000, "high", fs=sr, output="sos")
    z_low = np.zeros((sos_low.shape[0], 2))
    z_high = np.zeros((sos_high.shape[0], 2))
    peak = np.empty(columns)
    lo, mi, hi = np.empty(columns), np.empty(columns), np.empty(columns)

    def rms(v, k):
        return np.sqrt(np.mean(v.reshape(k, n) ** 2, axis=1))

    # a few columns at a time, the filters carrying on from one block to the next: the same numbers as filtering
    # the whole track at once, without three track-long float64 copies (~150 MB for a 4-minute track)
    step = max(1, (1 << 19) // n)
    for c0 in range(0, columns, step):
        c1 = min(columns, c0 + step)
        block = x[c0 * n: c1 * n].astype(np.float64)
        low, z_low = sosfilt(sos_low, block, zi=z_low)
        high, z_high = sosfilt(sos_high, block, zi=z_high)
        k = c1 - c0
        peak[c0:c1] = np.abs(block).reshape(k, n).max(axis=1)
        lo[c0:c1], hi[c0:c1] = rms(low, k), rms(high, k)
        mi[c0:c1] = rms(block - low - high, k)
    mi *= 1.6        # weight so a full mix looks balanced
    hi *= 3.0
    total = lo + mi + hi + 1e-9
    scale = float(np.percentile(peak, 99.5)) or 1.0
    return {
        "peak": np.round(np.clip(peak / scale, 0, 1), 3).tolist(),
        "low": np.round(lo / total, 3).tolist(),
        "mid": np.round(mi / total, 3).tolist(),
        "high": np.round(hi / total, 3).tolist(),
    }
