"""Pressing Serato's own keys on a Mac: the same few calls as Keys in serato_find.py.

macOS only lets a program press keys once you allow it (System Settings > Privacy & Security >
Accessibility). Serato's shortcuts are the same as on Windows, with Command for Ctrl.

A Mac key press is a place on the keyboard, not a letter, and letters move: where US keyboards have
A, French ones have Q, and Command+Q quits Serato in the middle of a set. So before each search
Segue asks macOS where the letters are on the keyboard in use, and presses nothing if it can't tell.

Only what comes with macOS, through ctypes. macOS ends a program that asks about the keyboard from
anywhere but its main thread, so `python -m ai_dj.mac_keys`, a program of its own, does the asking.
"""
from __future__ import annotations

import ctypes
import functools
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from .serato_find import BACKSPACE, CTRL, DOWN, LEFT, RIGHT, SHIFT, UP

_FRAMEWORKS = "/System/Library/Frameworks/"
_SERATO = re.compile(r"serato dj( pro| lite)?( [\d.]+)?", re.I)
# Keys that are in the same place on every keyboard: Windows' number for them, and the Mac's
_FIXED = {0x09: 48, BACKSPACE: 51, LEFT: 123, RIGHT: 124, DOWN: 125, UP: 126}
_ARROWS = {LEFT, RIGHT, DOWN, UP}
_HELD = {CTRL: (55, 1 << 20), SHIFT: (56, 1 << 17)}  # Command and Shift: the key, and its flag
_ARROW_FLAGS = (1 << 21) | (1 << 23)  # what a real arrow key press carries
LETTERS = "AFPV"  # the ones Segue presses with Command
_UTF8 = 0x08000100


def programs_in(out: str) -> list[tuple[int, str]]:
    """[(process id, program file)] from ps."""
    found = []
    for line in out.splitlines():
        pid, _, exe = line.strip().partition(" ")
        if pid.isdigit() and exe.strip():
            found.append((int(pid), exe.strip()))
    return found


def serato_in(programs: list[tuple[int, str]]) -> tuple[int, str] | None:
    """Serato itself, not a helper of it."""
    return next((p for p in programs if _SERATO.fullmatch(p[1].rsplit("/", 1)[-1])), None)


def app_of(exe: str) -> str | None:
    """"/Applications/Serato DJ Pro.app" from the program file inside it."""
    head, found, _ = exe.partition(".app/Contents/")
    return head + ".app" if found else None


@functools.lru_cache(maxsize=1)
def _libs():
    cf = ctypes.CDLL(_FRAMEWORKS + "CoreFoundation.framework/CoreFoundation")
    ax = ctypes.CDLL(_FRAMEWORKS + "ApplicationServices.framework/ApplicationServices")
    p = ctypes.c_void_p
    cf.CFStringCreateWithCString.restype, cf.CFStringCreateWithCString.argtypes = p, [p, ctypes.c_char_p, ctypes.c_uint32]
    cf.CFRelease.restype, cf.CFRelease.argtypes = None, [p]
    cf.CFEqual.restype, cf.CFEqual.argtypes = ctypes.c_ubyte, [p, p]
    cf.CFDictionaryCreate.restype = p
    cf.CFDictionaryCreate.argtypes = [p, ctypes.POINTER(p), ctypes.POINTER(p), ctypes.c_long, p, p]
    ax.AXIsProcessTrusted.restype, ax.AXIsProcessTrusted.argtypes = ctypes.c_ubyte, []
    ax.AXIsProcessTrustedWithOptions.restype, ax.AXIsProcessTrustedWithOptions.argtypes = ctypes.c_ubyte, [p]
    ax.AXUIElementCreateApplication.restype, ax.AXUIElementCreateApplication.argtypes = p, [ctypes.c_int]
    ax.AXUIElementSetMessagingTimeout.argtypes = [p, ctypes.c_float]
    ax.AXUIElementCopyAttributeValue.argtypes = [p, p, ctypes.POINTER(p)]
    ax.AXUIElementSetAttributeValue.argtypes = [p, p, p]
    ax.CGEventCreateKeyboardEvent.restype = p
    ax.CGEventCreateKeyboardEvent.argtypes = [p, ctypes.c_uint16, ctypes.c_bool]
    ax.CGEventSetFlags.restype, ax.CGEventSetFlags.argtypes = None, [p, ctypes.c_uint64]
    ax.CGEventPost.restype, ax.CGEventPost.argtypes = None, [ctypes.c_uint32, p]
    return cf, ax


def _const(lib, name: str):
    return ctypes.c_void_p.in_dll(lib, name)


