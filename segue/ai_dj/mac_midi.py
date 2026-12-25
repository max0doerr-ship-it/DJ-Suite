"""Hearing a DJ controller's buttons on a Mac: the same few calls as WinMidi in controller.py.

A Mac lets every program listen to a MIDI port at once, so Serato never notices. Only what comes
with macOS (CoreMIDI), through ctypes. Nothing is ever sent to a controller.
"""
from __future__ import annotations

import ctypes
import platform
import struct
import threading

from .controller import Controller, PortKeeper

_FRAMEWORKS = "/System/Library/Frameworks/"
_UTF8 = 0x08000100
SETUP_CHANGED = 1  # something was plugged in or out
ALIGNED = "arm" in platform.machine().lower()  # Apple chips start each packet at a multiple of 4


def messages(data: bytes) -> list[int]:
    """The button and knob messages in one MIDI packet, each packed the way Windows does it
    (status, number, value from the low byte up). Anything else in there is stepped over."""
    out, i = [], 0
    while i < len(data):
        status = data[i]
        if status < 0x80:  # the rest of a long message that started earlier
            i += 1
            continue
        if status == 0xF0:  # a long message: up to its end
            while i < len(data) and data[i] != 0xF7:
                i += 1
            i += 1
            continue
        size = {0xC0: 2, 0xD0: 2}.get(status & 0xF0, 3) if status < 0xF0 else {0xF1: 2, 0xF2: 3, 0xF3: 2}.get(status, 1)
        if status < 0xF0 and size == 3 and i + 2 < len(data):
            out.append(status | data[i + 1] << 8 | data[i + 2] << 16)
        i += size
    return out


def packets(address: int, aligned: bool = ALIGNED) -> list[bytes]:
    """What's in a MIDIPacketList: a count, then for each packet its time, its length and its bytes."""
    count = struct.unpack("=I", ctypes.string_at(address, 4))[0]
    at, out = address + 4, []
    for _ in range(count):
        size = struct.unpack("=H", ctypes.string_at(at + 8, 2))[0]
        out.append(ctypes.string_at(at + 10, size))
        at += 10 + size
        if aligned:
            at = (at + 3) & ~3
    return out


