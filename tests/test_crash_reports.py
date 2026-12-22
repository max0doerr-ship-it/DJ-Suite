"""Crash reports: only after a yes, only while Serato is closed, and never anything of the tester's."""
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import crash_reports  # noqa: E402
import djsuite  # noqa: E402

HERE = Path(r"C:\Users\Dana Smith\AppData\Local\Programs\DJ Suite")
PRIVATE = ("Dana", "Smith", "Users", "Music", "Daft", "One More Time", "OneDrive")


def trace(last, file=r"C:\Users\Dana Smith\AppData\Local\Programs\DJ Suite\segue\ai_dj\app.py"):
    return ("2026-12-22 21:00:00 loaded Daft Punk - One More Time.mp3\n"
            "Traceback (most recent call last):\n"
            f'  File "{file}", line 12, in load\n'
            "    play('Daft Punk - One More Time')\n"
            "    ~~~~^^^^^^^\n"
            f"{last}\n")


@pytest.fixture
def server():
    got, answer = [], {"code": 200}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            got.append((self.path, dict(self.headers), self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(answer["code"])
            self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], got, answer
    srv.shutdown()
    srv.server_close()


def reporter(tmp_path, dsn="https://abc@example.com/1", serato=None, **settings):
    r = crash_reports.Reporter(tmp_path / "app", "9.9.9", "beta", tmp_path / "data", settings, lambda d: None,
                               lambda: bool(serato and serato[0]), log=lambda m: None, dsn=dsn)
    r.not_before = 0
    return r


def crash(tmp_path, r, text, part="segue", code=1):
    log = tmp_path / "data" / "logs" / f"{part}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a") as f:
        r.part_starts(part)
        f.write(text)
    r.part_stopped(part, code)
    r.finish()


@pytest.mark.parametrize("last", [
    r"FileNotFoundError: [Errno 2] No such file or directory: 'C:\\Users\\Dana Smith\\Music\\Daft Punk.mp3'",
    "KeyError: 'Daft Punk - One More Time'",
    "ValueError: can't read Daft Punk - One More Time",
    "RuntimeError: first line\nDaft Punk - One More Time",
    "AttributeError: 'Daft Punk' object has no attribute 'One More Time'",
    "IndexError: list index out of range (Daft Punk)",
])
def test_nothing_of_the_testers_gets_into_a_report(last):
    for file in (str(HERE / "x.py"), r"C:\Users\Dana Smith\Music\tool.py", "C:/Users/Dana Smith/OneDrive/a b.py",
                 str(HERE) + r"\segue\ai_dj\app.py"):
        got = json.dumps(crash_reports.read_crash(trace(last, file), HERE))
        assert not [w for w in PRIVATE if w in got], got


def test_what_a_report_keeps():
    c = crash_reports.read_crash(trace("AttributeError: 'NoneType' object has no attribute 'bpm'"), HERE)
    assert c == {"type": "AttributeError", "value": "'NoneType' object has no attribute 'bpm'", "frames": [
        {"filename": "segue/ai_dj/app.py", "lineno": 12, "function": "load", "in_app": True}]}
    assert crash_reports.read_crash(trace("PermissionError: [WinError 32] in use: 'x'"), HERE)["value"] == \
        "[WinError 32] (rest left out)"
    lib = crash_reports.safe_file(str(HERE) + r"\_internal\mido\ports.py", Path("/other"))
    assert lib == "lib/mido/ports.py"


def test_a_real_python_error_is_read(tmp_path):
    (tmp_path / "app").mkdir()
    r = reporter(tmp_path)
    r.here = Path(__file__).resolve().parent.parent
    try:
        [].pop()
    except IndexError as exc:
        r.suite_error(exc)
    r.finish()
    event = json.loads(r.waiting()[0].read_text())
    error = event["exception"]["values"][0]
    assert (error["type"], error["value"]) == ("IndexError", "pop from empty list")
    assert error["stacktrace"]["frames"][-1]["filename"] == "tests/test_crash_reports.py"


