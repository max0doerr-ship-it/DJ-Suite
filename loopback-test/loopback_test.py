"""Test: can Windows 11's built-in MIDI loopback carry fxbox to Serato and back?

It runs a COPY of the installed fxbox (in work/, next to this file) over the loopback instead of
fxbox's own cable, and writes down what goes each way. It changes nothing in DJ Suite, Serato or
Windows, and it never installs anything. To undo: quit the test fxbox and delete this folder.

    "DJ Suite.exe" loopback_test.py            check, then start the test fxbox
    "DJ Suite.exe" loopback_test.py --check    only look, open no fxbox

Results: work/report.txt (rewritten every few seconds) and work/messages.txt (every message).
fxbox sends into side A of the loopback and hears Serato's button lights on side A. Serato uses
side B only: if it also used A it would hear its own lights and could flip stems by itself.
"""

import argparse
import os
import queue
import re
import runpy
import shutil
import socket
import statistics
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, "work")
REPORT = os.path.join(WORK, "report.txt")
MESSAGES = os.path.join(WORK, "messages.txt")
PORT = 8775                       # not fxbox's own 8765
STEM_NOTES = range(30, 34)        # the only buttons fxbox's Serato preset lights
STEM_CHANNELS = (13, 14)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def run(*cmd):
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20,
                           creationflags=NO_WINDOW)
        return r.stdout.decode(errors="replace")
    except Exception as e:
        return f"({e})"


def serato_running():
    return "serato dj" in run("tasklist", "/fo", "csv", "/nh").lower()


def find_side(names, side):
    """The loopback's A or B port among mido's names (mido adds a number at the end)."""
    for n in names:
        low = n.lower()
        if "loopback" in low and f"({side})" in low:
            return n
    return None


def windows_facts():
    out = []
    try:
        import winreg

        def read(path, name):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as k:
                    return winreg.QueryValueEx(k, name)[0]
            except OSError:
                return "-"
        cv = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
        out.append(f"Windows: {read(cv, 'DisplayVersion')}, build {read(cv, 'CurrentBuild')}.{read(cv, 'UBR')}")
        out.append("MIDI drivers: " + ", ".join(
            f"{n}={read(cv + chr(92) + 'Drivers32', n)}" for n in ("midi", "midi1", "midi2")))
    except ImportError:
        out.append("Windows: not Windows")
    svc = run("sc", "query", "midisrv")
    m = re.search(r"STATE\s*:\s*\d+\s+(\w+)", svc)
    out.append("New MIDI service (midisrv): " + (m.group(1) if m else "not on this PC"))
    preset = os.path.join(os.path.expanduser("~"), "Music", "_Serato_", "MIDI", "Xml", "fxbox.xml")
    out.append("fxbox's Serato preset: " + ("there" if os.path.isfile(preset) else "missing"))
    return out


def try_one_way(mido, out_name, in_name, count=60):
    """Send notes in at one end and time them coming out at the other."""
    got = queue.Queue()
    times = []
    lost = 0
    with mido.open_input(in_name, callback=lambda m: got.put((time.perf_counter(), m))), \
            mido.open_output(out_name) as out:
        time.sleep(0.3)
        while not got.empty():
            got.get_nowait()
        for i in range(count):
            msg = mido.Message("note_on", channel=13, note=100, velocity=1 + i % 127)
            t0 = time.perf_counter()
            out.send(msg)
            try:
                t1, back = got.get(timeout=0.5)
                if back.bytes() == msg.bytes():
                    times.append((t1 - t0) * 1000)
                else:
                    lost += 1
            except queue.Empty:
                lost += 1
            time.sleep(0.01)
    if not times:
        return "nothing came through"
    return (f"{len(times)} of {count} came through, typical {statistics.median(times):.2f} ms, "
            f"slowest {max(times):.2f} ms" + (f", {lost} LOST OR CHANGED" if lost else ""))


