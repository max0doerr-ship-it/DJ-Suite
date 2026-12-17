import json
import sqlite3
import struct
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from ai_dj.app import State, make_handler
from ai_dj.matching import Settings, energy_of, key_score, suggest, to_camelot
from ai_dj.serato import SeratoSource, stream_service
from ai_dj.learning import StyleModel, key_move
from ai_dj.serato_binary import read_database_v2, read_session

FIX = Path(__file__).parent / "fixtures"


def rec(tag: str, value: bytes) -> bytes:
    return tag.encode() + struct.pack(">I", len(value)) + value


def txt(s: str) -> bytes:
    return s.encode("utf-16-be")


def write_db_v2(path: Path, tracks: list[dict]) -> None:
    tags = {"path": "pfil", "title": "tsng", "artist": "tart", "genre": "tgen",
            "bpm": "tbpm", "key": "tkey", "comment": "tcom"}
    out = rec("vrsn", txt("2.0/Serato Scratch LIVE Database"))
    for t in tracks:
        out += rec("otrk", b"".join(rec(tags[k], txt(str(v))) for k, v in t.items()))
    path.write_bytes(out)


LIB = [
    {"path": "Music/a.mp3", "title": "Anchor", "artist": "X", "genre": "Tech House", "bpm": "124.00", "key": "Am", "comment": "8A - Energy 6"},
    {"path": "Music/b.mp3", "title": "Adjacent", "artist": "Y", "genre": "Tech House", "bpm": "125.00", "key": "Em", "comment": "Energy 7"},
    {"path": "Music/c.mp3", "title": "Relative", "artist": "Z", "genre": "House", "bpm": "122.00", "key": "C", "comment": "Energy 5"},
    {"path": "Music/d.mp3", "title": "Clash", "artist": "W", "genre": "Tech House", "bpm": "124.00", "key": "F#", "comment": "Energy 6"},
    {"path": "Music/e.mp3", "title": "Too Fast", "artist": "V", "genre": "Tech House", "bpm": "140.00", "key": "Am", "comment": "Energy 6"},
    {"path": "Music/f.mp3", "title": "Half Time", "artist": "U", "genre": "Tech House", "bpm": "62.00", "key": "Am", "comment": "Energy 6"},
    {"path": "Music/g.mp3", "title": "Wrong Genre", "artist": "T", "genre": "Drum & Bass", "bpm": "124.00", "key": "Am", "comment": "Energy 6"},
]


class TestKeys(unittest.TestCase):
    def test_camelot(self):
        self.assertEqual(to_camelot("Am"), (8, "A"))
        self.assertEqual(to_camelot("C"), (8, "B"))
        self.assertEqual(to_camelot("G#m"), (1, "A"))
        self.assertEqual(to_camelot("Abm"), (1, "A"))
        self.assertEqual(to_camelot("Db"), (3, "B"))
        self.assertEqual(to_camelot("11A"), (11, "A"))
        self.assertEqual(to_camelot("1m"), (8, "A"))  # Open Key
        self.assertIsNone(to_camelot("nonsense"))

    def test_compat(self):
        self.assertEqual(key_score("Am", "Am"), 1.0)
        self.assertGreater(key_score("Am", "Em"), 0.8)
        self.assertGreater(key_score("Am", "C"), 0.8)
        self.assertEqual(key_score("Am", "F#"), 0.0)

    def test_energy(self):
        self.assertEqual(energy_of({"comment": "8A - Energy 6"}), 6)
        self.assertEqual(energy_of({"comment": "8A - 7"}), 7)
        self.assertIsNone(energy_of({"comment": "great tune"}))


