"""Easier to use: "needs a look" flags, waiting for Serato to close, drag and drop, watching, the first-run tour."""

import os
import time

import pytest

from queset.review import review_reasons
from queset.watch import WatchState


def _res(**kw):
    res = {"ok": True, "bpm": 124.0, "duration": 240.0, "grid_source": "Serato", "warning": "",
           "blocks": [[0, "mid"], [15, "full"], [30, "low"], [45, "full"]],
           "cues": [{"kind": "intro", "position_ms": 100, "pad": 0, "name": "Intro", "color": "00ff00", "bar": 1},
                    {"kind": "drop", "position_ms": 60000, "pad": 1, "name": "Drop 1", "color": "ff0000", "bar": 33},
                    {"kind": "breakdown", "position_ms": 90000, "pad": 2, "name": "Breakdown", "color": "0000ff",
                     "bar": 49},
                    {"kind": "drop", "position_ms": 150000, "pad": 3, "name": "Drop 2", "color": "ff0000",
                     "bar": 81}]}
    for c in res["cues"]:
        c["time"] = c["position_ms"] / 1000
    res["bars"] = [i * 1.935 for i in range(124)]
    res["waveform"] = {k: [0.5] * 400 for k in ("peak", "low", "mid", "high")}
    res.update(kw)
    return res


def test_a_clear_track_needs_no_look():
    assert review_reasons(_res()) == []


def test_reasons():
    assert any("drop" in r for r in review_reasons(_res(cues=_res()["cues"][:1] + _res()["cues"][2:3])))
    assert any("tempo" in r.lower() for r in review_reasons(_res(bpm=87.0)))
    assert any("Serato" in r for r in review_reasons(_res(grid_source="QueSet")))
    assert review_reasons(_res(grid_source="QueSet"), use_serato_grid=False) == []
    assert any("energy" in r for r in review_reasons(_res(blocks=[[i * 15, "full"] for i in range(8)])))
    assert review_reasons({"ok": False, "error": "x"}) == []


def test_watch_folder_reports_only_new_finished_files(tmp_path):
    music = tmp_path / "music"
    music.mkdir()
    (music / "old.mp3").write_bytes(b"x" * 10)
    st = WatchState(tmp_path / "watch.json")
    assert st.scan_folders([str(music)]) == []             # first look: what's there isn't new
    new = music / "sub" / "new.mp3"
    new.parent.mkdir()
    new.write_bytes(b"y" * 10)
    (music / "notes.txt").write_text("not a track")
    later = time.time() + 60
    assert st.scan_folders([str(music)], now=later) == []  # seen once: might still be downloading
    assert st.scan_folders([str(music)], now=later) == [str(new)]
    assert st.scan_folders([str(music)], now=later) == []  # reported once
    st.save()
    again = WatchState(tmp_path / "watch.json")              # remembered after a restart
    assert again.scan_folders([str(music)], now=later) == []
    assert again.scan_folders([str(tmp_path / "unplugged")]) == []


def test_watch_playlists_wait_for_serato_analysis(tmp_path):
    st = WatchState(tmp_path / "watch.json")
    assert st.scan_playlists(["Deep"], [("Deep", ["1", "2"])], {"1", "2"}) == []
    lists = [("Deep", ["1", "2", "3", "4"]), ("Other", ["9"])]
    assert st.scan_playlists(["Deep"], lists, {"1", "2", "3"}) == ["3"]       # 4 isn't analyzed yet
    assert st.scan_playlists(["Deep"], lists, {"1", "2", "3", "4"}) == ["4"]
    assert st.scan_playlists(["Deep"], lists, {"1", "2", "3", "4"}) == []
    st.forget([], [])
    assert st.playlists == {}