class Recorder:
    """Every message each way, split into Serato runs (Serato closed / open / closed ...)."""

    def __init__(self, head):
        self.head = head
        self.lock = threading.Lock()
        self.q = queue.Queue()
        self.phases = [self.phase(serato_running())]
        self.errors = []
        threading.Thread(target=self.writer, daemon=True).start()

    @staticmethod
    def phase(serato):
        return {"serato": serato, "from": time.strftime("%H:%M:%S"), "sent": 0, "heard": 0,
                "stems": 0, "lit": 0, "waiting": {}, "delay": []}

    def note(self, way, data):
        now = time.perf_counter()
        self.q.put((time.time(), way, bytes(data)))
        with self.lock:
            p = self.phases[-1]
            p["sent" if way == "to Serato" else "heard"] += 1
            if len(data) < 3 or data[0] & 0xF0 not in (0x80, 0x90):
                return
            key = (data[0] & 15, data[1])
            if key[0] not in STEM_CHANNELS or key[1] not in STEM_NOTES:
                return
            if way == "to Serato":
                if data[0] & 0xF0 == 0x90 and data[2]:
                    p["stems"] += 1
                    p["waiting"][key] = now
            elif key in p["waiting"]:           # Serato changed that stem's light: it got the press
                d = now - p["waiting"].pop(key)
                if d < 1.0:
                    p["lit"] += 1
                    p["delay"].append(d * 1000)

    def error(self, text):
        with self.lock:
            self.errors.append(f"{time.strftime('%H:%M:%S')} {text}")

    def text(self):
        with self.lock:
            out = list(self.head) + ["", "While Serato was..."]
            for p in self.phases:
                line = (f"  {'OPEN  ' if p['serato'] else 'closed'} from {p['from']}: fxbox sent {p['sent']}, "
                        f"heard {p['heard']} back; stem pads pressed {p['stems']}, "
                        f"answered by a light {p['lit']}")
                if p["delay"]:
                    line += f" (typically after {statistics.median(p['delay']):.0f} ms)"
                out.append(line)
            opens = [p for p in self.phases if p["serato"]]
            out.append("")
            out.append(f"Serato got the pads and lit them: {'YES' if any(p['lit'] for p in opens) else 'not seen yet'}")
            # Only counts when the test saw Serato close and open again
            again = len(opens) > 1 and opens[0]["lit"] and any(p["lit"] for p in opens[1:])
            out.append(f"Still works after restarting Serato: {'YES' if again else 'not seen yet'}")
            if self.errors:
                out += ["", "Errors:"] + ["  " + e for e in self.errors[-20:]]
        return "\n".join(out) + "\n"

    def writer(self):
        last_check = 0.0
        while True:
            lines = []
            try:
                t, way, data = self.q.get(timeout=1.0)
                while True:
                    lines.append(f"{time.strftime('%H:%M:%S', time.localtime(t))}.{int(t * 1000) % 1000:03d} "
                                 f"{way:11} {data.hex(' ').upper()}\n")
                    t, way, data = self.q.get_nowait()
            except queue.Empty:
                pass
            try:
                if lines:
                    with open(MESSAGES, "a", encoding="utf-8") as f:
                        f.writelines(lines)
                if time.monotonic() - last_check > 3:
                    last_check = time.monotonic()
                    now = serato_running()
                    with self.lock:
                        if now != self.phases[-1]["serato"]:
                            self.phases.append(self.phase(now))
                    write_report(self.text())
            except OSError:
                pass                             # OneDrive or an editor has the file: next time


def write_report(text):
    tmp = REPORT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, REPORT)


