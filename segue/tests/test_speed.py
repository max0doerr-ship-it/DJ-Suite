"""The speed-ups give exactly the answers the plain code gave."""

import random
import shutil
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from ai_dj import setprep
from ai_dj.app import State
from ai_dj.matching import Settings, _same_track, _Seen
from ai_dj.serato import SeratoSource
from ai_dj.serato_meta import read_tags

from .test_ai_dj import LIB, adat_entry, rec, txt, write_db_v2

FIXTURE = Path(__file__).parent / "fixtures" / "sc-metadata" / "1225679563.xml"


def tags_via_xml(path: Path) -> dict:
    root = ET.fromstring(path.read_bytes())
    out = {}
    for tag, name in (("Name", "title"), ("Artist", "artist"), ("Genre", "genre"), ("BPM", "bpm"),
                      ("Key", "key"), ("Comments", "comment"), ("Grouping", "grouping")):
        v = (root.findtext(tag) or "").strip()
        if v and not (name == "bpm" and not float(v or 0) > 0):
            out[name] = v
    return out


class TestReadTags(unittest.TestCase):
    def test_same_as_the_xml_reader(self):
        real = FIXTURE.read_bytes()
        variants = {
            "real": real,
            "escaped": real.replace(b"<Name>Take Care (AMBR Remix)", b"<Name>Drum &amp; Bass &#233;dit"),
            "accents": real.replace(b"<Artist>AMBR", "<Artist>Beyoncé ✨".encode()),
            "two-line comment": real.replace(b"<Comments></Comments>", b"<Comments>8A - 6\r\nwarm up</Comments>"),
            "no bpm": real.replace(b"<BPM>126.00</BPM>", b"<BPM>0</BPM>"),
            "missing key": real.replace(b"<Key>Bm</Key>", b""),
            "self-closing": real.replace(b"<Genre></Genre>", b"<Genre/>"),
            "cdata": real.replace(b"<Genre></Genre>", b"<Genre><![CDATA[House]]></Genre>"),
            "utf-16": real.decode("utf-8").encode("utf-16"),
        }
        with tempfile.TemporaryDirectory() as d:
            for name, data in variants.items():
                p = Path(d) / f"{name}.xml"
                p.write_bytes(data)
                with self.subTest(name):
                    self.assertEqual(read_tags(p), tags_via_xml(p))
        self.assertEqual(read_tags(FIXTURE), {"title": "Take Care (AMBR Remix)", "artist": "AMBR", "bpm": "126.00", "key": "Bm"})


class TestSeen(unittest.TestCase):
    def test_same_answers_as_checking_each_track(self):
        rng = random.Random(5)
        parts = ["users", "max", "music", "a.mp3", "b.mp3", "x", "_123.scd", "123.scd", "9123.scd", "C:", "Mix.MP3"]
        def path():
            return rng.choice(["\\", "/"]).join(rng.choice(parts) for _ in range(rng.randint(1, 4)))
        played = [{"path": path(), "title": rng.choice(["", "A", "B"]), "artist": "X"} for _ in range(30)]
        seen = _Seen(played)
        for _ in range(3000):
            cand = {"path": path(), "title": rng.choice(["", "A", "C"]), "artist": rng.choice(["X", "Y"])}
            self.assertEqual(cand in seen, any(_same_track(p, cand) for p in played), cand)


class TestPlanUnchanged(unittest.TestCase):
    # Orders the set planner gave before it was sped up: the same crate still gives the same set.
    def pool(self):
        rng = random.Random(11)
        keys = [f"{n}{letter}" for n in range(1, 13) for letter in "AB"]
        return [{"path": f"Music/{i}.mp3", "title": f"T{i}", "artist": "A", "bpm": f"{rng.uniform(118, 130):.2f}",
                 "key": rng.choice(keys), "comment": f"Energy {rng.randint(3, 9)}"} for i in range(40)]

    def test_same_orders_as_before(self):
        pool = self.pool()
        self.assertEqual(setprep.plan_set(pool, Settings(), arc="peak")["order"],
                         [22, 10, 30, 39, 4, 5, 29, 37, 24, 23, 26, 34, 2, 36, 12, 7, 35, 27, 16, 14,
                          11, 18, 13, 32, 17, 6, 33, 9, 19, 15, 28, 0, 8, 38, 3, 25, 1, 31, 20, 21])
        self.assertEqual(setprep.plan_set(pool, Settings(), arc="build", start=5, length=15)["order"],
                         [5, 4, 10, 39, 37, 29, 32, 13, 18, 11, 14, 16, 0, 8, 25])

    def test_reused_pair_scores_give_the_same_plan(self):
        pool, s = self.pool(), Settings()
        tables = setprep.pair_tables(pool, s, None)
        for arc in setprep.ARCS:
            self.assertEqual(setprep.plan_set(pool, s, arc=arc, tables=tables), setprep.plan_set(pool, s, arc=arc))


class TestRemembered(unittest.TestCase):
    def test_worked_out_again_only_after_serato_changes(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d)
        serato = d / "_Serato_"
        (serato / "History" / "Sessions").mkdir(parents=True)
        write_db_v2(serato / "database V2", LIB)
        session = serato / "History" / "Sessions" / "1.session"

        def play(*titles):
            by_title = {t["title"]: t for t in LIB}
            session.write_bytes(rec("vrsn", txt("x")) + b"".join(
                adat_entry(by_title[t]["path"], t, by_title[t]["artist"], 1_700_000_000 + i) for i, t in enumerate(titles)))
            m = time.time() + len(titles)
            import os
            os.utime(session, (m, m))

        play("Anchor")
        state = State(SeratoSource(serato, d / "none", []))
        calls = []
        def work():
            calls.append(1)
            return len(calls)
        state.refresh()
        gen = state.snapshot()[0]
        self.assertEqual(state.memo(gen, "k", work), 1)
        state.refresh()
        self.assertEqual(state.memo(state.snapshot()[0], "k", work), 1)  # nothing changed: remembered
        play("Anchor", "Adjacent")
        state.refresh()
        self.assertEqual(state.memo(state.snapshot()[0], "k", work), 2)  # a new track loaded: worked out again
        self.assertEqual(state.now[0]["title"], "Adjacent")
        gen = state.snapshot()[0]
        for i in range(5):
            state.memo(gen, ("big", i), lambda: i, keep=2)
        self.assertEqual(sorted(k[1] for k in state._memo if k[1][0] == "big"), [("big", 3), ("big", 4)])
        self.assertEqual(state.memo(gen, "k", work), 2)  # other kinds are kept


if __name__ == "__main__":
    unittest.main()
