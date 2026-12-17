"""Put a streamed track into Serato's own search box, so it can be loaded from there.

Serato gives other apps no way to load a stream (SoundCloud, TIDAL, ...) onto a deck, and
won't take one in a crate, so a stream can't be dragged in like a file. What any app can do
is what you'd do by hand: switch to Serato, press Ctrl+F, and type the track's name. Serato's
Streaming Search then shows the stream at the top of the list, ready to drag onto a deck.

The name goes in with Ctrl+V rather than typed key by key. If the search box ever failed to
take focus, typed letters would land on Serato's single-key deck shortcuts; a paste does
nothing there. Your clipboard is put back afterwards.
"""
from __future__ import annotations

import platform
import re
import threading
import time

# Bits of a title that only make the search miss: "(Original Mix)", "[Free Download]", ...
_NOISE = re.compile(r"([\(\[]|\*+)[^\)\]*]*(original mix|free d(ownload|l)|out now|premiere|buy)[^\)\]*]*([\)\]]|\*+)"
                    r"|\bfree d(ownload|l)\b", re.I)  # also a bare "FREE DL" at the end
_SPACES = re.compile(r"\s+")


def search_text(title: str | None, artist: str | None) -> str:
    """What to type into Serato's search to find this track."""
    title = _SPACES.sub(" ", _NOISE.sub(" ", title or "")).strip()
    artist = (artist or "").strip()
    # SoundCloud uploads often repeat the artist in the title ("Artist - Track").
    if artist and not title.lower().startswith(artist.lower()):
        title = f"{artist} {title}".strip()
    if len(title) > 80:  # cut between words: half a word makes Serato's search miss
        title = title[:81].rsplit(" ", 1)[0] if " " in title[:81] else title[:80]
    return title


class Keys:
    """The few Windows calls this needs, kept apart so tests can stand in for them."""

    def find_serato(self):
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def each(hwnd, _):
            if user32.IsWindowVisible(hwnd):
                buf = ctypes.create_unicode_buffer(256)
                user32.GetWindowTextW(hwnd, buf, 256)
                if buf.value.startswith("Serato DJ"):
                    found.append(hwnd)
                    return False
            return True

        user32.EnumWindows(each, 0)
        return found[0] if found else None

    def focus(self, hwnd) -> bool:
        import ctypes

        user32 = ctypes.windll.user32
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        # Windows only lets the app you're using hand focus to another window. Tapping Alt
        # first is the usual way to count as that app.
        user32.keybd_event(0x12, 0, 0, 0)
        user32.keybd_event(0x12, 0, 2, 0)
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.15)
        return self.in_front(hwnd)

    def in_front(self, hwnd) -> bool:
        """Serato is the window you're using: the window in front belongs to Serato. Serato
        can put another of its own windows in front (a search or browser panel), so this
        compares the program, not the one window."""
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        front = user32.GetForegroundWindow()
        if not front:
            return False
        if front == hwnd:
            return True
        a, b = wintypes.DWORD(), wintypes.DWORD()
        user32.GetWindowThreadProcessId(front, ctypes.byref(a))
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(b))
        return bool(a.value) and a.value == b.value

    def chord(self, *vks: int) -> None:
        """Press keys together, e.g. chord(CTRL, ord('F')), then let them all go."""
        import ctypes

        user32 = ctypes.windll.user32
        for vk in vks:
            user32.keybd_event(vk, user32.MapVirtualKeyW(vk, 0), _flags(vk), 0)
        for vk in reversed(vks):
            user32.keybd_event(vk, user32.MapVirtualKeyW(vk, 0), _flags(vk) | 2, 0)  # KEYEVENTF_KEYUP
        time.sleep(0.06)

    def get_clipboard(self) -> str | None:
        return _clipboard(None)

    def set_clipboard(self, text: str) -> None:
        _clipboard(text)


CTRL = 0x11
SHIFT = 0x10
LEFT, UP, RIGHT, DOWN = 0x25, 0x26, 0x27, 0x28
# The arrow keys are "extended" keys. Sent without saying so, and without a scan code, Windows
# and Serato read them as the number-pad arrows, and Shift+number-pad-Left isn't Serato's load
# shortcut: Serato does nothing. A real key press always carries both.
_EXTENDED = {LEFT, UP, RIGHT, DOWN, 0x21, 0x22, 0x23, 0x24, 0x2D, 0x2E}


