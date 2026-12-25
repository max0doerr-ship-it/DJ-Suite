"""Adding a set to Serato's Prepare, against a stand-in Serato that keeps its lists in a
master.sqlite shaped like Max's real one (5.2, Dec 2026) and reacts to keys like it does."""

import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from ai_dj import app
from ai_dj.prepare import TAB, Prepare, in_prepare
from ai_dj.serato_find import CTRL, DOWN, UP

SCHEMA = """
CREATE TABLE space (id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE container (id INTEGER PRIMARY KEY, name TEXT, space_id INTEGER);
CREATE TABLE location_container (id INTEGER PRIMARY KEY, container_id INTEGER, location_id INTEGER);
CREATE TABLE asset (id INTEGER PRIMARY KEY, portable_id TEXT, name TEXT, artist TEXT);
CREATE TABLE container_asset (id INTEGER PRIMARY KEY, asset_id INTEGER, location_container_id INTEGER, list_order INTEGER);
CREATE TABLE assetlist_context (id INTEGER PRIMARY KEY, source_type INTEGER, filter_raw_text TEXT, is_active INTEGER);
CREATE TABLE selection_asset (selection_asset_id INTEGER PRIMARY KEY, assetlist_id INTEGER, asset_id INTEGER);
INSERT INTO space VALUES (3, 'Prepare'), (5, 'Serato Library');
INSERT INTO container VALUES (16, 'Prepare', 3), (52, '2026', 5);
INSERT INTO location_container VALUES (190, 16, 3), (191, 52, 4);
INSERT INTO assetlist_context VALUES (1, 4, NULL, 1), (3, 9, NULL, 0), (7, 6, NULL, 1);
"""
TRACKS = [
    (1, "streaming://soundcloud/11", "Sugar (feat. Wynter)", "Flo Rida"),
    (2, "2026/losing it.mp3", "Losing It", "FISHER"),
    (3, "streaming://soundcloud/33", "Delilah x Food For The Soul", "halley"),
    (4, "streaming://soundcloud/44", "Delilah (pull me out of this)", "Fred again.."),
]
SUGAR = {"title": "Sugar (feat. Wynter)", "artist": "Flo Rida", "path": "streaming://soundcloud/11"}
LOSING = {"title": "Losing It", "artist": "FISHER"}  # set files keep no path for a file
DELILAH = {"title": "Delilah (pull me out of this)", "artist": "Fred again..", "path": "streaming://soundcloud/44"}


class FakeSerato:
    """find_serato, focus, chord and the clipboard, with Serato's side of it in the database."""

    def __init__(self, db, results, streaming=False, leave_after=None, open_=True, arrows_leave_search=False):
        self.arrows_leave_search = arrows_leave_search
        self.db, self.results, self.leave_after, self.open = db, results, leave_after, open_
        self.list_id = 3 if streaming else 1
        self.clip, self.box, self.pressed = "what you copied", "", []
        self.shown, self.at, self.in_search = [], 0, False
        self.run("UPDATE assetlist_context SET is_active = ? WHERE id = 3", int(streaming))

    def run(self, sql, *a):
        c = sqlite3.connect(self.db)
        with c:
            c.execute(sql, a)
        c.close()

    def find_serato(self):
        return 42 if self.open else None

    def focus(self, hwnd):
        return True

    def in_front(self, hwnd):
        return self.leave_after is None or len(self.pressed) < self.leave_after

    def get_clipboard(self):
        return self.clip

    def set_clipboard(self, text):
        self.clip = text

    def select(self):
        self.run("DELETE FROM selection_asset WHERE assetlist_id = ?", self.list_id)
        if self.shown:
            self.run("INSERT INTO selection_asset (assetlist_id, asset_id) VALUES (?, ?)", self.list_id, self.shown[self.at])

    def chord(self, *vks):
        self.pressed.append(vks)
        if vks == (CTRL, ord("F")):
            self.in_search = True
        elif vks == (CTRL, ord("V")) and self.in_search:
            self.shown, self.at = self.results.get(self.clip, []), 0
            self.run("UPDATE assetlist_context SET filter_raw_text = ? WHERE id = 1", self.clip)
            self.select()
        elif vks in ((DOWN,), (UP,)) and self.shown:
            if self.arrows_leave_search:
                self.in_search = False
            self.at = min(max(self.at + (1 if vks == (DOWN,) else -1), 0), len(self.shown) - 1)
            self.select()
        elif vks == (TAB,):
            self.in_search = not self.in_search  # Tab moves on, wherever the keyboard is
        elif vks == (CTRL, ord("P")) and not self.in_search and self.shown:  # nothing from the search box
            c = sqlite3.connect(self.db)
            with c:
                n = c.execute("SELECT count(*) FROM container_asset WHERE location_container_id = 190").fetchone()[0]
                for (asset,) in c.execute("SELECT asset_id FROM selection_asset WHERE assetlist_id = ?", (self.list_id,)).fetchall():
                    c.execute("INSERT INTO container_asset (asset_id, location_container_id, list_order) VALUES (?, 190, ?)", (asset, n + 1))
            c.close()


RESULTS = {"Flo Rida Sugar (feat. Wynter)": [1], "FISHER Losing It": [2],
           "Fred again.. Delilah (pull me out of this)": [3, 4]}


class PrepareTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "master.sqlite"
        c = sqlite3.connect(self.db)
        c.executescript(SCHEMA)
        c.executemany("INSERT INTO asset VALUES (?,?,?,?)", TRACKS)
        c.commit()
        c.close()

    def add(self, tracks, **kw):
        self.serato = FakeSerato(self.db, kw.pop("results", RESULTS), **kw)
        p = Prepare(self.serato, sleep=lambda s: None)
        p.start("abc", tracks, self.db)
        end = time.time() + 20
        while p.view()["running"] and time.time() < end:
            time.sleep(0.01)
        return p.view()

    def paths(self):
        return [t["path"] for t in in_prepare(self.db)]

    def test_whole_set_in_order(self):
        v = self.add([LOSING, SUGAR])
        self.assertEqual((v["result"], v["added"], v["missed"]), ("ok", 2, []))
        self.assertEqual(self.paths(), ["2026/losing it.mp3", "streaming://soundcloud/11"])
        self.assertEqual(self.serato.clip, "what you copied")

    def test_picks_the_right_result_when_the_top_one_is_another_remix(self):
        # Real case: SoundCloud put "Delilah x Food For The Soul" above Fred again..'s own.
        self.assertEqual(self.add([DELILAH], streaming=True)["added"], 1)
        self.assertEqual(self.paths(), ["streaming://soundcloud/44"])

    def test_arrow_keys_that_already_moved_to_the_results(self):
        # Then Tab would move the keyboard away again, and Ctrl+P after it does nothing.
        self.assertEqual(self.add([DELILAH, SUGAR], streaming=True, arrows_leave_search=True)["added"], 2)
        self.assertEqual(self.paths(), ["streaming://soundcloud/44", "streaming://soundcloud/11"])

    def test_never_adds_a_different_track(self):
        v = self.add([DELILAH, SUGAR], results={**RESULTS, "Fred again.. Delilah (pull me out of this)": [3]})
        self.assertEqual((v["result"], v["added"], v["missed"]), ("ok", 1, ["Delilah (pull me out of this)"]))
        self.assertEqual(self.paths(), ["streaming://soundcloud/11"])

    def test_no_results_carries_on(self):
        v = self.add([{"title": "Unknown", "artist": "Nobody"}, SUGAR])
        self.assertEqual((v["added"], v["missed"]), (1, ["Unknown"]))

    def test_already_there_is_not_added_twice(self):
        self.add([SUGAR])
        v = self.add([SUGAR, LOSING])
        self.assertEqual(v["added"], 2)
        self.assertEqual(self.paths(), ["streaming://soundcloud/11", "2026/losing it.mp3"])

    def test_stops_when_you_switch_away(self):
        v = self.add([SUGAR, LOSING], leave_after=6)
        self.assertEqual((v["result"], v["missed"]), ("switched_away", ["Losing It"]))
        self.assertEqual(len(self.serato.pressed), 6)
        self.assertEqual(self.serato.clip, "what you copied")

    def test_many_selected_is_never_added(self):
        serato = FakeSerato(self.db, RESULTS)
        serato.run("UPDATE assetlist_context SET filter_raw_text = 'FISHER Losing It' WHERE id = 1")
        for asset in (2, 1):
            serato.run("INSERT INTO selection_asset (assetlist_id, asset_id) VALUES (1, ?)", asset)
        self.assertFalse(Prepare(serato)._right_one(LOSING, self.db))

    def test_serato_closed(self):
        self.assertEqual(self.add([SUGAR], open_=False)["result"], "no_serato")

    def test_other_database_layout_presses_nothing(self):
        FakeSerato(self.db, {}).run("DROP TABLE selection_asset")
        serato = FakeSerato(self.db, {})
        serato.run("ALTER TABLE container_asset RENAME TO something_else")
        p = Prepare(serato, sleep=lambda s: None)
        p.start("abc", [SUGAR], self.db)
        end = time.time() + 20
        while p.view()["running"] and time.time() < end:
            time.sleep(0.01)
        self.assertEqual((p.view()["result"], serato.pressed), ("unreadable", []))

    def test_needs_serato_4_and_tracks(self):
        p = Prepare(FakeSerato(self.db, {}))
        self.assertEqual(p.start("abc", [SUGAR], None)["result"], "old_serato")
        self.assertEqual(p.start("abc", [], self.db)["result"], "nothing_left")
        self.assertFalse(p.view()["running"])

    def test_nothing_is_pressed_without_the_macs_permission(self):
        self.serato = FakeSerato(self.db, RESULTS)
        self.serato.why_not = lambda: "no_permission"
        p = Prepare(self.serato, sleep=lambda s: None)
        p.start("abc", [SUGAR], self.db)
        end = time.time() + 20
        while p.view()["running"] and time.time() < end:
            time.sleep(0.01)
        self.assertEqual((p.view()["result"], p.view()["added"]), ("no_permission", 0))
        self.assertEqual((self.serato.pressed, self.serato.clip), ([], "what you copied"))

    @unittest.skipUnless(sys.platform == "linux", "Windows and Mac really press the keys")
    def test_not_on_linux(self):
        self.assertEqual(Prepare().start("abc", [SUGAR], self.db)["result"], "not_here")


class PostTest(unittest.TestCase):
    def test_sends_only_what_you_have_not_played(self):
        state = mock.Mock()
        with mock.patch.object(app, "set_view", return_value={"tracks": [SUGAR, LOSING], "done": [0]}):
            app.sets_post(state, "/api/sets/prepare", {"id": "abc"})
        self.assertEqual(state.prepare.start.call_args.args[:2], ("abc", [LOSING]))


if __name__ == "__main__":
    unittest.main()
