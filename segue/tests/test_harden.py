"""Regression tests for the December 2026 stress test: a 20,000-track library, 200 saved sets,
every endpoint fed bad input, and Serato writing its files while Segue reads them."""

import datetime as dt
import os
import random
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from ai_dj import app, mashup, recap
from ai_dj.matching import Settings, _same_track, suggest
from ai_dj.serato import SeratoSource

from .test_ai_dj import adat_entry, write_db_v2

KEYS = ["Am", "Em", "C", "G", "Bm", "F#m", "D", "A", "Dm", "Gm", "F", "Bb"]


def library(n, seed=1):
    """A library with the awkward cases: drive letters, backslashes, the same track twice,
    streams, tracks with no title, and acapellas and instrumentals."""
    rnd = random.Random(seed)
    out = []
    for i in range(n):
        kind = i % 9
        path = {0: f"C:\\Music\\t{i}.mp3", 1: f"Music/t{i}.mp3", 2: f"_{1000 + i}.scd", 3: f"Volumes/USB/t{i}.mp3"}.get(kind % 4)
        title = "" if kind == 8 else f"Track {i % (n // 2)}" + (" (Acapella)" if kind == 5 else " (Instrumental)" if kind == 6 else "")
        out.append({"path": path, "title": title, "artist": f"Artist {i % 7}", "key": rnd.choice(KEYS),
                    "bpm": str(round(rnd.uniform(118, 130), 2)), "genre": rnd.choice(["House", "Tech House", ""]),
                    "comment": f"Energy {rnd.randint(1, 9)}"})
    return out


def suggest_reference(playing, lib, s, already_played=()):
    """suggest() before it was sped up, checking every track with _same_track."""
    from ai_dj import matching

    out = []
    for cand in lib:
        if cand.get("missing") or _same_track(playing, cand) or any(_same_track(p, cand) for p in already_played):
            continue
        if matching.score_track(playing, cand, s, None, list(already_played)[-6:]) is not None:
            out.append(cand)
    return out


class TestFasterMatchingGivesTheSameAnswers(unittest.TestCase):
    def test_suggestions_leave_out_the_same_tracks(self):
        lib = library(600)
        s = Settings(limit=10_000)
        for seed in range(15):
            rnd = random.Random(seed)
            playing = dict(rnd.choice(lib))
            played = rnd.sample(lib, 8)
            if seed % 3 == 0:
                played.append({"path": playing["path"].upper(), "title": ""})  # same file, other spelling
            got = {(t["title"], t["file"]) for t in suggest(playing, lib, s, played)}
            want = {(t.get("title") or t["path"].rsplit("/", 1)[-1], None if t.get("stream") else t["path"])
                    for t in suggest_reference(playing, lib, s, played)}
            self.assertEqual(got, want, seed)

    def test_playing_track_without_a_title_still_matches_by_path(self):
        lib = library(50)
        playing = {"path": lib[1]["path"], "title": "", "key": "Am", "bpm": "124"}
        files = [t["file"] for t in suggest(playing, lib, Settings(limit=999), [])]
        self.assertNotIn(lib[1]["path"], files)

    def test_mashups_never_offer_a_track_on_a_deck(self):
        lib = library(400)
        playing = next(t for t in lib if "(Instrumental)" in t["title"])
        everything = mashup.find_mashups(playing, lib, [], 6.0, limit=10_000)
        self.assertTrue(everything)
        on_deck = [lib.index(next(t for t in lib if t["title"] == m["title"] and t["path"] == m["file"]))
                   for m in everything[:3] if m["file"]]
        decks = [dict(lib[i], path=lib[i]["path"].replace("/", "\\")) for i in on_deck]  # other spelling
        left = mashup.find_mashups(playing, lib, decks, 6.0, limit=10_000)
        self.assertEqual(len(left), len(everything) - len(on_deck))
        self.assertFalse({m["file"] for m in left} & {lib[i]["path"] for i in on_deck})

    def test_score_pair_order_of_checks_changes_nothing(self):
        lib = library(300)
        for playing in lib[:20]:
            for cand in lib:
                r = mashup.score_pair(playing, cand)
                if r:  # every pair it accepts still fits on key, tempo and role
                    self.assertIsNotNone(mashup.key_fit(playing["key"], cand["key"]))
                    self.assertIsNotNone(mashup.bpm_fit(playing["bpm"], cand["bpm"], 6.0))
                    self.assertIn(r["role"], ("vocal", "instrumental", "full"))


