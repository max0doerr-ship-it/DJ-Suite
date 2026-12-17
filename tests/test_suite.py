"""DJ Suite (suite/djsuite.py): finds the tools, tells them apart, and never stops one."""
import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import djsuite  # noqa: E402


@pytest.fixture(autouse=True)
def no_bundled_tools(tmp_path_factory, monkeypatch):
    """Most tests are about finding tools elsewhere: hide DJ Suite's own copies from them."""
    monkeypatch.setattr(djsuite, "BUNDLE", tmp_path_factory.mktemp("empty-bundle"))


def serve(answers):
    """A fake tool: GET path -> (code, body). Records every POST."""
    posts = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            code, body = answers.get(self.path.split("?")[0], (404, b"{}"))
            self.send_response(code)
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            posts.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, posts


def free_port():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    port = srv.server_address[1]
    srv.server_close()
    return port


@pytest.mark.parametrize("answers,expected", [
    ({"/api/whoami": (200, b'{"app": "segue"}')}, "segue"),
    ({"/api/whoami": (200, b'{"app": "fxbox"}')}, "fxbox"),
    ({"/api/status": (200, b'{"running": true}')}, "fxbox"),  # fxbox before 4.29
    ({"/api/state": (200, b'{"suggestions": []}')}, "segue"),  # Segue before 1.6
    ({}, "other"),
])
def test_tells_the_tools_apart(answers, expected):
    srv, _ = serve(answers)
    try:
        assert djsuite.who(srv.server_address[1]) == expected
    finally:
        srv.shutdown()
        srv.server_close()


def test_nothing_there():
    assert djsuite.who(free_port()) is None


def test_start_leaves_a_running_tool_alone(tmp_path, monkeypatch):
    srv, posts = serve({"/api/whoami": (200, b'{"app": "fxbox"}')})
    spawned = []
    monkeypatch.setattr(djsuite, "spawn", lambda *a, **k: spawned.append(a))
    try:
        s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=srv.server_address[1], queset_port=free_port())
        assert s.start("fxbox")["state"] == "running"
        s.autostart()
        assert all("hub.py" not in " ".join(a[0]) for a in spawned)  # fxbox wasn't started again
        assert posts == []  # never a quit, or anything else
    finally:
        srv.shutdown()
        srv.server_close()


def test_starts_a_stopped_tool_detached(tmp_path, monkeypatch):
    fx = tmp_path / "fxbox"
    fx.mkdir()
    (fx / "hub.py").write_text("")
    (fx / "fxbox.py").write_text("")
    spawned = []
    monkeypatch.setattr(djsuite, "spawn", lambda cmd, cwd, env=None: spawned.append((cmd, cwd)))
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=free_port())
    s.settings["fxbox_dir"] = str(fx)
    t = s.start("fxbox")
    assert t["state"] == "starting"
    assert spawned and spawned[0][0][1].endswith("hub.py") and "--no-browser" in spawned[0][0]
    s.start("fxbox")  # pressed twice: still one start
    assert len(spawned) == 1


def test_another_program_on_the_port_is_left_alone(tmp_path):
    srv, posts = serve({})
    try:
        s = djsuite.Suite(tmp_path / "s.json", segue_port=srv.server_address[1], fxbox_port=free_port(), queset_port=free_port())
        t = s.start("segue")
        assert t["state"] == "blocked"
        assert posts == []
    finally:
        srv.shutdown()
        srv.server_close()


def test_finds_queset_in_downloads(tmp_path, monkeypatch):
    exe = tmp_path / "Downloads" / "QueSet-windows" / "QueSet" / "QueSet.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    for v in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial", "LOCALAPPDATA"):
        monkeypatch.delenv(v, raising=False)
    assert djsuite.find_queset({}) == exe


