"""Setwing: Segue, fxbox and QueSet in one app.

One window with four tabs:

  Live, Sets  Segue (live mix suggestions, and sets from the set builder)
  FX          fxbox (Serato's effects and stems from the LPD8)
  Cues        QueSet (phrase hotcues), as a page like Segue and fxbox (its window still opens too)

One app: Setwing.exe (built by app.spec) is the whole thing. It opens one window of its own
(Windows' WebView2, with the logo) and runs fxbox, Segue and QueSet inside it, as hidden helpers
of Setwing.exe itself: nothing else opens, and no Python has to be installed.

Live safety: each tool is a helper of its own, so one crashing never takes another down. The
suite starts one again by itself when it crashes, and never stops a healthy one on its own.
Closing the window closes the tools with it, and asks first while Serato is open (closing fxbox
then cuts Serato's MIDI). The suite crashing leaves the tools running.

From a git checkout it also runs as `pythonw djsuite.py` (standard library only; the window is
pywebview's when that is installed, else Edge's app mode).
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import crash_reports
import edition
import mac
import suite_update

VERSION = "0.6.3"
# Setwing.exe: the folder the exe is in (shell.html, the tools' folders and the rest sit there).
FROZEN = bool(getattr(sys, "frozen", False))
HERE = edition.HERE
# Setwing carries its own copies of the tools, next to this file: segue/, fxbox/ and queset/
# (with queset/dist/QueSet/QueSet.exe once it's built). The suite uses those first. Each one
# still runs on its own from its folder, exactly as before.
# On a Mac they run from a copy outside Setwing.app, which main() brings up to date (mac.py).
BUNDLE = edition.data_dir() / "app" if mac.PACKED else HERE
PORT = 8770  # the suite's own page
BUILD = edition.EDITION  # "dev" or "beta"
APP_NAME = edition.NAME  # "Setwing Dev" or "Setwing Beta" (edition.py)
# The parts this build has, in the order they start (fxbox first: Serato needs its MIDI port).
# Beta has no FX: its tab says "Coming later", and nothing here looks for, starts or stops an fxbox.
TOOLS = ("fxbox", "segue", "queset") if edition.HAS_FX else ("segue", "queset")
SEGUE_PORT = 8766  # Segue 1.6+ (Segue up to 1.5 used 8765, the same as fxbox)
FXBOX_PORT = 8765
QUESET_PORT = 8767  # QueSet's page (QueSet --web), shown in the Cues tab
APP_DIR = edition.data_dir()
SETTINGS = APP_DIR / "settings.json"
LOG = APP_DIR / "djsuite.log"
MOVED_IN = "moved-in.json"  # in APP_DIR: the older DJ Suite's settings were copied already
# Seconds without the window before the suite's own server stops. Edge and Chrome slow a
# minimised window's timers down to about once a minute after five minutes, so this has to be
# well above a minute, or a minimised suite would stop itself mid-gig.
NO_PING_QUIT = 180.0
WATCH_EVERY = 2.0  # seconds between two looks at the helpers the suite started (a crash is restarted)
RESTARTS = 3  # at most this many restarts of one tool ...
RESTART_WINDOW = 600.0  # ... within this many seconds; then its tab says so and waits for Max
QUIT_WAIT = 6.0  # seconds a closing tool gets to finish by itself before the suite ends it
CLOSE_OLDER_WAIT = 15.0  # seconds the older app's parts get to close by themselves at the first start
RECHECK_OTHER = 15.0  # seconds before asking again who an unknown program on a tool's port is
RECHECK_KNOWN = 30.0  # seconds before making sure a tool's port still has that tool on it
START_GRACE = 45.0  # seconds a tool the suite started may take to answer, if it can't be watched
FIND_AGAIN = 30.0  # seconds before looking for a missing tool's folder again (disk work)
PROGRAMS_EVERY = 4.0  # seconds between two looks at the list of running programs (Serato, QueSet)

# Straight to this computer: a system or VPN proxy must never stand between the suite and the
# tools (urllib would otherwise send 127.0.0.1 through a proxy set in Windows or HTTP_PROXY, and
# fxbox and Segue would look like strangers). It also skips the proxy lookup on every request.
_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def log(msg: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True) if sys.stdout else None
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > 400_000:
            LOG.replace(LOG.with_suffix(".log.1"))
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


# ------------------------------------------------------------------ settings

def load_settings(file: Path | None = None) -> dict:
    try:
        d = json.loads((file or SETTINGS).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(d: dict, file: Path | None = None) -> None:
    file = file or SETTINGS
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_name(file.name + ".tmp")
    tmp.write_text(json.dumps(d, indent=2), encoding="utf-8")
    os.replace(tmp, file)


# ------------------------------------------------------------------ finding the tools

def _home() -> Path:
    return Path(os.environ.get("USERPROFILE") or Path.home())


def _desktops() -> list[Path]:
    """Desktop folders, OneDrive's first: Windows often moves the Desktop into OneDrive."""
    home = _home()
    out = []
    for env in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        if os.environ.get(env):
            out.append(Path(os.environ[env]) / "Desktop")
    out += [home / "OneDrive" / "Desktop", home / "Desktop"]
    seen, uniq = set(), []
    for p in out:
        k = str(p).lower()
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    return uniq


def is_segue_dir(p: Path) -> bool:
    return (p / "ai_dj" / "__init__.py").is_file() and (p / "ai_dj" / "app.py").is_file()


def is_fxbox_dir(p: Path) -> bool:
    return (p / "hub.py").is_file() and (p / "fxbox.py").is_file()


def bundled(name: str) -> Path | None:
    """Setwing's own copy of a tool: Segue's or fxbox's folder, or QueSet.exe once built."""
    if name == "segue":
        p = BUNDLE / "segue"
        return p if is_segue_dir(p) else None
    if name == "fxbox":
        p = BUNDLE / "fxbox"
        return p if is_fxbox_dir(p) else None
    p = BUNDLE / "queset" / "dist" / "QueSet" / "QueSet.exe"
    return p if p.is_file() else None


def queset_source() -> Path | None:
    """QueSet's launcher in Setwing's queset folder, for when QueSet.exe hasn't been built:
    it sets up QueSet's Python parts the first time, then opens it."""
    p = BUNDLE / "queset" / "run_queset.bat"
    return p if p.is_file() and (BUNDLE / "queset" / "main.py").is_file() else None


def _has_queset_parts() -> bool:
    """Can this Python run QueSet's analysis (numpy, scipy, av, mutagen)? Looked up, not imported."""
    import importlib.util
    try:
        return all(importlib.util.find_spec(m) is not None for m in ("numpy", "scipy", "av", "mutagen"))
    except (ImportError, ValueError):
        return False


def queset_page_cmd() -> tuple[list[str], Path, str] | None:
    """How to start QueSet's page (the Cues tab): (command, folder, kind). Only Setwing's own
    QueSet: an older QueSet.exe found elsewhere has no page, and still opens as its own window.
    kind "setup" is QueSet's launcher setting up its Python parts the first time, in a window
    of its own so Max sees it working."""
    q = BUNDLE / "queset"
    # --stay: inside Setwing the Cues tab is always there, so QueSet never closes itself when idle
    args = ["--web", "--no-browser", "--stay", "--port", str(QUESET_PORT)]
    has_source = (q / "main.py").is_file() and (q / "queset" / "web.py").is_file()
    if FROZEN and has_source:  # Setwing.exe carries QueSet's parts: it runs QueSet's page itself
        return [*tool_python(), "main.py", *args], q, "python"
    exe = bundled("queset")
    if exe:
        return [str(exe), *args], exe.parent, "exe"
    if not has_source:
        return None
    if os.environ.get("LOCALAPPDATA"):
        venv = Path(os.environ["LOCALAPPDATA"]) / "QueSet" / "venv" / "Scripts"
        for name in ("pythonw.exe", "python.exe"):
            if (venv / name).is_file():
                return [str(venv / name), "main.py", *args], q, "python"
    if _has_queset_parts():
        return [pythonw(), "main.py", *args], q, "python"
    if os.name == "nt" and queset_source():
        return ["cmd.exe", "/c", str(queset_source()), *args], q, "setup"
    return None


def find_segue(settings: dict) -> Path | None:
    if bundled("segue"):
        return bundled("segue")
    cands = [settings.get("segue_dir")]
    if os.environ.get("LOCALAPPDATA"):
        cands.append(Path(os.environ["LOCALAPPDATA"]) / "Segue")
    for c in cands:
        if c and is_segue_dir(Path(c)):
            return Path(c)
    return None


def find_fxbox(settings: dict) -> Path | None:
    return bundled("fxbox") or find_other_fxbox(settings)


