"""Small always-on-top window that floats over Serato.

Uses pywebview, which shows the UI in the system's own web view (WebKit on Mac,
Edge WebView2 on Windows). Falls back to opening a browser tab if it isn't installed.
"""

from __future__ import annotations

import http.client
import json
import os
import platform
import re
import threading
import time
import urllib.request
import webbrowser
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Callable

from . import window_state
from .serato_find import clear_serato_search, find_in_serato, load_in_serato

WIDTH, HEIGHT, COLLAPSED_HEIGHT = 360, 620, 34
DOCK_SHARE = 0.46  # docked, the panel is as tall as Serato's track list: the bottom ~46% of the screen
DOCK_EDGE = 8  # within this many pixels of the screen's bottom-right corner counts as docked


def _windows_monitor(hwnd):
    """The whole screen a window is on, and its work area (the screen minus the taskbar)."""
    import ctypes
    import ctypes.wintypes as wt

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]

    user32 = ctypes.windll.user32
    user32.MonitorFromWindow.restype = ctypes.c_void_p
    user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, wt.DWORD]
    user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(info)
    user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 2), ctypes.byref(info))  # 2: nearest screen
    return info.rcMonitor, info.rcWork


def _windows_geometry(hwnd):
    """The window's rectangle, its screen's work area (minus the taskbar), and its DPI scale."""
    import ctypes
    import ctypes.wintypes as wt

    user32 = ctypes.windll.user32
    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    scale = (user32.GetDpiForWindow(hwnd) or 96) / 96
    return rect, _windows_monitor(hwnd)[1], scale


_serato_seen = None


def _windows_serato():
    """Serato's main window, or None when it isn't open or is minimised."""
    import ctypes
    import ctypes.wintypes as wt

    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def each(h, _):
        if user32.IsWindowVisible(h) and not user32.IsIconic(h):
            n = user32.GetWindowTextLengthW(h)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(h, buf, n + 1)
            if re.fullmatch(r"Serato DJ( Pro| Lite)?( [\d.]+)?", buf.value):  # not a browser tab about it
                found.append(h)
                return False
        return True

    user32.EnumWindows(each, 0)
    global _serato_seen
    if bool(found) != _serato_seen:  # once per change, so the log shows whether docking found Serato
        _serato_seen = bool(found)
        print("Serato's window: found" if found else "Serato's window: not found, docking to the screen")
    return ctypes.c_void_p(found[0]) if found else None


def _windows_dock_area(hwnd) -> tuple[int, int, int, int]:
    """Where docking lines up to (left, top, right, bottom, physical pixels): the bottom-right of
    Serato's own window, so Segue sits flush on its track list. Serato full screen covers the
    taskbar, and docking to the work area then left a strip of Serato showing under Segue.
    Without Serato open, the work area of the panel's screen."""
    import ctypes
    import ctypes.wintypes as wt

    try:
        serato = _windows_serato()
        if serato:
            r = wt.RECT()
            # The part of the window you see: GetWindowRect adds invisible resize borders.
            if ctypes.windll.dwmapi.DwmGetWindowAttribute(serato, 9, ctypes.byref(r), ctypes.sizeof(r)) == 0:
                screen = _windows_monitor(serato)[0]
            else:
                ctypes.windll.user32.GetWindowRect(serato, ctypes.byref(r))
                screen = _windows_monitor(serato)[1]
            area = (max(r.left, screen.left), max(r.top, screen.top), min(r.right, screen.right), min(r.bottom, screen.bottom))
            if area[2] - area[0] >= 400 and area[3] - area[1] >= 300:  # big enough to sit in
                return area
    except Exception as exc:
        print(f"Find Serato: {exc}")
    work = _windows_monitor(hwnd)[1]
    return work.left, work.top, work.right, work.bottom


def _flush(rect, area, scale) -> bool:
    """The panel sits in the area's bottom-right corner."""
    edge = DOCK_EDGE * scale
    return abs(rect.right - area[2]) <= edge and abs(rect.bottom - area[3]) <= edge


