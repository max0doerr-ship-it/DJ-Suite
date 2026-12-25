"""Setwing's updater: finds a new version, downloads it only when asked, checks it, and installs
it only while no tool is running. Never stops anything."""
import hashlib
import json
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import djsuite  # noqa: E402
import suite_update  # noqa: E402

SETUP = b"MZ fake setup " * 5000


def fake_github(tag="v0.9.0", body=SETUP, digest=None, assets=True, size=None, setup="Setwing-Beta-Setup.exe", dev=()):
    """A stand-in for GitHub: the latest release, and its setup file."""
    state = {"hits": 0}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            state["hits"] += 1
            base = f"http://127.0.0.1:{self.server.server_address[1]}"
            if "/releases?" in self.path:  # the whole list, newest first: Dev looks through it
                out = json.dumps([{"tag_name": t, "html_url": "", "draft": False, "assets": [
                    {"name": n, "size": len(body), "browser_download_url": base + "/setup.exe"}]}
                    for t, n in [(tag, setup), *dev]]).encode()
            elif self.path.endswith("/releases/latest"):
                rel = {"tag_name": tag, "html_url": "https://github.com/x/releases/tag/" + tag, "assets": []}
                if assets:
                    rel["assets"].append({
                        "name": setup, "size": len(body) if size is None else size,
                        "browser_download_url": base + "/setup.exe",
                        "digest": digest if digest is not None else "sha256:" + hashlib.sha256(body).hexdigest()})
                out = json.dumps(rel).encode()
            elif self.path == "/setup.exe":
                out = body
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, state


@pytest.fixture
def gh():
    made = []

    def make(**kw):
        srv, state = fake_github(**kw)
        made.append(srv)
        return f"http://127.0.0.1:{srv.server_address[1]}", state

    yield make
    for s in made:
        s.shutdown()
        s.server_close()


def updater(tmp_path, api, busy="", version="0.4.0", build="beta"):
    here = tmp_path / "Setwing"
    here.mkdir(exist_ok=True)
    u = suite_update.Updater(here, version, tmp_path / "appdata", lambda thorough: busy, api=api,
                             windows=True, log=lambda m: None, build=build)
    u.downloads_from = api
    return u


def wait_for(u, *states, timeout=10):
    end = time.time() + timeout
    while u.state not in states and time.time() < end:
        time.sleep(0.02)
    return u.state


def test_versions_compare_as_numbers():
    assert suite_update.newer("v0.10.0", "0.9.9")
    assert suite_update.newer("1.0", "0.99.1")
    assert not suite_update.newer("v0.4.0", "0.4.0")
    assert not suite_update.newer("0.3.9", "0.4.0")


def test_a_developer_checkout_never_updates(tmp_path):
    (tmp_path / "Setwing" / ".git").mkdir(parents=True)
    u = updater(tmp_path, "http://127.0.0.1:9")
    assert u.state == "off"
    assert u.check()["state"] == "off"


def test_off_outside_windows(tmp_path):
    u = suite_update.Updater(tmp_path, "0.4.0", tmp_path / "a", lambda t: "", windows=False, log=lambda m: None)
    assert u.state == "off"


def test_a_mac_gets_its_own_download_and_replaces_the_app(tmp_path, gh, monkeypatch):
    monkeypatch.setattr(suite_update.platform, "machine", lambda: "arm64")
    app = tmp_path / "Applications" / "Setwing Beta.app"
    app.mkdir(parents=True)
    done, busy = [], [""]
    monkeypatch.setattr(suite_update.mac, "install_update", lambda dmg, to, log: done.append((dmg.name, to)))

    def mac_updater(api):
        u = suite_update.Updater(tmp_path, "0.4.0", tmp_path / "appdata", lambda thorough: busy[0], api=api,
                                 windows=False, log=lambda m: None, build="beta", mac_app=app)
        u.downloads_from = api
        return u
    assert mac_updater(gh()[0]).check()["state"] == "up_to_date"  # a release with Windows' setup only
    assert mac_updater(gh(setup="Setwing-Beta-mac-x86_64.dmg")[0]).check()["state"] == "up_to_date"  # the other kind of Mac
    u = mac_updater(gh(setup="Setwing-Beta-mac-arm64.dmg")[0])
    assert u.check()["state"] == "available"
    u.download()
    assert wait_for(u, "ready", "failed") == "ready"
    busy[0] = "Serato is open."
    assert not u.install("")["ok"] and not done
    busy[0] = ""
    assert u.install("")["ok"] and done == [("Setwing-Beta-mac-arm64-0.9.0.dmg", app)]


