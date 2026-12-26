"""Regression tests for the third heavy bug check: damaged tags and files, odd settings, big libraries, memory."""

import gzip
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from queset import serato, settings, worker, written  # noqa: E402
from queset.pipeline import analyze_file  # noqa: E402
from queset.review import review_reasons  # noqa: E402

SR = 44100


def _ffmpeg(dst, *args):
    try:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args, str(dst)], check=True)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("ffmpeg not available")
    return dst


@pytest.fixture(scope="module")
def noise_wav(tmp_path_factory):
    p = tmp_path_factory.mktemp("n") / "n.wav"
    sf.write(p, (np.random.default_rng(0).standard_normal(SR * 3) * 0.1).astype(np.float32), SR)
    return p


@pytest.fixture(scope="module")
def house_mp3(tmp_path_factory):
    from synth import HOUSE, make_track, write_file
    x, _, _ = make_track(bpm=124.0, structure=HOUSE[:3], seed=5)
    p = tmp_path_factory.mktemp("h") / "house.mp3"
    try:
        write_file(p, x, ["-b:a", "192k"])
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("ffmpeg not available")
    return p


# ---------------------------------------------------------------------------------------------------- Serato tags

def test_a_cut_short_cue_entry_is_skipped_not_fatal(tmp_path, noise_wav):
    """A damaged Markers2 tag with a CUE entry cut short made read_cues raise: the detail panel, the "written by
    QueSet?" scan and the watcher's hand-cue check all lost the whole track."""
    f = tmp_path / "t.mp3"
    _ffmpeg(f, "-i", str(noise_wav), "-c:a", "libmp3lame")
    good = serato.cue_entry(serato.Cue(0, 1000, "CC0000", "Drop"))
    short = serato.Entry("CUE", good.data[:7])
    loop_short = serato.Entry("LOOP", b"\x00\x01")
    payload = serato.build_payload([good, short, loop_short])
    from mutagen.id3 import GEOB
    kind, tags = serato._open(f)
    tags.tags.add(GEOB(encoding=0, mime="application/octet-stream", desc=serato.GEOB_V2,
                       data=serato.encode_id3(payload)))
    tags.save()
    assert [c.name for c in serato.read_cues(f)] == ["Drop"]
    assert serato.read_loops(f) == []
    serato.write_cues(f, [serato.Cue(0, 500, "00CC00", "Intro")])       # and the track can still be written
    assert [c.name for c in serato.read_cues(f)] == ["Intro"]


def test_flac_with_a_damaged_tag_can_still_be_written(tmp_path, noise_wav):
    """The FLAC writer copied the old tag's last character into the new one; a damaged tag ending in a non-ASCII
    character made every write to that track fail with UnicodeDecodeError."""
    f = tmp_path / "t.flac"
    _ffmpeg(f, "-i", str(noise_wav), "-c:a", "flac")
    from mutagen.flac import FLAC
    tags = FLAC(str(f))
    tags[serato.FLAC_V2] = "AQ\u00e9x\u00c3"
    tags.save()
    serato.write_cues(f, [serato.Cue(0, 1234, "CC0000", "Drop")])
    assert [(c.position_ms, c.name) for c in serato.read_cues(f)] == [(1234, "Drop")]


def test_backup_log_appends_and_stays_valid_json(tmp_path):
    """The backup was rewritten whole after every track (a 2000-track write rewrote megabytes 2000 times)."""
    log = serato.BackupLog(tmp_path / "bk")
    for i in range(300):
        log.add(Path(f"t{i}.mp3"), {"Serato Markers2": "x" * 50, "n": str(i)})
        if i in (0, 1, 299):
            items = json.loads(log.path.read_text(encoding="utf-8"))     # valid after every single track
            assert len(items) == i + 1 and items[-1]["path"] == f"t{i}.mp3"
    log2 = serato.BackupLog(tmp_path / "bk")
    assert log2.path != log.path


