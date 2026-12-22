"""Crash reports from beta testers: when a part of DJ Suite crashes, a short report goes to DJ Suite's
maker.

Only after the tester says yes in the window, and never during a set: a report waits on the disk
until Serato is closed, then goes out in the background. Offline, it waits for the next time.

What's in a report is built up from known-safe pieces, never cut down from a log. Out of a crash's
traceback it takes the kind of error, and the names and line numbers in DJ Suite's own code. An
error's own words can hold a track's name or a folder, so they're only kept when they are one of
Python's standard messages (SAFE_MESSAGES). Everything else in the logs stays on the computer.

Reports go to Sentry, over its plain HTTP interface. SENTRY_DSN is the address to send to. It isn't
a secret: it can only add reports, not read any. If it's empty all of this is off, and DJ Suite
asks nothing and keeps nothing. Standard library only, like djsuite.py.

"Send feedback" goes the same way: what the tester wrote, and the contact they chose to give. Pressing
Send is the yes for that one message, whatever they answered about crash reports.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import queue
import re
import shutil
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

# https://<public key>@<host>/<project id>
SENTRY_DSN = "https://78dd79294fda8fd6e5c1f83827731864@o4512646120275968.ingest.us.sentry.io/4512646135087104"

FIRST_SEND = 60.0  # seconds after DJ Suite opens: never slow the start down
SEND_EVERY = 60.0  # seconds between two looks for a report to send
RETRY_AFTER = 3600.0  # seconds to wait after a report didn't get through
SAME_AGAIN = 24 * 3600.0  # the same crash is reported once in this many seconds
MAX_WAITING = 20  # reports kept on the disk; more are dropped
LOG_TAIL = 64_000  # bytes read from the end of a part's log
MAX_FRAMES = 40
MAX_FEEDBACK = 4096  # characters Sentry takes in one message

PARTS = {"segue": "Live and Sets", "fxbox": "FX", "queset": "Cues", "suite": "DJ Suite"}

# Python's own wording, with nothing in it but names from the code
_NAME = r"[A-Za-z_][\w.]*(?:\(\))?"
SAFE_MESSAGES = [re.compile(p) for p in (
    rf"'{_NAME}' object has no attribute '{_NAME}'",
    rf"module '{_NAME}' has no attribute '{_NAME}'",
    rf"'{_NAME}' object is not (callable|iterable|subscriptable)",
    rf"cannot unpack non-iterable {_NAME} object",
    rf"unsupported operand type\(s\) for \S{{1,3}}: '{_NAME}' and '{_NAME}'",
    rf"'\S{{1,2}}' not supported between instances of '{_NAME}' and '{_NAME}'",
    rf"{_NAME} missing \d+ required (positional|keyword-only) arguments?: '{_NAME}'",
    rf"{_NAME} takes \d+ positional arguments? but \d+ (was|were) given",
    rf"{_NAME} got an unexpected keyword argument '{_NAME}'",
    rf"name '{_NAME}' is not defined",
    rf"cannot access local variable '{_NAME}' where it is not associated with a value",
    rf"No module named '{_NAME}'",
    r"(list|tuple|string|deque|array|bytearray) index out of range",
    r"pop from (an )?empty (list|deque|set)",
    r"(float |integer )?(division|modulo)( or modulo)? by zero",
    r"maximum recursion depth exceeded[a-z ]*",
    r"dictionary changed size during iteration",
    r"can't start new thread",
    r"not enough values to unpack \(expected (at least )?\d+, got \d+\)",
    r"too many values to unpack \(expected \d+\)",
    r"Expecting value: line \d+ column \d+ \(char \d+\)",
)]
_ERRNO = re.compile(r"^\[(?:Errno|WinError) -?\d+\]")
_FRAME = re.compile(r'^\s+File "(.+?)", line (\d+)(?:,)? in (.+)$')
_TYPE = re.compile(r"^([A-Za-z_][\w.]*)(?::\s?(.*))?$")
_FUNC = re.compile(r"^[\w.<>]{1,100}$")
_RELATIVE = re.compile(r"^[A-Za-z_][\w./-]*\.pyw?$")
_HARD = re.compile(r"(Windows fatal exception: (?:code 0x[0-9a-fA-F]+|[a-z ]+)|Fatal Python error: [A-Z][A-Za-z ]+)$")


# ------------------------------------------------------------------ from a log to a safe report

def safe_message(msg: str) -> str:
    """An error's message if it can't hold anything of the tester's, else as much as is safe."""
    msg = msg.strip()
    if any(p.fullmatch(msg) for p in SAFE_MESSAGES):
        return msg
    code = _ERRNO.match(msg)
    return f"{code.group(0)} (rest left out)" if code else "(message left out)" if msg else ""


