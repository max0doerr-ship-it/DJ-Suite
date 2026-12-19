import base64
import datetime as dt
import json
import tempfile
import threading
import unittest
import unittest.mock
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from ai_dj import recap, sets
from ai_dj.app import State, make_handler
from ai_dj.serato import SeratoSource

from .test_ai_dj import write_db_v2
from .test_stats import write_session

NIGHT = dt.datetime(2026, 10, 10, 22, 0)  # a Saturday
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def play(title, key=None, bpm=None, minutes=0, path=None, played=True, end=None):
    e = {"path": path or f"Music/{title}.mp3", "title": title, "artist": "A", "key": key, "bpm": bpm,
         "played": played, "start_time": NIGHT + dt.timedelta(minutes=minutes)}
    if end is not None:
        e["end_time"] = NIGHT + dt.timedelta(minutes=end)
    return e


def gig():
    # 'b' is logged twice at the same second, like real SoundCloud plays.
    return [play("a", "8A", 124, 0), play("b", "9A", 125, 4), play("b", "9A", 125, 4),
            play("c", "3B", 126, 9), play("d", "3B", 140, 15), play("e", None, None, 20, end=25),
            play("x", "1A", 120, 22, played=False)]


class TestRecap(unittest.TestCase):
    def test_build(self):
        r = recap.build("s1", recap.plays(gig(), []), {})
        self.assertEqual(r["tracks"], 5)  # the double log counts once, the unplayed load not at all
        self.assertEqual((r["start"], r["end"], r["minutes"]), ("22:00", "22:25", 25))
        self.assertEqual((r["bpm_low"], r["bpm_high"], r["bpm_avg"]), (124, 140, 129))
        self.assertEqual(r["name"], "Saturday night")
        self.assertEqual(r["date"], "Sat 10 Oct 2026")
        # a->b one step, b->c key change, c->d tempo jump, d->e no key or BPM
        self.assertEqual(r["mixes"], {"smooth": 1, "key": 1, "tempo": 1, "unknown": 1})
        self.assertEqual([p["at"] for p in r["curve"]], [0, 4, 9, 15])

    def test_streams_borrow_key_and_bpm_from_the_library(self):
        lib = [{"path": "_123.scd", "title": "s", "artist": "A", "key": "8A", "bpm": "124"}]
        p = recap.plays([play("s", path="_123.scd"), play("a", "8A", 124, 5), play("b", "8A", 124, 9)], lib)
        self.assertEqual((p[0]["key"], p[0]["stream"]), ("8A", "SoundCloud"))
        r = recap.build("s1", p, {})
        self.assertEqual((r["streamed"], r["mixes"]["smooth"]), (1, 2))

    def test_real_world_history(self):
        # What Max's real history does: Serato left open, so the last track "ends" days later;
        # previews and an A-B-A check between real plays; a half-time BPM reading.
        entries = [play("a", "8A", 128, 0), play("peek", "8A", 128, 3, end=3.2), play("b", "8A", 128, 5),
                   play("b2", "8A", 64, 9), play("a", "8A", 128, 10), play("c", "8A", 130, 14, end=60 * 24 * 3)]
        r = recap.build("s1", recap.plays(entries, []), {})
        self.assertEqual(r["tracks"], 5)  # the 12-second preview is gone; 'a' again at 10 is a new play
        self.assertEqual(r["minutes"], 29)  # the last track counts 15 minutes, not three days
        self.assertEqual((r["bpm_low"], r["bpm_high"]), (128, 130))  # 64 is 128 at half time
        aba = [play("a", "8A", 128, 0), play("b", "8A", 128, 1), play("a", "8A", 128, 2), play("c", "8A", 128, 20)]
        self.assertEqual([e["title"] for e in recap.plays([aba[0], aba[2], aba[3]], [])], ["a", "c"])

    def test_one_serato_run_over_two_nights(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "9.session"
            night1 = [play(t, "8A", 128, m) for t, m in (("a", 0), ("b", 5), ("c", 10), ("d", 15))]
            night2 = [play(t, "8A", 128, 60 * 24 + m) for t, m in (("e", 0), ("f", 5), ("g", 10), ("h", 15))]
            quick = [play(t, "8A", 128, 60 * 48 + m) for t, m in (("i", 0), ("j", 0.5), ("k", 1))]
            got = recap.gigs([(f, night1 + night2 + quick)], [])
            self.assertEqual([(g, len(p)) for g, p in got], [("9", 4), ("9-2", 4)])  # 3 tracks in a minute isn't a gig

    def test_only_unplayed_loads_is_no_gig(self):
        self.assertEqual(recap.plays([play(t, minutes=m, played=False) for t, m in (("a", 0), ("b", 5), ("c", 10))], []), [])

    def test_names(self):
        self.assertEqual(recap.default_name(dt.datetime(2026, 10, 11, 1, 30)), "Saturday night")  # after midnight
        self.assertEqual(recap.default_name(dt.datetime(2026, 10, 11, 15, 0)), "Sunday afternoon")
        with tempfile.TemporaryDirectory() as d:
            store = recap.Recaps(Path(d))
            store.rename("s1", "  Club   Ost ")
            r = recap.build("s1", recap.plays(gig(), []), store.names())
            self.assertEqual((r["name"], r["named"]), ("Club Ost", True))
            store.rename("s1", "")
            self.assertEqual(store.names(), {})

    def test_short_sessions_are_not_gigs(self):
        files = [(Path("1.session"), [play("a"), play("b")]), (Path("2.session"), gig())]
        gigs = recap.gigs(files, [])
        self.assertEqual([g for g, _ in gigs], ["2"])
        self.assertEqual(recap.history(gigs, {})[0]["tracks"], 5)

    def test_as_set_goes_into_the_sets_tab(self):
        r = recap.build("s1", recap.plays(gig(), []), {"s1": "Club Ost"})
        with tempfile.TemporaryDirectory() as d:
            store = sets.SetStore(Path(d))
            s = store.save(recap.as_set(r))
            self.assertEqual((s["id"], s["name"]), ("gig-s1", "Club Ost"))
            self.assertEqual([t["title"] for t in store.get("gig-s1")["tracks"]], ["a", "b", "c", "d", "e"])
            self.assertEqual(store.get("gig-s1")["tracks"][0]["camelot"], "8A")

    def test_share_card(self):
        r = recap.build("s1", recap.plays(gig(), []), {"s1": 'Club: "Ost"'})
        with tempfile.TemporaryDirectory() as d:
            path = recap.save_card(r, "data:image/png;base64," + base64.b64encode(PNG).decode(), Path(d))
            self.assertEqual(path.name, "Segue Club Ost Sat 10 Oct 2026 2200.png")
            self.assertEqual(path.read_bytes(), PNG)
            for bad in ("data:text/html;base64,PGh0bWw+", "data:image/png;base64,PGh0bWw+", "data:image/png;base64,***"):
                with self.assertRaises(ValueError):
                    recap.save_card(r, bad, Path(d))

    def test_offered_once_after_serato_closes(self):
        running = [None]
        with tempfile.TemporaryDirectory() as d:
            store = recap.Recaps(Path(d), serato_running=lambda: running[0])
            gigs = [("s1", recap.plays(gig(), []))]
            later = NIGHT + dt.timedelta(hours=1)
            self.assertIsNone(store.pending(gigs, later))  # can't tell whether Serato is open
            running[0] = False
            self.assertIsNone(store.pending(gigs, later))  # Serato wasn't open while Segue was
            running[0] = True
            self.assertIsNone(store.pending(gigs, later))  # still playing
            running[0] = False
            self.assertEqual(store.pending(gigs, later), "s1")
            self.assertIsNone(store.pending(gigs, NIGHT + dt.timedelta(days=2)))  # too long ago
            store.mark_seen("s1")
            self.assertIsNone(store.pending(gigs, later))

    def test_endpoints(self):
        with tempfile.TemporaryDirectory() as d:
            serato = Path(d) / "_Serato_"
            sessions = serato / "History" / "Sessions"
            sessions.mkdir(parents=True)
            write_db_v2(serato / "database V2", [{"path": "Music/a.mp3", "title": "a", "key": "8A", "bpm": "124"}])
            write_session(sessions / "7.session", [play("a", path="/Music/a.mp3"), play("b", "9A", 125, 4), play("c", "9A", 126, 12)])
            state = State(SeratoSource(legacy_dir=serato, v4_dir=Path(d) / "none", extra_dirs=[]),
                          set_store=sets.SetStore(Path(d) / "sets"))
            state.recaps = recap.Recaps(Path(d) / "recaps", serato_running=lambda: False)
            srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{srv.server_address[1]}"

            def post(path, body):
                req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
                                             headers={"Content-Type": "application/json"})
                return json.load(urllib.request.urlopen(req))

            try:
                body = json.load(urllib.request.urlopen(base + "/api/recap"))
                self.assertEqual((body["recap"]["id"], body["recap"]["tracks"]), ("7", 3))
                self.assertEqual(body["recap"]["mixes"]["smooth"], 2)  # 'a' got its key from the library
                self.assertEqual(post("/api/recap/rename", {"id": "7", "name": "Club Ost"}), {"ok": True})
                self.assertEqual(json.load(urllib.request.urlopen(base + "/api/recap?id=7"))["gigs"][0]["name"], "Club Ost")
                saved = post("/api/recap/save-set", {"id": "7"})
                self.assertEqual(saved["id"], "gig-7")
                self.assertEqual(state.sets.list()[0]["count"], 3)
                downloads = Path(d) / "dl"
                with unittest.mock.patch.dict("os.environ", {"SEGUE_DOWNLOADS": str(downloads)}):
                    card = post("/api/recap/card", {"id": "7", "png": "data:image/png;base64," + base64.b64encode(PNG).decode()})
                self.assertTrue((downloads / card["file"]).exists())
                self.assertIn("error", post("/api/recap/save-set", {"id": "nope"}))
                self.assertIsNone(json.load(urllib.request.urlopen(base + "/api/recap/pending"))["gig"])  # Serato never seen open
            finally:
                srv.shutdown()
                srv.server_close()


