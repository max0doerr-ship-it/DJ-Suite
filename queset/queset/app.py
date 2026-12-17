"""QueSet desktop app (Tkinter): load tracks, check and adjust the hotcues on the waveform, write them for Serato."""

from __future__ import annotations

import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import quantize as quantize_mod
from . import __version__, serato, settings as settings_mod, updater
from .audio import SUPPORTED_EXTENSIONS
from .cuetypes import SERATO_COLORS
from . import review, worker, written as written_log
from . import watch as watch_mod
from .player import Player, available as audio_available
from .theme import register_fonts
from .theme import (ACCENT, ACCENT_HI, ACCENT_LO, BG, BORDER, BTN_RADIUS, ERR, FAINT, FONT, FONT_BOLD, FONT_H1,
                    FONT_H2, FONT_NUM, FONT_SMALL, FONT_SMALL_BOLD, FONT_TITLE, HOVER, INFO, MUTED, OK, PANEL, PANEL_HI,
                    RADIUS, SELECT, TEXT, WARN, screen_color)
from .tour import Tour
from .ui_assets import Images
from .waveview import WaveformView

KIND_ORDER = ["intro", "build", "predrop", "drop", "breakdown", "groove", "outro", "phrase"]
KIND_HELP = {
    "intro": "first downbeat of the track",
    "build": "start of the build-up into a drop",
    "predrop": "8 bars (32 beats) before each drop",
    "drop": "the drop / main section",
    "breakdown": "kick and bass drop out",
    "groove": "kick back after a breakdown, before the drop",
    "outro": "where the track winds down (mix out here)",
    "phrase": "spare pads on phrase starts",
}
PAD_BG = "#12151b"
ROW_HOVER = "#1c2030"
STATUS_COLORS = {"info": INFO, "ok": OK, "warn": WARN, "err": ERR, "idle": FAINT}
LOOK = "#ff8a3d"            # "needs a look": orange, apart from the yellow of "edited"


class Tooltip:
    """A small dark label that appears under a widget after the mouse rests on it."""

    def __init__(self, widget, text):
        self.widget, self.text = widget, text
        self._job = self._win = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _=None):
        self._hide()
        self._job = self.widget.after(550, self._show)

    def _show(self):
        self._job = None
        text = self.text() if callable(self.text) else self.text
        if not text or not self.widget.winfo_ismapped():
            return
        self._win = win = tk.Toplevel(self.widget)
        win.wm_overrideredirect(True)
        try:
            win.wm_attributes("-topmost", True)
        except tk.TclError:
            pass
        frame = tk.Frame(win, bg=BORDER, padx=1, pady=1)
        frame.pack()
        tk.Label(frame, text=text, bg="#0b0d11", fg=TEXT, font=FONT_SMALL, justify="left", padx=9, pady=5).pack()
        win.update_idletasks()
        x = self.widget.winfo_rootx() + self.widget.winfo_width() // 2 - win.winfo_reqwidth() // 2
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        right = self.widget.winfo_toplevel().winfo_rootx() + self.widget.winfo_toplevel().winfo_width()
        x = max(4, min(x, right - win.winfo_reqwidth() - 4))
        if y + win.winfo_reqheight() > self.widget.winfo_screenheight() - 40:
            y = self.widget.winfo_rooty() - win.winfo_reqheight() - 6
        win.wm_geometry(f"+{x}+{y}")

    def _hide(self, _=None):
        if self._job:
            self.widget.after_cancel(self._job)
            self._job = None
        if self._win is not None:
            self._win.destroy()
            self._win = None


def center_on(win, parent) -> None:
    """Puts a dialog in the middle of the window it belongs to (not wherever the window manager drops it)."""
    win.update_idletasks()
    w, h = win.winfo_reqwidth(), win.winfo_reqheight()
    px, py = parent.winfo_rootx(), parent.winfo_rooty()
    pw, ph = parent.winfo_width(), parent.winfo_height()
    x = max(0, px + (pw - w) // 2)
    y = max(0, py + (ph - h) // 3)
    win.geometry(f"+{x}+{y}")


def fmt_time(ms: int) -> str:
    s = ms / 1000
    return f"{int(s // 60)}:{s % 60:06.3f}"


def set_windows_taskbar_icon(root: tk.Tk, ico: Path) -> None:
    """Puts the .ico on the window's title bar and taskbar button through Win32 (Tk only sets a small icon)."""
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int,
                                      ctypes.c_int, wintypes.UINT]
        user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.GetParent.restype = wintypes.HWND
        image_icon, load_from_file = 1, 0x10
        root.update_idletasks()
        try:
            hwnd = int(root.wm_frame(), 16)          # Tk's outer window, the one the taskbar shows
        except (tk.TclError, ValueError):
            hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
        big = user32.LoadImageW(None, str(ico), image_icon, user32.GetSystemMetrics(11),
                                user32.GetSystemMetrics(12), load_from_file)
        small = user32.LoadImageW(None, str(ico), image_icon, user32.GetSystemMetrics(49),
                                  user32.GetSystemMetrics(50), load_from_file)
        if big:
            user32.SendMessageW(hwnd, 0x0080, 1, big)      # WM_SETICON, ICON_BIG (taskbar, Alt+Tab)
        if small:
            user32.SendMessageW(hwnd, 0x0080, 0, small)    # ICON_SMALL (title bar)
        # the window class's icons too: Tk's class carries Tk's own icon, which the taskbar can fall back to
        set_class = getattr(user32, "SetClassLongPtrW", None) or user32.SetClassLongW
        set_class.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        if big:
            set_class(hwnd, -14, big)      # GCLP_HICON
        if small:
            set_class(hwnd, -34, small)    # GCLP_HICONSM
        try:
            pinned = set_pin_properties(hwnd)
        except Exception as exc:
            pinned = f"failed {exc!r}"
        updater.log(f"window icon: hwnd={hwnd:#x} big={bool(big)} small={bool(small)} pin={pinned} ico={ico}")
    except Exception as exc:
        updater.log(f"window icon failed: {exc!r}")


APP_ID = "QueSet.AutoHotcues"


def set_pin_properties(hwnd: int, display_name: str = "QueSet") -> bool:
    """Tells the taskbar what a pinned QueSet button should start and which icon it shows. Without these, a window
    with its own AppUserModelID gets pinned as whatever Windows guesses (the Python runtime inside the app)."""
    import ctypes
    from ctypes import wintypes

    if not getattr(sys, "frozen", False):
        return False
    exe = sys.executable

    class GUID(ctypes.Structure):
        _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD), ("d3", wintypes.WORD), ("d4", ctypes.c_ubyte * 8)]

    class PROPERTYKEY(ctypes.Structure):
        _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]

    class PROPVARIANT(ctypes.Structure):
        _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort),
                    ("r3", ctypes.c_ushort), ("val", ctypes.c_void_p), ("pad", ctypes.c_void_p)]

    def guid(text):
        import uuid
        u = uuid.UUID(text)
        g = GUID(u.fields[0], u.fields[1], u.fields[2])
        g.d4[:] = list(u.bytes[8:])
        return g

    fmt = guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3")       # PKEY_AppUserModel_*
    iid = guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")       # IID_IPropertyStore
    store = ctypes.c_void_p()
    shell32 = ctypes.windll.shell32
    shell32.SHGetPropertyStoreForWindow.argtypes = [wintypes.HWND, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
    if shell32.SHGetPropertyStoreForWindow(hwnd, ctypes.byref(iid), ctypes.byref(store)) != 0 or not store:
        return False
    vtbl = ctypes.cast(ctypes.cast(store, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    set_value = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, ctypes.POINTER(PROPERTYKEY),
                                   ctypes.POINTER(PROPVARIANT))(vtbl[6])
    commit = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p)(vtbl[7])
    release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])
    keep = []
    try:
        # the ID goes last: Windows reads the relaunch details when the ID is set
        for pid, value in ((2, f'"{exe}"'), (3, f"{exe},0"), (4, display_name), (5, APP_ID)):
            buf = ctypes.create_unicode_buffer(value)
            keep.append(buf)
            pv = PROPVARIANT(vt=31, val=ctypes.cast(buf, ctypes.c_void_p))       # VT_LPWSTR
            set_value(store, ctypes.byref(PROPERTYKEY(fmt, pid)), ctypes.byref(pv))
        commit(store)
        return True
    finally:
        release(store)


class _LazyModule:
    """Imports a module the first time it's used: the analysis code (scipy) takes a second to load, and the window
    should be up before that."""

    def __init__(self, name: str):
        self._name = name

    def __getattr__(self, attr):
        import importlib
        return getattr(importlib.import_module(self._name), attr)


soundcloud = _LazyModule("queset.soundcloud")


def dark_title_bar(win) -> None:
    """Windows 10/11: a dark title bar to match the window (and on 11, the same colour as the window)."""
    if os.name != "nt":
        return
    try:
        import ctypes

        win.update_idletasks()
        hwnd = int(win.wm_frame(), 16)
        dwm = ctypes.windll.dwmapi
        on = ctypes.c_int(1)
        if dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), 4):      # DWMWA_USE_IMMERSIVE_DARK_MODE
            dwm.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(on), 4)      # older Windows 10 builds
        r, g, b = (int(BG[i:i + 2], 16) for i in (1, 3, 5))
        color = ctypes.c_int(r | g << 8 | b << 16)
        dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(color), 4)       # DWMWA_CAPTION_COLOR (Windows 11)
    except Exception:
        pass


def is_soundcloud_path(path) -> bool:
    """The same test as soundcloud.is_soundcloud_path, without loading the analysis code (scipy) to make it: adding
    tracks right after QueSet opens waited a second or two for that import."""
    p = Path(path)
    return p.suffix.lower() == ".xml" and p.parent.name.lower() == "soundcloud" and p.stem.isdigit()


def write_error_text(exc: BaseException, path) -> str:
    """Why a write failed, in words: shown in the track's row and its detail panel."""
    ext = Path(path).suffix.lstrip(".").upper()
    if isinstance(exc, FileNotFoundError):
        return "the file isn't there any more (moved, renamed, or the drive was unplugged)"
    if isinstance(exc, PermissionError):
        return "the file is read-only or open in another program"
    try:
        from mutagen import MutagenError
        if isinstance(exc, MutagenError):
            return f"it isn't really {ext} audio (wrong file extension?), or it's damaged"
    except ImportError:
        pass
    if isinstance(exc, OSError) and getattr(exc, "errno", None) == 28:
        return "the drive is full"
    if isinstance(exc, (RuntimeError, ValueError)):
        return str(exc)
    return f"{type(exc).__name__}: {exc}"


def _walk_tracks(folder: str) -> list[str]:
    """Every track in a folder and its subfolders, folder by folder in name order."""
    found = []
    for dirpath, dirs, names in os.walk(folder):
        dirs.sort()
        for n in sorted(names):
            if Path(n).suffix.lower() in SUPPORTED_EXTENSIONS and not n.startswith("._"):
                found.append(os.path.join(dirpath, n))
    return found


class Track:
    def __init__(self, path: Path, title: str | None = None):
        self.path = path
        self.title = title or path.stem
        self.soundcloud = is_soundcloud_path(path)
        self.result: dict | None = None
        self.status = "Not analyzed"
        self.written = False          # written in this session, with the cues shown now
        self.written_at = written_log.when(path)     # last time QueSet wrote this track (any session)
        self.edited = False
        self.checked = False          # you looked at it and said it's fine: no "needs a look" flag
        self.write_error = ""         # why the last write to this track failed
        self._reasons = None          # (result, grid setting, reasons): worked out once, not on every click

    def look_reasons(self, use_serato_grid: bool = True) -> list[str]:
        """Why QueSet is unsure about this track's cues (empty: it isn't, or you checked or edited them)."""
        if self.checked or self.edited or not self.result:
            return []
        cached = self._reasons
        if cached is None or cached[0] is not self.result or cached[1] != use_serato_grid:
            cached = self._reasons = (self.result, use_serato_grid,
                                      review.review_reasons(self.result, use_serato_grid))
        return cached[2]


class QueSetApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        register_fonts(root)
        self.settings = settings_mod.load()
        self.tracks: dict[str, Track] = {}
        self.events: queue.Queue = queue.Queue()
        self.busy = False
        self.stop_flag = threading.Event()
        self.update_running = False
        self.close_after_update = False
        self.relaunch_after_update = False
        self.player = Player()
        self.sc_lengths: dict[str, int] = {}     # SoundCloud track id -> length (ms) from Serato's library
        self._last_audition: float | None = None
        self._pool: ProcessPoolExecutor | None = None
        self._select_job = None
        self._detail_token = 0
        self._pool_lock = threading.Lock()
        self._jobs: list = []                     # work waiting for the current analysis or write to finish
        self.pending_write: dict[str, Track] = {}     # written as soon as Serato DJ Pro is closed
        self._serato_waiting = False
        self.auto_keys: set[str] = set()          # tracks the watcher found: written by themselves once analyzed
        self.look_only = False
        self.tour: Tour | None = None
        self._watch_wake = threading.Event()
        self.watch_state = watch_mod.WatchState(settings_mod.app_dir() / "watch.json")
        self._watch_lock = threading.Lock()

        root.title("QueSet")
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        root.minsize(1000, 680)
        self._restore_window()
        root.configure(bg=BG)
        self._set_icon()
        dark_title_bar(root)
        self._style()
        self._build()
        self._update_undo()
        self._refresh_counts()
        self._show_detail()
        root.after(100, self._poll)
        root.after(300, lambda: threading.Thread(target=self._preload, daemon=True).start())
        root.bind_all("<space>", self._space)
        root.bind_all("<Escape>", lambda e: self._stop_audio())
        if updater.pending_update():
            self._update_state("Update ready", ready=True)
        threading.Thread(target=self._check_update, daemon=True).start()
        threading.Thread(target=self._watch_loop, daemon=True).start()
        self._setup_drop()
        if not self.settings.get("tour_done"):
            root.after(700, self.start_tour)

    # ------------------------------------------------------------------------------------------------ look
    def _set_icon(self):
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
        try:
            self._icon = tk.PhotoImage(file=str(base / "assets" / "icon.png"))
            self.root.iconphoto(True, self._icon)
            self._logo = self._icon.subsample(8, 8)
        except (tk.TclError, OSError):
            self._icon = self._logo = None
        try:
            self._folder_img = tk.PhotoImage(file=str(base / "assets" / "folder.png"))
        except (tk.TclError, OSError):
            self._folder_img = None
        ico = base / "assets" / "icon.ico"
        if os.name == "nt" and ico.exists():
            try:
                self.root.iconbitmap(default=str(ico))
            except tk.TclError:
                pass
            # once the window exists, and again later in case Tk re-applies its own icon when it maps the window
            self.root.after(50, lambda: set_windows_taskbar_icon(self.root, ico))
            self.root.after(1500, lambda: set_windows_taskbar_icon(self.root, ico))

    def _style(self):
        st = ttk.Style(self.root)
        st.theme_use("clam")
        # a clicked button keeps the keyboard focus, and Space (stop listening) would click it again
        self.root.option_add("*TButton.takeFocus", 0)
        self.img = Images(self.root)
        st.configure(".", background=BG, foreground=TEXT, fieldbackground=PANEL, bordercolor=BORDER,
                     lightcolor=BORDER, darkcolor=BORDER, font=FONT, focuscolor=ACCENT, troughcolor=PANEL)
        st.configure("TFrame", background=BG)
        st.configure("TLabel", background=BG, foreground=TEXT)
        st.configure("Muted.TLabel", foreground=MUTED)
        st.configure("Card.TLabel", background=PANEL, foreground=TEXT)
        st.configure("CardMuted.TLabel", background=PANEL, foreground=MUTED)
        st.configure("CardFaint.TLabel", background=PANEL, foreground=FAINT, font=FONT_SMALL)
        st.configure("CardH.TLabel", background=PANEL, foreground=TEXT, font=FONT_H2)
        st.configure("Title.TLabel", font=FONT_TITLE)

        # cards: a rounded panel image stretched to fit (corners stay sharp, the middle stretches)
        s = 2 * RADIUS + 4
        card = self.img.rounded("card", s, s, RADIUS, PANEL, BG, outline=BORDER)
        st.element_create("Card.bg", "image", card, border=RADIUS, sticky="nsew")
        st.layout("Card.TFrame", [("Card.bg", {"sticky": "nsew", "children": [
            ("Frame.padding", {"sticky": "nsew"})]})])
        st.configure("Card.TFrame", background=BG)
        st.configure("Flat.TFrame", background=PANEL)        # a plain frame inside a card

        # buttons: rounded, one look per surface they sit on so the corners blend in
        def button(style, surface, fill, hover, press, disabled, fg="white", outline=None, font=FONT, pad=(14, 7)):
            s = 2 * BTN_RADIUS + 4
            imgs = {state: self.img.rounded((style, state), s, s, BTN_RADIUS, color, surface,
                                            outline=outline if state != "disabled" else None)
                    for state, color in (("normal", fill), ("hover", hover), ("press", press),
                                         ("disabled", disabled))}
            el = style.replace(".", "_") + ".bg"
            st.element_create(el, "image", imgs["normal"], ("disabled", imgs["disabled"]),
                              ("pressed", imgs["press"]), ("active", imgs["hover"]), border=BTN_RADIUS, sticky="nsew")
            st.layout(style, [(el, {"sticky": "nsew", "children": [
                ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew"})]})]})])
            st.configure(style, background=surface, foreground=fg, padding=pad, font=font, anchor="center")
            st.map(style, foreground=[("disabled", FAINT)], background=[("active", surface)])

        button("TButton", BG, PANEL_HI, HOVER, "#1c2029", "#15181e", fg=TEXT)
        button("Quiet.TButton", BG, BG, PANEL_HI, PANEL, BG, fg=MUTED)
        button("Accent.TButton", BG, ACCENT, ACCENT_HI, "#4a78e0", ACCENT_LO, font=FONT_BOLD)
        button("Card.TButton", PANEL, PANEL_HI, HOVER, "#1c2029", PANEL, fg=TEXT)
        button("Ghost.TButton", PANEL, PANEL, PANEL_HI, "#1c2029", PANEL, fg=TEXT, pad=(10, 6))
        button("CardAccent.TButton", PANEL, ACCENT, ACCENT_HI, "#4a78e0", ACCENT_LO, font=FONT_BOLD)

        # check boxes: drawn rounded boxes with a tick instead of the theme's square ones
        for name in ("TCheckbutton", "Card.TCheckbutton"):
            bg = PANEL if name.startswith("Card") else BG
            box = {state: self.img.checkbox((name, state), 18, state.startswith("on"), ACCENT if "hover" not in state
                                            else ACCENT_HI, PANEL_HI, "#3a4152", bg, hover="hover" in state)
                   for state in ("on", "on-hover", "off", "off-hover")}
            el = name.replace(".", "_") + ".indicator"
            st.element_create(el, "image", box["off"], ("selected", "active", box["on-hover"]),
                              ("selected", box["on"]), ("active", box["off-hover"]), sticky="w")
            st.layout(name, [("Checkbutton.padding", {"sticky": "nswe", "children": [
                (el, {"side": "left", "sticky": ""}),
                ("Checkbutton.label", {"side": "left", "sticky": "nswe"})]})])
            st.configure(name, background=bg, foreground=TEXT, padding=(0, 2), focuscolor=bg)
            st.map(name, background=[("active", bg)], foreground=[("disabled", FAINT)])

        # a small rounded badge (build number, update state)
        pill = self.img.rounded("pill", 22, 22, 9, PANEL, BG, outline=BORDER)
        st.element_create("Pill.bg", "image", pill, border=9, sticky="nsew")
        st.layout("Pill.TLabel", [("Pill.bg", {"sticky": "nsew", "children": [
            ("Label.padding", {"sticky": "nsew", "children": [("Label.label", {"sticky": "nsew"})]})]})])
        st.configure("Pill.TLabel", background=BG, foreground=MUTED, font=FONT_SMALL, padding=(10, 4))
        st.configure("Tagline.TLabel", background=BG, foreground=FAINT)
        st.configure("CardTitle.TLabel", background=PANEL, foreground=TEXT, font=FONT_H1)
        st.configure("Status.TLabel", background=BG, foreground=MUTED)
        st.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT, rowheight=34,
                     borderwidth=0, relief="flat", indent=0)
        st.configure("Treeview.Heading", background=PANEL, foreground=FAINT, relief="flat", font=FONT_SMALL_BOLD,
                     padding=(8, 4, 8, 8), borderwidth=0)
        st.map("Treeview.Heading", background=[("active", PANEL)], foreground=[("active", MUTED)])
        st.map("Treeview", background=[("selected", SELECT)], foreground=[("selected", "white")])
        st.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        st.configure("TSpinbox", arrowsize=12, foreground=TEXT, fieldbackground=PANEL_HI, background=PANEL_HI,
                     arrowcolor=TEXT, padding=5, bordercolor=PANEL_HI, lightcolor=PANEL_HI, darkcolor=PANEL_HI)
        st.configure("TCombobox", foreground=TEXT, fieldbackground=PANEL_HI, background=PANEL_HI, arrowcolor=TEXT,
                     padding=5, bordercolor=PANEL_HI, lightcolor=PANEL_HI, darkcolor=PANEL_HI)
        st.map("TCombobox", fieldbackground=[("readonly", PANEL_HI)], foreground=[("readonly", TEXT)],
               selectbackground=[("readonly", PANEL_HI)], selectforeground=[("readonly", TEXT)],
               bordercolor=[("focus", ACCENT)])
        st.configure("TEntry", fieldbackground=PANEL_HI, foreground=TEXT, insertcolor=TEXT, padding=6,
                     bordercolor=PANEL_HI, lightcolor=PANEL_HI, darkcolor=PANEL_HI)
        st.map("TEntry", bordercolor=[("focus", ACCENT)], lightcolor=[("focus", ACCENT)])
        st.configure("Search.TEntry", foreground=TEXT)
        # settings tabs: rounded "segments", the chosen one lit
        tabs = {state: self.img.rounded(("tab", state), 2 * BTN_RADIUS + 4, 2 * BTN_RADIUS + 4, BTN_RADIUS, color, BG)
                for state, color in (("normal", BG), ("hover", PANEL), ("selected", PANEL_HI))}
        st.element_create("Seg.tab", "image", tabs["normal"], ("selected", tabs["selected"]),
                          ("active", tabs["hover"]), border=BTN_RADIUS, sticky="nsew")
        st.layout("TNotebook.Tab", [("Seg.tab", {"sticky": "nsew", "children": [
            ("Notebook.padding", {"sticky": "nsew", "children": [("Notebook.label", {"sticky": ""})]})]})])
        st.layout("TNotebook", [("Notebook.client", {"sticky": "nsew"})])
        st.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(0, 0, 0, 10), padding=0,
                     bordercolor=BG, lightcolor=BG, darkcolor=BG)
        st.configure("TNotebook.Tab", background=BG, foreground=MUTED, padding=(16, 7), borderwidth=0, font=FONT)
        st.map("TNotebook.Tab", foreground=[("selected", TEXT), ("active", TEXT)], expand=[("selected", (0, 0, 0, 0))],
               padding=[("selected", (16, 7))])
        self.root.option_add("*TCombobox*Listbox.background", PANEL_HI)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.root.option_add("*Menu.relief", "flat")
        st.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=BG, borderwidth=0, thickness=3,
                     bordercolor=BG, lightcolor=ACCENT, darkcolor=ACCENT)
        st.configure("TScrollbar", background=PANEL_HI, troughcolor=PANEL, arrowcolor=PANEL, borderwidth=0,
                     bordercolor=PANEL, lightcolor=PANEL_HI, darkcolor=PANEL_HI, gripcount=0, arrowsize=10)
        st.layout("Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
            ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
        st.map("TScrollbar", background=[("active", HOVER)])
        st.configure("TPanedwindow", background=BG)
        st.configure("Sash", sashthickness=14, background=BG, gripcount=0, lightcolor=BG, darkcolor=BG,
                     bordercolor=BG, handlesize=0)

    def _menu(self) -> tk.Menu:
        return tk.Menu(self.root, tearoff=0, bg=PANEL_HI, fg=TEXT, activebackground=SELECT, activeforeground="white",
                       disabledforeground=FAINT, bd=0, relief="flat", font=FONT, activeborderwidth=0)

    def _card(self, parent, padding=14):
        return ttk.Frame(parent, style="Card.TFrame", padding=padding + 2)

    # ------------------------------------------------------------------------------------------------ layout
    def _build(self):
        pad = 18
        top = ttk.Frame(self.root, padding=(pad, 14, pad, 12))
        top.pack(fill="x")
        if self._logo is not None:
            ttk.Label(top, image=self._logo).pack(side="left", padx=(0, 10))
        ttk.Label(top, text="QueSet", style="Title.TLabel").pack(side="left")
        ttk.Label(top, text="Phrase-aware hotcues for Serato DJ Pro", style="Tagline.TLabel").pack(
            side="left", padx=(12, 0), pady=(5, 0))
        settings_btn = ttk.Button(top, text="⚙  Settings", command=self._open_settings)
        settings_btn.pack(side="right")
        Tooltip(settings_btn, "Pads, cue names and colors, updates  (Ctrl+,)")
        self.update_btn = ttk.Button(top, text="Check for updates", style="Quiet.TButton", command=self._update_now)
        if updater.is_installed_build():
            self.update_btn.pack(side="right", padx=6)
        self.update_label = ttk.Label(top, style="Pill.TLabel")
        self.update_label.pack(side="right", padx=6)
        self._update_state()

        # footer: status + the main actions
        foot = ttk.Frame(self.root, padding=(pad, 0, pad, 16))
        foot.pack(side="bottom", fill="x")
        self.progress = ttk.Progressbar(foot, mode="determinate")
        self.progress.pack(fill="x", pady=(0, 12))
        row = ttk.Frame(foot)
        row.pack(fill="x")
        self.status_dot = tk.Canvas(row, width=10, height=10, bg=BG, highlightthickness=0, bd=0)
        self.status_dot.pack(side="left", padx=(2, 8))
        self.status = ttk.Label(row, text="", style="Status.TLabel")
        self.status.pack(side="left")
        self.write_all_btn = ttk.Button(row, text="Write all", style="Accent.TButton", command=self._write_all)
        self.write_all_btn.pack(side="right")
        Tooltip(self.write_all_btn, "Write the cues to every track in the list")
        self.write_btn = ttk.Button(row, text="Write selected", command=self._write)
        self.write_btn.pack(side="right", padx=8)
        Tooltip(self.write_btn, "Write the cues to the selected tracks only  (Ctrl+S)")
        self.analyze_btn = ttk.Button(row, text="Analyze all", command=self._analyze_or_stop)
        self.analyze_btn.pack(side="right", padx=(8, 0))
        Tooltip(self.analyze_btn, lambda: "Stop after the current tracks" if self.busy else
                "Find the cues for every track. Nothing is written yet  (F5)")
        self.wait_btn = ttk.Button(row, text="Don't wait", style="Quiet.TButton", command=self._cancel_wait)
        Tooltip(self.wait_btn, "Forget the tracks waiting for Serato to close. Nothing is written")
        self.undo_btn = ttk.Button(row, text="Undo last write", style="Quiet.TButton", command=self._undo)
        self.undo_btn.pack(side="right")
        Tooltip(self.undo_btn, "Put back the hotcues the tracks had before the last write")

        # waveform
        wave = self._card(self.root)
        wave.pack(side="bottom", fill="x", padx=pad, pady=(12, 4))
        head = ttk.Frame(wave, style="Flat.TFrame")
        head.pack(fill="x", pady=(0, 10))
        ttk.Label(head, text="Waveform", style="CardH.TLabel").pack(side="left")
        ttk.Label(head, text="Wheel zooms, drag to scroll  ·  Click to listen  ·  Drag a flag or use ←/→ to "
                             "move it (Shift: beats)  ·  Right-click to add, retype or delete  ·  Ctrl+Z undoes",
                  style="CardFaint.TLabel").pack(side="right", pady=(3, 0))
        self.wave = WaveformView(wave, height=214, on_edit=self._cues_edited,
                                 cue_types=lambda: self.settings["cue_types"], on_audition=self._audition)
        self.wave.pack(fill="x")

        body = ttk.PanedWindow(self.root, orient="horizontal")
        body.pack(fill="both", expand=True, padx=pad)

        # library
        left = self._card(body)
        lh = ttk.Frame(left, style="Flat.TFrame")
        lh.pack(fill="x", pady=(0, 10))
        ttk.Label(lh, text="Tracks", style="CardH.TLabel").pack(side="left")
        self.count_label = ttk.Label(lh, text="", style="CardMuted.TLabel")
        self.count_label.pack(side="left", padx=(8, 0), pady=(2, 0))
        self.add_btn = ttk.Button(lh, text="+  Add  ▾", style="Card.TButton", command=self._add_menu)
        self.add_btn.pack(side="right")
        Tooltip(self.add_btn, "Add a folder (Ctrl+O), files or SoundCloud playlists. Or drag them onto the window")
        self.look_btn = ttk.Button(lh, text="", style="Ghost.TButton", command=self._toggle_look_only)
        Tooltip(self.look_btn, lambda: "Show every track again" if self.look_only else
                "Show only the tracks where QueSet is unsure about the cues")
        self.search = tk.StringVar()
        self.search_entry = ttk.Entry(lh, textvariable=self.search, width=22)
        self.search_entry.pack(side="right", padx=8, ipady=1)
        self._placeholder(self.search_entry, self.search, "Search tracks")
        self.search.trace_add("write", lambda *_: self._apply_filter())

        holder = ttk.Frame(left, style="Flat.TFrame")
        holder.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(holder, columns=("bpm", "cues", "status"), show="tree headings",
                                 selectmode="extended")
        self.tree.heading("#0", text="TRACK", anchor="w")
        self.tree.heading("bpm", text="BPM")
        self.tree.heading("cues", text="CUES")
        self.tree.heading("status", text="STATUS", anchor="w")
        self.tree.column("#0", width=340)
        self.tree.column("bpm", width=64, anchor="center", stretch=False)
        self.tree.column("cues", width=52, anchor="center", stretch=False)
        self.tree.column("status", width=170, stretch=False)
        sb = ttk.Scrollbar(holder, orient="vertical", command=self.tree.yview)

        def scrolled(first, last):
            # the scrollbar only shows when there's something to scroll
            sb.set(first, last)
            if float(first) <= 0 and float(last) >= 1:
                sb.pack_forget()
            elif not sb.winfo_ismapped():
                sb.pack(side="left", fill="y", padx=(4, 0))
        self.tree.configure(yscrollcommand=scrolled)
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.tag_configure("err", foreground=ERR)
        self.tree.tag_configure("done", foreground=OK)
        self.tree.tag_configure("edited", foreground=WARN)
        self.tree.tag_configure("muted", foreground=MUTED)
        self.tree.tag_configure("look", foreground=LOOK)
        self.tree.tag_configure("hover", background=ROW_HOVER)
        self._hover_row = ""
        self.tree.bind("<Motion>", self._tree_hover)
        self.tree.bind("<Leave>", lambda e: self._tree_hover(None))
        # a coloured dot in front of each track says where it stands, like a status light
        self._dots = {k: self._dot_image(c) for k, c in
                      (("idle", "#3a4152"), ("ready", ACCENT), ("done", OK), ("edited", WARN),
                                       ("err", ERR), ("look", LOOK))}
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._on_select())
        self.tree.bind("<Delete>", lambda e: self._remove_selected())
        self.tree.bind("<Button-3>", self._track_menu)
        self.empty = tk.Frame(holder, bg=PANEL)
        tk.Label(self.empty, text="No tracks yet", bg=PANEL, fg=TEXT, font=FONT_H1).pack(pady=(0, 6))
        tk.Label(self.empty, text="Add the folder with your music (your USB stick works),\n"
                                  "or a SoundCloud playlist. You can also drag files or folders here.",
                 bg=PANEL, fg=MUTED, font=FONT).pack()
        ttk.Button(self.empty, text="+  Add folder", style="CardAccent.TButton", command=self._add_folder).pack(
            pady=(16, 6))
        self.reopen_btn = ttk.Button(self.empty, image=self._folder_img, compound="left", style="Ghost.TButton",
                                     command=lambda: self._load_folder(self.settings["recent_folders"][0]))
        self._update_reopen()
        body.add(left, weight=3)

        # pads
        right = self._card(body)
        self.detail_title = ttk.Label(right, text="", style="CardTitle.TLabel", wraplength=420)
        self.detail_title.pack(anchor="w")
        self.detail_sub = ttk.Label(right, text="", style="CardMuted.TLabel", wraplength=420)
        self.detail_sub.pack(anchor="w", pady=(3, 14))
        # what needs your attention about this track (needs a look, a failed write, a warning): its own line in its
        # own colour, under the plain facts
        self.detail_note = ttk.Label(right, text="", style="Card.TLabel", wraplength=420, justify="left")
        self.pads = tk.Frame(right, bg=PANEL)
        self.pads.pack(fill="both", expand=True, anchor="n")
        self.reset_btn = ttk.Button(right, text="Reset my edits", style="Ghost.TButton", command=self._reset_edits)
        self.fine_btn = ttk.Button(right, text="✓  Looks fine", style="Ghost.TButton", command=self._mark_fine)
        Tooltip(self.fine_btn, "You checked the cues: drop the \"needs a look\" flag")
        body.add(right, weight=2)

        # keyboard
        self.root.bind("<Control-o>", lambda e: self._add_folder())
        self.root.bind("<Control-f>", lambda e: (self.search_entry.focus_set(), "break")[1])
        self.root.bind("<Control-a>", self._select_all)
        self.root.bind("<Control-s>", lambda e: (None if self.busy else self._write(), "break")[1])
        self.root.bind("<F5>", lambda e: None if self.busy else self._analyze_or_stop())
        self.root.bind("<Control-comma>", lambda e: self._open_settings())

    def _dot_image(self, color: str):
        """A status light for the track list: a small dot with room around it, on the list's background."""
        import numpy as np
        from .ui_assets import _coverage, photo, rgb
        # transparent around the dot, so it sits right on plain, hovered and selected rows alike
        img = np.zeros((14, 22, 4), np.uint8)
        img[3:11, 8:16, :3] = rgb(color).astype(np.uint8)
        img[3:11, 8:16, 3] = (_coverage(8, 8, 4) * 255 + 0.5).astype(np.uint8)
        return photo(img, self.root)

    def _tree_hover(self, event):
        row = self.tree.identify_row(event.y) if event is not None else ""
        if row == self._hover_row:
            return
        for iid, add in ((self._hover_row, False), (row, True)):
            if not iid or not self.tree.exists(iid):
                continue
            tags = [t for t in self.tree.item(iid, "tags") if t != "hover"]
            if add and iid not in self.tree.selection():
                tags.append("hover")
            self.tree.item(iid, tags=tags)
        self._hover_row = row

    def _restore_window(self):
        """Opens where it was last closed, at the same size (or maximized), as long as that still fits a screen."""
        w = self.settings.get("window") or {}
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        m = re.fullmatch(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", str(w.get("geometry", "")))
        if m:
            width, height, x, y = (int(v) for v in m.groups())
            if width >= 1000 and height >= 680 and -50 < x < sw - 200 and -50 < y < sh - 200:
                self.root.geometry(f"{min(width, sw)}x{min(height, sh)}+{x}+{y}")
            else:
                m = None
        if not m:
            width, height = min(1240, sw - 40), min(820, sh - 80)
            self.root.geometry(f"{width}x{height}+{max(0, (sw - width) // 2)}+{max(0, (sh - height) // 3)}")
        if w.get("zoomed") and os.name == "nt":
            self.root.after(10, lambda: self.root.state("zoomed"))

    def _save_window(self):
        try:
            zoomed = self.root.state() == "zoomed"
            if zoomed:
                geo = (self.settings.get("window") or {}).get("geometry", "")
            else:
                geo = self.root.winfo_geometry()
            self.settings["window"] = {"geometry": geo, "zoomed": zoomed}
            settings_mod.save(self.settings)
        except (tk.TclError, OSError):
            pass

    def _update_state(self, text: str | None = None, ready: bool = False):
        """The badge in the top bar: which build this is, or what the updater is doing."""
        if text is None:
            text = f"Build {updater.BUILD}" if updater.BUILD else "Dev build"
        self.update_label.configure(text=text, foreground=OK if ready else MUTED)
        if ready:
            self.update_btn.configure(text="Restart to update", style="TButton")

    @staticmethod
    def _placeholder(entry: ttk.Entry, var: tk.StringVar, text: str):
        """Grey hint text in an empty entry."""
        def show(_=None):
            if not var.get():
                entry._hint = True        # before the insert: the filter must not search for the hint text
                entry.configure(foreground=FAINT)
                entry.insert(0, text)
        def hide(_=None):
            if getattr(entry, "_hint", False):
                entry._hint = False
                entry.delete(0, "end")
                entry.configure(foreground=TEXT)
        entry.bind("<FocusIn>", hide)
        entry.bind("<FocusOut>", show)
        entry.bind("<Escape>", lambda e: (var.set(""), entry.master.focus_set()))
        show()

    def _query(self) -> str:
        return "" if getattr(self.search_entry, "_hint", False) else self.search.get().strip().lower()

    def _grid_on(self) -> bool:
        return bool(self.settings.get("use_serato_grid", True))

    def _look_tracks(self) -> list[Track]:
        on = self._grid_on()
        return [t for t in self.tracks.values() if t.look_reasons(on) and not (t.written or t.written_at)]

    def _toggle_look_only(self):
        self.look_only = not self.look_only
        self._refresh_counts()
        self._apply_filter()

    def _apply_filter(self):
        q = self._query()
        look = {str(t.path) for t in self._look_tracks()} if self.look_only else None
        i = 0
        for key, t in self.tracks.items():
            if not self.tree.exists(key):
                continue
            if (not q or q in t.title.lower() or q in key.lower()) and (look is None or key in look):
                self.tree.move(key, "", i)
                i += 1
            else:
                self.tree.detach(key)

    def _select_all(self, event):
        if isinstance(event.widget, (tk.Entry, ttk.Entry)):
            return
        self.tree.selection_set(self.tree.get_children())
        return "break"

    def _refresh_counts(self):
        n = len(self.tracks)
        done = sum(1 for t in self.tracks.values() if t.result and t.result.get("ok"))
        failed_n = sum(1 for t in self.tracks.values() if t.result and not t.result.get("ok"))
        self.count_label.configure(text=(f"{done} of {n} analyzed" + (f"  ·  {failed_n} failed" if failed_n else ""))
                                   if n else "")
        looks = len(self._look_tracks())
        if self.look_only and not looks:
            self.look_only = False
            self._apply_filter()
        if looks or self.look_only:
            self.look_btn.configure(text="Show all tracks" if self.look_only else f"⚑  {looks} need{'s' if looks == 1 else ''} a look")
            if not self.look_btn.winfo_ismapped():
                self.look_btn.pack(side="right", padx=(0, 2), before=self.search_entry)
        else:
            self.look_btn.pack_forget()
        if self._query() or self.look_only:
            self._apply_filter()
        if n:
            self.empty.place_forget()
        else:
            self.empty.place(relx=0.5, rely=0.45, anchor="center")
        self._update_write_buttons()
        if not self.busy:
            failed = sum(1 for t in self.tracks.values() if t.result and not t.result.get("ok"))
            if not n:
                self._set_status("Add tracks to get started: click Add, or drag files and folders onto the window.",
                                 "idle")
            elif self.pending_write:
                self._set_status(f"Waiting for Serato DJ Pro to close: {len(self.pending_write)} track(s) "
                                 "get their cues then.", "warn")
            elif done + failed < n:
                self._set_status(f"{n - done - failed} of {n} tracks not analyzed yet. Click one to preview it, "
                                 "or Analyze all.", "idle")
            elif failed and not looks:
                self._set_status(f"{done} of {n} tracks analyzed. {failed} couldn't be read (red): click one to "
                                 "see why.", "warn")
            elif looks:
                self._set_status(f"All tracks analyzed. {looks} need{'s' if looks == 1 else ''} a look (orange): "
                                 f"check {'it' if looks == 1 else 'those'}, then Write all.")
            else:
                self._set_status("All tracks analyzed. Check the cues, then Write all.")

    def _update_write_buttons(self):
        """The Write buttons say what they'll write. Cheap: runs on every click in the list."""
        if self.busy:
            return
        n, sel = len(self.tracks), len(self.tree.selection())
        label = f"Write selected ({sel})" if sel > 1 else ("Write this track" if sel == 1 else "Write selected")
        self.write_btn.configure(text=label, state="normal" if sel else "disabled")
        self.write_all_btn.configure(text=f"Write all ({n})" if n else "Write all", state="normal" if n else "disabled")
        self.analyze_btn.configure(state="normal" if n else "disabled")

    # ------------------------------------------------------------------------------------------------ library
    def _add_paths(self, paths):
        # Windows paths ignore case: C:\Music\a.mp3 and c:\music\A.MP3 are one track, not two
        have = {os.path.normcase(k) for k in self.tracks}
        for p in paths:
            p = Path(os.path.normpath(p))
            key = str(p)
            if p.name.startswith("._") or os.path.normcase(key) in have:
                continue
            if p.suffix.lower() in SUPPORTED_EXTENSIONS:
                have.add(os.path.normcase(key))
                self.tracks[key] = Track(p)
                self.tree.insert("", "end", iid=key, text=" " + p.stem, values=("", "", "Not analyzed"),
                                 tags=("muted",), image=self._dots["idle"])
                self._set_row(self.tracks[key])
        self._mark_twins()
        self._refresh_counts()
        self._scan_written()

    def _mark_twins(self):
        """Two files with the same name (the MP3 and the FLAC of a track) look the same in the list: those get
        their format after the name."""
        by_stem: dict[str, list[Track]] = {}
        for t in self.tracks.values():
            if not t.soundcloud:
                by_stem.setdefault(os.path.normcase(t.path.stem), []).append(t)
        for twins in by_stem.values():
            if len(twins) > 1:
                for t in twins:
                    iid = str(t.path)
                    if self.tree.exists(iid):
                        self.tree.item(iid, text=f" {t.path.stem}   ·  {self._kind_label(t)}")

    def _add_soundcloud_tracks(self, tracks: list["soundcloud.SCTrack"]):
        for sc in tracks:
            key = str(sc.xml)
            if sc.length_ms:
                self.sc_lengths[sc.track_id] = sc.length_ms
            if key not in self.tracks:
                self.tracks[key] = Track(sc.xml, title=sc.display)
                self.tree.insert("", "end", iid=key, text=" ☁  " + sc.display, values=("", "", "Not analyzed"),
                                 tags=("muted",), image=self._dots["idle"])
                self._set_row(self.tracks[key])
        self._refresh_counts()
        self._scan_written()

    def _scan_written(self):
        """Tracks written before QueSet kept a log (or on another PC) are found by their cues: if the hotcues in
        the file carry QueSet's names (Intro, Drop 2, Bar 49…), QueSet wrote them."""
        todo = [t for t in self.tracks.values() if not t.written_at and not getattr(t, "_scanned", False)]
        for t in todo:
            t._scanned = True
        if not todo:
            return
        looks_like_queset = self._looks_like_queset

        def run():
            found = []
            for t in todo:
                try:
                    cues = soundcloud.read_xml_cues(t.path) if t.soundcloud else serato.read_cues(t.path)
                    if looks_like_queset(cues):
                        ts = os.path.getmtime(t.path)
                        found.append((t, ts))
                        self.events.put(("found_written", t, ts))
                except Exception:
                    pass
                time.sleep(0.005)          # gentle on a USB stick and on the window
            if found:
                try:
                    written_log.mark_at([(t.path, ts) for t, ts in found])
                except OSError:
                    pass
        threading.Thread(target=run, daemon=True).start()

    def _looks_like_queset(self, cues) -> bool:
        """The hotcues carry QueSet's names (Intro, Drop 2, Bar 49…): QueSet wrote them, not you."""
        if not cues:
            return False
        names = {v["name"].strip().lower() for v in self.settings["cue_types"].values()}
        names |= {v["name"].strip().lower() for v in settings_mod.defaults()["cue_types"].values()}
        hits = sum(1 for c in cues if c.name.strip().lower().rstrip("0123456789").strip() in names)
        return hits >= 2 and hits >= len(cues) * 0.6

    # ------------------------------------------------------------------------------------------------ drag and drop
    def _setup_drop(self):
        """Files and folders dropped anywhere on the window are added (needs tkinterdnd2, in the Windows app)."""
        if not hasattr(self.root, "drop_target_register"):
            return
        try:
            from tkinterdnd2 import DND_FILES
            # the window and the big parts of it: a drop lands on the widget under the mouse
            for w in (self.root, self.tree, self.empty, self.wave, self.pads):
                w.drop_target_register(DND_FILES)
                w.dnd_bind("<<Drop>>", self._on_drop)
                w.dnd_bind("<<DropEnter>>", lambda e: (self._set_status("Drop to add these tracks…", "info"),
                                                       e.action)[1])
                w.dnd_bind("<<DropLeave>>", lambda e: (self._refresh_counts(), e.action)[1])
        except Exception as exc:
            updater.log(f"drag and drop unavailable: {exc!r}")

    def _on_drop(self, event):
        try:
            paths = list(self.root.tk.splitlist(event.data))
        except tk.TclError:
            paths = [event.data]
        self.add_dropped(paths)
        return event.action

    def add_dropped(self, paths: list[str]):
        folders = [p for p in paths if os.path.isdir(p)]
        for p in folders:
            self._remember_folder(p)
        files = [p for p in paths if p not in folders and Path(p).suffix.lower() in SUPPORTED_EXTENSIONS
                 and os.path.isfile(p)]
        self._find_tracks(folders, files, quiet_if_none=not paths)

    def _find_tracks(self, folders: list[str], files: list[str] | None = None, quiet_if_none: bool = False):
        """Adds the tracks in `folders` (subfolders too) and `files`. The folders are searched in the background:
        a USB stick with thousands of tracks took seconds, and the window froze meanwhile."""
        files = list(files or [])
        if not folders:
            self._found_tracks(files, quiet_if_none)
            return
        name = Path(folders[0]).name or folders[0]
        self._set_status(f"Looking for tracks in {name}…", "info")

        def run():
            found = list(files)
            for folder in folders:
                try:
                    found += _walk_tracks(folder)
                except OSError as exc:
                    updater.log(f"folder walk failed: {exc!r}")
            self.events.put(("call", lambda: self._found_tracks(found, quiet_if_none)))
        threading.Thread(target=run, daemon=True).start()

    def _found_tracks(self, files: list[str], quiet_if_none: bool = False):
        before = len(self.tracks)
        self._add_paths(files)
        added = len(self.tracks) - before
        if added:
            self._set_status(f"Added {added} track(s). Click one to preview it, or Analyze all.", "ok")
        elif not quiet_if_none:
            self._set_status("Nothing new to add: no MP3, WAV, AIFF, FLAC or M4A files there "
                             "(or they're already in the list).", "warn")

    # ------------------------------------------------------------------------------------------------ watching
    def _watch_loop(self):
        """Background: new tracks in the watched folders (every 30 s) and SoundCloud playlists (every 60 s)."""
        last_sc = 0.0
        while True:
            self._watch_wake.wait(30)
            self._watch_wake.clear()
            folders = list(self.settings.get("watch_folders") or [])
            playlists = list(self.settings.get("watch_playlists") or [])
            files, sc_new = [], []
            try:
                with self._watch_lock:
                    st = self.watch_state
                    st.forget(folders, playlists)
                    if folders:
                        files = st.scan_folders(folders)
                    if playlists and time.time() - last_sc >= 55:
                        last_sc = time.time()
                        tracks = {t.track_id: t for t in soundcloud.list_tracks()}
                        ids = st.scan_playlists(playlists, soundcloud.list_playlists(), set(tracks))
                        sc_new = [tracks[i] for i in ids]
                    st.save()
            except Exception as exc:
                updater.log(f"watch failed: {exc!r}")
            if files or sc_new:
                self.events.put(("call", lambda f=files, s=sc_new: self._watch_found(f, s)))

    def _watch_found(self, files: list[str], sc_tracks: list):
        if files:
            self._add_paths(files)
        if sc_tracks:
            self._add_soundcloud_tracks(sc_tracks)
        keys = [str(Path(os.path.normpath(f))) for f in files] + [str(t.xml) for t in sc_tracks]
        new = [self.tracks[k] for k in keys if k in self.tracks]
        if not new:
            return
        self.auto_keys.update(str(t.path) for t in new)
        self._set_status(f"Found {len(new)} new track(s) in what you watch. Analyzing…", "info")
        todo = [t for t in new if t.result is None]
        self._when_free(lambda: self._start(write=False, targets=todo) if todo else self._auto_after_analysis())

    def _auto_after_analysis(self):
        """Watched tracks that are analyzed: the ones QueSet is sure about get written (when Serato is closed),
        the rest wait for you with a "needs a look" flag. Tracks with your own hotcues are never overwritten."""
        ready = [self.tracks[k] for k in list(self.auto_keys)
                 if k in self.tracks and self.tracks[k].result is not None]
        if not ready:
            return
        for t in ready:
            self.auto_keys.discard(str(t.path))
        if not self.settings.get("auto_write", True):
            return
        on = self._grid_on()
        sure = [t for t in ready if t.result.get("ok") and not t.look_reasons(on) and not t.edited
                and not (t.written or t.written_at)]
        unsure = len([t for t in ready if t.result.get("ok")]) - len(sure)

        def check():
            go, own = [], 0
            for t in sure:
                try:
                    cues = soundcloud.read_xml_cues(t.path) if t.soundcloud else serato.read_cues(t.path)
                except Exception:
                    cues = []
                if cues and not self._looks_like_queset(cues):
                    own += 1
                else:
                    go.append(t)
            try:
                running = soundcloud.serato_running()
            except Exception:
                running = True
            self.events.put(("call", lambda: self._auto_write(go, own, unsure, running)))
        threading.Thread(target=check, daemon=True).start()

    def _auto_write(self, go: list[Track], own: int, unsure: int, serato_open: bool):
        notes = []
        if unsure:
            notes.append(f"{unsure} need a look")
        if own:
            notes.append(f"{own} already have your own hotcues, left alone")
        if not go:
            if notes:
                self._set_status("New tracks analyzed: " + ", ".join(notes) + ".", "warn")
            return
        if serato_open:
            self._wait_for_serato(go)
            self._set_status(f"{len(go)} new track(s) get their cues when you close Serato DJ Pro"
                             + (" (" + ", ".join(notes) + ")" if notes else "") + ".", "warn")
            return
        self._when_free(lambda: self._start(write=True, targets=[t for t in go if str(t.path) in self.tracks]))

    def _add_soundcloud(self):
        """Pick SoundCloud playlists (as Serato synced them) and add their tracks."""
        try:
            tracks = {t.track_id: t for t in soundcloud.list_tracks()}
            playlists = soundcloud.list_playlists()
        except Exception as exc:
            messagebox.showerror("SoundCloud", f"Couldn't read Serato's SoundCloud library:\n{exc}")
            return
        if not tracks:
            messagebox.showinfo("SoundCloud", "No SoundCloud tracks found.\n\nLog in to SoundCloud in Serato DJ Pro "
                                              "and load or analyze some tracks first.")
            return
        win = tk.Toplevel(self.root, bg=BG)
        win.withdraw()
        dark_title_bar(win)
        win.title("Add SoundCloud tracks")
        win.transient(self.root)
        # the buttons are packed first, at the bottom, so a small window (or Windows display scaling) shrinks the
        # list instead of cutting off the buttons
        bar = ttk.Frame(win, padding=(12, 0, 12, 12))
        bar.pack(side="bottom", fill="x")
        card = self._card(win, padding=16)
        card.pack(fill="both", expand=True, padx=12, pady=12)
        ttk.Label(card, text="Choose playlists", style="CardH.TLabel").pack(anchor="w")
        ttk.Label(card, text="Only tracks Serato has analyzed can get cues (load them in Serato once, "
                             "or select them there and click Analyze Files).", style="CardMuted.TLabel",
                  wraplength=460).pack(anchor="w", pady=(2, 10))
        holder = ttk.Frame(card, style="Flat.TFrame")
        holder.pack(fill="both", expand=True)
        lb = tk.Listbox(holder, selectmode="extended", bg=PANEL_HI, fg=TEXT, selectbackground=ACCENT,
                        highlightthickness=0, borderwidth=0, font=FONT, activestyle="none", height=14, width=52)
        sb = ttk.Scrollbar(holder, orient="vertical", command=lb.yview)
        lb.configure(yscrollcommand=sb.set)
        lb.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        entries = [("All analyzed SoundCloud tracks", list(tracks))] + playlists
        for name, ids in entries:
            ready = sum(1 for i in ids if i in tracks)
            done = sum(1 for i in ids if i in tracks and written_log.when(tracks[i].xml))
            if ids and done == len(ids):
                note = "all written ✓"
            elif done:
                note = f"{done} of {len(ids)} written, {ready - done} ready"
            else:
                note = f"{ready} of {len(ids)} ready"
            lb.insert("end", f"  {name}   ({note})")
            if ids and done == len(ids):
                lb.itemconfigure("end", foreground=OK)

        def add():
            chosen, missing, seen = [], 0, set()
            for idx in lb.curselection():
                for i in entries[idx][1]:
                    if i in seen:
                        continue
                    seen.add(i)
                    if i in tracks:
                        chosen.append(tracks[i])
                    else:
                        missing += 1
            win.destroy()
            self._add_soundcloud_tracks(chosen)
            msg = f"Added {len(chosen)} SoundCloud track(s)."
            if missing:
                msg += f" {missing} skipped: Serato hasn't analyzed them yet."
            self._set_status(msg)

        lb.bind("<Double-Button-1>", lambda e: add())
        lb.selection_set(0)
        ttk.Button(bar, text="Add", style="Accent.TButton", command=add).pack(side="right")
        ttk.Button(bar, text="Cancel", command=win.destroy).pack(side="right", padx=8)
        win.update_idletasks()
        win.minsize(min(win.winfo_reqwidth(), 560), min(win.winfo_reqheight(), 360))
        win.bind("<Escape>", lambda e: win.destroy())
        center_on(win, self.root)
        win.deiconify()

    def _add_files(self):
        exts = " ".join(f"*{e}" for e in SUPPORTED_EXTENSIONS)
        files = filedialog.askopenfilenames(title="Choose tracks", initialdir=self.settings.get("last_folder") or None,
                                            filetypes=[("Audio", exts), ("All files", "*.*")])
        if files:
            self.settings["last_folder"] = str(Path(files[0]).parent)
            settings_mod.save(self.settings)
            self._add_paths(files)

    def _add_folder(self):
        folder = filedialog.askdirectory(title="Choose a music folder (subfolders included)",
                                         initialdir=self.settings.get("last_folder") or None)
        if folder:
            self._load_folder(folder)

    def _remember_folder(self, folder: str):
        folder = os.path.normpath(folder)
        recent = [f for f in self.settings.get("recent_folders", []) if os.path.normcase(f) != os.path.normcase(folder)]
        self.settings["recent_folders"] = [folder] + recent[:7]
        self.settings["last_folder"] = folder
        settings_mod.save(self.settings)
        self._update_reopen()

    def _update_reopen(self):
        recent = self.settings.get("recent_folders", [])
        if recent:
            name = Path(recent[0]).name or recent[0]
            self.reopen_btn.configure(text=f"  Open {name} again")
            self.reopen_btn.pack(pady=(0, 14))
        else:
            self.reopen_btn.pack_forget()

    def _add_menu(self):
        m = self._menu()
        m.add_command(label="  Folder…", accelerator="Ctrl+O", command=self._add_folder)
        m.add_command(label="  Files…", command=self._add_files)
        m.add_command(label="  SoundCloud playlists…", command=self._add_soundcloud)
        m.add_separator()
        recent = self.settings.get("recent_folders", [])
        m.add_command(label="RECENT FOLDERS" if recent else "No recent folders yet", state="disabled")
        for f in recent:
            exists = os.path.isdir(f)
            m.add_command(label="  " + f + ("" if exists else "   (not connected)"),
                          state="normal" if exists else "disabled", command=lambda f=f: self._load_folder(f))
        if recent:
            m.add_command(label="  Clear recent folders", command=self._clear_recent)
        x = self.add_btn.winfo_rootx() + self.add_btn.winfo_width()
        y = self.add_btn.winfo_rooty() + self.add_btn.winfo_height() + 4
        m.tk_popup(x - 260, y)

    def _clear_recent(self):
        self.settings["recent_folders"] = []
        settings_mod.save(self.settings)
        self._update_reopen()

    def _load_folder(self, folder: str):
        if not os.path.isdir(folder):
            messagebox.showinfo("Folder not found", f"{folder}\n\nisn't there. Is the USB stick plugged in?")
            return
        self._remember_folder(folder)
        self._find_tracks([folder])

    def _remove_selected(self):
        if self.busy:
            return
        for iid in self.tree.selection():
            self.tree.delete(iid)
            self.tracks.pop(iid, None)
        self._refresh_counts()
        self._show_detail()

    def _clear(self):
        if self.busy:
            return
        self.tree.delete(*[k for k in self.tracks if self.tree.exists(k)])
        self.tracks.clear()
        self._refresh_counts()
        self._show_detail()

    def _track_menu(self, event):
        iid = self.tree.identify_row(event.y)
        if iid and iid not in self.tree.selection():
            self.tree.selection_set(iid)
        m = self._menu()
        if iid:
            m.add_command(label="Analyze", command=lambda: self._start(write=False, targets=self._selected()))
            m.add_command(label="Write cues", command=self._write)
            if any(t.look_reasons(self._grid_on()) for t in self._selected()):
                m.add_command(label="Looks fine (drop the flag)", command=lambda: self._mark_fine(self._selected()))
            m.add_command(label="Compare with my cues…", command=self._compare)
            if not is_soundcloud_path(iid):
                m.add_command(label="Show in folder", command=lambda: self._reveal(Path(iid)))
            m.add_separator()
            m.add_command(label="Remove from list", command=self._remove_selected)
        m.add_command(label="Clear list", command=self._clear)
        m.tk_popup(event.x_root, event.y_root)

    def _compare(self):
        """For tracks you cued by hand in Serato: how close QueSet gets, saved as a report to send for tuning."""
        targets = [t for t in self._selected() if not t.written_at and not t.written]
        skipped = len(self._selected()) - len(targets)
        if not targets:
            messagebox.showinfo("Compare with my cues", "Pick tracks that have your own hotcues from Serato.\n\n"
                                "Tracks QueSet has written to are skipped: their cues are QueSet's.")
            return
        cfg = self._cfg()
        cfg["_sig"] = self._sig(cfg)
        self._set_status(f"Comparing {len(targets)} track(s) with your cues…")

        def run():
            import json
            from .compare import compare
            report, done = [], 0
            for t in targets:
                try:
                    hand = (soundcloud.read_xml_cues(t.path) if t.soundcloud else serato.read_cues(t.path))
                    hand = [{"name": c.name, "position_ms": c.position_ms} for c in hand]
                    if not hand:
                        report.append({"track": t.title, "note": "no hotcues in the file"})
                        continue
                    res = t.result if (t.result and t.result.get("ok") and not t.edited) else \
                        self._get_pool().submit(worker.analyze, str(t.path), cfg).result()
                    if not res.get("ok"):
                        report.append({"track": t.title, "error": res.get("error")})
                        continue
                    entry = compare(hand, res)
                    entry["track"] = t.title
                    entry["soundcloud"] = t.soundcloud
                    report.append(entry)
                    done += 1
                except Exception as exc:
                    report.append({"track": t.title, "error": f"{type(exc).__name__}: {exc}"})
            folder = settings_mod.app_dir() / "reports"
            out = folder / time.strftime("accuracy-%Y%m%d-%H%M%S.json")
            try:
                folder.mkdir(exist_ok=True)
                out.write_text(json.dumps({"build": updater.BUILD, "version": __version__, "settings": {
                    k: cfg[k] for k in ("max_cues", "fill_phrases", "phrase_spacing_bars", "use_serato_grid")},
                    "tracks": report}, indent=1), encoding="utf-8")
            except OSError as exc:
                self.events.put(("phase", f"Couldn't save the comparison report: {exc}"))
                return
            hand_n = sum(e.get("hand_cues", 0) for e in report)
            hit = sum(e.get("matched_within_half_beat", 0) for e in report)
            self.events.put(("call", lambda: self._compare_done(out, done, hand_n, hit, skipped)))
        threading.Thread(target=run, daemon=True).start()

    def _compare_done(self, out: Path, tracks: int, hand_n: int, hit: int, skipped: int):
        self._set_status(f"Compared {tracks} track(s): {hit} of {hand_n} of your cues have a QueSet cue on them.")
        msg = (f"{tracks} track(s) compared.\n{hit} of your {hand_n} hotcues have a QueSet cue within half a beat."
               + (f"\n{skipped} skipped (written by QueSet)." if skipped else "")
               + f"\n\nThe full report is saved as\n{out}\n\nSend it to Claude to tune QueSet to your cueing.")
        messagebox.showinfo("Compare with my cues", msg)
        self._reveal(out)

    @staticmethod
    def _reveal(path: Path):
        try:
            if os.name == "nt":
                subprocess.Popen(["explorer", "/select,", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path.parent)])
        except OSError:
            pass

    def _selected(self) -> list[Track]:
        return [self.tracks[k] for k in self.tree.selection() if k in self.tracks]

    def _set_row(self, t: Track):
        iid = str(t.path)
        if not self.tree.exists(iid):
            return
        r = t.result
        before = f"Written {written_log.label(t.written_at)}".strip() if t.written_at else ""
        if r and r.get("ok"):
            if t.write_error:
                status, tags, dot = "Write failed", ["err"], "err"
            elif t.edited and not t.written:
                status, tags, dot = "Edited, not written", ["edited"], "edited"
            elif t.written or t.written_at:
                status, tags, dot = (before or "Written"), ["done"], "done"
            elif str(t.path) in self.pending_write:
                status, tags, dot = "Waiting for Serato to close", [], "ready"
            elif t.look_reasons(self._grid_on()):
                status, tags, dot = "Needs a look", ["look"], "look"
            else:
                status, tags, dot = "Ready to write", [], "ready"
            values = (f"{r['bpm']:.1f}", len(r["cues"]), status)
        elif r:
            values, tags, dot = ("", "", t.status), ["err"], "err"
        elif before:
            values, tags, dot = ("", "", before), ["done"], "done"
        else:
            values, tags, dot = ("", "", t.status), ["muted"], "idle"
        if iid == self._hover_row and iid not in self.tree.selection():
            tags.append("hover")
        self.tree.item(iid, values=values, tags=tags, image=self._dots[dot])

    # ------------------------------------------------------------------------------------------------ settings
    def _cfg(self) -> dict:
        cfg = dict(self.settings)
        cfg["sc_lengths"] = dict(self.sc_lengths)
        return cfg

    def _open_settings(self, tab: int = 0):
        old = getattr(self, "_settings_win", None)
        if old is not None and old.winfo_exists():
            old.lift()
            old.focus_force()
            return
        win = self._settings_win = tk.Toplevel(self.root, bg=BG)
        win.withdraw()                 # built off screen, then shown in the middle of QueSet's window
        dark_title_bar(win)
        win.title("Settings")
        win.transient(self.root)
        win.resizable(False, False)
        nb = ttk.Notebook(win)
        nb.pack(fill="both", expand=True, padx=16, pady=(16, 12))

        # cues
        cues = self._card(nb, padding=16)
        nb.add(cues, text="Cues")
        max_cues = tk.IntVar(value=self.settings["max_cues"])
        fill = tk.BooleanVar(value=self.settings["fill_phrases"])
        spacing = tk.StringVar(value=str(self.settings["phrase_spacing_bars"]))
        grid = tk.BooleanVar(value=self.settings.get("use_serato_grid", True))
        r = 0
        ttk.Label(cues, text="Pads to fill (Serato has 8)", style="Card.TLabel").grid(row=r, column=0, sticky="w")
        ttk.Spinbox(cues, from_=1, to=8, width=4, textvariable=max_cues).grid(row=r, column=1, sticky="w", padx=8)
        r += 1
        ttk.Checkbutton(cues, text="Put spare pads on phrase starts, every", variable=fill,
                        style="Card.TCheckbutton").grid(row=r, column=0, sticky="w", pady=(10, 0))
        f = ttk.Frame(cues, style="Flat.TFrame")
        f.grid(row=r, column=1, sticky="w", padx=8, pady=(10, 0))
        ttk.Combobox(f, values=["8", "16", "32"], width=4, textvariable=spacing, state="readonly").pack(side="left")
        ttk.Label(f, text=" bars", style="Card.TLabel").pack(side="left")
        r += 1
        ttk.Checkbutton(cues, text="Use Serato's beat grid when the track has one (recommended)", variable=grid,
                        style="Card.TCheckbutton").grid(row=r, column=0, columnspan=2, sticky="w", pady=(10, 0))
        r += 1
        ttk.Label(cues, text="Analyze tracks in Serato first and QueSet's cues line up exactly with Serato's grid.",
                  style="CardMuted.TLabel", wraplength=460).grid(row=r, column=0, columnspan=2, sticky="w",
                                                                 pady=(4, 0))
        loop_choices = ["Off", "4", "8", "16", "32"]
        intro_loop = tk.StringVar(value=str(self.settings.get("intro_loop_bars", 8) or "Off"))
        outro_loop = tk.StringVar(value=str(self.settings.get("outro_loop_bars", 8) or "Off"))
        for label, var in (("Saved loop on the intro", intro_loop), ("Saved loop on the outro", outro_loop)):
            r += 1
            ttk.Label(cues, text=label, style="Card.TLabel").grid(row=r, column=0, sticky="w", pady=(10, 0))
            f = ttk.Frame(cues, style="Flat.TFrame")
            f.grid(row=r, column=1, sticky="w", padx=8, pady=(10, 0))
            ttk.Combobox(f, values=loop_choices, width=4, textvariable=var, state="readonly").pack(side="left")
            ttk.Label(f, text=" bars", style="Card.TLabel").pack(side="left")
        r += 1
        ttk.Label(cues, text="Loops go in Serato's saved-loop slots, so they don't use up hotcue pads. Your own "
                             "saved loops are kept. Files only for now: SoundCloud tracks get cues but no loops.",
                  style="CardMuted.TLabel", wraplength=460).grid(row=r, column=0, columnspan=2, sticky="w",
                                                                 pady=(4, 0))

        # names & colors
        names = self._card(nb, padding=16)
        nb.add(names, text="Names & colors")
        by_hex = {v: k for k, v in SERATO_COLORS.items()}
        rows = {}
        for i, kind in enumerate(KIND_ORDER):
            t = self.settings["cue_types"][kind]
            name = tk.StringVar(value=t["name"])
            color = tk.StringVar(value=by_hex.get(t["color"], "Red"))
            sw = tk.Canvas(names, width=14, height=14, bg=PANEL, highlightthickness=0, bd=0)
            sw.create_oval(1, 1, 13, 13, fill=screen_color(t["color"]), outline="", tags="dot")
            sw.grid(row=i, column=0, padx=(0, 10), pady=4)
            ttk.Entry(names, textvariable=name, width=14).grid(row=i, column=1, pady=4)
            cb = ttk.Combobox(names, values=list(SERATO_COLORS), textvariable=color, width=12, state="readonly")
            cb.grid(row=i, column=2, padx=8, pady=4)
            cb.bind("<<ComboboxSelected>>",
                    lambda e, c=color, s=sw: s.itemconfigure("dot", fill=screen_color(SERATO_COLORS[c.get()])))
            ttk.Label(names, text=KIND_HELP[kind], style="CardMuted.TLabel").grid(row=i, column=3, sticky="w")
            rows[kind] = (name, color, sw)

        def reset_names():
            d = settings_mod.defaults()["cue_types"]
            for kind, (name, color, sw) in rows.items():
                name.set(d[kind]["name"])
                color.set(by_hex.get(d[kind]["color"], "Red"))
                sw.itemconfigure("dot", fill=screen_color(d[kind]["color"]))
        ttk.Button(names, text="Reset to defaults", style="Ghost.TButton", command=reset_names).grid(
            row=len(KIND_ORDER), column=1, columnspan=2, sticky="w", pady=(10, 0))

        # watch
        wt = self._card(nb, padding=16)
        nb.add(wt, text="Watch")
        ttk.Label(wt, text="QueSet keeps an eye on these and cues new tracks by itself while it's open (minimized is "
                           "fine). Tracks already there when you start watching are left alone.",
                  style="Card.TLabel", wraplength=480, justify="left").pack(anchor="w")
        ttk.Label(wt, text="Folders (new downloads, your USB stick…)", style="CardMuted.TLabel").pack(
            anchor="w", pady=(12, 4))
        frow = ttk.Frame(wt, style="Flat.TFrame")
        frow.pack(fill="x")
        folders_lb = tk.Listbox(frow, bg=PANEL_HI, fg=TEXT, selectbackground=ACCENT, highlightthickness=0,
                                borderwidth=0, font=FONT, activestyle="none", height=4, width=46)
        folders_lb.pack(side="left", fill="x", expand=True)
        for f in self.settings.get("watch_folders", []):
            folders_lb.insert("end", f)
        fbtns = ttk.Frame(frow, style="Flat.TFrame")
        fbtns.pack(side="left", padx=(8, 0), anchor="n")

        def add_watch_folder():
            folder = filedialog.askdirectory(parent=win, title="Watch this folder (subfolders included)",
                                             initialdir=self.settings.get("last_folder") or None)
            if folder and os.path.normpath(folder) not in folders_lb.get(0, "end"):
                folders_lb.insert("end", os.path.normpath(folder))
        ttk.Button(fbtns, text="Add…", style="Ghost.TButton", command=add_watch_folder).pack(fill="x")
        ttk.Button(fbtns, text="Remove", style="Ghost.TButton",
                   command=lambda: [folders_lb.delete(i) for i in reversed(folders_lb.curselection())]).pack(
            fill="x", pady=(4, 0))
        ttk.Label(wt, text="SoundCloud playlists (new tracks get cued once Serato has analyzed them)",
                  style="CardMuted.TLabel").pack(anchor="w", pady=(12, 4))
        pl_lb = tk.Listbox(wt, selectmode="multiple", bg=PANEL_HI, fg=TEXT, selectbackground=ACCENT,
                           highlightthickness=0, borderwidth=0, font=FONT, activestyle="none", height=5,
                           exportselection=False)
        pl_lb.pack(fill="x")
        try:
            pl_names = [name for name, _ in soundcloud.list_playlists()]
        except Exception:
            pl_names = []
        watched_pl = list(self.settings.get("watch_playlists", []))
        pl_names += [n for n in watched_pl if n not in pl_names]
        for n in pl_names:
            pl_lb.insert("end", "  " + n)
            if n in watched_pl:
                pl_lb.selection_set("end")
        if not pl_names:
            pl_lb.insert("end", "  No SoundCloud playlists found in Serato")
            pl_lb.configure(state="disabled", height=1)
        auto = tk.BooleanVar(value=self.settings.get("auto_write", True))
        ttk.Checkbutton(wt, text="Write the cues by themselves (tracks that need a look wait for you)",
                        variable=auto, style="Card.TCheckbutton").pack(anchor="w", pady=(12, 0))
        startup = tk.BooleanVar(value=self.settings.get("start_with_windows", False))
        cb = ttk.Checkbutton(wt, text="Open QueSet (minimized) when Windows starts", variable=startup,
                             style="Card.TCheckbutton")
        cb.pack(anchor="w", pady=(6, 0))
        if not (os.name == "nt" and getattr(sys, "frozen", False)):
            cb.configure(state="disabled")
        ttk.Label(wt, text="Writing waits until Serato DJ Pro is closed, and tracks with your own hotcues are "
                           "never overwritten.", style="CardMuted.TLabel", wraplength=480).pack(anchor="w",
                                                                                             pady=(8, 0))

        # updates
        upd = self._card(nb, padding=16)
        nb.add(upd, text="Updates")
        ttk.Label(upd, text=f"You're on build {updater.BUILD or 'dev'}. QueSet checks GitHub when it starts and "
                            "installs new builds when you close it, or right away with Update now.",
                  style="Card.TLabel", wraplength=480).pack(anchor="w")
        ttk.Label(upd, text="GitHub token (fine-grained, only the queset repo, Contents: Read-only)",
                  style="CardMuted.TLabel").pack(anchor="w", pady=(12, 4))
        token = tk.StringVar(value=updater.get_token())
        ttk.Entry(upd, textvariable=token, width=64, show="•").pack(fill="x")
        result = ttk.Label(upd, text="", style="CardMuted.TLabel", wraplength=480)
        result.pack(anchor="w", pady=(8, 0))

        def test_token():
            updater.set_token(token.get())
            result.configure(text="Checking…")

            def run():
                try:
                    found = updater.latest_release()
                    msg = f"Token works. Newest build on GitHub: {found[0]}." if found else "Token works."
                except Exception as exc:
                    msg = f"GitHub said: {exc}. Check the token and its access to the queset repo."
                self.events.put(("call", lambda: result.winfo_exists() and result.configure(text=msg)))
            threading.Thread(target=run, daemon=True).start()
        ttk.Button(upd, text="Save and test token", style="Ghost.TButton", command=test_token).pack(anchor="w",
                                                                                                  pady=(8, 0))
        ttk.Label(upd, text="Log file: %LOCALAPPDATA%\\QueSet\\update.log", style="CardMuted.TLabel").pack(
            anchor="w", pady=(12, 0))

        # about
        about = self._card(nb, padding=16)
        nb.add(about, text="About")
        head = ttk.Frame(about, style="Flat.TFrame")
        head.pack(anchor="w", fill="x")
        if self._icon is not None:
            self._about_logo = self._icon.subsample(5, 5)
            ttk.Label(head, image=self._about_logo, style="Card.TLabel").pack(side="left", padx=(0, 14))
        names_col = ttk.Frame(head, style="Flat.TFrame")
        names_col.pack(side="left")
        ttk.Label(names_col, text="QueSet", style="CardTitle.TLabel").pack(anchor="w")
        ttk.Label(names_col, text=f"Version {__version__}" + (f"  ·  build {updater.BUILD}" if updater.BUILD else
                                                              "  ·  dev build"),
                  style="CardMuted.TLabel").pack(anchor="w")
        ttk.Label(about, text="Phrase-aware hotcues for Serato DJ Pro. QueSet finds the beat grid and the phrases "
                              "of each track and puts named, colour-coded hotcues on the intro, builds, drops, "
                              "breakdowns and outro.", style="Card.TLabel", wraplength=480, justify="left").pack(
            anchor="w", pady=(16, 0))
        keys = ttk.Frame(about, style="Flat.TFrame")
        keys.pack(anchor="w", pady=(16, 0))
        for i, (k, what) in enumerate((("Ctrl+O", "Add a folder"), ("F5", "Analyze all"),
                                       ("Ctrl+S", "Write the selected tracks"), ("Space", "Stop / play again"),
                                       ("Ctrl+F", "Search"), ("Delete", "Remove from the list"),
                                       ("Ctrl+,", "Settings"))):
            ttk.Label(keys, text=k, style="CardMuted.TLabel", font=FONT_SMALL_BOLD).grid(row=i, column=0, sticky="w",
                                                                                      pady=1)
            ttk.Label(keys, text=what, style="CardMuted.TLabel").grid(row=i, column=1, sticky="w", padx=(18, 0))
        links = ttk.Frame(about, style="Flat.TFrame")
        links.pack(anchor="w", pady=(16, 0))
        ttk.Button(links, text="Show the tour", style="Ghost.TButton",
                   command=lambda: (win.destroy(), self.start_tour())).pack(side="left", padx=(0, 8))
        ttk.Button(links, text="Open backups folder", style="Ghost.TButton",
                   command=lambda: self._open_dir(settings_mod.app_dir() / "backups")).pack(side="left")
        ttk.Button(links, text="Open reports folder", style="Ghost.TButton",
                   command=lambda: self._open_dir(settings_mod.app_dir() / "reports")).pack(side="left", padx=8)
        nb.select(tab)

        def save():
            try:
                self.settings["max_cues"] = max(1, min(8, int(max_cues.get())))
            except (tk.TclError, ValueError):
                pass
            self.settings["fill_phrases"] = bool(fill.get())
            self.settings["phrase_spacing_bars"] = int(spacing.get() or 16)
            self.settings["use_serato_grid"] = bool(grid.get())
            for key, var in (("intro_loop_bars", intro_loop), ("outro_loop_bars", outro_loop)):
                v = var.get()
                self.settings[key] = int(v) if v.isdigit() else 0
            for kind, (name, color, _) in rows.items():
                clean = "".join(ch for ch in name.get() if ch.isprintable()).strip()
                self.settings["cue_types"][kind]["name"] = clean[:30] or kind.title()
                self.settings["cue_types"][kind]["color"] = SERATO_COLORS[color.get()]
            self.settings["watch_folders"] = list(folders_lb.get(0, "end"))
            if pl_names:
                self.settings["watch_playlists"] = [pl_names[i] for i in pl_lb.curselection()]
            self.settings["auto_write"] = bool(auto.get())
            if bool(startup.get()) != bool(self.settings.get("start_with_windows")):
                try:
                    if watch_mod.set_autostart(bool(startup.get())):
                        self.settings["start_with_windows"] = bool(startup.get())
                except OSError as exc:
                    updater.log(f"autostart failed: {exc!r}")
            settings_mod.save(self.settings)
            updater.set_token(token.get())
            self._watch_wake.set()          # new folders and playlists: note what's there now
            win.destroy()
            self._set_status("Settings saved. Tracks get them the next time you analyze or write.")

        bar = ttk.Frame(win, padding=(16, 0, 16, 16))
        bar.pack(fill="x")
        ttk.Button(bar, text="Save", style="Accent.TButton", command=save, width=10).pack(side="right")
        ttk.Button(bar, text="Cancel", command=win.destroy, width=10).pack(side="right", padx=8)
        win.bind("<Escape>", lambda e: win.destroy())
        center_on(win, self.root)
        win.deiconify()
        win.focus_force()

    @staticmethod
    def _open_dir(path: Path):
        path.mkdir(parents=True, exist_ok=True)
        try:
            if os.name == "nt":
                os.startfile(str(path))          # noqa: S606 (opens Explorer on QueSet's own folder)
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except OSError:
            pass

    # ------------------------------------------------------------------------------------------------ work
    def _set_busy(self, busy: bool):
        self.busy = busy
        self.analyze_btn.configure(text="Stop" if busy else "Analyze all", state="normal")
        for b in (self.write_btn, self.write_all_btn, self.undo_btn):
            b.configure(state="disabled" if busy else "normal")
        if not busy:
            self._update_undo()
            self._refresh_counts()

    def _update_undo(self):
        """Undo last write is greyed out until there is a write to undo."""
        try:
            has = serato.latest_backup(settings_mod.app_dir() / "backups") is not None
        except OSError:
            has = True
        self.undo_btn.configure(state="normal" if has and not self.busy else "disabled")

    def _analyze_or_stop(self):
        if self.busy:
            self.stop_flag.set()
            self.analyze_btn.configure(text="Stopping…", state="disabled")
            return
        self._start(write=False, targets=list(self.tracks.values()))

    def _on_select(self):
        # clicking or arrowing quickly through the list: update the cheap parts now, the rest once it settles
        self._stop_audio()
        self._update_write_buttons()        # not the whole status line: that looked at every track on each click
        if self._select_job:
            self.root.after_cancel(self._select_job)
        self._select_job = self.root.after(90, self._settled_select)

    def _settled_select(self):
        self._select_job = None
        self._show_detail()
        sel = self._selected()
        # one click = a preview: analyze the track right away if it hasn't been
        if len(sel) == 1 and sel[0].result is None and not self.busy:
            self._start(write=False, targets=sel)

    def _write_all(self):
        everything = list(self.tracks.values())
        if not everything or self.busy:
            return
        done = [t for t in everything if t.written or t.written_at]
        new = [t for t in everything if not (t.written or t.written_at)]
        if done and new:
            answer = messagebox.askyesnocancel(
                "Write all",
                f"{len(done)} of the {len(everything)} tracks already have QueSet cues.\n\n"
                f"Yes: write all {len(everything)} again.\nNo: only the {len(new)} that aren't written yet.\n\n"
                "Hotcues are replaced (loops are kept); Undo last write puts them back.")
            if answer is None:
                return
            self._write(everything if answer else new, confirmed=True)
        else:
            self._write(everything)

    def _write(self, targets: list[Track] | None = None, confirmed: bool = False):
        targets = targets or self._selected()
        if not targets or self.busy:
            return
        if not confirmed and not messagebox.askyesno(
                "Write cues",
                f"Write hotcues to {len(targets)} track(s)?\n\n"
                "Their current hotcues are replaced (loops are kept). 'Undo last write' puts them back."):
            return
        if soundcloud.serato_running():
            choice = self._serato_open_dialog(targets)
            if choice is None:
                return
            if choice == "wait":
                self._wait_for_serato(targets)
                return
        self._start(write=True, targets=targets)

    # ------------------------------------------------------------------------------------------------ Serato open
    def _serato_open_dialog(self, targets: list[Track]) -> str | None:
        """Serato DJ Pro is running: wait for it to close (safe), or write files now. None: cancel."""
        sc = any(t.soundcloud for t in targets)
        win = tk.Toplevel(self.root, bg=BG)
        win.withdraw()
        dark_title_bar(win)
        win.title("Serato DJ Pro is open")
        win.transient(self.root)
        win.resizable(False, False)
        card = self._card(win, padding=16)
        card.pack(fill="both", expand=True, padx=12, pady=12)
        ttk.Label(card, text="Serato DJ Pro is open", style="CardH.TLabel").pack(anchor="w")
        text = ("QueSet can wait and write the cues the moment you close Serato. Keep QueSet open; "
                "you can carry on in Serato until then.")
        if sc:
            text += ("\n\nSoundCloud tracks have to wait: Serato keeps their cues in memory and would save over "
                     "the new ones when it closes.")
        else:
            text += ("\n\nOr write now: Serato reads the new cues when it loads a track. Don't write to a track "
                     "that's loaded on a deck, Serato can save over it when you eject it.")
        ttk.Label(card, text=text, style="CardMuted.TLabel", wraplength=440, justify="left").pack(anchor="w",
                                                                                                  pady=(6, 0))
        answer = {"v": None}

        def pick(v):
            answer["v"] = v
            win.destroy()
        bar = ttk.Frame(win, padding=(12, 0, 12, 12))
        bar.pack(fill="x")
        ttk.Button(bar, text="Write when Serato closes", style="Accent.TButton",
                   command=lambda: pick("wait")).pack(side="right")
        if not sc:
            ttk.Button(bar, text="Write now", command=lambda: pick("now")).pack(side="right", padx=8)
        ttk.Button(bar, text="Cancel", style="Quiet.TButton", command=lambda: pick(None)).pack(side="left")
        win.bind("<Escape>", lambda e: pick(None))
        center_on(win, self.root)
        win.deiconify()
        win.grab_set()
        win.focus_force()
        self.root.wait_window(win)
        return answer["v"]

    def _wait_for_serato(self, targets: list[Track]):
        for t in targets:
            self.pending_write[str(t.path)] = t
            self._set_row(t)
        self.wait_btn.pack(side="right", padx=(0, 4), before=self.undo_btn)
        self._refresh_counts()
        self._show_detail()
        if not self._serato_waiting:
            self._serato_waiting = True
            threading.Thread(target=self._serato_watch, daemon=True).start()

    def _serato_watch(self):
        """Checks every few seconds; once Serato has been gone for two checks (it saves its library while it
        closes), the waiting tracks are written."""
        gone = 0
        while self.pending_write:
            time.sleep(3)
            try:
                running = soundcloud.serato_running()
            except Exception:
                running = True
            gone = 0 if running else gone + 1
            if gone >= 2:
                self.events.put(("call", self._flush_pending))
                break
        self._serato_waiting = False

    def _flush_pending(self):
        targets = [t for k, t in self.pending_write.items() if k in self.tracks]
        self.pending_write.clear()
        self.wait_btn.pack_forget()
        if targets:
            self._set_status(f"Serato is closed. Writing {len(targets)} track(s)…")
            self._when_free(lambda: self._start(write=True, targets=targets))
        for t in targets:
            self._set_row(t)

    def _cancel_wait(self):
        waiting = list(self.pending_write.values())
        self.pending_write.clear()
        self.wait_btn.pack_forget()
        for t in waiting:
            self._set_row(t)
        self._refresh_counts()
        self._show_detail()

    def _when_free(self, job):
        """Runs job now, or once the analysis or write that's running has finished."""
        if self.busy:
            self._jobs.append(job)
        else:
            job()

    def _start(self, write: bool, targets: list[Track]):
        if not targets or self.busy:
            return
        self._set_busy(True)
        self.stop_flag.clear()
        self.progress.configure(maximum=len(targets), value=0)
        threading.Thread(target=self._worker, args=(targets, self._cfg(), write), daemon=True).start()

    @staticmethod
    def _sig(cfg: dict) -> str:
        return repr((cfg["max_cues"], cfg["fill_phrases"], cfg["phrase_spacing_bars"], cfg.get("use_serato_grid"),
                     cfg.get("intro_loop_bars", 8), cfg.get("outro_loop_bars", 8), 3,
                     sorted((k, v["name"], v["color"]) for k, v in cfg["cue_types"].items())))

    def _get_pool(self) -> ProcessPoolExecutor:
        """Worker processes stay up between jobs: starting them is the slow part of a one-track preview."""
        with self._pool_lock:
            if self._pool is None:
                # half the cores: analysis stays quick and the window and Serato stay responsive
                workers = max(1, min((os.cpu_count() or 2) // 2, 4))
                self._pool = ProcessPoolExecutor(max_workers=workers, initializer=worker.init_process)
            return self._pool

    def _preload(self):
        try:
            import queset.soundcloud  # noqa: F401  (loads the analysis code in the background)
        except Exception:
            pass
        self._warm_pool()

    def _warm_pool(self):
        try:
            pool = self._get_pool()
            for f in [pool.submit(worker.warm) for _ in range(min(2, pool._max_workers))]:
                f.result(timeout=120)
        except Exception as exc:
            updater.log(f"worker warm-up failed: {exc!r}")

    def _worker(self, targets: list[Track], cfg: dict, write: bool):
        written, failed = 0, 0
        try:
            written, failed = self._work(targets, cfg, write)
        except Exception as exc:     # never leave the window stuck on "busy"
            updater.log(f"worker failed: {exc!r}")
            self.events.put(("phase", f"Something went wrong: {type(exc).__name__}: {exc}"))
        finally:
            self.events.put(("finished", write, written, failed))

    def _work(self, targets: list[Track], cfg: dict, write: bool) -> tuple[int, int]:
        backup = serato.BackupLog(settings_mod.app_dir() / "backups") if write else None
        sig = self._sig(cfg)
        cfg["_sig"] = sig
        # tracks with edits keep them; others are analyzed again if the settings changed
        todo = [t for t in targets if not t.edited and
                (t.result is None or not t.result.get("ok") or t.result.get("_sig") != sig)]
        results: dict[str, dict] = {}
        if todo:
            self.events.put(("phase", f"Analyzing {len(todo)} track(s)…"))
            self.events.put(("progress_max", len(todo)))
            done = 0
            # tracks analyzed before (same file, same settings) come straight from the cache
            rest = []
            for t in todo:
                hit = worker.cached(str(t.path), sig)
                if hit is None:
                    rest.append(t)
                    continue
                hit["_sig"] = sig
                results[str(t.path)] = hit
                done += 1
                self.events.put(("analyzed", t, hit, done))
                time.sleep(0.002)          # let the window breathe between cache reads
            if rest:
                try:
                    pool = self._get_pool()
                    futs = {pool.submit(worker.analyze, str(t.path), cfg): t for t in rest}
                except Exception:          # a broken pool (a worker crashed): start a fresh one
                    with self._pool_lock:
                        self._pool = None
                    pool = self._get_pool()
                    futs = {pool.submit(worker.analyze, str(t.path), cfg): t for t in rest}
                for fut in as_completed(futs):
                    if self.stop_flag.is_set():
                        for f in futs:
                            f.cancel()
                        break
                    t = futs[fut]
                    try:
                        res = fut.result()
                    except Exception as exc:
                        res = {"path": str(t.path), "ok": False, "error": f"{type(exc).__name__}: {exc}"}
                        with self._pool_lock:
                            self._pool = None
                    res["_sig"] = sig
                    results[str(t.path)] = res
                    done += 1
                    self.events.put(("analyzed", t, res, done))
        written, failed = 0, 0
        if write and not self.stop_flag.is_set():
            self.events.put(("phase", "Writing cues…"))
            self.events.put(("progress_max", len(targets)))
            # Serato open: it would save its own SoundCloud cues over ours. Checked once here, and every 25 tracks
            sc_checked = -1
            for i, t in enumerate(targets, start=1):
                if self.stop_flag.is_set():
                    break
                res = results.get(str(t.path)) or t.result
                if not res or not res.get("ok"):
                    failed += 1
                    continue
                try:
                    # quantize: onto Serato's grid as it is in the track right now
                    grid = quantize_mod.serato_grid(t.path)
                    if grid is not None:
                        quantize_mod.quantize(res, grid, by_hand=t.edited)
                    if t.soundcloud:
                        cues = [soundcloud.XmlCue(c["pad"], c["position_ms"], c["color"], c["name"])
                                for c in res["cues"]]
                        check = sc_checked < 0 or i - sc_checked >= 25
                        if check:
                            sc_checked = i
                        backup.add(t.path, soundcloud.write_xml_cues(t.path, cues, check_serato=check))
                    else:
                        cues = [serato.Cue(c["pad"], c["position_ms"], c["color"], c["name"]) for c in res["cues"]]
                        loops = None
                        if "loops" in res:      # results from before loops existed leave the file's loops alone
                            loops = [serato.Loop(0, lp["start_ms"], lp["end_ms"], lp["name"]) for lp in res["loops"]]
                        backup.add(t.path, serato.write_cues(t.path, cues, loops))
                    if not t.edited:
                        # the tags changed the file's date, not its audio: keep the analysis cached under the new
                        # date, or every written track was analyzed all over again the next time
                        worker.restamp(str(t.path), sig, res)
                    written += 1
                    try:
                        written_log.mark([t.path])
                    except OSError:
                        pass
                    self.events.put(("written", t, None, i))
                except Exception as exc:
                    failed += 1
                    updater.log(f"write failed: {t.path}: {exc!r}")
                    self.events.put(("write_error", t, write_error_text(exc, t.path), i))
        return written, failed

    def _poll(self):
        handled = 0
        counts_due = False
        self._detail_dirty = False
        try:
            while handled < 60:          # never hold the window for long: the rest waits for the next tick
                handled += 1
                ev = self.events.get_nowait()
                kind = ev[0]
                try:
                    if kind == "phase":
                        self._set_status(ev[1])
                    elif kind == "call":       # work a background thread hands to the window (Tk isn't thread-safe)
                        ev[1]()
                    elif kind == "found_written":
                        _, t, ts = ev
                        if not t.written_at:
                            t.written_at = ts
                            self._set_row(t)
                    elif kind == "existing":
                        _, token, t, existing = ev
                        if token == self._detail_token and self._current() is t and t.result is None and existing:
                            self._clear_pads(keep_grid=True)
                            self._pad_grid([(c.pad, c.name, c.color, c.position_ms, None) for c in existing],
                                           heading="Pads in the file now:")
                    elif kind == "progress_max":
                        self.progress.configure(maximum=max(1, ev[1]), value=0)
                    elif kind == "playing":
                        self._tick_playhead()
                    elif kind == "analyzed":
                        _, t, res, n = ev
                        wf = res.get("waveform") if isinstance(res, dict) else None
                        if wf and isinstance(wf.get("peak"), list):
                            # compact arrays instead of lists of Python floats: ~8x less memory per track
                            import numpy as np
                            res["waveform"] = {k: np.asarray(v, np.float32) for k, v in wf.items()}
                        self.progress.configure(value=n)
                        if t.edited:
                            continue        # cues edited while this analysis ran: the edits win
                        t.result, t.written, t.edited = res, False, False
                        t.status = "Ready to write" if res["ok"] else "Couldn't analyze"
                        t.write_error = ""
                        counts_due = True
                        self._set_row(t)
                        self.progress.configure(value=n)
                        if str(t.path) in self.tree.selection():
                            self._detail_dirty = True
                    elif kind == "written":
                        _, t, _, n = ev
                        t.written, t.write_error = True, ""
                        t.written_at = written_log.when(t.path)
                        self._set_row(t)
                        self.progress.configure(value=n)
                        if str(t.path) in self.tree.selection():
                            self._detail_dirty = True
                    elif kind == "write_error":
                        _, t, err, _ = ev
                        t.write_error = err
                        self._set_row(t)
                        if str(t.path) in self.tree.selection():
                            self._detail_dirty = True
                    elif kind == "finished":
                        _, write, written, failed = ev
                        stopped = self.stop_flag.is_set()
                        self._set_busy(False)
                        self.progress.configure(value=0)
                        if stopped:
                            self._jobs.clear()
                        if stopped:
                            self._set_status("Stopped.", "idle")
                        elif write:
                            msg = f"Wrote cues to {written} track(s)."
                            if failed:
                                msg += f" {failed} failed."
                            msg += (" Serato shows them when it loads a track (if one shows old cues, select it "
                                    "and use Rescan ID3 Tags).")
                            self._set_status(msg, "warn" if failed else "ok")
                        if self.close_after_update and not self.update_running:
                            self._finish_close()
                            return
                        if not stopped:
                            self._auto_after_analysis()
                        while self._jobs and not self.busy:
                            self._jobs.pop(0)()
                        if self.busy:
                            continue
                        cur = self._current()
                        if cur is not None and cur.result is None and not stopped:
                            self._start(write=False, targets=[cur])
                        else:
                            self._show_detail()
                    elif kind == "update_status":
                        self._update_state(ev[1])
                    elif kind == "update_ready":
                        self._update_state(f"Build {ev[1]} ready", ready=True)
                        self._set_status(f"Build {ev[1]} is downloaded. It installs when you close QueSet, or now with "
                                         "Restart to update.", "ok")
                    elif kind == "update_done":
                        self.update_btn.configure(state="normal")
                        if self.relaunch_after_update:
                            self.relaunch_after_update = False
                            if updater.pending_update():
                                self._finish_close(relaunch=True)
                                return
                            messagebox.showinfo("Update", "You're on the newest build." if not updater.pending_update()
                                                else self.update_label.cget("text"), parent=self.root)
                        if self.close_after_update:
                            self._finish_close()
                            return
                except Exception as exc:     # one bad event must not stop the window from handling the rest
                    updater.log(f"event {kind} failed: {exc!r}")
                    if kind == "finished" and self.busy:
                        self._set_busy(False)
        except queue.Empty:
            pass
        if self._detail_dirty:
            self._show_detail()
        # "120 of 3000 analyzed" counts up while a long analysis runs, twice a second at most (it looks at every
        # track)
        if counts_due and self.busy and time.monotonic() - getattr(self, "_counts_at", 0.0) > 0.5:
            self._counts_at = time.monotonic()
            self._refresh_counts()
        self.root.after(15 if handled >= 60 else 60, self._poll)

    def _undo(self):
        if self.busy:
            return
        last = serato.latest_backup(settings_mod.app_dir() / "backups")
        if not last:
            messagebox.showinfo("Undo", "There is no write to undo.")
            return
        if not messagebox.askyesno("Undo last write", "Put back the hotcues the tracks had before the last write?"):
            return
        if serato.backup_has_soundcloud(last) and soundcloud.serato_running():
            messagebox.showwarning("Close Serato first",
                                   "Serato DJ Pro is open. Close it, then click Undo again.\n\n"
                                   "Serato keeps SoundCloud cues in memory and would save over the old ones.")
            return
        # in the background: putting back a few hundred tracks on a USB stick froze the window for a while
        self._set_busy(True)
        self.analyze_btn.configure(state="disabled")
        self._set_status("Putting back the hotcues from before the last write…", "info")
        keep = [(str(t.path), t.result["_sig"], t.result) for t in self.tracks.values()
                if t.result and t.result.get("ok") and t.result.get("_sig") and not t.edited]

        def run():
            import json
            try:
                restored = [item["path"] for item in json.loads(last.read_text(encoding="utf-8"))]
            except Exception:
                restored = []
            try:
                done, errors = serato.undo_backup(last)
            except Exception as exc:
                self.events.put(("call", lambda e=exc: self._undo_done(last, 0, [], [], e)))
                return
            try:
                written_log.forget(restored)
            except OSError:
                pass
            # the old tags are back, the audio never changed: the analyses stay cached under the files' new dates
            back = {os.path.normcase(p) for p in restored}
            for path, sig, res in keep:
                if os.path.normcase(path) in back:
                    worker.restamp(path, sig, res)
            self.events.put(("call", lambda: self._undo_done(last, done, errors, restored, None)))
        threading.Thread(target=run, daemon=True).start()

    def _undo_done(self, last: Path, done: int, errors: list[str], restored: list[str], failure):
        self._set_busy(False)
        if failure is not None:
            self._set_status("Undo failed: couldn't read the backup.", "err")
            messagebox.showerror("Undo", f"Couldn't read the backup {last.name}:\n{failure}")
            return
        for t in self.tracks.values():
            if t.written or t.written_at:
                t.written = False
                t.written_at = written_log.when(t.path)
                self._set_row(t)
        self._show_detail()
        msg = f"Restored {done} track(s)."
        if errors:
            msg += f" {len(errors)} couldn't be restored."
            messagebox.showwarning("Undo", msg + "\n\n" + "\n".join(errors[:10]))
        self._set_status(msg, "warn" if errors else "ok")
        while self._jobs and not self.busy:
            self._jobs.pop(0)()

    # ------------------------------------------------------------------------------------------------ detail
    def _current(self) -> Track | None:
        sel = self.tree.selection()
        return self.tracks.get(sel[0]) if len(sel) == 1 else None

    def _clear_pads(self, keep_grid: bool):
        """Empties the pads panel. The pad canvas itself is kept when it's about to be reused: building a new one
        on every click made Tk lay out the window and rebuild the pad pictures each time (~150 ms a click)."""
        keep = {getattr(self, "_pad_cv", None), getattr(self, "_pad_hint", None)} if keep_grid else set()
        for w in self.pads.winfo_children():
            if w not in keep:
                w.destroy()

    def _note(self, text: str = "", color: str = MUTED):
        if text:
            self.detail_note.configure(text=text, foreground=color)
            if not self.detail_note.winfo_manager():
                self.detail_note.pack(anchor="w", pady=(0, 14), after=self.detail_sub)
        else:
            self.detail_note.configure(text="")
            if self.detail_note.winfo_manager():
                self.detail_note.pack_forget()

    def _show_detail(self):
        t = self._current()
        self._note()
        self._clear_pads(keep_grid=t is not None and (not t.result or t.result.get("ok")))
        self.reset_btn.pack_forget()
        self.fine_btn.pack_forget()
        if t is None:
            n = len(self.tree.selection())
            self.detail_title.configure(text=f"{n} tracks selected" if n > 1 else "Cue types")
            self.detail_sub.configure(text="Click one track to see its pads and waveform.", foreground=MUTED)
            self.wave.show(None, "Click a track to see its waveform and where the cues go.")
            self._legend()
            return
        self.detail_title.configure(text=t.title)
        r = t.result
        if not r:
            self.detail_sub.configure(text="Analyzing…" if self.busy else "Not analyzed yet.", foreground=MUTED)
            self.wave.show(None, "Analyzing…" if self.busy else "Not analyzed yet.")
            self._pad_grid([])
            # the cues already in the file are read off the main thread (a USB stick can be slow)
            self._detail_token += 1
            token = self._detail_token

            def read():
                try:
                    existing = (soundcloud.read_xml_cues(t.path) if t.soundcloud else serato.read_cues(t.path))
                except Exception:
                    existing = []
                self.events.put(("existing", token, t, existing))
            threading.Thread(target=read, daemon=True).start()
            return
        if not r["ok"]:
            self.detail_sub.configure(text=self._kind_label(t) + "  ·  couldn't be analyzed", foreground=MUTED)
            self._note(r["error"], ERR)
            self.wave.show(None, "This track couldn't be analyzed.")
            return
        dur = r["duration"]
        if t.edited and not t.written:
            state = "edited, not written yet"
        elif str(t.path) in self.pending_write:
            state = "written when Serato closes"
        elif t.written or t.written_at:
            state = f"written {written_log.label(t.written_at)}".strip()
        else:
            state = "not written yet"
        grid = r.get("grid_source", "QueSet")
        if r.get("tempo_changes"):
            grid += " grid with tempo changes"
        else:
            grid += " grid"
        sub = (f"{self._kind_label(t)}  ·  {r['bpm']:.2f} BPM  ·  {int(dur // 60)}:{int(dur % 60):02d}  ·  {grid}"
               f"  ·  {state}")
        reasons = t.look_reasons(self._grid_on()) if not (t.written or t.written_at) else []
        self.detail_sub.configure(text=sub, foreground=MUTED)
        notes, color = [], MUTED
        if t.write_error:
            notes.append(f"✕  The last write failed: {t.write_error}.")
            color = ERR
        if reasons:
            notes.append("⚑  Needs a look: " + " ".join(reasons))
            color = color if t.write_error else LOOK
        if r.get("warning"):
            notes.append(f"⚠  {r['warning']}")
            color = color if notes[:-1] else WARN
        self._note("\n".join(notes), color)
        self._pad_grid([(c["pad"], c["name"], c["color"], c["position_ms"], c["bar"], c["time"]) for c in r["cues"]])
        if t.edited:
            self.reset_btn.pack(anchor="w", pady=(10, 0))
        elif reasons:
            self.fine_btn.pack(anchor="w", pady=(10, 0))
        self.wave.show(r)

    @staticmethod
    def _kind_label(t: Track) -> str:
        """MP3, FLAC… or SoundCloud: two tracks with the same name in different formats are told apart."""
        return "SoundCloud" if t.soundcloud else (t.path.suffix.lstrip(".").upper() or "File")

    def _pad_grid(self, cues, heading: str | None = None):
        """Eight pads in two rows, like the performance pads on a controller. Click one to hear it."""
        self._pad_data = ({c[0]: c for c in cues}, any(len(c) > 5 and c[5] is not None for c in cues))
        cv = getattr(self, "_pad_cv", None)
        if cv is None or not cv.winfo_exists():
            cv = self._pad_cv = tk.Canvas(self.pads, bg=PANEL, highlightthickness=0, bd=0, height=2 * 96 + 10)
            cv.pack(fill="x", anchor="n")
            self._pad_hint = tk.Label(self.pads, text="Click a pad to hear the track from its cue.", bg=PANEL,
                                      fg=FAINT, font=FONT_SMALL)
            cv.bind("<Configure>", lambda e: self._draw_pads())
            self.pads.bind("<Configure>", lambda e: self._draw_pads())         # taller window, taller pads
        if heading:
            ttk.Label(self.pads, text=heading, style="CardMuted.TLabel").pack(anchor="w", before=cv)
        playable = self._pad_data[1]
        if playable and not self._pad_hint.winfo_manager():
            self._pad_hint.pack(anchor="w", pady=(10, 0), after=cv)
        elif not playable and self._pad_hint.winfo_manager():
            self._pad_hint.pack_forget()
        self._draw_pads()

    def _draw_pads(self):
        cv = getattr(self, "_pad_cv", None)
        if cv is None or not cv.winfo_exists():
            return
        by_pad, playable = self._pad_data
        cv.delete("all")
        gap, w = 10, cv.winfo_width()
        if w < 40:
            return
        tw = (w - 3 * gap) // 4
        # pads grow with the window (like a controller's pads, a little taller than wide at most)
        room = self.pads.winfo_height() - (30 if playable else 0)
        th = int(max(76, min((room - gap) // 2, tw * 0.9, 112)))
        if getattr(self, "_pad_size", None) != (tw, th):
            self._pad_size = (tw, th)
            self.img.drop(lambda k: isinstance(k, tuple) and k[:1] == ("pad",) and k[2:] != (tw, th))
        if int(cv.cget("height")) != 2 * th + gap:     # only when it changes: a resize relays out the window
            cv.configure(height=2 * th + gap)
        for i in range(8):
            row, col = divmod(i, 4)
            x, y = col * (tw + gap), row * (th + gap)
            c = by_pad.get(i)
            if c:
                color = screen_color(c[2])
                img = self.img.rounded(("pad", color, tw, th), tw, th, 8, PAD_BG, PANEL, outline=color,
                                       width=1.6, top_glow=color)
            else:
                color = FAINT
                img = self.img.rounded(("pad", None, tw, th), tw, th, 8, PAD_BG, PANEL, outline=BORDER)
            tag = f"pad{i}"
            cv.create_image(x, y, image=img, anchor="nw", tags=tag)
            cv.create_text(x + 12, y + 10, text=str(i + 1), anchor="nw", fill=color, font=FONT_BOLD, tags=tag)
            if not c:
                cv.create_text(x + tw / 2, y + th / 2 + 4, text="empty", fill=FAINT, font=FONT_SMALL, tags=tag)
                continue
            if c[4]:
                cv.create_text(x + tw - 11, y + 12, text=f"bar {c[4]}", anchor="ne", fill=FAINT,
                               font=FONT_SMALL, tags=tag)
            name = c[1] if len(c[1]) <= 16 else c[1][:15] + "…"
            sec = c[3] / 1000
            cv.create_text(x + 12, y + th - 12, text=f"{int(sec // 60)}:{sec % 60:06.3f}", anchor="sw",
                           fill=MUTED, font=FONT_NUM, tags=tag)
            cv.create_text(x + 12, y + th - 31, text=name, anchor="sw", fill=TEXT, font=FONT_H2, tags=tag)
            if len(c) > 5 and c[5] is not None:
                # click a pad to hear the track from its cue, like hitting the pad in Serato
                play = cv.create_text(x + tw - 12, y + th - 11, text="▶", anchor="se", fill=color,
                                      font=FONT_SMALL, state="hidden", tags=tag)
                cv.tag_bind(tag, "<Button-1>", lambda e, t=c[5]: self._audition(t))
                cv.tag_bind(tag, "<Enter>", lambda e, p=play: (cv.itemconfigure(p, state="normal"),
                                                               cv.configure(cursor="hand2")))
                cv.tag_bind(tag, "<Leave>", lambda e, p=play: (cv.itemconfigure(p, state="hidden"),
                                                               cv.configure(cursor="")))


    def _legend(self):
        table = tk.Frame(self.pads, bg=PANEL)
        table.pack(fill="x")
        table.columnconfigure(2, weight=1)
        for i, kind in enumerate(KIND_ORDER):
            t = self.settings["cue_types"][kind]
            dot = tk.Canvas(table, width=12, height=12, bg=PANEL, highlightthickness=0)
            dot.create_image(0, 0, anchor="nw", image=self.img.rounded(("dot", t["color"]), 12, 12, 6,
                                                                      screen_color(t["color"]), PANEL))
            dot.grid(row=i, column=0, pady=2, sticky="w")
            tk.Label(table, text=t["name"], anchor="w", bg=PANEL, fg=TEXT, font=FONT_BOLD).grid(
                row=i, column=1, sticky="w", padx=(10, 16))
            tk.Label(table, text=KIND_HELP[kind], anchor="w", justify="left", bg=PANEL, fg=MUTED, font=FONT,
                     wraplength=300).grid(row=i, column=2, sticky="w")
        tk.Frame(self.pads, bg=BORDER, height=1).pack(fill="x", pady=(10, 8))
        tk.Label(self.pads, text="SoundCloud tracks: choose Add ▸ SoundCloud playlists. QueSet uses the waveform and "
                                 "beat grid Serato saved for each track, so play or analyze them in Serato once first.",
                 bg=PANEL, fg=FAINT, font=FONT_SMALL, justify="left", wraplength=400).pack(anchor="w")

    # ------------------------------------------------------------------------------------------------ audition
    def _audition(self, t: float):
        track = self._current()
        if track is None:
            return
        if track.soundcloud:
            self._set_status("SoundCloud tracks can't be played here. Check the cues in Serato.")
            return
        if not audio_available():
            self._set_status("Listening works in the Windows app.")
            return
        self._last_audition = t
        self.player.play(str(track.path), t, on_start=lambda: self.events.put(("playing",)),
                         on_error=lambda exc: self.events.put(("phase", f"Couldn't play: {exc}")))

    def _space(self, event):
        if isinstance(event.widget, (tk.Entry, ttk.Entry, ttk.Spinbox, ttk.Combobox)):
            return
        if self.player.position() is not None:
            self._stop_audio()
        elif self._last_audition is not None:
            self._audition(self._last_audition)
        return "break"

    def _stop_audio(self):
        self.player.stop()
        self.wave.set_playhead(None)

    def _tick_playhead(self):
        pos = self.player.position()
        self.wave.set_playhead(pos)
        if pos is not None:
            self.root.after(40, self._tick_playhead)

    def _cues_edited(self):
        t = self._current()
        if t is None:
            return
        t.edited, t.written = True, False
        self._set_row(t)
        self._show_detail()

    def _mark_fine(self, tracks: list[Track] | None = None):
        for t in tracks or ([self._current()] if self._current() else []):
            t.checked = True
            self._set_row(t)
        self._refresh_counts()
        self._show_detail()

    def _reset_edits(self):
        t = self._current()
        if t is None or self.busy:
            return
        t.edited, t.result = False, None
        self._start(write=False, targets=[t])

    # ------------------------------------------------------------------------------------------------ tour
    def start_tour(self):
        if self.tour is not None and self.tour.active:
            return
        if self.root.state() == "iconic":
            return

        def done():
            self.settings["tour_done"] = True
            settings_mod.save(self.settings)
        self.tour = Tour(self.root, [
            ("Add your music",
             "Click Add for a folder (your USB stick works), single files or SoundCloud playlists. You can also "
             "drag files and folders onto the window.\n\nWant new tracks cued by themselves? Settings ▸ Watch.",
             self.add_btn),
            ("Check the cues",
             "QueSet puts cues on the intro, builds, drops and breakdowns. Tracks marked Needs a look (orange) are "
             "the ones it's unsure about: check those. Drag a flag to move a cue, click to listen.",
             self.wave.master),
            ("Write them for Serato",
             "Write all puts the cues in your tracks. If Serato DJ Pro is open, QueSet waits and writes when you "
             "close it. Undo last write puts the old cues back.",
             self.write_all_btn),
        ], on_done=done)

    # ------------------------------------------------------------------------------------------------ updates
    def _check_update(self):
        if self.update_running:
            return
        self.update_running = True
        try:
            build = updater.check_and_download(lambda text: self.events.put(("update_status", text)))
            if build:
                self.events.put(("update_ready", build))
        except Exception as exc:
            updater.log(f"check failed: {exc}")
            self.events.put(("update_status", "Update check failed (see Settings → Updates)"))
        finally:
            self.update_running = False
            self.events.put(("update_done",))

    def _update_now(self):
        if not updater.is_installed_build():
            messagebox.showinfo("Update", "Updates work in the installed QueSet.exe, not when running from source.")
            return
        if not updater.get_token():
            self._open_settings(tab=3)
            return
        if self.busy:
            messagebox.showinfo("Update", "Wait until QueSet has finished analyzing or writing.")
            return
        if updater.pending_update():
            self._finish_close(relaunch=True)
            return
        self.relaunch_after_update = True
        self.update_btn.configure(state="disabled")
        if not self.update_running:
            threading.Thread(target=self._check_update, daemon=True).start()

    def _on_close(self):
        if self.busy and not messagebox.askyesno("Quit", "QueSet is still working. Quit anyway?"):
            return
        if self.pending_write and not messagebox.askyesno(
                "Quit", f"{len(self.pending_write)} track(s) are waiting for Serato DJ Pro to close and haven't "
                        "got their cues yet. Quit anyway?"):
            return
        if self.update_running and updater.is_installed_build():
            if messagebox.askyesno("Update downloading",
                                   "An update is still downloading. Wait for it and install it when it's done?\n\n"
                                   "(No closes now; the download restarts next time you open QueSet.)"):
                self.close_after_update = True
                self._set_status("Finishing the update download. QueSet closes by itself when it's done.")
                return
        self._finish_close()

    def _finish_close(self, relaunch: bool = False):
        self._save_window()
        self.player.cleanup()
        if self._pool is not None:
            try:
                self._pool.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
        try:
            if updater.apply_on_exit(relaunch=relaunch):
                updater.log(f"close: install script started (relaunch={relaunch})")
        except Exception as exc:
            updater.log(f"close: could not start install: {exc}")
        self.root.destroy()

    def _set_status(self, text, kind: str | None = None):
        """The line at the bottom left. kind (info, ok, warn, err, idle) colours its dot; without one it's guessed."""
        if kind is None:
            low = text.lower()
            kind = ("err" if any(w in low for w in ("couldn't", "failed", "went wrong", "error")) else
                    "ok" if low.startswith(("wrote", "restored", "all tracks analyzed", "settings saved", "added",
                                            "compared")) else
                    "info" if low.endswith("…") else "idle")
        self.status.configure(text=text, foreground=TEXT if kind in ("ok", "err") else MUTED)
        self.status_dot.delete("all")
        self.status_dot.create_oval(1, 1, 9, 9, fill=STATUS_COLORS.get(kind, FAINT), outline="")


def main():
    if os.name == "nt":
        try:
            # its own taskbar identity, so Windows shows QueSet's icon instead of a generic one
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except Exception:
            pass
        try:
            from ctypes import windll  # sharper text on high-DPI screens
            windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    try:
        from tkinterdnd2 import TkinterDnD      # drag and drop of files from Explorer
        root = TkinterDnD.Tk()
    except Exception:
        root = tk.Tk()
    QueSetApp(root)
    if "--minimized" in sys.argv:            # started with Windows to watch folders: stay out of the way
        root.iconify()
    root.mainloop()