def test_finds_fxbox_in_onedrive_ai_projects(tmp_path, monkeypatch):
    fx = tmp_path / "OneDrive" / "Desktop" / "AI PROJECTS" / "fxbox"
    fx.mkdir(parents=True)
    (fx / "hub.py").write_text("")
    (fx / "fxbox.py").write_text("")
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    for v in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        monkeypatch.delenv(v, raising=False)
    assert djsuite.find_fxbox({}) == fx


def test_page_and_api_only_for_this_computer(tmp_path):
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=free_port())
    srv = ThreadingHTTPServer(("127.0.0.1", 0), djsuite.make_handler(s))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        d = json.loads(urllib.request.urlopen(base + "/api/status", timeout=5).read())
        assert d["app"] == "djsuite" and d["segue"]["state"] in ("stopped", "missing")
        assert b"DJ Suite" in urllib.request.urlopen(base + "/", timeout=5).read()
        # another site's name pointed at 127.0.0.1
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(urllib.request.Request(base + "/api/status", headers={"Host": "evil.example"}), timeout=5)
        assert e.value.code == 403
        # a plain form post from a web page
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(urllib.request.Request(base + "/api/start", data=b"tool=fxbox", method="POST",
                                                          headers={"Content-Type": "application/x-www-form-urlencoded"}), timeout=5)
        assert e.value.code == 403
    finally:
        srv.shutdown()
        srv.server_close()


def test_pick_checks_what_was_picked(tmp_path, monkeypatch):
    s = djsuite.Suite(tmp_path / "s.json", queset_port=free_port())
    monkeypatch.setattr(djsuite, "ask_path", lambda what: str(tmp_path / "notes.txt"))
    assert not s.pick("queset")["ok"]
    exe = tmp_path / "QueSet.exe"
    exe.write_bytes(b"")
    monkeypatch.setattr(djsuite, "ask_path", lambda what: str(exe))
    assert s.pick("queset")["ok"]
    assert json.loads((tmp_path / "s.json").read_text())["queset_exe"] == str(exe)


def test_a_tool_that_dies_at_start_says_where_to_look(tmp_path, monkeypatch):
    fx = tmp_path / "fxbox"
    fx.mkdir()
    (fx / "hub.py").write_text("")
    (fx / "fxbox.py").write_text("")

    class Dead:
        returncode = 1

        def poll(self):
            return 1

    monkeypatch.setattr(djsuite, "spawn", lambda *a, **k: Dead())
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=free_port())
    s.settings["fxbox_dir"] = str(fx)
    s.start("fxbox")
    t = s.tool("fxbox")
    assert t["state"] == "stopped"
    assert "show errors" in t["note"]


def test_asks_who_only_once_per_newcomer(tmp_path, monkeypatch):
    srv, _ = serve({"/api/whoami": (200, b'{"app": "fxbox"}')})
    calls = []
    real = djsuite.who
    monkeypatch.setattr(djsuite, "who", lambda port, timeout=0.8: calls.append(port) or real(port, timeout))
    try:
        s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=srv.server_address[1], queset_port=free_port())
        for _ in range(5):
            assert s.tool("fxbox")["state"] == "running"
        assert calls == [srv.server_address[1]]
    finally:
        srv.shutdown()
        srv.server_close()
    assert s.tool("fxbox")["state"] in ("stopped", "missing")  # gone: forgotten, asked again next time


