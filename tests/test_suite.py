"""Setwing (suite/djsuite.py): finds the tools, tells them apart, restarts a crashed one, and stops
one only when the app closes."""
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
import edition  # noqa: E402


@pytest.fixture(autouse=True)
def no_bundled_tools(tmp_path_factory, monkeypatch):
    """Most tests are about finding tools elsewhere: hide Setwing's own copies from them."""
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


def test_nothing_starts_once_the_window_is_gone(tmp_path, monkeypatch):
    """The window closed right after opening: parts still being started were left running."""
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=free_port())
    fx = make_fxbox(tmp_path)
    s.settings["fxbox_dir"] = str(fx)
    spawned = []
    monkeypatch.setattr(djsuite, "spawn", lambda *a, **k: spawned.append(a) or Alive())
    s.over = True
    s.closing = True
    s.autostart()
    assert spawned == [] and s.closing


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
        assert b"Setwing" in urllib.request.urlopen(base + "/", timeout=5).read()
        # another site's name pointed at 127.0.0.1
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(urllib.request.Request(base + "/api/status", headers={"Host": "evil.example"}), timeout=5)
        assert e.value.code == 403
        # a plain form post from a web page
        for ctype in ("application/x-www-form-urlencoded", "text/plain; x=application/json"):
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(urllib.request.Request(base + "/api/start", data=b"{}", method="POST",
                                                              headers={"Content-Type": ctype}), timeout=5)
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
    assert "FX closed right after starting" in t["note"] and "fxbox.log" in t["note"]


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
    assert t["state"] == "stopped" and "fxbox.log" in t["note"]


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
    srv, posts = serve({"/api/whoami": (200, b'{"app": "djsuite", "edition": "dev"}')})
    try:
        assert djsuite.main(["--port", str(srv.server_address[1]), "--no-window", "--no-autostart"]) == 0
        assert posts == []
    finally:
        srv.shutdown()
        srv.server_close()


def test_only_closing_the_app_stops_a_tool():
    """Live safety, checked in the code itself: the only code that quits or ends a tool is
    Suite.close_tools, and only closing the window (main) and Update call it. The page has no
    way to stop one. The one exception: parts the older app left behind, at the very first start,
    after a yes and only while Serato is closed (close_older). Live's own window isn't a tool:
    _end_live may end that one program, and only that one."""
    import ast
    import re
    here = Path(djsuite.__file__).parent
    page = (here / "shell.html").read_text(encoding="utf-8").lower()
    bad = (r"/api/quit", r"taskkill", r"\.terminate\(", r"\.kill\(", r"os\.kill", r"/api/restart",
           r"terminateprocess", r"/api/stop", r"close_tools")
    for b in bad:
        assert not re.search(b, page), ("shell.html", b)
    src = (here / "djsuite.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    callers, askers, rest = set(), {}, src
    for fn in ast.walk(tree):
        if isinstance(fn, ast.FunctionDef):
            for n in ast.walk(fn):
                if isinstance(n, ast.Name) and n.id in ("ask_to_quit", "close_older"):
                    askers.setdefault(n.id, set()).add(fn.name)
            if fn.name == "_end_live":
                touched = {n.attr for n in ast.walk(fn) if isinstance(n, ast.Attribute)
                           and isinstance(n.value, ast.Name) and n.value.id == "self"}
                assert touched == {"live"}, touched
            if fn.name in ("close_tools", "ask_to_quit", "_end_live"):
                rest = rest.replace(ast.get_source_segment(src, fn), "")
            elif any(isinstance(n, ast.Attribute) and n.attr == "close_tools" for n in ast.walk(fn)):
                callers.add(fn.name)
    for b in bad[:-1]:
        assert not re.search(b, rest.lower()), ("djsuite.py outside close_tools", b)
    # wind_up is main's own last step, apart because a Mac's Cmd+Q comes in through the window
    assert callers == {"main", "wind_up", "update_action"}, callers
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
    assert sum(isinstance(n, ast.FunctionDef) and n.name == "wind_up" for n in ast.walk(tree)) == 1
    assert any(isinstance(n, ast.FunctionDef) and n.name == "wind_up" for n in ast.walk(main))
    assert askers == {"ask_to_quit": {"close_tools", "close_older"}, "close_older": {"first_start"}}, askers


def tool_server(app, quit_answer=b"{}"):
    """A fake tool on a free port that answers whoami, and records quits."""
    quits = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"app": app}).encode())

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            quits.append((self.path, json.loads(self.rfile.read(n) or b"{}")))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(quit_answer)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, quits


