"""Tests Setwing.app for real on a Mac (GitHub Actions runs this on every pull request):
    python installer/test_mac.py dist-mac/Setwing-Dev-mac-arm64.dmg [pictures folder]

What test-exe.ps1 does for Windows: the app from the download starts its parts inside itself, FX makes
a MIDI port another program can use, QueSet analyses a track, writing waits for Serato, a crashed part
comes back, the window opens, asks before closing while Serato is open, and closes the parts with it.
Only for a machine that is thrown away afterwards: it uses the real settings folders.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import plistlib
import signal
import sqlite3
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


LIBRARY = Path.home() / "Library" / "Application Support" / "Serato" / "Library" / "master.sqlite"
TRACKS = [("streaming://soundcloud/11", "Sugar (feat. Wynter)", "Flo Rida"),
          ("streaming://soundcloud/33", "Delilah x Food For The Soul", "halley"),
          ("streaming://soundcloud/44", "Delilah (pull me out of this)", "Fred again.."),
          ("Music/deja vu.mp3", "Déjà Vu", "Beyoncé")]
SCHEMA = """
CREATE TABLE space (id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE container (id INTEGER PRIMARY KEY, name TEXT, space_id INTEGER);
CREATE TABLE location_container (id INTEGER PRIMARY KEY, container_id INTEGER, location_id INTEGER);
CREATE TABLE asset (id INTEGER PRIMARY KEY, portable_id TEXT, name TEXT, artist TEXT);
CREATE TABLE container_asset (id INTEGER PRIMARY KEY, asset_id INTEGER, location_container_id INTEGER, list_order INTEGER);
CREATE TABLE assetlist_context (id INTEGER PRIMARY KEY, source_type INTEGER, filter_raw_text TEXT, is_active INTEGER);
CREATE TABLE selection_asset (selection_asset_id INTEGER PRIMARY KEY, assetlist_id INTEGER, asset_id INTEGER);
INSERT INTO space VALUES (3, 'Prepare');
INSERT INTO container VALUES (16, 'Prepare', 3);
INSERT INTO location_container VALUES (190, 16, 3);
INSERT INTO assetlist_context VALUES (1, 4, NULL, 1);
"""


def database(*question):
    c = sqlite3.connect(LIBRARY, timeout=5)
    try:
        with c:
            return c.execute(*question).fetchall()
    finally:
        c.close()


class Serato:
    """The stand-in that takes real key presses (stand_in_serato.m)."""
    exe = TMP / "keys" / "Serato DJ Pro.app" / "Contents" / "MacOS" / "Serato DJ Pro"

    def __init__(self):
        if not self.exe.exists():
            self.exe.parent.mkdir(parents=True)
            plist = {"CFBundleIdentifier": "test.standin", "CFBundleName": "Serato DJ Pro", "CFBundlePackageType": "APPL",
                     "CFBundleExecutable": "Serato DJ Pro"}
            (self.exe.parent.parent / "Info.plist").write_bytes(plistlib.dumps(plist))
            subprocess.run(["cc", "-fobjc-arc", "-framework", "Cocoa", "-lsqlite3", "-o", str(self.exe),
                            str(Path(__file__).with_name("stand_in_serato.m"))], check=True)
        self.log = TMP / f"serato-{time.time()}.log"
        self.log.write_text("")
        self.p = subprocess.Popen([str(self.exe), str(LIBRARY), str(self.log)])
        must(wait(lambda: "READY" in self.lines(), 30), "the stand-in for Serato is open")
        time.sleep(1)

    def lines(self):
        return self.log.read_text("utf-8").splitlines()

    def close(self):
        self.p.kill(), self.p.wait()


def find(what, track, **more):
    """What Live does when you click a track."""
    return (ask(f"http://127.0.0.1:8766/api/serato/{what}", {"title": track[1], "artist": track[2], **more}, 30) or {}).get("result")


def allow_keys():
    """Turns Setwing on under Accessibility, as a person would in System Settings. Only GitHub's Macs let a
    program do that; anywhere else this fails and the test stops."""
    said = subprocess.run(["codesign", "-d", "-r-", str(APP)], capture_output=True, text=True).stdout
    subprocess.run(["csreq", "-r=" + said.split("designated => ", 1)[1].strip(), "-b", str(TMP / "req")], check=True)
    sql = ("INSERT OR REPLACE INTO access (service, client, client_type, auth_value, auth_reason, auth_version, csreq, "
           "indirect_object_identifier, flags) VALUES ('kTCCServiceAccessibility', '%s', 0, 2, 4, 1, X'%s', 'UNUSED', 0);"
           % (info["CFBundleIdentifier"], (TMP / "req").read_bytes().hex()))
    subprocess.run(["sudo", "sqlite3", "/Library/Application Support/com.apple.TCC/TCC.db", sql], check=True)
    subprocess.run(["sudo", "killall", "tccd"], check=False)  # it reads that file only when it starts
    time.sleep(2)
    # What System Settings tells every program after a switch was changed
    subprocess.run(["osascript", "-l", "JavaScript", "-e", 'ObjC.import("Foundation"); $.NSDistributedNotificationCenter.defaultCenter'
                    '.postNotificationNameObjectUserInfoDeliverImmediately("com.apple.accessibility.api", $(), $(), true)'], check=False)


def keyboard(name):
    """Switches the Mac to another keyboard, by the name macOS has for it."""
    code = """import ctypes, sys
cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
hi = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
p = ctypes.c_void_p
cf.CFStringCreateWithCString.restype, cf.CFStringCreateWithCString.argtypes = p, [p, ctypes.c_char_p, ctypes.c_uint32]
cf.CFDictionaryCreate.restype, cf.CFDictionaryCreate.argtypes = p, [p, p, p, ctypes.c_long, p, p]
cf.CFArrayGetCount.restype, cf.CFArrayGetCount.argtypes = ctypes.c_long, [p]
cf.CFArrayGetValueAtIndex.restype, cf.CFArrayGetValueAtIndex.argtypes = p, [p, ctypes.c_long]
hi.TISCreateInputSourceList.restype, hi.TISCreateInputSourceList.argtypes = p, [p, ctypes.c_ubyte]
hi.TISEnableInputSource.argtypes = hi.TISSelectInputSource.argtypes = [p]
keys = (p * 1)(p.in_dll(hi, "kTISPropertyInputSourceID").value)
values = (p * 1)(cf.CFStringCreateWithCString(None, sys.argv[1].encode(), 0x08000100))
cb = [ctypes.addressof(ctypes.c_char.in_dll(cf, n)) for n in ("kCFTypeDictionaryKeyCallBacks", "kCFTypeDictionaryValueCallBacks")]
found = hi.TISCreateInputSourceList(cf.CFDictionaryCreate(None, keys, values, 1, *cb), 1)
if not found or not cf.CFArrayGetCount(found):
    sys.exit("no such keyboard")
one = cf.CFArrayGetValueAtIndex(found, 0)
sys.exit(hi.TISEnableInputSource(one) or hi.TISSelectInputSource(one))
"""
    return subprocess.run([sys.executable, "-c", code, name]).returncode == 0


def clipboard(text=None):
    env = {**os.environ, "LC_ALL": "en_US.UTF-8"}
    if text is None:
        return subprocess.run(["pbpaste"], capture_output=True, env=env).stdout.decode()
    subprocess.run(["pbcopy"], input=text.encode(), env=env, check=True)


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

# Serato's library, as the stand-in keeps it
LIBRARY.parent.mkdir(parents=True, exist_ok=True)
LIBRARY.unlink(missing_ok=True)
c = sqlite3.connect(LIBRARY)
c.executescript(SCHEMA)
c.executemany("INSERT INTO asset (portable_id, name, artist) VALUES (?, ?, ?)", TRACKS)
c.commit(), c.close()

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
    lights = mido.open_output(port_out)  # open until it's heard, as Serato's is
    lights.send(mido.Message("note_on", channel=0, note=1, velocity=127))
    log = DATA / "app" / "fxbox" / "fxbox.log"
    must(wait(lambda: "from Serato: 90 01 7F" in log.read_text("utf-8", "replace"), 10), "fxbox hears Serato's button lights")
    lights.close()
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

# 6c. Finding a track in Serato, with real key presses
sugar, remix, delilah, deja = TRACKS
must(find("find", sugar) == "no_serato", "without Serato, Find says so")
serato = Serato()
must(find("find", sugar) == "no_permission", "without the permission it presses nothing and says what to do")
time.sleep(2)
shot(f"{'dev' if FX else 'beta'}-permission")
must(not any(line.startswith("KEY") for line in serato.lines()), "really nothing")
allow_keys()
clipboard("what I copied, é")
got = wait(lambda: (r := find("find", deja)) != "no_permission" and r, 20)
if got == "reopen":  # this Mac tells only a program that starts afterwards, and Setwing says so
    print("  it says it has to be opened again first")
    end_all()
    subprocess.run(["open", "-n", str(APP), "--args", "--port", "8791"], check=True)
    must(wait(lambda: (s := status(8791)) and all(running(s, p) for p in parts), 180), "it opens again")
    main = next(pid for pid, cmd in processes() if cmd.startswith(str(EXE)) and "--port 8791" in cmd)
    got = find("find", deja)
must(got == "ok", f"with the permission, Find works ({got})")
must(wait(lambda: "SEARCH Beyoncé Déjà Vu" in serato.lines(), 5), f"Serato searched for the track {serato.lines()}")
must(wait(lambda: clipboard() == "what I copied, é", 5), "what was copied is back")
t0 = time.time()
must(find("load", sugar, deck=2) == "ok" and wait(lambda: "LOAD 2 " + sugar[1] in serato.lines(), 5), "Load puts it on deck 2")
print(f"  load took {time.time() - t0:.1f} s")
must(find("load", sugar, deck=1) == "ok" and wait(lambda: "LOAD 1 " + sugar[1] in serato.lines(), 5), "and on deck 1")
must(find("load", sugar, deck=3) != "ok", "there is no deck 3")
must(find("find", ("", "", "")) == "no_name", "a track with no name isn't searched")
must(find("clear", sugar) == "ok" and wait(lambda: "CLEARED" in serato.lines(), 5), "Clear empties the search")
for sig, where in ((signal.SIGUSR1, "in the Dock"), (signal.SIGUSR2, "hidden")):
    serato.p.send_signal(sig)
    time.sleep(2)
    n = serato.lines().count("SEARCH Flo Rida " + sugar[1])
    got = find("find", sugar)
    must(got == "ok" and wait(lambda: serato.lines().count("SEARCH Flo Rida " + sugar[1]) == n + 1, 5), f"Find with Serato {where} ({got})")
for name in ("French", "Dvorak", "Russian", "German"):  # on a French keyboard, A is where Q is: Command+Q quits Serato
    must(keyboard(f"com.apple.keylayout.{name}"), f"the keyboard is {name} now")
    time.sleep(1)
    n = len(serato.lines())
    got = find("find", delilah)
    must(got == "ok" and wait(lambda: "SEARCH Fred again.. " + delilah[1] in serato.lines()[n:], 5) and
         [x for x in serato.lines()[n:] if x.startswith("KEY")] == ["KEY cmd+f", "KEY cmd+a", "KEY cmd+v"],
         f"Find presses the right keys on it ({got}, {serato.lines()[n:]})")
must(keyboard("com.apple.keylayout.French"), "back to French for Add to Prepare")

# 6d. Add to Prepare, in order, and the right one when another remix comes first
sets = "http://127.0.0.1:8766/api/sets/"
saved = ask(sets + "save", {"set": {"segue_set": 1, "name": "Friday", "tracks": [
    {"title": t[1], "artist": t[2], "path": t[0]} for t in (delilah, sugar, deja)]}})
must(saved and saved.get("ok"), f"a set is saved {saved}")


def prepare():
    ask(sets + "prepare", {"id": saved["id"]})
    return wait(lambda: (v := ask("http://127.0.0.1:8766/api/prepare") or {}) and v.get("result") and not v["running"] and v, 60)


def prepared():
    return [r[0] for r in database("SELECT a.name FROM container_asset c JOIN asset a ON a.id = c.asset_id ORDER BY list_order")]


got = prepare()
must(got and got["result"] == "ok" and got["added"] == 3, f"Add to Prepare says it's done {got}")
must(prepared() == [delilah[1], sugar[1], deja[1]], f"and the right tracks are there, in order {prepared()}")
got = prepare()
must(got["added"] == 3 and len(prepared()) == 3, "a second time adds nothing twice")
database("DELETE FROM container_asset")
ask(sets + "prepare", {"id": saved["id"]})
must(wait(lambda: prepared(), 20), "it's adding")
subprocess.run(["open", "-a", "Finder"], check=True)  # you click something else halfway
got = wait(lambda: (v := ask("http://127.0.0.1:8766/api/prepare")) and not v["running"] and v, 30)
n = len(serato.lines())
time.sleep(2)
must(got and got["result"] == "switched_away" and len(serato.lines()) == n, f"switching away stops it {got}")
database("DELETE FROM container_asset")
ask(sets + "prepare", {"id": saved["id"]})
must(wait(lambda: prepared(), 20), "it's adding again")
must("QUIT" not in serato.lines(), "Serato was never told to quit")
serato.close()  # Serato crashes halfway
got = wait(lambda: (v := ask("http://127.0.0.1:8766/api/prepare")) and not v["running"] and v, 30)
must(got and got["result"] in ("switched_away", "no_serato"), f"Serato closing stops it {got}")
must(not any("Serato DJ Pro" in cmd and "keys" in cmd for _, cmd in processes()), "and Serato isn't opened again by itself")
must(running(status(8791), "segue"), "Live and Sets are fine after all that")
must(keyboard("com.apple.keylayout.US"), "the keyboard is back to normal")

# 6e. Controller buttons: this program plays the controller
try:
    import mido
    import rtmidi  # noqa: F401
except ImportError:
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "mido", "python-rtmidi"], check=True)
    import mido
serato = Serato()
ctl = "http://127.0.0.1:8766/api/controller"
deck = mido.open_output("DDJ-TEST", virtual=True)


def button(note, times=1):
    for _ in range(times):
        deck.send(mido.Message("note_on", channel=6, note=note, velocity=127))
        time.sleep(0.05)
        deck.send(mido.Message("note_on", channel=6, note=note, velocity=0))
        time.sleep(0.2)


def pressed(after):
    return [e["type"] for e in ask(f"{ctl}?after={after}", timeout=30)["events"] if e["type"] not in ("status", "learned")]


def listening():
    return any(p["name"].endswith("DDJ-TEST") and p["state"] == "listening" for p in ask(ctl + "?after=-1")["status"]["ports"])


ask(ctl + "/enable", {})
must(wait(listening, 40), f"it listens to the controller next to Serato {ask(ctl + '?after=-1')['status']['ports']}")
for action, note in (("find", 65), ("load1", 70)):
    ask(ctl + "/learn", {"action": action})
    button(note)
    must(wait(lambda: ask(ctl + "?after=-1")["status"]["buttons"][action], 5), f"a button is learned for {action}")
ask(ctl + "/learn", {"action": "next"})
deck.send(mido.Message("control_change", channel=6, control=64, value=1))
must(wait(lambda: "turn" in (ask(ctl + "?after=-1")["status"]["buttons"]["next"] or ""), 5), "and the browse knob")
seq = ask(ctl + "?after=-1")["seq"]
button(65), button(70), button(99)
deck.send(mido.Message("control_change", channel=6, control=64, value=1))
deck.send(mido.Message("sysex", data=[1, 2, 3, 65, 70]))
time.sleep(1)
new = pressed(seq)
must(new == ["find", "load1", "next"], f"the buttons do what was learned, and others nothing {new}")
deck.close()  # pulled out
must(wait(lambda: not any("DDJ-TEST" in p["name"] for p in ask(ctl + "?after=-1")["status"]["ports"]), 20), "pulling it out is noticed")
deck = mido.open_output("DDJ-TEST", virtual=True)
must(wait(listening, 40), "and it listens again once it's back")
seq = ask(ctl + "?after=-1")["seq"]
button(65)
must(wait(lambda: pressed(seq) == ["find"], 5), "with the same buttons")
serato.close()
must(wait(lambda: not listening(), 20), "without Serato it lets go of the controller")
ask(ctl + "/disable", {})
deck.close()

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

# 8. Updating: a download that's ready goes in before anything starts, and Setwing opens as the new one.
# (Getting the download from GitHub is in tests/test_update.py: this version isn't on there yet.)
ups = DATA / "updates"


def offer(name, data, sha=None):
    ups.mkdir(parents=True, exist_ok=True)
    (ups / name).write_bytes(data)
    (ups / "pending.json").write_text(json.dumps({"version": "99.0.0", "file": name, "sha256": sha or hashlib.sha256(data).hexdigest()}))


def open_it():
    """Opens Setwing and says whether it was replaced on the way."""
    was = APP.stat().st_ino
    subprocess.run(["open", "-n", str(APP), "--args"], check=True)
    time.sleep(3)
    must(wait(lambda: (s := status(8770)) and all(running(s, p) for p in parts), 240), "Setwing is open")
    return APP.stat().st_ino != was


def close_it():
    subprocess.run(quit_app, timeout=60)
    must(wait(lambda: not helpers(), 40), "and closes")


def tidy():
    return [f.name for f in APP.parent.iterdir()] == [APP.name] and not any("setwing-update" in m for m in
                                                                            subprocess.run(["mount"], capture_output=True, text=True).stdout.splitlines())


whole = DMG.read_bytes()
offer("Setwing-Dev-mac-bad.dmg", whole, sha="0" * 64)
must(not open_it() and not (ups / "Setwing-Dev-mac-bad.dmg").exists(), "a download that isn't what GitHub said is thrown away")
close_it()
offer("Setwing-Dev-mac-broken.dmg", whole[: len(whole) // 2])
must(not open_it() and wait(tidy, 20), "half a download changes nothing, and Setwing opens as it was")
close_it()
fake = TMP / "fake"
(fake / f"{NAME}.app" / "Contents").mkdir(parents=True)
(fake / f"{NAME}.app" / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.setwing.other"}))
subprocess.run(["hdiutil", "create", "-volname", "other", "-srcfolder", str(fake), "-format", "UDZO", str(TMP / "other.dmg")], check=True,
               stdout=subprocess.DEVNULL)
offer("Setwing-Dev-mac-other.dmg", (TMP / "other.dmg").read_bytes())
must(not open_it() and wait(tidy, 20), "another app isn't put in its place")
close_it()
APP.parent.chmod(0o555)
offer("Setwing-Dev-mac-good.dmg", whole)
must(not open_it(), "in a folder it can't write to, it stays as it is")
APP.parent.chmod(0o755)
serato = stand_in_serato()
must(wait(lambda: status(8770)["serato"], 20), "Serato opens")
answer = ask("http://127.0.0.1:8770/api/update/install", {}, 60) or {}
must(answer.get("ok") is False and "Close Serato first" in answer.get("message", ""), f"it never updates while Serato is open {answer}")
serato.kill(), serato.wait()
must(wait(lambda: not status(8770)["serato"], 20), "Serato closes")
was, first = APP.stat().st_ino, helpers()
answer = ask("http://127.0.0.1:8770/api/update/install", {}, 60) or {}
must(answer.get("ok"), f"Install now starts the update {answer}")
must(wait(lambda: APP.stat().st_ino != was if APP.is_dir() else None, 120), "the new Setwing is in its place")
must(wait(lambda: not set(first) & set(helpers()) and (s := status(8770)) and all(running(s, p) for p in parts), 240), "and opened again by itself, with its parts")
must(wait(tidy, 20) and subprocess.run(["codesign", "--verify", "--deep", "--strict", str(APP)]).returncode == 0, "whole, with nothing left behind")
must(kept.read_text() == '{"follow_serato": false}', "with the same settings")
print((ups / "install.log").read_text("utf-8", "replace"))
close_it()
print("All Setwing.app checks passed.")
