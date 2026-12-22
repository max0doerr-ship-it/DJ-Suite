"""Serato plays every frame of an MP3 from the very start. FFmpeg skips some of it, more or less by how the file was
made, so a position read here is not yet Serato's."""

import sys
from pathlib import Path

import av
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from queset.audio import decode, serato_offset_ms  # noqa: E402

SR = 44100
ENCODER_DELAY = 576 + 529       # silence LAME and the decoder put in front


def write(path, options=None, rate=SR, fmt="mp3", codec="libmp3lame"):
    x = np.zeros(4 * rate, np.float32)
    t = np.arange(rate // 10) / rate
    x[rate:rate + len(t)] = 0.8 * np.sin(2 * np.pi * 1000 * t)
    with av.open(str(path), "w", format=fmt, options=options or {}) as out:
        s = out.add_stream(codec, rate=rate, layout="mono")
        frame = av.AudioFrame.from_ndarray((x * 32767).astype(np.int16)[None], format="s16", layout="mono")
        frame.sample_rate = rate
        r = av.AudioResampler(format=s.codec_context.format, layout="mono", rate=rate, frame_size=1152)
        for f in r.resample(frame) + r.resample(None):
            out.mux(s.encode(f))
        out.mux(s.encode(None))


def tone_at(path):
    """Where the tone starts, in Serato's time, in seconds."""
    a = decode(path)
    return int(np.argmax(np.abs(a.samples) > 0.3)) / a.sr + serato_offset_ms(a) / 1000


@pytest.mark.parametrize("name,options,info", [("info frame", {}, 1152), ("no info frame", {"write_xing": "0"}, 0)])
def test_mp3_position(tmp_path, name, options, info):
    f = tmp_path / "t.mp3"
    write(f, options)
    assert (b"Info" in f.read_bytes()[:2000]) == bool(info), name
    assert tone_at(f) == pytest.approx(1 + (ENCODER_DELAY + info) / SR, abs=0.002)


def test_other_formats_line_up(tmp_path):
    f = tmp_path / "t.wav"
    write(f, fmt="wav", codec="pcm_s16le")
    assert tone_at(f) == pytest.approx(1, abs=0.002)