@functools.lru_cache(maxsize=None)
def _cfstr(text: str):
    return _libs()[0].CFStringCreateWithCString(None, text.encode(), _UTF8)


def allowed(ask: bool = False) -> bool:
    """May Segue press keys? ask: have macOS show its own question, which leads to the setting."""
    cf, ax = _libs()
    if ax.AXIsProcessTrusted():
        return True
    if ask:
        keys = (ctypes.c_void_p * 1)(_const(ax, "kAXTrustedCheckOptionPrompt").value)
        values = (ctypes.c_void_p * 1)(_const(cf, "kCFBooleanTrue").value)
        options = cf.CFDictionaryCreate(None, keys, values, 1, None, None)
        ax.AXIsProcessTrustedWithOptions(options)
        cf.CFRelease(options)
    return False


def _get(pid: int, name: str):
    """What macOS says about a program: True, False, "something" (it's there), or None."""
    cf, ax = _libs()
    app = ax.AXUIElementCreateApplication(pid)
    if not app:
        return None
    try:
        ax.AXUIElementSetMessagingTimeout(app, 1.0)
        value = ctypes.c_void_p()
        if ax.AXUIElementCopyAttributeValue(app, _cfstr(name), ctypes.byref(value)) or not value.value:
            return None
        try:
            for boolean, says in (("kCFBooleanTrue", True), ("kCFBooleanFalse", False)):
                if cf.CFEqual(value, _const(cf, boolean)):
                    return says
            return "something"
        finally:
            cf.CFRelease(value)
    finally:
        cf.CFRelease(app)


def _set(pid: int, name: str, on: bool) -> None:
    cf, ax = _libs()
    app = ax.AXUIElementCreateApplication(pid)
    if app:
        ax.AXUIElementSetMessagingTimeout(app, 1.0)
        ax.AXUIElementSetAttributeValue(app, _cfstr(name), _const(cf, "kCFBooleanTrue" if on else "kCFBooleanFalse"))
        cf.CFRelease(app)


def layout() -> dict[str, int]:
    """Where the letters are on the keyboard in use, {"F": 3, ...}. Main thread only."""
    cf, _ = _libs()
    hi = ctypes.CDLL(_FRAMEWORKS + "Carbon.framework/Carbon")
    p = ctypes.c_void_p
    for name in ("TISCopyCurrentKeyboardLayoutInputSource", "TISCopyCurrentASCIICapableKeyboardLayoutInputSource"):
        getattr(hi, name).restype, getattr(hi, name).argtypes = p, []
    hi.TISGetInputSourceProperty.restype, hi.TISGetInputSourceProperty.argtypes = p, [p, p]
    cf.CFDataGetBytePtr.restype, cf.CFDataGetBytePtr.argtypes = p, [p]
    hi.LMGetKbdType.restype, hi.LMGetKbdType.argtypes = ctypes.c_uint8, []
    hi.UCKeyTranslate.argtypes = [p, ctypes.c_uint16, ctypes.c_uint16, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
                                  ctypes.POINTER(ctypes.c_uint32), ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong), p]
    prop = _const(hi, "kTISPropertyUnicodeKeyLayoutData")
    for source in (hi.TISCopyCurrentKeyboardLayoutInputSource, hi.TISCopyCurrentASCIICapableKeyboardLayoutInputSource):
        now = source()
        data = hi.TISGetInputSourceProperty(now, prop) if now else None
        if not data:
            continue
        table, kind, found = cf.CFDataGetBytePtr(data), hi.LMGetKbdType(), {}
        # With Command held first: Russian keyboards, say, have Latin letters only then
        for held in (1, 0):
            for code in range(128):
                dead, n, text = ctypes.c_uint32(), ctypes.c_ulong(), (ctypes.c_uint16 * 8)()
                if not hi.UCKeyTranslate(table, code, 0, held, kind, 1, ctypes.byref(dead), 8, ctypes.byref(n), text) \
                        and n.value == 1:
                    found.setdefault(chr(text[0]).upper(), code)
        got = {c: found[c] for c in LETTERS if c in found}
        if len(got) == len(LETTERS):
            return got
    return {}


def _own_program(what: str):
    env = {k: v for k, v in os.environ.items() if k != "DJSUITE_HELPER"}
    r = subprocess.run([sys.executable, "-m", "ai_dj.mac_keys", what], capture_output=True, text=True, timeout=5,
                       cwd=str(Path(__file__).resolve().parent.parent), env=env, stdin=subprocess.DEVNULL)
    return json.loads(r.stdout)