def _windows_glide(hwnd, to: tuple[int, int, int, int], ms: int = 200) -> None:
    """Slide and resize the panel to a spot (x, y, w, h, physical pixels), easing out, instead
    of jumping there. Never activates it, so Serato keeps the keyboard."""
    import ctypes
    import ctypes.wintypes as wt
    import time

    user32 = ctypes.windll.user32
    user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    r = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    start = (r.left, r.top, r.right - r.left, r.bottom - r.top)
    steps = max(1, ms // 16)
    for i in range(1, steps + 1):
        t = 1 - (1 - i / steps) ** 3  # ease out
        x, y, w, h = (round(a + (b - a) * t) for a, b in zip(start, to))
        user32.SetWindowPos(hwnd, ctypes.c_void_p(-1), x, y, w, h, 0x10)  # topmost, SWP_NOACTIVATE
        time.sleep(0.016)


def dock_rect(work: tuple[int, int, int, int], width: int, scale: float, height: int = 0) -> tuple[int, int, int, int]:
    """Where a docked panel goes: flush in the bottom-right corner of the area (left, top,
    right, bottom), as wide as it is now (300–420 points) and as tall as Serato's track list.
    height: the size it had last time it was docked (width and height), which is kept, up to
    most of the area. Physical pixels in and out."""
    left, top, right, bottom = work
    if height:
        w = min(max(width, round(300 * scale)), round((right - left) * 0.7))
        h = min(max(height, round(200 * scale)), bottom - top)
    else:
        w = min(max(width, round(300 * scale)), round(420 * scale), right - left)
        h = min(max(round((bottom - top) * DOCK_SHARE), round(340 * scale)), bottom - top)
    return right - w, bottom - h, w, h


_floating: dict = {}  # where the panel was before it docked, so the dock button can float it back


def _windows_dock(window, toggle: bool = False) -> bool:
    """Glide the panel into the bottom-right corner of Serato's window, over its track list, at
    the size it had there last time. toggle: if it's docked already, glide back to where it
    floated before. Returns whether it's docked now."""
    import ctypes
    from webview.platforms.winforms import BrowserView

    form = BrowserView.instances[window.uid]
    hwnd = ctypes.c_void_p(form.Handle.ToInt64())
    rect, _, scale = _windows_geometry(hwnd)
    area = _windows_dock_area(hwnd)
    if toggle and _flush(rect, area, scale):
        to = _floating.get(window.uid)
        if not to:  # opened docked: float just above where it is, at the same size
            w, h = rect.right - rect.left, rect.bottom - rect.top
            to = (rect.left - round(40 * scale), max(area[1], rect.top - round(60 * scale)), w, h)
        _windows_glide(hwnd, to)
        return False
    _floating[window.uid] = (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
    kept = window_state.load_dock()
    w, h = (round(v * scale) for v in kept) if kept else (min(rect.right - rect.left, round(420 * scale)), 0)
    _windows_glide(hwnd, dock_rect(area, w, scale, h))
    return True


STRIP_LEFT = 110  # the strip starts this many points in, just right of Serato's Autoplay button
STRIP_HEIGHT = 24  # as tall as Serato's bottom bar, so it sits in that bar's row
_strip_from: dict = {}  # while the strip shows: where the panel was, to go back to


def strip_rect(area: tuple[int, int, int, int], scale: float,
               saved: tuple[int, int, int, int] | None = None, full: bool = False) -> tuple[int, int, int, int]:
    """Where the strip goes: one line along the bottom of Serato's window (left, top, right,
    bottom), from just past its Autoplay button to the right edge, where Serato leaves a long
    empty bar. full: over the Autoplay button too, the whole width of Serato. saved: where it
    was moved or resized to last time, if that's still in the area.
    Physical pixels in and out (x, y, w, h)."""
    left, top, right, bottom = area
    edge = DOCK_EDGE * scale
    if saved:
        x, y, w, h = saved
        if x >= left - edge and x + w <= right + edge and y >= top and y + h <= bottom + edge:
            return saved
    h = round(STRIP_HEIGHT * scale)
    w = max(right - left - (0 if full else round(STRIP_LEFT * scale)), round(300 * scale))
    return right - w, bottom - h, w, h


def _windows_strip(window, on: bool, full: bool = False, again: bool = False) -> bool:
    """Glide between the panel and the strip. Returns whether the strip shows now. Leaving the
    strip, the panel always goes to the corner (docked), so Ctrl+Alt+Space swaps between the
    corner and the bar; the dock button still floats it back to where it was before.
    again: the strip shows already; put it back in its standard place (full width or not)."""
    import ctypes
    from webview.platforms.winforms import BrowserView

    form = BrowserView.instances[window.uid]
    hwnd = ctypes.c_void_p(form.Handle.ToInt64())
    rect, _, scale = _windows_geometry(hwnd)
    if not on:
        was = _strip_from.pop(window.uid, None)
        if was:
            area = _windows_dock_area(hwnd)
            edge = DOCK_EDGE * scale
            if abs(was[0] + was[2] - area[2]) > edge or abs(was[1] + was[3] - area[3]) > edge:
                _floating[window.uid] = was  # it floated before the strip: the dock button goes back there
            kept = window_state.load_dock()
            w, h = (round(v * scale) for v in kept) if kept else (min(was[2], round(420 * scale)), 0)
            _windows_glide(hwnd, dock_rect(area, w, scale, h))
        return False
    if window.uid in _strip_from:
        if again:
            _windows_glide(hwnd, strip_rect(_windows_dock_area(hwnd), scale, full=full))
        return True
    area = _windows_dock_area(hwnd)
    x, y, w, h = rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top
    if h < 200 * scale:  # folded to its bar: come back unfolded
        last = window_state.load([(x, y, w, h)])  # any spot will do, only the height matters
        full = round((last["height"] if last else HEIGHT) * scale)
        y = y + h - full if _flush(rect, area, scale) else y
        h = full
    _strip_from[window.uid] = (x, y, w, h)
    saved = window_state.load_strip()
    _windows_glide(hwnd, strip_rect(area, scale, saved and tuple(round(v * scale) for v in saved), full))
    return True


def _windows_fold(window, width: int, height: int) -> None:
    """Fold or unfold to a size in points (what the page measures). pywebview's resize takes
    physical pixels, so on a screen scaled to 150% each fold made the panel a third smaller.
    A docked panel folds down into its corner. Never activates the panel, and leaves a
    minimised one alone."""
    import ctypes
    from webview.platforms.winforms import BrowserView

    form = BrowserView.instances[window.uid]
    hwnd = ctypes.c_void_p(form.Handle.ToInt64())
    user32 = ctypes.windll.user32
    if user32.IsIconic(hwnd):
        return
    rect, _, scale = _windows_geometry(hwnd)
    docked = _flush(rect, _windows_dock_area(hwnd), scale)
    w, h = round(width * scale), round(height * scale)
    x, y = (rect.right - w, rect.bottom - h) if docked else (rect.left, rect.top)
    SWP_NOZORDER, SWP_NOACTIVATE = 0x4, 0x10
    user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    user32.SetWindowPos(hwnd, None, x, y, w, h, SWP_NOZORDER | SWP_NOACTIVATE)


def _windows_is_docked(window) -> bool:
    import ctypes
    from webview.platforms.winforms import BrowserView

    form = BrowserView.instances[window.uid]
    hwnd = ctypes.c_void_p(form.Handle.ToInt64())
    rect, _, scale = _windows_geometry(hwnd)
    return _flush(rect, _windows_dock_area(hwnd), scale)


def _windows_file_drag(window, file: Path) -> bool:
    """Start a normal Windows file drag from the panel, the same as dragging from Explorer,
    so the track can be dropped on a Serato deck or crate."""
    from System import Action, Array, String  # pythonnet, which pywebview uses on Windows
    from System.Windows.Forms import DataFormats, DataObject, DragDropEffects
    from webview.platforms.winforms import BrowserView

    form = BrowserView.instances[window.uid]
    data = DataObject(DataFormats.FileDrop, Array[String]([str(file)]))
    form.Invoke(Action(lambda: form.DoDragDrop(data, DragDropEffects.Copy)))
    return True


def _set_window_icon(form) -> None:
    """Windows: give the panel the Segue icon. pywebview otherwise shows Python's icon in the
    taskbar and in Alt+Tab. Set the WinForms way, on the window's own thread."""
    from System import Action
    from System.Drawing import Icon

    icon = Icon(os.environ.get("DJSUITE_ICON") or str(Path(__file__).with_name("icon.ico")))  # Setwing's, inside it

    def apply():
        form.Icon = icon

    form.BeginInvoke(Action(apply))


def _allow_focus(window, hwnd) -> None:
    """Opened with Serato, the panel is shown without focus, so Serato keeps the keyboard. But
    pywebview does that by making the window one that can never take focus, so typing in Segue
    (naming a gig, pasting the update key) would go to whatever window is in front instead. Once
    the panel is on screen, let a click on it focus it again, like any window."""
    import ctypes

    user32 = ctypes.windll.user32
    GWL_EXSTYLE, WS_EX_NOACTIVATE = -20, 0x08000000
    window.focus = True  # pywebview re-checks this whenever the window is activated
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & ~WS_EX_NOACTIVATE)


HAND_BACK = 3.0  # seconds after the page has loaded in which Windows may still activate the panel


def _hand_back_keyboard(window, stop: threading.Event, seconds: float = HAND_BACK) -> None:
    """Opened with Serato: pywebview shows its window as the active one even with focus=False, and
    then what you type goes to Segue instead of Serato. Give the keyboard straight back to the
    window that had it. A click on Segue is you wanting it there, so that ends this."""
    import ctypes

    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    before, end, given = None, None, False

    def ours(h) -> bool:  # by program: Windows shows the panel before pywebview says which window it is
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(ctypes.c_void_p(h), ctypes.byref(pid))
        return pid.value == os.getpid()

    try:
        while not stop.wait(0.02) and (end is None or time.monotonic() < end):
            if end is None and window.events.loaded.is_set():
                end = time.monotonic() + seconds
            front = user32.GetForegroundWindow()
            if not front:
                continue
            if not ours(front):
                before = front
            elif user32.GetAsyncKeyState(0x01) & 0x8000:
                break
            else:
                serato = before if before and user32.IsWindow(ctypes.c_void_p(before)) else _windows_serato()
                if serato:
                    ok = user32.SetForegroundWindow(ctypes.c_void_p(getattr(serato, "value", serato)))
                    if not given:  # once: this looks 50 times a second
                        print(f"Keyboard: {'given back' if ok else 'Windows kept it on this window'}")
                    given = True
    except Exception as exc:  # never let this take the panel down
        print(f"Keyboard: {exc}")


def _keep_on_top(window, stop: threading.Event, every: float = 1.0, dock_first: bool = False) -> None:
    """Windows: put the panel back above other windows every second.

    pywebview marks the panel always-on-top once, but Windows can still push it behind an app
    that goes full screen or makes itself always-on-top too, which Serato can do. Re-asserting
    the order without taking focus keeps Segue visible and never steals keys from Serato.

    It also notes where the panel is, so Segue opens in the same spot next time."""
    import ctypes
    import ctypes.wintypes

    user32 = ctypes.windll.user32
    HWND_TOPMOST = ctypes.c_void_p(-1)
    SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_NOOWNERZORDER = 0x1, 0x2, 0x10, 0x200
    hwnd, spot, was_docked = None, None, None
    while not stop.wait(every):
        try:
            if not hwnd:
                from webview.platforms.winforms import BrowserView

                form = BrowserView.instances.get(window.uid)
                hwnd = ctypes.c_void_p(form.Handle.ToInt64()) if form else None
                if not hwnd:
                    continue
                try:
                    _set_window_icon(form)
                except Exception as exc:
                    print(f"Window icon: {exc}")
                if dock_first:  # first start, no saved spot: begin docked over Serato's track list
                    dock_first = False
                    try:
                        _windows_dock(window)
                    except Exception as exc:
                        print(f"Dock: {exc}")
            if not user32.IsWindow(hwnd):
                return
            if not getattr(window, "focus", True) and user32.IsWindowVisible(hwnd):
                _allow_focus(window, hwnd)
            if user32.IsIconic(hwnd):  # minimised by the user: leave it alone
                continue
            if user32.GetAsyncKeyState(0x01) & 0x8000:  # mouse held: maybe moving or resizing it
                continue
            user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                                SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_NOOWNERZORDER)
            if spot is not False:  # remembering the spot must never stop the panel staying on top
                try:
                    r = ctypes.wintypes.RECT()
                    if user32.GetWindowRect(hwnd, ctypes.byref(r)):
                        scale = (user32.GetDpiForWindow(hwnd) or 96) / 96  # pywebview places windows in points
                        now = tuple(round(v / scale) for v in (r.left, r.top, r.right - r.left, r.bottom - r.top))
                        if now != spot and window.uid in _strip_from:  # the strip: its own spot
                            window_state.save_strip(*now)
                            spot = now
                        elif now != spot:
                            area = _windows_dock_area(hwnd)
                            bottom = abs(r.bottom - area[3]) <= DOCK_EDGE * scale  # folds into the corner
                            docked = _flush(r, area, scale)
                            window_state.save(*now, bottom=bottom, docked=docked)
                            spot = now
                            if docked != was_docked:  # the page switches to its docked layout
                                was_docked = docked
                                js = f"window.setDocked && setDocked({'true' if docked else 'false'})"
                                threading.Thread(target=window.evaluate_js, args=(js,), daemon=True).start()
                except Exception as exc:
                    print(f"Window spot: {exc}")
                    spot = False  # give up on it for this run
        except Exception as exc:  # never let this take the panel down
            print(f"Keep on top: {exc}")
            hwnd = None
            stop.wait(10)