@pytest.mark.parametrize("where, says", [("/Volumes/Setwing Beta/Setwing Beta.app", "Applications"),
                                         ("/private/var/folders/x/AppTranslocation/1/d/Setwing Beta.app", "Applications"),
                                         ("/nowhere/Setwing Beta.app", "can't write"), (None, "can't update itself")])
def test_a_mac_app_that_cant_be_replaced_says_why(where, says):
    assert says in suite_update.mac.cant_replace(Path(where) if where else None)


def test_finds_a_newer_version_but_downloads_nothing_by_itself(tmp_path, gh):
    api, hits = gh(tag="v0.9.0")
    u = updater(tmp_path, api)
    st = u.check()
    assert st["state"] == "available" and st["latest"] == "0.9.0" and st["page"].endswith("v0.9.0")
    assert hits["hits"] == 1  # only the question, no download
    assert not (tmp_path / "appdata" / "updates").exists()


@pytest.mark.parametrize("kw", [dict(tag="v0.4.0"), dict(tag="v0.3.0"), dict(assets=False)])
def test_same_older_or_no_setup_is_up_to_date(tmp_path, gh, kw):
    api, _ = gh(**kw)
    assert updater(tmp_path, api).check()["state"] == "up_to_date"


def test_offline_is_quiet(tmp_path):
    u = updater(tmp_path, "http://127.0.0.1:9")
    st = u.check()
    assert st["state"] == "offline" and st["message"] == ""


def test_download_checks_the_file_then_it_is_ready(tmp_path, gh):
    api, _ = gh()
    u = updater(tmp_path, api)
    u.check()
    u.download()
    assert wait_for(u, "ready", "failed") == "ready", u.message
    ver, f = u.pending()
    assert ver == "0.9.0" and f.read_bytes() == SETUP
    # it survives a restart of the suite: the next start knows it's ready
    again = updater(tmp_path, api)
    assert again.state == "ready" and again.latest == "0.9.0"


def test_a_download_that_doesnt_match_github_is_thrown_away(tmp_path, gh):
    api, _ = gh(digest="sha256:" + "0" * 64)
    u = updater(tmp_path, api)
    u.check()
    u.download()
    assert wait_for(u, "ready", "failed") == "failed"
    assert "checksum" in u.message
    assert u.pending() is None
    assert not list((tmp_path / "appdata" / "updates").glob("DJ-Suite-Setup-*"))


def test_a_short_download_is_thrown_away(tmp_path, gh):
    api, _ = gh(size=len(SETUP) + 10, digest="")
    u = updater(tmp_path, api)
    u.check()
    u.download()
    assert wait_for(u, "ready", "failed") == "failed"
    assert u.pending() is None


def test_downloads_only_from_github(tmp_path, gh):
    api, _ = gh()
    u = updater(tmp_path, api)
    u.downloads_from = "https://github.com/"
    u.check()
    u.download()
    assert wait_for(u, "ready", "failed") == "failed"
    assert "github.com" in u.message


def test_a_tampered_download_is_never_run(tmp_path, gh, monkeypatch):
    api, _ = gh()
    u = updater(tmp_path, api)
    u.check()
    u.download()
    wait_for(u, "ready", "failed")
    u.pending()[1].write_bytes(b"something else")
    ran = []
    monkeypatch.setattr(suite_update.subprocess, "Popen", lambda *a, **k: ran.append(a))
    assert not u.install("pythonw.exe")["ok"]
    assert not ran


def test_installed_versions_are_tidied_away(tmp_path, gh):
    api, _ = gh()
    u = updater(tmp_path, api)
    u.check()
    u.download()
    wait_for(u, "ready", "failed")
    newer_copy = updater(tmp_path, api, version="0.9.0")  # the setup ran: this is 0.9.0 now
    assert newer_copy.state == "idle"
    assert not list((tmp_path / "appdata" / "updates").glob("DJ-Suite-Setup-*"))


