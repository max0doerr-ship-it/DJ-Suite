"""Backend check (Oct 12): what broke on odd files, unplugged drives and bad requests."""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from ai_dj import sets, setprep
from ai_dj.app import State, make_handler
from ai_dj.serato import SeratoSource

from .test_ai_dj import write_db_v2
from .test_setprep import write_crate


class TestSeratoFiles(unittest.TestCase):
    def test_unplugged_drive_keeps_the_library(self):
        with tempfile.TemporaryDirectory() as d:
            main, usb = Path(d) / "c" / "_Serato_", Path(d) / "usb" / "_Serato_"
            main.mkdir(parents=True)
            usb.mkdir(parents=True)
            write_db_v2(main / "database V2", [{"path": "Music/a.mp3", "title": "a"}])
            write_db_v2(usb / "database V2", [{"path": "Tunes/b.mp3", "title": "b"}])
            state = State(SeratoSource(legacy_dir=main, v4_dir=Path(d) / "none", extra_dirs=[usb]))
            state.refresh()
            self.assertEqual(len(state.files), 2)
            (usb / "database V2").unlink()  # pulled out
            state.refresh()  # used to raise on every poll
            self.assertEqual([t["title"] for t in state.files], ["a"])

    def test_odd_metadata_encoding_is_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            main = Path(d) / "_Serato_"
            sc = main / "Metadata" / "SoundCloud"
            sc.mkdir(parents=True)
            (sc / "1.xml").write_bytes(b'<?xml version="1.0" encoding="foo-9"?><Track><BPM>128</BPM></Track>')
            (sc / "2.xml").write_bytes(b"<Track><Name>ok</Name><BPM>124</BPM><Key>8A</Key></Track>")
            src = SeratoSource(legacy_dir=main, v4_dir=Path(d) / "none", extra_dirs=[])
            got = src.stream_metadata()
            self.assertIn(("soundcloud", "2"), got)
            self.assertNotIn(("soundcloud", "1"), got)


class TestCrates(unittest.TestCase):
    def test_windows_device_names_get_a_suffix(self):
        self.assertEqual(setprep._safe_name("CON"), "CON set")
        self.assertEqual(setprep._safe_name(" nul "), "nul set")
        self.assertEqual(setprep._safe_name(" ../../x "), "x")  # no folders, no leading space or dots

    def test_missing_drive_leaves_no_half_set(self):
        with tempfile.TemporaryDirectory() as d:
            main, ext = Path(d) / "c" / "_Serato_", Path(d) / "e" / "_Serato_"
            write_crate(main / "Subcrates" / "Friday.crate", ["Music/0.mp3"])
            write_crate(ext / "Subcrates" / "Friday.crate", ["Tunes/x.mp3"])
            tracks = setprep.crate_tracks([main, ext], "Friday", [])
            for f in (ext / "Subcrates").iterdir():
                f.unlink()
            (ext / "Subcrates").rmdir()  # the drive went away
            with self.assertRaises(FileNotFoundError):
                setprep.export_crate(tracks, "Friday", [main, ext])
            self.assertEqual(sorted(p.name for p in (main / "Subcrates").iterdir()), ["Friday.crate"])


class TestSets(unittest.TestCase):
    def test_deleted_set_stays_deleted(self):
        with tempfile.TemporaryDirectory() as d:
            dl = Path(d) / "Downloads"
            dl.mkdir()
            (dl / "Friday.segue-set.json").write_text(json.dumps({"segue_set": 1, "id": "f1", "name": "Friday", "tracks": [{"title": "T"}]}))
            store = sets.SetStore(Path(d) / "sets", downloads=dl)
            self.assertEqual([s["id"] for s in store.list()], ["f1"])
            store.delete("f1")
            again = sets.SetStore(Path(d) / "sets", downloads=dl)  # Segue opened again
            self.assertEqual(again.list(), [])

    def test_progress_survives_writes_from_many_threads(self):
        with tempfile.TemporaryDirectory() as d:
            store = sets.SetStore(Path(d) / "sets")
            store.save({"segue_set": 1, "id": "s", "name": "S", "tracks": [{"title": f"T{i}"} for i in range(60)]})
            errors = []

            def work(k):
                try:
                    for i in range(k, 60, 6):
                        store.mark("s", i, True)
                except Exception as exc:
                    errors.append(exc)

            ts = [threading.Thread(target=work, args=(k,)) for k in range(6)]
            [t.start() for t in ts]
            [t.join() for t in ts]
            self.assertEqual(errors, [])
            self.assertEqual(store.list()[0]["played"], 60)
            with self.assertRaises(ValueError):
                store.mark("s", 999, True)


class TestRequests(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.state = State(SeratoSource(legacy_dir=d / "_Serato_", v4_dir=d / "none", extra_dirs=[]),
                           sets.SetStore(d / "sets", downloads=d / "Downloads"))
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.state))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def post(self, path, raw: bytes, headers=None):
        req = urllib.request.Request(self.base + path, raw, {"Content-Type": "application/json", **(headers or {})})
        try:
            return urllib.request.urlopen(req, timeout=5).status
        except urllib.error.HTTPError as e:
            return e.code

    def test_bad_bodies_get_an_answer(self):
        for raw in (b"{nope", b"null", b"[1,2]", b"123", b'"x"', b"\xff\xfe"):
            self.assertEqual(self.post("/api/quit", raw), 400, raw)
            self.assertEqual(self.post("/api/settings", raw), 400, raw)
        self.assertEqual(self.post("/api/sets/mark", json.dumps({"id": "x", "index": None}).encode()), 200)
        self.assertEqual(self.post("/api/setprep/export", json.dumps({"order": 5}).encode()), 200)

    def test_odd_numbers_in_the_query(self):
        for q in ("start=%C2%B2", "length=1e400", "start=-1"):
            with urllib.request.urlopen(f"{self.base}/api/setprep?{q}", timeout=10) as r:
                self.assertEqual(r.status, 200, q)


if __name__ == "__main__":
    unittest.main()