class TestSuggest(unittest.TestCase):
    def test_all_filters(self):
        titles = [s["title"] for s in suggest(LIB[0], LIB, Settings())]
        self.assertEqual(set(titles), {"Adjacent", "Relative", "Half Time"})
        self.assertNotIn("Anchor", titles)

    def test_filters_toggle(self):
        s = Settings()
        s.filters["genre"] = False
        self.assertIn("Wrong Genre", [x["title"] for x in suggest(LIB[0], LIB, s)])
        s.filters["key"] = False
        self.assertIn("Clash", [x["title"] for x in suggest(LIB[0], LIB, s)])

    def test_excludes_played(self):
        titles = [s["title"] for s in suggest(LIB[0], LIB, Settings(), [LIB[1]])]
        self.assertNotIn("Adjacent", titles)

    def test_excludes_played_even_if_named_slightly_differently(self):
        # e.g. played from SoundCloud, also in the library as a file
        streamed = {"path": "_1.scd", "title": "  adjacent ", "artist": LIB[1].get("artist", "").upper()}
        titles = [s["title"] for s in suggest(LIB[0], LIB, Settings(), [streamed])]
        self.assertNotIn("Adjacent", titles)

    def test_unknown_on_playing_track_is_skipped(self):
        playing = {"title": "No Energy", "bpm": 124, "key": "Am", "genre": "Tech House"}
        self.assertTrue(suggest(playing, LIB, Settings()))


