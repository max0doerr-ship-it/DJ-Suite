import json
import os
import tempfile
import threading
import unittest
import unittest.mock
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from ai_dj import sets
from ai_dj.app import State, make_handler
from ai_dj.serato import SeratoSource

from .test_ai_dj import adat_entry


def a_set(*titles, id="abc", updated="2026-10-11T20:00:00Z"):
    return {"segue_set": 1, "id": id, "name": "Friday", "updated": updated,
            "tracks": [{"title": t, "artist": "DJ", "bpm": 124, "key": "8A"} for t in titles]}


class TestMatching(unittest.TestCase):
    def test_same_track_by_name(self):
        self.assertTrue(sets.same_track({"title": "Night Drive", "artist": "Kito"}, {"title": "night  drive", "artist": "KITO"}))
        self.assertTrue(sets.same_track({"title": "Night Drive (Original Mix)", "artist": "Kito"}, {"title": "Night Drive", "artist": "Kito"}))
        # SoundCloud uploads often put the artist in the title, or leave it out
        self.assertTrue(sets.same_track({"title": "Kito - Night Drive", "artist": ""}, {"title": "Night Drive", "artist": "Kito"}))
        self.assertTrue(sets.same_track({"title": "Night Drive", "artist": ""}, {"title": "Night Drive", "artist": "Kito"}))
        self.assertFalse(sets.same_track({"title": "Night Drive", "artist": "Kito"}, {"title": "Night Drive", "artist": "Someone"}))
        self.assertFalse(sets.same_track({"title": "Night", "artist": "Kito"}, {"title": "Night Drive", "artist": "Kito"}))


class TestValidate(unittest.TestCase):
    def test_rejects_other_files(self):
        for bad in ([], {"tracks": []}, {"segue_set": 1, "tracks": "x"}, {"segue_set": 1, "tracks": [{"artist": "no title"}]}):
            with self.assertRaises(ValueError):
                sets.validate(bad)

    def test_cleans_fields_and_id(self):
        s = sets.validate({"segue_set": 1, "id": "../../evil", "name": "  A   set ", "tracks": [{"title": "T", "bpm": 120, "x": {"y": 1}, "energy": True}]})
        self.assertEqual(s["id"], "evil")
        self.assertEqual(s["name"], "A set")
        self.assertEqual(s["tracks"], [{"title": "T", "bpm": 120}])

    def test_odd_values_in_a_track(self):
        s = sets.validate({"segue_set": 1, "tracks": [
            {"title": 1999, "artist": 5, "key": 3, "bpm": float("nan"), "energy": float("inf"), "length": 10 ** 400}]})
        self.assertEqual(s["tracks"], [{"title": "1999", "artist": "5", "key": "3"}])


class TestStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.store = sets.SetStore(self.dir / "sets", downloads=self.dir / "Downloads")

    def tearDown(self):
        self.tmp.cleanup()

    def test_save_list_delete(self):
        self.store.save(a_set("One", "Two"))
        self.assertEqual([(s["name"], s["count"]) for s in self.store.list()], [("Friday", 2)])
        self.store.delete("abc")
        self.assertEqual(self.store.list(), [])

    def test_older_copy_does_not_replace_newer(self):
        self.store.save(a_set("One", "Two", updated="2026-10-11T21:00:00Z"))
        self.store.save(a_set("Old", updated="2026-10-01T00:00:00Z"))
        self.assertEqual(self.store.get("abc")["tracks"][0]["title"], "One")

    def test_a_download_in_use_is_picked_up_later(self):
        """A virus scan or the browser can still hold the file at the first look."""
        dl = self.dir / "Downloads"
        dl.mkdir(exist_ok=True)
        (dl / "Friday.segue-set.json").write_text(json.dumps(a_set("One")), encoding="utf-8")
        with unittest.mock.patch.object(Path, "read_text", side_effect=PermissionError):
            self.assertEqual(self.store.pick_up_downloads(), [])
        self.assertEqual(self.store.pick_up_downloads(), ["abc"])
        self.assertEqual(self.store.pick_up_downloads(), [])

    def test_picks_up_set_files_from_downloads(self):
        dl = self.dir / "Downloads"
        dl.mkdir()
        (dl / "Friday.segue-set.json").write_text(json.dumps(a_set("One")), encoding="utf-8")
        (dl / "Friday.segue-set (1).json").write_text(json.dumps(a_set("One", "Two", id="xyz")), encoding="utf-8")
        (dl / "other.json").write_text("{}", encoding="utf-8")
        (dl / "broken.segue-set.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(sorted(s["id"] for s in self.store.list()), ["abc", "xyz"])

    def test_changed_in_two_places_keeps_both(self):
        """The set builder open on the computer and on the phone, both with the same set."""
        base = self.store.save(a_set("A"))["updated"]
        phone = self.store.save(a_set("A", "B", updated="2026-10-11T21:00:00Z"), base)
        tab = self.store.save(a_set("A", "C", updated="2026-10-11T22:00:00Z"), base)
        self.assertNotEqual(tab["id"], phone["id"])
        self.assertEqual([t["title"] for t in self.store.get(phone["id"])["tracks"]], ["A", "B"])
        self.assertEqual([t["title"] for t in self.store.get(tab["id"])["tracks"]], ["A", "C"])
        self.assertEqual(tab["name"], "Friday (2)")

    def test_a_change_counts_even_when_the_clock_is_behind(self):
        """Last saved from a phone whose clock is ahead: the change was dropped, and still said "Saved"."""
        base = self.store.save(a_set("A", updated="2026-10-11T20:05:00.500Z"))["updated"]
        for titles in (("A", "B"), ("A", "B", "C")):
            s = self.store.save(a_set(*titles, updated="2026-10-11T20:01:00.000Z"), base)
            self.assertEqual(s["id"], "abc")
            self.assertEqual(len(self.store.get("abc")["tracks"]), len(titles))
            self.assertGreater(s["updated"], base)
            base = s["updated"]

    def test_follows_a_set_as_tracks_load(self):
        self.store.save(a_set("One", "Two", "Three"))
        before = [{"title": "Two", "artist": "DJ"}]  # played earlier tonight, before the set
        self.store.start("abc", before)
        s = self.store.follow("abc", before)
        self.assertEqual((s["done"], s["up_next"]), ([], 0))
        s = self.store.follow("abc", before + [{"title": "One", "artist": "DJ"}])
        self.assertEqual((s["done"], s["up_next"]), ([0], 1))
        # skipping ahead: Three loaded, Two never was
        s = self.store.follow("abc", before + [{"title": "One", "artist": "DJ"}, {"title": "Three", "artist": "DJ"}])
        self.assertEqual((s["done"], s["up_next"]), ([0, 2], 1))
        self.store.mark("abc", 1, True)
        s = self.store.follow("abc", [])
        self.assertEqual((s["done"], s["up_next"]), ([0, 1, 2], None))
        self.store.reset("abc")
        self.assertEqual(self.store.follow("abc", [])["done"], [])

    def test_goes_on_when_progress_cannot_be_saved(self):
        """A full disk, or a virus scan holding the file: Live asks for this all the time and must get an answer."""
        self.store.save(a_set("A", "B"))
        self.store.start("abc", [])
        with unittest.mock.patch("ai_dj.sets.os.replace", side_effect=OSError(28, "No space left on device")):
            s = self.store.follow("abc", [{"title": "A", "artist": "DJ"}])
        self.assertEqual((s["done"], s["up_next"]), ([0], 1))

    def test_damaged_progress(self):
        self.store.save(a_set("A", "B"))
        for p in ({"done": None}, {"done": 5}, {"done": ["x", 1.5, 0]}, {"done": [0], "baseline": [["x"]]}):
            (self.store.folder / sets.PROGRESS_FILE).write_text(json.dumps({"abc": {**p, "active": True}}))
            self.assertEqual(len(self.store.list()), 1)
            self.assertIn(self.store.follow("abc", [])["up_next"], (0, 1))
            self.store.mark("abc", 1, True)

    def test_a_track_loaded_before_play_counts_when_loaded_again(self):
        """It was never ticked off, so the set never finished."""
        self.store.save(a_set("One", "Two"))
        one, two = {"title": "One", "artist": "DJ"}, {"title": "Two", "artist": "DJ"}
        self.store.start("abc", [two, two])
        self.assertEqual(self.store.follow("abc", [two, two, one])["done"], [0])
        s = self.store.follow("abc", [two, two, one, two])
        self.assertEqual((s["done"], s["up_next"]), ([0, 1], None))

    def test_not_followed_until_started(self):
        self.store.save(a_set("One", "Two"))
        s = self.store.follow("abc", [{"title": "One", "artist": "DJ"}])
        self.assertEqual((s["active"], s["done"]), (False, []))

    def test_changed_order_starts_fresh(self):
        self.store.save(a_set("One", "Two"))
        self.store.mark("abc", 0, True)
        self.store.save(a_set("Two", "One", updated="2026-10-11T22:00:00Z"))
        self.assertEqual(self.store.follow("abc", [])["done"], [])


    def test_changing_the_set_you_play_goes_on(self):
        """A track added or moved in the middle of a set: Live stopped following it."""
        self.store.save(a_set("One", "Two", "Three", "One"))
        self.store.start("abc", [{"title": "Earlier", "artist": "DJ"}])
        self.store.mark("abc", 0, True)
        self.store.mark("abc", 1, True)
        self.store.save(a_set("New", "Two", "One", "Extra", "Three", "One", updated="2026-10-11T22:00:00Z"))
        s = self.store.follow("abc", [])
        self.assertEqual((s["active"], s["done"], s["up_next"]), (True, [1, 2], 3))
        self.assertEqual(self.store.active_id(), "abc")
        s = self.store.follow("abc", [{"title": "Earlier", "artist": "DJ"}, {"title": "Extra", "artist": "DJ"}])
        self.assertEqual((s["done"], s["up_next"]), ([1, 2, 3], 4))


class TestCatalog(unittest.TestCase):
    def test_streams_first_without_duplicates(self):
        lib = [
            {"path": "Music/a.mp3", "title": "Local", "artist": "X", "bpm": "124.00", "key": "Am", "comment": "Energy 6"},
            {"path": "_1.scd", "stream": "SoundCloud", "title": "Cloud", "artist": "Y", "bpm": 125, "key": "8A"},
            {"path": "_2.scd", "stream": "SoundCloud", "title": "cloud", "artist": "y"},
            {"path": "Music/b.mp3", "title": "", "artist": "nameless"},
        ]
        out = sets.catalog(lib)
        self.assertEqual([t["title"] for t in out], ["Cloud", "Local"])
        self.assertEqual(out[0]["path"], "_1.scd")
        self.assertIsNone(out[1]["path"])  # file paths stay on this computer
        self.assertEqual((out[1]["camelot"], out[1]["energy"], out[1]["bpm"]), ("8A", 6, 124.0))


class TestApi(unittest.TestCase):
    def test_play_through_a_set(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            sessions = d / "_Serato_" / "History" / "Sessions"
            sessions.mkdir(parents=True)
            session = sessions / "1.session"
            session.write_bytes(adat_entry("_9.scd", "Warm Up", "DJ", 1_700_000_000, bpm=120, key="8A"))
            store = sets.SetStore(d / "sets", downloads=d / "Downloads")
            state = State(SeratoSource(legacy_dir=d / "_Serato_", v4_dir=d / "none", extra_dirs=[]), store)
            srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            get = lambda p: json.load(urllib.request.urlopen(base + p))

            def post(p, body):
                req = urllib.request.Request(base + p, json.dumps(body).encode(), {"Content-Type": "application/json"})
                return json.load(urllib.request.urlopen(req))
            try:
                cat = get("/api/catalog")
                self.assertEqual([t["title"] for t in cat["tracks"]], ["Warm Up"])
                self.assertIn(b"Setwing Sets", urllib.request.urlopen(base + "/builder").read())
                self.assertEqual(post("/api/sets/save", {"set": a_set("Warm Up", "Peak", "Close")})["id"], "abc")
                self.assertIn("error", post("/api/sets/save", {"set": {"nope": 1}}))
                other = post("/api/sets/save", {"set": a_set("Peak"), "base": "an older version"})
                self.assertNotEqual(other["id"], "abc")
                post("/api/sets/delete", {"id": other["id"]})
                self.assertEqual([s["name"] for s in get("/api/sets")["sets"]], ["Friday"])
                post("/api/sets/start", {"id": "abc"})
                self.assertEqual(get("/api/state")["set_next"]["track"]["title"], "Warm Up")  # loaded before Play
                # Load "Peak" onto a deck
                session.write_bytes(session.read_bytes() + adat_entry("_8.scd", "Peak", "DJ", 1_700_000_100, deck=2))
                os.utime(session, (1_800_000_000, 1_800_000_000))
                s = get("/api/set?id=abc")
                self.assertEqual((s["done"], s["up_next"]), ([1], 2))  # jumped in at Peak, so Close is next
                nxt = get("/api/state")["set_next"]
                self.assertEqual((nxt["track"]["title"], nxt["played"]), ("Close", 1))
                post("/api/sets/stop", {})
                self.assertIsNone(get("/api/state")["set_next"])
                self.assertIn("error", get("/api/set?id=missing"))
            finally:
                srv.shutdown()


if __name__ == "__main__":
    unittest.main()
