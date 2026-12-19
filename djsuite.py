"""DJ Suite: Segue, fxbox and QueSet in one window.

One window with four tabs:

  Live, Sets  Segue (live mix suggestions, and sets from the set builder)
  FX          fxbox (Serato's effects and stems from the LPD8)
  Cues        QueSet (phrase hotcues), which opens in its own window from here

Live safety: each tool keeps running as its own program. The suite only
shows them, starts one that isn't running, and never stops one. Closing the
suite, or the suite crashing, leaves fxbox and Segue running; fxbox crashing
leaves Segue running, and the other way round.

Run it with `pythonw djsuite.py` (no console) or `python djsuite.py`. It uses
only Python's standard library and opens in Edge's (or Chrome's) app mode,
like fxbox does.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

VERSION = "0.1.1"
HERE = Path(__file__).resolve().parent
PORT = 8770  # the suite's own page
SEGUE_PORT = 8766  # Segue 1.6+ (Segue up to 1.5 used 8765, the same as fxbox)
FXBOX_PORT = 8765
APP_DIR = Path(os.environ.get("APPDATA") or Path.home() / ".config") / "DJ Suite"
SETTINGS = APP_DIR / "settings.json"
LOG = APP_DIR / "djsuite.log"
# Seconds without the window before the suite's own server stops. Edge and Chrome slow a
# minimised window's timers down to about once a minute after five minutes, so this has to be
# well above a minute, or a minimised suite would stop itself mid-gig.
NO_PING_QUIT = 180.0
RECHECK_OTHER = 15.0  # seconds before asking again who an unknown program on a tool's port is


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


def find_segue(settings: dict) -> Path | None:
    cands = [settings.get("segue_dir")]
    if os.environ.get("LOCALAPPDATA"):
        cands.append(Path(os.environ["LOCALAPPDATA"]) / "Segue")
    for c in cands:
        if c and is_segue_dir(Path(c)):
            return Path(c)
    return None


def find_fxbox(settings: dict) -> Path | None:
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
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read(300_000) or b"{}")

    try:
        d = get("/api/whoami")
        app = d.get("app") if isinstance(d, dict) else None
        return app if app in ("segue", "fxbox", "djsuite") else "other"
    except (urllib.error.HTTPError, ValueError):
        pass  # no /api/whoami, or not JSON: try the older pages
    except OSError:
        return None  # nothing there, or it didn't answer in time
    try:
        d = get("/api/status")
        if isinstance(d, dict) and ("running" in d or "starting" in d):
            return "fxbox"
    except (OSError, ValueError):
        pass
    try:
        d = get("/api/state?mode=live")
        if isinstance(d, dict) and "suggestions" in d:
            return "segue"
    except (OSError, ValueError):
        pass
    return "other"


def port_open(port: int, timeout: float = 0.25) -> bool:
    """Is anything listening? Much cheaper than asking who it is."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def running_programs() -> set[str]:
    """Lower-case names of the running .exe files (Windows; empty elsewhere)."""
    if os.name != "nt":
        return set()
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
    return any(n.startswith("serato dj") and n.endswith(".exe") for n in names)


# ------------------------------------------------------------------ starting a tool

def pythonw() -> str:
    """The console-less Python next to this one, so nothing flashes up."""
    p = Path(sys.executable)
    w = p.with_name("pythonw.exe")
    return str(w) if os.name == "nt" and w.is_file() else sys.executable


def spawn(cmd: list[str], cwd: Path, env: dict | None = None) -> subprocess.Popen:
    """Start a program that lives on by itself: closing the suite never takes it down."""
    kw: dict = dict(cwd=str(cwd), close_fds=True, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    env={**os.environ, **(env or {})})
    if os.name == "nt":
        kw["creationflags"] = 0x8 | 0x200 | 0x08000000  # detached, own group, no window
    else:
        kw["start_new_session"] = True
    return subprocess.Popen(cmd, **kw)


