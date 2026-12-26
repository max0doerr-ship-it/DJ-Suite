"""Regression tests for the bugs found in the October 2026 bug check."""

import json
import os
import socket
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from ai_dj import app, updater
from ai_dj.matching import Settings, _same_track, _Seen, suggest
from ai_dj.serato import SeratoSource
from ai_dj.serato_binary import _decode_adat, read_session
from tests.test_ai_dj import adat_entry, rec


class TestSessionReading(unittest.TestCase):
    def test_unset_and_odd_times_dont_break_a_session(self):
        f = lambda n, v: struct.pack(">II", n, len(v)) + v
        e = _decode_adat(f(28, struct.pack(">I", 0)) + f(29, struct.pack(">Q", 2**63)))
        self.assertIsNone(e["start_time"])
        self.assertIsNone(e["end_time"])

    def _sessions(self, d):
        s = Path(d) / "_Serato_" / "History" / "Sessions"
        s.mkdir(parents=True)
        return s

    def test_unreadable_session_keeps_last_good_read(self):
        with tempfile.TemporaryDirectory() as d:
            f = self._sessions(d) / "1.session"
            f.write_bytes(adat_entry("_1.scd", "First", "A", 1_700_000_000))
            src = SeratoSource(legacy_dir=Path(d) / "_Serato_", extra_dirs=[])
            self.assertEqual(src.session_history()[0]["title"], "First")
            os.utime(f, ns=(time.time_ns(), time.time_ns() + 10**9))
            with mock.patch("ai_dj.serato.read_session", side_effect=PermissionError("in use")):
                self.assertEqual(src.session_history()[0]["title"], "First")

    def test_old_serato4_database_doesnt_hide_serato3(self):
        with tempfile.TemporaryDirectory() as d:
            v4 = Path(d) / "v4"
            v4.mkdir()
            c = sqlite3.connect(v4 / "master.sqlite")
            c.executescript("""
                CREATE TABLE history_session (id INTEGER PRIMARY KEY, start_time INTEGER, end_time INTEGER);
                CREATE TABLE history_entry (id INTEGER PRIMARY KEY, session_id INTEGER, file_name TEXT,
                    portable_id TEXT, name TEXT, artist TEXT, genre TEXT, bpm REAL, key TEXT,
                    deck TEXT, played INTEGER, start_time INTEGER);
                INSERT INTO history_session VALUES (1, 100, 200);
                INSERT INTO history_entry VALUES (1, 1, 'old.mp3', 'Music/old.mp3', 'Stale', 'A', '', 120, 'Am', '1', 1, 110);
            """)
            c.commit(); c.close()
            old = time.time() - 86400 * 30
            os.utime(v4 / "master.sqlite", (old, old))
            (self._sessions(d) / "1.session").write_bytes(adat_entry("_1.scd", "Live now", "A", 1_700_000_000))
            src = SeratoSource(legacy_dir=Path(d) / "_Serato_", v4_dir=v4, extra_dirs=[])
            self.assertEqual(src.now_playing()[0]["title"], "Live now")


    def test_odd_values_in_the_database(self):
        """Raw bytes or an infinite BPM in one track: no page got an answer any more."""
        with tempfile.TemporaryDirectory() as d:
            v4 = Path(d)
            c = sqlite3.connect(v4 / "master.sqlite")
            c.executescript("""
                CREATE TABLE asset (id INTEGER PRIMARY KEY, portable_id TEXT, name TEXT, artist TEXT, bpm REAL);
                CREATE TABLE history_session (id INTEGER PRIMARY KEY, start_time INTEGER, end_time INTEGER);
                CREATE TABLE history_entry (id INTEGER PRIMARY KEY, session_id INTEGER, file_name TEXT,
                    portable_id TEXT, name TEXT, artist TEXT, bpm REAL, deck TEXT, played INTEGER, start_time INTEGER);
                INSERT INTO asset VALUES (1, 'Music/a.mp3', X'4F6464', 'A', 9e999);
                INSERT INTO history_session VALUES (1, 100, 200);
                INSERT INTO history_entry VALUES (1, 1, 'a.mp3', 'Music/a.mp3', X'4F6464', 'A', 9e999, '1', 1, 110);
            """)
            c.commit(); c.close()
            src = SeratoSource(legacy_dir=v4 / "none", v4_dir=v4, extra_dirs=[])
            for tracks in (src.load_library(), src.session_history()):
                self.assertEqual([t["title"] for t in tracks], ["Odd"])
                json.dumps(tracks, allow_nan=False, default=str)

    @unittest.skipUnless(os.path.exists("/dev/full"), "needs /dev/full")
    def test_starts_with_a_full_disk(self):
        """A log line that couldn't be saved kept Live and Sets from opening."""
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as d:
            shutil.copytree(root / "ai_dj", Path(d) / "ai_dj")
            code = ("import builtins, runpy, sys\n"
                    "real = builtins.open\n"
                    "builtins.open = lambda f, *a, **k: real('/dev/full' if str(f).endswith('segue.log') else f, *a, **k)\n"
                    "sys.argv = ['ai_dj', '--no-update', '--help']\n"
                    "runpy.run_module('ai_dj', run_name='__main__', alter_sys=True)")
            r = subprocess.run([sys.executable, "-c", code], cwd=d, env={**os.environ, "SEGUE_NO_CONSOLE": "1"},
                               capture_output=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr.decode())