class TestSeratoFiles(unittest.TestCase):
    def test_real_mac_session(self):
        e = read_session(FIX / "mac-2.4.session")
        self.assertEqual(len(e), 18)
        self.assertEqual(e[-1]["title"], "Lakini's Juice")
        self.assertEqual(e[-1]["key"], "C#m")
        self.assertEqual(e[-1]["bpm"], 91)

    def test_last_loaded_track_wins_in_real_session(self):
        # Suggestions follow the newest entry in the real TIDAL set, whatever its played flag.
        with tempfile.TemporaryDirectory() as d:
            sessions = Path(d) / "_Serato_" / "History" / "Sessions"
            sessions.mkdir(parents=True)
            (sessions / "1.session").write_bytes((FIX / "win-tidal.session").read_bytes())
            src = SeratoSource(legacy_dir=Path(d) / "_Serato_", v4_dir=Path(d) / "none", extra_dirs=[])
            latest, _, played = src.now_playing()
        entries = read_session(FIX / "win-tidal.session")
        self.assertEqual(latest["title"], entries[-1]["title"])
        self.assertTrue(all(e.get("played") for e in played))

    def test_real_windows_session(self):
        e = read_session(FIX / "win-2.5.session")
        self.assertEqual([x["deck"] for x in e], [1, 2, 1])

    def test_database_v2_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            write_db_v2(Path(d) / "database V2", LIB)
            tracks = read_database_v2(Path(d) / "database V2")
        self.assertEqual(len(tracks), len(LIB))
        self.assertEqual(tracks[0]["key"], "Am")
        self.assertEqual(tracks[0]["comment"], "8A - Energy 6")

    def test_external_drive_library_is_merged(self):
        with tempfile.TemporaryDirectory() as d:
            main, usb = Path(d) / "Music" / "_Serato_", Path(d) / "USB" / "_Serato_"
            main.mkdir(parents=True); usb.mkdir(parents=True)
            write_db_v2(main / "database V2", LIB[:2])
            write_db_v2(usb / "database V2", [{"path": "Tracks/x.mp3", "title": "On USB", "bpm": "124", "key": "Am"}])
            src = SeratoSource(legacy_dir=main, v4_dir=Path(d) / "none", extra_dirs=[usb])
            tracks = src.load_library()
        self.assertEqual(len(tracks), 3)
        self.assertEqual(Path(tracks[-1]["path"]), Path(d) / "USB" / "Tracks" / "x.mp3")

    def test_serato4_history(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "master.sqlite"
            c = sqlite3.connect(db)
            c.executescript("""
                CREATE TABLE history_session (id INTEGER PRIMARY KEY, start_time INTEGER, end_time INTEGER);
                CREATE TABLE history_entry (id INTEGER PRIMARY KEY, session_id INTEGER, file_name TEXT,
                    portable_id TEXT, name TEXT, artist TEXT, genre TEXT, bpm REAL, key TEXT,
                    deck TEXT, played INTEGER, start_time INTEGER);
                INSERT INTO history_session VALUES (1, 100, 200), (2, 300, -1);
                INSERT INTO history_entry VALUES (1, 1, 'old.mp3', 'Music/old.mp3', 'Old', 'A', 'House', 120, 'Am', '1', 1, 110);
                INSERT INTO history_entry VALUES (2, 2, 'a.mp3', 'Music/a.mp3', 'Anchor', 'X', 'Tech House', 124, 'Am', '1', 1, 310);
                INSERT INTO history_entry VALUES (3, 2, 'b.mp3', 'Music/b.mp3', 'Cued', 'Y', 'House', 125, 'Em', '2', 0, 320);
            """)
            c.commit(); c.close()
            src = SeratoSource(legacy_dir=Path(d) / "none", v4_dir=Path(d), extra_dirs=[])
            latest, decks, played = src.now_playing()
        self.assertEqual(latest["title"], "Cued")  # the last track loaded counts, played or not
        self.assertEqual(set(decks), {"1", "2"})
        self.assertEqual(len(played), 1)


def adat_entry(path, title, artist, ts, deck=1, played=1, bpm=0, key=None, genre=None):
    f = lambda n, v: struct.pack(">II", n, len(v)) + v
    body = f(2, txt(path)) + f(6, txt(title)) + f(7, txt(artist)) + f(15, struct.pack(">I", bpm))
    body += f(28, struct.pack(">I", ts)) + f(31, struct.pack(">I", deck)) + f(50, bytes([played]))
    if key:
        body += f(51, txt(key))
    if genre:
        body += f(9, txt(genre))
    return rec("oent", rec("adat", body))


class TestStreaming(unittest.TestCase):
    def test_stream_service(self):
        self.assertEqual(stream_service("_54432030.tdl"), "TIDAL")
        self.assertEqual(stream_service("streaming://soundcloud/tracks/123"), "SoundCloud")
        self.assertEqual(stream_service("_998877.unknown"), "Streaming")
        self.assertIsNone(stream_service("C:\\Users\\max\\Music\\_intro.mp3"))
        self.assertIsNone(stream_service("Users/max/Music/a.mp3"))

    def _source_with(self, d, *session_files):
        sessions = Path(d) / "_Serato_" / "History" / "Sessions"
        sessions.mkdir(parents=True)
        for i, data in enumerate(session_files, 1):
            (sessions / f"{i}.session").write_bytes(data)
            import os
            os.utime(sessions / f"{i}.session", (1_700_000_000 + i, 1_700_000_000 + i))
        return SeratoSource(legacy_dir=Path(d) / "_Serato_", v4_dir=Path(d) / "none", extra_dirs=[])

    def test_real_tidal_session_catalog(self):
        with tempfile.TemporaryDirectory() as d:
            src = self._source_with(d, (FIX / "win-tidal.session").read_bytes())
            cat = {t["title"]: t for t in src.streamed_catalog()}
        self.assertEqual(len(cat), 19)
        # logged first unanalysed, then again with BPM and key: the known values win
        self.assertEqual((cat["Army of Me"]["bpm"], cat["Army of Me"]["key"]), (86, "Fm"))
        self.assertEqual(cat["Army of Me"]["stream"], "TIDAL")

    def test_fresh_stream_borrows_bpm_and_key_from_earlier_set(self):
        earlier = adat_entry("_111.scd", "Cloud Track", "Producer", 1_600_000_000, bpm=124, key="Am", genre="House")
        tonight = adat_entry("_111.scd", "Cloud Track", "Producer", 1_700_000_000)  # not analysed yet
        with tempfile.TemporaryDirectory() as d:
            src = self._source_with(d, earlier, tonight)
            latest, _, _ = src.now_playing()
        self.assertEqual((latest["bpm"], latest["key"], latest["stream"]), (124, "Am", "SoundCloud"))

    def test_streams_are_suggested(self):
        with tempfile.TemporaryDirectory() as d:
            old = adat_entry("_222.scd", "Cloud Match", "SC Artist", 1_600_000_000, bpm=125, key="Em", genre="Tech House")
            old += adat_entry("_333.scd", "Cloud Clash", "SC Artist", 1_600_000_100, bpm=125, key="F#", genre="Tech House")
            now = adat_entry("/Music/a.mp3", "Anchor", "X", 1_700_000_000, bpm=124, key="Am", genre="Tech House")
            src = self._source_with(d, old, now)
            write_db_v2(Path(d) / "_Serato_" / "database V2", LIB)
            state = State(src)
            state.refresh()
            latest, _, played = state.now
            s = Settings(); s.filters["energy"] = False
            out = {x["title"]: x for x in suggest(latest, state.library, s, played)}
        self.assertIn("Cloud Match", out)
        self.assertEqual(out["Cloud Match"]["stream"], "SoundCloud")
        self.assertNotIn("Cloud Clash", out)


def _set(*tracks):
    """A played set: tracks as (title, bpm, key), played in order."""
    return [{"title": t, "artist": "A", "bpm": b, "key": k, "played": True, "start_time": f"{i:03d}"}
            for i, (t, b, k) in enumerate(tracks)]


class TestLearning(unittest.TestCase):
    def test_key_moves(self):
        self.assertEqual(key_move({"key": "Am"}, {"key": "Am"}), "same key")
        self.assertEqual(key_move({"key": "Am"}, {"key": "Em"}), "one step")
        self.assertEqual(key_move({"key": "Am"}, {"key": "C"}), "major/minor swap")
        self.assertEqual(key_move({"key": "Am"}, {"key": "Bm"}), "two steps")
        self.assertEqual(key_move({"key": "Am"}, {"key": "F#"}), "key clash")

    def test_learns_key_habit(self):
        # Ten sets where this DJ always moves one step clockwise.
        keys = ["Am", "Em", "Bm", "F#m", "C#m", "G#m"]
        sets = [_set(*[(f"s{n}t{i}", 124, k) for i, k in enumerate(keys)]) for n in range(3)]
        m = StyleModel(sets)
        self.assertEqual(m.transitions, 15)
        playing = {"title": "x", "bpm": 124, "key": "Am"}
        step, _ = m.score(playing, {"title": "y", "bpm": 124, "key": "Em"})
        same, _ = m.score(playing, {"title": "z", "bpm": 124, "key": "Am"})
        self.assertGreater(step, same)

    def test_proven_pair_moves_up(self):
        sets = [_set(("Anchor", 124, "Am"), ("Relative", 122, "C"))] * 2
        m = StyleModel(sets)
        anchor = dict(LIB[0], artist="A")
        lib = [anchor] + [dict(t, artist="A") for t in LIB[1:]]
        out = suggest(anchor, lib, Settings(), style=m)
        s = Settings(); s.use_style = False
        plain = suggest(anchor, lib, s, style=m)
        rank = lambda rows: [x["title"] for x in rows].index("Relative")
        self.assertLess(rank(out), rank(plain))  # moves up once the app knows you've done it
        self.assertEqual(out[rank(out)]["reason"], "You've played this next 2×")
        self.assertTrue(all(x["reason"] is None for x in plain))

    def test_too_little_history_changes_nothing(self):
        m = StyleModel([_set(("a", 124, "Am"), ("b", 124, "Em"))])
        self.assertEqual(m.score({"title": "x", "bpm": 124, "key": "Am"}, {"title": "y", "bpm": 124, "key": "Em"}), (None, None))

    def test_real_history_files(self):
        m = StyleModel([read_session(FIX / f) for f in ("mac-2.4.session", "win-2.5.session", "win-tidal.session")])
        self.assertEqual((m.sets, m.transitions), (3, 33))
        played = [e for e in read_session(FIX / "mac-2.4.session") if e.get("played")]
        self.assertEqual(m.times_followed(played[3], played[4]), 1)


class TestSetsTogether(unittest.TestCase):
    """What your sets say goes with a track: the part replayed against Max's real history."""

    def _lib(self, n=6):
        return [{"title": f"t{i}", "artist": "A", "bpm": 128, "key": "Am"} for i in range(n)]

    def test_played_near_ranks_first(self):
        # t3 was played two tracks after t0 in past sets; t1..t5 match t0 equally well.
        sets = [_set(("t0", 128, "Am"), ("x", 128, "Am"), ("t3", 128, "Am"))] * 2
        m = StyleModel(sets)
        lib = self._lib()
        out = suggest(lib[0], lib, Settings(), style=m)
        self.assertEqual(out[0]["title"], "t3")
        self.assertEqual(out[0]["reason"], "Often in your sets with this")
        self.assertLessEqual(out[0]["score"], 1.0)

    def test_unknown_tracks_keep_their_score(self):
        m = StyleModel([_set(("p", 128, "Am"), ("q", 128, "Am"))])
        lib = self._lib()
        plain = Settings(); plain.use_style = False
        with_sets = {x["title"]: x["score"] for x in suggest(lib[0], lib, Settings(), style=m)}
        without = {x["title"]: x["score"] for x in suggest(lib[0], lib, plain, style=m)}
        self.assertEqual(with_sets, without)

    def test_recent_sets_count_more(self):
        old = [_set(("t0", 128, "Am"), ("t1", 128, "Am"))]
        new = [_set(("t0", 128, "Am"), ("t2", 128, "Am"))]
        m = StyleModel(old + [_set(("z", 128, "Am"), ("y", 128, "Am"))] * 12 + new)
        lib = self._lib()
        out = [x["title"] for x in suggest(lib[0], lib, Settings(), style=m)]
        self.assertLess(out.index("t2"), out.index("t1"))

    def test_mixed_before_passes_the_tempo_filter(self):
        m = StyleModel([_set(("Anchor", 124, "Am"), ("Too Fast", 140, "Am"))])
        lib = [dict(t, artist="A") for t in LIB]
        titles = [x["title"] for x in suggest(lib[0], lib, Settings(), style=m)]
        self.assertIn("Too Fast", titles)
        plain = Settings(); plain.use_style = False
        self.assertNotIn("Too Fast", [x["title"] for x in suggest(lib[0], lib, plain, style=m)])

    def test_unanalysed_track_from_your_sets_still_gets_picks(self):
        m = StyleModel([_set(("t0", 128, "Am"), ("t4", 128, "Am"))])
        lib = self._lib()
        fresh = {"title": "t0", "artist": "A"}  # just loaded, no BPM or key yet
        self.assertTrue(m.knows(fresh))
        out = suggest(fresh, lib, Settings(), style=m)
        self.assertEqual([x["title"] for x in out], ["t4"])  # tracks with nothing to go on are left out

    def test_key_counts_less_for_a_dj_who_clashes(self):
        wheel = ["Am", "Em", "Bm", "F#m", "C#m", "G#m", "D#m", "A#m", "Fm", "Cm", "Gm", "Dm"]
        in_key = [_set(*[(f"s{n}t{i}", 124, wheel[i % 12]) for i in range(12)]) for n in range(4)]
        clashes = [_set(*[(f"s{n}t{i}", 124, wheel[(i * 5) % 12]) for i in range(12)]) for n in range(4)]
        self.assertEqual(StyleModel(in_key).key_care, 1.0)
        self.assertEqual(StyleModel(clashes).key_care, 0.25)
        self.assertEqual(StyleModel(in_key[:1]).key_care, 1.0)  # too few to tell

    def test_one_play_logged_twice_is_one_play(self):
        twice = [{"title": "a", "artist": "A", "played": True, "start_time": "001"},
                 {"title": "a", "artist": "A", "played": True, "start_time": "001"},
                 {"title": "b", "artist": "A", "played": True, "start_time": "002"}]
        m = StyleModel([twice])
        self.assertEqual(m.next_w["a\0a"], {"b\0a": 1.0})

class TestUpdater(unittest.TestCase):
    def setUp(self):
        from ai_dj import updater
        self.u = updater
        self.tmp = tempfile.TemporaryDirectory()
        self.app = Path(self.tmp.name) / "Segue"
        (self.app / "ai_dj").mkdir(parents=True)
        (self.app / "ai_dj" / "app.py").write_text("old")
        self.saved = (updater.APP_DIR, updater.KEY_FILE, updater._get)
        updater.APP_DIR, updater.KEY_FILE = self.app, self.app / "update-key.txt"

    def tearDown(self):
        self.u.APP_DIR, self.u.KEY_FILE, self.u._get = self.saved
        self.tmp.cleanup()

    def _release(self, tag, asset="segue-app.zip", inside=None):
        buf = __import__("io").BytesIO()
        import zipfile
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("Segue/ai_dj/app.py", "new")
            z.writestr("Segue/ai_dj/__init__.py", f'__version__ = "{inside or tag.lstrip("v")}"\n')
            z.writestr("Segue/README.md", "readme")
            z.writestr("Segue/Start Segue.bat", "launcher")
        def fake_get(url, accept):
            if url.endswith("/releases/latest"):
                return json.dumps({"tag_name": tag, "assets": [{"name": "ai-dj-app.zip", "url": "legacy"}, {"name": asset, "url": "asset"}]}).encode()
            if asset.endswith(".cmd"):
                b64 = __import__("base64").b64encode(buf.getvalue()).decode()
                return ("@echo off\r\n::PAYLOAD::\r\n" + "\r\n".join(b64[i:i + 76] for i in range(0, len(b64), 76))).encode()
            return buf.getvalue()
        self.u._get = fake_get

    def test_inside_dj_suite_never_updates_from_the_segue_repo(self):
        (self.app.parent / "djsuite.py").write_text("")
        def no_network(url, accept):
            raise AssertionError("asked GitHub")
        self.u._get = no_network
        self.assertFalse(self.u.check_and_update())
        self.assertEqual(self.u.status["state"], "suite")
        self.assertEqual((self.app / "ai_dj" / "app.py").read_text(), "old")

    def test_public_repo_needs_no_key(self):
        self._release("v99.0.0")
        self.assertTrue(self.u.check_and_update())
        self.assertEqual((self.app / "ai_dj" / "app.py").read_text(), "new")

    def test_installs_newer_release(self):
        self.u.save_key("abc")
        self._release("v99.0.0")
        self.assertTrue(self.u.check_and_update())
        self.assertEqual((self.app / "ai_dj" / "app.py").read_text(), "new")
        self.assertEqual((self.app / "ai_dj.old" / "app.py").read_text(), "old")
        self.assertEqual((self.app / "update-key.txt").read_text(), "abc")  # key survives
        self.assertEqual((self.app / "Start Segue.bat").read_text(), "launcher")

    def test_a_release_tagged_wrong_installs_nothing(self):
        # Tagged newer, but the app inside is this version: installing it would update and
        # restart on every start.
        self._release("v99.0.0", inside=self.u.__version__)
        self.assertFalse(self.u.check_and_update())
        self.assertEqual((self.app / "ai_dj" / "app.py").read_text(), "old")
        self.assertEqual(self.u.status["state"], "up_to_date")

    def test_old_copy_that_cant_be_removed_doesnt_block_updates(self):
        (self.app / "ai_dj.old").mkdir()
        real = self.u.shutil.rmtree
        self.u.shutil.rmtree = lambda p, ignore_errors=False: None  # a file in it is held open
        try:
            self._release("v99.0.0")
            self.assertTrue(self.u.check_and_update())
        finally:
            self.u.shutil.rmtree = real
        self.assertEqual((self.app / "ai_dj" / "app.py").read_text(), "new")
        self.assertTrue(list(self.app.glob("ai_dj.old-*")))

    def test_installs_from_setup_file(self):
        self._release("v99.0.0", asset="Segue-Setup.cmd")
        self.assertTrue(self.u.check_and_update())
        self.assertEqual((self.app / "ai_dj" / "app.py").read_text(), "new")
        self.assertEqual((self.app / "Start Segue.bat").read_text(), "launcher")

    def test_same_version_is_left_alone(self):
        self.u.save_key("abc")
        self._release("v" + __import__("ai_dj").__version__)
        self.assertFalse(self.u.check_and_update())
        self.assertEqual(self.u.status["state"], "up_to_date")
        self.assertEqual((self.app / "ai_dj" / "app.py").read_text(), "old")

    def test_bad_key(self):
        import urllib.error
        self.u.save_key("wrong")
        def fake_get(url, accept):
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        self.u._get = fake_get
        self.assertFalse(self.u.check_and_update())
        self.assertEqual(self.u.status["state"], "needs_key")


class TestRename(unittest.TestCase):
    def _old_install(self, root):
        old = Path(root) / "AI DJ"
        (old / "ai_dj").mkdir(parents=True)
        for f in ("app.py", "launcher.bat", "icon.ico"):
            (old / "ai_dj" / f).write_text(f)
        (old / "update-key.txt").write_text("key")
        (old / "Start AI DJ.bat").write_text("old launcher")
        (old / "ai-dj.log").write_text("log")
        return old

    def test_old_install_moves_to_segue(self):
        from ai_dj.migrate import move_old_install, remove_old_install
        with tempfile.TemporaryDirectory() as d:
            old = self._old_install(d)
            started = []
            self.assertTrue(move_old_install(old, run=lambda *a, **k: None,
                                             popen=lambda cmd, cwd, **k: started.append(cwd)))
            new = Path(d) / "Segue"
            self.assertEqual((new / "update-key.txt").read_text(), "key")
            self.assertEqual((new / "Start Segue.bat").read_text(), "launcher.bat")
            self.assertFalse((new / "Start AI DJ.bat").exists())
            self.assertFalse((new / "ai-dj.log").exists())
            self.assertEqual(started, [new])
            remove_old_install(new)
            self.assertFalse(old.exists())

    def test_segue_install_is_left_alone(self):
        from ai_dj.migrate import move_old_install
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "Segue").mkdir()
            self.assertFalse(move_old_install(Path(d) / "Segue", run=None, popen=None))

    def test_setup_decodes_payload_as_one_argument(self):
        # Inside a method call a bare `-replace 'x', ''` splits into two arguments, so
        # FromBase64String got 2 and the v0.8.0 setup file couldn't unpack.
        text = (Path(__file__).resolve().parent.parent / "tools" / "build_setup.py").read_text()
        self.assertIn("FromBase64String((($t.Substring($i + 11)) -replace '\\s', ''))", text)

    def test_setup_exits_cleanly_when_it_worked(self):
        # powershell -Command exits 1 if its last command failed, even a silenced one, so v0.9.0
        # said "couldn't be unpacked" on PCs without an old AI DJ shortcut to remove.
        text = (Path(__file__).resolve().parent.parent / "tools" / "build_setup.py").read_text()
        block = text[text.index("powershell -NoProfile"):text.index("if errorlevel 1")]
        self.assertTrue(block.rstrip().endswith('"exit 0"'))
        self.assertNotIn("SilentlyContinue\"", block)

    def test_release_zips(self):
        import zipfile
        sys_path = Path(__file__).resolve().parent.parent
        import importlib.util
        spec = importlib.util.spec_from_file_location("build_setup", sys_path / "tools" / "build_setup.py")
        b = importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
        new = zipfile.ZipFile(__import__("io").BytesIO(b.app_zip("Segue"))).namelist()
        old = zipfile.ZipFile(__import__("io").BytesIO(b.app_zip("AI DJ"))).namelist()
        self.assertIn("Segue/Start Segue.bat", new)
        self.assertIn("Segue/ai_dj/app.py", new)
        self.assertIn("Segue/ai_dj/icon.ico", new)
        self.assertIn("Segue/ai_dj/shortcuts.ps1", new)  # made by the launcher, for pinning
        self.assertIn("Segue/ai_dj/CHANGELOG.md", new)  # older updaters only replace ai_dj/
        self.assertIn("AI DJ/ai_dj/CHANGELOG.md", old)
        self.assertIn("AI DJ/ai_dj/app.py", old)  # what v0.1.0/v0.2.0 updaters look for


