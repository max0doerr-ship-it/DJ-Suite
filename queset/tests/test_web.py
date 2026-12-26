"""QueSet as a page (web.py): Setwing's Cues tab. Same analysis, same writes and same Undo as the window."""

import json
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from queset import serato, web, written  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")


@pytest.fixture(autouse=True)
def own_appdata(tmp_path, monkeypatch):
    """Settings, cache, backups and the written log in a folder of the test's own."""
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setattr(written, "_data", None)


@pytest.fixture(scope="module")
def track_dir(tmp_path_factory):
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not available")
    import synth
    d = tmp_path_factory.mktemp("music")
    audio, _, _ = synth.make_track(124.0)
    synth.write_file(d / "Deep Tide.mp3", audio[: 44100 * 75], ["-c:a", "libmp3lame", "-b:a", "192k"])
    (d / "notes.txt").write_text("not a track")
    return d


def _wait(session, seconds=120):
    end = time.time() + seconds
    while time.time() < end:
        if not session.busy:
            return
        time.sleep(0.1)
    raise AssertionError("still busy")


def _copy(track_dir, tmp_path):
    d = tmp_path / "tracks"
    shutil.copytree(track_dir, d)
    return d


@needs_ffmpeg
def test_add_analyze_write_and_undo(track_dir, tmp_path):
    d = _copy(track_dir, tmp_path)
    s = web.Session()
    assert s.add([str(d)], [])["ok"]
    for _ in range(100):
        if s.tracks:
            break
        time.sleep(0.05)
    key = str(d / "Deep Tide.mp3")
    assert list(s.tracks) == [key]                      # the .txt is not a track
    assert s.settings["recent_folders"][0] == str(d)    # remembered, like the window does
    assert s.analyze()["ok"]
    _wait(s)
    st = s.state()
    assert st["counts"]["analyzed"] == 1 and st["rows"][0]["cues"] >= 3
    det = s.detail(key)
    assert det["result"]["waveform"]["peak"] and det["result"]["bars"]
    json.dumps(det)                                      # the page gets plain JSON (no numpy)

    assert s.write([key], when="now")["ok"]
    _wait(s)
    assert [c.name for c in serato.read_cues(key)] == [c["name"] for c in s.tracks[key].result["cues"]]
    assert s.state()["rows"][0]["dot"] == "done" and written.when(key)
    assert s.undo()["ok"]
    _wait(s)
    assert serato.read_cues(key) == []                  # the hotcues from before are back (none)
    assert "Restored 1" in s.state()["status"]


@needs_ffmpeg
def test_a_write_that_broke_does_not_say_it_worked(tmp_path, monkeypatch):
    """The reason was replaced by a green "Wrote cues to 0 track(s)" right away."""
    s = web.Session()

    def full(*a):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(s, "_work", full)
    with s.lock:
        s._start(True, [])
    _wait(s)
    text, kind = s.message
    assert kind == "err" and "No space left" in text


def test_edits_are_checked_and_kept(track_dir, tmp_path):
    d = _copy(track_dir, tmp_path)
    s = web.Session()
    key = str(d / "Deep Tide.mp3")
    s.add_paths([key])
    s.analyze([key])
    _wait(s)
    res = s.tracks[key].result
    cues = json.loads(json.dumps(res["cues"]))
    assert not s.edit(key, cues + [dict(cues[0])] * (9 - len(cues)), None)["ok"]   # 8 pads, no more
    cues[0]["name"] = "My\x00 intro\n"
    cues[0]["custom"] = True
    cues[0]["time"] = 2.0
    cues[0]["color"] = "123456"                          # not a Serato color: the type's color instead
    assert s.edit(key, cues, res.get("loops"))["ok"]
    t = s.tracks[key]
    c0 = min(t.result["cues"], key=lambda c: c["time"])
    assert c0["name"] == "My intro" and c0["pad"] == 0 and c0["color"] in serato_colors()
    assert c0["position_ms"] == round(2000 + res.get("offset_ms", 0))
    assert t.edited and s.row(t)["status"] == "Edited, not written"
    s.analyze([key])                                     # analyzing again keeps your edits
    _wait(s)
    assert s.tracks[key].result["cues"][0]["name"] == "My intro"
    assert s.reset(key)["ok"]                            # until you reset them
    _wait(s)
    assert not s.tracks[key].edited and s.tracks[key].result["cues"][0]["name"] != "My intro"