def loopback_cable(mido, midicable, rec, a_out, a_in):
    class LoopbackCable:
        """Stands in for midicable.Cable: same methods, over side A of the loopback."""
        virtual = True

        def __init__(self, name=None, on_receive=None):
            self.name = a_out
            self.port = mido.open_output(a_out)
            self.on_receive = on_receive
            try:
                self.lights = mido.open_input(a_in, callback=self.got)
            except Exception:
                self.port.close()
                raise

        def got(self, msg):
            data = bytes(msg.bytes()[:3])
            rec.note("from Serato", data)
            if self.on_receive:
                try:
                    self.on_receive(data)
                except Exception as e:
                    rec.error(f"handling a light: {e}")

        def send_raw(self, m):
            data = midicable.encode(m)
            try:
                self.port.send(mido.Message.from_bytes(data))
            except Exception as e:
                rec.error(f"sending: {e}")
                raise
            rec.note("to Serato", data)

        def close(self):
            if self.port:
                self.lights.close()
                self.port.close()
                self.port = None
    return LoopbackCable


def say(text, quiet):
    print(text)
    if not quiet and os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "DJ Suite loopback test", 0x40000)


def in_use(port):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--quiet", action="store_true", help="no message boxes, no window")
    ap.add_argument("--fxbox", default=os.path.join(os.path.dirname(sys.executable), "fxbox"))
    a = ap.parse_args()
    os.makedirs(WORK, exist_ok=True)

    if in_use(PORT):
        say("The test fxbox is already running.", a.quiet)
        return 1
    import mido
    outs, ins = mido.get_output_names(), mido.get_input_names()
    head = [f"DJ Suite loopback test, {time.strftime('%Y-%m-%d %H:%M')}"] + windows_facts()
    head += ["MIDI outputs: " + (", ".join(outs) or "none"), "MIDI inputs: " + (", ".join(ins) or "none")]
    a_out, a_in = find_side(outs, "a"), find_side(ins, "a")
    b_out, b_in = find_side(outs, "b"), find_side(ins, "b")
    if not all((a_out, a_in, b_out, b_in)):
        head.append("Built-in loopback (A) and (B): NOT FOUND")
        write_report("\n".join(head) + "\n")
        say("This PC has no Windows MIDI loopback yet, so there is nothing to test. "
            "Nothing was changed.\n\nDetails: " + REPORT, a.quiet)
        return 2
    head.append(f"Built-in loopback: found, {a_out} and {b_out}")
    if serato_running():
        head.append("Speed on its own: skipped, Serato was open")
    else:
        for label, o, i in (("A to B (pads)", a_out, b_in), ("B to A (lights)", b_out, a_in)):
            try:
                head.append(f"Speed on its own, {label}: {try_one_way(mido, o, i)}")
            except Exception as e:
                head.append(f"Speed on its own, {label}: FAILED, {e}")
    write_report("\n".join(head) + "\n")
    if a.check:
        say("\n".join(head), a.quiet)
        return 0

    # Two fxboxes would both answer the LPD8
    if in_use(8765):
        say("Close DJ Suite first, then start this again. Both would answer the LPD8.", a.quiet)
        return 1
    if not os.path.isfile(os.path.join(a.fxbox, "hub.py")):
        say(f"Couldn't find the installed fxbox in {a.fxbox}. Nothing was changed.", a.quiet)
        return 1
    copy = os.path.join(WORK, "fxbox")
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(a.fxbox, copy, ignore=shutil.ignore_patterns("fxbox.log*", "__pycache__", ".git"))

    sys.path.insert(0, copy)
    import lpd8
    import midicable
    import serato_preset
    rec = Recorder(head)
    midicable.available = lambda: True
    midicable.Cable = loopback_cable(mido, midicable, rec, a_out, a_in)
    # The copy must not touch the LPD8's programs or Serato's files
    lpd8.write_programs = lambda *x, **k: (False, "off during the loopback test")
    serato_preset.install = lambda *x, **k: (False, "off during the loopback test")
    midicable.install_loopmidi = lambda: (False, "off during the loopback test")

    os.chdir(copy)
    sys.argv = [os.path.join(copy, "hub.py"), "--port", str(PORT)] + (["--no-browser"] if a.quiet else [])
    try:
        runpy.run_path(sys.argv[0], run_name="__main__")
    finally:
        write_report(rec.text() + "\nTest fxbox closed.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