def safe_file(path: str, here: Path) -> str:
    """A code file's name inside DJ Suite ("segue/ai_dj/app.py") or a library ("lib/mido/ports.py").
    Any other place on the computer is only "(elsewhere)": its folders can carry a name."""
    p = path.replace("\\", "/")
    root = str(here).replace("\\", "/").rstrip("/") + "/"
    if p.lower().startswith(root.lower()):
        rest = p[len(root):]
    else:
        m = re.search(r"/(?:site-packages|_internal|[Ll]ib/python3\.\d+|Python3\d+/Lib)/(.+)$", p)
        rest = "lib/" + m.group(1).rsplit("site-packages/", 1)[-1] if m else p
        if _RELATIVE.match(rest) and not m and not (here / rest).is_file():
            rest = "lib/" + rest  # packed into DJ Suite.exe, and not a file of DJ Suite's own
    return rest if _RELATIVE.match(rest) and ".." not in rest else "(elsewhere)"


def _frame(m: re.Match, here: Path) -> dict:
    func = m.group(3).strip()
    file = safe_file(m.group(1), here)
    return {"filename": file, "lineno": int(m.group(2)), "function": func if _FUNC.match(func) else "?",
            "in_app": file != "(elsewhere)" and not file.startswith("lib/")}


def read_crash(text: str, here: Path) -> dict | None:
    """The last crash in a piece of log: {"type", "value", "frames"} (oldest call first), or None."""
    lines = text.splitlines()
    for i in range(len(lines) - 1, -1, -1):
        hard = _HARD.search(lines[i])
        if hard:  # faulthandler: a crash below Python, newest call first; the thread it happened in only
            frames, seen = [], False
            for line in lines[i + 1:]:
                if line.startswith(("Current thread", "Thread")):
                    if seen:
                        break
                    seen = line.startswith("Current thread")
                    continue
                m = _FRAME.match(line)
                if seen and m:
                    frames.append(_frame(m, here))
                elif seen and frames:
                    break
            return {"type": hard.group(1), "value": "", "frames": frames[:MAX_FRAMES][::-1]}
        if lines[i].endswith("Traceback (most recent call last):"):
            frames = []
            for line in lines[i + 1:]:
                m = _FRAME.match(line)
                if m:
                    frames.append(_frame(m, here))
                elif line[:1] not in (" ", "\t", ""):  # the first line that isn't indented names the error
                    t = _TYPE.match(line)
                    if not t:
                        return None
                    return {"type": t.group(1), "value": safe_message(t.group(2) or ""),
                            "frames": frames[-MAX_FRAMES:]}
    return None


def exit_code(code: int) -> str:
    """Windows' crash codes read best in hex: 0xC0000005 is an access violation."""
    return f"0x{code & 0xFFFFFFFF:08X}" if code > 255 or code < -255 else str(code)


def parse_dsn(dsn: str) -> tuple[str, str] | None:
    """(where to post, the public key), or None when the address isn't one."""
    try:
        u = urlsplit(dsn)
        project = u.path.strip("/")
        if u.scheme not in ("https", "http") or not (u.hostname and u.username and project.isdigit()):
            return None
        if u.scheme == "http" and u.hostname != "127.0.0.1":  # plain http only for the tests
            return None
        host = u.hostname + (f":{u.port}" if u.port else "")
    except ValueError:
        return None
    return f"{u.scheme}://{host}/api/{project}/envelope/", u.username


# ------------------------------------------------------------------ keeping and sending them