def serato_colors():
    from queset.cuetypes import SERATO_COLORS
    return set(SERATO_COLORS.values())


def test_serato_that_opened_a_second_ago_is_seen_before_writing(monkeypatch):
    """The page's last look for Serato can be a few seconds old: a write looks again."""
    from queset import soundcloud
    s = web.Session()
    s._serato = (time.time(), False)
    monkeypatch.setattr(soundcloud, "serato_running", lambda: True)
    monkeypatch.setattr(s, "tracks", {"a": type("T", (), {"soundcloud": False, "path": "a"})()})
    r = s.write(None)
    assert not r["ok"] and r["serato"]


def test_serato_open_asks_before_writing(tmp_path, monkeypatch):
    s = web.Session()
    f = tmp_path / "a.mp3"
    f.write_bytes(b"")
    s.add_paths([str(f)])
    monkeypatch.setattr(s, "serato_open", lambda now=False: True)
    r = s.write(None)
    assert r == {"ok": False, "serato": True, "soundcloud": False} and not s.busy
    monkeypatch.setattr(web.Session, "_serato_watch", lambda self: None)
    assert s.write(None, when="wait")["ok"]
    assert list(s.pending_write) == [str(f)] and s.state()["counts"]["waiting"] == 1
    assert s.cancel_wait()["ok"] and not s.pending_write


def test_list_is_sent_only_when_it_changed(tmp_path):
    s = web.Session()
    st = s.state()
    assert st["rows"] == []
    assert "rows" not in s.state(st["rev"])
    f = tmp_path / "b.flac"
    f.write_bytes(b"")
    s.add_paths([str(f), str(f), str(tmp_path / "._b.flac"), str(tmp_path / "c.txt")])
    st2 = s.state(st["rev"])
    assert [r["title"] for r in st2["rows"]] == ["b"]


def test_settings_from_the_page_are_checked(tmp_path):
    s = web.Session()
    r = s.set_options({"max_cues": 99, "phrase_spacing_bars": 12, "intro_loop_bars": 4,
                       "cue_types": {"drop": {"name": "  Big\tDrop ", "color": "cc0088"}, "nope": {"name": "x"}}})
    assert r["ok"]
    assert s.settings["max_cues"] == 8 and s.settings["phrase_spacing_bars"] == 16
    assert s.settings["intro_loop_bars"] == 4
    assert s.settings["cue_types"]["drop"] == {**s.settings["cue_types"]["drop"], "name": "BigDrop",
                                               "color": "CC0088"}
    saved = json.loads((Path(tmp_path) / "appdata" / "QueSet" / "settings.json").read_text())
    assert saved["max_cues"] == 8 and "nope" not in saved["cue_types"]


# ------------------------------------------------------------------ over HTTP, as Setwing's Cues tab sees it

@pytest.fixture
def server():
    s = web.Session()
    srv = web._Server(("127.0.0.1", 0), web.make_handler(s))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield s, srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def _get(port, path, host=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
    if host:
        req.add_header("Host", host)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=5) as r:
        return r.status, r.read()


def _post(port, path, body, ctype="application/json"):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode(),
                                 headers={"Content-Type": ctype})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=5) as r:
        return json.loads(r.read())


def test_the_suite_knows_it_is_queset(server):
    _, port = server
    code, body = _get(port, "/api/whoami")
    assert json.loads(body)["app"] == "queset"
    code, page = _get(port, "/?embed=1")
    assert code == 200 and b"QueSet" in page and b'"embed"' in page