class FakeProc:
    def __init__(self, code=None):
        self.returncode = code
        self.killed = False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if self.returncode is None:
            raise djsuite.subprocess.TimeoutExpired("x", timeout)
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9

    terminate = kill


def test_closing_asks_each_tool_to_quit_and_ends_a_helper_that_doesnt(tmp_path):
    fx, fxq = tool_server("fxbox")
    se, seq = tool_server("segue")
    try:
        s = djsuite.Suite(tmp_path / "s.json", segue_port=se.server_address[1], fxbox_port=fx.server_address[1],
                          queset_port=free_port())
        stuck = FakeProc()
        s.procs = {"fxbox": stuck}
        assert s.close_tools(wait=0.2) == ""
        assert fxq == [("/api/quit", {"app": "fxbox"})]  # fxbox only obeys its own Quit button's word
        assert seq and seq[0][0] == "/api/quit"
        assert stuck.killed and not s.procs
    finally:
        fx.shutdown()
        se.shutdown()


def test_a_part_gone_before_its_answer_is_out_doesnt_stop_the_closing(tmp_path):
    """QueSet starts closing before it answers: the headers can arrive and the answer never."""
    class Cut(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            body = b'{"app": "queset"}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            self.send_response(200)
            self.send_header("Content-Length", "12")
            self.end_headers()

    qs = ThreadingHTTPServer(("127.0.0.1", 0), Cut)
    threading.Thread(target=qs.serve_forever, daemon=True).start()
    seg, asked = tool_server("segue")
    try:
        s = djsuite.Suite(tmp_path / "s.json", segue_port=seg.server_address[1], fxbox_port=free_port(),
                          queset_port=qs.server_address[1])
        assert s.close_tools(wait=0.2) == ""
        assert asked, "Live and Sets were never asked to close"
    finally:
        qs.shutdown()
        seg.shutdown()


def test_queset_still_writing_holds_an_update_without_closing_anything(tmp_path):
    qs, qq = tool_server("queset", b'{"held": true}')
    fx, fxq = tool_server("fxbox")
    try:
        s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=fx.server_address[1],
                          queset_port=qs.server_address[1])
        msg = s.close_tools(wait=0.2, stop_if_held=True)
        assert "QueSet" in msg and qq and qq[0][1] == {"when_idle": True}
        assert fxq == []  # fxbox was left alone
        assert not s.closing
    finally:
        qs.shutdown()
        fx.shutdown()


def test_a_crashed_tool_restarts_by_itself_a_few_times_then_waits(tmp_path, monkeypatch):
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=free_port())
    started = []
    monkeypatch.setattr(s, "start", lambda name: started.append(name) or {"state": "starting"})
    for i in range(djsuite.RESTARTS + 1):
        s.procs["fxbox"] = FakeProc(1)  # it ran, then crashed
        s.answered.add("fxbox")
        assert s.check_crashes() == (["fxbox"] if i < djsuite.RESTARTS else [])
    assert started == ["fxbox"] * djsuite.RESTARTS
    assert "stopped restarting" in s.note["fxbox"]
    monkeypatch.undo()
    assert s.tool("fxbox")["gave_up"]
    # The page starts stopped parts by itself, but not one Setwing gave up on: only Try again does
    real = []
    monkeypatch.setattr(s, "start", lambda name: real.append(name) or {"state": "starting"})
    srv, base = suite_server(s)
    try:
        for body in ({"tool": "fxbox", "auto": True}, {"tool": "fxbox"}):
            req = urllib.request.Request(base + "/api/start", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=5).read()
    finally:
        srv.shutdown()
        srv.server_close()
    assert real == ["fxbox"]