# ------------------------------------------------------------------------------------------------ the window
def _app(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    from queset.app import QueSetApp
    return root, QueSetApp(root)


def _pump(root, app, seconds=0.3):
    end = time.time() + seconds
    while time.time() < end:
        root.update()
        time.sleep(0.02)


def _add(app, tmp_path, name, res):
    p = tmp_path / f"{name}.mp3"
    p.write_bytes(b"")
    app._add_paths([str(p)])
    t = app.tracks[str(p)]
    t.result = dict(res, path=str(p))
    app._set_row(t)
    return t


def test_needs_a_look_flag_filter_and_looks_fine(tmp_path, monkeypatch):
    root, app = _app(tmp_path, monkeypatch)
    try:
        good = _add(app, tmp_path, "good", _res())
        bad = _add(app, tmp_path, "bad", _res(bpm=80.0))
        app._refresh_counts()
        assert app.tree.set(str(bad.path), "status") == "Needs a look"
        assert app.tree.set(str(good.path), "status") == "Ready to write"
        assert "1 needs a look" in app.look_btn.cget("text")
        app._toggle_look_only()
        assert app.tree.get_children() == (str(bad.path),)
        app.tree.selection_set(str(bad.path))
        _pump(root, app)
        assert "Needs a look" in app.detail_note.cget("text")      # its own line under the facts
        app._mark_fine()
        assert app.tree.set(str(bad.path), "status") == "Ready to write"
        assert not app.look_only                         # nothing left to look at: the full list is back
        assert len(app.tree.get_children()) == 2
    finally:
        root.destroy()


def test_write_waits_for_serato_to_close(tmp_path, monkeypatch):
    import queset.soundcloud as sc
    root, app = _app(tmp_path, monkeypatch)
    try:
        t = _add(app, tmp_path, "t", _res())
        started = []
        monkeypatch.setattr(app, "_start", lambda write, targets: started.append((write, targets)))
        app._wait_for_serato([t])
        assert app.tree.set(str(t.path), "status") == "Waiting for Serato to close"
        assert "Waiting for Serato" in app.status.cget("text")
        app._cancel_wait()
        assert not app.pending_write and app.tree.set(str(t.path), "status") == "Ready to write"
        # Serato open, then closed: the write starts by itself
        state = {"running": True}
        monkeypatch.setattr(sc, "serato_running", lambda: state["running"])
        monkeypatch.setattr("queset.app.time.sleep", lambda s: None)
        app._wait_for_serato([t])
        state["running"] = False
        deadline = time.time() + 5
        while not started and time.time() < deadline:
            _pump(root, app, 0.1)
        assert started == [(True, [t])]
        assert not app.pending_write
    finally:
        root.destroy()


def test_dropped_folders_and_files_are_added(tmp_path, monkeypatch):
    root, app = _app(tmp_path, monkeypatch)
    try:
        folder = tmp_path / "drop"
        (folder / "sub").mkdir(parents=True)
        (folder / "a.mp3").write_bytes(b"")
        (folder / "sub" / "b.flac").write_bytes(b"")
        (folder / "cover.jpg").write_bytes(b"")
        single = tmp_path / "c.wav"
        single.write_bytes(b"")
        app.add_dropped([str(folder), str(single), str(tmp_path / "readme.txt")])
        deadline = time.time() + 5                  # folders are searched in the background
        while len(app.tracks) < 3 and time.time() < deadline:
            _pump(root, app, 0.05)
        assert len(app.tracks) == 3
        assert "Added 3" in app.status.cget("text")
        app.add_dropped([str(single)])
        assert "Nothing new" in app.status.cget("text")
    finally:
        root.destroy()


def test_watched_tracks_are_written_unless_unsure_or_hand_cued(tmp_path, monkeypatch):
    import queset.soundcloud as sc
    from queset import serato
    root, app = _app(tmp_path, monkeypatch)
    try:
        monkeypatch.setattr(sc, "serato_running", lambda: False)
        hand = tmp_path / "hand.mp3"
        monkeypatch.setattr(serato, "read_cues", lambda p: [serato.Cue(0, 1000, "#ff0000", "my cue")]
                            if str(p) == str(hand) else [])
        started = []
        monkeypatch.setattr(app, "_start", lambda write, targets: started.append((write, [t.title for t in targets])))
        sure = _add(app, tmp_path, "sure", _res())
        unsure = _add(app, tmp_path, "unsure", _res(bpm=80.0))
        handed = _add(app, tmp_path, "hand", _res())
        app.auto_keys.update(str(t.path) for t in (sure, unsure, handed))
        app._auto_after_analysis()
        deadline = time.time() + 5
        while not started and time.time() < deadline:
            _pump(root, app, 0.1)
        assert started == [(True, ["sure"])]
        assert not app.auto_keys
    finally:
        root.destroy()


def test_watch_finds_new_files_and_analyzes_them(tmp_path, monkeypatch):
    root, app = _app(tmp_path, monkeypatch)
    try:
        started = []
        monkeypatch.setattr(app, "_start", lambda write, targets: started.append((write, len(targets))))
        f = tmp_path / "new.mp3"
        f.write_bytes(b"")
        app._watch_found([str(f)], [])
        assert str(f) in app.tracks and str(f) in app.auto_keys
        assert started == [(False, 1)]
    finally:
        root.destroy()


def test_first_run_tour(tmp_path, monkeypatch):
    root, app = _app(tmp_path, monkeypatch)
    try:
        root.geometry("1010x690+0+0")
        _pump(root, app, 1.0)                       # it opens by itself the first time
        assert app.tour is not None and app.tour.active
        for _ in range(3):
            app.tour.next()
            root.update()
        assert not app.tour.active
        assert app.settings["tour_done"]
    finally:
        root.destroy()
    root, app = _app(tmp_path, monkeypatch)
    try:
        _pump(root, app, 1.0)
        assert app.tour is None                     # not again
        app.start_tour()
        assert app.tour.active
        app.tour.finish()
    finally:
        root.destroy()


def test_settings_watch_tab_saves(tmp_path, monkeypatch):
    root, app = _app(tmp_path, monkeypatch)
    try:
        app._open_settings(tab=2)
        root.update()
        win = app._settings_win
        assert win.winfo_exists()
        win.destroy()
    finally:
        root.destroy()


def test_watch_state_file_survives_garbage(tmp_path):
    (tmp_path / "watch.json").write_text("{not json")
    st = WatchState(tmp_path / "watch.json")
    assert st.folders == {} and st.playlists == {}
    st.save()
    assert os.path.exists(tmp_path / "watch.json")