def slow_server(delay):
    """A tool that is there but slow to answer (busy, or still loading)."""
    import time as _t

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            _t.sleep(delay)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"app": "fxbox"}')

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_a_slow_tool_is_never_started_twice(tmp_path, monkeypatch):
    fx = tmp_path / "fxbox"
    fx.mkdir()
    (fx / "hub.py").write_text("")
    (fx / "fxbox.py").write_text("")
    spawned = []
    monkeypatch.setattr(djsuite, "spawn", lambda *a, **k: spawned.append(a))
    srv = slow_server(1.5)  # longer than the suite waits for an answer
    try:
        s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=srv.server_address[1], queset_port=free_port())
        s.settings["fxbox_dir"] = str(fx)
        assert s.tool("fxbox")["state"] == "starting"  # not "stopped": the page mustn't reload
        s.start("fxbox")
        s.autostart()
        assert not any("hub.py" in " ".join(a[0]) for a in spawned)
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_known_tool_that_is_slow_once_stays_running(tmp_path, monkeypatch):
    srv, _ = serve({"/api/whoami": (200, b'{"app": "fxbox"}')})
    try:
        s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=srv.server_address[1], queset_port=free_port())
        assert s.tool("fxbox")["state"] == "running"
        s.known.clear()  # as if the suite had to ask again, and fxbox was busy
        monkeypatch.setattr(djsuite, "who", lambda port, timeout=0.8: None)
        assert s.tool("fxbox")["state"] == "starting"
    finally:
        srv.shutdown()
        srv.server_close()


def test_whoami_that_isnt_json_falls_back_to_older_pages():
    srv, _ = serve({"/api/whoami": (200, b"<html>"), "/api/status": (200, b'{"running": true}')})
    try:
        assert djsuite.who(srv.server_address[1]) == "fxbox"
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_stranger_on_the_port_is_asked_again_later(tmp_path, monkeypatch):
    answers = {}
    srv, _ = serve(answers)
    try:
        s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=srv.server_address[1], queset_port=free_port())
        assert s.tool("fxbox")["state"] == "blocked"
        answers["/api/whoami"] = (200, b'{"app": "fxbox"}')  # fxbox took the port over between two looks
        assert s.tool("fxbox")["state"] == "blocked"  # not asked again straight away
        s.known_at[srv.server_address[1]] -= djsuite.RECHECK_OTHER + 1
        assert s.tool("fxbox")["state"] == "running"
    finally:
        srv.shutdown()
        srv.server_close()


# ---------------------------------------------------------------- 0.2.0: trying to break it

def suite_server(s):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), djsuite.make_handler(s))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def garbage_server(reply=b"\x00\x01 not a web server\r\n\r\n"):
    """Something on a tool's port that isn't a web page at all (a game, a MIDI bridge...)."""
    import socket as _s
    ls = _s.socket()
    ls.bind(("127.0.0.1", 0))
    ls.listen(8)

    def run():
        while True:
            try:
                c, _ = ls.accept()
            except OSError:
                return
            try:
                c.recv(1000)
                c.sendall(reply)
            except OSError:
                pass
            c.close()

    threading.Thread(target=run, daemon=True).start()
    return ls


def make_fxbox(tmp_path):
    fx = tmp_path / "fxbox"
    fx.mkdir()
    (fx / "hub.py").write_text("")
    (fx / "fxbox.py").write_text("")
    return fx


def test_a_program_that_isnt_a_web_server_is_blocked_not_a_crash(tmp_path):
    ls = garbage_server()
    try:
        port = ls.getsockname()[1]
        assert djsuite.who(port) == "other"
        s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=port, queset_port=free_port())
        srv, base = suite_server(s)
        try:
            d = json.loads(urllib.request.urlopen(base + "/api/status", timeout=5).read())
            assert d["fxbox"]["state"] == "blocked"
        finally:
            srv.shutdown()
            srv.server_close()
    finally:
        ls.close()


def test_a_system_proxy_never_hides_the_tools(monkeypatch):
    srv, _ = serve({"/api/whoami": (200, b'{"app": "segue"}')})
    for v in ("http_proxy", "HTTP_PROXY"):
        monkeypatch.setenv(v, f"http://127.0.0.1:{free_port()}")  # a proxy that isn't there
    for v in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(v, raising=False)
    try:
        assert djsuite.who(srv.server_address[1]) == "segue"
    finally:
        srv.shutdown()
        srv.server_close()


class Alive:
    """A tool the suite started that is still loading (Segue reading a big library)."""
    returncode = None

    def poll(self):
        return None