def find_other_fxbox(settings: dict) -> Path | None:
    """An fxbox folder outside Setwing: the one picked before, or one on the Desktop."""
    cands: list = [settings.get("fxbox_dir")]
    for d in _desktops():
        cands += [d / "AI PROJECTS" / "fxbox", d / "AI Projects" / "fxbox", d / "fxbox"]
    for c in cands:
        if c and is_fxbox_dir(Path(c)):
            return Path(c)
    for d in _desktops():  # any folder on the Desktop with an fxbox folder in it
        try:
            for sub in d.iterdir():
                if sub.is_dir() and is_fxbox_dir(sub / "fxbox"):
                    return sub / "fxbox"
        except OSError:
            continue
    return None


def find_queset(settings: dict, max_depth: int = 3) -> Path | None:
    """QueSet.exe: the one picked before, or the first found in the usual places."""
    if bundled("queset"):
        return bundled("queset")
    saved = settings.get("queset_exe")
    if saved and Path(saved).is_file():
        return Path(saved)
    roots = [*_desktops(), _home() / "Downloads", _home() / "Documents"]
    if os.environ.get("LOCALAPPDATA"):
        roots += [Path(os.environ["LOCALAPPDATA"]) / "Programs", Path(os.environ["LOCALAPPDATA"]) / "QueSet"]
    for root in roots:
        hit = _search(root, "queset.exe", max_depth)
        if hit:
            return hit
    return None


def _search(root: Path, name: str, depth: int) -> Path | None:
    try:
        entries = list(os.scandir(root))
    except OSError:
        return None
    for e in entries:
        if e.is_file() and e.name.lower() == name:
            return Path(e.path)
    if depth <= 0:
        return None
    for e in entries:
        try:
            if e.is_dir(follow_symlinks=False) and not e.name.startswith((".", "$")) \
                    and e.name.lower() not in ("node_modules", "__pycache__", "update"):
                hit = _search(Path(e.path), name, depth - 1)
                if hit:
                    return hit
        except OSError:
            continue
    return None


# ------------------------------------------------------------------ who is running

def who(port: int, timeout: float = 0.8) -> str | None:
    """"segue", "fxbox", "djsuite", "other" (something else) or None (nothing there).
    Older Segue and fxbox have no /api/whoami, so their own pages give them away."""
    def get(path):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
        with _direct.open(req, timeout=timeout) as r:
            return json.loads(r.read(300_000) or b"{}")

    try:
        d = get("/api/whoami")
        app = d.get("app") if isinstance(d, dict) else None
        return app if app in ("segue", "fxbox", "queset", "djsuite") else "other"
    except (urllib.error.HTTPError, ValueError):
        pass  # no /api/whoami, or not JSON: try the older pages
    except http.client.HTTPException:
        return "other"  # it answered, but not like a web page: not one of ours
    except OSError:
        return None  # nothing there, or it didn't answer in time
    except Exception:
        return "other"
    for path, looks_like in (("/api/status", lambda d: "running" in d or "starting" in d),
                             ("/api/state?mode=live", lambda d: "suggestions" in d)):
        try:
            d = get(path)
            if isinstance(d, dict) and looks_like(d):
                return "fxbox" if path == "/api/status" else "segue"
        except Exception:
            pass
    return "other"


def ask_to_quit(name: str, port: int) -> bool:
    """Ask a part to close by itself. True: QueSet is writing cues, and closes once that's done."""
    body = {"app": "fxbox"} if name == "fxbox" else {"when_idle": True}
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/quit", data=json.dumps(body).encode(),
                                     method="POST", headers={"Content-Type": "application/json"})
        with _direct.open(req, timeout=3) as r:
            ans = json.loads(r.read() or b"{}")
        if isinstance(ans, dict) and ans.get("held"):
            log(f"{name} finishes its work first, then closes")
            return True
        log(f"asked {name} to quit")
    except (OSError, ValueError, http.client.HTTPException) as exc:  # a part can be gone before its answer is out
        log(f"asking {name} to quit: {exc}")
    return False


def edition_on(port: int) -> str | None:
    """Which build a suite or a part on this port belongs to: "dev", "beta", or "" when it doesn't
    say (DJ Suite up to 0.5.4, or a tool on its own). None: nothing answered."""
    try:
        with _direct.open(f"http://127.0.0.1:{port}/api/whoami", timeout=3) as r:
            d = json.loads(r.read(10_000) or b"{}")
        e = d.get("edition") if isinstance(d, dict) else ""
        return e if e in edition.NAMES else ""
    except (urllib.error.HTTPError, ValueError):
        return ""
    except (OSError, http.client.HTTPException):
        return None


def port_open(port: int, timeout: float = 0.25) -> bool:
    """Is anything listening? Much cheaper than asking who it is."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


_TOOLHELP: tuple | None = None


def _toolhelp():
    """Windows' process list functions, set up once (not on every look)."""
    global _TOOLHELP
    if _TOOLHELP is None:
        import ctypes
        import ctypes.wintypes as wt

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                        ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD),
                        ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
                        ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                        ("szExeFile", ctypes.c_wchar * 260)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
        k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
        k32.Process32FirstW.argtypes = k32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        k32.Process32FirstW.restype = k32.Process32NextW.restype = wt.BOOL
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        _TOOLHELP = (k32, PROCESSENTRY32W)
    return _TOOLHELP


def running_programs() -> set[str]:
    """Lower-case names of the running programs (Windows and Mac; empty elsewhere)."""
    if mac.MAC:
        return mac.program_names()
    if os.name != "nt":
        return set()
    try:
        k32, PROCESSENTRY32W = _toolhelp()
    except Exception as exc:
        log(f"can't list programs: {exc}")
        return set()
    import ctypes
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    if not snap or snap == ctypes.c_void_p(-1).value:
        return set()
    names = set()
    try:
        e = PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(e)
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            names.add(e.szExeFile.lower())
            ok = k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        k32.CloseHandle(snap)
    return names


def serato_open(names: set[str]) -> bool:
    """Windows lists "serato dj pro.exe", a Mac "serato dj pro"."""
    return any(n.startswith("serato dj") and (mac.MAC or n.endswith(".exe")) for n in names)


# ------------------------------------------------------------------ starting a tool

def bring_fxbox_settings(folder: Path, settings: dict) -> None:
    """The first time Setwing's own fxbox starts, it takes the settings of the fxbox Max used
    before (copied: that fxbox folder is left exactly as it was, and still works on its own)."""
    dst = folder / "settings.json"
    if dst.exists() or mac.PACKED:  # no older fxbox on a Mac, and looking on the Desktop makes macOS ask
        return
    try:
        old = find_other_fxbox(settings)
        if old and old.resolve() != folder.resolve() and (old / "settings.json").is_file():
            shutil.copy2(old / "settings.json", dst)
            log(f"copied fxbox settings from {old}")
    except OSError as exc:
        log(f"couldn't copy fxbox settings: {exc}")


def pythonw() -> str:
    """The console-less Python next to this one, so nothing flashes up."""
    p = Path(sys.executable)
    w = p.with_name("pythonw.exe")
    return str(w) if os.name == "nt" and w.is_file() else sys.executable


def tool_python() -> list[str]:
    """What runs a tool's Python code. Setwing.exe runs it itself (app.py makes the exe act as
    Python for `-m module` and `script.py`), so the tools are helpers of Setwing, with no
    window, and need no Python on the computer. From a git checkout: pythonw."""
    return [sys.executable] if FROZEN else [pythonw()]


def spawn(cmd: list[str], cwd: Path, env: dict | None = None, console: bool = False) -> subprocess.Popen:
    """Start a program that lives on by itself: closing the suite never takes it down.
    console: in a window of its own (QueSet's first-run setup, so Max sees it working)."""
    kw: dict = dict(cwd=str(cwd), close_fds=True, env={**os.environ, **(env or {})})
    kw["env"]["DJSUITE_EDITION"] = edition.EDITION  # the part says so, so the other build leaves it alone
    kw["env"]["QUESET_DATA"] = str(APP_DIR / "QueSet")  # Dev and Beta each keep their own cue settings
    if FROZEN:  # its output goes nowhere, so Setwing.exe has to be told to keep its errors in a log
        kw["env"]["DJSUITE_HELPER"] = "1"
    if not console:
        kw.update(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if os.name == "nt":
        # a console of its own and its own group / detached, own group, no window
        kw["creationflags"] = (0x10 | 0x200) if console else (0x8 | 0x200 | 0x08000000)
    else:
        kw["start_new_session"] = True
    return subprocess.Popen(cmd, **kw)


NAMES = {"segue": "Segue", "fxbox": "fxbox", "queset": "QueSet"}
# What Max sees: Setwing's tabs, never the tools behind them
PARTS = {"segue": "Live and Sets", "fxbox": "FX", "queset": "Cues"}


def where_errors(name: str) -> str:
    """Where a part's errors are written, for a note."""
    if FROZEN:
        return f"Details: {APP_DIR / 'logs' / (name + '.log')}"
    return {"segue": "Details: segue.log in the segue folder.", "fxbox": "Details: fxbox.log in the fxbox folder.",
            "queset": "Details: %APPDATA%\\QueSet\\update.log."}[name]


def others_running_here(folder: Path) -> list[str]:
    """Programs running from Setwing's folder (an fxbox or Segue started on its own and still
    loading, say), other than the suite itself. Windows only; asks Windows for command lines."""
    if os.name != "nt":
        return []
    ps = ("Get-CimInstance Win32_Process | ForEach-Object { "
          "\"$($_.ProcessId)`t$($_.ExecutablePath)`t$($_.CommandLine)\" }")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                             capture_output=True, text=True, timeout=20, creationflags=0x08000000).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        log(f"can't list command lines: {exc}")
        return []
    return running_from(out, folder, os.getpid())


