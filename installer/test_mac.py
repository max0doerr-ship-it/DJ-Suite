"""Tests Setwing.app for real on a Mac (GitHub Actions runs this on every pull request):
    python installer/test_mac.py dist-mac/Setwing-Dev-mac-arm64.dmg [pictures folder]

What test-exe.ps1 does for Windows: the app from the download starts its parts inside itself, FX makes
a MIDI port another program can use, QueSet analyses a track, writing waits for Serato, a crashed part
comes back, the window opens, asks before closing while Serato is open, and closes the parts with it.
Only for a machine that is thrown away afterwards: it uses the real settings folders.
"""

from __future__ import annotations

import json
import math
import os
import plistlib
import signal
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave
from pathlib import Path

DMG = Path(sys.argv[1]).resolve()
SHOTS = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
TMP = Path(tempfile.mkdtemp()).resolve()  # /var is a link to /private/var
FX = "-Dev-" in DMG.name
NAME = "Setwing Dev" if FX else "Setwing Beta"
DATA = Path.home() / "Library" / "Application Support" / ("DJ Suite Dev" if FX else "Setwing Beta")
APP = TMP / "Applications" / f"{NAME}.app"
EXE = APP / "Contents" / "MacOS" / "Setwing"
ENV = {**os.environ, "DJSUITE_NO_POPUP": "1", "DJSUITE_CRASH_DSN": "http://test@127.0.0.1:9/1"}


def must(ok, what):
    if not ok:
        for f in sorted(DATA.rglob("*.log")) if DATA.is_dir() else []:
            print(f"--- {f}\n" + "\n".join(f.read_text("utf-8", "replace").splitlines()[-40:]))
        print("\n".join(line for _, line in processes() if str(APP) in line))
        shot("failed")
        sys.exit(f"FAILED: {what}")
    print(f"ok: {what}", flush=True)