def test_a_hard_crash_is_read():
    text = ("Windows fatal exception: access violation\n\nThread 0x01 (most recent call first):\n"
            f'  File "{HERE}\\segue\\ai_dj\\other.py", line 1 in idle\n\nCurrent thread 0x02 (most recent call first):\n'
            f'  File "{HERE}\\segue\\ai_dj\\a.py", line 5 in inner\n  File "{HERE}\\segue\\ai_dj\\a.py", line 9 in outer\n')
    c = crash_reports.read_crash(text, HERE)
    assert c["type"] == "Windows fatal exception: access violation"
    assert [f["function"] for f in c["frames"]] == ["outer", "inner"]


def test_only_this_runs_error_counts(tmp_path):
    r = reporter(tmp_path)
    log = tmp_path / "data" / "logs" / "fxbox.log"
    log.parent.mkdir(parents=True)
    log.write_text(trace("KeyError: 'old'"))
    crash(tmp_path, r, "", "fxbox", 0xC0000005)
    (f,) = r.waiting()
    error = json.loads(f.read_text())["exception"]["values"][0]
    assert error == {"type": "Stopped", "value": "code 0xC0000005"}


def test_a_log_started_afresh_is_read_from_its_start(tmp_path):
    """Segue moves its log aside when it opens: the old one's length says nothing about the new one."""
    r = reporter(tmp_path)
    log = tmp_path / "app" / "segue" / "segue.log"
    log.parent.mkdir(parents=True)
    log.write_text("x" * 60)
    r.part_starts("segue")
    log.replace(log.with_name("segue-previous.log"))
    log.write_text("Library: 0 tracks\nWindows fatal exception: access violation\n\n"
                   "Current thread 0x02 (most recent call first):\n" + " " * 80)
    r.part_stopped("segue", 3)
    r.finish()
    event = json.loads(r.waiting()[0].read_text())
    assert event["exception"]["values"][0]["type"] == "Windows fatal exception: access violation"


def test_waits_for_a_yes_and_for_serato_to_close(tmp_path, server):
    port, got, _ = server
    serato = [True]
    r = reporter(tmp_path, f"http://key123@127.0.0.1:{port}/42", serato)
    crash(tmp_path, r, trace("ZeroDivisionError: division by zero"))
    assert r.status() == {"available": True, "on": False, "ask": True}
    assert r.send_waiting() == 0 and got == []  # not asked yet
    r.choose(True)
    assert r.send_waiting() == 0 and got == []  # playing
    serato[0] = False
    assert r.send_waiting() == 1 and r.waiting() == []
    path, headers, body = got[0]
    assert path == "/api/42/envelope/" and "sentry_key=key123" in headers["X-Sentry-Auth"]
    head, item, event = (json.loads(x) for x in body.splitlines())
    assert item == {"type": "event"} and head["event_id"] == event["event_id"]
    assert event["tags"] == {"part": "Live and Sets", "build": "beta", "serato_open": "yes", "exit_code": "1"}
    assert event["release"] == "dj-suite@9.9.9"
    assert not [w for w in PRIVATE if w.encode() in body]


def test_no_means_nothing_is_kept(tmp_path):
    r = reporter(tmp_path)
    crash(tmp_path, r, trace("ZeroDivisionError: division by zero"))
    assert r.waiting()
    r.choose(False)
    crash(tmp_path, r, trace("IndexError: list index out of range"))
    assert not r.dir.exists() and r.status()["ask"] is False and "crash_reports_id" not in r.settings


def test_offline_keeps_the_report_and_waits(tmp_path, server):
    port, got, answer = server
    r = reporter(tmp_path, f"http://k@127.0.0.1:{port}/1", crash_reports=True)
    crash(tmp_path, r, trace("ZeroDivisionError: division by zero"))
    answer["code"] = 429
    assert r.send_waiting() == 0 and len(r.waiting()) == 1
    answer["code"] = 200
    assert r.send_waiting() == 0 and len(got) == 1  # not again right away
    r.not_before = 0
    assert r.send_waiting() == 1


def test_the_same_crash_is_reported_once_a_day_and_the_pile_is_limited(tmp_path):
    r = reporter(tmp_path)
    for _ in range(4):
        crash(tmp_path, r, trace("ZeroDivisionError: division by zero"))
    assert len(r.waiting()) == 1
    for n in range(40):
        r.keep("segue", {"type": f"E{n}", "value": "", "frames": []})
    assert len(r.waiting()) == crash_reports.MAX_WAITING


