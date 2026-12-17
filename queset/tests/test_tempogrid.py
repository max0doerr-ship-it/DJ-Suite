"""Beat grids with tempo changes (Serato DJ Pro 5): reading them, and cues that follow them."""

import base64
import struct
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from queset import soundcloud as sc  # noqa: E402
from queset.tempogrid import TempoGrid, from_serato_beatgrid  # noqa: E402

DATA = Path(__file__).parent / "data" / "soundcloud"


def _tempo_map(markers, layout=36):
    out = b"\x02" + len(markers).to_bytes(3, "big")
    for t, bpm in markers:
        rec = struct.pack(">d", t) + b"\x00\x00\x00\x01" + struct.pack(">ddd", 0.0, bpm, 0.25)
        out += rec + (b"\x01" + b"\x00" * 8 if layout == 45 else b"")
    if layout == 36:
        out += b"\x01" + b"\x00" * 8
    return out


def test_one_marker_layout_matches_serato_3():
    real = base64.b64decode("AgAAAUBA3PRJbBXaAAAAAQAAAAAAAAAAQGBAATVVthU/0AAAAAAAAAEAAAAAAAAAAA==")
    (t, bpm), = sc.parse_tempo_map(real)
    assert _tempo_map([(t, bpm)]) == real     # the test helper writes exactly what Serato writes
    assert t == pytest.approx(33.727, abs=1e-3) and bpm == pytest.approx(130.0, abs=1e-3)


@pytest.mark.parametrize("layout", [36, 45])
def test_several_markers(layout):
    data = _tempo_map([(0.5, 120.0), (128.5, 128.0), (200.0, 126.0)], layout)
    assert sc.parse_tempo_map(data) == [(0.5, 120.0), (128.5, 128.0), (200.0, 126.0)]


def test_unknown_layout_falls_back_with_a_warning():
    data = _tempo_map([(0.5, 120.0), (128.5, 128.0)]) + b"\x00\x00\x00"
    xml = f"<SSLMetadata><BPM>120</BPM><TempoMap>{base64.b64encode(data).decode()}</TempoMap></SSLMetadata>"
    grid, warning = sc.read_tempo_grid(xml)
    assert grid.markers == ((0.5, 120.0),) and "can't read" in warning
    with pytest.raises(ValueError):
        sc.parse_tempo_map(data)


def test_grid_math():
    g = TempoGrid(((1.0, 120.0), (65.0, 128.0)))
    assert not g.is_steady
    assert g.beat_at(65.0) == pytest.approx(128)
    assert g.time_at(128 + 32) == pytest.approx(65.0 + 32 * 60 / 128)
    assert g.time_at(-2) == pytest.approx(0.0)
    for t in (-3.0, 0.0, 10.3, 64.9, 65.0, 99.0):
        assert g.time_at(g.beat_at(t)) == pytest.approx(t)
    assert g.nearest_beat(65.0 + 7 * 60 / 128 + 0.1) == pytest.approx(65.0 + 7 * 60 / 128)
    assert g.main_bpm(300.0) == 128.0
    assert TempoGrid(((0.0, 128.0), (30.0, 128.1))).is_steady


def test_serato_beatgrid_tag_markers():
    g = from_serato_beatgrid([(0.1, 256), (128.1, 64), (158.1, 128.0)])
    assert [round(b, 3) for _, b in g.markers] == [120.0, 128.0, 128.0]


def test_sections_follow_a_tempo_change():
    """120 BPM for 64 bars, then 128 BPM. Sections every 16 bars must land on the real bar lines."""
    levels = [0.4] * 16 + [1.0] * 16 + [0.1] * 16 + [1.0] * 16 + [0.1] * 16 + [1.0] * 32 + [0.4] * 16
    g = TempoGrid(((0.0, 120.0), (128.0, 128.0)))
    bar_t = g.time_at(np.arange(len(levels) + 1) * 4)
    duration = float(bar_t[-1])
    centers = (np.arange(240) + 0.5) * duration / 240
    e = np.array([levels[min(len(levels) - 1, int(np.searchsorted(bar_t, c, side="right")) - 1)] for c in centers])
    e = e * 40
    an = sc.analyze_with_tempo_changes(e, duration, g)
    drops = [s.time for s in an.sections if s.kind == "drop"]
    breaks = [s.time for s in an.sections if s.kind == "breakdown"]
    assert drops == pytest.approx([bar_t[16], bar_t[48], bar_t[80]], abs=0.05)
    assert breaks == pytest.approx([bar_t[32], bar_t[64]], abs=0.05)
    # bars after the change are 128 BPM long
    assert an.bar_times[100] - an.bar_times[99] == pytest.approx(240 / 128, abs=1e-6)


def test_steady_track_is_unchanged_by_the_tempo_path():
    """A steady grid sent through the tempo-change path gives the same sections as before."""
    text = (DATA / "2449255971.xml").read_text()
    bpm, anchor = sc.read_grid(text)
    e = sc.read_overview(DATA / "2449255971.ovb")
    dur = sc.fit_duration(e, 218.0, bpm, anchor)
    a = sc.analyze_overview(e, dur, bpm, anchor)
    b = sc.analyze_with_tempo_changes(e, dur, TempoGrid(((anchor, bpm), (anchor + 60.0, bpm))))
    assert [(s.kind, round(s.time, 2)) for s in a.sections] == [(s.kind, round(s.time, 2)) for s in b.sections]


def test_file_cues_snap_to_a_serato_grid_with_a_tempo_change(tmp_path):
    """A file whose Serato grid changes tempo: QueSet keeps the grid and puts every cue on one of its beats."""
    import shutil
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not available")
    from mutagen.id3 import GEOB
    from mutagen.wave import WAVE

    import synth
    from queset.pipeline import analyze_file
    from queset.settings import defaults

    audio, _, beat = synth.make_track(124.0)
    f = tmp_path / "t.wav"
    synth.write_file(f, audio, ["-c:a", "pcm_s16le"])
    # Serato's grid: 124 BPM for 128 beats, then a hair faster
    data = (b"\x01\x00" + struct.pack(">I", 2) + struct.pack(">fI", 0.150, 128)
            + struct.pack(">ff", 0.150 + 128 * beat, 124.6) + b"\x00")
    w = WAVE(f)
    if w.tags is None:
        w.add_tags()
    w.tags.add(GEOB(encoding=0, mime="application/octet-stream", desc="Serato BeatGrid", data=data))
    w.save()

    res = analyze_file(str(f), defaults())
    assert res["ok"], res.get("trace")
    assert res["tempo_changes"] and "changes tempo" in res["warning"]
    g = TempoGrid(((0.150, 124.0), (0.150 + 128 * beat, 124.6)))
    for c in res["cues"]:
        t = c["position_ms"] / 1000.0
        assert abs(g.nearest_beat(t) - t) < 0.0011, c
    drops = [c["time"] for c in res["cues"] if c["kind"] == "drop"]
    assert drops and all(abs(d - g.nearest_beat(d)) < 0.0011 for d in drops)   # whole ms
