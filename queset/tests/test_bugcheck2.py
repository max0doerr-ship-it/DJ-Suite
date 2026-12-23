"""Regression tests for bugs found in the second deep bug check (after build 24)."""

import bisect
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from synth import HOUSE, SR, make_track  # noqa: E402
from test_detection import to_audio  # noqa: E402
from queset import serato, settings, soundcloud as sc  # noqa: E402
from queset.analysis import Analysis, Section, analyze  # noqa: E402
from queset.compare import compare  # noqa: E402
from queset.pipeline import analyze_file  # noqa: E402
from queset.planner import plan_cues  # noqa: E402

SC_DATA = Path(__file__).parent / "data" / "soundcloud"
SC_TRACK, SC_LENGTH = "2449255971", 218000


def _ffmpeg(src, dst, *args):
    try:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), *args, str(dst)], check=True)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("ffmpeg not available")


# ---------------------------------------------------------------------------------------------------------- analysis

def test_silent_lead_in_bar_1_is_where_the_music_starts():
    """A minute of silence before the music used to put bar 1 eight bars early, with a Build cue in the silence."""
    x, _, _ = make_track(bpm=124, structure=HOUSE, lead_in=0.15, seed=3)
    silence = 60.0
    a = analyze(to_audio(np.concatenate([np.zeros(int(SR * silence), np.float32), x])))
    assert abs(a.bar_times[0] - (silence + 0.15)) < 0.01
    assert all(s.time >= silence for s in a.sections)
    got = {}
    for s in a.sections:
        got.setdefault(s.kind, []).append(s.bar)
    assert got == {"intro": [1], "drop": [33, 73], "breakdown": [49], "build": [65], "outro": [105]}


def test_groove_and_build_never_share_a_pad():
    """Kick back in for the build-up after a breakdown: Groove and Build both landed on the same bar (two pads, one
    spot). The build wins."""
    structure = [(16, {"kick", "hat"}), (16, {"kick", "hat", "bass", "clap", "chords"}), (16, {"pad", "hat"}),
                 (8, {"kick", "hat", "pad", "snareroll", "riser"}), (32, {"kick", "hat", "bass", "clap", "chords"}),
                 (16, {"kick", "hat"})]
    x, _, _ = make_track(bpm=124, structure=structure, lead_in=0.2, seed=1)
    a = analyze(to_audio(x))
    bars = [s.bar for s in a.sections]
    assert len(bars) == len(set(bars))
    assert ("build", 49) in [(s.kind, s.bar) for s in a.sections]
    cues = plan_cues(a)
    assert len({c.bar for c in cues}) == len(cues)


def test_spare_pads_never_before_the_track_starts():
    """A SoundCloud grid starts up to 7 bars before 0:00; a phrase cue there was written at 0 ms, off the grid."""
    bar_times = -5.0 + np.arange(120) * 2.0
    a = Analysis(120.0, 0.5, 0.0, 0, 0, 230.0, bar_times, np.zeros(120), [],
                 [Section("drop", 60, float(bar_times[59]))], [])
    cues = plan_cues(a)
    assert len(cues) > 1 and all(c.time >= 0 for c in cues)


# ---------------------------------------------------------------------------------------------------------- SoundCloud

@pytest.fixture
def sc_result(tmp_path):
    import shutil
    d = tmp_path / "Metadata" / "SoundCloud"
    d.mkdir(parents=True)
    for ext in (".xml", ".ovb"):
        shutil.copy(SC_DATA / (SC_TRACK + ext), d / (SC_TRACK + ext))
    cfg = settings.defaults()
    cfg["sc_lengths"] = {SC_TRACK: SC_LENGTH}
    res = analyze_file(str(d / f"{SC_TRACK}.xml"), cfg)
    assert res["ok"], res.get("trace")
    return res


def test_soundcloud_waveform_bar_numbers_match_the_pads(sc_result):
    """The waveform and the accuracy report counted bars from 0:00, the pads from the phrase before it (2 bars
    apart on this track)."""
    bars = sc_result["bars"]
    for c in sc_result["cues"]:
        if c["kind"] != "intro":            # the intro sits on the first beat, which can be mid-bar
            assert bisect.bisect_right(bars, c["time"] + 1e-3) == c["bar"], c


def test_waveform_bar_of_a_cue_on_a_bar_line(sc_result):
    """Bars are rounded to the millisecond; a cue right on a bar line read as the bar before it."""
    from queset.waveview import WaveformView

    class Fake:
        result = sc_result
    for c in sc_result["cues"]:
        if c["kind"] != "intro":
            assert WaveformView._bar_of(Fake(), c["time"]) == c["bar"], c


def test_waveform_snap_never_goes_before_zero(sc_result):
    from queset.waveview import WaveformView

    class Fake:
        result = sc_result
    assert sc_result["bars"][0] < 0
    assert WaveformView._snap(Fake(), 0.0, beats=False) >= 0
    assert WaveformView._snap(Fake(), 0.2, beats=False) >= 0


def test_soundcloud_write_can_skip_the_serato_check(tmp_path, monkeypatch):
    """Writing a SoundCloud playlist ran tasklist (about 0.3 s) for every track."""
    import shutil
    xml = tmp_path / "SoundCloud" / f"{SC_TRACK}.xml"
    xml.parent.mkdir()
    shutil.copy(SC_DATA / f"{SC_TRACK}.xml", xml)
    looks = []
    monkeypatch.setattr(sc, "serato_running", lambda: bool(looks.append(1)))
    cues = [sc.XmlCue(0, 1000, "CC0000", "Intro")]
    sc.write_xml_cues(xml, cues)
    assert len(looks) == 1
    monkeypatch.setattr(sc.time, "monotonic", lambda now=sc.time.monotonic(): now)      # the next tracks, right after
    for _ in range(3):
        sc.write_xml_cues(xml, cues, check_serato=False)
    assert len(looks) == 1, "checked again"
    assert sc.read_xml_cues(xml)[0].name == "Intro"


