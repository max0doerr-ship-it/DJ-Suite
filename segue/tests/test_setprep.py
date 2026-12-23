import hashlib
import json
import random
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from ai_dj import setprep
from ai_dj.app import State, make_handler
from ai_dj.learning import StyleModel
from ai_dj.matching import Settings
from ai_dj.serato import SeratoSource

from .test_ai_dj import rec, txt, write_db_v2


def write_crate(path: Path, paths: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    out = rec("vrsn", txt("1.0/Serato ScratchLive Crate"))
    out += rec("osrt", rec("tvcn", txt("bpm")) + rec("brev", b"\x00"))
    out += rec("ovct", rec("tvcn", txt("song")) + rec("tvcw", txt("0")))
    out += b"".join(rec("otrk", rec("ptrk", txt(p))) for p in paths)
    path.write_bytes(out)


# A walk round the Camelot wheel with rising energy, shuffled into the crate.
WHEEL = [
    {"path": f"Music/{i}.mp3", "title": f"Track {i}", "artist": "A", "genre": "House",
     "bpm": f"{122 + i * 0.5:.2f}", "key": f"{(7 + i) % 12 + 1}A", "comment": f"Energy {3 + i // 2}"}
    for i in range(10)
]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class TestCrates(unittest.TestCase):
    def test_read_list_and_merge_across_drives(self):
        with tempfile.TemporaryDirectory() as d:
            main, ext = Path(d) / "c" / "_Serato_", Path(d) / "e" / "_Serato_"
            write_crate(main / "Subcrates" / "Gigs%%Friday.crate", ["Music/0.mp3", "Music/1.mp3"])
            write_crate(ext / "Subcrates" / "Gigs%%Friday.crate", ["Tunes/x.mp3"])
            write_crate(main / "Subcrates" / "Warmup.crate", ["Music/2.mp3"])
            self.assertEqual(setprep.read_crate(main / "Subcrates" / "Gigs%%Friday.crate"), ["Music/0.mp3", "Music/1.mp3"])
            self.assertEqual(setprep.list_crates([main, ext]), [{"name": "Gigs / Friday", "count": 3}, {"name": "Warmup", "count": 1}])
            lib = [dict(WHEEL[0]), {"path": str(ext.parent / "Tunes/x.mp3"), "title": "On the stick"}]
            tracks = setprep.crate_tracks([main, ext], "Gigs / Friday", lib)
            self.assertEqual([t["title"] for t in tracks], ["Track 0", "1", "On the stick"])  # unknown file falls back to its name
            self.assertEqual(tracks[2]["_dir"], ext)


class TestPlan(unittest.TestCase):
    def test_finds_the_smooth_path(self):
        tracks = WHEEL[:]
        random.Random(3).shuffle(tracks)
        plan = setprep.plan_set(tracks, Settings(), arc="build")
        self.assertEqual([tracks[i]["title"] for i in plan["order"]], [t["title"] for t in WHEEL])
        self.assertTrue(all(t["quality"] == "smooth" for t in plan["transitions"]))
        self.assertEqual(plan["basis"], "energy")

    def test_same_input_same_set(self):
        tracks = WHEEL[:]
        random.Random(5).shuffle(tracks)
        a = setprep.plan_set(tracks, Settings(), arc="peak")["order"]
        self.assertEqual(a, setprep.plan_set(tracks, Settings(), arc="peak")["order"])

    def test_peak_arc_puts_the_biggest_tracks_late(self):
        tracks = [dict(t, key="8A", bpm="124") for t in WHEEL]  # only energy differs
        plan = setprep.plan_set(tracks, Settings(), arc="peak")
        levels = plan["levels"]
        peak = max(range(len(levels)), key=lambda i: levels[i])
        self.assertGreaterEqual(peak, 5)
        self.assertLess(levels[0], 0.3)
        self.assertLess(levels[-1], levels[peak])

    def test_chosen_opener_stays_first(self):
        plan = setprep.plan_set(WHEEL, Settings(), start=6)
        self.assertEqual(plan["order"][0], 6)
        self.assertEqual(sorted(plan["order"]), list(range(10)))

    def test_clash_is_flagged_not_dropped(self):
        tracks = [WHEEL[0], dict(WHEEL[1], key="2B", title="Odd one")]
        plan = setprep.plan_set(tracks, Settings())
        self.assertEqual(len(plan["order"]), 2)
        self.assertEqual(plan["transitions"][0]["quality"], "clash")

    def test_bpm_stands_in_for_missing_energy(self):
        tracks = [{k: v for k, v in t.items() if k != "comment"} for t in WHEEL]
        self.assertEqual(setprep.plan_set(tracks, Settings())["basis"], "bpm")

    def test_a_track_serato_has_not_analysed(self):
        # No key, BPM, energy or genre, so there's nothing to score a mix out of it on.
        new = {"path": "Music/new.mp3", "title": "Brand new"}
        history = [[dict(t, played=True, start_time=i) for i, t in enumerate(WHEEL)]]
        for style in (None, StyleModel(history)):
            for tracks in (WHEEL + [new], [new, dict(new, path="Music/new2.mp3", title="Also new")]):
                plan = setprep.plan_set(tracks, Settings(), style)
                self.assertEqual(sorted(plan["order"]), list(range(len(tracks))))
        plan = setprep.plan_set([new, *WHEEL], Settings(), start=0)
        self.assertEqual((plan["order"][0], plan["transitions"][0]["quality"]), (0, "rough"))

    def test_empty(self):
        self.assertEqual(setprep.plan_set([], Settings())["order"], [])


class TestStreams(unittest.TestCase):
    LIB = [dict(t, path=f"_{i}.scd", stream="SoundCloud") for i, t in enumerate(WHEEL)] + [
        {"path": "_99.scd", "title": "Never analyzed", "stream": "SoundCloud"},
        {"path": "_7.tdl", "title": "Tidal one", "stream": "TIDAL", "bpm": "124", "key": "8A"},
        dict(WHEEL[0], title="Local file"),
    ]

    def test_sources_and_unanalyzed_left_out(self):
        self.assertEqual([(s["name"], s["count"]) for s in setprep.list_streams(self.LIB)],
                         [("stream:SoundCloud", 10), ("stream:TIDAL", 1)])
        main = Path("/x/_Serato_")
        tracks = setprep.source_tracks([main], "stream:SoundCloud", self.LIB)
        self.assertEqual(len(tracks), 10)
        self.assertEqual(tracks[0]["title"], "Track 9")  # most recent first
        self.assertEqual((tracks[0]["_dir"], tracks[0]["_raw"]), (main, "_9.scd"))

    def test_length_picks_the_tracks_that_flow(self):
        odd = [dict(WHEEL[0], path=f"odd{k}", title=f"Odd {k}", key=k, bpm="140") for k in ("2B", "4B", "6B")]
        pool = odd + WHEEL[:5]
        plan = setprep.plan_set(pool, Settings(), arc="build", length=5)
        self.assertEqual([pool[i]["title"] for i in plan["order"]], [t["title"] for t in WHEEL[:5]])
        self.assertEqual((len(plan["transitions"]), len(plan["levels"]), len(plan["targets"])), (4, 5, 5))

    def test_streams_are_never_written_to_a_crate(self):
        with tempfile.TemporaryDirectory() as d:
            main = Path(d) / "_Serato_"
            write_crate(main / "Subcrates" / "Friday.crate", [])
            tracks = setprep.source_tracks([main], "stream:SoundCloud", self.LIB)
            with self.assertRaises(ValueError):
                setprep.export_crate(tracks[:3], "stream:SoundCloud", [main])
            mixed = setprep.crate_tracks([main], "Friday", []) + tracks[:2]
            mixed.insert(0, {"path": "Music/0.mp3", "_dir": main, "_raw": "Music/0.mp3"})
            res = setprep.export_crate(mixed, "Friday", [main])
            self.assertEqual(res["skipped_streams"], 2)
            self.assertEqual(setprep.read_crate(main / "Subcrates" / "Friday (set).crate"), ["Music/0.mp3"])


class TestExport(unittest.TestCase):
    def test_new_crate_only(self):
        with tempfile.TemporaryDirectory() as d:
            main, ext = Path(d) / "c" / "_Serato_", Path(d) / "e" / "_Serato_"
            src = main / "Subcrates" / "Friday.crate"
            write_crate(src, ["Music/0.mp3", "Music/1.mp3"])
            write_crate(ext / "Subcrates" / "Friday.crate", ["Tunes/x.mp3"])
            write_crate(main / "Subcrates" / "Friday (set).crate", [])  # name already taken
            before = {p: sha(p) for p in Path(d).rglob("*.crate")}
            tracks = setprep.crate_tracks([main, ext], "Friday", [])
            res = setprep.export_crate(tracks[::-1], "Friday", [main, ext])
            self.assertEqual(res["name"], "Friday (set) 2")
            self.assertEqual({p: sha(p) for p in before}, before)  # nothing existing touched
            self.assertEqual(setprep.read_crate(main / "Subcrates" / "Friday (set) 2.crate"), ["Music/1.mp3", "Music/0.mp3"])
            self.assertEqual(setprep.read_crate(ext / "Subcrates" / "Friday (set) 2.crate"), ["Tunes/x.mp3"])
            # Column layout is kept, the source's BPM sort is not.
            tags = [t for t, _ in setprep.iter_records((main / "Subcrates" / "Friday (set) 2.crate").read_bytes())]
            self.assertEqual(tags, ["vrsn", "ovct", "otrk", "otrk"])

    def test_name_is_made_safe(self):
        self.assertEqual(setprep._safe_name('a/b:c%%d*'), "a b c d")
        self.assertEqual(setprep._safe_name("..."), "AI DJ set")


class TestSetPrepApp(unittest.TestCase):
    def test_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            serato = Path(d) / "_Serato_"
            serato.mkdir()
            write_db_v2(serato / "database V2", WHEEL)
            shuffled = [t["path"] for t in WHEEL]
            random.Random(1).shuffle(shuffled)
            write_crate(serato / "Subcrates" / "Saturday.crate", shuffled)
            state = State(SeratoSource(legacy_dir=serato, v4_dir=Path(d) / "none", extra_dirs=[]))
            srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                base = f"http://127.0.0.1:{srv.server_address[1]}"
                crates = json.load(urllib.request.urlopen(base + "/api/crates"))["crates"]
                self.assertEqual(crates, [{"name": "Saturday", "count": 10}])
                body = json.load(urllib.request.urlopen(base + "/api/setprep?crate=Saturday&arc=build"))
                self.assertEqual([t["title"] for t in body["tracks"]], [t["title"] for t in WHEEL])
                self.assertEqual(len(body["transitions"]), 9)

                def post(payload):
                    req = urllib.request.Request(base + "/api/setprep/export", json.dumps(payload).encode(),
                                                 {"Content-Type": "application/json"})
                    return json.load(urllib.request.urlopen(req))

                order = [t["id"] for t in body["tracks"]]
                self.assertIn("error", post({"crate": "Saturday", "size": 9, "order": order}))
                res = post({"crate": "Saturday", "size": body["size"], "order": order})
                self.assertEqual(res["name"], "Saturday (set)")
                saved = setprep.read_crate(serato / "Subcrates" / "Saturday (set).crate")
                self.assertEqual(saved, [t["path"] for t in WHEEL])
            finally:
                srv.shutdown()


if __name__ == "__main__":
    unittest.main()


class TestTransitionText(unittest.TestCase):
    def test_half_time_is_not_a_big_jump(self):
        t = setprep._transition({"bpm": 124}, {"bpm": 62}, 0.9, False, {})
        self.assertEqual((t["bpm_change"], t["tempo"]), (0.0, "half time"))
        t = setprep._transition({"bpm": 124}, {"bpm": 126}, 0.9, False, {})
        self.assertEqual((t["bpm_change"], t["tempo"]), (2.0, None))
