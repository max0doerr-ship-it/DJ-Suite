import unittest

from ai_dj.mashup import bpm_fit, find_mashups, key_fit, library_roles, role_of, score_pair

PLAYING = {"path": "Music/beat.mp3", "title": "Night Drive (Instrumental)", "artist": "A", "bpm": "124", "key": "Am"}


def t(title, key="Am", bpm="124", artist="B", **kw):
    return {"path": f"Music/{title}.mp3", "title": title, "artist": artist, "key": key, "bpm": bpm, **kw}


class TestRoles(unittest.TestCase):
    def test_reads_the_role_from_the_name(self):
        for title in ("Song (Acapella)", "Song - A Cappella", "Song (Accapella)", "Song [Acap]", "Song (Vocals Only)"):
            self.assertEqual(role_of({"title": title}), "vocal", title)
        for title in ("Song (Instrumental)", "Song (Dub Mix)", "Song (Dub)", "Song - Dub", "Song [DJ Tool]",
                      "Song (Drum Tool)", "Song (Beats)", "Song (No Vocals)"):
            self.assertEqual(role_of({"title": title}), "instrumental", title)
        for title in ("Song (Original Mix)", "Song (Vocal Mix)", "Dub Be Good To Me", "Toolbox", "Dubstep Anthem"):
            self.assertEqual(role_of({"title": title}), "full", title)

    def test_comment_or_file_name_when_the_title_says_nothing(self):
        self.assertEqual(role_of({"title": "Song", "comment": "acapella 8A"}), "vocal")
        self.assertEqual(role_of({"path": "Music/Song (Instrumental).mp3"}), "instrumental")

    def test_counts_for_the_panel(self):
        lib = [t("A (Acapella)"), t("B (Instrumental)"), t("C (Dub)"), t("D")]
        self.assertEqual(library_roles(lib), {"vocal": 1, "instrumental": 2})


class TestFit(unittest.TestCase):
    def test_keys_must_be_close(self):
        self.assertEqual(key_fit("Am", "Am")[1:], ("same key", 0))
        self.assertEqual(key_fit("Am", "C")[1:], ("relative key", 0))
        self.assertEqual(key_fit("Am", "Em")[1:], ("next key", 0))

    def test_key_shift_fixes_a_near_miss(self):
        # Bbm is a semitone above Am: shift it down one in Serato and they match.
        self.assertEqual(key_fit("Am", "Bbm")[1:], ("same key", -1))
        self.assertEqual(key_fit("Am", "Bm")[1:], ("same key", -2))
        self.assertIsNone(key_fit("Am", "F#"))
        self.assertIsNone(key_fit("Am", None))

    def test_tempo(self):
        self.assertAlmostEqual(bpm_fit(124, 124, 6)[0], 1.0)
        self.assertEqual(bpm_fit(124, 62, 6)[1], 62.0)  # half time: play it at 62
        self.assertIsNone(bpm_fit(124, 140, 6))


class TestFindMashups(unittest.TestCase):
    def test_acapella_over_an_instrumental_ranks_first(self):
        lib = [
            t("Vocal Hook (Acapella)"),
            t("Other Beat (Instrumental)"),
            t("Big Song"),
            t("Off Key (Acapella)", key="F#"),
            t("Too Fast (Acapella)", bpm="140"),
        ]
        out = find_mashups(PLAYING, lib)
        titles = [m["title"] for m in out]
        self.assertEqual(titles[0], "Vocal Hook (Acapella)")
        self.assertEqual(out[0]["role"], "vocal")
        self.assertEqual(out[0]["how"], "Vocal on top · same key")
        self.assertEqual(out[0]["role_label"], "")  # the title already says it
        self.assertNotIn("Off Key (Acapella)", titles)
        self.assertNotIn("Too Fast (Acapella)", titles)
        self.assertEqual(out[0]["file"], "Music/Vocal Hook (Acapella).mp3")

    def test_two_vocals_never_pair(self):
        acap = t("Mine (Acapella)")
        self.assertIsNone(score_pair(acap, t("Yours (Acapella)")))
        self.assertIsNotNone(score_pair(acap, t("Beat (Instrumental)")))

    def test_two_full_tracks_only_when_everything_lines_up(self):
        full = t("Song One")
        self.assertIsNotNone(score_pair(full, t("Song Two")))
        self.assertIsNone(score_pair(full, t("Song Three", key="Em")))
        self.assertIsNone(score_pair(full, t("Song Four", key="Bbm")))  # would need a key shift

    def test_not_its_own_acapella(self):
        self.assertIsNone(score_pair(PLAYING, t("Night Drive (Acapella)", artist="A")))
        self.assertIsNotNone(score_pair(PLAYING, t("Night Drive (Acapella)", artist="Someone Else")))

    def test_key_shift_and_tempo_in_the_hint(self):
        r = score_pair(PLAYING, t("Hook (Acapella)", key="Bbm", bpm="120"))
        self.assertEqual(r["key_shift"], -1)
        self.assertEqual(r["how"], "Vocal on top · key shift −1 · +3.3%")

    def test_skips_tracks_on_the_decks_and_streams_have_no_file(self):
        on_deck = t("Deck B (Acapella)")
        stream = {**t("Cloud Vox (Acapella)"), "path": "_123.soundcloud", "stream": "SoundCloud"}
        out = find_mashups(PLAYING, [on_deck, stream], [on_deck])
        self.assertEqual([m["title"] for m in out], ["Cloud Vox (Acapella)"])
        self.assertIsNone(out[0]["file"])

    def test_tags_the_role_when_only_the_comment_says_it(self):
        out = find_mashups(PLAYING, [t("Hook", comment="acapella")])
        self.assertEqual(out[0]["role_label"], "Acapella")


if __name__ == "__main__":
    unittest.main()
