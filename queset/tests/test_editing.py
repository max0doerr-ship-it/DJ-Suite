"""Editing cues on the waveform, and saved loops: planning them and writing them to the file."""

import shutil
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from queset import serato  # noqa: E402
from queset.analysis import Analysis, Section  # noqa: E402
from queset.planner import plan_loops  # noqa: E402
from queset.settings import defaults  # noqa: E402

BAR = 240 / 125      # 1.92 s


def _analysis(sections, n_bars=128, lead=0.2):
    bars = lead + np.arange(n_bars) * BAR
    return Analysis(bpm=125.0, beat_period=60 / 125, first_beat=lead, downbeat_phase=0, phrase_phase=0,
                    duration=float(bars[-1] + BAR + 3), bar_times=bars, bar_level=np.ones(n_bars),
                    block_labels=["full"] * (n_bars // 8), sections=sections,
                    phrase_bars=list(range(1, n_bars + 1, 8)))


def test_loops_on_intro_and_outro():
    an = _analysis([Section("intro", 1, 0.2), Section("drop", 33, 0.2 + 32 * BAR),
                    Section("outro", 113, 0.2 + 112 * BAR)])
    intro, outro = plan_loops(an, 8, 16)
    assert (intro.kind, intro.time, intro.end) == ("intro", pytest.approx(0.2), pytest.approx(0.2 + 8 * BAR))
    assert (outro.kind, outro.bar) == ("outro", 113)
    assert outro.end - outro.time == pytest.approx(16 * BAR)
    assert outro.end <= an.duration


def test_outro_loop_without_an_outro_section_goes_after_the_last_drop():
    an = _analysis([Section("intro", 1, 0.2), Section("drop", 65, 0.2 + 64 * BAR)])
    loops = plan_loops(an, 8, 8)
    assert [lp.kind for lp in loops] == ["intro", "outro"]
    out = loops[1]
    assert out.time > 0.2 + 64 * BAR and (out.bar - 1) % 8 == 0 and out.end <= an.duration


def test_loops_off():
    an = _analysis([Section("intro", 1, 0.2), Section("outro", 113, 0.2 + 112 * BAR)])
    assert plan_loops(an, 0, 0) == []
    assert [lp.kind for lp in plan_loops(an, 0, 8)] == ["outro"]


def test_loop_entry_layout_matches_serato():
    """The byte layout documented by serato-tags (Serato's own default loop: 0 to 2086 ms, unlocked)."""
    e = serato.loop_entry(serato.Loop(0, 0, 2086, ""))
    assert e.data == bytes.fromhex("0000 00000000 00000826 ffffffff 0027aae1 0000") + b"\x00"
    lp = serato.parse_loop(serato.loop_entry(serato.Loop(3, 1500, 17000, "Intro loop", locked=True)))
    assert (lp.index, lp.start_ms, lp.end_ms, lp.name, lp.color, lp.locked) == (3, 1500, 17000, "Intro loop",
                                                                                  "27AAE1", True)


def test_writing_loops_keeps_the_djs_own_loops(tmp_path):
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not available")
    import synth
    audio, _, _ = synth.make_track(124.0)
    f = tmp_path / "t.mp3"
    synth.write_file(f, audio[: 44100 * 20], ["-c:a", "libmp3lame"])
    cues = [serato.Cue(0, 150, "00CC00", "Intro")]
    mine = serato.Loop(0, 4000, 6000, "My loop")
    serato.write_cues(f, cues)          # no loops given: the file's loops are left alone
    assert serato.read_loops(f) == []
    # the DJ's own loop in slot 0, as Serato writes it
    _write_entries(f, serato.read_entries(f) + [serato.loop_entry(mine)])
    serato.write_cues(f, cues)
    assert [lp.name for lp in serato.read_loops(f)] == ["My loop"]

    q = [serato.Loop(0, 150, 15633, "Intro loop"), serato.Loop(0, 100000, 115000, "Outro loop")]
    serato.write_cues(f, cues, q)
    got = serato.read_loops(f)
    assert [(lp.index, lp.name) for lp in got] == [(0, "My loop"), (1, "Intro loop"), (2, "Outro loop")]
    # writing again replaces QueSet's loops instead of piling up copies
    q[0].start_ms = 300
    serato.write_cues(f, cues, q)
    got = serato.read_loops(f)
    assert [(lp.index, lp.name, lp.start_ms) for lp in got] == [(0, "My loop", 4000), (1, "Intro loop", 300),
                                                                 (2, "Outro loop", 100000)]
    assert serato.read_cues(f) == cues
    # loops turned off: QueSet's loops go, the DJ's stays
    serato.write_cues(f, cues, [])
    assert [lp.name for lp in serato.read_loops(f)] == ["My loop"]


def _write_entries(f, entries):
    from mutagen.id3 import GEOB
    kind, mf = serato._open(f)
    data = serato.encode_id3(serato.build_payload(entries))
    mf.tags.delall(f"GEOB:{serato.GEOB_V2}")
    mf.tags.add(GEOB(encoding=0, mime="application/octet-stream", desc=serato.GEOB_V2, data=data))
    mf.save()


def test_pipeline_gives_loops(tmp_path):
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not available")
    import synth
    from queset.pipeline import analyze_file
    audio, _, beat = synth.make_track(124.0)
    f = tmp_path / "t.wav"
    synth.write_file(f, audio, ["-c:a", "pcm_s16le"])
    res = analyze_file(str(f), defaults())
    assert res["ok"], res.get("trace")
    loops = {lp["kind"]: lp for lp in res["loops"]}
    intro = next(c for c in res["cues"] if c["kind"] == "intro")
    assert loops["intro"]["start_ms"] == intro["position_ms"]
    # no Outro hotcue; the outro loop still starts where the outro is (bar 105 of the synthetic house track)
    assert not [c for c in res["cues"] if c["kind"] == "outro"]
    assert loops["outro"]["bar"] == 105
    assert loops["intro"]["end"] - loops["intro"]["time"] == pytest.approx(32 * beat, abs=0.002)


# ---------------------------------------------------------------------------------------------------- the editor

@pytest.fixture
def view():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    from queset.waveview import WaveformView
    types = defaults()["cue_types"]
    edits = []
    v = WaveformView(root, on_edit=lambda: edits.append(1), cue_types=lambda: types)
    v.pack(fill="x")
    root.geometry("1000x260")
    bars = [round(0.2 + k * BAR, 3) for k in range(128)]

    def cue(pad, kind, name, bar):
        t = bars[bar - 1]
        return {"pad": pad, "kind": kind, "name": name, "color": types[kind]["color"], "time": t, "bar": bar,
                "position_ms": int(round(t * 1000))}
    result = {"ok": True, "duration": bars[-1] + BAR, "bars": bars, "blocks": [], "offset_ms": 0,
              "waveform": {"peak": [0.5] * 240, "low": [0.3] * 240, "mid": [0.3] * 240, "high": [0.3] * 240},
              "cues": [cue(0, "intro", "Intro", 1), cue(1, "drop", "Drop 1", 33), cue(2, "breakdown", "Breakdown", 49),
                       cue(3, "drop", "Drop 2", 65), cue(4, "outro", "Outro", 113)],
              "loops": [{"kind": "intro", "name": "Intro loop", "time": bars[0], "end": bars[8], "bar": 1,
                         "start_ms": 200, "end_ms": int(bars[8] * 1000)},
                        {"kind": "outro", "name": "Outro loop", "time": bars[112], "end": bars[120], "bar": 113,
                         "start_ms": int(bars[112] * 1000), "end_ms": int(bars[120] * 1000)}]}
    v.show(result)
    root.update()
    yield v, result, edits
    root.destroy()


def test_retype_renumbers_drops(view):
    v, r, edits = view
    brk = r["cues"][2]
    v._retype(brk, "drop")
    assert [c["name"] for c in sorted(r["cues"], key=lambda c: c["time"])] == \
        ["Intro", "Drop 1", "Drop 2", "Drop 3", "Outro"]
    v.undo()
    assert [c["name"] for c in sorted(r["cues"], key=lambda c: c["time"])] == \
        ["Intro", "Drop 1", "Breakdown", "Drop 2", "Outro"]
    assert len(edits) == 2


def test_arrow_keys_move_a_cue_and_its_loop(view):
    v, r, _ = view
    outro = r["cues"][4]
    v._sel = outro
    v._nudge(1, beats=False)
    assert outro["bar"] == 114 and outro["time"] == r["bars"][113]
    loop = r["loops"][1]
    assert loop["time"] == pytest.approx(outro["time"]) and loop["end"] - loop["time"] == pytest.approx(8 * BAR,
                                                                                                         abs=2e-3)
    assert loop["start_ms"] == outro["position_ms"]
    v._nudge(-1, beats=True)
    assert outro["time"] == pytest.approx(r["bars"][113] - BAR / 4, abs=2e-3)
    v.undo()
    v.undo()
    assert outro["bar"] == 113 and r["loops"][1]["time"] == r["bars"][112]


def test_add_delete_and_custom_names(view):
    v, r, _ = view
    v._add(None, "phrase", r["bars"][80])
    names = [c["name"] for c in sorted(r["cues"], key=lambda c: c["time"])]
    assert "Bar 81" in names and [c["pad"] for c in sorted(r["cues"], key=lambda c: c["time"])] == list(range(6))
    d1 = next(c for c in r["cues"] if c["name"] == "Drop 1")
    d1["name"], d1["custom"] = "BIG DROP", True
    v._delete(next(c for c in r["cues"] if c["name"] == "Drop 2"))
    assert [c["name"] for c in sorted(r["cues"], key=lambda c: c["time"])] == \
        ["Intro", "BIG DROP", "Breakdown", "Bar 81", "Outro"]
    v.undo()
    assert len(r["cues"]) == 6


def test_nudge_stops_at_the_first_bar_inside_the_track(view):
    v, r, _ = view
    r["bars"] = [-3.64, -1.72] + r["bars"]       # phrase-grid bars before 0:00, as SoundCloud results keep them
    intro = r["cues"][0]
    v._sel = intro
    v._nudge(-1, beats=False)
    assert intro["time"] == pytest.approx(0.2)


def test_zoom_keeps_the_time_under_the_mouse_and_maps_cues(view):
    v, r, _ = view
    v.update()
    w = v.winfo_width()
    t_mouse = v._t(w * 0.25)
    v.zoom(4, at_x=w * 0.25)
    assert v.zoomed
    assert v._t(w * 0.25) == pytest.approx(t_mouse, abs=0.05)
    v0, v1 = v._view
    assert v1 - v0 == pytest.approx(r["duration"] / 4, rel=1e-6)
    drop = r["cues"][1]
    assert v._t(v._x(drop["time"])) == pytest.approx(drop["time"], abs=1e-6)
    # zooms in no further than 4 bars, and never scrolls past either end
    for _ in range(30):
        v.zoom(2)
    assert v._view[1] - v._view[0] == pytest.approx(4 * BAR, rel=1e-6)
    v.scroll_to(float("inf"))
    assert v._view[1] == pytest.approx(r["duration"])
    v.scroll_to(-50)
    assert v._view[0] == 0.0
    v.zoom_reset()
    assert not v.zoomed


def test_nudging_off_screen_scrolls_the_view(view):
    v, r, _ = view
    v.zoom(16, at_x=0)
    outro = r["cues"][4]
    v._sel = outro
    v._nudge(1, beats=False)
    assert v._view[0] <= outro["time"] <= v._view[1]


def test_render_at_every_zoom(view):
    v, r, _ = view
    r["waveform"] = {k: list(np.linspace(0.1, 1, 6000)) for k in ("peak", "low", "mid", "high")}
    for f in (1, 3, 40):
        v.zoom_reset()
        v.zoom(f, at_x=300)
        img = v._render(r, 900, 150)
        assert img.shape == (150, 900, 3) and img.max() > 100


def test_photo_keeps_every_pixel(view):
    """Pictures go to Tk as raw PPM; the pixels must come out unchanged (a byte >= 0x80 included)."""
    from queset.ui_assets import photo
    v, _, _ = view
    img = (np.arange(6 * 9 * 3) * 37 % 256).astype(np.uint8).reshape(6, 9, 3)
    p = photo(img, v)
    assert (p.width(), p.height()) == (9, 6)
    for x, y in ((0, 0), (8, 5), (3, 2), (7, 1)):
        assert tuple(int(c) for c in p.get(x, y)) == tuple(int(c) for c in img[y, x])