def test_serato_check_survives_non_ascii_process_names(monkeypatch):
    """tasklist writes in the console's code page; a process with an accented name made the strict decode raise,
    and Write did nothing at all."""
    import queset.soundcloud as sc

    class Done:
        stdout = '"Serato DJ Pro.exe","123"\r\n"Caf\u00e9 Player.exe","9"\r\n'.encode("cp850") + b"\x81\x8d\xff"
    monkeypatch.setattr(sc.os, "name", "nt")
    monkeypatch.setattr(sc.sys, "platform", "win32")
    monkeypatch.setattr(sc.subprocess, "run", lambda *a, **k: Done())
    assert sc.serato_running() is True
    Done.stdout = b'"explorer.exe","1"\r\n\x81\x8d'
    assert sc.serato_running() is False


def test_serato_check_on_a_mac_never_guesses(monkeypatch):
    import queset.soundcloud as sc

    class Done:
        stdout = "/sbin/launchd\n/Applications/Serato DJ Pro.app/Contents/MacOS/Serato DJ Pro\n".encode()
    monkeypatch.setattr(sc.sys, "platform", "darwin")
    monkeypatch.setattr(sc.subprocess, "run", lambda *a, **k: Done())
    assert sc.serato_running() is True
    Done.stdout = b"/sbin/launchd\nCaf\xc3\xa9 Player\n"
    assert sc.serato_running() is False

    def cant(*a, **k):
        raise OSError("no ps")
    monkeypatch.setattr(sc.subprocess, "run", cant)
    assert sc.serato_running() is True      # can't tell: Serato's files are left alone


# ---------------------------------------------------------------------------------------------------- odd audio

