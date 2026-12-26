"""Let buttons on a DJ controller work Segue: next or previous suggestion, and find it in Serato.

Serato opens the controller's MIDI port itself. Segue opens the same port next to it and only
listens; it never sends anything to the controller, so Serato keeps working the same. Which
button does what is learned: press Set in Segue, then the button.

Whether two apps can open one MIDI port at once is up to Windows. Older Windows lets only the
first app have it, so Serato keeps it to itself and Segue says so. Windows 11's newer MIDI
support (Windows MIDI Services, rolling out through Windows Update since 2026) shares every
port, and then this just works. A Mac shares every port too (mac_midi.py).

So that Segue can never take a controller away from Serato on Windows that doesn't share,
it only opens a port while Serato is running and has had the port for a while, and lets go of
everything as soon as Serato closes.

The Windows MIDI calls (winmm) come with Windows, through ctypes, so nothing extra is installed.
"""
from __future__ import annotations

import json
import os
import platform
import threading
import time
from pathlib import Path
from typing import Callable

# Next to segue.log, in the install folder, which updates leave alone.
FILE = Path(__file__).resolve().parent.parent / "segue-controller.json"

ACTIONS = {
    "next": "Next suggestion",
    "prev": "Previous suggestion",
    "find": "Find in Serato",
    "load1": "Load onto deck 1",
    "load2": "Load onto deck 2",
    "clear": "Clear Serato's search",
}
# Setting up goes through these one at a time: (action, the control Segue suggests, what it does).
# The suggestions fit a Pioneer/AlphaTheta DDJ, and Serato gives none of them a Shift job there.
STEPS = [
    ("next", "turn the browse knob right", "Moves down the suggestions"),
    ("prev", "turn the browse knob left", "Moves up the suggestions"),
    ("find", "push the browse knob", "Finds the highlighted track in Serato"),
    ("load1", "press Load on deck 1", "Loads the highlighted track onto deck 1"),
    ("load2", "press Load on deck 2", "Loads the highlighted track onto deck 2"),
    ("clear", "press Back", "Clears Serato's search box"),
]
# The card shows these together, one line each.
ROWS = [
    (["next", "prev"], "Move through suggestions"),
    (["find"], "Find the highlighted track in Serato"),
    (["load1", "load2"], "Load it onto deck 1 or 2"),
    (["clear"], "Clear Serato's search"),
]
_KNOB_STEPS = {"next", "prev"}
SETTLE = 10.0  # seconds Serato gets to open a port before Segue tries it
REPEAT = 0.15  # a button that bounces, or sends twice, counts once
KNOB_WAIT = 0.5  # a control that isn't let go in this long, while learning, is a knob
KEEP = 50  # recent button actions kept for the panel to pick up
LEARN_FOR = 60.0  # learning that nobody finishes (the panel closed, say) stops by itself
BUTTON_VALUES = {0, 127}  # a control that only ever sends these is a button; anything else moves
ABSOLUTE = 6  # a control that has sent this many different values is a normal knob or fader


def decode(msg: int) -> tuple[str, int, int, int] | None:
    """A button or knob in a short MIDI message, as (kind, channel 1-16, number, value), or None
    for anything else: pitch bend, clock, sysex. Value 0 is a button let go: a note-off, a
    note-on at zero velocity, or a control back at zero."""
    status, number, value = msg & 0xFF, (msg >> 8) & 0x7F, (msg >> 16) & 0x7F
    kind = {0x80: "note", 0x90: "note", 0xB0: "cc"}.get(status & 0xF0)
    if not kind:
        return None
    return kind, (status & 0x0F) + 1, number, 0 if status & 0xF0 == 0x80 else value


def _side(value: int) -> str | None:
    """Which way an endless knob (like the browse knob) turned. Knobs send a small number one
    way and a big one the other (1 and 127 on Pioneer, or 65 and 63 on some others), never 0,
    so each direction is told apart by its half. 64 means not moving."""
    return "low" if 0 < value < 64 else "high" if value > 64 else None