def allowed_after_reopening() -> bool:
    """macOS may tell only programs that start after you allowed it: does a new one get to press keys?"""
    try:
        return _own_program("allowed") is True
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def ask_layout() -> dict[int, int]:
    """layout(), from a program of its own, by Windows' key numbers. Empty when it can't tell."""
    try:
        got = {ord(c): int(code) for c, code in _own_program("layout").items()}
        return got if set(got) == set(map(ord, LETTERS)) else {}
    except (OSError, ValueError, AttributeError, TypeError, subprocess.SubprocessError) as exc:
        print(f"Keyboard: can't tell where the letters are: {exc}")
        return {}


class MacKeys:
    _asked = False  # macOS's own question, once per start: after that the page says what to do

    def __init__(self):
        self.codes = dict(_FIXED)
        self.exe = ""

    def find_serato(self) -> int | None:
        try:
            out = subprocess.run(["/bin/ps", "-axo", "pid=,comm="], capture_output=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        found = serato_in(programs_in(out.decode("utf-8", "replace")))
        if not found:
            return None
        self.exe = found[1]
        return found[0]

    def why_not(self) -> str:
        """Why no key can be pressed at all, or ""."""
        if allowed():
            return ""
        if allowed_after_reopening():
            return "reopen"
        ask, MacKeys._asked = not MacKeys._asked, True
        return "" if allowed(ask) else "no_permission"

    def focus(self, pid: int) -> bool:
        _set(pid, "AXHidden", False)
        _set(pid, "AXFrontmost", True)
        front = self._until(lambda: self.in_front(pid), 0.6)
        if not front or not _get(pid, "AXFocusedWindow"):  # it wouldn't come, or its window is in the Dock
            app = app_of(self.exe)
            if app and self.find_serato() == pid:  # still there: "open" would start a Serato that has closed
                try:
                    subprocess.run(["/usr/bin/open", "-a", app], capture_output=True, timeout=5)
                except (OSError, subprocess.SubprocessError):
                    pass
            if not self._until(lambda: self.in_front(pid) and _get(pid, "AXFocusedWindow"), 1.5):
                return False
        letters = ask_layout()  # now, with Serato in front: macOS can keep a keyboard for each app
        self.codes = {**_FIXED, **letters}
        return bool(letters) and self.in_front(pid)

    def _until(self, ready, seconds: float) -> bool:
        end = time.monotonic() + seconds
        while not ready():
            if time.monotonic() > end:
                return False
            time.sleep(0.05)
        return True

    def in_front(self, pid: int) -> bool:
        return _get(pid, "AXFrontmost") is True

    def chord(self, *vks: int) -> None:
        """Press keys together, e.g. chord(CTRL, ord('F')), then let them all go."""
        plan = plan_of(vks, self.codes)
        cf, ax = _libs()
        for code, down, flags in plan:
            event = ax.CGEventCreateKeyboardEvent(None, code, down)
            if event:
                ax.CGEventSetFlags(event, flags)
                ax.CGEventPost(0, event)
                cf.CFRelease(event)
            time.sleep(0.005)
        time.sleep(0.06)

    def get_clipboard(self) -> str | None:
        try:
            r = subprocess.run(["/usr/bin/pbpaste", "-Prefer", "txt"], capture_output=True, timeout=3, env=_utf8())
        except (OSError, subprocess.SubprocessError):
            return None
        return r.stdout.decode("utf-8", "replace") or None  # a picture, say, isn't text: nothing to put back

    def set_clipboard(self, text: str) -> None:
        subprocess.run(["/usr/bin/pbcopy"], input=text.encode("utf-8"), timeout=3, env=_utf8(), check=True)


def plan_of(vks, codes: dict[int, int]) -> list[tuple[int, bool, int]]:
    """The presses for a chord: [(key, down, flags)]. All or nothing: a key that isn't known raises
    KeyError before anything is pressed."""
    down, up, flags = [], [], 0
    for vk in vks:
        if vk in _HELD:
            code, flag = _HELD[vk]
            up.append((code, False, flags))
            flags |= flag
            down.append((code, True, flags))
        else:
            code, held = codes[vk], flags | (_ARROW_FLAGS if vk in _ARROWS else 0)
            down.append((code, True, held))
            up.append((code, False, held))
    return down + up[::-1]


def _utf8() -> dict[str, str]:
    return {**os.environ, "LC_ALL": "en_US.UTF-8"}  # without it, é and ü come out wrong


if __name__ == "__main__":
    print(json.dumps(allowed() if sys.argv[1:] == ["allowed"] else layout()))