# Where a native move/resize starts: the title bar, or one of the bottom corners.
_HIT = {"move": 2, "left": 10, "right": 11, "top": 12, "topleft": 13, "topright": 14,  # HTCAPTION, HTLEFT, ...
        "bottom": 15, "bottomleft": 16, "bottomright": 17}


def opacity_value(percent) -> float:
    """The see-through slider's 40–100%, as a fraction. Never fainter than 40%."""
    try:
        p = float(percent)
    except (TypeError, ValueError):
        return 1.0
    return 1.0 if p != p else min(1.0, max(0.4, p / 100))  # p != p: not a number


class SeeThrough:
    """The see-through slider, made so it can never strand the panel.

    Fading a window makes Windows draw it as a layered window, and on some PCs the web view
    inside then stops drawing, leaving a blank panel. So, like changing screen resolution:
    a new level only stays if it's kept (the Keep button, which only a panel that still shows
    can press), and goes back to solid by itself after REVERT_AFTER seconds otherwise. While
    the panel is see-through, Ctrl+Alt+S makes it solid from anywhere. And Segue always opens
    solid: nothing is restored at startup."""

    REVERT_AFTER = 12

    def __init__(self, apply: Callable[[float], None], hotkey=None, on_solid: Callable[[], None] | None = None):
        self._apply = apply  # sets the window's opacity, 0.4–1.0
        self._hotkey = hotkey  # .start()/.stop(): the Ctrl+Alt+S shortcut, Windows only
        self._on_solid = on_solid  # tells the page the slider is back at 100%
        self._timer: threading.Timer | None = None
        self._lock = threading.Lock()
        self.level = 1.0

    def preview(self, percent) -> float:
        """The slider moved: show it, and go back to solid unless it's kept in time."""
        alpha = opacity_value(percent)
        with self._lock:
            self._cancel()
            self._set(alpha)
            if alpha < 1:
                self._timer = threading.Timer(self.REVERT_AFTER, self.solid, kwargs={"tell_page": True})
                self._timer.daemon = True
                self._timer.start()
        return alpha

    def keep(self) -> float:
        with self._lock:
            self._cancel()
        return self.level

    def solid(self, tell_page: bool = False) -> None:
        with self._lock:
            self._cancel()
            if self.level < 1:
                self._set(1.0)
        if tell_page and self._on_solid:
            try:
                self._on_solid()
            except Exception as exc:
                print(f"See-through: {exc}")

    def _cancel(self) -> None:
        if self._timer:
            self._timer.cancel()
            self._timer = None

    def _set(self, alpha: float) -> None:
        self.level = alpha
        self._apply(alpha)
        if self._hotkey:
            self._hotkey.start() if alpha < 1 else self._hotkey.stop()