def test_a_tool_that_quits_on_purpose_or_while_closing_is_not_restarted(tmp_path, monkeypatch):
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=free_port())
    started = []
    monkeypatch.setattr(s, "start", lambda name: started.append(name) or {})
    s.procs["fxbox"] = FakeProc(0)  # its own Quit button
    s.answered.add("fxbox")
    s.procs["segue"] = FakeProc(1)
    s.answered.add("segue")
    s.closing = True
    s.check_crashes()
    assert started == [] and not s.procs


def test_a_healthy_tool_is_never_touched_by_the_watcher(tmp_path, monkeypatch):
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=free_port())
    monkeypatch.setattr(s, "start", lambda name: pytest.fail("restarted a healthy tool"))
    p = FakeProc(None)
    s.procs["segue"] = p
    s.answered.add("segue")
    assert s.check_crashes() == []
    assert s.procs["segue"] is p and not p.killed


def test_close_asks_only_while_serato_is_open_and_a_tool_runs(tmp_path, monkeypatch):
    fx, _ = tool_server("fxbox")
    try:
        s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=fx.server_address[1],
                          queset_port=free_port())
        monkeypatch.setattr(djsuite, "running_programs", lambda: set())
        assert djsuite.close_question(s) == ""
        monkeypatch.setattr(djsuite, "running_programs", lambda: {"serato dj pro.exe"})
        q = djsuite.close_question(s)
        assert "Serato is open" in q and "fxbox" in q
        s.quit.set()  # closing for an update: never asks
        assert djsuite.close_question(s) == ""
    finally:
        fx.shutdown()
    s2 = djsuite.Suite(tmp_path / "s2.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=free_port())
    assert djsuite.close_question(s2) == ""  # nothing running: nothing to lose


def test_update_needs_serato_closed_and_then_closes_the_tools(tmp_path, monkeypatch):
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=free_port())

    class U:
        def status(self):
            return {"state": "ready"}

        def install(self, py):
            return {"ok": False, "message": "test"}

    s.updater = U()
    closed = []
    monkeypatch.setattr(s, "close_tools", lambda **k: closed.append(k) or "")
    monkeypatch.setattr(djsuite, "running_programs", lambda: {"serato dj pro.exe"})
    r = s.update_action("install")
    assert not r["ok"] and "Serato" in r["message"] and closed == []
    monkeypatch.setattr(djsuite, "running_programs", lambda: set())
    s.update_action("install")
    assert closed == [{"stop_if_held": True}]


def test_dj_suite_exe_runs_the_tools_itself(monkeypatch):
    monkeypatch.setattr(djsuite, "FROZEN", True)
    monkeypatch.setattr(djsuite.sys, "executable", "C:/Setwing/Setwing.exe")
    assert djsuite.tool_python() == ["C:/Setwing/Setwing.exe"]


def test_dj_suite_exe_runs_quesets_page_from_its_code(tmp_path, monkeypatch):
    q = tmp_path / "queset"
    (q / "queset").mkdir(parents=True)
    (q / "main.py").write_text("")
    (q / "queset" / "web.py").write_text("")
    monkeypatch.setattr(djsuite, "BUNDLE", tmp_path)
    monkeypatch.setattr(djsuite, "FROZEN", True)
    monkeypatch.setattr(djsuite.sys, "executable", "Setwing.exe")
    cmd, folder, kind = djsuite.queset_page_cmd()
    assert cmd[:2] == ["Setwing.exe", "main.py"] and "--web" in cmd and folder == q and kind == "python"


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


# ------------------------------------------------------------------ Setwing's own copies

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
    b = _bundle(tmp_path / "Setwing")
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
    b = _bundle(tmp_path / "Setwing")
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
    b = _bundle(tmp_path / "Setwing")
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
    b = _bundle(tmp_path / "Setwing")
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
    b = _bundle(tmp_path / "Setwing")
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
    b = _bundle(tmp_path / "Setwing")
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
    assert t["state"] == "stopped" and "Cues closed right after starting" in t["note"]


def test_every_part_starts_with_dj_suite_fxbox_first(tmp_path, monkeypatch):
    """One app: nothing to launch. Every tab's part starts when Setwing opens, whatever an old
    "Start tools with the suite" setting said; fxbox first, since Serato needs its MIDI port."""
    started = []
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port(), queset_port=free_port())
    s.settings["autostart"] = False
    monkeypatch.setattr(s, "start", lambda name: started.append(name))
    s.autostart()
    assert started == ["fxbox", "segue", "queset"]