def ask(url, body=None, timeout=10):
    req = urllib.request.Request(url, headers={"Content-Type": "application/json"},
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except (OSError, ValueError):
        return None


def wait(cond, seconds):
    end = time.time() + seconds
    while time.time() < end:
        r = cond()
        if r:
            return r
        time.sleep(0.5)
    return None


def processes():
    out = subprocess.run(["ps", "-axww", "-o", "pid=,command="], capture_output=True, text=True, errors="replace").stdout
    return [(int(p[0]), p[1]) for p in (line.split(None, 1) for line in out.splitlines()) if len(p) == 2]


def helpers(what=""):
    return [pid for pid, cmd in processes() if cmd.startswith(str(EXE)) and what in cmd]


def windows():
    import Quartz
    out = []
    for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []:
        b = w["kCGWindowBounds"]
        out.append((w["kCGWindowOwnerPID"], w["kCGWindowLayer"], int(b["Width"]), int(b["Height"]),
                    w.get("kCGWindowOwnerName", ""), w.get("kCGWindowNumber")))
    return out


def shot(name):
    """A picture of the screen, also in the log (JPG-BASE64 lines), where it can be read without the report."""
    if not SHOTS:
        return
    SHOTS.mkdir(parents=True, exist_ok=True)
    f = SHOTS / f"{name}.jpg"
    subprocess.run(["screencapture", "-x", "-t", "jpg", str(f)], check=False)
    if f.is_file():
        small = TMP / f"{name}.jpg"
        subprocess.run(["sips", "-Z", "1100", "-s", "formatOptions", "45", str(f), "--out", str(small)],
                       check=False, capture_output=True)
        import base64
        print(f"JPG-BASE64 {name} {base64.b64encode(small.read_bytes()).decode()}", flush=True)


def status(port=8790):
    return ask(f"http://127.0.0.1:{port}/api/status")


def running(s, part):
    return bool(s) and s[part]["state"] == "running"


def stand_in_serato():
    """A program called "Serato DJ Pro" that does nothing."""
    exe = TMP / "Serato DJ Pro.app" / "Contents" / "MacOS" / "Serato DJ Pro"
    if not exe.exists():
        exe.parent.mkdir(parents=True)
        (TMP / "s.c").write_text("#include <unistd.h>\nint main(void) { for (;;) pause(); }\n")
        subprocess.run(["cc", "-o", str(exe), str(TMP / "s.c")], check=True)
    return subprocess.Popen([str(exe)])


def end_all():
    for pid in helpers():
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    time.sleep(2)


# 0. The download: the app and a way to Applications, whole and signed
mount = TMP / "mount"
subprocess.run(["hdiutil", "attach", str(DMG), "-nobrowse", "-readonly", "-mountpoint", str(mount)], check=True,
               stdout=subprocess.DEVNULL)
must((mount / "Applications").is_symlink() and (mount / "Open me first.txt").is_file(), "the download has what it needs")
APP.parent.mkdir()
subprocess.run(["ditto", str(mount / APP.name), str(APP)], check=True)
subprocess.run(["hdiutil", "detach", str(mount)], check=False, stdout=subprocess.DEVNULL)
must(subprocess.run(["codesign", "--verify", "--deep", "--strict", str(APP)]).returncode == 0, "the app is whole")
info = plistlib.loads((APP / "Contents" / "Info.plist").read_bytes())
print(f"  {info['CFBundleName']} {info['CFBundleShortVersionString']}, {subprocess.run(['lipo', '-archs', str(EXE)], capture_output=True, text=True).stdout.strip()}")
code = ("import sys\nfor m in ('aalink', 'sounddevice', 'mido', 'rtmidi'):\n    try:\n        __import__(m)\n"
        "    except ImportError:\n        continue\n    sys.exit(7)")
r = subprocess.run([str(EXE), "-c", code], env=ENV)
names = [str(f.relative_to(APP)).lower() for f in APP.rglob("*")]
fx_files = [n for n in names if any(w in n for w in ("aalink", "sounddevice", "rtmidi", "/fxbox", "midicable"))]
if FX:
    must(r.returncode == 7 and fx_files, "Dev has FX")
else:
    must(r.returncode == 0 and not fx_files, f"nothing of FX is in Beta {fx_files[:5]}")

# 1. Everything starts inside Setwing.app
suite = subprocess.Popen([str(EXE), "--no-window", "--port", "8790"], env=ENV)
must(wait(status, 90), "Setwing answers")
parts = ("segue", "queset") + (("fxbox",) if FX else ())
must(wait(lambda: (s := status()) and all(running(s, p) for p in parts), 180), f"the parts run: {', '.join(parts)}")
s = status()
must(s["name"] == NAME and s["fxbox"]["state"] == ("running" if FX else "later"), f"it says it's {NAME}")
must(helpers("-m ai_dj") and helpers("main.py --web") and bool(helpers("hub.py")) == FX, "each part is a helper of Setwing.app")
must((DATA / "app" / "segue" / "ai_dj" / "app.py").is_file(), "the parts run from Setwing's own folder")

# 1b. The set builder on a phone
phone = ask("http://127.0.0.1:8766/api/phone/on", {}) or {}
must(phone.get("running") and phone.get("url"), f"the set builder on the phone turns on {phone.get('error', '')}")
with urllib.request.urlopen(phone["url"], timeout=10) as r:
    must(b"<title>" in r.read(), "the phone's link opens the set builder")
ask("http://127.0.0.1:8766/api/phone/off", {})

# 2. FX: its own MIDI port, which another program (this one) hears and answers
if FX:
    import mido
    heard = []
    port_in = wait(lambda: next((n for n in mido.get_input_names() if "fxbox" in n.lower()), None), 20)
    port_out = next((n for n in mido.get_output_names() if "fxbox" in n.lower()), None)
    must(port_in and port_out, f"other programs see the fxbox MIDI port ({mido.get_input_names()})")
    listening = mido.open_input(port_in, callback=heard.append)
    for note in range(36, 44):  # the LPD8's eight pads
        for kind, vel in (("note_on", 127), ("note_off", 0)):
            ask("http://127.0.0.1:8765/midi", {"type": kind, "note": note, "velocity": vel})
            time.sleep(0.15)
    must(wait(lambda: any(m.type in ("note_on", "control_change") for m in heard), 10), "a pad reaches Serato's side of the port")
    print(f"  heard {len(heard)}: {heard[:4]}")
    # A drum roll the way Serato gets it: every 1/32 note there, and on time
    roll = []
    timed = mido.open_input(port_in, callback=lambda m: roll.append((time.perf_counter(), m)))
    pad = 36 + 3  # pad 4 is KICK 1/32 unless it was changed
    ask("http://127.0.0.1:8765/midi", {"type": "note_on", "note": pad, "velocity": 127})
    time.sleep(4)
    ask("http://127.0.0.1:8765/midi", {"type": "note_off", "note": pad, "velocity": 0})
    timed.close()
    hits = [t for t, m in roll if m.type == "note_on" and m.note == 51 and m.velocity == 127][1:]
    gaps = [b - a for a, b in zip(hits, hits[1:])]
    step = 60 / 124 / 8
    off = sorted(abs(g - step) * 1000 for g in gaps)
    print(f"  drum roll: {len(hits)} hits in 4 s (expected about {4 / step:.0f}), off by {off[len(off) // 2]:.1f} ms typically, "
          f"{off[int(len(off) * .95)]:.1f} ms at 95%, {off[-1]:.1f} ms at worst" if off else "  drum roll: nothing")
    must(len(hits) >= 0.9 * 4 / step and off[len(off) // 2] < 4, "a drum roll reaches Serato on time")
    with mido.open_output(port_out) as lights:
        lights.send(mido.Message("note_on", channel=0, note=1, velocity=127))
    log = DATA / "app" / "fxbox" / "fxbox.log"
    must(wait(lambda: "from Serato: 90 01 7F" in log.read_text("utf-8", "replace"), 10), "fxbox hears Serato's button lights")
    text = log.read_text("utf-8", "replace")
    must("timer: exact timing" in text, "drum timing is kept while hidden")
    must("Link unavailable" not in text, "Link starts")
    listening.close()

# 3. Cues: analyse a track, and don't write while Serato is open
wav = TMP / "kick.wav"
sr = 44100
with wave.open(str(wav), "wb") as w:
    w.setnchannels(1), w.setsampwidth(2), w.setframerate(sr)
    w.writeframes(b"".join(struct.pack("<h", int(20000 * math.sin(2 * math.pi * 60 * i / sr) * math.exp(-8 * ((i / sr * 124 / 60) % 1))))
                           for i in range(sr * 40)))
q = "http://127.0.0.1:8767/api/"
ask(q + "add", {"files": [str(wav)]})
ask(q + "analyze", {})
done = wait(lambda: (d := ask(q + "state")) and not d["busy"] and d["counts"]["analyzed"] == 1 and d, 240)
must(done and done["counts"]["failed"] == 0, "QueSet analyses a track")
before = wav.read_bytes()
serato = stand_in_serato()
must(wait(lambda: status()["serato"], 20), "Setwing sees Serato open")
must(wait(lambda: (ask(q + "write", {}) or {}).get("serato"), 10) and wav.read_bytes() == before, "cues aren't written while Serato is open")
serato.kill(), serato.wait()
must(wait(lambda: not status()["serato"], 20), "and sees it close")
must(wait(lambda: (ask(q + "write", {}) or {}).get("ok"), 20) and wait(lambda: wav.read_bytes() != before, 30), "then the cues are written")

# 4. A crashed part comes back, the others are left alone
segue = helpers("-m ai_dj")[0]
os.kill(helpers("main.py --web")[0], signal.SIGKILL)
must(wait(lambda: (s := status()) and running(s, "queset") and "started it again" in s["queset"]["note"], 90), "a crashed part restarts by itself")
must(segue in helpers("-m ai_dj"), "Segue wasn't touched")

# 5. The suite crashing leaves the parts running; the next one takes them over and keeps what they saved
suite.kill(), suite.wait()
time.sleep(2)
must(segue in helpers("-m ai_dj"), "Setwing crashing leaves its parts running")
end_all()
kept = DATA / "app" / "segue" / "segue-settings.json"
kept.write_text('{"follow_serato": false}')
(DATA / "app" / "installed.json").write_text('{"build": "older", "files": ["segue/gone.py"]}')
(DATA / "app" / "segue" / "gone.py").write_text("")

# 6. Opened like a person does: its own window
subprocess.run(["open", "-n", str(APP), "--args", "--port", "8791"], check=True)
must(wait(lambda: (s := status(8791)) and all(running(s, p) for p in parts), 180), "it opens from Finder, with its parts")
must(kept.read_text() == '{"follow_serato": false}' and not (DATA / "app" / "segue" / "gone.py").exists(),
     "a newer build brings its code and leaves saved settings alone")
main = next(pid for pid, cmd in processes() if cmd.startswith(str(EXE)) and "--port 8791" in cmd)
must(wait(lambda: any(w[0] == main and w[1] == 0 and w[2] >= 900 for w in windows()), 40), "Setwing has a window of its own")
ask("http://127.0.0.1:8791/api/crash-reports", {"on": False})
time.sleep(8)
shot(f"{'dev' if FX else 'beta'}-window")
for p in helpers():
    must(p == main or not any(w[0] == p and w[2] > 100 for w in windows()), f"part {p} shows no window")

# 6b. Live in its own window, in front of everything
must((ask("http://127.0.0.1:8791/api/live-window", {"open": True}) or {}).get("open"), "Pop out opens Live's window")
live = wait(lambda: next((w for w in windows() if w[0] in helpers("--window") and w[2] >= 250 and w[3] >= 150), None), 60)
must(live and live[1] > 0, f"Live's window stays in front of other windows {live}")
time.sleep(5)
shot(f"{'dev' if FX else 'beta'}-pop-out")
ask("http://127.0.0.1:8791/api/live-window", {"open": False})
must(wait(lambda: not helpers("--window"), 15), "and closes again")

# 7. Closing: asks while Serato is open (no answer keeps everything), just closes otherwise
quit_app = ["osascript", "-e", f'tell application "{APP}" to quit']
serato = stand_in_serato()
must(wait(lambda: status(8791)["serato"], 20), "Serato is open again")
asking = subprocess.Popen(quit_app, stderr=subprocess.PIPE)
box = wait(lambda: next((pid for pid, cmd in processes() if "display alert" in cmd and "Serato is open" in cmd), None), 20)
must(box, "it asks before closing while Serato is open")
must(wait(lambda: any(w[0] == box for w in windows()), 30), "and the question is on the screen")
time.sleep(1)
shot(f"{'dev' if FX else 'beta'}-question")
os.kill(box, signal.SIGKILL)
time.sleep(4)
must(main in helpers() and all(running(status(8791), p) for p in parts), "without a yes it stays open, and so do its parts")
asking.kill()
serato.kill(), serato.wait()
time.sleep(5)
subprocess.Popen(quit_app)
must(wait(lambda: main not in helpers(), 40), "with Serato closed it just closes")
must(wait(lambda: not helpers(), 15), "and nothing of Setwing is left running")

# 7b. Its red button does the same as Quit
subprocess.run(["open", "-n", str(APP), "--args", "--port", "8791"], check=True)
must(wait(lambda: (s := status(8791)) and all(running(s, p) for p in parts), 180), "it opens again")
time.sleep(3)
clicked = subprocess.run(["osascript", "-e", 'tell application "System Events" to click (first button of first window of (first process '
                          'whose unix id is %d) whose subrole is "AXCloseButton")' % next(
                              pid for pid, cmd in processes() if cmd.startswith(str(EXE)) and "--port 8791" in cmd)],
                         capture_output=True, text=True, timeout=60)
if clicked.returncode == 0:
    must(wait(lambda: not helpers(), 40), "the window's close button closes Setwing and its parts")
else:  # this machine doesn't let a program click: say so rather than count it
    print(f"::warning::the close button wasn't tried: {clicked.stderr.strip()}")
    end_all()
must(subprocess.run(["codesign", "--verify", "--deep", "--strict", str(APP)]).returncode == 0, "the app never changed itself")
print("All Setwing.app checks passed.")
