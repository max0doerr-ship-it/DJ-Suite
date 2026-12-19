import datetime as dt
import json
import struct
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from ai_dj import stats
from ai_dj.app import State, make_handler
from ai_dj.serato import SeratoSource

from .test_ai_dj import rec, txt, write_db_v2

NOW = dt.datetime(2026, 10, 11, 22, 0)


def play(title, key=None, bpm=None, genre=None, days_ago=1, path=None, played=True):
    return {"path": path or f"Music/{title}.mp3", "title": title, "artist": "A", "key": key, "bpm": bpm,
            "genre": genre, "played": played, "start_time": NOW - dt.timedelta(days=days_ago)}


def write_session(path: Path, entries: list[dict]) -> None:
    out = b""
    for e in entries:
        fields = [(2, txt(e["path"])), (6, txt(e["title"])), (50, b"\x01")]
        if e.get("bpm"):
            fields.append((15, struct.pack(">I", e["bpm"])))
        if e.get("key"):
            fields.append((51, txt(e["key"])))
        fields.append((28, struct.pack(">I", int(e["start_time"].timestamp()))))
        out += rec("oent", rec("adat", b"".join(struct.pack(">II", f, len(v)) + v for f, v in fields)))
    path.write_bytes(out)


class TestStats(unittest.TestCase):
    def test_one_play_logged_twice_counts_once(self):
        # Real SoundCloud sessions log a play as two entries with the same time.
        s = stats.build([], [[play("a"), play("a"), play("b"), play("a", days_ago=0)]], now=NOW)
        self.assertEqual((s["plays"], s["unique"]), (3, 2))

    def test_counts_plays_and_borrows_tags_from_the_library(self):
        lib = [{"path": "Music/a.mp3", "title": "a", "artist": "A", "key": "8A", "bpm": "125.5", "genre": "tech house"}]
        sessions = [[play("a", path="Music/a.mp3", days_ago=2), play("a", path="Music/a.mp3"), play("b", "9A", 126, "Tech House")]]
        s = stats.build(lib, sessions, now=NOW)
        self.assertEqual((s["sets"], s["plays"], s["unique"]), (1, 3, 2))
        self.assertEqual(s["keys"][0], {"camelot": "8A", "plays": 2, "library": 1})
        self.assertEqual(s["genres"][0]["genre"], "Tech House")  # 'tech house' and 'Tech House' are one genre
        self.assertEqual(s["genres"][0]["plays"], 3)
        self.assertEqual([b["plays"] for b in s["bpm"]], [3])
        self.assertEqual(s["top_tracks"][0]["title"], "a")
        self.assertEqual(s["played_share"], 1.0)

    def test_loaded_but_not_played_is_left_out(self):
        s = stats.build([], [[play("a", "8A"), play("b", "9A", played=False)]], now=NOW)
        self.assertEqual(s["plays"], 1)

    def test_periods(self):
        old = [play("old", "1A", days_ago=200)]
        recent = [play("new", "2A", days_ago=10)]
        last = [play("last", "3A", days_ago=1)]
        sessions = [old, recent, last]
        self.assertEqual(stats.build([], sessions, "all", NOW)["sets"], 3)
        self.assertEqual([k["camelot"] for k in stats.build([], sessions, "90d", NOW)["keys"]], ["2A", "3A"])
        self.assertEqual([k["camelot"] for k in stats.build([], sessions, "last", NOW)["keys"]], ["3A"])

    def test_gaps(self):
        # Lots of 8A, 124 BPM house in the sets; the library is mostly 140 BPM techno with no 9A.
        lib = [{"path": f"Music/t{i}.mp3", "title": f"t{i}", "key": "8A" if i < 10 else "3B", "bpm": "141", "genre": "Techno"} for i in range(40)]
        lib += [{"path": f"Music/n{i}.mp3", "title": f"n{i}"} for i in range(3)]  # never analysed
        sessions = [[play(f"h{i}", "8A", 125, "House") for i in range(10)]]
        s = stats.build(lib, sessions, now=NOW)
        kinds = {g["kind"]: g for g in s["gaps"]}
        self.assertIn("Few tracks in 9A", [g["title"] for g in s["gaps"]])
        self.assertEqual(kinds["bpm"]["title"], "Short on 124–128 BPM")
        self.assertEqual(kinds["genre"]["title"], "Room for more House")
        self.assertIn("3 tracks without key or BPM", kinds["tags"]["title"])
        self.assertIn("43 tracks never played", kinds["unplayed"]["title"])

    def test_forgotten_favourites(self):
        sessions = [[play("fav", "8A", days_ago=100)] for _ in range(3)] + [[play("other", "8A", days_ago=1)]]
        s = stats.build([], sessions, now=NOW)
        self.assertEqual([t["title"] for t in s["forgotten"]], ["fav"])
        self.assertEqual(s["forgotten"][0]["plays"], 3)

    def test_empty(self):
        s = stats.build([], [], now=NOW)
        self.assertEqual((s["plays"], s["keys"], s["bpm"], s["gaps"]), (0, [], [], []))

    def test_endpoint(self):
        with tempfile.TemporaryDirectory() as d:
            serato = Path(d) / "_Serato_"
            (serato / "History" / "Sessions").mkdir(parents=True)
            write_db_v2(serato / "database V2", [{"path": "Music/a.mp3", "title": "a", "key": "8A", "bpm": "124", "genre": "House"}])
            write_session(serato / "History" / "Sessions" / "1.session",
                          [play("a", path="/Music/a.mp3"), play("b", "9A", 126)])
            state = State(SeratoSource(legacy_dir=serato, v4_dir=Path(d) / "none", extra_dirs=[]))
            srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                body = json.load(urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/api/stats?period=all"))
            finally:
                srv.shutdown()
            self.assertEqual((body["sets"], body["plays"]), (1, 2))
            self.assertEqual({k["camelot"] for k in body["keys"]}, {"8A", "9A"})
            self.assertEqual(body["genres"][0]["genre"], "House")  # borrowed from the library copy


if __name__ == "__main__":
    unittest.main()