class TestApp(unittest.TestCase):
    def test_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            serato = Path(d) / "_Serato_"
            (serato / "History" / "Sessions").mkdir(parents=True)
            write_db_v2(serato / "database V2", LIB)
            # session: Anchor played on deck 1
            adat = b"".join([
                struct.pack(">II", 2, len(txt("/Music/a.mp3"))) + txt("/Music/a.mp3"),
                struct.pack(">II", 6, len(txt("Anchor"))) + txt("Anchor"),
                struct.pack(">II", 9, len(txt("Tech House"))) + txt("Tech House"),
                struct.pack(">II", 15, 4) + struct.pack(">I", 124),
                struct.pack(">II", 17, len(txt("Energy 6"))) + txt("Energy 6"),
                struct.pack(">II", 28, 4) + struct.pack(">I", 1_700_000_000),
                struct.pack(">II", 31, 4) + struct.pack(">I", 1),
                struct.pack(">II", 50, 1) + b"\x01",
                struct.pack(">II", 51, len(txt("Am"))) + txt("Am"),
            ])
            (serato / "History" / "Sessions" / "1.session").write_bytes(rec("oent", rec("adat", adat)))
            state = State(SeratoSource(legacy_dir=serato, v4_dir=Path(d) / "none", extra_dirs=[]))
            srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                base = f"http://127.0.0.1:{srv.server_address[1]}"
                body = json.load(urllib.request.urlopen(base + "/api/state"))
                self.assertEqual(body["playing"]["title"], "Anchor")
                self.assertEqual(body["playing"]["camelot"], "8A")
                self.assertEqual(body["tags"], {"energy": True, "genre": True})  # the playing track has both
                titles = {s["title"] for s in body["suggestions"]}
                self.assertEqual(titles, {"Adjacent", "Relative", "Half Time"})
                body = json.load(urllib.request.urlopen(base + "/api/state?genre=0&key=0"))
                self.assertIn("Clash", {s["title"] for s in body["suggestions"]})
                body = json.load(urllib.request.urlopen(base + "/api/state?mode=mash"))
                self.assertEqual(body["suggestions"], [])
                self.assertIn("Wrong Genre", {m["title"] for m in body["mashups"]})  # same key and tempo
                self.assertEqual(body["roles"], {"vocal": 0, "instrumental": 0})
                self.assertIn(b"Segue", urllib.request.urlopen(base + "/").read())
            finally:
                srv.shutdown()