def _valid(b) -> bool:
    """A saved binding Segue can use. A broken one would otherwise stop every button."""
    try:
        return (isinstance(b, dict) and b["kind"] in ("note", "cc")
                and all(isinstance(b[k], int) and not isinstance(b[k], bool) for k in ("channel", "number"))
                and b.get("turn") in (None, "low", "high")
                and isinstance(b.get("name", ""), str)
                and (b.get("hold") is None or (isinstance(b["hold"], list) and len(b["hold"]) == 3)))
    except (KeyError, TypeError):
        return False


def _key(kind: str, channel: int, number: int) -> list:
    return [kind, channel, number]


def label(b: dict) -> str:
    """How a learned control shows on the card: the control Segue asked for while setting up,
    e.g. "Shift + turn browse knob right", or, for one learned some other way, "Shift + button
    59". Shift means another button (nearly always Shift) was held down. A knob says which way:
    right for the small numbers, which is how most controllers count clockwise."""
    shift = "Shift + " if b.get("hold") else ""
    if b.get("name"):
        return shift + b["name"].replace("the ", "").replace("press ", "")
    if b.get("turn"):
        return f"{shift}knob {b.get('number')}, turn {'right' if b['turn'] == 'low' else 'left'}"
    return f"{shift}button {b.get('number')}"


def _pair(labels: list[str]) -> str:
    """Two controls on one line: "Shift + turn browse knob right / left"."""
    a, b = (x.split(" ") for x in labels)
    n = 0
    while n < min(len(a), len(b)) - 1 and a[n] == b[n]:
        n += 1
    return " ".join(a) + " / " + " ".join(b[n:]) if n else " / ".join(labels)