class MacMidi:
    def __init__(self):
        from .mac_keys import MacKeys

        self.keys = MacKeys()
        self.cf = cf = ctypes.CDLL(_FRAMEWORKS + "CoreFoundation.framework/CoreFoundation")
        self.cm = cm = ctypes.CDLL(_FRAMEWORKS + "CoreMIDI.framework/CoreMIDI")
        p, ref = ctypes.c_void_p, ctypes.c_uint32
        cf.CFStringCreateWithCString.restype, cf.CFStringCreateWithCString.argtypes = p, [p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFStringGetCString.restype = ctypes.c_ubyte
        cf.CFStringGetCString.argtypes = [p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        cf.CFRelease.restype, cf.CFRelease.argtypes = None, [p]
        cf.CFRunLoopRunInMode.restype, cf.CFRunLoopRunInMode.argtypes = ctypes.c_int32, [p, ctypes.c_double, ctypes.c_ubyte]
        notify = ctypes.CFUNCTYPE(None, p, p)
        heard = ctypes.CFUNCTYPE(None, p, p, p)
        cm.MIDIClientCreate.argtypes = [p, notify, p, ctypes.POINTER(ref)]
        cm.MIDIClientDispose.argtypes = [ref]
        cm.MIDIInputPortCreate.argtypes = [ref, p, heard, p, ctypes.POINTER(ref)]
        cm.MIDIGetNumberOfSources.restype, cm.MIDIGetNumberOfSources.argtypes = ctypes.c_ulong, []
        cm.MIDIGetSource.restype, cm.MIDIGetSource.argtypes = ref, [ctypes.c_ulong]
        cm.MIDIPortConnectSource.argtypes = [ref, ref, p]
        cm.MIDIPortDisconnectSource.argtypes = [ref, ref]
        cm.MIDIObjectGetStringProperty.argtypes = [ref, p, ctypes.POINTER(p)]
        self.ctl: Controller | None = None
        self.sources: dict[int, tuple[int, str]] = {}  # handle -> (source, its name)
        self.next = 0
        self.changed = False
        self.heard: set[str] = set()

        def on_change(message, _):
            if message and ctypes.cast(message, ctypes.POINTER(ctypes.c_int32))[0] == SETUP_CHANGED:
                self.changed = True

        def on_midi(packet_list, _, handle):
            # Runs on macOS's MIDI thread: be quick
            try:
                name = self.sources.get(handle or 0, (0, ""))[1]
                if not name or not self.ctl:
                    return
                for data in packets(packet_list):
                    for msg in messages(data):
                        if name not in self.heard:
                            self.heard.add(name)
                            print(f"Controller buttons: hearing {name}")
                        self.ctl.handle(name, msg)
            except Exception as exc:  # an error here must never reach macOS
                print(f"Controller buttons: {exc}")

        self.callbacks = notify(on_change), heard(on_midi)  # kept alive here
        self.client, self.port = ref(), ref()
        self._ok(cm.MIDIClientCreate(self._str("Setwing buttons"), self.callbacks[0], None, ctypes.byref(self.client)))
        self._ok(cm.MIDIInputPortCreate(self.client, self._str("buttons"), self.callbacks[1], None, ctypes.byref(self.port)))

    def _ok(self, err: int) -> None:
        if err:
            raise OSError(f"macOS MIDI error {err}")

    def _str(self, text: str):
        return self.cf.CFStringCreateWithCString(None, text.encode(), _UTF8)

    def _name(self, source: int) -> str:
        value = ctypes.c_void_p()
        prop = ctypes.c_void_p.in_dll(self.cm, "kMIDIPropertyDisplayName")
        if self.cm.MIDIObjectGetStringProperty(source, prop, ctypes.byref(value)) or not value.value:
            return ""
        buf = ctypes.create_string_buffer(512)
        ok = self.cf.CFStringGetCString(value, buf, 512, _UTF8)
        self.cf.CFRelease(value)
        return buf.value.decode("utf-8", "replace") if ok else ""

    def list_ports(self) -> list[str]:
        n = self.cm.MIDIGetNumberOfSources()
        return [self._name(self.cm.MIDIGetSource(i)) or f"MIDI input {i + 1}" for i in range(n)]

    def open(self, index: int):
        source = self.cm.MIDIGetSource(index) if index < self.cm.MIDIGetNumberOfSources() else 0
        if not source:
            return (-1,)
        self.next += 1
        self.sources[self.next] = (source, self._name(source) or f"MIDI input {index + 1}")
        err = self.cm.MIDIPortConnectSource(self.port, source, self.next)
        if err:
            del self.sources[self.next]
            return (err,)
        return self.next

    def close(self, handle: int) -> None:
        source = self.sources.pop(handle, None)
        if source:
            self.cm.MIDIPortDisconnectSource(self.port, source[0])

    def serato_running(self) -> bool:
        return bool(self.keys.find_serato())

    def run(self, ctl: Controller, stop: threading.Event) -> None:
        self.ctl = ctl
        keeper = PortKeeper(ctl, self)
        mode = ctypes.c_void_p.in_dll(self.cf, "kCFRunLoopDefaultMode")
        try:
            while not stop.is_set():
                if self.changed:  # listen again to what's there now, also to one pulled out and put back
                    self.changed = False
                    keeper.names = []
                keeper.scan()
                # macOS tells about plugging in and out only while this runs
                if self.cf.CFRunLoopRunInMode(mode, 2.0, 0) == 1:  # nothing to run
                    stop.wait(2.0)
        finally:
            keeper.close_all()
            self.ctl = None
            self.cm.MIDIClientDispose(self.client)
