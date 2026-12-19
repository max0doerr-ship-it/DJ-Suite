"""Regression tests for bugs found in the build 18 bug check."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from queset import serato, updater, worker  # noqa: E402
from queset.analysis import Analysis, Section  # noqa: E402
from queset.cuetypes import DEFAULT_CUE_TYPES, CueType  # noqa: E402
from queset.planner import PlanSettings, plan_cues  # noqa: E402


def _analysis():
    import numpy as np
    bars = np.arange(128) * 2.0
    secs = [Section("intro", 1, 0.0), Section("drop", 33, 64.0), Section("breakdown", 65, 128.0),
            Section("drop", 97, 192.0)]
    return Analysis(124.0, 0.5, 0.0, 0, 0, 260.0, bars, np.zeros(128), [], secs, list(range(1, 129, 8)))


@pytest.mark.parametrize("name", ["Intro1", "Mix in 2", "Intro"])
def test_cue_names_ending_in_a_digit(name):
    types = dict(DEFAULT_CUE_TYPES)
    types.pop("predrop")        # this test is about names; pre-drop cues have their own test
    types["intro"] = CueType("intro", name, "00CC00", 0)
    cues = plan_cues(_analysis(), PlanSettings(max_cues=3, fill_phrases=False, cue_types=types))
    # the intro has the top priority whatever it is called
    assert [c.name for c in cues] == [name, "Drop 1", "Breakdown"]


def test_backups_of_two_runs_in_one_second(tmp_path):
    a = serato.BackupLog(tmp_path)
    a.add(Path("one.mp3"), {"x": "1"})
    b = serato.BackupLog(tmp_path)
    b.add(Path("two.mp3"), {"x": "2"})
    assert a.path != b.path
    assert json.loads(a.path.read_text())[0]["path"] == "one.mp3"
    assert serato.latest_backup(tmp_path) == b.path


def test_cache_misses_after_an_update(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    track = tmp_path / "t.mp3"
    track.write_bytes(b"x" * 100)
    worker._store(str(track), "sig", {"path": str(track), "ok": True, "bpm": 124.0})
    assert worker.cached(str(track), "sig") is not None
    monkeypatch.setattr(updater, "BUILD", updater.BUILD + 1)
    assert worker.cached(str(track), "sig") is None


def test_search_box_hint_keeps_the_list(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    from queset.app import QueSetApp
    try:
        app = QueSetApp(root)
        music = tmp_path / "music"
        music.mkdir()
        for n in ("a.mp3", "b.mp3"):
            (music / n).write_bytes(b"")
        app._add_paths([str(music / "a.mp3"), str(music / "b.mp3")])
        root.update()
        app.search_entry.event_generate("<FocusIn>")
        app.search_entry.event_generate("<FocusOut>")
        root.update()
        assert len(app.tree.get_children()) == 2      # clicking in and out of search used to hide every track
        app._add_paths([str(music) + "/a.mp3"])       # same file, spelled differently
        assert len(app.tracks) == 2
    finally:
        root.destroy()


def test_pre_drop_cue_8_bars_before_each_drop():
    cues = plan_cues(_analysis(), PlanSettings(max_cues=8, fill_phrases=False))
    drops = [c for c in cues if c.kind == "drop"]
    pre = [c for c in cues if c.kind == "predrop"]
    assert pre and all(any(d.bar - p.bar == 8 for d in drops) for p in pre)


def test_queset_inside_dj_suite_never_updates_from_the_queset_repo(tmp_path, monkeypatch):
    from queset import updater

    exe_dir = tmp_path / "DJ Suite" / "queset" / "dist" / "QueSet"
    exe_dir.mkdir(parents=True)
    assert not updater.in_dj_suite(exe_dir)
    (tmp_path / "DJ Suite" / "djsuite.py").write_text("")
    assert updater.in_dj_suite(exe_dir)

    monkeypatch.setattr(updater.sys, "frozen", True, raising=False)
    monkeypatch.setattr(updater.os, "name", "nt")
    monkeypatch.setattr(updater, "install_dir", lambda: exe_dir)
    assert not updater.is_installed_build()
    assert updater.check_and_download() is None