class Controller:
    """Learned buttons, what the controller ports are doing, and button actions for the panel."""

    def __init__(self, file: Path = FILE, clock: Callable[[], float] = time.monotonic):
        self.file, self.clock = file, clock
        self.cond = threading.Condition()
        self.bindings: dict[str, dict] = {}
        self.enabled = False
        self.learning: str | None = None
        self.ports: list[dict] = []  # [{name, state}]: listening, busy, waiting, error
        self.serato = False
        self.supported = platform.system() in ("Windows", "Darwin")
        self.seq = 0
        self.events: list[dict] = []
        self.last: dict[str, float] = {}
        self.held: list[list] = []  # buttons down right now, oldest first
        self.candidate: dict | None = None  # the button being learned, until it's let go
        self.cc_buttons: set[tuple] = set()  # controls seen going back to zero: buttons, not knobs
        self.cc_seen: dict[tuple, set[int]] = {}  # every value each control has sent
        self.cc_last: dict[tuple, int] = {}  # and the last one, to tell which way a normal knob turned
        try:
            d = json.loads(file.read_text(encoding="utf-8"))
            self.bindings = {a: b for a, b in d.get("buttons", {}).items() if a in ACTIONS and _valid(b)}
            self.enabled = bool(d.get("enabled"))
        except (OSError, ValueError, AttributeError):
            pass

    # ---- what the panel asks for
    def listening(self) -> bool:
        """Only touch MIDI once someone has opened controller setup, and not once it's off."""
        return self.enabled or bool(self.learning)

    def disable(self) -> None:
        """Turn off: let go of the controller. The learned controls stay for turning back on."""
        with self.cond:
            self.enabled, self.learning, self.candidate = False, None, None
            self._save()
            self._emit("status")

    def enable(self) -> None:
        with self.cond:
            if not self.enabled:
                self.enabled = True
                self._save()
            self._emit("status")

    def learn(self, action: str) -> None:
        if action not in ACTIONS:
            raise ValueError("Unknown button")
        with self.cond:
            if not self.enabled:
                self.enabled = True
                self._save()
            self.learning, self.candidate = action, None
            self._emit("status")
            self._learn_seq = self.seq
        timer = threading.Timer(LEARN_FOR, self._learn_timeout, args=(self._learn_seq,))
        timer.daemon = True
        timer.start()

    def _learn_timeout(self, seq: int) -> None:
        with self.cond:
            if self.learning and getattr(self, "_learn_seq", None) == seq:
                self.learning = self.candidate = None
                self._emit("status")

    def cancel(self) -> None:
        with self.cond:
            self.learning = self.candidate = None
            self._emit("status")

    def clear(self, action: str) -> None:
        with self.cond:
            self.bindings.pop(action, None)
            self._save()
            self._emit("status")

    def status(self) -> dict:
        with self.cond:
            return {
                "supported": self.supported,
                "enabled": self.listening(),
                "serato": self.serato,
                "ports": list(self.ports),
                "learning": self.learning,
                "on": self.enabled,
                "buttons": {a: label(b) if (b := self.bindings.get(a)) else None for a in ACTIONS},
                "names": ACTIONS,
                "steps": [{"action": a, "control": c, "does": d} for a, c, d in STEPS],
                "rows": [self._row(acts, does) for acts, does in ROWS],
                "message": self._message(),
            }

    def _row(self, actions: list[str], does: str) -> dict:  # caller holds self.cond
        labels = [label(self.bindings[a]) for a in actions if a in self.bindings]
        control = _pair(labels) if len(labels) == 2 else labels[0] if labels else None
        return {"actions": actions, "does": does, "control": control,
                "missing": [ACTIONS[a] for a in actions if a not in self.bindings] if labels else []}

    def wait(self, after: int, timeout: float = 20.0) -> dict:
        """Button actions after `after`. Waits for one if there's nothing new yet, so the panel
        reacts the moment a button is pressed without asking many times a second."""
        with self.cond:
            if after == self.seq:
                self.cond.wait_for(lambda: self.seq != after, timeout)
            new = [e for e in self.events if e["seq"] > after] if after <= self.seq else []
            seq = self.seq
        return {"seq": seq, "events": new, "status": self.status()}

    # ---- what the MIDI side reports
    def set_ports(self, ports: list[dict], serato: bool) -> None:
        with self.cond:
            if ports != self.ports or serato != self.serato:
                self.ports, self.serato = ports, serato
                self.held = []  # a port that closed won't say its buttons were let go
                self._emit("status")

    def handle(self, port: str | None, msg: int) -> None:
        got = decode(msg)
        if got:
            kind, channel, number, value = got
            if value:
                self.press(port or "", kind, channel, number, value)
            else:
                self.release(port or "", kind, channel, number)

    def press(self, port: str, kind: str, channel: int, number: int, value: int = 127) -> None:
        key = _key(kind, channel, number)
        with self.cond:
            side = self._turn(key, value) if kind == "cc" else None
            held = [k for k in self.held if k != key]
            # Knobs never let go, so only notes and controls seen going back to zero can be held
            # (Shift). Otherwise a knob turned once would count as held for good.
            if key not in self.held and (kind == "note" or tuple(key) in self.cc_buttons):
                self.held.append(key)
            if self.learning:
                c = self.candidate
                if c and _key(c["kind"], c["channel"], c["number"]) == key and kind == "cc":
                    c["side"] = (side if self._absolute(key) else c.get("side")) or side
                    self._learn_knob(c)  # a second tick before any let-go: it's a knob being turned
                    return
                # Not learned yet: with Shift held, the pad pressed after it is the one meant.
                # A button is learned when it's let go (see release), a knob when it keeps turning.
                self.candidate = {"port": port, "kind": kind, "channel": channel, "number": number,
                                  **({"hold": held[-1]} if held else {})}
                if kind == "cc":
                    self.candidate["side"] = side
                    threading.Timer(KNOB_WAIT, self._knob_wait, args=(self.candidate,)).start()
                return
            if not self.enabled:  # turned off
                return
            fits = [(a, b) for a, b in self.bindings.items()
                    if [b["kind"], b["channel"], b["number"]] == key and b.get("turn") in (None, side)]
            # Shift + pad beats the pad on its own, while Shift is held.
            fits.sort(key=lambda ab: 0 if ab[1].get("hold") in held else 1 if not ab[1].get("hold") else 2)
            if not fits or (fits[0][1].get("hold") and fits[0][1]["hold"] not in held):
                return
            action, b = fits[0]
            now = self.clock()
            # Every click of a knob counts, so turning it fast moves fast.
            if b.get("turn") or now - self.last.get(action, -1e9) >= REPEAT:
                self.last[action] = now
                self._emit(action)

    def release(self, port: str, kind: str, channel: int, number: int) -> None:
        key = _key(kind, channel, number)
        with self.cond:
            if kind == "cc":
                self._turn(key, 0)
            if key in self.held:
                self.held.remove(key)
            c = self.candidate
            if not self.learning or not c or _key(c["kind"], c["channel"], c["number"]) != key:
                return
            if kind == "cc" and tuple(key) not in self.cc_buttons:
                return  # a knob or fader passing through zero, not a button let go
            c.pop("side", None)
            self._learned(c)

    def _turn(self, key: list, value: int) -> str | None:  # caller holds self.cond
        """Note what a control sent, and which way it turned. Endless knobs say it in each value
        (see _side). A normal knob or fader sends where it is, so the way is up or down from the
        last value. And a control that sends anything but 0 and 127 is no button (Shift)."""
        k = tuple(key)
        seen = self.cc_seen.setdefault(k, set())
        seen.add(value)
        last = self.cc_last.get(k)
        self.cc_last[k] = value
        if seen <= BUTTON_VALUES:
            if value == 0:
                self.cc_buttons.add(k)
        else:
            self.cc_buttons.discard(k)
            if list(key) in self.held:
                self.held.remove(list(key))
        if value == 0 and k in self.cc_buttons:
            return None
        if self._absolute(key):
            # Turning a knob clockwise counts up, and "low" is how clockwise is stored (see label).
            return None if last is None or last == value else "low" if value > last else "high"
        return _side(value)

    def _absolute(self, key: list) -> bool:
        return len(self.cc_seen.get(tuple(key), ())) >= ABSOLUTE

    def _knob_wait(self, c: dict) -> None:
        """Learning a control that sent one tick and wasn't let go: a knob turned one click."""
        with self.cond:
            if self.learning and self.candidate is c:
                self._learn_knob(c)

    def _learn_knob(self, c: dict) -> None:  # caller holds self.cond
        side = c.pop("side", None)
        if not side:  # 64 on a knob that counts from 64: not a turn, keep waiting
            return
        c["turn"] = side
        self._learned(c)

    def _learned(self, c: dict) -> None:  # caller holds self.cond
        action, self.learning, self.candidate = self.learning, None, None
        # Name it after the control setup asked for, unless what was pressed clearly isn't that
        # (a button where a knob turn was asked for, or the other way round).
        step = next((st for st in STEPS if st[0] == action), None)
        if step and bool(c.get("turn")) == (action in _KNOB_STEPS):
            c["name"] = step[1]
        key = _key(c["kind"], c["channel"], c["number"])
        for a, b in list(self.bindings.items()):  # one button (or combo) does one thing
            if [b["kind"], b["channel"], b["number"]] == key and b.get("hold") == c.get("hold") \
                    and b.get("turn") == c.get("turn"):
                del self.bindings[a]
        self.bindings[action] = c
        self._save()
        self._emit("learned", action=action, port=c["port"], button=label(c))

    # ---- inside
    def _emit(self, kind: str, **extra) -> None:  # caller holds self.cond
        self.seq += 1
        self.events.append({"seq": self.seq, "type": kind, **extra})
        del self.events[:-KEEP]
        self.cond.notify_all()

    def _save(self) -> None:
        try:  # write a copy and swap it in, so a crash mid-save can't lose every button
            tmp = self.file.with_name(self.file.name + ".tmp")
            tmp.write_text(json.dumps({"enabled": self.enabled, "buttons": self.bindings}), encoding="utf-8")
            os.replace(tmp, self.file)
        except OSError as exc:
            print(f"Controller buttons: {exc}")

    def _message(self) -> str:
        if not self.supported:
            return "Controller buttons work on Windows and Mac."
        if not self.serato:
            return "Open Serato with your controller plugged in."
        if not self.ports:
            return "No controller found. Plug it in, and Serato connects to it first."
        names = lambda state: ", ".join(p["name"] for p in self.ports if p["state"] == state)
        if names("listening"):
            return f"Listening to {names('listening')}."
        if names("waiting"):
            return f"Connecting to {names('waiting')}…"
        if names("busy"):
            return (f"Serato is keeping {names('busy')} to itself, so Segue can't hear its buttons yet. "
                    "Windows 11 is rolling out an update that lets apps share a controller. "
                    "Once your PC has it, this starts working by itself.")
        return "Couldn't open your controller. Unplug it, plug it back in, then try again."