def running_from(listing: str, folder: Path, own_pid: int) -> list[str]:
    """From "pid<TAB>exe<TAB>command line" lines: which tools run from this folder."""
    here = str(folder).lower().rstrip("\\/") + "\\"  # "Setwing" isn't "Setwing Dev"
    found: list[str] = []
    for line in listing.splitlines():
        parts = line.split("\t", 2)
        if len(parts) < 3 or not parts[0].strip().isdigit() or int(parts[0]) == own_pid:
            continue
        exe, cmd = parts[1].lower(), parts[2].lower()
        # Segue starts as "pythonw -m ai_dj" (no folder in its command line), and QueSet from
        # its code runs on its own Python in %LOCALAPPDATA%\QueSet: count those wherever they are.
        if here not in exe and here not in cmd and " -m ai_dj" not in cmd and "\\queset\\venv\\" not in exe:
            continue
        if "djsuite.py" in cmd and "hub.py" not in cmd:
            continue  # another Setwing window: just the suite, nothing that plays
        name = ("QueSet" if "queset" in exe or "queset" in cmd else
                "fxbox" if "hub.py" in cmd or "fxbox" in cmd else
                "Segue" if "ai_dj" in cmd or "segue" in cmd else "A program from Setwing's folder")
        if name not in found:
            found.append(name)
    return found