def test_off_without_an_address(tmp_path):
    r = reporter(tmp_path, dsn="")
    crash(tmp_path, r, trace("ZeroDivisionError: division by zero"))
    assert r.status() == {"available": False, "on": False, "ask": False} and not r.dir.exists()


@pytest.mark.parametrize("dsn", ["", "x", "https://example.com/1", "https://k@example.com/x", "http://k@example.com/1",
                                 "https://k@example.com:bad/1"])
def test_a_bad_address_turns_it_off(dsn):
    assert crash_reports.parse_dsn(dsn) is None


def test_the_address_in_the_code_is_empty_or_good():
    assert crash_reports.SENTRY_DSN == "" or re.match("https://", crash_reports.SENTRY_DSN)
    assert crash_reports.SENTRY_DSN == "" or crash_reports.parse_dsn(crash_reports.SENTRY_DSN)


def test_the_suite_notes_a_crash_but_not_a_clean_stop(tmp_path):
    class Gone:
        def __init__(self, code):
            self.returncode = code

        def poll(self):
            return self.returncode

    s = djsuite.Suite(tmp_path / "s.json", 1, 2, 3)
    s.reporter = reporter(tmp_path)
    for code, closing in ((0, False), (1, True)):
        s.procs["segue"], s.closing = Gone(code), closing
        s.answered.add("segue")
        s._died("segue")
    s.reporter.finish()
    assert not s.reporter.waiting()
    s.procs["segue"], s.closing = Gone(1), False
    s.answered.add("segue")
    s._died("segue")
    s.reporter.finish()
    assert len(s.reporter.waiting()) == 1


def test_noting_a_crash_never_waits(tmp_path):
    r = reporter(tmp_path)
    start = time.time()
    for _ in range(200):  # more than fit: dropped, not waited for
        r.part_stopped("segue", 1)
    assert time.time() - start < 1


def test_feedback_goes_out_without_a_yes_to_crash_reports(tmp_path, server):
    port, got, _ = server
    serato = [True]
    r = reporter(tmp_path, f"http://k@127.0.0.1:{port}/1", serato)
    crash(tmp_path, r, trace("ZeroDivisionError: division by zero"))
    assert "once Serato is closed" in r.feedback("  Sets is slow \U0001f600 ", "dana@example.com")["message"]
    assert r.send_waiting() == 0 and got == []  # playing
    serato[0] = False
    assert r.send_waiting() == 1 and len(r.waiting()) == 1  # the crash report still waits for its own yes
    head, item, event = (json.loads(x) for x in got[0][2].splitlines())
    assert item == {"type": "feedback"} and "user" not in event
    assert event["contexts"]["feedback"] == {"message": "Sets is slow \U0001f600", "source": "dj-suite",
                                             "contact_email": "dana@example.com"}
    assert event["release"] == "dj-suite@9.9.9" and event["environment"] == "beta"
    assert r.answer() is None  # and it didn't change that answer


def test_feedback_survives_a_no_and_being_offline(tmp_path, server):
    port, got, answer = server
    r = reporter(tmp_path, f"http://k@127.0.0.1:{port}/1")
    assert r.feedback("hello", "Dana")["ok"]
    r.choose(False)
    answer["code"] = 503
    assert r.send_waiting() == 0
    answer["code"], r.not_before = 200, 0
    assert r.send_waiting() == 1
    assert json.loads(got[-1][2].splitlines()[2])["contexts"]["feedback"]["name"] == "Dana"


def test_feedback_that_cant_go_says_so(tmp_path):
    r = reporter(tmp_path)
    assert not r.feedback("  ")["ok"] and not r.feedback("x" * 5000)["ok"]
    assert not reporter(tmp_path, dsn="").feedback("hello")["ok"]
    assert all(r.feedback(f"n{n}")["ok"] for n in range(crash_reports.MAX_WAITING))
    assert not r.feedback("one more")["ok"]
    r2 = reporter(tmp_path / "b")
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "data").write_text("a file where the folder should be")
    assert not r2.feedback("hello")["ok"]
