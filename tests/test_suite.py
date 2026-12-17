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
        s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=srv.server_address[1])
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
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port())
    s.settings["fxbox_dir"] = str(fx)
    t = s.start("fxbox")
    assert t["state"] == "starting"
    assert spawned and spawned[0][0][1].endswith("hub.py") and "--no-browser" in spawned[0][0]
    s.start("fxbox")  # pressed twice: still one start
    assert len(spawned) == 1


def test_another_program_on_the_port_is_left_alone(tmp_path):
    srv, posts = serve({})
    try:
        s = djsuite.Suite(tmp_path / "s.json", segue_port=srv.server_address[1], fxbox_port=free_port())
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
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port())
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
    s = djsuite.Suite(tmp_path / "s.json")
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
    s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=free_port())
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
        s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=srv.server_address[1])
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
        s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=srv.server_address[1])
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
        s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=srv.server_address[1])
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
        s = djsuite.Suite(tmp_path / "s.json", segue_port=free_port(), fxbox_port=srv.server_address[1])
        assert s.tool("fxbox")["state"] == "blocked"
        answers["/api/whoami"] = (200, b'{"app": "fxbox"}')  # fxbox took the port over between two looks
        assert s.tool("fxbox")["state"] == "blocked"  # not asked again straight away
        s.known_at[srv.server_address[1]] -= djsuite.RECHECK_OTHER + 1
        assert s.tool("fxbox")["state"] == "running"
    finally:
        srv.shutdown()
        srv.server_close()