class _WindowsHotkey:
    """Ctrl+Alt+S from anywhere, only while the panel is see-through, so it never takes the
    keys from Serato the rest of the time. Runs on its own thread with its own message loop."""

    MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, WM_HOTKEY, WM_QUIT = 0x1, 0x2, 0x4000, 0x312, 0x12

    def __init__(self, on_press: Callable[[], None]):
        self._on_press = on_press
        self._tid = None

    def start(self) -> None:
        if self._tid:
            return
        ready = threading.Event()
        threading.Thread(target=self._run, args=(ready,), daemon=True).start()
        ready.wait(2)

    def stop(self) -> None:
        import ctypes

        tid, self._tid = self._tid, None
        if tid:
            ctypes.windll.user32.PostThreadMessageW(tid, self.WM_QUIT, 0, 0)

    def _run(self, ready: threading.Event) -> None:
        import ctypes
        import ctypes.wintypes as wt

        user32 = ctypes.windll.user32
        try:
            if not user32.RegisterHotKey(None, 1, self.MOD_CONTROL | self.MOD_ALT | self.MOD_NOREPEAT, ord("S")):
                print("See-through: Ctrl+Alt+S is taken by another program")
                return
            self._tid = ctypes.windll.kernel32.GetCurrentThreadId()
        finally:
            ready.set()
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == self.WM_HOTKEY:
                threading.Thread(target=self._on_press, daemon=True).start()
        user32.UnregisterHotKey(None, 1)