class TestStreamsOnMaxsSetup(unittest.TestCase):
    """Shapes seen in Max's real Serato 3.3.5 folder (Oct 2026)."""

    def _serato(self, d):
        root = Path(d) / "_Serato_"
        (root / "History" / "Sessions").mkdir(parents=True)
        (root / "Metadata" / "SoundCloud").mkdir(parents=True)
        return root

    def test_library_streams_arent_local_files(self):
        from ai_dj.serato import stream_service, stream_id
        self.assertEqual(stream_service("4693443.scd"), "SoundCloud")  # database V2 spelling
        self.assertEqual(stream_service("_4693443.scd"), "SoundCloud")  # history spelling
        self.assertEqual(stream_service("_5Qy6a5KzM4XlRxsNcGYhgH.spotify"), "Spotify")
        self.assertIsNone(stream_service("Users/m/Music/a.mp3"))
        self.assertEqual(stream_id("_4693443.scd"), stream_id("4693443.scd"))

    def test_serato_analysis_fills_bpm_and_key(self):
        from tests.test_ai_dj import write_db_v2
        with tempfile.TemporaryDirectory() as d:
            root = self._serato(d)
            meta = root / "Metadata" / "SoundCloud"
            (root / "History" / "Sessions" / "1.session").write_bytes(
                adat_entry("_222.scd", "Known", "B", 1_700_000_000, bpm=126, key="Am")
                + adat_entry("_111.scd", "Fresh", "A", 1_700_000_100))  # just loaded, logged before analysis
            (meta / "bad.xml").write_text("<oops")
            (meta / "444.xml").write_text("<SSLMetadata><Name>Old</Name><BPM>0.00</BPM></SSLMetadata>")
            write_db_v2(root / "database V2", [
                {"path": "333.scd", "title": "Only searched", "artist": "C", "bpm": "0.00"},
                {"path": "555.scd", "title": "Analysed once", "artist": "E", "bpm": "0.00"},
                {"path": "Users/m/Music/a.mp3", "title": "File", "artist": "D", "bpm": "124", "key": "Am"}])
            (meta / "555.xml").write_text("<SSLMetadata><Name>Analysed once</Name><BPM>122.00</BPM><Key>Dm</Key></SSLMetadata>")
            state = app.State(SeratoSource(legacy_dir=root, extra_dirs=[]))
            state.refresh()
            by = {t["title"]: t for t in state.library}
            self.assertEqual(set(by), {"Fresh", "Known", "File", "Analysed once"})  # a search result Serato never analysed is left out
            self.assertEqual((by["Analysed once"]["bpm"], by["Analysed once"]["stream"]), ("122.00", "SoundCloud"))
            self.assertEqual([t["title"] for t in state.files], ["File"])
            self.assertEqual(state.now[0]["title"], "Fresh")
            self.assertIsNone(state.now[0].get("key"))
            # Serato saves its analysis a moment after the load; the panel picks it up then.
            (meta / "111.xml").write_text("<SSLMetadata><Name>Fresh</Name><BPM>128.00</BPM><Key>Gm</Key></SSLMetadata>")
            os.utime(meta, ns=(time.time_ns(), time.time_ns() + 10**9))
            state.refresh()
            self.assertEqual((state.now[0]["bpm"], state.now[0]["key"]), ("128.00", "Gm"))

    def test_stream_ids_dont_match_by_suffix(self):
        self.assertFalse(_same_track({"path": "123.scd", "title": "x"}, {"path": "_9123.scd", "title": "y"}))
        self.assertTrue(_same_track({"path": "123.scd", "title": "x"}, {"path": "_123.scd", "title": "y"}))


