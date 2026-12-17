"""Quantize: cues and loops land exactly on Serato's grid, whatever grid QueSet found the sections on."""

import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from queset.quantize import quantize, serato_grid  # noqa: E402
from queset.tempogrid import TempoGrid  # noqa: E402

DATA = Path(__file__).parent / "data" / "soundcloud"
BEAT = 60 / 128
BAR = 4 * BEAT


def _res(cues, loops=(), offset=0):
    return {"offset_ms": offset, "cues": [dict(c) for c in cues], "loops": [dict(lp) for lp in loops]}


def test_cues_go_to_seratos_bar_lines():
    g = TempoGrid.steady(128.0, 0.100)
    bar16 = 0.100 + 16 * BAR
    res = _res([{"kind": "intro", "position_ms": 160},                                 # 60 ms late
                {"kind": "drop", "position_ms": int(bar16 * 1000) - 47},               # 47 ms early
                {"kind": "drop", "position_ms": int((bar16 + 32 * BAR + BEAT) * 1000)},  # a beat late
                {"kind": "breakdown", "position_ms": int((bar16 + 8 * BAR - 1.3 * BEAT) * 1000)}],
               [{"kind": "intro", "start_ms": 160, "end_ms": 160 + int(8 * BAR * 1000) + 5}], offset=26)
    quantize(res, g)
    pos = [c["position_ms"] for c in res["cues"]]
    assert pos == [100, round(bar16 * 1000), round((bar16 + 32 * BAR) * 1000), round((bar16 + 8 * BAR) * 1000)]
    assert res["cues"][0]["time"] == pytest.approx(0.074)        # decoded time = Serato time - offset
    lp = res["loops"][0]
    assert (lp["start_ms"], lp["end_ms"]) == (100, round((0.100 + 8 * BAR) * 1000))


def test_hand_edited_cues_keep_their_beat():
    g = TempoGrid.steady(128.0, 0.0)
    res = _res([{"kind": "drop", "position_ms": int((16 * BAR + 2 * BEAT) * 1000) + 30}])
    quantize(res, g, by_hand=True)
    assert res["cues"][0]["position_ms"] == round((16 * BAR + 2 * BEAT) * 1000)


def test_bars_follow_a_tempo_change():
    g = TempoGrid(((0.0, 120.0), (64.0, 128.0)))      # 32 bars at 120, then 128
    t = 64.0 + 4 * BAR
    res = _res([{"kind": "drop", "position_ms": int(t * 1000) + 40}])
    quantize(res, g)
    assert res["cues"][0]["position_ms"] == round(t * 1000)


def test_reads_the_grid_of_a_soundcloud_track(tmp_path):
    (tmp_path / "SoundCloud").mkdir()
    xml = tmp_path / "SoundCloud" / "2449255971.xml"
    shutil.copy(DATA / "2449255971.xml", xml)
    g = serato_grid(xml)
    assert g is not None and g.markers[0][1] == pytest.approx(130.0, abs=0.01)
    plain = tmp_path / "SoundCloud" / "1.xml"
    plain.write_text("<SSLMetadata><BPM>128</BPM></SSLMetadata>")
    assert serato_grid(plain) is None             # a BPM alone doesn't say where the bars are