def test_never_installs_while_a_tool_is_running(tmp_path, gh, monkeypatch):
    api, _ = gh()
    u = updater(tmp_path, api, busy="fxbox is running.")
    u.check()
    u.download()
    wait_for(u, "ready", "failed")
    ran = []
    monkeypatch.setattr(suite_update.subprocess, "Popen", lambda *a, **k: ran.append(a))
    r = u.install("pythonw.exe")
    assert not r["ok"] and "fxbox is running" in r["message"] and "never closes" in r["message"]
    assert not ran and u.state == "ready"
    assert u.status()["blocked"] == "fxbox is running."


def test_installs_silently_over_this_copy_and_reopens(tmp_path, gh, monkeypatch):
    api, _ = gh()
    u = updater(tmp_path, api)
    u.check()
    u.download()
    wait_for(u, "ready", "failed")
    ran = []
    monkeypatch.setattr(suite_update.subprocess, "Popen", lambda cmd, **k: ran.append(cmd))
    r = u.install(r"C:\Python312\pythonw.exe")
    assert r["ok"] and u.state == "installing"
    cmd = ran[0]
    assert cmd[0].endswith("Setwing-Beta-Setup-0.9.0.exe") and "/SILENT" in cmd
    assert f"/DIR={tmp_path / 'Setwing'}" in cmd and "/RELAUNCH=1" in cmd
    assert "/NOCLOSEAPPLICATIONS" in cmd  # the setup never closes a program either
    assert r"/PYTHONW=C:\Python312\pythonw.exe" in cmd


def test_command_lines_tell_which_tools_run_from_the_suite_folder():
    here = Path(r"C:\Users\Max\AppData\Local\Programs\Setwing")
    listing = "\n".join([
        r"10	C:\Python312\pythonw.exe	pythonw.exe C:\Users\Max\AppData\Local\Programs\Setwing\djsuite.py",
        r"11	C:\Python312\pythonw.exe	pythonw.exe C:\Users\Max\AppData\Local\Programs\Setwing\fxbox\hub.py --no-browser",
        r"12	C:\Python312\pythonw.exe	C:\Python312\pythonw.exe -m ai_dj --headless --port 8766",
        r"13	C:\Users\Max\AppData\Local\Programs\Setwing\queset\dist\QueSet\QueSet.exe	QueSet.exe",
        r"14	C:\Windows\explorer.exe	explorer.exe",
        r"15	C:\Python312\pythonw.exe	pythonw.exe C:\Desktop\other\script.py",
        "",
        "garbage line",
    ])
    assert djsuite.running_from(listing, here, own_pid=99) == ["fxbox", "Segue", "QueSet"]
    assert djsuite.running_from(listing, here, own_pid=11) == ["Segue", "QueSet"]
    assert djsuite.running_from("", here, 1) == []


def test_busy_reason_names_what_runs(tmp_path, monkeypatch):
    fx = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    try:
        s = djsuite.Suite(tmp_path / "s.json", segue_port=_free_port(), fxbox_port=fx.server_address[1])
        names = set()
        monkeypatch.setattr(djsuite, "running_programs", lambda: names)
        monkeypatch.setattr(djsuite, "others_running_here", lambda folder: [])
        assert s.busy_reason(True) == "fxbox is running."
        names.add("queset.exe")
        assert s.busy_reason(True) == "fxbox and QueSet are running."
    finally:
        fx.server_close()
    names.clear()
    names.add("serato dj pro.exe")
    assert s.busy_reason(True) == "Serato is open."
    names.clear()
    assert s.busy_reason(True) == ""
    monkeypatch.setattr(djsuite, "others_running_here", lambda folder: ["Segue"])
    assert s.busy_reason(True) == "Segue is running."


def _free_port():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    port = srv.server_address[1]
    srv.server_close()
    return port


def _post(base, path):
    req = urllib.request.Request(base + path, data=b"{}", method="POST", headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=5).read())