def _serato_with_history(d, sessions=30, per=12):
    root = Path(d) / "_Serato_"
    (root / "History" / "Sessions").mkdir(parents=True)
    lib = [{"path": f"Music/t{i}.mp3", "title": f"Track {i}", "artist": "A", "bpm": "124.00", "key": KEYS[i % 12]}
           for i in range(400)]
    write_db_v2(root / "database V2", lib)
    start = 1_700_000_000
    for s in range(sessions):
        f = root / "History" / "Sessions" / f"{s + 1}.session"
        f.write_bytes(b"".join(adat_entry(lib[(s * per + k) % 400]["path"], lib[(s * per + k) % 400]["title"], "A",
                                          start + s * 86400 + k * 300, deck=1 + k % 2, bpm=124, key="Am")
                               for k in range(per)))
        os.utime(f, (start + s * 86400 + 4000,) * 2)
    return root


class TestBigHistory(unittest.TestCase):
    def test_library_is_indexed_once_for_all_gigs(self):
        with tempfile.TemporaryDirectory() as d:
            src = SeratoSource(legacy_dir=_serato_with_history(d), v4_dir=Path(d) / "none", extra_dirs=[])
            st = app.State(src)
            st.refresh()
            real = recap._enricher
            with mock.patch("ai_dj.recap._enricher", side_effect=real) as made:
                gigs = recap.gigs(src.history_session_files(), st.library)
            self.assertEqual(made.call_count, 1)
            self.assertEqual(len(gigs), 30)

    def test_recap_and_stats_are_worked_out_once_per_change(self):
        with tempfile.TemporaryDirectory() as d:
            root = _serato_with_history(d)
            src = SeratoSource(legacy_dir=root, v4_dir=Path(d) / "none", extra_dirs=[])
            st = app.State(src, set_store=mock.Mock())
            st.recaps = recap.Recaps(folder=Path(d) / "recaps", serato_running=lambda: False)
            with mock.patch("ai_dj.recap.gigs", side_effect=recap.gigs) as gigs, \
                    mock.patch("ai_dj.stats.build", side_effect=app.stats.build) as build:
                first = app.recap_view(st, "")
                self.assertEqual(app.recap_view(st, ""), first)
                app.stats_view(st, "all")
                app.stats_view(st, "all")
                self.assertEqual(gigs.call_count, 1)
                self.assertEqual(build.call_count, 1)
                # Serato saves a new set: both are worked out again, and the new gig shows.
                new = root / "History" / "Sessions" / "99.session"
                new.write_bytes(b"".join(adat_entry(f"Music/t{k}.mp3", f"Track {k}", "A", 1_800_000_000 + k * 300,
                                                    bpm=124, key="Am") for k in range(12)))
                os.utime(new, (1_800_000_000 + 4000,) * 2)
                self.assertEqual(app.recap_view(st, "")["recap"]["id"], "99")
                app.stats_view(st, "all")
                self.assertEqual(build.call_count, 2)

    def test_whole_history_is_quick(self):
        with tempfile.TemporaryDirectory() as d:
            src = SeratoSource(legacy_dir=_serato_with_history(d, sessions=120), v4_dir=Path(d) / "none", extra_dirs=[])
            st = app.State(src)
            st.library = library(20_000)
            t = time.perf_counter()
            recap.gigs(src.history_session_files(), st.library)
            self.assertLess(time.perf_counter() - t, 5)  # was about a minute before the fix