class Reporter:
    """Notices crashes, keeps their reports, and sends them once that's allowed and harmless.

    Everything slow happens on one background thread; what the suite calls only notes something.
    """

    def __init__(self, here: Path, version: str, build: str, app_dir: Path, settings: dict,
                 save: Callable[[dict], None], serato: Callable[[], bool],
                 log: Callable[[str], None] = print, dsn: str | None = None):
        self.here = Path(here)
        self.version, self.build = version, build
        self.dir = Path(app_dir) / "crash-reports"
        self.notes = Path(app_dir) / "feedback"  # apart from the reports: a "no" to those deletes them only
        self.logs = Path(app_dir) / "logs"
        self.settings, self.save, self.serato, self.log = settings, save, serato, log
        self.to = parse_dsn(os.environ.get("DJSUITE_CRASH_DSN", SENTRY_DSN) if dsn is None else dsn)
        self.jobs: queue.Queue = queue.Queue(maxsize=50)
        self.lock = threading.Lock()  # the reports on the disk
        self.sizes: dict[str, dict[Path, tuple[int, int]]] = {}  # part -> its logs when it started: length, file id
        self.not_before = time.time() + FIRST_SEND
        self.look = 0.0  # when to look for something to send next

    # -- the tester's choice
    def answer(self) -> bool | None:
        a = self.settings.get("crash_reports")
        return a if isinstance(a, bool) else None

    def status(self) -> dict:
        return {"available": bool(self.to), "on": self.answer() is True, "ask": bool(self.to) and self.answer() is None}

    def choose(self, on: bool) -> dict:
        self.settings["crash_reports"] = on
        if on:  # a random number, so ten reports from one tester don't look like ten testers
            self.settings.setdefault("crash_reports_id", uuid.uuid4().hex)
        else:
            self.settings.pop("crash_reports_id", None)
            with self.lock:
                shutil.rmtree(self.dir, ignore_errors=True)
        try:
            self.save(self.settings)
        except OSError as exc:
            self.log(f"saving settings: {exc}")
            return {"ok": False, "message": "Couldn't save that. It counts until DJ Suite closes.", **self.status()}
        return {"ok": True, **self.status()}

    # -- feedback
    def feedback(self, text: str, contact: str = "") -> dict:
        """The tester pressed Send: keep the message on the disk, for the background thread to send."""
        text, contact = text.strip(), contact.strip()[:200]
        if not self.to:
            return {"ok": False, "message": "Feedback is off in this copy."}
        if not text:
            return {"ok": False, "message": "Write something first."}
        if len(text) > MAX_FEEDBACK:
            return {"ok": False, "message": "That's too long. Make it a bit shorter."}
        if len(list(self.notes.glob("report-*.json"))) >= MAX_WAITING:
            return {"ok": False, "message": "Your earlier messages haven't gone out yet. Check the internet connection."}
        said = {"message": text, "source": "dj-suite"}
        if contact:
            said["contact_email" if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", contact) else "name"] = contact
        now = time.time()
        event = {
            "event_id": uuid.uuid4().hex, "timestamp": now, "platform": "python", "level": "info", "type": "feedback",
            "release": f"dj-suite@{self.version}", "environment": self.build, "tags": {"build": self.build},
            "contexts": {"feedback": said, "os": {"name": platform.system(), "version": platform.version()}},
        }
        try:
            self.notes.mkdir(parents=True, exist_ok=True)
            self._write(self.notes / f"report-{int(now * 1000)}-{event['event_id'][:8]}.json", event)
        except OSError as exc:
            self.log(f"saving feedback: {exc}")
            return {"ok": False, "message": "Couldn't save your message. Is the disk full?"}
        self.look = 0.0
        return {"ok": True, "message": "Thanks! It goes out once Serato is closed." if self.serato() else
                                       "Thanks! It's on its way."}

    # -- noticing a crash (called by the suite; never waits, never raises)
    def _log_sizes(self, part: str) -> dict[Path, tuple[int, int]]:
        files = [self.logs / f"{part}.log"]
        if part in ("fxbox", "segue"):  # these keep a log of their own too
            files.append(self.here / part / f"{part}.log")
        out = {}
        for f in files:
            try:
                st = f.stat()
                out[f] = (st.st_size, st.st_ino)
            except OSError:
                out[f] = (0, 0)
        return out

    def part_starts(self, part: str) -> None:
        if self.to:
            self.sizes[part] = self._log_sizes(part)

    def part_stopped(self, part: str, code: int) -> None:
        """A part stopped while DJ Suite was open. Code 0 is a part closing by itself: no crash."""
        if self.to and code and self.answer() is not False:
            self._note(("part", part, code, self.sizes.get(part, {}), self._log_sizes(part)))

    def suite_error(self, exc: BaseException) -> None:
        """Something unexpected inside DJ Suite itself."""
        if self.to and self.answer() is not False:
            self._note(("suite", "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))))

    def _note(self, job: tuple) -> None:
        try:
            self.jobs.put_nowait(job)
        except queue.Full:
            pass

    def _handle(self, job: tuple) -> None:
        if job[0] == "suite":
            crash = read_crash(job[1], self.here)
            if crash:
                self.keep("suite", crash)
            return
        _, part, code, before, after = job
        found = None
        for f, (end, file_id) in after.items():
            start, was = before.get(f, (0, 0))
            if start > end or was != file_id:
                start = 0  # the log was started afresh meanwhile (Segue does that every time it opens)
            try:
                with open(f, "rb") as h:
                    h.seek(max(start, end - LOG_TAIL))
                    text = h.read(min(LOG_TAIL, max(0, end - start))).decode("utf-8", "replace")
            except OSError:
                continue
            found = found or read_crash(text, self.here)
        # Python ends with 1 after an error. Any other code is a crash below Python, and an error
        # in the log from before it isn't the reason, unless it's that crash's own trace
        if found and (code == 1 or _HARD.fullmatch(found["type"])):
            self.keep(part, found, code)
        else:
            self.keep(part, {"type": "Stopped", "value": f"code {exit_code(code)}", "frames": []}, code)

    # -- the reports on the disk
    def keep(self, part: str, crash: dict, code: int | None = None) -> bool:
        """Write a report, unless the same crash was reported lately or enough are waiting."""
        where = [f"{f['filename']}:{f['function']}" for f in crash["frames"] if f["in_app"]][-3:]
        same = hashlib.sha256("|".join([self.version, part, crash["type"], crash["value"], *where]).encode()).hexdigest()
        with self.lock:
            if self.answer() is False:
                return False
            self.dir.mkdir(parents=True, exist_ok=True)
            now = time.time()
            seen = {k: t for k, t in self._read(self.dir / "seen.json").items()
                    if isinstance(t, (int, float)) and 0 <= now - t < SAME_AGAIN}
            if same in seen or len(self.waiting()) >= MAX_WAITING:
                return False
            tags = {"part": PARTS[part], "build": self.build, "serato_open": "yes" if self.serato() else "no"}
            if code is not None:
                tags["exit_code"] = exit_code(code)
            error: dict = {"type": crash["type"], "value": crash["value"]}
            if crash["frames"]:
                error["stacktrace"] = {"frames": crash["frames"]}
            event = {
                "event_id": uuid.uuid4().hex, "timestamp": now, "platform": "python", "level": "fatal",
                "release": f"dj-suite@{self.version}", "environment": self.build, "tags": tags,
                "contexts": {"os": {"name": platform.system(), "version": platform.version()}},
                "exception": {"values": [error]},
            }
            if not crash["frames"]:  # nothing to tell two of these apart by but the part and the code
                event["fingerprint"] = ["stopped", part, crash["value"]]
            self._write(self.dir / f"report-{int(now * 1000)}-{event['event_id'][:8]}.json", event)
            self._write(self.dir / "seen.json", {**seen, same: now})
        self.log(f"crash report kept for {part}: {crash['type']}")
        return True

    def waiting(self) -> list[Path]:
        return sorted(self.dir.glob("report-*.json"))

    @staticmethod
    def _read(f: Path) -> dict:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _write(f: Path, d: dict) -> None:
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
        os.replace(tmp, f)

    # -- sending
    def send_waiting(self) -> int:
        """Send what waits, while Serato is closed: feedback, and crash reports if the tester said yes
        to those. Returns how many went."""
        sent = 0
        if not self.to:
            return 0
        for f in [*sorted(self.notes.glob("report-*.json")), *self.waiting()]:
            if time.time() < self.not_before or self.serato():
                break
            if f.parent == self.dir and self.answer() is not True:
                break
            event = self._read(f)
            if event and not self._send(event):
                self.not_before = time.time() + RETRY_AFTER
                break
            with self.lock:
                f.unlink(missing_ok=True)
            sent += bool(event)
        if sent:
            self.log(f"sent {sent} report{'s' if sent > 1 else ''}")
        return sent

    def _send(self, event: dict) -> bool:
        """False: try again later. A report the server refuses for good counts as done."""
        url, key = self.to
        who = event.get("type") != "feedback" and self.settings.get("crash_reports_id")
        event = {**event, **({"user": {"id": who}} if who else {}),
                 # never look up the sender's IP address for this report
                 "sdk": {"name": "dj-suite", "version": self.version, "settings": {"infer_ip": "never"}}}
        body = b"\n".join(json.dumps(part).encode() for part in (
            {"event_id": event["event_id"]}, {"type": event.get("type", "event")}, event)) + b"\n"
        req = urllib.request.Request(url, data=body, method="POST", headers={
            "Content-Type": "application/x-sentry-envelope", "User-Agent": "dj-suite",
            "X-Sentry-Auth": f"Sentry sentry_version=7, sentry_client=dj-suite/{self.version}, sentry_key={key}"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                r.read(1000)
            return True
        except urllib.error.HTTPError as exc:
            self.log(f"crash report not taken: {exc.code}")
            return exc.code in (400, 413)  # this one report is no good: don't let it block the rest
        except Exception as exc:  # offline, most likely
            self.log(f"crash report waits: {type(exc).__name__}")
            return False

    # -- the background thread
    def run_forever(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                try:
                    self._handle(self.jobs.get(timeout=2.0))
                except queue.Empty:
                    pass
                if time.time() >= max(self.look, self.not_before):
                    self.look = time.time() + SEND_EVERY
                    self.send_waiting()
            except Exception as exc:  # reporting a crash must never cause one
                self.log(f"crash reports: {type(exc).__name__}: {exc}")
        self.finish()

    def finish(self) -> None:
        """Write down what was noted last, so it can go out next time."""
        while True:
            try:
                self._handle(self.jobs.get_nowait())
            except queue.Empty:
                return
            except Exception as exc:
                self.log(f"crash reports: {type(exc).__name__}: {exc}")