def test_window_can_check_download_and_install(tmp_path, gh, monkeypatch):
    api, _ = gh()
    s = djsuite.Suite(tmp_path / "s.json", segue_port=_free_port(), fxbox_port=_free_port())
    monkeypatch.setattr(djsuite, "running_programs", lambda: set())
    monkeypatch.setattr(djsuite, "others_running_here", lambda folder: [])
    s.updater = updater(tmp_path, api)
    s.updater.busy = s.busy_reason
    ran = []
    monkeypatch.setattr(suite_update.subprocess, "Popen", lambda cmd, **k: ran.append(cmd))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), djsuite.make_handler(s))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        st = json.loads(urllib.request.urlopen(base + "/api/status", timeout=5).read())
        assert st["update"]["state"] == "idle"
        assert _post(base, "/api/update/check")["update"]["state"] == "available"
        _post(base, "/api/update/download")
        assert wait_for(s.updater, "ready", "failed") == "ready"
        st = json.loads(urllib.request.urlopen(base + "/api/status", timeout=5).read())
        assert st["update"]["state"] == "ready" and st["update"]["blocked"] == ""
        r = _post(base, "/api/update/install")
        assert r["ok"] and ran
        assert s.quit.wait(3)  # only the suite closes, to let the setup in
    finally:
        srv.shutdown()
        srv.server_close()


def test_window_install_refused_while_a_tool_runs(tmp_path, gh, monkeypatch):
    api, _ = gh()
    fx = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    s = djsuite.Suite(tmp_path / "s.json", segue_port=_free_port(), fxbox_port=fx.server_address[1])
    monkeypatch.setattr(djsuite, "running_programs", lambda: set())
    s.updater = updater(tmp_path, api)
    s.updater.busy = s.busy_reason
    s.updater.check()
    s.updater.download()
    wait_for(s.updater, "ready", "failed")
    ran = []
    monkeypatch.setattr(suite_update.subprocess, "Popen", lambda cmd, **k: ran.append(cmd))
    try:
        r = s.update_action("install")
        assert not r["ok"] and "fxbox is running" in r["message"]
        assert not ran and not s.quit.wait(1.3)
    finally:
        fx.server_close()


@pytest.mark.parametrize("installs", [True, False])
def test_the_page_never_starts_a_part_again_while_the_update_installs(tmp_path, gh, monkeypatch, installs):
    """The page starts a stopped part by itself. While an update has just closed the parts it must
    not: the setup finds it running, stops, and Setwing stays closed without its update."""
    api, _ = gh()
    s = djsuite.Suite(tmp_path / "s.json", _free_port(), _free_port(), _free_port())
    monkeypatch.setattr(djsuite, "running_programs", lambda: set())
    monkeypatch.setattr(s, "_alive", lambda name: name in alive)
    close = s.close_tools
    monkeypatch.setattr(s, "close_tools", lambda **k: (close(**k), alive.clear())[0])
    alive, started = ["fxbox"], []
    monkeypatch.setattr(djsuite, "spawn", lambda cmd, cwd, *a, **k: started.append(cmd))
    monkeypatch.setattr(s, "folder", lambda name: tmp_path)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), djsuite.make_handler(s))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def page_asks():
        req = urllib.request.Request(base + "/api/start", data=b'{"tool": "fxbox", "auto": true}', method="POST",
                                     headers={"Content-Type": "application/json"})
        assert json.loads(urllib.request.urlopen(req, timeout=5).read())["state"] == "stopped"

    def others(folder):  # the slow look for running programs: the page asks meanwhile
        page_asks()
        assert not started
        return [] if installs else ["Segue"]
    monkeypatch.setattr(djsuite, "others_running_here", others)
    s.updater = updater(tmp_path, api)
    s.updater.busy = s.busy_reason
    s.updater.check()
    s.updater.download()
    wait_for(s.updater, "ready", "failed")
    monkeypatch.setattr(suite_update.subprocess, "Popen", lambda cmd, **k: None)
    try:
        assert s.update_action("install")["ok"] is installs
        if installs:
            page_asks()  # in the second before the window closes
            assert not started
            assert s.quit.wait(3)
        else:  # it couldn't install: what it closed is back, and a crash is noticed again
            assert len(started) == 1 and "hub.py" in started[0][1]
            assert not s.closing
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_waiting_update_installs_at_start_when_nothing_runs(tmp_path, gh, monkeypatch):
    api, _ = gh()
    u = updater(tmp_path, api)
    u.check()
    u.download()
    wait_for(u, "ready", "failed")
    monkeypatch.setattr(djsuite, "HERE", u.here)
    monkeypatch.setattr(djsuite, "APP_DIR", tmp_path / "appdata")
    monkeypatch.setattr(suite_update, "API", api)
    monkeypatch.setattr(suite_update.Updater, "writable", lambda self: True)
    monkeypatch.setattr(djsuite.os, "name", djsuite.os.name)
    real = suite_update.Updater.__init__

    def init(self, *a, **k):
        real(self, *a, **{**k, "windows": True, "build": "beta"})
    monkeypatch.setattr(suite_update.Updater, "__init__", init)
    monkeypatch.setattr(djsuite, "running_programs", lambda: set())
    monkeypatch.setattr(djsuite, "others_running_here", lambda folder: [])
    monkeypatch.setattr(djsuite, "SEGUE_PORT", _free_port())
    monkeypatch.setattr(djsuite.Suite.__init__, "__defaults__", (None, _free_port(), _free_port(), _free_port()))
    ran = []
    monkeypatch.setattr(suite_update.subprocess, "Popen", lambda cmd, **k: ran.append(cmd))
    opened = []
    monkeypatch.setattr(djsuite, "open_window", lambda url: opened.append(url))
    assert djsuite.main(["--port", str(_free_port()), "--no-autostart"]) == 0
    assert ran and "/RELAUNCH=1" in ran[0]
    assert not opened  # the setup opens Setwing again when it's done