class _WindowsKeys:
    """Ctrl+Alt hotkeys for the strip, from anywhere. Windows hands Segue the key press while
    Serato keeps the keyboard focus, so nothing is taken from Serato. Ctrl+Alt+Space switches
    between the panel and the strip any time; Ctrl+Alt+Left/Right/Enter only while the strip
    shows, so they're free for other programs the rest of the time."""

    MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, WM_HOTKEY, WM_APP = 0x1, 0x2, 0x4000, 0x312, 0x8000
    TOGGLE = {1: (0x20, "strip")}  # Space
    NAV = {2: (0x25, "prev"), 3: (0x27, "next"), 4: (0x0D, "find")}  # Left, Right, Enter
    KEY_NAMES = {"prev": "Left", "next": "Right", "find": "Enter"}

    def __init__(self, on_key: Callable[[str], None]):
        self._on_key = on_key
        self._tid = None
        self._nav = False

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()

    def nav(self, on: bool) -> None:
        """Turn the strip's arrow and Enter keys on or off."""
        import ctypes

        self._nav = on
        if self._tid:
            ctypes.windll.user32.PostThreadMessageW(self._tid, self.WM_APP, 0, 0)

    def _run(self) -> None:
        import ctypes
        import ctypes.wintypes as wt

        user32 = ctypes.windll.user32
        mods = self.MOD_CONTROL | self.MOD_ALT | self.MOD_NOREPEAT
        names = {i: n for i, (_, n) in {**self.TOGGLE, **self.NAV}.items()}
        for i, (vk, _) in self.TOGGLE.items():
            if not user32.RegisterHotKey(None, i, mods, vk):
                print("Strip: Ctrl+Alt+Space is taken by another program")
        self._tid = ctypes.windll.kernel32.GetCurrentThreadId()
        registered = False
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == self.WM_HOTKEY and msg.wParam in names:
                threading.Thread(target=self._on_key, args=(names[msg.wParam],), daemon=True).start()
            if msg.message in (self.WM_HOTKEY, self.WM_APP) and self._nav != registered:
                for i, (vk, n) in self.NAV.items():  # hotkeys belong to this thread, so (un)register here
                    if not self._nav:
                        user32.UnregisterHotKey(None, i)
                    elif not user32.RegisterHotKey(None, i, mods, vk):  # e.g. a graphics driver's screen-rotate keys
                        print(f"Strip: Ctrl+Alt+{self.KEY_NAMES[n]} is taken by another program")
                registered = self._nav