def test_a_slow_first_start_is_never_started_twice(tmp_path, monkeypatch):
    fx = make_fxbox(tmp_path)
    spawned = []
    monkeypatch.setattr(djsuite, "spawn", lambda *a, **k: spawned.append(a) or Alive())
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=free_port())
    s.settings["fxbox_dir"] = str(fx)
    s.start("fxbox")
    s.starting["fxbox"] -= 3600  # an hour later, still loading and not on its port yet
    t = s.tool("fxbox")
    assert t["state"] == "starting" and t["starting_for"] >= 3600
    s.start("fxbox")
    s.autostart()
    assert len(spawned) == 1  # a second copy would close the first one when it's ready


def test_a_tool_that_dies_after_the_grace_time_still_says_so(tmp_path, monkeypatch):
    fx = make_fxbox(tmp_path)
    proc = Alive()
    monkeypatch.setattr(djsuite, "spawn", lambda *a, **k: proc)
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=free_port())
    s.settings["fxbox_dir"] = str(fx)
    s.start("fxbox")
    s.starting["fxbox"] -= 600
    proc.poll = lambda: 1
    proc.returncode = 1
    t = s.tool("fxbox")
    assert t["state"] == "stopped" and "show errors" in t["note"]


def test_a_crash_inside_the_suite_is_an_answer_not_a_dead_window(tmp_path):
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=free_port())
    srv, base = suite_server(s)
    real = s.status
    s.status = lambda **k: 1 / 0
    try:
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(base + "/api/status", timeout=5)
        assert e.value.code == 500 and "message" in json.loads(e.value.read())
        s.status = real
        assert json.loads(urllib.request.urlopen(base + "/api/status", timeout=5).read())["app"] == "djsuite"
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.parametrize("length", ["-5", "abc", "99999999"])
def test_bad_lengths_are_refused_without_hanging(tmp_path, length):
    import http.client
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=free_port())
    srv, _ = suite_server(s)
    try:
        c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
        c.putrequest("POST", "/api/autostart")
        c.putheader("Content-Type", "application/json")
        c.putheader("Content-Length", length)
        c.endheaders()
        assert c.getresponse().status == 400
    finally:
        srv.shutdown()
        srv.server_close()


def test_one_connection_serves_many_polls(tmp_path):
    import http.client
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=free_port())
    srv, _ = suite_server(s)
    try:
        c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
        for _ in range(3):
            c.request("GET", "/api/status")
            r = c.getresponse()
            assert r.status == 200 and json.loads(r.read())["app"] == "djsuite"
        c.request("POST", "/api/autostart", body=b'{"on": false}', headers={"Content-Type": "application/json"})
        assert json.loads(c.getresponse().read())["ok"]
        c.request("GET", "/api/status")
        assert json.loads(c.getresponse().read())["autostart"] is False
    finally:
        srv.shutdown()
        srv.server_close()


def test_only_one_find_window_at_a_time(tmp_path, monkeypatch):
    s = djsuite.Suite(tmp_path / "s.json", queset_port=free_port())
    gate = threading.Event()
    monkeypatch.setattr(djsuite, "ask_path", lambda what: gate.wait(5) and "")
    t = threading.Thread(target=s.pick, args=("queset",))
    t.start()
    import time as _t
    _t.sleep(0.2)
    r = s.pick("fxbox")
    gate.set()
    t.join()
    assert not r["ok"] and "already open" in r["message"]


def test_picking_the_folder_around_fxbox_is_fine(tmp_path, monkeypatch):
    fx = make_fxbox(tmp_path)
    s = djsuite.Suite(tmp_path / "s.json", queset_port=free_port())
    monkeypatch.setattr(djsuite, "ask_path", lambda what: str(tmp_path))
    r = s.pick("fxbox")
    assert r["ok"] and s.settings["fxbox_dir"] == str(fx)


def test_a_stopped_tool_doesnt_search_the_disk_every_poll(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(djsuite, "find_fxbox", lambda st: calls.append(1) or None)
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=free_port())
    for _ in range(10):
        assert s.tool("fxbox")["state"] == "missing"
    assert len(calls) == 1