def test_only_this_computer_and_only_json(server, tmp_path):
    s, port = server
    with pytest.raises(urllib.error.HTTPError) as e:
        _get(port, "/api/state", host="evil.example")
    assert e.value.code == 403
    for ctype in ("text/plain", "text/plain; x=application/json"):  # any web page can send these
        with pytest.raises(urllib.error.HTTPError) as e:
            _post(port, "/api/clear", {}, ctype=ctype)
        assert e.value.code == 403
    f = tmp_path / "x.mp3"
    f.write_bytes(b"")
    s.add_paths([str(f)])
    assert _post(port, "/api/remove", {"keys": [str(f)]})["ok"] and not s.tracks


def test_page_has_what_the_window_has():
    page = (web.base_dir() / "assets" / "web.html").read_text(encoding="utf-8")
    for bit in ("Analyze all", "Write all", "Undo last write", "Needs a look", "Looks fine", "Rename",
                "Change type", "Delete cue", "SoundCloud", "Write when Serato closes", "Ctrl+Z"):
        assert bit.lower() in page.lower(), bit


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_page_recovers_after_cues_stopped():
    """While Cues restarts, the page says so in red and may get no settings. Once it answers again, the
    status goes back to its own color and the cue legend shows up."""
    page = (web.base_dir() / "assets" / "web.html").read_text(encoding="utf-8")

    def function(start: str) -> str:
        return page[page.index(start):].split("\n}\n")[0] + "\n}\n"

    js = """
      const els = {}, $ = q => els[q] ??= { style: {}, classList: { toggle() {} }, className: "", innerHTML: "" };
      const KIND_ORDER = ["intro"], named = t => t, esc = t => t, screen = t => t;
      let st = null, rev = null, rows = [], cur = null, opts = null, up = false;
      const renderList = () => {}, buttons = () => {};
      const api = async () => up ? { cue_types: { intro: { name: "Intro", color: "", help: "" } } } : { ok: false, message: "no answer" };
    """ + "".join(function(f) for f in ("function paint(", "async function loadOpts(", "async function legend(")
                  if f in page) + """
      (async () => {
        $("#status").className = "status err";   // what poll() shows while Cues doesn't answer
        await legend();
        up = true;
        const s = { version: "1", status: "ok", status_kind: "warn", counts: { total: 1 }, rev: 1 };
        paint(s); await new Promise(r => setTimeout(r, 20));
        console.log(JSON.stringify([$("#status").className, $("#legend").innerHTML.includes("Intro")]));
      })();
    """
    r = subprocess.run(["node", "-"], input=js, capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == ["status warn", True]


def test_dj_suite_closing_waits_for_a_write_then_lets_go(tmp_path):
    """Setwing closes QueSet with the app. Cues waiting for Serato to close (or being written) are
    never thrown away: QueSet says it's held, and closes by itself once they're written."""
    s = web.Session()
    s.pending_write["k"] = object()
    assert s.quit(True) == {"ok": True, "held": True}
    assert s.quit_when_idle and not s.quit_now.is_set()
    s.pending_write.clear()
    assert not s.writing()  # the main loop now closes QueSet
    s2 = web.Session()
    s2.busy, s2.writes = True, False  # only analysing: that just stops
    assert s2.quit(True) == {"ok": True}
    assert s2.quit_now.is_set() and s2.stop_flag.is_set()


def test_queset_code_inside_dj_suite_exe_is_not_queset_exe(monkeypatch):
    import queset
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Setwing\Setwing.exe")
    assert not queset.is_queset_exe()  # no QueSet autostart entry or pin pointing at Setwing.exe
    assert (queset.base_dir() / "assets" / "web.html").is_file()  # its own folder, not Setwing's bundle
    monkeypatch.setattr(sys, "executable", r"C:\QueSet\QueSet.exe")
    assert queset.is_queset_exe()


def test_it_opens_without_looking_the_computers_name_up(monkeypatch):
    """That lookup takes half a minute on some Macs, and Cues stayed empty meanwhile."""
    def asked(*a):
        raise AssertionError("looked the name up")
    monkeypatch.setattr("socket.getfqdn", asked)
    web._Server(("127.0.0.1", 0), None).server_close()