def test_queset_never_closes_itself_inside_dj_suite(tmp_path, monkeypatch):
    q = tmp_path / "queset"
    (q / "queset").mkdir(parents=True)
    (q / "main.py").write_text("")
    (q / "queset" / "web.py").write_text("")
    monkeypatch.setattr(djsuite, "BUNDLE", tmp_path)
    monkeypatch.setattr(djsuite, "_has_queset_parts", lambda: True)
    cmd, _, _ = djsuite.queset_page_cmd()
    assert "--stay" in cmd


def test_the_window_never_names_a_tool_or_asks_to_launch_one():
    """The tabs are parts of one app: no Start buttons, no switch, no Segue/fxbox/QueSet on screen."""
    import re
    page = (Path(djsuite.__file__).resolve().parent / "shell.html").read_text(encoding="utf-8")
    body = re.sub(r"<script>.*</script>", "", page, flags=re.S)
    visible = re.sub(r"<[^>]+>", " ", re.sub(r"<style>.*</style>", "", body, flags=re.S))
    for word in ("Segue", "fxbox", "QueSet", "Start tools", "Start "):
        assert word not in visible, word
    assert 'id="autostart"' not in page
    words = re.search(r"const WORDS = \{.*?\n\};", page, flags=re.S).group(0)
    assert not re.search(r"Segue|fxbox|QueSet", words.replace('"segue"', "").replace('an older Segue', ''))  # an old stand-alone Segue on the port is another program


def test_the_cues_tab_is_a_page_like_the_others():
    page = (Path(djsuite.__file__).resolve().parent / "shell.html").read_text(encoding="utf-8")
    assert 'id="queset-frame"' in page
    assert "fromQs" in page  # Ctrl+1..4 inside QueSet's page switch tabs


def test_dj_suite_exe_acts_as_python_for_the_tools():
    import djsuite_exe as x
    assert x.python_args([]) is None  # Setwing itself
    assert x.python_args(["--no-window", "--port", "8790"]) is None
    assert x.python_args(["-m", "ai_dj", "--headless"]) == ("module", "ai_dj", ["--headless"])
    assert x.python_args(["C:/Setwing/fxbox/hub.py", "--no-browser"]) == ("script", "C:/Setwing/fxbox/hub.py", ["--no-browser"])
    assert x.python_args(["-u", "tests.py"]) == ("script", "tests.py", [])  # fxbox's own self-test
    assert x.python_args(["-X", "utf8", "main.py", "--web"]) == ("script", "main.py", ["--web"])
    assert x.python_args(["-c", "print(1)", "a"]) == ("code", "print(1)", ["a"])


def test_dj_suite_exe_runs_a_script_like_python(tmp_path, monkeypatch):
    import djsuite_exe as x
    (tmp_path / "helper_mod.py").write_text("VALUE = 7\n")
    (tmp_path / "tool.py").write_text(
        "import sys, helper_mod\n"
        "open(sys.argv[1], 'w').write(str(helper_mod.VALUE) + ' ' + __name__)\n"
        "sys.exit(3)\n")
    out = tmp_path / "out.txt"
    monkeypatch.setattr(sys, "argv", list(sys.argv))
    monkeypatch.setattr(sys, "path", list(sys.path))
    assert x.run_python("script", str(tmp_path / "tool.py"), [str(out)]) == 3
    assert out.read_text() == "7 __main__"  # its own folder is importable, and it runs as __main__


@pytest.mark.parametrize("name", ["fxbox", "segue"])
def test_a_part_that_cant_start_leaves_its_error_in_the_log_the_window_names(tmp_path, monkeypatch, name):
    """The window says "Details: ...": the error has to be in that file."""
    monkeypatch.setattr(djsuite, "FROZEN", True)
    monkeypatch.setattr(djsuite, "APP_DIR", tmp_path / "appdata" / edition.FOLDERS[edition.EDITION])
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    (tmp_path / "ai_dj").mkdir()
    # Like Segue, which moves its output to a log of its own first
    broken = "import sys\nsys.stdout = sys.stderr = open('own.log', 'w')\n" if name == "segue" else ""
    for f in ("hub.py", "ai_dj/__main__.py"):
        (tmp_path / f).write_text(broken + "raise RuntimeError('no such luck')\n")
    exe = [sys.executable, str(Path(djsuite.__file__).parent / "djsuite_exe.py")]  # stands in for Setwing.exe
    p = djsuite.spawn([*exe, *(["hub.py"] if name == "fxbox" else ["-m", "ai_dj"])], tmp_path)
    assert p.wait(30) == 1
    log = Path(djsuite.where_errors(name).removeprefix("Details: "))
    assert "no such luck" in log.read_text(encoding="utf-8")