def _flags(vk: int) -> int:
    return 0x1 if vk in _EXTENDED else 0  # KEYEVENTF_EXTENDEDKEY
BACKSPACE = 0x08  # not a Serato shortcut, so it does nothing if search somehow isn't in focus.
# (Delete is: Ctrl+Delete deletes the selected track or crate. Escape quits Serato.)


def clear_serato_search(keys: Keys | None = None) -> str:
    """Empty Serato's search box. Returns "ok", or why it couldn't."""
    if keys is None:
        if platform.system() != "Windows":
            return "not_windows"
        keys = Keys()
    hwnd = keys.find_serato()
    if not hwnd:
        return "no_serato"
    if not keys.focus(hwnd):
        return "no_focus"
    keys.chord(CTRL, ord("F"))
    keys.chord(CTRL, ord("A"))
    keys.chord(BACKSPACE)
    return "ok"


def find_in_serato(title: str | None, artist: str | None, keys: Keys | None = None) -> str:
    """Show this track in Serato's search. Returns "ok", or why it couldn't."""
    text = search_text(title, artist)
    if not text:
        return "no_name"
    if keys is None:
        if platform.system() != "Windows":
            return "not_windows"
        keys = Keys()
    hwnd = keys.find_serato()
    if not hwnd:
        return "no_serato"
    if not keys.focus(hwnd):
        return "no_focus"  # don't press anything if Serato isn't the window in front
    before = keys.get_clipboard()
    keys.set_clipboard(text)
    keys.chord(CTRL, ord("F"))  # Serato: move the cursor to search
    keys.chord(CTRL, ord("A"))  # replace whatever was searched before
    keys.chord(CTRL, ord("V"))
    if before is not None:
        threading.Timer(1.0, keys.set_clipboard, args=(before,)).start()
    return "ok"


RESULTS_WAIT = 1.5  # seconds for Serato's streaming search to show its results
# Serato's own keys: arrows move the selection in its track list, Shift+Left loads the
# selected track onto deck 1 and Shift+Right onto deck 2. None of them are typed letters,
# so nothing lands on a deck shortcut if the search box keeps the keyboard.
# Checked by hand on Max's Serato DJ Pro 5.1 (Nov 18 2026): Down, Up, Shift+Left loads the top result.
TO_FIRST_RESULT = [(DOWN,), (UP,), (UP,), (UP,)]
LOAD_KEY = {1: (SHIFT, LEFT), 2: (SHIFT, RIGHT)}


def load_in_serato(title: str | None, artist: str | None, deck: int, keys: Keys | None = None,
                   wait: float = RESULTS_WAIT) -> str:
    """Search Serato for this track and load the top result onto deck 1 or 2, by pressing
    Serato's own keys. Returns "ok", or why it couldn't.

    Serato's "Protect playing deck" setting makes Serato refuse to load onto a deck that's
    playing, so a wrong deck can never cut the music."""
    if deck not in LOAD_KEY:
        return "bad_deck"
    if keys is None and platform.system() != "Windows":
        return "not_windows"
    keys = keys or Keys()
    found = find_in_serato(title, artist, keys)
    if found != "ok":
        return found
    time.sleep(wait)
    hwnd = keys.find_serato()
    # You clicked somewhere else meanwhile: press nothing. Don't bring Serato back to the front,
    # or the keys would land after all.
    if not hwnd or not keys.in_front(hwnd):
        return "switched_away"
    for chord in TO_FIRST_RESULT:
        keys.chord(*chord)
    keys.chord(*LOAD_KEY[deck])
    return "ok"


def _clipboard(text: str | None) -> str | None:
    """Read the clipboard's text, or replace it when text is given."""
    import ctypes
    from ctypes import wintypes

    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    user32.GetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    CF_UNICODETEXT = 13
    for _ in range(10):  # another app may have it open for a moment
        if user32.OpenClipboard(None):
            break
        time.sleep(0.02)
    else:
        return None
    try:
        if text is None:
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return None
            ptr = kernel32.GlobalLock(handle)
            try:
                return ctypes.wstring_at(ptr)
            finally:
                kernel32.GlobalUnlock(handle)
        data = (text + "\0").encode("utf-16-le")
        handle = kernel32.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
        ptr = kernel32.GlobalLock(handle)
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(handle)
        user32.EmptyClipboard()
        user32.SetClipboardData(CF_UNICODETEXT, handle)
        return text
    finally:
        user32.CloseClipboard()