def test_looking_for_queset_never_holds_up_the_window(tmp_path, monkeypatch):
    import time as _t
    gate = threading.Event()
    monkeypatch.setattr(djsuite, "find_queset", lambda st: gate.wait(5) and None)
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=free_port())
    t0 = _t.time()
    d = s.status(look_for_queset=True)
    assert _t.time() - t0 < 2 and d["queset_window"]["looking"]
    assert "Still looking" in s.open_queset()["message"]
    gate.set()


def test_a_settings_file_that_cant_be_written_is_reported(tmp_path, monkeypatch):
    s = djsuite.Suite(tmp_path / "s.json", queset_port=free_port())

    def locked(*a, **k):
        raise PermissionError(13, "locked by OneDrive")
    monkeypatch.setattr(djsuite, "save_settings", locked)
    assert s.set_autostart(False)["ok"] is False


def test_sleeping_laptop_doesnt_close_the_suite(tmp_path):
    s = djsuite.Suite(tmp_path / "s.json", queset_port=free_port())
    now = 1_000_000.0
    s.last_ping = now - 3600  # the lid was closed for an hour
    assert not djsuite.window_gone(s, now, now - 3600)  # just woke up: give the window a chance
    assert not djsuite.window_gone(s, now + 2, now)
    assert djsuite.window_gone(s, now + djsuite.NO_PING_QUIT + 5, now + djsuite.NO_PING_QUIT + 3)


def test_port_taken_by_another_program_exits_cleanly(monkeypatch):
    monkeypatch.setenv("DJSUITE_NO_POPUP", "1")
    srv, _ = serve({})
    try:
        assert djsuite.main(["--port", str(srv.server_address[1]), "--no-window", "--no-autostart"]) == 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_opened_twice_shows_the_running_one(monkeypatch):
    srv, posts = serve({"/api/whoami": (200, b'{"app": "djsuite"}')})
    try:
        assert djsuite.main(["--port", str(srv.server_address[1]), "--no-window", "--no-autostart"]) == 0
        assert posts == []
    finally:
        srv.shutdown()
        srv.server_close()


def test_the_suite_has_no_way_to_stop_a_tool():
    """Live safety, checked in the code itself: nothing that quits, kills or ends a program."""
    import re
    here = Path(djsuite.__file__).parent
    for f in ("djsuite.py", "shell.html"):
        text = (here / f).read_text(encoding="utf-8").lower()
        for bad in (r"/api/quit", r"taskkill", r"\.terminate\(", r"\.kill\(", r"os\.kill", r"/api/restart",
                    r"terminateprocess", r"/api/stop"):
            assert not re.search(bad, text), (f, bad)


def test_something_else_grabbing_a_tools_port_between_looks_is_noticed(tmp_path, monkeypatch):
    answers = {"/api/whoami": (200, b'{"app": "segue"}')}
    srv, _ = serve(answers)
    try:
        s = djsuite.Suite(tmp_path / "s.json", segue_port=srv.server_address[1], fxbox_port=free_port(), queset_port=free_port())
        assert s.tool("segue")["state"] == "running"
        answers["/api/whoami"] = (200, b'{"app": "something"}')  # Segue crashed, a stranger took the port
        s.known_at[srv.server_address[1]] -= djsuite.RECHECK_KNOWN + 1
        assert s.tool("segue")["state"] == "blocked"
    finally:
        srv.shutdown()
        srv.server_close()


# ------------------------------------------------------------------ DJ Suite's own copies

def _bundle(root: Path) -> Path:
    (root / "segue" / "ai_dj").mkdir(parents=True)
    for f in ("__init__.py", "app.py"):
        (root / "segue" / "ai_dj" / f).write_text("")
    (root / "fxbox").mkdir()
    for f in ("hub.py", "fxbox.py"):
        (root / "fxbox" / f).write_text("")
    (root / "queset").mkdir()
    for f in ("main.py", "run_queset.bat"):
        (root / "queset" / f).write_text("")
    return root