class PortKeeper:
    """Decides which MIDI inputs to have open. The Windows calls are in `midi`, so tests can
    stand in for them: list_ports() -> [name], open(index) -> handle or an error code,
    close(handle), serato_running() -> bool."""

    def __init__(self, ctl: Controller, midi, clock: Callable[[], float] = time.monotonic):
        self.ctl, self.midi, self.clock = ctl, midi, clock
        self.open: dict[int, str] = {}  # handle -> port name
        self.names: list[str] = []
        self.state: dict[str, str] = {}
        self.seen: dict[str, float] = {}  # when Serato and this port were first both there

    def close_all(self) -> None:
        for h in list(self.open):
            self.midi.close(h)
        self.open.clear()
        self.state.clear()

    def scan(self) -> None:
        serato = self.ctl.listening() and self.midi.serato_running()
        if not serato:
            # Let go of everything, so Serato can have the controller when it starts.
            self.close_all()
            self.seen.clear()
            self.names = self.midi.list_ports() if self.ctl.listening() else []
            self.ctl.set_ports([{"name": n, "state": "waiting"} for n in self.names], False)
            return
        names = self.midi.list_ports()
        if names != self.names:  # plugged in or out: Windows renumbers the ports
            print(f"Controller buttons: MIDI inputs {names}")
            self.close_all()
            self.names = names
            self.seen = {n: t for n, t in self.seen.items() if n in names}
        now = self.clock()
        for i, name in enumerate(names):
            # Busy stays busy until Serato restarts: if Serato lets go of a port for a moment,
            # Segue mustn't grab it on Windows that doesn't share.
            if self.state.get(name) in ("listening", "busy", "error"):
                continue
            if now - self.seen.setdefault(name, now) < SETTLE:
                self.state[name] = "waiting"
                continue
            got = self.midi.open(i)
            if isinstance(got, tuple):  # (error code,)
                self.state[name] = "busy" if got[0] == MMSYSERR_ALLOCATED else "error"
                print(f"Controller buttons: couldn't open {name} (error {got[0]})")
            else:
                self.open[got] = name
                self.state[name] = "listening"
                print(f"Controller buttons: listening to {name}")
        self.ctl.set_ports([{"name": n, "state": self.state.get(n, "waiting")} for n in names], True)

    def closed(self, handle: int) -> None:
        """Windows closed a port (the controller was unplugged)."""
        name = self.open.pop(handle, None)
        if name:
            self.midi.close(handle)
            self.state.pop(name, None)
            self.names = []  # look again on the next scan