def _windows_native_move(window, where: str) -> bool:
    """Hand a title-bar drag (or corner resize) to Windows itself, like a normal window.

    pywebview's own drag sends every mouse move through the web page to Python and back, which
    is what made dragging the panel laggy."""
    import ctypes
    from System import Action
    from webview.platforms.winforms import BrowserView

    form = BrowserView.instances[window.uid]
    hwnd = ctypes.c_void_p(form.Handle.ToInt64())
    user32 = ctypes.windll.user32
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    WM_NCLBUTTONDOWN = 0xA1

    def go():
        user32.ReleaseCapture()
        user32.SendMessageW(hwnd, WM_NCLBUTTONDOWN, _HIT[where], None)

    form.BeginInvoke(Action(go))
    return True


class PanelApi:
    """Called from the page: close/collapse buttons, dragging a suggestion out, finding
    a stream in Serato, and opening the set builder."""

    # pywebview exposes every public attribute of this object to the page and walks into it,
    # so anything that isn't a page action stays private (a leading underscore). Exposing the
    # window made pywebview crawl the whole native window, which left the buttons dead.
    def __init__(self, drag_file: Callable[[str], Path | None] | None = None, url: str = ""):
        self._window = None
        self._drag_file = drag_file
        self._url = url
        self._see: SeeThrough | None = None
        self._keys: _WindowsKeys | None = None
        self._strip_lock = threading.Lock()
        self._strip_full = False

    def open_builder(self):
        """The set builder is a full web page, so it opens in the normal browser."""
        webbrowser.open(f"{self._url}/builder")

    def close(self):
        # If the window can't close cleanly (a stuck web view), quit anyway after 3 seconds.
        threading.Timer(3, lambda: os._exit(0)).start()
        self._window.destroy()

    def minimize(self):
        self._window.minimize()

    def set_collapsed(self, collapsed: bool, width: int = WIDTH, height: int = HEIGHT):
        """Fold the panel to its title bar, or back to the size it had before. A docked panel
        folds down into its corner, so the bar stays at the bottom of the screen."""
        width = max(300, int(width or WIDTH))
        height = COLLAPSED_HEIGHT if collapsed else max(200, int(height or HEIGHT))
        if platform.system() == "Windows":
            try:
                return _windows_fold(self._window, width, height)
            except Exception as exc:
                print(f"Fold: {exc}")
        try:
            if platform.system() == "Windows" and _windows_is_docked(self._window):
                from webview.window import FixPoint

                return self._window.resize(width, height, FixPoint.SOUTH | FixPoint.EAST)
        except Exception as exc:
            print(f"Dock check: {exc}")
        self._window.resize(width, height)

    def dock(self) -> bool:
        """Snap into the bottom-right corner, sized to Serato's track list, or float again if
        it's docked already. Returns whether it's docked now."""
        try:
            if platform.system() == "Windows":
                return _windows_dock(self._window, toggle=True)
            import webview

            s = webview.screens[0]
            x, y, w, h = dock_rect((s.x, s.y, s.x + s.width, s.y + s.height), self._window.width, 1.0)
            self._window.resize(w, h)
            self._window.move(x, y)
            return True
        except Exception as exc:  # never let this take the panel down
            print(f"Dock failed: {exc}")
            return False

    def _see_through(self) -> SeeThrough:
        if not self._see:
            def apply(alpha):
                from System import Action
                from webview.platforms.winforms import BrowserView

                form = BrowserView.instances[self._window.uid]

                def go():
                    form.Opacity = alpha

                form.BeginInvoke(Action(go))

            def tell_page():
                self._window.evaluate_js("window.seeReset && seeReset()")

            see = SeeThrough(apply, on_solid=tell_page)
            see._hotkey = _WindowsHotkey(lambda: see.solid(tell_page=True))
            self._see = see
        return self._see

    def set_opacity(self, percent) -> float:
        """Windows: the see-through slider moved. It goes back to solid unless kept."""
        if platform.system() != "Windows":
            return 1.0
        try:
            return self._see_through().preview(percent)
        except Exception as exc:  # never let this take the panel down
            print(f"See-through: {exc}")
            return 1.0

    def keep_opacity(self) -> float:
        return self._see.keep() if self._see else 1.0

    def strip(self, on=None) -> bool:
        """Switch between the panel and the strip (Ctrl+Alt+Space, or from settings). Returns
        whether the strip shows now."""
        if platform.system() != "Windows":
            return False
        with self._strip_lock:
            on = self._window.uid not in _strip_from if on is None else bool(on)
            try:
                self._window.evaluate_js(f"window.setStrip && setStrip({'true' if on else 'false'})")
                now = _windows_strip(self._window, on, self._strip_full)
                if not now:  # back in the corner
                    self._window.evaluate_js("window.setDocked && setDocked(true)")
            except Exception as exc:  # never let this take the panel down
                print(f"Strip: {exc}")
                return False
            if self._keys:
                self._keys.nav(now)
            return now

    def strip_full(self, on: bool) -> bool:
        """Settings switch: the strip covers Serato's Autoplay button and uses the whole bar.
        The page sends it when it opens and whenever it changes. A change puts the strip back
        in its standard place, wide or not."""
        on = bool(on)
        if on == self._strip_full:
            return on
        self._strip_full = on
        window_state.forget_strip()
        if platform.system() == "Windows" and self._window.uid in _strip_from:
            with self._strip_lock:
                try:
                    _windows_strip(self._window, True, on, again=True)
                except Exception as exc:
                    print(f"Strip: {exc}")
        return on

    def start_move(self, where: str = "move") -> bool:
        """Windows: move or resize the panel natively (see _windows_native_move)."""
        if where not in _HIT or platform.system() != "Windows":
            return False
        try:
            return _windows_native_move(self._window, where)
        except Exception as exc:
            print(f"Move failed: {exc}")
            return False

    def find_in_serato(self, title: str, artist: str) -> str:
        """A stream has no file to drag, so show it in Serato's own search instead."""
        try:
            return find_in_serato(title, artist)
        except Exception as exc:  # never let this take the panel down
            print(f"Find in Serato failed: {exc}")
            return "failed"

    def load_in_serato(self, title: str, artist: str, deck: int) -> str:
        """A stream can't be dragged, so search Serato for it and load the top result."""
        try:
            res = load_in_serato(title, artist, int(deck))
            print(f"Load onto deck {deck}: {res}")
            return res
        except Exception as exc:  # never let this take the panel down
            print(f"Load in Serato failed: {exc}")
            return "failed"

    def clear_serato_search(self) -> str:
        """Controller button: empty Serato's search box."""
        try:
            return clear_serato_search()
        except Exception as exc:  # never let this take the panel down
            print(f"Clear Serato search failed: {exc}")
            return "failed"

    def start_drag(self, path: str) -> bool:
        file = self._drag_file(path) if self._drag_file else None
        if not file or platform.system() != "Windows":
            return False
        try:
            return _windows_file_drag(self._window, file)
        except Exception as exc:  # never let a drag take the panel down
            print(f"Drag failed: {exc}")
            return False