class Suite:
    """What the window shows, and the few things it can do. Never stops a tool."""

    def __init__(self, settings_file: Path | None = None, segue_port: int = SEGUE_PORT,
                 fxbox_port: int = FXBOX_PORT, queset_port: int = QUESET_PORT):
        self.settings_file = settings_file or SETTINGS
        self.settings = load_settings(self.settings_file)
        self.ports = {"segue": segue_port, "fxbox": fxbox_port, "queset": queset_port}
        self.lock = threading.Lock()  # one start at a time
        self.probe = threading.Lock()  # one look at the ports at a time (two windows, or a poll and a click)
        self.starting: dict[str, float] = {}  # tool -> when the suite started it
        self.note: dict[str, str] = {}
        self.last_ping = time.time()
        self._queset: Path | None = None
        self._queset_looked = 0.0
        self._queset_search: threading.Thread | None = None
        self._names: set[str] = set()
        self._names_at = 0.0
        self._found: dict[str, tuple[float, Path | None]] = {}  # tool -> (when looked, folder)
        self._picking = threading.Lock()  # one Find window at a time
        self.known: dict[int, str] = {}  # port -> who answered there last time
        self.known_at: dict[int, float] = {}
        self.procs: dict[str, subprocess.Popen] = {}  # helpers the suite started (to spot a crash, and to close)
        self.answered: set[str] = set()  # helpers in procs that have answered on their port at least once
        self.restarts: dict[str, list[float]] = {}  # tool -> when the suite restarted it after a crash
        self.closing = False  # the window is closing: a tool that stops now is not a crash
        self.over = False  # the window is gone for good: nothing starts any more
        self.gave_up: set[str] = set()  # tools that kept stopping: left alone until Max presses Try again
        self.crashed: set[str] = set()  # tools that crashed after running, for the watcher to restart
        self.qwin: subprocess.Popen | None = None  # QueSet's own window, opened by Setwing.exe
        self.updater: suite_update.Updater | None = None
        self.reporter: crash_reports.Reporter | None = None  # set by main(): crash reports, if the tester agrees
        self.pings = 0  # how often the window asked for the status
        self.quit = threading.Event()  # set when the suite should close (to install an update)
        # Live's own small window, in front of Serato: a helper of its own, never one of the parts
        self.url = ""  # this Setwing's address, set by main()
        self.run = uuid.uuid4().hex  # tells this Setwing from one opened later
        self.live: subprocess.Popen | None = None
        self.live_lock = threading.Lock()
        self.live_can = False  # can this computer show it? (watch() finds out)
        self.live_popped = False  # it had its turn since Serato opened: closed by hand, it stays closed
        self.live_note = ""
        self.serato_gone = 0  # looks in a row that didn't find Serato
        self.kinds: dict[str, str] = {}  # how a tool was started ("setup": QueSet's first-run launcher)

    # -- state
    def programs(self) -> set[str]:
        if time.time() - self._names_at > PROGRAMS_EVERY:
            self._names, self._names_at = running_programs(), time.time()
        return self._names

    def queset_path(self, look: bool = False) -> Path | None:
        # Searching folders costs disk time: once at the start, then only when asked (Cues tab),
        # at most every 10 minutes while it isn't found. The search runs on its own, so the
        # window never waits for a slow disk or OneDrive.
        if self._queset and self._queset.is_file():
            return self._queset
        if self._queset_looked == 0 or (look and time.time() - self._queset_looked > 600):
            self._queset_looked = time.time()
            if not (self._queset_search and self._queset_search.is_alive()):
                self._queset_search = threading.Thread(target=self._look_for_queset, daemon=True)
                self._queset_search.start()
        return self._queset

    def _look_for_queset(self) -> None:
        try:
            self._queset = find_queset(self.settings)
        except Exception as exc:  # a folder that vanished mid-search, and the like
            log(f"looking for QueSet: {exc}")

    def folder(self, name: str) -> Path | None:
        """Where Segue or fxbox lives. Remembered for a while: a stopped tool's tab asks every
        couple of seconds, and looking through the Desktop each time is wasted disk work."""
        if name == "queset":
            how = queset_page_cmd()
            return how[1] if how else None
        at, found = self._found.get(name, (0.0, None))
        if time.time() - at > FIND_AGAIN or (found and not found.is_dir()):
            found = find_segue(self.settings) if name == "segue" else find_fxbox(self.settings)
            self._found[name] = (time.time(), found)
        return found

    def who(self, port: int) -> str | None:
        """Who's on a port, asking only when something changed: a quick "is anything there"
        check every time, and the full question only for a newcomer. (Old Segue copies answer
        it with a whole suggestions list, which is work for Segue.)"""
        if not port_open(port):
            self.known.pop(port, None)
            return None
        k = self.known.get(port)
        # Ask again now and then: fxbox or Segue may have taken a stranger's port over between
        # two looks (a quick restart), and "blocked" would otherwise stay forever; or a tool
        # crashed and something else grabbed its port before the next look.
        age = time.time() - self.known_at.get(port, 0)
        if k is None or age > (RECHECK_OTHER if k == "other" else RECHECK_KNOWN):
            w = who(port)
            if w is None:
                # Something is listening but didn't answer in time (busy, or still starting up).
                # Never call that "nothing there": the page would reload and Start would launch a
                # second copy mid-gig. A tool that was there stays "running" while it's busy.
                return k or "busy"
            self.known[port], self.known_at[port] = w, time.time()
        return self.known[port]

    def _alive(self, name: str) -> bool:
        """A copy the suite started that is still running (loading, and not answering yet)."""
        p = self.procs.get(name)
        return p is not None and p.poll() is None

    def tool(self, name: str) -> dict:
        with self.probe:
            return self._tool(name)

    def _tool(self, name: str) -> dict:
        port = self.ports[name]
        w = self.who(port)
        folder = ""
        if w == name:
            self.starting.pop(name, None)
            if name in self.procs:
                self.answered.add(name)
            state = "running"
        elif w == "busy":
            state = "starting"  # something is on its port and hasn't answered yet
        elif w is not None:
            state = "blocked"  # another program sits on its port
        elif self._alive(name):
            # Still loading (Segue reads the whole Serato library before it opens its port,
            # which can take minutes). Never "stopped" while it lives: Start would then launch a
            # second copy, and a second Segue closes the first one when it's ready.
            state = "starting"
        elif not self._died(name) and time.time() - self.starting.get(name, 0) < START_GRACE:
            state = "starting"
        else:
            self._died(name)
            self.starting.pop(name, None)
            found = self.folder(name)
            folder = str(found) if found else ""
            state = "stopped" if found else "missing"
        since = self.starting.get(name)
        return {"state": state, "port": port, "folder": folder,
                "url": f"http://127.0.0.1:{port}/?embed=1", "note": self.note.get(name, ""),
                "blocked_by": w if state == "blocked" else "", "gave_up": state == "stopped" and name in self.gave_up,
                "starting_for": int(time.time() - since) if state == "starting" and since else 0}

    def _died(self, name: str) -> bool:
        """A tool the suite started that closed again before it answered: say so, with where to look.
        One that had answered and then stopped crashed: the watcher starts it again (watch())."""
        p = self.procs.get(name)
        if p is None or p.poll() is None:
            return False
        self.procs.pop(name, None)
        if name in self.answered:
            self.answered.discard(name)
            self.starting.pop(name, None)
            if not self.closing:
                # One app: a part that stops while Setwing is open comes back by itself, whatever
                # the reason (inside Setwing none of them has a Quit of its own any more)
                self.crashed.add(name)
                log(f"{name} stopped (code {p.returncode})")
                if self.reporter:
                    self.reporter.part_stopped(name, p.returncode)
            return True
        if self.kinds.pop(name, None) == "setup" and p.returncode == 0:
            # QueSet's launcher is done setting up and has started QueSet: its page opens soon
            self.starting[name] = time.time()
            return False
        self.starting.pop(name, None)
        self.note[name] = f"{PARTS[name]} closed right after starting. {where_errors(name)}"
        if not self.closing:
            self.crashed.add(name)  # tried again by the watcher, a few times at most
            if self.reporter:
                self.reporter.part_stopped(name, p.returncode)
        log(f"{name} exited right after starting (code {p.returncode})")
        return True

    def status(self, look_for_queset: bool = False) -> dict:
        names = self.programs()
        # Setwing.exe opens QueSet's window itself: no QueSet.exe to look for on the disk
        q = None if FROZEN else self.queset_path(look_for_queset)
        return {
            "app": "djsuite", "version": VERSION, "edition": edition.EDITION, "name": APP_NAME,
            "segue": self.tool("segue"),
            "fxbox": self.tool("fxbox") if "fxbox" in TOOLS else {"state": "later"},
            # QueSet's page, shown in the Cues tab like Segue and fxbox
            "queset": self.tool("queset"),
            # QueSet's own window (watched folders, Compare with my cues): QueSet.exe, or Setwing's
            # own QueSet from its code (Windows) when no QueSet.exe is anywhere
            "queset_window": {"path": str(q or (queset_source() if os.name == "nt" else None)
                                          or (BUNDLE / "queset" / "main.py" if FROZEN else None) or ""),
                              "running": "queset.exe" in names or (self.qwin is not None and self.qwin.poll() is None),
                              "looking": bool(self._queset_search and self._queset_search.is_alive())},
            "serato": serato_open(names),
            "live_window": {"can": self.live_can, "open": self.live_open(), "note": self.live_note},
            "autostart": self.settings.get("autostart", True),
            "update": self._update_status(names),
            "crash_reports": self.reporter.status() if self.reporter else {"available": False, "on": False, "ask": False},
        }

    def _update_status(self, names: set[str]) -> dict:
        if not self.updater:
            return {"state": "off"}
        u = self.updater.status()
        # Install closes Setwing's own tools itself (update_action): only Serato holds it up
        if u.get("blocked") and not serato_open(names):
            u["blocked"] = ""
        return u

    def busy_reason(self, thorough: bool = False) -> str:
        """What is running that an update must wait for: "" when nothing is. An update never
        stops a tool, so it only installs when fxbox, Segue, QueSet and Serato are all closed.
        thorough: also look for any program running from Setwing's folder (slower: only right
        before installing, never on every status)."""
        # QueSet's page (Cues tab) counts as QueSet, like its own window
        running = [NAMES[n] for n in TOOLS if port_open(self.ports[n]) or self._alive(n)]
        names = running_programs() if thorough else self.programs()
        if "queset.exe" in names and "QueSet" not in running:
            running.append("QueSet")
        if thorough and not running:
            running += others_running_here(BUNDLE)
        if running:
            return (f"{running[0]} is running." if len(running) == 1 else
                    f"{', '.join(running[:-1])} and {running[-1]} are running.")
        if serato_open(names):
            return "Serato is open."
        return ""

    def update_action(self, what: str) -> dict:
        u = self.updater
        if not u:
            return {"ok": False, "message": "Updates are off."}
        if what == "check":
            return {"ok": True, "update": u.check()}
        if what == "download":
            return {"ok": True, "update": u.download()}
        # One app, one update: pressing Update closes Setwing's own tools (like closing the
        # window does), but never while Serato is open, and never another program's copy.
        if serato_open(running_programs()):
            return {"ok": False, "message": "Close Serato first, then press Install now.", "update": u.status()}
        up = [n for n in TOOLS if port_open(self.ports[n]) or self._alive(n)]
        held = self.close_tools(stop_if_held=True)
        if held:
            return {"ok": False, "message": held, "update": u.status()}
        r = {}
        try:
            r = u.install(pythonw())
        finally:
            if not r.get("ok"):  # it isn't closing after all: bring back what it closed
                self.closing = False
                for name in up:
                    self.start(name)
        if r.get("ok"):
            # Only the suite closes, so the setup can replace its files. No tool is running
            # (install refuses otherwise). The answer goes out first.
            threading.Timer(1.0, self.quit.set).start()
        return {**r, "update": u.status()}

    # -- one app: crash restart and closing together
    def watch(self, stop: threading.Event) -> None:
        """Look at the helpers every couple of seconds: one that crashed after running starts
        again by itself (at most RESTARTS times in RESTART_WINDOW), and the others are never
        touched. Only a port check per helper: no requests, so it costs next to nothing."""
        self.live_can = (os.name == "nt" or mac.MAC) and native_window_ok()
        while not stop.wait(WATCH_EVERY):
            for look_at in (self.check_crashes, self.follow_serato):
                try:
                    look_at()
                except Exception as exc:
                    log(f"watch: {exc}")

    # -- Live in front of Serato
    def live_open(self) -> bool:
        p = self.live
        return p is not None and p.poll() is None

    def live_window(self, on: bool, focus: bool = True) -> dict:
        """Open or close Live's own window: always on top, docked over Serato's track list or where
        it was left. Only the window: Segue and the other parts are never started or stopped."""
        with self.live_lock:
            return self._live_window(on, focus)

    def _end_live(self) -> None:
        """Ends the window's own program, and nothing else: Segue doesn't notice."""
        p, self.live = self.live, None
        if p is not None and p.poll() is None:
            p.terminate()
            log("closed Live's window")

    def _live_window(self, on: bool, focus: bool = True) -> dict:
        self.live_note = ""
        if not on:
            self._end_live()
        elif not self.live_open():
            folder = self.folder("segue")
            # A patient look: a window that crashed is brought back only once, also on a busy computer
            if self.closing or self.over or not self.live_can or not folder or not port_open(self.ports["segue"], 2):
                return {"ok": False, "open": False, "message": "Live isn't ready yet. Try again in a moment."}
            try:
                self.live = spawn([*tool_python(), "-m", "ai_dj", "--window", "--port", str(self.ports["segue"]),
                                   *([] if focus else ["--from-serato"])], folder,
                                  {"SEGUE_NO_CONSOLE": "1", "DJSUITE_URL": self.url, "DJSUITE_RUN": self.run,
                                   "DJSUITE_APP_ID": edition.APP_ID, "DJSUITE_ICON": str(look("icon.ico")),
                                   "DJSUITE_WINDOW_DATA": str(APP_DIR / "live-window")})
                log("opened Live's window")
            except Exception as exc:
                log(f"open Live's window: {exc}")
                return {"ok": False, "open": False, "message": f"Couldn't open Live's window: {exc}"}
        return {"ok": True, "open": self.live_open(), "message": ""}

    def pops_out(self) -> bool:
        """The switch in Live's settings ("Pop out with Serato"), on unless turned off."""
        folder = self.folder("segue")
        try:
            return bool(json.loads((folder / "segue-settings.json").read_text(encoding="utf-8"))["follow_serato"])
        except (OSError, ValueError, KeyError, TypeError):
            return True

    def follow_serato(self) -> None:
        """Live's window opens with Serato and closes with it, like Segue did on its own. Once per
        Serato: closed by hand, it stays closed until Serato (or Max, with Pop out) opens it again."""
        names = self.programs()
        with self.live_lock:
            p = self.live
            if p is not None and p.poll() is not None:
                self.live = None
                if p.returncode:  # it crashed (closed by hand is 0): bring it back, a few times at most
                    now = time.time()
                    recent = [t for t in self.restarts.get("live window", []) if now - t < RESTART_WINDOW]
                    log(f"Live's window stopped (code {p.returncode})")
                    if len(recent) < RESTARTS:
                        self.restarts["live window"] = recent + [now]
                        self._live_window(True, focus=False)
                    else:
                        self.live_note = "Live's window keeps stopping. Live still works in this tab."
            if not names:  # Windows didn't say what runs: no reason to close anything
                return
            if serato_open(names):
                self.serato_gone = 0
                if not self.live_popped and self.live_can and port_open(self.ports["segue"]):
                    self.live_popped = True
                    if not mac.MAC and self.pops_out():  # on a Mac only with the Pop out button
                        self._live_window(True, focus=False)
                return
            self.serato_gone += 1
            if self.live_popped and self.serato_gone >= 2:  # twice: one odd look never closes it mid-set
                self.live_popped = False
                self._live_window(False)

    def check_crashes(self) -> list[str]:
        """Restart the tools that crashed. Returns the ones restarted (for tests)."""
        done = []
        for name in list(self.procs):
            p = self.procs.get(name)
            if p is not None and p.poll() is not None:
                with self.probe:
                    self._died(name)
        for name in list(self.crashed):
            self.crashed.discard(name)
            if self.closing:
                continue
            now = time.time()
            recent = [t for t in self.restarts.get(name, []) if now - t < RESTART_WINDOW]
            if len(recent) >= RESTARTS:
                self.note[name] = (f"{PARTS[name]} stopped {len(recent) + 1} times in a few minutes, so Setwing "
                                   f"stopped restarting it. Press Try again. {where_errors(name)}")
                self.gave_up.add(name)
                log(f"{name} crashed again: not restarting it")
                continue
            if port_open(self.ports[name]):
                continue  # something already took its port (it came back by itself, or another program)
            self.restarts[name] = recent + [now]
            self.starting.pop(name, None)
            r = self.start(name)
            n = len(recent) + 1
            self.note[name] = (f"{PARTS[name]} stopped unexpectedly and Setwing started it again"
                               + (f" ({n} times in the last few minutes)." if n > 1 else "."))
            log(f"restarted {name}: {r.get('state')}")
            done.append(name)
        return done

    def close_tools(self, wait: float = QUIT_WAIT, stop_if_held: bool = False) -> str:
        """Close Setwing's tools, as the window closes (Max picked that 2026-12-19) or for an
        update: each is asked to quit, and a helper of the suite that doesn't is ended after
        `wait` seconds. A copy another program runs (on a tool's port, not started here) is
        asked like any other. QueSet still writing cues, or waiting for Serato to close to write
        them, finishes first and closes by itself: returns what is held that way ("" if nothing).
        stop_if_held: QueSet is asked first, and if it's held nothing else is closed (an update)."""
        self.closing = True
        held = []
        for name in reversed(TOOLS):  # QueSet first
            port = self.ports[name]
            # the quick look first: on Windows a refused connection takes ~2 s, three times over in who()
            if not port_open(port) or who(port, timeout=1.5) != name:
                continue
            if ask_to_quit(name, port):
                held.append(name)
                self.procs.pop(name, None)  # it closes itself once its work is done
            if held and stop_if_held:
                break
        if held and stop_if_held:
            self.closing = False
            return ("QueSet is still writing cues (or waits for Serato to close to write them). "
                    "Setwing updates once it's done; try again then.")
        self.live_window(False)
        end = time.time() + wait
        for name, p in list(self.procs.items()):
            try:
                p.wait(max(0.1, end - time.time()))
            except subprocess.TimeoutExpired:
                log(f"{name} didn't close by itself: ending it")
                try:
                    p.kill()
                except OSError:
                    pass
            self.procs.pop(name, None)
        if held:
            self.closing = False
            return ("QueSet is still writing cues (or waits for Serato to close to write them). "
                    "It closes by itself when it's done; try again then.")
        return ""

    # -- actions
    def start(self, name: str) -> dict:
        """Start Segue, fxbox or QueSet's page if it isn't running. A running one is left exactly as it is."""
        with self.lock:
            if self.over:
                return self.tool(name)
            if port_open(self.ports[name]):  # anything at all on its port: never start a second copy
                return self.tool(name)
            if self._alive(name):  # the copy started before is still loading
                return self.tool(name)
            if time.time() - self.starting.get(name, 0) < 15:
                return self.tool(name)  # already on its way
            try:
                self._found.pop(name, None)  # look again: it may have been moved or installed
                if self.reporter:
                    self.reporter.part_starts(name)
                folder = self.folder(name)
                if name == "queset":
                    how = queset_page_cmd()
                    if not how:
                        self.note[name] = ("QueSet's page needs Setwing's queset folder. Open QueSet in its own "
                                           "window instead.")
                        return self.tool(name)
                    cmd, folder, kind = how
                    self.procs[name] = spawn(cmd, folder, console=kind == "setup")
                    self.kinds[name] = kind
                elif name == "segue":
                    if not folder:
                        self.note[name] = "Segue isn't installed in the usual place. Pick its folder."
                        return self.tool(name)
                    self.procs[name] = spawn([*tool_python(), "-m", "ai_dj", "--headless", "--port",
                                              str(self.ports[name])], folder, {"SEGUE_NO_CONSOLE": "1"})
                else:
                    if not folder:
                        self.note[name] = "fxbox's folder wasn't found. Pick it."
                        return self.tool(name)
                    bring_fxbox_settings(folder, self.settings)
                    self.procs[name] = spawn([*tool_python(), str(folder / "hub.py"), "--no-browser", "--port",
                                              str(self.ports[name])], folder)
                self.starting[name] = time.time()
                self.gave_up.discard(name)
                self.answered.discard(name)
                self.closing = False
                self.note.pop(name, None)
                log(f"started {name} from {folder}")
            except Exception as exc:
                self.note[name] = f"Couldn't start it: {exc}"
                log(f"start {name} failed: {exc}")
            return self.tool(name)

    def autostart(self) -> None:
        """One app: every part starts when Setwing opens (fxbox first: Serato needs its MIDI port)."""
        for name in TOOLS:
            try:
                self.start(name)  # start() leaves a tool that is already there alone
            except Exception as exc:
                log(f"autostart {name}: {exc}")

    def open_queset(self) -> dict:
        if FROZEN and (BUNDLE / "queset" / "main.py").is_file():
            # Setwing.exe opens QueSet's window itself, as one more part of Setwing
            if self.qwin is not None and self.qwin.poll() is None:
                focus_window("QueSet")
                return {"ok": True, "message": "QueSet's window is already open."}
            try:
                self.qwin = spawn([*tool_python(), "main.py"], BUNDLE / "queset")
                return {"ok": True, "message": "QueSet's window is opening."}
            except Exception as exc:
                return {"ok": False, "message": f"Couldn't open QueSet's window: {exc}"}
        q = self.queset_path(look=True)
        if not q and queset_source() and os.name == "nt":
            return self._open_queset_source()
        if not q:
            if self._queset_search and self._queset_search.is_alive():
                return {"ok": False, "message": "Still looking for QueSet.exe. Try again in a moment."}
            return {"ok": False, "message": "QueSet.exe wasn't found. Press Find QueSet and pick it."}
        # QueSet.exe may be running as the Cues tab's page, with no window: then open the window
        if "queset.exe" in self.programs() and focus_window("QueSet"):
            return {"ok": True, "message": "QueSet is already open."}
        try:
            spawn([str(q)], q.parent)
            self._names_at = 0
            log(f"opened QueSet: {q}")
            return {"ok": True, "message": "QueSet is opening in its own window."}
        except Exception as exc:
            return {"ok": False, "message": f"Couldn't open QueSet: {exc}"}

    def _open_queset_source(self) -> dict:
        """No QueSet.exe built yet: open Setwing's own QueSet from its Python code. Its launcher
        sets QueSet's parts up the first time, in a window of its own so Max sees it working."""
        if focus_window("QueSet"):
            return {"ok": True, "message": "QueSet is already open."}
        bat = queset_source()
        try:
            subprocess.Popen(["cmd", "/c", str(bat)], cwd=str(bat.parent), close_fds=True,
                             stdin=subprocess.DEVNULL, creationflags=0x10 | 0x200)  # own console, own group
            log(f"opened QueSet from {bat}")
            return {"ok": True, "message": "QueSet is opening in its own window (the first time it sets "
                                           "itself up, which takes a minute or two)."}
        except Exception as exc:
            return {"ok": False, "message": f"Couldn't open QueSet: {exc}"}

    def pick(self, what: str) -> dict:
        """Let Max point to QueSet.exe, or Segue's or fxbox's folder, with Windows' own dialog."""
        if what not in ("queset", "segue", "fxbox"):
            return {"ok": False, "message": "Unknown"}
        if not self._picking.acquire(blocking=False):
            return {"ok": False, "message": "A Find window is already open (it may be behind this one)."}
        try:
            path = ask_path(what)
        finally:
            self._picking.release()
        if not path:
            return {"ok": False, "message": ""}
        p = Path(path)
        if what == "queset":
            if p.name.lower() != "queset.exe" or not p.is_file():
                return {"ok": False, "message": "That isn't QueSet.exe."}
            key = "queset_exe"
            self._queset = p
        elif what == "segue":
            if not is_segue_dir(p) and is_segue_dir(p / "Segue"):
                p = p / "Segue"  # picked the folder Segue is in: that's fine too
            if not is_segue_dir(p):
                return {"ok": False, "message": "That folder doesn't have Segue in it (an ai_dj folder)."}
            key = "segue_dir"
        else:
            if not is_fxbox_dir(p) and is_fxbox_dir(p / "fxbox"):
                p = p / "fxbox"
            if not is_fxbox_dir(p):
                return {"ok": False, "message": "That folder doesn't have fxbox in it (hub.py)."}
            key = "fxbox_dir"
        self.settings[key] = str(p)
        self._found.pop(what, None)
        self.note.pop(what, None)
        try:
            save_settings(self.settings, self.settings_file)
        except OSError as exc:
            log(f"saving settings: {exc}")
            return {"ok": True, "message": f"Using {p} (couldn't save it for next time: {exc.strerror or exc})"}
        return {"ok": True, "message": f"Saved: {p}"}

    def set_autostart(self, on: bool) -> dict:
        self.settings["autostart"] = bool(on)
        try:
            save_settings(self.settings, self.settings_file)
        except OSError as exc:
            log(f"saving settings: {exc}")
            return {"ok": False, "message": "Couldn't save that setting."}
        return {"ok": True}


