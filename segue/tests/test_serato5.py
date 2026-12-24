"""Serato DJ Pro 5.x, shaped like Max's real 5.1.0 data (Nov 2026).

After the update Serato stops writing History/Sessions/*.session. Each load goes into
master.sqlite's history_entry instead, streams are 'streaming://soundcloud/<id>', and its
SoundCloud library lives in the asset table. 'database V2' still lists the local files.
"""

import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from ai_dj import app, serato
from ai_dj.serato import SeratoSource
from tests.test_ai_dj import adat_entry, write_db_v2

SCHEMA = """
CREATE TABLE location (id INTEGER PRIMARY KEY, path TEXT, uuid BLOB, show_when_disconnected INT NOT NULL DEFAULT 0);
CREATE TABLE connection (location_id INTEGER PRIMARY KEY NOT NULL, database_uri TEXT NOT NULL);
CREATE VIEW location_connections(location_id, uuid, database_uri, show_when_disconnected) AS
    SELECT id, uuid, database_uri, show_when_disconnected
    FROM main.location LEFT OUTER JOIN connection ON main.location.id=connection.location_id;
CREATE TABLE history_session (id INTEGER PRIMARY KEY AUTOINCREMENT, start_time INTEGER NOT NULL,
    end_time INTEGER, name TEXT);
CREATE TABLE history_entry (id INTEGER PRIMARY KEY AUTOINCREMENT, location_id INTEGER,
    portable_id TEXT NOT NULL DEFAULT '', file_name TEXT, artist TEXT NOT NULL DEFAULT '',
    comments TEXT NOT NULL DEFAULT '', grouping TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
    album TEXT NOT NULL DEFAULT '', genre TEXT NOT NULL DEFAULT '', key TEXT NOT NULL DEFAULT '',
    bpm REAL, session_id INTEGER NOT NULL DEFAULT -1, asset_id INTEGER DEFAULT -1,
    start_time INTEGER NOT NULL, end_time INTEGER DEFAULT -1, played INTEGER NOT NULL DEFAULT 0,
    deck TEXT NOT NULL DEFAULT '', app_name TEXT NOT NULL DEFAULT '', app_version TEXT NOT NULL DEFAULT '');
CREATE TABLE asset (id INTEGER PRIMARY KEY AUTOINCREMENT, external_id INTEGER NOT NULL DEFAULT 0,
    location_id INTEGER NOT NULL, portable_id TEXT NOT NULL DEFAULT '', file_name TEXT,
    artist TEXT NOT NULL DEFAULT '', comments TEXT NOT NULL DEFAULT '', grouping TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '', album TEXT NOT NULL DEFAULT '', genre TEXT NOT NULL DEFAULT '',
    key TEXT NOT NULL DEFAULT '', bpm REAL, is_missing INTEGER NOT NULL DEFAULT 0);
INSERT INTO location VALUES (1, NULL, NULL, 0), (2, NULL, NULL, 0), (4, NULL, NULL, 0);
INSERT INTO connection VALUES (1, 'C:\\Users\\max\\AppData\\Local\\Serato\\Library\\root.sqlite'),
    (2, 'C:\\Users\\max\\AppData\\Local\\Serato\\Library\\soundcloud.sqlite'),
    (4, 'D:/_Serato_/Library/location.sqlite');
"""

T0 = 1_795_000_000  # Nov 2026


def entry(c, session, n, pid, title, artist, bpm, key, deck, played=1, loc=2, version="5.1.0.25"):
    c.execute(
        "INSERT INTO history_entry (location_id, portable_id, file_name, name, artist, bpm, key,"
        " session_id, start_time, end_time, played, deck, app_name, app_version)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (loc, pid, pid, title, artist, bpm, key, session, T0 + n * 180, T0 + n * 180 + 170,
         played, deck, "Serato DJ", version))