class TestCloseWithSerato(unittest.TestCase):
    """Serato closed after a gig: Segue stays open for the recap offer instead of quitting."""

    def state(self, running=False):
        from types import SimpleNamespace
        return SimpleNamespace(closing_at=0.0, recaps=SimpleNamespace(serato_running=lambda: running))

    def test_holds_only_after_a_real_gig(self):
        from ai_dj import app

        for gig, held in ((None, False), ({"tracks": 2}, False), ({"tracks": 3}, True)):
            st = self.state()
            with unittest.mock.patch.object(app, "recap_pending", return_value={"gig": gig}), \
                    unittest.mock.patch.object(app, "_quit_when_due"):
                self.assertEqual(app.close_with_serato(st), held)
            self.assertEqual(bool(st.closing_at), held)

    def test_quits_when_the_minute_is_up_unless_used_or_serato_is_back(self):
        from ai_dj import app

        quits = []
        st = self.state()
        st.closing_at = 1.0  # long past
        app._quit_when_due(st, sleep=lambda s: None, quit=lambda: quits.append(1))
        self.assertEqual(quits, [1])

        st = self.state(running=True)
        st.closing_at = 1.0
        app._quit_when_due(st, sleep=lambda s: None, quit=lambda: quits.append(2))
        self.assertEqual((quits, st.closing_at), ([1], 0.0))

        st = self.state()  # "stay": the countdown was cancelled
        app._quit_when_due(st, sleep=lambda s: None, quit=lambda: quits.append(3))
        self.assertEqual(quits, [1])


if __name__ == "__main__":
    unittest.main()
