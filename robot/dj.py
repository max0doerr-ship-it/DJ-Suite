"""The robot DJ's hands and eyes: it uses the installed Setwing through Windows, with the real
mouse and keyboard, the way a person does. It never looks inside Setwing: what counts is what's on
screen, and what reaches Serato (here the stand-in, fake_serato.py)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT / "segue"), str(ROOT / "fxbox"), str(HERE)]

LOCAL, ROAMING = Path(os.environ["LOCALAPPDATA"]), Path(os.environ["APPDATA"])
LIBRARY = LOCAL / "Serato" / "Library"
WORK = Path(os.environ.get("RUNNER_TEMP") or os.environ["TEMP"]) / "robot"
CONTROL = WORK / "serato"
CLEAN = WORK / "clean install"
PORTS = (8765, 8766, 8767, 8770)
# Crash reports from the robot go nowhere, instead of to Setwing's real Sentry project
os.environ.setdefault("DJSUITE_CRASH_DSN", "http://test@127.0.0.1:9/1")


REPORTS = "Send a report when Setwing crashes?"


class Build:
    """One of the apps that can be on a computer next to each other: Setwing Dev, Setwing Beta (without
    FX), or the plain DJ Suite it was up to 0.5.4."""

    def __init__(self, name: str, exe: str, data: str):
        self.name = name  # its window's title too
        self.exe = exe
        self.folder = LOCAL / "Programs" / name
        self.data = ROAMING / data
        self.has_fx = name != "Setwing Beta"

    @classmethod
    def of(cls, setup: Path) -> "Build":
        """The one this setup installs, by its file name."""
        m = re.match(r"Setwing-(Dev|Beta)-Setup", setup.name)
        return next(b for b in BUILDS if b.name == f"Setwing {m[1]}") if m else PLAIN


PLAIN = Build("DJ Suite", "DJ Suite.exe", "DJ Suite")
BUILDS = (PLAIN, Build("Setwing Dev", "Setwing.exe", "DJ Suite Dev"),  # Dev's settings kept their old folder
          Build("Setwing Beta", "Setwing.exe", "Setwing Beta"))
EXES = ("Setwing.exe", "DJ Suite.exe")


class Failed(Exception):
    """Something a person would call broken."""


def wait_for(look, seconds: float, every: float = 0.25):
    """What look() gives once it's true, or its last answer when the time is up."""
    end = time.monotonic() + seconds
    while True:
        got = look()
        if got or time.monotonic() > end:
            return got
        time.sleep(every)


def port_open(port: int) -> bool:
    import socket
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def processes(name: str) -> list[int]:
    out = subprocess.run(["tasklist", "/fo", "csv", "/nh", "/fi", f"imagename eq {name}"],
                         capture_output=True, text=True, errors="replace").stdout
    return [int(m) for m in re.findall(rf'^"{re.escape(name)}","(\d+)"', out, re.M | re.I)]


def kill(name: str) -> None:
    subprocess.run(["taskkill", "/f", "/t", "/im", name], capture_output=True)
    wait_for(lambda: not processes(name), 10)


def mirror(source: Path, to: Path) -> None:
    code = subprocess.run(["robocopy", str(source), str(to), "/MIR", "/NFL", "/NDL", "/NJH", "/NJS", "/NP", "/R:5", "/W:1"],
                          capture_output=True).returncode
    if code >= 8:  # below that is some kind of fine
        raise RuntimeError(f"robocopy {source} -> {to}: {code}")