def test_the_real_repo_carries_all_three_tools():
    root = Path(djsuite.__file__).resolve().parent
    assert djsuite.is_segue_dir(root / "segue")
    assert djsuite.is_fxbox_dir(root / "fxbox")
    assert (root / "queset" / "main.py").is_file() and (root / "queset" / "run_queset.bat").is_file()


def test_bundled_copies_come_first(tmp_path, monkeypatch):
    b = _bundle(tmp_path / "DJ Suite")
    monkeypatch.setattr(djsuite, "BUNDLE", b)
    other = tmp_path / "elsewhere" / "fxbox"
    other.mkdir(parents=True)
    (other / "hub.py").write_text("")
    (other / "fxbox.py").write_text("")
    st = {"fxbox_dir": str(other)}
    assert djsuite.find_segue(st) == b / "segue"
    assert djsuite.find_fxbox(st) == b / "fxbox"
    assert djsuite.find_other_fxbox(st) == other
    exe = b / "queset" / "dist" / "QueSet" / "QueSet.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    saved = tmp_path / "old" / "QueSet.exe"
    saved.parent.mkdir()
    saved.write_bytes(b"")
    assert djsuite.find_queset({"queset_exe": str(saved)}) == exe
    assert djsuite.queset_source() == b / "queset" / "run_queset.bat"


def test_bundled_fxbox_takes_the_old_settings_once(tmp_path):
    b = _bundle(tmp_path / "DJ Suite")
    old = tmp_path / "AI PROJECTS" / "fxbox"
    old.mkdir(parents=True)
    for f in ("hub.py", "fxbox.py"):
        (old / f).write_text("")
    (old / "settings.json").write_text('{"bpm": 128}')
    djsuite.bring_fxbox_settings(b / "fxbox", {"fxbox_dir": str(old)})
    assert (b / "fxbox" / "settings.json").read_text() == '{"bpm": 128}'
    assert (old / "settings.json").read_text() == '{"bpm": 128}'  # the old fxbox keeps its own
    (old / "settings.json").write_text('{"bpm": 90}')
    djsuite.bring_fxbox_settings(b / "fxbox", {"fxbox_dir": str(old)})
    assert (b / "fxbox" / "settings.json").read_text() == '{"bpm": 128}'  # never overwritten


def test_suite_starts_its_own_fxbox_and_segue(tmp_path, monkeypatch):
    b = _bundle(tmp_path / "DJ Suite")
    monkeypatch.setattr(djsuite, "BUNDLE", b)
    spawned = []
    monkeypatch.setattr(djsuite, "spawn", lambda cmd, cwd, env=None: spawned.append((cmd, cwd)) or _Alive())
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=free_port())
    s.start("fxbox")
    s.start("segue")
    assert [c for _, c in spawned] == [b / "fxbox", b / "segue"]
    assert str(b / "fxbox" / "hub.py") in spawned[0][0]


class _Alive:
    returncode = None

    def poll(self):
        return None


# ------------------------------------------------------------------ QueSet as a real tab

def test_tells_queset_apart():
    srv, _ = serve({"/api/whoami": (200, b'{"app": "queset"}')})
    try:
        assert djsuite.who(srv.server_address[1]) == "queset"
    finally:
        srv.shutdown()
        srv.server_close()


def test_cues_tab_shows_a_running_queset(tmp_path):
    srv, posts = serve({"/api/whoami": (200, b'{"app": "queset"}')})
    try:
        port = srv.server_address[1]
        s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=port)
        q = s.status()["queset"]
        assert q["state"] == "running" and q["url"] == f"http://127.0.0.1:{port}/?embed=1"
        assert s.start("queset")["state"] == "running" and posts == []  # a running QueSet is left alone
    finally:
        srv.shutdown()
        srv.server_close()


def _queset_code(b: Path) -> None:
    (b / "queset" / "queset").mkdir(parents=True, exist_ok=True)
    (b / "queset" / "queset" / "web.py").write_text("")


