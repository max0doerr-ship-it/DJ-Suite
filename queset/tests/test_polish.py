"""The look-and-feel helpers: readable flag text, drawn check boxes, the window opening where it was closed."""

import json

import numpy as np
import pytest

from queset.theme import contrast_text
from queset.ui_assets import checkbox


def test_flag_text_reads_on_every_serato_color():
    from queset.cuetypes import SERATO_COLORS
    from queset.theme import screen_color
    assert contrast_text("#00ffff") == "#0b0d11"      # light cyan: dark text
    assert contrast_text("#0050ff") == "#ffffff"      # deep blue: white text
    for hex_rgb in SERATO_COLORS.values():
        assert contrast_text(screen_color(hex_rgb)) in ("#0b0d11", "#ffffff")


def test_checkbox_images():
    on = checkbox(18, True, "#5b8cff", "#222632", "#3a4152", "#171a21")
    off = checkbox(18, False, "#5b8cff", "#222632", "#3a4152", "#171a21")
    assert on.shape == off.shape == (18, 18, 3)
    assert on[9, 2].tolist() != off[9, 2].tolist()       # filled vs. empty box
    assert on.max() == 255                                # the white tick


def _app(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    from queset.app import QueSetApp
    return root, QueSetApp(root)


def test_window_size_is_remembered(tmp_path, monkeypatch):
    root, app = _app(tmp_path, monkeypatch)
    try:
        root.geometry("1010x680+0+0")     # fits the 1024x768 screen of the CI runners, with a Mac's menu bar and Dock
        root.update()
        app._save_window()
        saved = json.loads((tmp_path / "appdata" / "QueSet" / "settings.json").read_text())["window"]
        assert saved["geometry"].startswith("1010x680")
        assert saved["zoomed"] is False
    finally:
        root.destroy()
    root, app = _app(tmp_path, monkeypatch)
    try:
        root.update()
        assert root.winfo_width() == 1010 and root.winfo_height() == 690
    finally:
        root.destroy()


def test_bad_saved_window_falls_back(tmp_path, monkeypatch):
    folder = tmp_path / "appdata" / "QueSet"
    folder.mkdir(parents=True)
    (folder / "settings.json").write_text(json.dumps({"window": {"geometry": "garbage", "zoomed": False}}))
    root, app = _app(tmp_path, monkeypatch)
    try:
        root.update()
        assert root.winfo_width() >= 1000
        app._set_status("Wrote cues to 3 track(s).")
        app._set_status("Couldn't play: boom")
        app._open_settings()
        app._open_settings()            # a second click brings the same window forward
        wins = [w for w in root.winfo_children() if w.winfo_class() == "Toplevel"]
        assert len(wins) == 1
    finally:
        root.destroy()