if __name__ == "__main__":
    unittest.main()


class TestDragToSerato(unittest.TestCase):
    def test_finds_the_file_behind_a_library_path(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d).resolve()
            song = d / "Music" / "song.mp3"
            song.parent.mkdir()
            song.write_bytes(b"x")
            src = SeratoSource(legacy_dir=d / "Music" / "_Serato_", extra_dirs=[])
            # The main database leaves the drive off ("Users/max/Music/song.mp3").
            rel = str(song.relative_to(song.anchor))
            self.assertEqual(src.local_file(rel), song)
            self.assertEqual(src.local_file(str(song)), song)
            self.assertIsNone(src.local_file(rel + ".missing"))
            self.assertIsNone(src.local_file("_54432030.tdl"))  # streams can't be dragged

            state = State(src)
            state.files = [{"path": rel}]
            self.assertEqual(state.drag_file(rel), song)
            self.assertIsNone(state.drag_file(str(d / "other.mp3")))  # only library tracks

    def test_suggestions_carry_the_file_to_drag(self):
        out = suggest(LIB[0], LIB[1:] + [{"title": "Streamed", "path": "_1.tdl", "stream": "TIDAL", "bpm": "124", "key": "Am"}], Settings())
        files = {s["title"]: s["file"] for s in out}
        self.assertEqual(files["Adjacent"], "Music/b.mp3")
        self.assertIsNone(files["Streamed"])  # streams are found in Serato's search instead

    def test_panel_ignores_drags_it_cannot_do(self):
        from ai_dj.panel import PanelApi

        self.assertFalse(PanelApi(lambda p: None).start_drag("x.mp3"))