class TestSessionFolder(unittest.TestCase):
    def test_newest_session_and_only_session_files(self):
        with tempfile.TemporaryDirectory() as d:
            sessions = Path(d) / "_Serato_" / "History" / "Sessions"
            sessions.mkdir(parents=True)
            for i, name in enumerate(["1.session", "2.session", "3.session.tmp", "notes.txt"]):
                (sessions / name).write_bytes(adat_entry("Music/a.mp3", name, "A", 1_700_000_000))
                os.utime(sessions / name, (1_700_000_000 + i,) * 2)
            (sessions / "4.session").mkdir()  # a folder by that name isn't a session
            os.utime(sessions / "4.session", (1_800_000_000,) * 2)
            src = SeratoSource(legacy_dir=Path(d) / "_Serato_", v4_dir=Path(d) / "none", extra_dirs=[])
            self.assertEqual(src._latest_session_file().name, "2.session")
            self.assertEqual([f.name for f, _ in src.history_session_files()], ["1.session", "2.session"])

    def test_no_history_folder(self):
        with tempfile.TemporaryDirectory() as d:
            src = SeratoSource(legacy_dir=Path(d) / "_Serato_", v4_dir=Path(d) / "none", extra_dirs=[])
            self.assertIsNone(src._latest_session_file())
            self.assertEqual(src.history_session_files(), [])
            self.assertEqual(src.session_history(), [])

    def test_deleted_sets_are_let_go(self):
        with tempfile.TemporaryDirectory() as d:
            root = _serato_with_history(d, sessions=3)
            src = SeratoSource(legacy_dir=root, v4_dir=Path(d) / "none", extra_dirs=[])
            src.history_session_files()
            self.assertEqual(len(src._session_cache), 3)
            (root / "History" / "Sessions" / "1.session").unlink()
            self.assertEqual(len(src.history_session_files()), 2)
            self.assertEqual(len(src._session_cache), 2)


class TestRecapInput(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.st = app.State(mock.Mock(), set_store=mock.Mock())
        self.st.recaps = recap.Recaps(folder=Path(self.d.name), serato_running=lambda: False)

    def tearDown(self):
        self.d.cleanup()

    def test_names_lose_control_characters(self):
        self.st.recaps.rename("g1", "Club\x00 Night\n\t 2")
        self.assertEqual(self.st.recaps.names(), {"g1": "Club Night 2"})

    def test_odd_bodies_are_refused_without_saving(self):
        for body in ({"id": ["g1"]}, {"id": None}, {"id": "g1", "name": {"a": 1}}, {"id": "g1", "name": 5}):
            self.assertIn("error", app.recap_post(self.st, "/api/recap/rename", body), body)
        for action in ("seen", "rename"):
            self.assertIn("error", app.recap_post(self.st, f"/api/recap/{action}", {"id": "../"}))
        self.assertEqual(self.st.recaps.names(), {})
        self.assertEqual(self.st.recaps.seen(), set())

    def test_stay_and_hold_need_no_gig(self):
        self.assertEqual(app.recap_post(self.st, "/api/recap/stay", {}), {"ok": True})
        self.assertEqual(app.recap_post(self.st, "/api/recap/hold", {}), {"ok": True})

    def test_clearing_a_name_still_works(self):
        app.recap_post(self.st, "/api/recap/rename", {"id": "g1", "name": "Venue"})
        app.recap_post(self.st, "/api/recap/rename", {"id": "g1", "name": None})
        self.assertEqual(self.st.recaps.names(), {})


class TestGuide(unittest.TestCase):
    def test_legend_matches_the_marks_in_the_list(self):
        html = (Path(app.__file__).parent / "ui.html").read_text(encoding="utf-8")
        # SoundCloud tracks carry no mark any more; files on the computer get a grey one.
        self.assertNotIn("dot-eg\"></i>SoundCloud", html)
        self.assertIn("dot-eg\"></i>File on this computer", html)


if __name__ == "__main__":
    unittest.main()