class Suite:
    """What the window shows, and the few things it can do. Never stops a tool."""

    def __init__(self, settings_file: Path | None = None, segue_port: int = SEGUE_PORT,
                 fxbox_port: int = FXBOX_PORT):
        self.settings_file = settings_file or SETTINGS
        self.settings = load_settings(self.settings_file)
        self.ports = {"segue": segue_port, "fxbox": fxbox_port}
        self.lock = threading.Lock()
        self.starting: dict[str, float] = {}  # tool -> when the suite started it
        self.note: dict[str, str] = {}
        self.last_ping = time.time()
        self._queset: Path | None = None
        self._queset_looked = 0.0
        self._names: set[str] = set()
        self._names_at = 0.0
        self.known: dict[int, str] = {}  # port -> who answered there last time
        self.known_at: dict[int, float] = {}
        self.procs: dict[str, subprocess.Popen] = {}  # tools the suite started, to spot an early crash

    # -- state
    def programs(self) -> set[str]:
        if time.time() - self._names_at > 1.5:
            self._names, self._names_at = running_programs(), time.time()
        return self._names

    def queset_path(self, look: bool = False) -> Path | None:
        # Searching folders costs disk time: once at the start, then only when asked (Cues tab),
        # at most every 10 minutes while it isn't found.
        if self._queset and self._queset.is_file():
            return self._queset
        if self._queset_looked == 0 or (look and time.time() - self._queset_looked > 600):
            self._queset_looked = time.time()
            self._queset = find_queset(self.settings)
        return self._queset

    def who(self, port: int) -> str | None:
        """Who's on a port, asking only when something changed: a quick "is anything there"
        check every time, and the full question only for a newcomer. (Old Segue copies answer
        it with a whole suggestions list, which is work for Segue.)"""
        if not port_open(port):
            self.known.pop(port, None)
            return None
        k = self.known.get(port)
        # Ask again about a stranger now and then: fxbox or Segue may have taken the port over
        # between two looks (a quick restart), and "blocked" would otherwise stay forever.
        if k is None or (k == "other" and time.time() - self.known_at.get(port, 0) > RECHECK_OTHER):
            w = who(port)
            if w is None:
                # Something is listening but didn't answer in time (busy, or still starting up).
                # Never call that "nothing there": the page would reload and Start would launch a
                # second copy mid-gig.
                return k or "busy"
            self.known[port], self.known_at[port] = w, time.time()
        return self.known[port]

    def tool(self, name: str) -> dict:
        port = self.ports[name]
        w = self.who(port)
        folder = ""
        if w == name:
            self.starting.pop(name, None)
            self.procs.pop(name, None)
            state = "running"
        elif w == "busy":
            state = "starting"  # something is on its port and hasn't answered yet
        elif w is not None:
            state = "blocked"  # another program sits on its port
        elif time.time() - self.starting.get(name, 0) < 45 and not self._died(name):
            state = "starting"
        else:
            self.starting.pop(name, None)
            found = find_segue(self.settings) if name == "segue" else find_fxbox(self.settings)
            folder = str(found) if found else ""
            state = "stopped" if found else "missing"
        return {"state": state, "port": port, "folder": folder,
                "url": f"http://127.0.0.1:{port}/?embed=1", "note": self.note.get(name, ""),
                "blocked_by": w if state == "blocked" else ""}

    def _died(self, name: str) -> bool:
        """A tool the suite started that closed again before it answered: say so, with where to look."""
        p = self.procs.get(name)
        if p is None or p.poll() is None:
            return False
        self.procs.pop(name, None)
        self.note[name] = ("Segue closed right after starting. Its log, segue.log, is in Segue's folder."
                           if name == "segue" else
                           "fxbox closed right after starting. Double-click \"fxbox hub (show errors).bat\" "
                           "in fxbox's folder to see why.")
        log(f"{name} exited right after starting (code {p.returncode})")
        return True

    def status(self, look_for_queset: bool = False) -> dict:
        names = self.programs()
        q = self.queset_path(look_for_queset)
        return {
            "app": "djsuite", "version": VERSION,
            "segue": self.tool("segue"),
            "fxbox": self.tool("fxbox"),
            "queset": {"path": str(q) if q else "", "running": "queset.exe" in names},
            "serato": serato_open(names),
            "autostart": self.settings.get("autostart", True),
        }

    # -- actions
    def start(self, name: str) -> dict:
        """Start Segue or fxbox if it isn't running. A running one is left exactly as it is."""
        with self.lock:
            if port_open(self.ports[name]):  # anything at all on its port: never start a second copy
                return self.tool(name)
            if time.time() - self.starting.get(name, 0) < 15:
                return self.tool(name)  # already on its way
            try:
                if name == "segue":
                    folder = find_segue(self.settings)
                    if not folder:
                        self.note[name] = "Segue isn't installed in the usual place. Pick its folder."
                        return self.tool(name)
                    self.procs[name] = spawn([pythonw(), "-m", "ai_dj", "--headless", "--port", str(self.ports[name])],
                                             folder, {"SEGUE_NO_CONSOLE": "1"})
                else:
                    folder = find_fxbox(self.settings)
                    if not folder:
                        self.note[name] = "fxbox's folder wasn't found. Pick it."
                        return self.tool(name)
                    self.procs[name] = spawn([pythonw(), str(folder / "hub.py"), "--no-browser", "--port",
                                              str(self.ports[name])], folder)
                self.starting[name] = time.time()
                self.note.pop(name, None)
                log(f"started {name} from {folder}")
            except Exception as exc:
                self.note[name] = f"Couldn't start it: {exc}"
                log(f"start {name} failed: {exc}")
            return self.tool(name)

    def autostart(self) -> None:
        if not self.settings.get("autostart", True):
            return
        for name in ("fxbox", "segue"):
            self.start(name)  # start() leaves a tool that is already there alone

    def open_queset(self) -> dict:
        q = self.queset_path(look=True)
        if not q:
            return {"ok": False, "message": "QueSet.exe wasn't found. Press Find QueSet and pick it."}
        if "queset.exe" in self.programs():
            focus_window("QueSet")
            return {"ok": True, "message": "QueSet is already open."}
        try:
            spawn([str(q)], q.parent)
            self._names_at = 0
            log(f"opened QueSet: {q}")
            return {"ok": True, "message": "QueSet is opening in its own window."}
        except Exception as exc:
            return {"ok": False, "message": f"Couldn't open QueSet: {exc}"}

    def pick(self, what: str) -> dict:
        """Let Max point to QueSet.exe, or Segue's or fxbox's folder, with Windows' own dialog."""
        path = ask_path(what)
        if not path:
            return {"ok": False, "message": ""}
        p = Path(path)
        if what == "queset":
            if p.name.lower() != "queset.exe":
                return {"ok": False, "message": "That isn't QueSet.exe."}
            self.settings["queset_exe"] = str(p)
            self._queset = p
        elif what == "segue":
            if not is_segue_dir(p):
                return {"ok": False, "message": "That folder doesn't have Segue in it (an ai_dj folder)."}
            self.settings["segue_dir"] = str(p)
        elif what == "fxbox":
            if not is_fxbox_dir(p):
                return {"ok": False, "message": "That folder doesn't have fxbox in it (hub.py)."}
            self.settings["fxbox_dir"] = str(p)
        else:
            return {"ok": False, "message": "Unknown"}
        self.note.pop(what, None)
        save_settings(self.settings, self.settings_file)
        return {"ok": True, "message": f"Saved: {p}"}

    def set_autostart(self, on: bool) -> None:
        self.settings["autostart"] = bool(on)
        save_settings(self.settings, self.settings_file)