def ask_path(what: str) -> str:
    """Windows' file or folder dialog, on top of everything."""
    if mac.MAC:  # Tk outside the main thread takes the whole program down there
        return "" if what == "queset" else mac.pick_folder(f"Pick {NAMES[what]}'s folder")
    try:
        import tkinter as tk
        from tkinter import filedialog
    except ImportError:
        return ""
    result = []

    def run():
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        if what == "queset":
            result.append(filedialog.askopenfilename(parent=root, title="Find QueSet.exe",
                                                     filetypes=[("QueSet", "QueSet.exe"), ("Programs", "*.exe")]))
        else:
            name = "Segue" if what == "segue" else "fxbox"
            result.append(filedialog.askdirectory(parent=root, title=f"Pick {name}'s folder", mustexist=True))
        root.destroy()

    t = threading.Thread(target=run, daemon=True)  # Tk wants a thread of its own here
    t.start()
    t.join(600)
    return result[0] if result and isinstance(result[0], str) else ""


def focus_window(title_start: str) -> bool:
    """Bring a window whose title starts with this to the front. True if there was one."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        import ctypes.wintypes as wt

        user32 = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        def each(h, _):
            if user32.IsWindowVisible(h):
                buf = ctypes.create_unicode_buffer(256)
                user32.GetWindowTextW(h, buf, 256)
                if buf.value.startswith(title_start):
                    found.append(h)
                    return False
            return True

        user32.EnumWindows(each, 0)
        for h in found:
            user32.ShowWindow(h, 9)  # SW_RESTORE
            user32.SetForegroundWindow(h)
        return bool(found)
    except Exception as exc:
        log(f"focus {title_start}: {exc}")
        return False


# ------------------------------------------------------------------ the suite's own page

def look(file: str) -> Path:
    """This build's logo or icon: Dev's are a different color (logo-dev.png, icon-dev.ico)."""
    stem, ext = file.split(".")
    own = HERE / f"{stem}-{edition.EDITION}.{ext}"
    return own if own.is_file() else HERE / file


def shell_page() -> bytes:
    """shell.html, told which build it is: its name, its badge, and whether it has FX."""
    page = (HERE / "shell.html").read_text(encoding="utf-8")
    page = page.replace('<html lang="en">', f'<html lang="en" data-edition="{edition.EDITION}"'
                                            f' data-fx="{"on" if "fxbox" in TOOLS else "later"}">', 1)
    return page.replace("<title>Setwing</title>", f"<title>{APP_NAME}</title>", 1).encode("utf-8")


def make_handler(suite: Suite):
    page = shell_page()
    icon, logo = (f.read_bytes() if f.is_file() else b"" for f in (look("icon.ico"), look("logo.png")))

    class H(BaseHTTPRequestHandler):
        # Keep-alive: the window asks for the status every few seconds over one connection,
        # instead of a new connection (and a new thread) each time.
        protocol_version = "HTTP/1.1"
        timeout = 60  # an idle connection is let go after a minute

        def log_message(self, *a):
            pass

        def _send(self, code: int, body, ctype: str = "application/json") -> None:
            if isinstance(body, (dict, list)):
                body = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _safely(self, route) -> None:
            """Any surprise inside the suite becomes an answer the page can show, never a
            dropped connection (which the page would read as "the suite stopped")."""
            try:
                route()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                self.close_connection = True  # the window went away mid-answer
            except Exception as exc:
                log(f"{self.command} {self.path}: {type(exc).__name__}: {exc}")
                if suite.reporter:
                    suite.reporter.suite_error(exc)
                self.close_connection = True
                try:
                    self._send(500, {"ok": False, "error": "internal",
                                     "message": f"Something went wrong in the suite: {exc}"})
                except OSError:
                    pass

        def _local(self) -> bool:
            """Only this computer's own pages (a web page pointing its name at 127.0.0.1 can't)."""
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            return host in ("127.0.0.1", "localhost", "::1")

        def do_GET(self):
            self._safely(self._get)

        def do_POST(self):
            self._safely(self._post)

        def _get(self):
            if not self._local():
                return self._send(403, {"error": "forbidden"})
            p = urlparse(self.path).path
            if p == "/":
                return self._send(200, page, "text/html; charset=utf-8")
            if p == "/icon.ico":
                return self._send(200, icon, "image/x-icon")
            if p == "/logo.png":
                return self._send(200, logo, "image/png")
            if p == "/api/whoami":
                return self._send(200, {"app": "djsuite", "version": VERSION, "edition": edition.EDITION,
                                        "run": suite.run})
            if p == "/api/status":
                suite.last_ping = time.time()
                suite.pings += 1
                return self._send(200, suite.status(look_for_queset="cues=1" in (urlparse(self.path).query or "")))
            return self._send(404, {"error": "not found"})

        def _post(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if not 0 <= n <= 10_000:  # read nothing we can't account for: the connection closes
                self.close_connection = True
                return self._send(400, {"error": "bad length"})
            raw = self.rfile.read(n)  # always read it, so a kept-alive connection stays in step
            # JSON only: a plain web form from some site can't send that to us
            if not self._local() or (
                    self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
                return self._send(403, {"error": "forbidden"})
            try:
                body = json.loads(raw or b"{}")
            except ValueError:
                return self._send(400, {"error": "bad json"})
            if not isinstance(body, dict):
                return self._send(400, {"error": "bad json"})
            p = urlparse(self.path).path
            tool = body.get("tool")
            if p == "/api/start" and tool in TOOLS:
                # The page starts a stopped part by itself (auto), but never one the watcher is about
                # to restart or gave up on: that would get round its limit of restarts in a row. Nor
                # while an update closes the parts: the setup stops if it finds one running
                if body.get("auto") and (suite.closing or tool in suite.crashed or tool in suite.gave_up):
                    return self._send(200, suite.tool(tool))
                return self._send(200, suite.start(tool))
            if p == "/api/live-window" and isinstance(body.get("open"), bool):
                return self._send(200, suite.live_window(body["open"]))
            if p == "/api/queset/open":
                return self._send(200, suite.open_queset())
            if p == "/api/pick" and tool in TOOLS:
                return self._send(200, suite.pick(tool))
            if p == "/api/autostart":
                return self._send(200, suite.set_autostart(bool(body.get("on"))))
            if p == "/api/crash-reports" and suite.reporter and isinstance(body.get("on"), bool):
                return self._send(200, suite.reporter.choose(body["on"]))
            if p in ("/api/update/check", "/api/update/download", "/api/update/install"):
                return self._send(200, suite.update_action(p.rsplit("/", 1)[1]))
            return self._send(404, {"error": "not found"})

    return H


# ------------------------------------------------------------------ the window

def open_window(url: str) -> None:
    """The suite in its own app window (Edge's app mode, then Chrome's, then a browser tab)."""
    pf = [os.environ.get(v, "") for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    exes = [os.path.join(b, r"Microsoft\Edge\Application\msedge.exe") for b in pf if b] + \
           [os.path.join(b, r"Google\Chrome\Application\chrome.exe") for b in pf if b]
    for exe in exes:
        if os.path.isfile(exe):
            try:
                # Edge's own profile: an Edge that's already running opens the window in its
                # existing processes, instead of a second browser in memory
                subprocess.Popen([exe, f"--app={url}", "--window-size=1280,860"], close_fds=True)
                log(f"window opened with {os.path.basename(exe)}")
                return
            except Exception as exc:
                log(f"couldn't open {exe}: {exc}")
    webbrowser.open(url)


WEBVIEW2 = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"  # Microsoft's id for the WebView2 runtime


def has_webview2() -> bool:
    """Is Windows' WebView2 (the Edge engine apps use for their windows) installed? Windows 10
    and 11 have it. Without it pywebview would quietly fall back to Internet Explorer's engine."""
    if os.name != "nt":
        return False
    import winreg
    keys = [(winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{WEBVIEW2}"),
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW2}"),
            (winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\EdgeUpdate\Clients\{WEBVIEW2}")]
    for root, key in keys:
        try:
            with winreg.OpenKey(root, key) as k:
                v, _ = winreg.QueryValueEx(k, "pv")
                if v and v != "0.0.0.0":
                    return True
        except OSError:
            pass
    return False


def native_window_ok() -> bool:
    """Can Setwing open its own window (pywebview on WebView2)? Else Edge's app mode."""
    if os.environ.get("DJSUITE_EDGE_WINDOW"):
        return False
    try:
        import webview  # noqa: F401  (in Setwing.exe; optional in a git checkout)
    except Exception:
        return False
    return os.name != "nt" or has_webview2()


def ask_yes_no(text: str, title: str = APP_NAME) -> bool:
    """The system's own Yes/No box, on top. Yes is the default button. On Linux: yes."""
    if mac.MAC:
        return mac.ask_yes_no(title, text)
    if os.name != "nt":
        return True
    import ctypes
    # MB_YESNO | MB_ICONWARNING | MB_SETFOREGROUND | MB_TOPMOST; IDYES = 6
    return ctypes.windll.user32.MessageBoxW(None, text, title, 0x4 | 0x30 | 0x10000 | 0x40000) == 6


def set_app_id() -> None:
    """One taskbar button with Setwing's logo, the same id the setup's shortcuts carry."""
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(edition.APP_ID)
        except Exception:
            pass


def tools_up(suite: Suite) -> list[str]:
    return [NAMES[n] for n in TOOLS if port_open(suite.ports[n])]


def close_question(suite: Suite) -> str:
    """What to ask before the window closes, or "" to just close. Only while Serato is open and
    a tool runs: closing fxbox then cuts Serato's MIDI mid-set (Max's pick, 2026-12-19)."""
    if suite.quit.is_set():  # closing for an update: nothing runs
        return ""
    up = tools_up(suite)
    if not up or not serato_open(running_programs()):
        return ""
    names = up[0] if len(up) == 1 else f"{', '.join(up[:-1])} and {up[-1]}"
    return (f"Serato is open. Close {APP_NAME} anyway?\n\n{names} close with it"
            + (", and Serato loses fxbox's pads and effects until Setwing runs again." if "fxbox" in up else "."))


def run_native_window(url: str, suite: Suite, wind_up=None) -> None:
    """Setwing's own window (pywebview on WebView2), until it's closed. Blocks.
    wind_up: what to do when a Mac quits the whole program from here (Cmd+Q, logging off)."""
    import webview
    win = webview.create_window(APP_NAME, url, width=1280, height=860, min_size=(900, 600),
                                background_color="#0B0B0E", text_select=True)

    def on_closing():
        q = close_question(suite)
        return ask_yes_no(q) if q else True  # False keeps the window open

    win.events.closing += on_closing
    if mac.MAC and wind_up:
        mac.when_quitting(wind_up)

    def close_for_update():
        suite.quit.wait()
        try:
            win.destroy()
        except Exception as exc:
            log(f"closing the window: {exc}")

    threading.Thread(target=close_for_update, daemon=True).start()
    APP_DIR.mkdir(parents=True, exist_ok=True)
    # Not private: Segue's and fxbox's pages keep small things (the last tab, say) between starts
    # Windows takes the window's icon from Setwing.exe itself (the logo); other systems need a file
    webview.start(gui="edgechromium" if os.name == "nt" else None, private_mode=False,
                  storage_path=str(APP_DIR / "window"), icon=None if os.name == "nt" else str(look("logo.png")))


class _Server(ThreadingHTTPServer):
    # On Windows, Python's address reuse lets two programs listen on one port; never share it.
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # Not HTTPServer's own: it looks this computer's name up first, which can take half a minute on a Mac
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def window_gone(suite: Suite, now: float, last_tick: float) -> bool:
    """Has the window stopped asking? A long gap since the last look means the computer slept
    (lid closed) or the clock jumped: the window hasn't had a chance to ask yet, so that silence
    isn't taken for a closed window."""
    if now - last_tick > 20:
        suite.last_ping = now
    return now - suite.last_ping > NO_PING_QUIT


def _cant_start(msg: str) -> int:
    """Say why the suite didn't open. With pythonw there's no console, so a box on screen."""
    log(msg)
    if mac.PACKED and not os.environ.get("DJSUITE_NO_POPUP"):
        mac.tell(APP_NAME, msg)
    if os.name == "nt" and not os.environ.get("DJSUITE_NO_POPUP"):
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, msg, APP_NAME, 0x30 | 0x40000)  # warning, on top
        except Exception:
            pass
    return 1


# ------------------------------------------------------------------ next to the other build

def other_open(other: str) -> str:
    """Dev and Beta use the same ports, so only one runs at a time. The one that is open may be
    playing: it's never stopped to make room."""
    name = edition.NAMES.get(other, edition.OLD_NAME)
    return (f"{name} is open. Close it first, then open {APP_NAME}. If you don't see its window, restart your "
            "computer. Nothing was stopped.")


def parts_of_other() -> str:
    """The other build's window is gone, but a part of it still runs (it crashed, or it's writing
    cues). Say so, instead of showing that part in this window and closing it later."""
    for port in (FXBOX_PORT, SEGUE_PORT, QUESET_PORT):
        other = edition_on(port) if port_open(port) else None
        if other and other != edition.EDITION:
            name = edition.NAMES[other]
            return (f"{name} is still finishing something. Try again in a minute. If this stays, open {name}, "
                    f"close it, then open {APP_NAME}. Nothing was stopped.")
    return ""


# What Segue and fxbox keep in their own folders (their .gitignore files list it too)
KEPT = {"segue": ("sets", "recaps", "phone.json", "segue-settings.json", "segue-window.json",
                  "segue-controller.json", "seen-version.txt"),
        "fxbox": ("settings.json", "samples")}


def old_install() -> Path | None:
    """The folder of the DJ Suite from before Dev and Beta (0.5.4 or older), if it's there."""
    cands = []
    if os.name == "nt":
        import winreg
        key = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{429744D8-C326-494D-B1E2-36684F5FB448}_is1"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                cands.append(Path(winreg.QueryValueEx(k, "InstallLocation")[0]))
        except OSError:
            pass
    if os.environ.get("LOCALAPPDATA"):
        cands.append(Path(os.environ["LOCALAPPDATA"]) / "Programs" / edition.OLD_NAME)
    return next((c for c in cands if (c / "segue").is_dir() or (c / "fxbox").is_dir()), None)


def copy_missing(src: Path, dst: Path, skip: tuple[str, ...] = ()) -> int:
    """Copy a file or folder, never over something that's there, and never half a file.
    Returns how many files couldn't be copied."""
    if src.is_dir():
        try:
            return sum(copy_missing(f, dst / f.name, skip) for f in src.iterdir() if f.name not in skip)
        except OSError as exc:
            log(f"couldn't read {src}: {exc}")
            return 1
    if not src.is_file() or dst.exists():
        return 0
    tmp = dst.with_name(dst.name + ".copying")
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
        return 0
    except OSError as exc:
        log(f"couldn't copy {src}: {exc}")
        try:
            tmp.unlink()
        except OSError:
            pass
        return 1


def close_older() -> str:
    """Parts of the older app can still run without its window (it crashed, say), where nobody sees
    them, and their settings can't be copied meanwhile. With a yes, and only while Serato is closed,
    they're asked to close, like closing that window does. Returns why it can't open yet, or ""."""
    ports = {"fxbox": FXBOX_PORT, "segue": SEGUE_PORT, "queset": QUESET_PORT}
    # Another program on one of those ports is no reason to wait: its tab says so later
    up = {n: ports[n] for n in TOOLS if port_open(ports[n]) and who(ports[n], timeout=3) in (n, None)}
    if not up:
        return ""
    parts = " and ".join(PARTS[n] for n in up)
    log(f"still running from before: {', '.join(up)}")
    if serato_open(running_programs()):
        return (f"{parts} of the older {edition.OLD_NAME} still run in the background, and Serato is open. "
                f"Close Serato, then open {APP_NAME} again. Nothing was stopped.")
    if os.environ.get("DJSUITE_NO_POPUP") or not ask_yes_no(
            f"{parts} of the older {edition.OLD_NAME} still run in the background. Close them and open {APP_NAME}?"):
        return f"The older {edition.OLD_NAME} is still running. Close it, then open {APP_NAME}. Nothing was stopped."
    held = [n for n, port in up.items() if ask_to_quit(n, port)]
    end = time.time() + CLOSE_OLDER_WAIT
    while time.time() < end and any(port_open(p) for p in up.values()):
        time.sleep(0.3)
    if not any(port_open(p) for p in up.values()):
        return ""
    if held:
        return f"The older {edition.OLD_NAME} is still writing cues. Open {APP_NAME} again in a few minutes."
    return f"The older {edition.OLD_NAME} didn't close. Restart your computer, then open {APP_NAME}."


def first_start() -> str:
    """The first time this build opens, it takes over the settings, sets, recaps and cue history of
    the DJ Suite used before. Copied: that one stays exactly as it was, and still works.
    Returns why it can't open yet, or ""."""
    if not FROZEN or (APP_DIR / MOVED_IN).exists():
        return ""
    data, queset, app = edition.roaming() / edition.OLD_NAME, edition.roaming() / "QueSet", old_install()
    failed = 0
    if data.is_dir() or queset.is_dir() or app:
        busy = close_older()
        if busy:
            return busy
        failed += copy_missing(data / "settings.json", APP_DIR / "settings.json")
        # What the pages remember (the last tab, columns...), without the browser engine's caches
        failed += copy_missing(data / "window", APP_DIR / "window",
                               ("Cache", "Code Cache", "GPUCache", "GrShaderCache", "ShaderCache",
                                "DawnCache", "DawnGraphiteCache", "DawnWebGPUCache", "Crashpad", "lockfile"))
        failed += copy_missing(queset, APP_DIR / "QueSet", ("cache", "github_token.txt"))
        for name in TOOLS:
            for kept in KEPT.get(name, ()) if app else ():
                failed += copy_missing(app / name / kept, HERE / name / kept, ("before update",))
        # Analyzed tracks can be a lot of files, and only save time: they follow in the background
        threading.Thread(target=copy_missing, args=(queset / "cache", APP_DIR / "QueSet" / "cache"),
                         daemon=True, name="copy-cache").start()
        log(f"copied the older DJ Suite's settings from {data}, {queset} and {app} ({failed} files failed)")
    if not failed:  # otherwise the next start tries the missing files again
        try:
            save_settings({"from": str(app or "")}, APP_DIR / MOVED_IN)
        except OSError as exc:
            log(f"saving {MOVED_IN}: {exc}")
    return ""


def show_existing(url: str) -> None:
    """Setwing is already open: bring its window to the front (or open one, if it has none)."""
    if not focus_window(APP_NAME):
        open_window(url)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Setwing: Segue, fxbox and QueSet in one app")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--no-window", action="store_true", help="just run the server")
    ap.add_argument("--no-autostart", action="store_true", help="don't start Segue or fxbox")
    # Opened again by the update's setup: an old window may still be up, and reconnects by itself
    ap.add_argument("--after-update", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    url = f"http://127.0.0.1:{a.port}/"

    w = who(a.port, timeout=3)
    if w == "djsuite":  # already running: just show it, unless it's the other build
        other = edition_on(a.port)
        if other is not None and other != edition.EDITION:
            return _cant_start(other_open(other))
        if not a.no_window:
            show_existing(url)
        return 0
    if w is not None:
        return _cant_start(f"Another program is using port {a.port}, so {APP_NAME} can't open. "
                           "Nothing that is running was touched.")
    busy = parts_of_other() or first_start()
    if busy:
        return _cant_start(busy)
    if mac.PACKED and not (BUNDLE.is_dir() and any(port_open(p) for p in (FXBOX_PORT, SEGUE_PORT, QUESET_PORT))):
        # (a part still running from before keeps the code it has: the next start brings the new one)
        try:
            n = mac.bring_parts(HERE / "parts", BUNDLE)
            log(f"brought the parts to {BUNDLE} ({n} files)") if n else None
        except OSError as exc:
            return _cant_start(f"{APP_NAME} couldn't copy its files to {BUNDLE} ({exc.strerror or exc}). "
                               "Is the disk full?")

    if os.environ.get("DJSUITE_TRACE", "").isdigit():
        # Tests: every thread's stack into trace.log every N seconds, to see where a hang is
        import faulthandler
        APP_DIR.mkdir(parents=True, exist_ok=True)
        faulthandler.dump_traceback_later(int(os.environ["DJSUITE_TRACE"]), repeat=True,
                                          file=open(APP_DIR / "trace.log", "w", buffering=1))
    set_app_id()
    suite = Suite()
    suite.url = f"http://127.0.0.1:{a.port}"
    upd = suite.updater = suite_update.Updater(HERE, VERSION, APP_DIR, suite.busy_reason, log=log,
                                                 mac_app=mac.app_folder())
    if upd.state == "ready" and not a.after_update:
        # Max pressed Update earlier and the tools were running then. Now nothing is: install it
        # before anything starts. If something is running, the suite just opens as usual.
        r = upd.install(pythonw())
        if r.get("ok"):
            return 0
        log(f"update waits: {r.get('message')}")
    rep = suite.reporter = crash_reports.Reporter(
        BUNDLE, VERSION, BUILD, APP_DIR, suite.settings, lambda d: save_settings(d, suite.settings_file),
        lambda: serato_open(suite.programs()), log=log)
    try:
        srv = _Server(("127.0.0.1", a.port), make_handler(suite))
    except OSError as exc:
        if who(a.port, timeout=3) == "djsuite":  # opened twice at the same moment: show the other one
            other = edition_on(a.port)
            if other is not None and other != edition.EDITION:
                return _cant_start(other_open(other))
            if not a.no_window:
                show_existing(url)
            return 0
        return _cant_start(f"{APP_NAME} couldn't open port {a.port} ({exc}). Nothing that is running was touched.")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"{APP_NAME} {VERSION} at {url}" + (" (Setwing.exe)" if FROZEN else ""))
    if not a.no_autostart:
        threading.Thread(target=suite.autostart, daemon=True).start()
    checking = threading.Event()
    report_errors(rep)
    reports = threading.Thread(target=rep.run_forever, args=(checking,), daemon=True, name="crash-reports")
    reports.start()
    threading.Thread(target=upd.run_forever, args=(checking,), daemon=True, name="update-check").start()
    threading.Thread(target=suite.watch, args=(checking,), daemon=True, name="watch-tools").start()

    def wind_up() -> None:
        checking.set()
        if suite.quit.is_set():
            log("closing the suite for its update (no tool is running)")
        elif not a.no_window:
            # One app: the tools close with the window (the window asked first if Serato was open)
            with suite.lock:  # a part that is starting right now is started first, and closed too
                suite.over = True
            suite.close_tools()
        srv.shutdown()
        reports.join(3)  # a crash noted just now is written down first (sending waits for the next time)

    native = not a.no_window and native_window_ok()
    try:
        if native:
            run_native_window(url, suite, wind_up)  # until the window closes
            log("window closed")
        else:
            browser_window_loop(suite, url, a)
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        # The window couldn't open (WebView2 broken, say): fall back to Edge's app mode
        log(f"Setwing's window failed ({type(exc).__name__}: {exc}): using Edge's app mode")
        rep.suite_error(exc)
        try:
            browser_window_loop(suite, url, a)
        except KeyboardInterrupt:
            pass
    wind_up()
    return 0


