"""Open Segue when Serato opens and close it when Serato closes (Windows).

A small watcher starts with Windows (an entry under the user's Run key) and checks every couple of
seconds whether Serato is running. When Serato starts it opens the panel without taking focus
from Serato, and when Serato closes it asks the panel to quit. Opening Segue by hand still works
as before, and a Segue opened without Serato is left alone. The switch is in settings.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from .updater import in_dj_suite

APP_DIR = Path(__file__).resolve().parent.parent
SETTINGS = APP_DIR / "segue-settings.json"  # next to segue.log, which updates leave alone
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "Segue"
MUTEX = "Local\\Segue.Watcher"
EVERY = 2.0  # seconds between looks at the running programs
PORT = 8766  # Segue's own port. Up to 1.5 it was 8765, which fxbox uses too.
OLD_PORT = 8765  # where a Segue from before 1.6 may still be running


def is_serato(exe: str) -> bool:
    """Serato DJ Pro, Lite, or the older plain "Serato DJ"."""
    return exe.lower().startswith("serato dj") and exe.lower().endswith(".exe")


def enabled(file: Path = SETTINGS) -> bool:
    """On unless turned off in settings."""
    try:
        return bool(json.loads(file.read_text(encoding="utf-8")).get("follow_serato", True))
    except (OSError, ValueError, AttributeError):
        return True


def set_enabled(on: bool, file: Path = SETTINGS) -> None:
    try:
        d = json.loads(file.read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            d = {}
    except (OSError, ValueError):
        d = {}
    d["follow_serato"] = bool(on)
    tmp = file.with_name(file.name + ".tmp")  # half a file would turn the switch back on
    tmp.write_text(json.dumps(d), encoding="utf-8")
    os.replace(tmp, file)


def pythonw(exe: str = sys.executable) -> str:
    """The console-less Python next to this one, so nothing flashes up on screen."""
    p = Path(exe)
    w = p.with_name("pythonw.exe")
    return str(w) if p.name.lower() == "python.exe" and w.exists() else exe


def watch_command(py: str, app_dir: Path = APP_DIR) -> str:
    """What Windows runs at sign-in: the watcher, started by a small file in the install folder
    (watch.pyw), which works out where the app is. Windows can't have a double quote in a
    folder name, so quoting both paths is enough."""
    return f'"{py}" "{Path(app_dir) / "ai_dj" / "watch.pyw"}"'


def step(was_running: bool, running: bool) -> str | None:
    """What to do when Serato's state changes: "open" when it starts, "close" when it stops."""
    if running and not was_running:
        return "open"
    if was_running and not running:
        return "close"
    return None


# ---------------------------------------------------------------- Windows only below

def _register(on: bool) -> None:
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, watch_command(pythonw()))
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except FileNotFoundError:
                pass


def _spawn(args: list[str]) -> None:
    DETACHED, NEW_GROUP, NO_WINDOW = 0x8, 0x200, 0x08000000
    # Its output goes nowhere, so tell it to write its log (see __main__.py).
    subprocess.Popen([pythonw(), "-m", "ai_dj", *args], cwd=str(APP_DIR), close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     env={**os.environ, "SEGUE_NO_CONSOLE": "1"},
                     creationflags=DETACHED | NEW_GROUP | NO_WINDOW)


def ensure() -> None:
    """Called when the panel opens: keep the sign-in entry pointing at this Python and this
    install, and make sure the watcher is running (a second one quits by itself)."""
    if sys.platform != "win32" or not enabled():
        return
    try:
        _register(True)
        _spawn(["--watch"])
    except Exception as exc:
        print(f"Open with Serato: {exc}")


def turn(on: bool) -> None:
    """The settings switch."""
    set_enabled(on)
    if sys.platform != "win32" or in_dj_suite():  # Setwing opens and closes Live's window itself
        return
    try:
        _register(on)
        if on:
            _spawn(["--watch"])
    except Exception as exc:  # the watcher sees the setting and stops by itself when off
        print(f"Open with Serato: {exc}")


def serato_running() -> bool:
    """Look through the running programs for Serato, without starting any (tasklist would)."""
    import ctypes
    import ctypes.wintypes as wt

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD),
                    ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    k32 = ctypes.windll.kernel32
    k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    k32.Process32FirstW.argtypes = k32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == ctypes.c_void_p(-1).value:
        return False
    try:
        e = PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(e)
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            if is_serato(e.szExeFile):
                return True
            ok = k32.Process32NextW(snap, ctypes.byref(e))
        return False
    finally:
        k32.CloseHandle(snap)


def who(port: int, timeout: float = 1.0) -> str | None:
    """Which app answers on this port: "segue", "other" (something else, such as fxbox) or None
    (nothing). Only a Segue may ever be asked to quit: fxbox shares the old port, and a quit
    sent there stopped its effects in the middle of a set."""
    def get(path: str):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"Host": f"127.0.0.1:{port}"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read(200_000) or b"{}")

    try:
        d = get("/api/whoami")
        return "segue" if isinstance(d, dict) and d.get("app") == "segue" else "other"
    except urllib.error.HTTPError:
        pass  # a Segue from before 1.6 has no /api/whoami: its /api/state gives it away
    except OSError:
        return None  # nothing listening
    except ValueError:
        return "other"
    try:
        d = get("/api/state?mode=live")
        return "segue" if isinstance(d, dict) and "suggestions" in d and "library_size" in d else "other"
    except (OSError, ValueError):
        return "other"


def segue_port() -> int | None:
    """The port a running Segue is on, the new one or the old one."""
    for port in (PORT, OLD_PORT):
        if who(port) == "segue":
            return port
    return None


def _panel_open() -> bool:
    return segue_port() is not None


def _quit_panel(port: int | None = None) -> None:
    """Ask Segue to close. After a gig it stays open a little for the recap offer."""
    port = port or segue_port()
    if port is None or who(port) != "segue":  # never another app: fxbox would stop mid-set
        return
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/quit", data=b'{"from_serato": true}', method="POST",
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=3).read()
    except Exception as exc:
        print(f"Close Segue: {exc}")


def _version_on_disk() -> str:
    try:
        return (Path(__file__).with_name("__init__.py")).read_text(encoding="utf-8")
    except OSError:
        return ""


def watch() -> int:
    """The watcher itself. Runs until the switch is turned off."""
    if in_dj_suite():  # left by a Setwing up to 0.6.1, whose switch started one: Setwing does this now
        _register(False)
        return 0
    import ctypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    mutex = k32.CreateMutexW(None, False, MUTEX)
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS: one is running already
        return 0
    print("Watching for Serato")
    version = _version_on_disk()
    try:
        was = serato_running()  # Serato already open: nothing to do until it closes
    except Exception as exc:
        print(f"Looking for Serato: {exc}")
        was = False
    while enabled():
        time.sleep(EVERY)
        on_disk = _version_on_disk()
        # Segue updated itself: let the new watcher take over. Mid-update the file can be
        # missing for a moment; starting a watcher then would find no app and leave none running.
        if on_disk and on_disk != version:
            k32.CloseHandle(ctypes.c_void_p(mutex))
            _spawn(["--watch"])
            return 0
        try:
            now = serato_running()
        except Exception as exc:
            print(f"Looking for Serato: {exc}")
            continue
        action = step(was, now)
        was = now
        if action == "open" and not _panel_open():
            print("Serato opened: opening Segue")
            _spawn(["--from-serato"])
        elif action == "close" and _panel_open():
            print("Serato closed: closing Segue")
            _quit_panel()
    print("Open with Serato is off: stopped watching")
    return 0