class TestSuggest(unittest.TestCase):
    def test_played_check_matches_same_track(self):
        played = [{"path": "C:\\Users\\m\\Music\\a.mp3", "title": "A"}, {"path": "_5.scd", "title": "Song", "artist": "X"},
                  {"title": "Only Name", "artist": ""}]
        cands = [{"path": "Users/m/Music/a.mp3"}, {"path": "_6.scd", "title": "song ", "artist": "x"},
                 {"path": "Music/b.mp3", "title": "Other"}, {"title": "only  name"}, {"path": "/Users/m/Music/a.mp3", "title": "Z"}]
        seen = _Seen(played)
        for c in cands:
            self.assertEqual(c in seen, any(_same_track(p, c) for p in played), c)

    def test_big_library_is_quick(self):
        lib = [{"path": f"Users/m/Music/{i}.mp3", "title": f"T{i}", "artist": "A", "bpm": "124", "key": "Am"}
               for i in range(5000)]
        t = time.time()
        suggest(lib[0], lib, Settings(), lib[:60])
        self.assertLess(time.time() - t, 1.5)

    def test_bad_settings_fall_back(self):
        s = app._settings({"tol": "abc", "estep": "x"})
        self.assertEqual(s.bpm_tolerance_pct, Settings().bpm_tolerance_pct)


class TestStyle(unittest.TestCase):
    def test_clashing_keys_are_never_the_style_to_aim_for(self):
        from ai_dj.learning import StyleModel
        keys = ["Am", "F#", "C#m", "G", "Ebm", "Bb", "E", "Fm", "D", "Abm", "Am", "Em"]  # mostly clashes
        sess = [{"title": f"t{i}", "key": k, "played": True, "start_time": f"{i:03d}"} for i, k in enumerate(keys)]
        m = StyleModel([sess])
        self.assertEqual(m.habits["key"].most_common(1)[0][0], "key clash")
        clash, _ = m.score({"key": "Am"}, {"key": "F#"})
        step, _ = m.score({"key": "Am"}, {"key": "Em"})
        self.assertEqual(clash, 0.0)
        self.assertGreater(step, clash)