def ask_path(what: str) -> str:
    """Windows' file or folder dialog, on top of everything."""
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


def focus_window(title_start: str) -> None:
    if os.name != "nt":
        return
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
    except Exception as exc:
        log(f"focus {title_start}: {exc}")


# ------------------------------------------------------------------ the suite's own page

def make_handler(suite: Suite):
    page = (HERE / "shell.html").read_bytes()
    icon = (HERE / "icon.ico").read_bytes() if (HERE / "icon.ico").is_file() else b""

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code: int, body, ctype: str = "application/json") -> None:
            if isinstance(body, (dict, list)):
                body = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _local(self) -> bool:
            """Only this computer's own pages (a web page pointing its name at 127.0.0.1 can't)."""
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            return host in ("127.0.0.1", "localhost", "::1")

        def do_GET(self):
            if not self._local():
                return self._send(403, {"error": "forbidden"})
            p = urlparse(self.path).path
            if p == "/":
                return self._send(200, page, "text/html; charset=utf-8")
            if p == "/icon.ico":
                return self._send(200, icon, "image/x-icon")
            if p == "/api/whoami":
                return self._send(200, {"app": "djsuite", "version": VERSION})
            if p == "/api/status":
                suite.last_ping = time.time()
                return self._send(200, suite.status(look_for_queset="cues=1" in (urlparse(self.path).query or "")))
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            # JSON only: a plain web form from some site can't send that to us
            if not self._local() or "application/json" not in (self.headers.get("Content-Type") or ""):
                return self._send(403, {"error": "forbidden"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(min(n, 10_000)) or b"{}")
            except ValueError:
                return self._send(400, {"error": "bad json"})
            if not isinstance(body, dict):
                return self._send(400, {"error": "bad json"})
            p = urlparse(self.path).path
            tool = body.get("tool")
            if p == "/api/start" and tool in ("segue", "fxbox"):
                return self._send(200, suite.start(tool))
            if p == "/api/queset/open":
                return self._send(200, suite.open_queset())
            if p == "/api/pick" and tool in ("queset", "segue", "fxbox"):
                return self._send(200, suite.pick(tool))
            if p == "/api/autostart":
                suite.set_autostart(bool(body.get("on")))
                return self._send(200, {"ok": True})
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


class _Server(ThreadingHTTPServer):
    # On Windows, Python's address reuse lets two programs listen on one port; never share it.
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="DJ Suite: Segue, fxbox and QueSet in one window")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--no-window", action="store_true", help="just run the server")
    ap.add_argument("--no-autostart", action="store_true", help="don't start Segue or fxbox")
    a = ap.parse_args(argv)
    url = f"http://127.0.0.1:{a.port}/"

    w = who(a.port)
    if w == "djsuite":  # already running: just show it
        if not a.no_window:
            open_window(url)
        return 0
    if w is not None:
        log(f"port {a.port} is in use by another program")
        return 1

    suite = Suite()
    srv = _Server(("127.0.0.1", a.port), make_handler(suite))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"DJ Suite {VERSION} at {url}")
    if not a.no_autostart:
        threading.Thread(target=suite.autostart, daemon=True).start()
    if not a.no_window:
        open_window(url)
    suite.last_ping = time.time() + 30  # give the window time to open
    try:
        while True:
            time.sleep(2)
            # The window is gone: the suite's page stops. Segue and fxbox keep running.
            if not a.no_window and time.time() - suite.last_ping > NO_PING_QUIT:
                log("window closed: stopping the suite (Segue and fxbox keep running)")
                break
    except KeyboardInterrupt:
        pass
    srv.shutdown()
    return 0


if __name__ == "__main__":
    if sys.stdout is None:  # pythonw: nowhere to print
        sys.stdout = sys.stderr = open(os.devnull, "w")
    sys.exit(main())