def test_a_silent_track_gets_no_cues(tmp_path):
    f = _ffmpeg(tmp_path / "silence.mp3", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", "200")
    res = analyze_file(str(f), settings.defaults())
    assert not res["ok"] and res["error"] == "The track is silent."


def test_no_steady_beat_needs_a_look(tmp_path):
    """A drone or noise got 8 confident cues (drops included) and, with a Serato grid, would be written by the
    watcher without anyone looking."""
    f = _ffmpeg(tmp_path / "tone.wav", "-f", "lavfi", "-i", "sine=f=440:r=22050", "-t", "150")
    res = analyze_file(str(f), settings.defaults())
    assert res["ok"] and res["beat_clarity"] < 1.5
    assert any("No steady beat" in r for r in review_reasons(res, use_serato_grid=False))


def test_a_real_beat_is_clear(house_mp3):
    res = analyze_file(str(house_mp3), settings.defaults())
    assert res["ok"] and res["beat_clarity"] > 10
    assert not any("steady beat" in r for r in review_reasons(res))


def test_unreadable_files_say_why_in_words(tmp_path):
    for name, data in (("empty.mp3", b""), ("text.mp3", b"hello, not audio")):
        (tmp_path / name).write_bytes(data)
        res = analyze_file(str(tmp_path / name), settings.defaults())
        assert not res["ok"]
        assert res["error"] == "QueSet can't read this file: it's empty, damaged, or not really MP3 audio."
    gone = analyze_file(str(tmp_path / "gone.mp3"), settings.defaults())
    assert "isn't there any more" in gone["error"]


def test_wrong_extension_is_flagged_before_write(tmp_path, house_mp3):
    """An MP3 named .flac plays and analyzes fine, but its tags can't be written: say so at analysis, not at Write."""
    import shutil
    f = tmp_path / "really_mp3.flac"
    shutil.copy(house_mp3, f)
    res = analyze_file(str(f), settings.defaults())
    assert res["ok"] and res["unwritable"] and "wrong file extension" in res["warning"]
    assert any("can't write" in r for r in review_reasons(res))
    from queset.app import write_error_text
    with pytest.raises(Exception) as info:
        serato.write_cues(f, [serato.Cue(0, 1, "CC0000", "x")])
    assert "isn't really FLAC audio" in write_error_text(info.value, f)


def test_overview_in_blocks_matches_the_whole_track_at_once():
    """The waveform overview is filtered block by block (memory); the numbers must not change."""
    from scipy.signal import butter, sosfilt
    from queset.audio import DecodedAudio, overview
    x = (np.random.default_rng(3).standard_normal(22050 * 70) * 0.2).astype(np.float32)
    got = overview(DecodedAudio(x, 22050, 44100, "pcm"))
    columns = int(np.clip(len(x) / 22050 * 25, 1600, 24000))
    n = len(x) // columns
    usable = x[: n * columns]
    low = sosfilt(butter(2, 200, "low", fs=22050, output="sos"), usable)
    high = sosfilt(butter(2, 3000, "high", fs=22050, output="sos"), usable)
    lo = np.sqrt(np.mean(low.reshape(columns, n) ** 2, axis=1))
    hi = np.sqrt(np.mean(high.reshape(columns, n) ** 2, axis=1)) * 3.0
    mi = np.sqrt(np.mean((usable - low - high).reshape(columns, n) ** 2, axis=1)) * 1.6
    assert np.allclose(got["low"], np.round(lo / (lo + mi + hi + 1e-9), 3), atol=1.1e-3)
    assert np.allclose(got["high"], np.round(hi / (lo + mi + hi + 1e-9), 3), atol=1.1e-3)


# ---------------------------------------------------------------------------------------------------- settings, logs, cache

@pytest.mark.parametrize("saved", [{"max_cues": "8"}, {"max_cues": None}, {"phrase_spacing_bars": 0},
                                   {"intro_loop_bars": "8"}, {"cue_types": {"drop": {"name": 5, "color": "zz"}}},
                                   {"recent_folders": "C:\\music"}, {"watch_playlists": None}, {"window": []},
                                   {"use_serato_grid": "no"}, [], "text"])
def test_settings_of_the_wrong_type_fall_back_per_setting(tmp_path, monkeypatch, saved):
    """A max_cues of "8" (an older build, a hand edit) made every single analysis fail."""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    (tmp_path / "QueSet").mkdir()
    (tmp_path / "QueSet" / "settings.json").write_text(json.dumps(saved))
    assert settings.load() == settings.defaults()


def test_good_settings_survive_next_to_bad_ones(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    (tmp_path / "QueSet").mkdir()
    (tmp_path / "QueSet" / "settings.json").write_text(json.dumps(
        {"max_cues": 12, "fill_phrases": False, "outro_loop_bars": 3,
         "cue_types": {"drop": {"name": "  Big drop ", "color": "cc0044"}}, "recent_folders": ["a", 5, "b"]}))
    s = settings.load()
    assert s["max_cues"] == 8 and s["fill_phrases"] is False and s["outro_loop_bars"] == 8
    assert s["cue_types"]["drop"]["name"] == "Big drop" and s["cue_types"]["drop"]["color"] == "CC0044"
    assert s["recent_folders"] == ["a", "b"]


def test_damaged_written_log_starts_over(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(written, "_data", None)
    (tmp_path / "QueSet").mkdir()
    (tmp_path / "QueSet" / "written.json").write_text(json.dumps({"a.mp3": None}))
    assert written.when("a.mp3") is None           # TypeError used to escape and stop tracks being added
    written.mark(["b.mp3"])
    assert written.when("b.mp3")
    monkeypatch.setattr(written, "_data", None)


def test_cache_survives_damage_and_prunes(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    track = tmp_path / "t.mp3"
    track.write_bytes(b"x" * 100)
    worker._store(str(track), "s", {"path": str(track), "ok": True, "bpm": 1.0})
    f = next((tmp_path / "appdata" / "QueSet" / "cache").glob("*.json.gz"))
    f.write_bytes(gzip.compress(b"[1, 2]"))
    assert worker.cached(str(track), "s") is None                  # a list, not a result
    f.write_bytes(gzip.compress(b'{"ok": true, "bpm": 1')[:-6])     # cut short by a crash
    assert worker.cached(str(track), "s") is None
    monkeypatch.setattr(worker, "CACHE_LIMIT", 5)
    monkeypatch.setattr(worker, "_stores", 0)
    for i in range(12):
        t = tmp_path / f"t{i}.mp3"
        t.write_bytes(b"y")
        worker._store(str(t), "s", {"path": str(t), "ok": True})
    worker._prune(tmp_path / "appdata" / "QueSet" / "cache", every=1)
    assert len(list((tmp_path / "appdata" / "QueSet" / "cache").glob("*.json.gz"))) == 5


# ---------------------------------------------------------------------------------------------------- audition

def test_audition_clips_alternate_and_are_cleaned_up(tmp_path, noise_wav):
    from queset.player import Player
    p = Player()
    p._dir = tmp_path
    for _ in range(4):
        p.play(str(noise_wav), 0.5)
    deadline = time.time() + 10
    while p.playing_from is None and time.time() < deadline:
        time.sleep(0.02)
    time.sleep(0.3)
    clips = list(tmp_path.glob("queset-audition-*.wav"))
    assert 1 <= len(clips) <= 2
    errors = []
    p.play(str(tmp_path / "missing.mp3"), 0.0, on_error=errors.append)
    deadline = time.time() + 5
    while not errors and time.time() < deadline:
        time.sleep(0.02)
    assert errors and str(errors[0])
    p.cleanup()
    assert not list(tmp_path.glob("queset-audition-*.wav"))


# ---------------------------------------------------------------------------------------------------- the window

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
    if a.tour is not None:
        a.tour.finish()
    yield a
    root.destroy()


def _pump(app, seconds=0.3):
    end = time.time() + seconds
    while time.time() < end:
        app.root.update()
        time.sleep(0.01)


def _res(path, **kw):
    cues = [{"pad": i, "kind": k, "name": k.title(), "color": "CC0000", "time": i * 30.0, "bar": 1 + i * 16,
             "position_ms": i * 30000} for i, k in enumerate(("intro", "drop", "breakdown", "drop"))]
    res = {"path": str(path), "ok": True, "bpm": 124.0, "duration": 240.0, "bars": [i * 1.935 for i in range(124)],
           "blocks": [[0, "mid"], [15, "full"], [60, "low"], [90, "full"]], "offset_ms": 0, "cues": cues,
           "grid_source": "Serato", "warning": "", "loops": [],
           "waveform": {k: np.full(400, 0.5, np.float32) for k in ("peak", "low", "mid", "high")}}
    res.update(kw)
    return res


def _add(app, tmp_path, name, **kw):
    p = tmp_path / name
    p.write_bytes(b"")
    app._add_paths([str(p)])
    t = app.tracks[str(p)]
    t.result = _res(p, **kw)
    app._set_row(t)
    return t


def test_same_track_in_another_case_is_added_once(app, tmp_path, monkeypatch):
    import queset.app as app_mod
    monkeypatch.setattr(app_mod.os.path, "normcase", lambda p: p.lower())      # as on Windows
    a = tmp_path / "Track.mp3"
    a.write_bytes(b"")
    app._add_paths([str(a), str(tmp_path / "TRACK.MP3"), str(tmp_path / "._Track.mp3")])
    assert list(app.tracks) == [str(a)]


def test_clicking_a_track_does_not_recheck_every_track(app, tmp_path, monkeypatch):
    """Every click ran the "needs a look" checks on the whole list (~40 ms with 3000 tracks)."""
    import queset.review as review
    tracks = [_add(app, tmp_path, f"t{i}.mp3") for i in range(30)]
    app._refresh_counts()
    calls = []
    real = review.review_reasons
    monkeypatch.setattr(review, "review_reasons", lambda *a, **k: calls.append(1) or real(*a, **k))
    for t in tracks[:5]:
        app.tree.selection_set(str(t.path))
        app._on_select()
        app._refresh_counts()
    assert calls == []
    tracks[0].result = _res(tracks[0].path, bpm=80.0)             # a new result is checked again
    assert tracks[0].look_reasons() and calls == [1]


def test_failed_write_shows_why(app, tmp_path):
    t = _add(app, tmp_path, "a.mp3")
    app.tree.selection_set(str(t.path))
    app.events.put(("write_error", t, "the file is read-only or open in another program", 1))
    app._poll()
    assert app.tree.set(str(t.path), "status") == "Write failed"
    assert "read-only" in app.detail_note.cget("text")
    app.events.put(("written", t, None, 1))
    app._poll()
    assert app.tree.set(str(t.path), "status").startswith("Written")
    assert "failed" not in app.detail_note.cget("text")


def test_tracks_that_failed_are_counted_as_failed_not_unanalyzed(app, tmp_path):
    _add(app, tmp_path, "a.mp3")
    bad = _add(app, tmp_path, "b.mp3")
    bad.result = {"path": str(bad.path), "ok": False, "error": "The track is silent."}
    app._set_row(bad)
    app._refresh_counts()
    assert "1 failed" in app.count_label.cget("text")
    assert "not analyzed yet" not in app.status.cget("text")
    assert "couldn't be read" in app.status.cget("text")
    app.tree.selection_set(str(bad.path))
    app._show_detail()
    assert app.detail_note.cget("text") == "The track is silent."


def test_pad_pictures_are_not_kept_for_every_window_size(app, tmp_path):
    t = _add(app, tmp_path, "a.mp3")
    app.tree.selection_set(str(t.path))
    app._show_detail()
    _pump(app, 0.2)
    for w in range(1000, 1400, 20):
        app.root.geometry(f"{w}x760")
        _pump(app, 0.03)
        app._draw_pads()
    pads = [k for k in app.img._keep if isinstance(k, tuple) and k[:1] == ("pad",)]
    assert len(pads) <= 9                 # one size: up to 8 colours and the empty pad


def test_zoomed_waveforms_are_not_cached(app, tmp_path):
    t = _add(app, tmp_path, "a.mp3")
    app.tree.selection_set(str(t.path))
    app._show_detail()
    _pump(app, 0.2)
    for _ in range(10):
        app.wave.zoom(1.5)
        app.wave.redraw()
    assert len(app.wave._images) <= 1


def test_folders_are_searched_in_the_background(app, tmp_path):
    folder = tmp_path / "usb"
    for sub in ("b", "a"):
        (folder / sub).mkdir(parents=True)
        for n in ("2.mp3", "1.flac", "._1.mp3", "x.txt"):
            (folder / sub / n).write_bytes(b"")
    app._load_folder(str(folder))
    assert "Looking for tracks" in app.status.cget("text")
    deadline = time.time() + 5
    while len(app.tracks) < 4 and time.time() < deadline:
        _pump(app, 0.05)
    assert [Path(k).relative_to(folder).as_posix() for k in app.tracks] == ["a/1.flac", "a/2.mp3", "b/1.flac",
                                                                           "b/2.mp3"]


def test_undo_runs_in_the_background_and_restores(app, tmp_path, noise_wav):
    f = tmp_path / "u.mp3"
    _ffmpeg(f, "-i", str(noise_wav), "-c:a", "libmp3lame")
    serato.write_cues(f, [serato.Cue(0, 100, "CC0000", "Mine")])
    app._add_paths([str(f)])
    log = serato.BackupLog(settings.app_dir() / "backups")
    log.add(f, serato.write_cues(f, [serato.Cue(0, 999, "00CC00", "Intro")]))
    import queset.app as app_mod
    app_mod.messagebox.askyesno, old = (lambda *a, **k: True), app_mod.messagebox.askyesno
    try:
        app._undo()
        assert app.busy
        deadline = time.time() + 10
        while app.busy and time.time() < deadline:
            _pump(app, 0.05)
    finally:
        app_mod.messagebox.askyesno = old
    assert not app.busy and "Restored 1" in app.status.cget("text")
    assert [c.name for c in serato.read_cues(f)] == ["Mine"]


def test_a_written_track_stays_cached(tmp_path, monkeypatch):
    """Writing tags gives the file a new date, so the cache missed and every written track was analyzed all over
    again (Analyze all after Write all: 5.2 s -> 0.4 s for 7 tracks here)."""
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    track = tmp_path / "t.mp3"
    track.write_bytes(b"x" * 100)
    res = {"path": str(track), "ok": True, "bpm": 124.0, "_sig": "s",
           "waveform": {"peak": np.array([0.5, 0.25], np.float32)}}
    track.write_bytes(b"x" * 140)                  # the write: new size and date
    assert worker.cached(str(track), "s") is None
    worker.restamp(str(track), "s", res)
    hit = worker.cached(str(track), "s")
    assert hit["bpm"] == 124.0 and hit["waveform"]["peak"] == [0.5, 0.25] and "_sig" not in hit


def test_undo_of_a_damaged_backup_says_so_and_frees_the_window(app, tmp_path, monkeypatch):
    folder = settings.app_dir() / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "run-20260101-000000.json").write_text("[{not json")
    import queset.app as app_mod
    shown = []
    monkeypatch.setattr(app_mod.messagebox, "askyesno", lambda *a, **k: True)
    monkeypatch.setattr(app_mod.messagebox, "showerror", lambda *a, **k: shown.append(a))
    app._undo()
    deadline = time.time() + 10
    while app.busy and time.time() < deadline:
        _pump(app, 0.05)
    assert not app.busy and shown and "Undo failed" in app.status.cget("text")