MMSYSERR_ALLOCATED = 4
MIM_OPEN, MIM_CLOSE, MIM_DATA = 0x3C1, 0x3C2, 0x3C3
CALLBACK_FUNCTION = 0x30000


class WinMidi:
    """The Windows MIDI calls. Windows hands each message to a function (CALLBACK_FUNCTION), the
    way RtMidi does it, which is what Serato itself uses. Segue first had Windows post messages
    to a thread instead (CALLBACK_THREAD); Windows' new MIDI stack (Windows MIDI Services, 2026)
    may not deliver those, and Serato 5 runs on that stack."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        from .serato_find import Keys

        self.ctypes, self.wintypes = ctypes, wintypes
        self.winmm = ctypes.WinDLL("winmm")
        self.user32 = ctypes.WinDLL("user32")
        self.kernel32 = ctypes.WinDLL("kernel32")
        self.keys = Keys()
        h = ctypes.c_void_p
        self.winmm.midiInGetNumDevs.restype = ctypes.c_uint
        self.winmm.midiInOpen.argtypes = [ctypes.POINTER(h), ctypes.c_uint, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_uint32]
        for f in ("midiInStart", "midiInStop", "midiInReset", "midiInClose"):
            getattr(self.winmm, f).argtypes = [h]
        self.winmm.midiInGetDevCapsW.argtypes = [ctypes.c_size_t, ctypes.c_void_p, ctypes.c_uint]

        class Caps(ctypes.Structure):
            _fields_ = [("wMid", wintypes.WORD), ("wPid", wintypes.WORD), ("vDriverVersion", ctypes.c_uint),
                        ("szPname", wintypes.WCHAR * 32), ("dwSupport", wintypes.DWORD)]

        self.Caps = Caps
        self.ctl: Controller | None = None
        self.port_of: dict[int, str] = {}  # handle -> port name, for the callback
        self.closed: list[int] = []  # handles Windows closed, dealt with outside the callback
        self.heard: set[str] = set()

        def on_midi(handle, msg, _instance, param1, _param2):
            # Runs on Windows' MIDI thread: be quick, and never call midiIn* from here.
            try:
                if msg == MIM_DATA and self.ctl:
                    name = self.port_of.get(handle or 0)
                    if name not in self.heard:
                        self.heard.add(name)
                        print(f"Controller buttons: hearing {name}")
                    self.ctl.handle(name, param1)
                elif msg == MIM_CLOSE:
                    self.closed.append(handle or 0)
            except Exception as exc:  # an error here must never reach Windows
                print(f"Controller buttons: {exc}")

        self.callback = ctypes.WINFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t,
                                           ctypes.c_size_t, ctypes.c_size_t)(on_midi)  # kept alive here

    def list_ports(self) -> list[str]:
        out = []
        for i in range(self.winmm.midiInGetNumDevs()):
            caps = self.Caps()
            ok = self.winmm.midiInGetDevCapsW(i, self.ctypes.byref(caps), self.ctypes.sizeof(caps)) == 0
            out.append(caps.szPname if ok else f"MIDI input {i + 1}")
        return out

    def open(self, index: int):
        h = self.ctypes.c_void_p()
        addr = self.ctypes.cast(self.callback, self.ctypes.c_void_p).value
        err = self.winmm.midiInOpen(self.ctypes.byref(h), index, addr, 0, CALLBACK_FUNCTION)
        if err:
            return (err,)
        self.port_of[h.value] = self.list_ports()[index] if index < self.winmm.midiInGetNumDevs() else ""
        err = self.winmm.midiInStart(h)
        if err:
            self.close(h.value)
            return (err,)
        return h.value

    def close(self, handle: int) -> None:
        self.port_of.pop(handle, None)
        h = self.ctypes.c_void_p(handle)
        self.winmm.midiInStop(h)
        self.winmm.midiInReset(h)
        self.winmm.midiInClose(h)

    def serato_running(self) -> bool:
        return bool(self.keys.find_serato())

    def run(self, ctl: Controller, stop: threading.Event) -> None:
        self.ctl = ctl
        keeper = PortKeeper(ctl, self)
        try:
            while not stop.is_set():
                while self.closed:
                    keeper.closed(self.closed.pop())
                keeper.scan()
                stop.wait(2.0)
        finally:
            keeper.close_all()
            self.ctl = None


def start(ctl: Controller) -> threading.Event:
    """Listen in the background on Windows and Mac. Never takes Segue down."""
    stop = threading.Event()
    if not ctl.supported:
        return stop

    def go():
        while not stop.is_set():
            try:
                if platform.system() == "Darwin":
                    from .mac_midi import MacMidi as Midi
                else:
                    Midi = WinMidi
                Midi().run(ctl, stop)
            except Exception as exc:
                print(f"Controller buttons: {exc}")
                ctl.set_ports([], False)
                stop.wait(10)

    threading.Thread(target=go, daemon=True, name="controller").start()
    return stop