def report_errors(rep: crash_reports.Reporter) -> None:
    """An error nothing caught, on any thread: into Setwing's log, and noted for a crash report."""
    def note(kind, exc, *_):
        if exc is not None and not issubclass(kind, (KeyboardInterrupt, SystemExit)):
            log(f"uncaught {kind.__name__}: {exc}")
            rep.suite_error(exc)

    threading.excepthook = lambda a: note(a.exc_type, a.exc_value)


def browser_window_loop(suite: Suite, url: str, a: argparse.Namespace) -> None:
    """The window is Edge's (or Chrome's) app mode, which the suite can't watch directly: it
    counts as closed once it stops asking for the status."""
    # After an update, the window from before usually reconnects by itself: open a new one only
    # if it doesn't show up.
    window_due = time.time() + 8 if a.after_update else 0.0
    if not a.no_window and not a.after_update:
        open_window(url)
    suite.last_ping = time.time() + 30  # give the window time to open
    tick = time.time()
    while not suite.quit.wait(2):
        now = time.time()
        if window_due and now > window_due:
            window_due = 0.0
            if not suite.pings and not a.no_window:
                open_window(url)
                suite.last_ping = time.time() + 30
        gone = window_gone(suite, now, tick)
        tick = now
        if not a.no_window and gone:
            if serato_open(running_programs()):
                # This window can't ask before closing: mid-set, keep the tools running
                log("window closed while Serato is open: the tools keep running")
                suite.closing = True
                suite.procs.clear()
                a.no_window = True  # so main() doesn't close them
            else:
                log("window closed: closing the tools with it")
            return


if __name__ == "__main__":
    if sys.stdout is None:  # pythonw: nowhere to print
        sys.stdout = sys.stderr = open(os.devnull, "w")
    sys.exit(main())