class SeratoOpensLater(unittest.TestCase):
    """Segue was open before Serato ever made its library on this computer."""

    def test_library_made_after_the_start_is_picked_up(self):
        t = Serato5("setUp")
        t.setUp()
        self.addCleanup(t.doCleanups)
        for with_v2 in (True, False):
            with self.subTest(database_v2=with_v2):
                if not with_v2:
                    (t.legacy / "database V2").unlink()
                made = t.db.with_name("made.sqlite")
                t.db.rename(made)
                with mock.patch.object(serato, "default_v4_dirs", return_value=[t.v4]):
                    state = app.State(SeratoSource(legacy_dir=t.legacy, extra_dirs=[]))
                    state.refresh()
                    self.assertEqual(state.now[0]["title"], "Before update")
                    sqlite3.connect(t.db).close()  # Serato has only just made the file
                    t.db.touch()
                    state.refresh()
                    c = sqlite3.connect(t.db)
                    c.executescript(SCHEMA)
                    c.close()
                    state.refresh()
                    t.db.unlink()
                    made.rename(t.db)
                    state.refresh()
                self.assertEqual(state.now[0]["title"], "Space Jam (Extended Mix)")
                self.assertIn("Dark Horse X Kernkraft 400", [x["title"] for x in state.library])

    def test_music_folder_made_after_the_start_is_picked_up(self):
        with tempfile.TemporaryDirectory() as d:
            moved, usual = Path(d) / "Moved" / "_Serato_", Path(d) / "Music" / "_Serato_"
            with mock.patch.object(serato, "legacy_dir_candidates", return_value=[moved, usual]), \
                    mock.patch.object(serato, "default_v4_dirs", return_value=[]):
                state = app.State(SeratoSource(extra_dirs=[]))
                state.refresh()
                self.assertEqual(state.library, [])
                moved.mkdir(parents=True)
                write_db_v2(moved / "database V2", [{"path": "a.mp3", "title": "First", "bpm": "125", "key": "Gm"}])
                state.refresh()
                self.assertEqual([x["title"] for x in state.library], ["First"])

    def test_a_folder_that_was_picked_stays(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(serato, "default_v4_dirs", side_effect=AssertionError("looked elsewhere")):
            src = SeratoSource(legacy_dir=Path(d) / "a", v4_dir=Path(d) / "b", extra_dirs=[])
            src.library_marker()
            self.assertEqual((src.legacy_dir, src.v4_dir), (Path(d) / "a", Path(d) / "b"))


class Serato5(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.legacy = d / "_Serato_"
        sessions = self.legacy / "History" / "Sessions"
        sessions.mkdir(parents=True)
        # The last Serato 3 session, from before the update.
        old = sessions / "7043.session"
        old.write_bytes(adat_entry("_111.scd", "Before update", "Old", T0 - 86400 * 5, bpm=12800, key="Am"))
        os.utime(old, (T0 - 86400 * 5,) * 2)  # before the Serato 5 session (was "5 days ago", which passed T0 in Dec 2026)
        write_db_v2(self.legacy / "database V2", [
            {"path": "Users/max/Desktop/DJ TRACKS/Losing It.mp3", "title": "Losing It", "artist": "Fisher",
             "bpm": "125", "key": "Gm"},
        ])
        self.v4 = d / "Library"
        self.v4.mkdir()
        self.db = self.v4 / "master.sqlite"
        c = sqlite3.connect(self.db)
        c.executescript(SCHEMA)
        # Serato 4 copied old Serato 3 history in, without an app version: already in the session files.
        c.execute("INSERT INTO history_session VALUES (6, ?, ?, 'imported')", (T0 - 9e6, T0 - 9e6 + 3600))
        entry(c, 6, -50000, "streaming://soundcloud/1", "Imported", "Old", 120, "Am", "1", version="")
        c.execute("INSERT INTO history_session VALUES (40, ?, ?, '11/17/2026')", (T0, T0 + 3600))
        entry(c, 40, 0, "streaming://soundcloud/2421841578", "Housewife - Tate McRae (HORIZON Remix)",
              "HORIZON", 130.0, "Abm", "2")
        entry(c, 40, 1, "2026/dark zombienation.wav", "Dark Horse X Kernkraft 400", "", 129.99, "Bbm", "1", loc=4)
        entry(c, 40, 2, "Users/max/Desktop/DJ TRACKS/Losing It.mp3", "Losing It", "Fisher", 125, "Gm", "2", loc=1)
        entry(c, 40, 3, "streaming://soundcloud/1349500795", "Space Jam (Extended Mix)", "Merk & Kremont",
              128.0, "Em", "1", played=0)
        c.executemany(
            "INSERT INTO asset (location_id, portable_id, file_name, name, artist, bpm, key) VALUES (?,?,?,?,?,?,?)", [
                (2, "streaming://soundcloud/830760268", "streaming://soundcloud/830760268",
                 "Make It Rain (feat. Rowdy Rebel)", "POP SMOKE", 160.0, "F#m"),
                (2, "streaming://soundcloud/2365954559", "streaming://soundcloud/2365954559",
                 "Sugar (feat. Wynter)", "Flo Rida", 130.0, "Cm"),
                (1, "Users/max/Desktop/DJ TRACKS/Losing It.mp3", "Losing It.mp3", "Losing It", "Fisher", 125, "Gm"),
                (4, "2026/dark zombienation.wav", "dark zombienation.wav", "Dark Horse X Kernkraft 400", "", 129.99, "Bbm"),
            ])
        c.commit()
        c.close()
        self.src = SeratoSource(legacy_dir=self.legacy, v4_dir=self.v4, extra_dirs=[])

    def tearDown(self):
        self.tmp.cleanup()

    def test_now_playing_comes_from_serato5(self):
        self.assertTrue(self.src.v4_live())
        latest, decks, played = self.src.now_playing()
        self.assertEqual(latest["title"], "Space Jam (Extended Mix)")  # loaded, not played yet
        self.assertEqual(latest["stream"], "SoundCloud")
        self.assertEqual(latest["path"], "streaming://soundcloud/1349500795")
        self.assertEqual(set(decks), {"1", "2"})
        self.assertEqual(len(played), 3)
        self.assertIsNotNone(latest["start_time"].year)  # a datetime, like the session files give

    def test_reading_leaves_nothing_in_seratos_folder(self):
        """Serato is closed: reading its database must not leave a -wal and a -shm file next to it."""
        c = sqlite3.connect(self.db)
        c.execute("PRAGMA journal_mode=WAL")
        c.close()
        before = {f.name: f.read_bytes() for f in self.v4.iterdir()}
        src = SeratoSource(legacy_dir=self.legacy, v4_dir=self.v4, extra_dirs=[])
        self.assertTrue(src.load_library() and src.now_playing()[0])
        self.assertEqual({f.name: f.read_bytes() for f in self.v4.iterdir()}, before)

    def test_reads_what_an_open_serato_just_wrote(self):
        c = sqlite3.connect(self.db)
        try:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("UPDATE history_entry SET name='Just loaded'")
            c.commit()  # in the -wal file only, until Serato tidies up
            src = SeratoSource(legacy_dir=self.legacy, v4_dir=self.v4, extra_dirs=[])
            self.assertEqual(src.now_playing()[0]["title"], "Just loaded")
        finally:
            c.close()

    def test_folder_with_a_hash_in_its_name(self):
        """C:/Users/DJ #1/...: SQLite would stop at the #, and make an empty "DJ " file."""
        v4 = self.v4.rename(self.v4.with_name("DJ #1 100%25"))
        src = SeratoSource(legacy_dir=self.legacy, v4_dir=v4, extra_dirs=[])
        self.assertTrue(src.history_session_files()[-1][0].name.startswith("serato-"))
        self.assertFalse((v4.parent / "DJ ").exists())

    def test_drive_tracks_get_their_drive(self):
        hist = self.src.session_history()
        self.assertEqual(Path(hist[1]["path"]), Path("D:/") / "2026/dark zombienation.wav")
        self.assertEqual(hist[2]["path"], "Users/max/Desktop/DJ TRACKS/Losing It.mp3")  # like database V2

    def test_library_adds_tracks_only_serato5_lists(self):
        paths = [t["path"] for t in self.src.load_library()]
        self.assertEqual(len(paths), 2)  # Losing It once, plus the drive track
        self.assertIn(str(Path("D:/") / "2026/dark zombienation.wav"), paths)

    def test_history_keeps_serato3_and_adds_serato5(self):
        files = self.src.history_session_files()
        self.assertEqual([f.name for f, _ in files], ["7043.session", "serato-40.session"])  # no imported copy
        self.assertEqual(len(files[-1][1]), 4)

    def test_soundcloud_library_joins_the_catalog(self):
        titles = {t["title"] for t in self.src.streamed_catalog()}
        self.assertTrue({"Make It Rain (feat. Rowdy Rebel)", "Sugar (feat. Wynter)", "Before update",
                         "Housewife - Tate McRae (HORIZON Remix)"} <= titles)

    def test_new_load_shows_up(self):
        self.src.now_playing()
        c = sqlite3.connect(self.db)
        entry(c, 40, 4, "streaming://soundcloud/830760268", "Make It Rain (feat. Rowdy Rebel)", "POP SMOKE",
              160.0, "F#m", "2", played=0)
        c.commit()
        c.close()
        later = time.time() + 5
        os.utime(self.db, (later, later))
        self.assertEqual(self.src.now_playing()[0]["title"], "Make It Rain (feat. Rowdy Rebel)")

    def test_panel_suggests_and_recaps(self):
        state = app.State(self.src)
        state.refresh()
        titles = {t.get("title") for t in state.library}
        self.assertIn("Sugar (feat. Wynter)", titles)
        self.assertEqual(state.now[0]["title"], "Space Jam (Extended Mix)")
        self.assertGreaterEqual(state.style.transitions, 2)


if __name__ == "__main__":
    unittest.main()
