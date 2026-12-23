"""The analysis cache: a hit returns the stored result; a changed file or settings misses."""

import sys
import zlib
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from queset import worker  # noqa: E402
from queset.ui_assets import png_bytes, rounded  # noqa: E402


def test_cache_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    track = tmp_path / "t.mp3"
    track.write_bytes(b"x" * 100)
    res = {"path": str(track), "ok": True, "bpm": 124.0, "cues": [], "waveform": {"peak": [0.5]}}
    worker._store(str(track), "sig1", res)
    assert worker.cached(str(track), "sig1")["bpm"] == 124.0
    assert worker.cached(str(track), "sig2") is None
    track.write_bytes(b"y" * 101)
    assert worker.cached(str(track), "sig1") is None
    worker._store(str(track), "sig1", {"path": str(track), "ok": False, "error": "x"})
    assert worker.cached(str(track), "sig1") is None


def test_a_damaged_cache_file_is_analyzed_again(tmp_path):
    track = tmp_path / "a.mp3"
    track.write_bytes(b"x" * 100)
    worker._store(str(track), "sig1", {"path": str(track), "ok": True, "bpm": 124.0, "cues": list(range(500))})
    f = worker._cache_dir() / (worker._key(str(track), "sig1") + ".json.gz")
    good = f.read_bytes()
    for i in range(10, len(good)):              # one wrong byte, anywhere
        f.write_bytes(good[:i] + bytes([good[i] ^ 0xFF]) + good[i + 1:])
        hit = worker.cached(str(track), "sig1")
        assert hit is None or hit["cues"] == list(range(500))
    f.write_bytes(good)
    assert worker.cached(str(track), "sig1")["bpm"] == 124.0


def test_png_and_rounded():
    img = rounded(20, 20, 6, "#ff0000", "#000000", outline="#00ff00")
    assert img.shape == (20, 20, 3) and img.dtype == np.uint8
    assert tuple(img[0, 0]) == (0, 0, 0)          # corner shows what's behind
    assert img[10, 10, 0] == 255                   # middle is the fill
    data = png_bytes(img)
    assert data.startswith(b"\x89PNG") and zlib.decompress(data[data.index(b"IDAT") + 4:-16])