def _suite_file(url: str, path: str) -> Path | None:
    """The file to drag, from the Segue that Setwing runs: only it knows the library."""
    try:
        req = urllib.request.Request(f"{url}/api/serato/file", data=json.dumps({"path": path}).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        with _direct.open(req, timeout=5) as r:
            found = json.loads(r.read()).get("result")
    except (OSError, ValueError) as exc:
        print(f"Drag: {exc}")
        return None
    return Path(found) if found else None


_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # this computer, never through a proxy


def _whoami(url: str) -> dict | None:
    """What answers there, or None when nothing does."""
    try:
        with _direct.open(f"{url}/api/whoami", timeout=3) as r:
            d = json.loads(r.read(10_000) or b"{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}
    except (OSError, http.client.HTTPException):
        return None


ALONE = 60.0  # seconds without Setwing and without Segue before Live's window closes itself


def follow_suite(close: Callable[[], None], stop: threading.Event, url: str, suite_url: str, run: str,
                 every: float = 3.0, alone: float = ALONE) -> None:
    """Setwing closes this window itself. If Setwing crashed instead, the window stays up as long
    as Segue runs (it may be mid-set), and makes room once Setwing is open again: the new Setwing
    doesn't know this window and opens its own."""
    since = None
    while not stop.wait(every):
        suite = _whoami(suite_url)
        if suite and suite.get("app") == "djsuite":
            since = None
            if suite.get("run") != run:
                print("Setwing was opened again: closing this window")
                return close()
        elif _whoami(url) is not None:
            since = None
        else:
            since = since or time.monotonic()
            if time.monotonic() - since >= alone:
                print("Setwing and Segue are gone: closing this window")
                return close()


def run_window(url: str, focus: bool = True) -> None:
    """Live in its own window in front of Serato, for the Segue that Setwing already runs. A
    program of its own: opening or closing it never touches Segue."""
    run_panel(None, url, lambda path: _suite_file(url, path), focus)


def run_panel(server: ThreadingHTTPServer | None, url: str, drag_file=None, focus: bool = True) -> None:
    """focus=False when Segue opens because Serato just started, so Serato keeps the keyboard.
    server=None: Setwing's Segue serves the page already, this is only the window."""
    if server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        import webview
    except ImportError:
        if not server:
            raise
        print("pywebview isn't installed, so opening a browser tab instead.")
        print("For the floating panel: python3 -m pip install pywebview")
        webbrowser.open(url)
        threading.Event().wait()
        return

    is_mac = platform.system() == "Darwin"
    is_windows = platform.system() == "Windows"
    x = y = None
    width, height = WIDTH, HEIGHT
    last = None
    try:
        screen = webview.screens[0]
        x, y = screen.width - WIDTH - 24, 64  # top-right corner, clear of the menu bar
        # Open where it was last time, if that's still on a screen.
        last = window_state.load([(s.x, s.y, s.width, s.height) for s in webview.screens])
        if last:
            x, y, width, height = last["x"], last["y"], last["width"], last["height"]
    except Exception as exc:
        print(f"Window spot: {exc}")

    api = PanelApi(drag_file, url)
    create = webview.create_window
    if not focus:
        def create(*args, **kw):
            try:
                return webview.create_window(*args, focus=False, **kw)
            except TypeError:  # an older pywebview without it: open as usual
                return webview.create_window(*args, **kw)
    api._window = create(
        "Segue" if server else "Live",
        f"{url}/?panel=1" + ("" if server else "&suite=1") + ("&glass=1" if is_mac else "") + ("&native=1" if is_windows else ""),
        js_api=api,
        width=width,
        height=height,
        x=x,
        y=y,
        min_size=(300, STRIP_HEIGHT),  # the strip is the smallest Segue gets
        frameless=True,
        easy_drag=False,  # drag from the title bar only, so list clicks work normally
        on_top=True,
        shadow=True,
        transparent=is_mac,
        vibrancy=is_mac,  # frosted-glass background on macOS
        background_color="#1C1C1E",
    )
    stop = threading.Event()
    api._window.events.closed += lambda *_: stop.set()
    if is_windows:
        if not focus:
            threading.Thread(target=_hand_back_keyboard, args=(api._window, stop), daemon=True).start()

        def on_key(name):
            if name == "strip":
                api.strip()
            elif api._window.uid in _strip_from:
                api._window.evaluate_js(f"window.stripKey && stripKey('{name}')")

        try:
            api._keys = _WindowsKeys(on_key)
            api._keys.start()
        except Exception as exc:
            print(f"Strip keys: {exc}")
        threading.Thread(target=_keep_on_top, args=(api._window, stop), kwargs={"dock_first": not last}, daemon=True).start()
    where = {}
    if not server:  # Setwing keeps its own settings folder, and says which Setwing this window is of
        if os.environ.get("DJSUITE_WINDOW_DATA"):
            where["storage_path"] = os.environ["DJSUITE_WINDOW_DATA"]
        if os.environ.get("DJSUITE_URL"):
            threading.Thread(target=follow_suite, daemon=True, args=(
                api.close, stop, url, os.environ["DJSUITE_URL"], os.environ.get("DJSUITE_RUN", ""))).start()
    webview.start(private_mode=False, **where)  # keep filter choices between launches