class TestPanelApi(unittest.TestCase):
    def test_exposes_only_page_actions(self):
        # pywebview walks into every public attribute; a public window object froze the buttons.
        from ai_dj.panel import PanelApi

        api = PanelApi(lambda p: None, "http://x")
        api._window = object()
        public = {n: getattr(api, n) for n in dir(api) if not n.startswith("_")}
        self.assertTrue(public)
        for name, attr in public.items():
            self.assertTrue(callable(attr), name)
        self.assertIn("close", public)
        self.assertIn("minimize", public)


class LibraryTagsTest(unittest.TestCase):
    def test_streams_without_tags_hide_the_filters(self):
        from ai_dj.app import library_tags

        streams = [{"title": f"t{i}", "stream": "SoundCloud", "bpm": 128, "key": "8A"} for i in range(50)]
        self.assertEqual(library_tags(streams), {"energy": False, "genre": False})
        few = streams + [{"title": "x", "genre": "House", "comment": "Energy 6"}] * 4
        self.assertEqual(library_tags(few), {"energy": False, "genre": False})
        tagged = streams + [{"title": "x", "genre": "House", "comment": "Energy 6"}] * 5
        self.assertEqual(library_tags(tagged), {"energy": True, "genre": True})
        self.assertEqual(library_tags(streams + [{"genre": "Funk"}] * 5), {"energy": False, "genre": True})