def install(setup: Path, close: bool = True) -> None:
    code = subprocess.run([str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=300).returncode
    if code:
        raise Failed(f"{setup.name} stopped with code {code}")
    time.sleep(2)
    if close:
        kill(Build.of(setup).exe)  # the setup may open it; the robot opens it itself


class Serato:
    """The stand-in Serato, and the ways a DJ touches it."""

    def __init__(self):
        # Setwing recognises Serato by its program's name, so this Python gets that name
        self.exe = Path(sys.base_prefix) / "Serato DJ Pro.exe"
        if not self.exe.exists():
            shutil.copy(Path(sys.base_prefix) / "python.exe", self.exe)
        self.process: subprocess.Popen | None = None
        self.count = 0

    def open(self) -> None:
        from ai_dj.serato import default_legacy_dir
        (CONTROL / "state.json").unlink(missing_ok=True)
        env = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}
        CONTROL.mkdir(parents=True, exist_ok=True)
        with open(CONTROL / "output.txt", "a") as out:
            self.process = subprocess.Popen(
                [str(self.exe), str(HERE / "fake_serato.py"), str(LIBRARY), str(default_legacy_dir()), str(CONTROL)],
                env=env, stdout=out, stderr=out, creationflags=subprocess.CREATE_NO_WINDOW)
        if not wait_for(self.state, 20):
            raise RuntimeError("the stand-in Serato didn't open: " + (CONTROL / "output.txt").read_text()[-800:])

    def tell(self, **what) -> None:
        self.count += 1
        f = CONTROL / f"cmd-{self.count:05}.json"
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(what), encoding="utf-8")
        os.replace(tmp, f)
        if not wait_for(lambda: not f.exists(), 10):
            raise RuntimeError(f"the stand-in Serato didn't do {what}")

    def load(self, track: int, deck: int) -> None:
        self.tell(load=track, deck=deck)

    def running(self) -> bool:
        return bool(self.process) and self.process.poll() is None

    def close(self) -> None:
        if self.running():
            self.tell(quit=True)
            self.process.wait(10)
        self.process = None

    def state(self) -> dict:
        try:
            return json.loads((CONTROL / "state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def connected(self) -> bool:
        return bool(self.state().get("midi"))

    def stem(self, deck: int, name: str) -> bool:
        return self.state()["decks"][str(deck)][name]

    def midi(self) -> list[dict]:
        try:
            return [json.loads(x) for x in (CONTROL / "midi.jsonl").read_text(encoding="utf-8").splitlines()]
        except OSError:
            return []

    def hits(self, note: int, since: int = 0) -> list[dict]:
        """The times fxbox played a Sampler slot (50 = snare, 51 = kick)."""
        return [m for m in self.midi()[since:] if m["midi"][0] & 0xF0 == 0x90 and m["midi"][1] == note and m["midi"][2]]

    def prepared(self) -> list[str]:
        import sqlite3
        c = sqlite3.connect(f"file:{(LIBRARY / 'master.sqlite').as_posix()}?mode=ro", uri=True)
        try:
            return [r[0] for r in c.execute("SELECT a.name FROM container_asset c JOIN asset a ON a.id = c.asset_id ORDER BY c.list_order")]
        finally:
            c.close()


class LPD8:
    """A pad controller Windows sees as plugged in (loopMIDI's driver)."""
    EFFECTS, STEMS = 36, 48  # the first pad's note in program 1 and 2

    def __init__(self):
        self.cable = None

    def plug_in(self) -> None:
        import midicable
        self.cable = midicable.Cable("LPD8 mk2")

    def unplug(self) -> None:
        if self.cable:
            self.cable.close()
        self.cable = None

    def down(self, pad: int, program: int = EFFECTS) -> None:
        self.cable.send_raw(("note_on", 9, program + pad - 1, 110))

    def up(self, pad: int, program: int = EFFECTS) -> None:
        self.cable.send_raw(("note_off", 9, program + pad - 1, 0))

    def knob(self, k: int, value: int) -> None:
        self.cable.send_raw(("control_change", 9, 69 + k, value))


class Controller:
    """A DJ controller whose buttons work Live, on a virtual port like the LPD8's."""
    BUTTONS = {"next": 1, "find": 2}
    # What "Set up" under Controller buttons saves once those are learned
    LEARNED = {"enabled": True, "buttons": {a: {"port": "Robot DDJ", "kind": "note", "channel": 1, "number": n}
                                            for a, n in BUTTONS.items()}}

    def __init__(self):
        self.cable = None

    def plug_in(self) -> None:
        import midicable
        self.cable = midicable.Cable("Robot DDJ")

    def unplug(self) -> None:
        if self.cable:
            self.cable.close()
        self.cable = None

    def press(self, button: str) -> None:
        self.cable.send_raw(("note_on", 0, self.BUTTONS[button], 127))
        time.sleep(0.05)
        self.cable.send_raw(("note_off", 0, self.BUTTONS[button], 0))


class Window:
    """One window on screen, by its title (and Windows' class for it, when titles repeat)."""
    POPUP = "#32770"  # Windows' own message boxes and file dialogs

    def __init__(self, title: str, kind: str = ".*"):
        self.title, self.kind = title, kind

    def spec(self):
        from pywinauto import Desktop
        return Desktop(backend="uia").window(title_re=self.title, class_name_re=self.kind, found_index=0)

    def exists(self) -> bool:
        try:
            return self.spec().exists(timeout=0)
        except Exception:
            return False

    def front(self) -> None:
        self.spec().set_focus()

    def things(self, kind: str | None = None) -> list:
        """Everything on screen in this window that has words on it: [(words, kind, element)]."""
        try:
            found = self.spec().descendants(**({"control_type": kind} if kind else {}))
        except Exception:  # the page changed while it was being read
            return []
        out = []
        for e in found:
            try:
                info = e.element_info
                if info.name and info.visible:
                    out.append((info.name, info.control_type, e))
            except Exception:
                continue
        return out

    def text(self) -> str:
        return "\n".join(t for t, _, _ in self.things())

    def find(self, words: str, kind: str | None = None):
        things = self.things(kind)
        low = words.lower()
        return next((e for t, _, e in things if t.lower() == low), None) \
            or next((e for t, _, e in things if low in t.lower()), None)

    def sees(self, *words: str, seconds: float = 15) -> None:
        """All of these are on screen, now or within the time."""
        missing = list(words)

        def look():
            now = " ".join(self.text().lower().split())
            missing[:] = [w for w in words if w.lower() not in now]
            return not missing
        if not wait_for(look, seconds):
            raise Failed(f"expected to see {missing} within {seconds:g} s; on screen: {' | '.join(self.text().split(chr(10)))[:700]}")

    def gone(self, words: str, seconds: float = 15) -> None:
        if not wait_for(lambda: words.lower() not in self.text().lower(), seconds):
            raise Failed(f'"{words}" is still on screen after {seconds:g} s')

    def click(self, words: str, kind: str | None = None, seconds: float = 15) -> None:
        e = wait_for(lambda: self.find(words, kind), seconds)
        if not e:
            raise Failed(f'no {kind or "thing"} "{words}" to click; on screen: {" | ".join(self.text().split(chr(10)))[:700]}')
        self.front()
        e.click_input()


class DJ:
    """The DJ, with Setwing, Serato and an LPD8 in front of them."""

    def __init__(self, report, build: Build):
        self.report, self.tested = report, build
        self.pop_out = Window("^Live$", "WindowsForms.*")  # Live's own window, in front of Serato
        self.answered = False
        self.use(build)
        self.serato = Serato()
        self.lpd8 = LPD8()
        self.controller = Controller()

    def use(self, build: Build) -> None:
        """Which app the DJ opens from now on."""
        self.build = build
        self.app = Window(f"^{build.name}$", "WindowsForms.*")
        self.question = Window(f"^{build.name}$", Window.POPUP)  # its message boxes

    # ---- before and after each scenario
    def fresh_computer(self) -> None:
        """Setwing as just installed, an unused Serato, nothing left from the scenario before."""
        from ai_dj.serato import default_legacy_dir
        self.lpd8.unplug()
        self.controller.unplug()
        for exe in EXES:
            kill(exe)
        kill("Serato DJ Pro.exe")
        kill("msedge.exe")
        others = [b.folder for b in BUILDS if b.name != self.tested.name]
        for d in (CONTROL, LIBRARY, default_legacy_dir(), *(b.data for b in BUILDS), ROAMING / "QueSet", *others):
            shutil.rmtree(d, ignore_errors=True)
        for f in self.downloads().glob("*segue-set*"):
            f.unlink()
        self.use(self.tested)
        self.answered = False
        mirror(CLEAN, self.build.folder)

    @staticmethod
    def downloads() -> Path:
        from ai_dj.sets import downloads_dir
        d = downloads_dir()
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ---- opening and closing
    def start(self) -> None:
        subprocess.Popen([str(self.build.folder / self.build.exe)])

    def open(self, seconds: float = 60, answer: bool = True) -> None:
        """Open it, on the left of the screen: Serato is on the right, with Live's own window over it.
        answer: say no to its question about crash reports, which covers the tabs the first time."""
        self.start()
        if not wait_for(self.app.exists, seconds):
            raise Failed(f"{self.build.name}'s window didn't open within {seconds:g} s")
        self.app.front()
        import ctypes
        import ctypes.wintypes
        ctypes.windll.user32.SetWindowPos.argtypes = [ctypes.wintypes.HWND] * 2 + [ctypes.c_int] * 4 + [ctypes.c_uint]
        ctypes.windll.user32.SetWindowPos(self.app.spec().handle, None, 20, 40, 0, 0, 0x5)  # not its size or order
        self.app.sees("Live", "Sets", "FX", "Cues", seconds=30)
        if answer and self.build is not PLAIN and not self.answered and not self.serato.running():
            self.no_reports()

    def no_reports(self) -> None:
        self.app.sees(REPORTS)
        self.app.click("No thanks", "Button")
        self.app.gone(REPORTS)
        self.answered = True

    def closed(self, seconds: float = 20) -> None:
        if not wait_for(lambda: not processes(self.build.exe), seconds):
            raise Failed(f"{self.build.name} is still running {seconds:g} s after closing it")
        still = [p for p in PORTS if port_open(p)]
        if still:
            raise Failed(f"something still answers on {still} after closing")

    def press_close(self) -> None:
        """The X in the corner."""
        self.app.front()
        self.app.click("Close", "Button")

    def tab(self, name: str) -> None:
        self.app.click(name, "TabItem")

    def keys(self, keys: str) -> None:
        from pywinauto.keyboard import send_keys
        send_keys(keys, with_spaces=True)

    @contextmanager
    def step(self, what: str, carry_on: bool = False):
        """One thing the DJ does, or checks. Each gets a picture in the report. A step that goes
        wrong ends the scenario, unless the rest still makes sense without it (carry_on)."""
        start = time.monotonic()
        try:
            yield
        except Exception as e:
            self.report.step(what, time.monotonic() - start, e)
            if not carry_on or not isinstance(e, Failed):
                raise
            return
        self.report.step(what, time.monotonic() - start)
