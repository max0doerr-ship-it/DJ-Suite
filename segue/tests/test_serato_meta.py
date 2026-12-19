import json
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from ai_dj import sets
from ai_dj.app import State, make_handler
from ai_dj.serato import SeratoSource
from ai_dj.serato_meta import overview, sc_id, summaries, track_meta

from .test_ai_dj import adat_entry

# A real SoundCloud track's files from Serato DJ Pro 3.3.5 on Windows.
FIXTURES = Path(__file__).parent / "fixtures" / "sc-metadata"
SC_ID = "1225679563"


class TestTrackMeta(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        folder = self.dir / "Metadata" / "SoundCloud"
        folder.mkdir(parents=True)
        for f in FIXTURES.iterdir():
            shutil.copy(f, folder)

    def test_reads_serato_files(self):
        m = track_meta(self.dir, SC_ID)
        self.assertAlmostEqual(m["length"], 205.69)
        self.assertEqual(m["bpm"], 126.0)
        self.assertEqual(m["grid"], [{"pos": 0.0, "bpm": 126.0}])
        self.assertEqual([(c["pos"], c["color"]) for c in m["cues"]], [(0.0, "#0000cc"), (15.237, "#cc8800")])
        self.assertEqual(len(m["wave"]), 240)
        self.assertEqual(max(m["wave"]), 1.0)
        # The breakdown about a third in is much quieter than the drop
        self.assertLess(min(m["wave"][60:100]), 0.5 * max(m["wave"][100:140]))

    def test_missing_or_bad(self):
        self.assertIsNone(track_meta(self.dir, "42"))
        self.assertIsNone(track_meta(self.dir, "../../secret"))
        self.assertIsNone(track_meta(None, SC_ID))
        self.assertIsNone(overview(b"\x01\x05short"))
        (self.dir / "Metadata" / "SoundCloud" / "7.xml").write_text("<not xml")
        self.assertIsNone(track_meta(self.dir, "7"))

    def test_summaries(self):
        (self.dir / "Metadata" / "SoundCloud" / f"{SC_ID}.jpg").write_bytes(b"\xff\xd8jpeg")
        self.assertEqual(summaries(self.dir)[SC_ID], {"length": 205.69, "plays": 8, "art": True})
        self.assertEqual(summaries(None), {})
        self.assertEqual(sc_id({"stream": "SoundCloud", "path": "_1225679563.scd"}), SC_ID)
        self.assertIsNone(sc_id({"stream": "TIDAL", "path": "_54432030.tdl"}))
        self.assertIsNone(sc_id({"path": "Music/123456.mp3"}))

    def test_served_to_the_builder(self):
        (self.dir / "Metadata" / "SoundCloud" / f"{SC_ID}.jpg").write_bytes(b"\xff\xd8jpeg")
        sessions = self.dir / "History" / "Sessions"
        sessions.mkdir(parents=True)
        (sessions / "1.session").write_bytes(adat_entry(f"_{SC_ID}.scd", "Take Care (AMBR Remix)", "AMBR", 1_700_000_000, bpm=126, key="Bm"))
        state = State(SeratoSource(legacy_dir=self.dir, v4_dir=self.dir / "none", extra_dirs=[]),
                      sets.SetStore(self.dir / "sets", downloads=self.dir / "Downloads"))
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            self.assertEqual(json.load(urllib.request.urlopen(base + "/api/track-meta?sc=" + SC_ID))["bpm"], 126.0)
            self.assertIsNone(json.load(urllib.request.urlopen(base + "/api/track-meta?sc=1")))
            t = json.load(urllib.request.urlopen(base + "/api/catalog"))["tracks"][0]
            self.assertEqual((t["length"], t["plays"], t["art"]), (205.69, 8, True))
            self.assertEqual(urllib.request.urlopen(base + "/api/art?sc=" + SC_ID).read(), b"\xff\xd8jpeg")
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(base + "/api/art?sc=..%2Fx")
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()