# ---------------------------------------------------------------------------------------------------------- reports

def test_compare_phrase_bars_follow_the_tracks_phrases():
    """A track with a 4-bar lead-in has its phrases on bars 5, 13, 21 ...; the report assumed 1, 9, 17."""
    bars = [i * 2.0 for i in range(64)]
    blocks = [[0.0, "mid"]] + [[bars[b], "full"] for b in range(4, 64, 8)]
    res = {"bars": bars, "blocks": blocks, "cues": []}
    rows = {r["hand_name"]: r for r in compare([{"name": "a", "position_ms": 8000},
                                                {"name": "b", "position_ms": 16000}], res)["rows"]}
    assert rows["a"]["phrase_bar"] is True       # bar 5
    assert rows["b"]["phrase_bar"] is False      # bar 9


# ---------------------------------------------------------------------------------------------------------- files

def test_id3v23_tags_stay_v23(tmp_path):
    """mutagen turned every ID3v2.3 tag into v2.4 on write (and on undo)."""
    from mutagen.id3 import ID3
    wav = tmp_path / "a.wav"
    import soundfile as sf
    sf.write(wav, np.zeros(44100, np.float32), 44100)
    mp3 = tmp_path / "a.mp3"
    _ffmpeg(wav, mp3, "-c:a", "libmp3lame", "-id3v2_version", "3", "-metadata", "title=Hello", "-metadata",
            "date=2019")
    assert ID3(mp3).version[:2] == (2, 3)
    log = serato.BackupLog(tmp_path / "bk")
    log.add(mp3, serato.write_cues(mp3, [serato.Cue(0, 100, "CC0000", "Intro")]))
    tags = ID3(mp3)
    assert tags.version[:2] == (2, 3) and mp3.read_bytes()[:4] == b"ID3\x03" and str(tags["TIT2"]) == "Hello"
    assert serato.read_cues(mp3)[0].name == "Intro"
    serato.undo_backup(log.path)
    assert ID3(mp3).version[:2] == (2, 3) and serato.read_cues(mp3) == []


def test_audition_starts_on_the_cue(tmp_path):
    """MP3 frames are stamped ~25 ms in, so the audition (and its playhead) started 25 ms before the cue."""
    from queset.audio import decode
    from queset.player import _segment
    rng = np.random.default_rng(1)
    wav = tmp_path / "n.wav"
    import soundfile as sf
    sf.write(wav, (rng.standard_normal(44100 * 8) * 0.2).astype(np.float32), 44100)
    mp3 = tmp_path / "n.mp3"
    _ffmpeg(wav, mp3, "-c:a", "libmp3lame", "-b:a", "320k")
    ref = decode(mp3)
    seg = _segment(str(mp3), 4.0, 1.0).astype(np.float32).mean(axis=1)[::2]     # 44.1k -> ~22.05k
    want = ref.samples[int(4.0 * ref.sr) - 400:int(4.0 * ref.sr) + 8000]
    lag = int(np.argmax(np.correlate(want, seg[:7000], "valid"))) - 400
    assert abs(lag) <= 2, lag


def test_damaged_settings_file_falls_back_to_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    (tmp_path / "QueSet").mkdir()
    (tmp_path / "QueSet" / "settings.json").write_text(json.dumps({"cue_types": {"intro": "oops"}}))
    assert settings.load() == settings.defaults()
    s = settings.defaults()
    s["max_cues"] = 5
    settings.save(s)
    assert settings.load()["max_cues"] == 5
    assert not (tmp_path / "QueSet" / "settings.tmp").exists()


# ---------------------------------------------------------------------------------------------------------- window

@pytest.fixture
def app(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    from queset.app import QueSetApp
    a = QueSetApp(root)
    yield a
    root.destroy()


def _ok_result(path):
    return {"path": str(path), "ok": True, "bpm": 124.0, "duration": 200.0, "bars": [i * 1.935 for i in range(100)],
            "blocks": [], "offset_ms": 0, "waveform": {"peak": [0.5] * 10, "low": [0.3] * 10, "mid": [0.3] * 10,
                                                       "high": [0.3] * 10},
            "cues": [{"pad": 0, "kind": "intro", "name": "Intro", "color": "00CC00", "time": 0.0, "bar": 1,
                      "position_ms": 0}]}


def test_written_edits_show_as_written_and_analysis_keeps_edits(app, tmp_path):
    f = tmp_path / "a.mp3"
    f.write_bytes(b"")
    app._add_paths([str(f)])
    t = app.tracks[str(f)]
    t.result, t.edited = _ok_result(f), True
    # an analysis that finishes after the user edited the cues must not throw the edits away
    app.events.put(("analyzed", t, _ok_result(f) | {"cues": []}, 1))
    app.events.put(("written", t, None, 1))
    app._poll()
    assert t.edited and len(t.result["cues"]) == 1
    assert "Written" in app.tree.item(str(f))["values"][2]


def test_one_bad_event_does_not_stop_the_window(app):
    from queset.app import Track
    app._set_busy(True)
    gone = Track(Path("removed.mp3"))          # not in the list: updating its row raises
    app.events.put(("write_error", gone, "PermissionError", 1))
    app.events.put(("call", lambda: 1 / 0))
    app.events.put(("finished", False, 0, 0))
    app._poll()
    assert not app.busy
