import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from queset.compare import bar_position, compare  # noqa: E402


def test_compare_matches_and_grid():
    bars = [0.5 + i * 2.0 for i in range(64)]        # 120 BPM, 2 s bars
    result = {"bpm": 120.0, "offset_ms": 26.0, "bars": bars,
              "cues": [{"name": "Intro", "position_ms": 526, "bar": 1, "kind": "intro"},
                       {"name": "Drop 1", "position_ms": 64526, "bar": 33, "kind": "drop"}]}
    hand = [{"name": "start", "position_ms": 530}, {"name": "drop", "position_ms": 64526 + 400},
            {"name": "vocal", "position_ms": 30526}]
    rep = compare(hand, result)
    assert rep["hand_cues"] == 3 and rep["matched_within_half_beat"] == 1
    rows = {r["hand_name"]: r for r in rep["rows"]}
    assert rows["start"]["phrase_bar"] and abs(rows["start"]["on_bar_line_ms"] - 4) < 0.5
    assert rows["drop"]["delta_ms"] == -400
    assert abs(bar_position(bars, 0.5 + 15 * 2.0) - 16) < 1e-9