def test_how_queset_page_starts(tmp_path, monkeypatch):
    b = _bundle(tmp_path / "DJ Suite")
    monkeypatch.setattr(djsuite, "BUNDLE", b)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert djsuite.queset_page_cmd() is None  # a QueSet from before its page existed: only its window
    _queset_code(b)
    monkeypatch.setattr(djsuite, "_has_queset_parts", lambda: True)
    cmd, cwd, kind = djsuite.queset_page_cmd()
    assert kind == "python" and cwd == b / "queset" and cmd[1:3] == ["main.py", "--web"]
    assert "--no-browser" in cmd and str(djsuite.QUESET_PORT) in cmd
    venv = tmp_path / "local" / "QueSet" / "venv" / "Scripts"
    venv.mkdir(parents=True)
    (venv / "pythonw.exe").write_bytes(b"")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    assert djsuite.queset_page_cmd()[0][0] == str(venv / "pythonw.exe")  # QueSet's own Python first
    exe = b / "queset" / "dist" / "QueSet" / "QueSet.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    cmd, cwd, kind = djsuite.queset_page_cmd()
    assert kind == "exe" and cmd[:2] == [str(exe), "--web"]  # the built QueSet.exe before anything


def test_queset_first_run_setup_shows_and_keeps_starting(tmp_path, monkeypatch):
    b = _bundle(tmp_path / "DJ Suite")
    _queset_code(b)
    monkeypatch.setattr(djsuite, "BUNDLE", b)
    monkeypatch.setattr(djsuite, "queset_page_cmd", lambda: (["cmd.exe", "/c", "run_queset.bat", "--web"],
                                                             b / "queset", "setup"))
    spawned = []

    class Done:
        """The first-run launcher: busy setting up for minutes, then it starts QueSet and closes."""
        returncode = None

        def poll(self):
            return self.returncode

    monkeypatch.setattr(djsuite, "spawn", lambda cmd, cwd, env=None, console=False:
                        spawned.append(console) or Done())
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=free_port())
    s.start("queset")
    assert spawned == [True]  # the setup runs where Max can see it
    assert s.tool("queset")["state"] == "starting"
    s.starting["queset"] -= 600  # a long setup: the launcher finishes minutes after it started
    s.procs["queset"].returncode = 0
    t = s.tool("queset")
    assert t["state"] == "starting" and not s.note.get("queset")  # QueSet is on its way, not "closed"
    assert s.start("queset")["state"] == "starting" and spawned == [True]  # never a second copy


def test_queset_crash_says_where_to_look(tmp_path, monkeypatch):
    b = _bundle(tmp_path / "DJ Suite")
    _queset_code(b)
    monkeypatch.setattr(djsuite, "BUNDLE", b)
    monkeypatch.setattr(djsuite, "_has_queset_parts", lambda: True)

    class Crashed:
        returncode = 1

        def poll(self):
            return 1

    monkeypatch.setattr(djsuite, "spawn", lambda cmd, cwd, env=None, console=False: Crashed())
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=free_port())
    t = s.start("queset")
    assert t["state"] == "stopped" and "QueSet closed right after starting" in t["note"]


def test_autostart_leaves_queset_for_the_cues_tab(tmp_path, monkeypatch):
    started = []
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=free_port())
    monkeypatch.setattr(s, "start", lambda name: started.append(name))
    s.autostart()
    assert "queset" not in started  # QueSet starts when the Cues tab is opened, not with every suite start


def test_the_cues_tab_is_a_page_like_the_others():
    page = (Path(djsuite.__file__).resolve().parent / "shell.html").read_text(encoding="utf-8")
    assert 'id="queset-frame"' in page and 'id="queset-start"' in page
    assert "fromQs" in page  # Ctrl+1..4 inside QueSet's page switch tabs
    assert "never stops it" in page.lower() or "never stop" in page.lower()
