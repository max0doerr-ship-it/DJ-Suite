"""On Windows (CI): the window really gets QueSet's big (taskbar) and small (title bar) icons."""

import os
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Win32 icons")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_window_has_taskbar_icon():
    import ctypes
    import tkinter as tk
    from ctypes import wintypes

    from queset.app import set_windows_taskbar_icon

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.update()
    ico = Path(__file__).resolve().parents[1] / "assets" / "icon.ico"
    set_windows_taskbar_icon(root, ico)
    user32 = ctypes.windll.user32
    user32.GetParent.restype = wintypes.HWND
    user32.SendMessageW.restype = wintypes.LPARAM
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
    big = user32.SendMessageW(hwnd, 0x007F, 1, 0)     # WM_GETICON, ICON_BIG
    small = user32.SendMessageW(hwnd, 0x007F, 0, 0)
    root.destroy()
    assert big and small