class TestUpdaterRedirect(unittest.TestCase):
    def test_key_isnt_sent_to_the_download_host(self):
        seen = {}

        class Storage(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                seen["auth"] = self.headers.get("Authorization")
                self.send_response(200); self.end_headers(); self.wfile.write(b"zip")

        storage = ThreadingHTTPServer(("127.0.0.1", 0), Storage)
        target = f"http://localhost:{storage.server_address[1]}/asset"

        class Api(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                self.send_response(302); self.send_header("Location", target); self.end_headers()

        api = ThreadingHTTPServer(("127.0.0.1", 0), Api)
        for s in (storage, api):
            threading.Thread(target=s.serve_forever, daemon=True).start()
        try:
            with mock.patch.dict(os.environ, {"AI_DJ_TOKEN": "secret"}):
                data = updater._get(f"http://127.0.0.1:{api.server_address[1]}/a", "application/octet-stream")
        finally:
            storage.shutdown(); api.shutdown()
        self.assertEqual(data, b"zip")
        self.assertIsNone(seen["auth"])


class TestSecondStart(unittest.TestCase):
    def test_new_start_takes_over_the_port(self):
        quits = []

        def stop():
            old.shutdown(); old.server_close()

        class Old(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                self.send_response(200); self.end_headers(); self.wfile.write(b'{"app": "segue"}')
            def do_POST(self):
                quits.append(self.path)
                self.send_response(200); self.end_headers(); self.wfile.write(b"{}")
                threading.Thread(target=stop).start()

        old = app._Server(("127.0.0.1", 0), Old)
        threading.Thread(target=old.serve_forever, daemon=True).start()
        new = app._bind(old.server_address[1], Old)
        new.server_close()
        self.assertEqual(quits, ["/api/quit"])

    def _other(self, answers):
        """A server that isn't Segue (fxbox, say), and the POSTs it got."""
        posts = []

        class Other(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                path = self.path.split("?")[0]
                code, body = answers.get(path, (404, b'{"error": "not found"}'))
                self.send_response(code); self.end_headers(); self.wfile.write(body)
            def do_POST(self):
                posts.append(self.path)
                self.send_response(200); self.end_headers(); self.wfile.write(b"{}")

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Other)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv.server_address[1], posts

    def test_never_asks_another_app_to_quit(self):
        # fxbox used to share Segue's port, and Segue's "close the old copy" stopped its effects
        from ai_dj import follow_serato as fs
        for answers in ({}, {"/api/whoami": (200, b'{"app": "fxbox"}')}, {"/api/status": (200, b'{"running": true}')}):
            port, posts = self._other(answers)
            self.assertEqual(fs.who(port), "other", answers)
            with self.assertRaises(SystemExit):
                with mock.patch.object(app.time, "sleep"):
                    app._bind(port, BaseHTTPRequestHandler)
            fs._quit_panel(port)
            self.assertEqual(posts, [], answers)

    def test_spots_a_segue_from_before_whoami(self):
        from ai_dj import follow_serato as fs
        port, _ = self._other({"/api/state": (200, b'{"suggestions": [], "library_size": 3}')})
        self.assertEqual(fs.who(port), "segue")

    def test_watcher_leaves_fxbox_running_when_serato_closes(self):
        from ai_dj import follow_serato as fs
        port, posts = self._other({"/api/status": (200, b"{}")})
        with mock.patch.object(fs, "PORT", port), mock.patch.object(fs, "OLD_PORT", port):
            self.assertFalse(fs._panel_open())
            fs._quit_panel()
        self.assertEqual(posts, [])

    def test_nothing_listening(self):
        from ai_dj import follow_serato as fs
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        self.assertIsNone(fs.who(port))

    def test_whoami_and_serato_endpoints(self):
        import json as _json
        import urllib.request
        st = app.State.__new__(app.State)
        srv = app._Server(("127.0.0.1", 0), app.make_handler(st))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close); self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        d = _json.loads(urllib.request.urlopen(base + "/api/whoami", timeout=3).read())
        self.assertEqual(d["app"], "segue")
        calls = []
        from ai_dj import serato_find
        with mock.patch.object(serato_find, "keys_here", object), \
                mock.patch.object(serato_find, "load_in_serato", lambda t, a, d: calls.append((t, a, d)) or "loaded"):
            req = urllib.request.Request(base + "/api/serato/load", method="POST", headers={"Content-Type": "application/json"},
                                         data=_json.dumps({"title": "T", "artist": "A", "deck": 2}).encode())
            self.assertEqual(_json.loads(urllib.request.urlopen(req, timeout=3).read())["result"], "loaded")
        self.assertEqual(calls, [("T", "A", 2)])


if __name__ == "__main__":
    unittest.main()