def test_the_page_has_the_update_bar():
    page = (Path(djsuite.__file__).parent / "shell.html").read_text(encoding="utf-8")
    for bit in ('id="upd"', "/api/update/install", "/api/update/download", "location.reload()", "!s.serato"):
        assert bit in page


DEV = [("dev-v0.9.1", "Setwing-Dev-Setup.exe"), ("dev-v0.10.0", "Setwing-Dev-Setup.exe")]


def test_dev_only_gets_dev_and_beta_only_gets_beta(tmp_path, gh):
    api, _ = gh(tag="v0.9.0", dev=DEV)
    beta, dev = updater(tmp_path, api, build="beta"), updater(tmp_path, api, build="dev")
    assert beta.check()["latest"] == "0.9.0" and beta._asset["name"] == "Setwing-Beta-Setup.exe"
    assert dev.check()["latest"] == "0.10.0" and dev._asset["name"] == "Setwing-Dev-Setup.exe"
    # a newer Beta is nothing to Dev, and the other way round
    assert updater(tmp_path, api, version="0.10.0", build="dev").check()["state"] == "up_to_date"
    assert updater(tmp_path, api, version="0.9.0", build="beta").check()["state"] == "up_to_date"


def test_dev_with_no_release_yet_is_up_to_date(tmp_path, gh):
    api, _ = gh(tag="v0.9.0")
    assert updater(tmp_path, api, build="dev").check()["state"] == "up_to_date"


def test_a_release_with_the_other_builds_setup_is_never_offered(tmp_path, gh):
    api, _ = gh(tag="v0.9.0", setup="Setwing-Dev-Setup.exe")
    assert updater(tmp_path, api, build="beta").check()["state"] == "up_to_date"


def test_every_updater_asks_the_renamed_account():
    """Max's GitHub account is setwingg now. The old name only works while GitHub redirects it, and
    anyone could take it, so no shipped file may point there."""
    old = "max0doerr-ship" "-it/"
    files = ["suite_update.py", "segue/ai_dj/updater.py", "queset/queset/updater.py", "installer/dj-suite.iss"]
    for f in files:
        text = (Path(djsuite.__file__).parent / f).read_text(encoding="utf-8")
        assert old not in text and "setwingg/" in text, f


def test_a_download_from_before_the_new_name_is_tidied_up(gh, tmp_path):
    """DJ Suite Dev 0.6.0 updates into Setwing Dev in the same folder: its own download is still there."""
    updates = tmp_path / "appdata" / "updates"
    updates.mkdir(parents=True)
    old = updates / "DJ-Suite-Dev-Setup-0.6.1.exe"
    old.write_bytes(SETUP)
    (updates / "pending.json").write_text(json.dumps({"version": "0.6.1", "file": old.name, "sha256": "x"}))
    assert updater(tmp_path, gh()[0], version="0.6.1").pending() is None
    assert not list(updates.iterdir())