def test_every_library_the_tools_import_is_packed_into_the_exe():
    """installer/exe_imports.py lists what fxbox, Segue and QueSet import; it must follow their code."""
    import subprocess
    root = Path(djsuite.__file__).parent
    r = subprocess.run([sys.executable, str(root / "installer" / "exe_deps.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    text = (root / "installer" / "exe_imports.py").read_text()
    for lib in ("import numpy", "import scipy", "import sounddevice", "import mido", "import av", "import mutagen",
                "import tkinter", "import aalink", "import webview"):
        assert lib in text, lib
    for own in ("import ai_dj", "import queset", "import hub", "import lpd8"):
        assert own not in text, own  # the tools' own code runs from their folders, never from the exe


# ------------------------------------------------------------------ Dev and Beta

@pytest.fixture
def beta(monkeypatch):
    monkeypatch.setattr(edition, "EDITION", "beta")
    monkeypatch.setattr(djsuite, "BUILD", "beta")
    monkeypatch.setattr(djsuite, "APP_NAME", "Setwing Beta")
    monkeypatch.setattr(djsuite, "TOOLS", ("segue", "queset"))


def test_which_build_a_folder_is(tmp_path):
    (tmp_path / "edition.txt").write_text("beta\r\n")
    assert edition.read(tmp_path) == "beta"
    (tmp_path / "edition.txt").write_text("dev")
    assert edition.read(tmp_path) == "dev"
    (tmp_path / "edition.txt").unlink()
    assert edition.read(tmp_path) == "beta"  # no FX in it: it must never take Dev's updates
    (tmp_path / "fxbox").mkdir()
    assert edition.read(tmp_path) == "dev"


def test_beta_never_touches_fx(tmp_path, monkeypatch, beta):
    fx, posts = serve({"/api/whoami": (200, b'{"app": "fxbox"}')})
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=fx.server_address[1], queset_port=free_port())
    started = []
    monkeypatch.setattr(s, "start", lambda name: started.append(name))
    s.autostart()
    s.close_tools(wait=0.1)
    assert started == ["segue", "queset"] and posts == []
    assert s.status()["fxbox"] == {"state": "later"}
    page = djsuite.shell_page().decode()
    assert 'data-edition="beta" data-fx="later"' in page and "<title>Setwing Beta</title>" in page
    fx.shutdown()


@pytest.mark.parametrize("answer,name", [
    (b'{"app": "djsuite", "edition": "dev"}', "Setwing Dev is open"),
    (b'{"app": "djsuite"}', "DJ Suite is open"),  # 0.5.4 and before
])
def test_the_other_build_open_is_said_and_left_alone(monkeypatch, beta, answer, name):
    srv, posts = serve({"/api/whoami": (200, answer)})
    said = []
    monkeypatch.setattr(djsuite, "_cant_start", lambda m: said.append(m) or 1)
    monkeypatch.setattr(djsuite, "show_existing", lambda url: said.append("shown"))
    assert djsuite.main(["--port", str(srv.server_address[1])]) == 1
    assert len(said) == 1 and said[0].startswith(name) and posts == []
    srv.shutdown()


def test_a_part_the_other_build_left_running_is_never_taken_over(monkeypatch, beta):
    srv, posts = serve({"/api/whoami": (200, b'{"app": "queset", "edition": "dev"}')})
    for p in ("FXBOX_PORT", "SEGUE_PORT"):
        monkeypatch.setattr(djsuite, p, free_port())
    monkeypatch.setattr(djsuite, "QUESET_PORT", srv.server_address[1])
    assert "Setwing Dev is still finishing" in djsuite.parts_of_other() and posts == []
    monkeypatch.setattr(edition, "EDITION", "dev")
    assert djsuite.parts_of_other() == ""  # its own part from before: picked up, as always
    srv.shutdown()


def _old_suite(tmp_path, monkeypatch):
    for v in ("APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(v, str(tmp_path / v))
    files = {"APPDATA/DJ Suite/settings.json": "old", "APPDATA/DJ Suite/window/EBWebView/Default/Local Storage/1.log": "tab",
             "APPDATA/DJ Suite/window/EBWebView/Default/Cache/big": "no", "APPDATA/QueSet/backups/run-1.json": "undo",
             "APPDATA/QueSet/cache/t.json.gz": "analysis", "LOCALAPPDATA/Programs/DJ Suite/segue/sets/fri.segue-set.json": "set",
             "LOCALAPPDATA/Programs/DJ Suite/segue/ai_dj/app.py": "old code", "LOCALAPPDATA/Programs/DJ Suite/fxbox/settings.json": "pads"}
    for f, text in files.items():
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text(text)
    monkeypatch.setattr(djsuite, "FROZEN", True)
    monkeypatch.setattr(djsuite, "HERE", tmp_path / "new")
    monkeypatch.setattr(djsuite, "APP_DIR", tmp_path / "APPDATA" / "DJ Suite Dev")
    monkeypatch.setattr(djsuite, "LOG", tmp_path / "log")
    for p in ("FXBOX_PORT", "SEGUE_PORT", "QUESET_PORT"):
        monkeypatch.setattr(djsuite, p, free_port())
    return files


def test_the_first_start_copies_everything_of_the_older_dj_suite_once(tmp_path, monkeypatch):
    files = _old_suite(tmp_path, monkeypatch)
    own, new = tmp_path / "APPDATA" / "DJ Suite Dev", tmp_path / "new"
    (new / "fxbox").mkdir(parents=True)
    assert djsuite.first_start() == ""
    for t in threading.enumerate():
        if t.name == "copy-cache":
            t.join(10)
    assert (own / "settings.json").read_text() == "old"
    assert (own / "window/EBWebView/Default/Local Storage/1.log").read_text() == "tab"
    assert not (own / "window/EBWebView/Default/Cache").exists()
    assert (own / "QueSet/backups/run-1.json").read_text() == "undo"
    assert (own / "QueSet/cache/t.json.gz").read_text() == "analysis"
    assert (new / "segue/sets/fri.segue-set.json").read_text() == "set"
    assert (new / "fxbox/settings.json").read_text() == "pads"
    assert not (new / "segue/ai_dj").exists()  # settings only, never old code
    assert all((tmp_path / f).read_text() == text for f, text in files.items())  # the old one is as it was
    (new / "fxbox/settings.json").unlink()
    djsuite.first_start()
    assert not (new / "fxbox/settings.json").exists()  # once


def test_the_first_start_waits_for_the_older_dj_suite_and_never_overwrites(tmp_path, monkeypatch):
    _old_suite(tmp_path, monkeypatch)
    srv, posts = serve({"/api/whoami": (200, b'{"app": "segue"}')})
    monkeypatch.setattr(djsuite, "SEGUE_PORT", srv.server_address[1])
    monkeypatch.setattr(djsuite, "ask_yes_no", lambda q: False)
    assert "still running" in djsuite.first_start() and posts == []
    monkeypatch.setattr(djsuite, "ask_yes_no", lambda q: True)
    monkeypatch.setattr(djsuite, "running_programs", lambda: {"serato dj pro.exe"})
    assert "Serato is open" in djsuite.first_start() and posts == []  # never while Serato is open
    assert not (tmp_path / "new").exists()
    srv.shutdown()
    monkeypatch.setattr(djsuite, "SEGUE_PORT", free_port())
    (tmp_path / "new/fxbox").mkdir(parents=True)
    (tmp_path / "new/fxbox/settings.json").write_text("mine")
    assert djsuite.first_start() == ""
    assert (tmp_path / "new/fxbox/settings.json").read_text() == "mine"


def test_a_part_the_older_app_left_behind_closes_after_a_yes(tmp_path, monkeypatch):
    """Its window is gone, so nobody can close it: that must not keep the new app from opening."""
    _old_suite(tmp_path, monkeypatch)
    srv, posts = serve({"/api/whoami": (200, b'{"app": "segue"}'), "/api/quit": (200, b"{}")})
    monkeypatch.setattr(djsuite, "SEGUE_PORT", srv.server_address[1])
    monkeypatch.setattr(djsuite, "CLOSE_OLDER_WAIT", 0.5)
    asked = []
    monkeypatch.setattr(djsuite, "ask_yes_no", lambda q: asked.append(q) or True)
    assert "Restart your computer" in djsuite.first_start() and len(posts) == 1  # it didn't close
    assert "Live and Sets" in asked[0] and not (tmp_path / "new").exists()
    quit_ = djsuite.ask_to_quit
    monkeypatch.setattr(djsuite, "ask_to_quit", lambda n, p: (quit_(n, p), srv.shutdown(), srv.server_close())[0])
    assert djsuite.first_start() == "" and (tmp_path / "new/segue/sets").is_dir()


def test_another_program_on_a_port_doesnt_look_like_the_older_app(tmp_path, monkeypatch):
    _old_suite(tmp_path, monkeypatch)
    srv, posts = serve({"/": (200, b"hello")})
    monkeypatch.setattr(djsuite, "SEGUE_PORT", srv.server_address[1])
    assert djsuite.first_start() == "" and posts == []
    srv.shutdown()


def test_beta_leaves_the_older_fx_settings_where_they_are(tmp_path, monkeypatch, beta):
    _old_suite(tmp_path, monkeypatch)
    djsuite.first_start()
    assert (tmp_path / "new/segue/sets").is_dir() and not (tmp_path / "new/fxbox").exists()


def test_each_build_keeps_its_own_cue_settings(tmp_path, monkeypatch):
    p = djsuite.spawn([sys.executable, "-c", "import os; open('env', 'w').write(os.environ['QUESET_DATA'] + '|' + os.environ['DJSUITE_EDITION'])"], tmp_path)
    assert p.wait(20) == 0
    assert (tmp_path / "env").read_text() == f"{djsuite.APP_DIR / 'QueSet'}|dev"


def test_beta_packs_nothing_only_fx_needs(tmp_path):
    import subprocess
    root = Path(djsuite.__file__).parent
    out = tmp_path / "exe_imports.py"
    subprocess.run([sys.executable, str(root / "installer" / "exe_deps.py"), "--beta", str(out)], check=True)
    text = out.read_text()
    assert "import av" in text and "import mutagen" in text and "import tkinter" in text
    for lib in ("aalink", "sounddevice", "mido", "rtmidi"):
        assert lib not in text, lib


def test_dev_keeps_the_settings_folder_it_had_as_dj_suite_dev(monkeypatch, tmp_path):
    """The new name must not cost Max their settings: only the name people see changed."""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(edition, "EDITION", "dev")
    assert edition.data_dir() == tmp_path / "DJ Suite Dev" and edition.NAMES["dev"] == "Setwing Dev"
    monkeypatch.setattr(edition, "EDITION", "beta")
    assert edition.data_dir() == tmp_path / "Setwing Beta"


def test_the_crash_report_question_picks_nothing_for_you():
    """Big, in the middle (Max: "too easily missable"), but both answers look alike."""
    page = (Path(djsuite.__file__).parent / "shell.html").read_text(encoding="utf-8")
    ask = page[page.index('id="rep"'):page.index('id="menu"')]
    assert 'role="dialog"' in ask and "btn main" not in ask and "autofocus" not in ask
    assert '<button class="btn" id="rep-yes">' in ask and '<button class="btn" id="rep-no">' in ask


# ---------------------------------------------------------------- Live's own window, in front of Serato

SERATO = {"serato dj pro.exe", "explorer.exe"}


@pytest.fixture
def live(tmp_path, monkeypatch):
    """A Suite whose Segue answers, with the window's process and the running programs faked."""
    se, quits = tool_server("segue")
    s = djsuite.Suite(tmp_path / "s.json", segue_port=se.server_address[1], fxbox_port=free_port(),
                      queset_port=free_port())
    folder = tmp_path / "segue"
    folder.mkdir()
    s.live_can, s.url, s.opened, s.quits, s.names, s.where = True, "http://127.0.0.1:1", [], quits, {"explorer.exe"}, folder
    monkeypatch.setattr(s, "folder", lambda name: folder)
    monkeypatch.setattr(s, "programs", lambda: s.names)
    monkeypatch.setattr(djsuite.mac, "MAC", False)  # how it goes on Windows, wherever the tests run
    monkeypatch.setattr(djsuite, "spawn", lambda cmd, cwd, env=None, **k: s.opened.append((cmd, env)) or FakeProc())
    yield s
    se.shutdown()
    se.server_close()


def test_live_waits_for_the_pop_out_button_on_a_mac(live, monkeypatch):
    monkeypatch.setattr(djsuite.mac, "MAC", True)
    live.names = {"serato dj pro"}
    live.follow_serato()
    assert not live.opened
    assert live.live_window(True)["open"]


def test_live_pops_out_with_serato_and_closes_with_it(live):
    live.follow_serato()
    assert not live.opened  # no Serato yet
    live.names = SERATO
    live.follow_serato()
    live.follow_serato()
    (cmd, env), = live.opened  # once
    assert "--window" in cmd and "--from-serato" in cmd  # Serato keeps the keyboard
    assert env["DJSUITE_RUN"] == live.run
    window = live.live
    live.names = {"explorer.exe"}
    live.follow_serato()
    assert not window.killed  # one odd look isn't enough
    live.names = set()  # nor is Windows not answering
    live.follow_serato()
    assert not window.killed
    live.names = {"explorer.exe"}
    live.follow_serato()
    assert window.killed and not live.live_open()
    live.names = SERATO  # Serato again: so does Live
    live.follow_serato()
    assert len(live.opened) == 2
    assert live.quits == [] and live.procs == {}  # Segue itself was never touched


def test_live_closed_by_hand_stays_closed_and_a_crash_brings_it_back(live):
    live.names = SERATO
    live.follow_serato()
    live.live.returncode = 0  # its own X
    live.follow_serato()
    live.follow_serato()
    assert len(live.opened) == 1
    assert live.live_window(True)["open"]  # Pop out
    assert "--from-serato" not in live.opened[-1][0]
    for _ in range(djsuite.RESTARTS + 2):
        if live.live:
            live.live.returncode = 1
        live.follow_serato()
    assert len(live.opened) == 2 + djsuite.RESTARTS
    assert "keeps stopping" in live.live_note
    assert live.quits == []


def test_live_window_switch_off_and_not_while_closing(live):
    (live.where / "segue-settings.json").write_text('{"follow_serato": false}')
    live.names = SERATO
    live.follow_serato()
    assert not live.opened
    assert live.live_window(True)["open"]  # the button still works
    window = live.live
    live.close_tools(wait=0.1)
    assert window.killed
    assert not live.live_window(True)["ok"] and len(live.opened) == 1


def test_live_window_button(live):
    srv, base = suite_server(live)

    def post(body):
        req = urllib.request.Request(base + "/api/live-window", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(req, timeout=5).read())
    try:
        assert post({"open": True})["open"] is True
        s = json.loads(urllib.request.urlopen(base + "/api/status", timeout=20).read())
        assert s["live_window"] == {"can": True, "open": True, "note": ""}
        assert post({"open": False})["open"] is False
        with pytest.raises(urllib.error.HTTPError):
            post({"open": "yes"})
        assert json.loads(urllib.request.urlopen(base + "/api/whoami", timeout=5).read())["run"] == live.run
    finally:
        srv.shutdown()
        srv.server_close()


def test_feedback_opens_the_form_in_the_browser():
    page = (Path(djsuite.__file__).parent / "shell.html").read_text(encoding="utf-8")
    link = page[page.index('<a class="chip" id="feedback"'):].split(">", 1)[0]
    assert 'href="https://docs.google.com/forms/' in link and 'target="_blank"' in link


def test_the_window_opens_without_looking_the_computers_name_up(monkeypatch):
    """That lookup takes half a minute on some Macs, and nothing answers meanwhile."""
    def asked(*a):
        raise AssertionError("looked the name up")
    monkeypatch.setattr("socket.getfqdn", asked)
    djsuite._Server(("127.0.0.1", 0), None).server_close()
