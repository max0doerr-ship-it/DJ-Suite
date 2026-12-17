import unittest

from ai_dj.serato_find import (BACKSPACE, CTRL, LEFT, RIGHT, SHIFT, TO_FIRST_RESULT, clear_serato_search,
                               find_in_serato, load_in_serato, search_text)


class FakeKeys:
    def __init__(self, serato=True, focus=True, clipboard="what you copied", front=True):
        self.serato, self.can_focus, self.clip, self.front = serato, focus, clipboard, front
        self.pressed = []

    def find_serato(self):
        return 42 if self.serato else None

    def focus(self, hwnd):
        return self.can_focus

    def in_front(self, hwnd):
        return self.front

    def chord(self, *vks):
        self.pressed.append(vks)

    def get_clipboard(self):
        return self.clip

    def set_clipboard(self, text):
        self.clip = text


class SearchText(unittest.TestCase):
    def test_artist_and_title(self):
        self.assertEqual(search_text("Sweet Disposition", "The Temper Trap"), "The Temper Trap Sweet Disposition")

    def test_drops_noise_that_makes_search_miss(self):
        self.assertEqual(search_text("Losing It (Original Mix) [FREE DOWNLOAD]", "FISHER"), "FISHER Losing It")

    def test_soundcloud_title_already_has_artist(self):
        self.assertEqual(search_text("Fred again.. - Delilah", "Fred again.."), "Fred again.. - Delilah")

    def test_drops_free_download_outside_brackets(self):
        # Titles from Max's SoundCloud history
        self.assertEqual(search_text("Lights - Mal Blanc (Rmx) FREE DL", "Mal Blanc"), "Mal Blanc Lights - Mal Blanc (Rmx)")
        self.assertEqual(search_text("GOT YOUR MONEY *Free Download*", "Phil Rivzz"), "Phil Rivzz GOT YOUR MONEY")

    def test_long_names_are_cut_between_words(self):
        text = search_text("HOTS 4 U X Hot In Here - Chris Lorenzo & Nelly (Caffeinated Rocky's Mashup) (Extended)",
                           "Caffeinated Rocky")
        self.assertLessEqual(len(text), 80)
        self.assertTrue(("Caffeinated Rocky HOTS 4 U X Hot In Here - Chris Lorenzo & Nelly (Caffeinated Rocky's Mashup) "
                         "(Extended)").startswith(text + " "))

    def test_empty(self):
        self.assertEqual(search_text(None, None), "")


class FindInSerato(unittest.TestCase):
    def test_pastes_into_search_without_typing_letters(self):
        keys = FakeKeys()
        self.assertEqual(find_in_serato("Delilah", "Fred again..", keys), "ok")
        self.assertEqual(keys.pressed, [(CTRL, ord("F")), (CTRL, ord("A")), (CTRL, ord("V"))])
        self.assertEqual(keys.clip, "Fred again.. Delilah")

    def test_presses_nothing_if_serato_is_not_in_front(self):
        keys = FakeKeys(focus=False)
        self.assertEqual(find_in_serato("Delilah", "Fred again..", keys), "no_focus")
        self.assertEqual(keys.pressed, [])
        self.assertEqual(keys.clip, "what you copied")

    def test_no_serato(self):
        self.assertEqual(find_in_serato("Delilah", "Fred", FakeKeys(serato=False)), "no_serato")

    def test_no_name(self):
        self.assertEqual(find_in_serato("", "", FakeKeys()), "no_name")


class LoadInSerato(unittest.TestCase):
    def test_searches_then_loads_top_result_on_the_deck(self):
        keys = FakeKeys()
        self.assertEqual(load_in_serato("Delilah", "Fred again..", 2, keys, wait=0), "ok")
        self.assertEqual(keys.pressed[:3], [(CTRL, ord("F")), (CTRL, ord("A")), (CTRL, ord("V"))])
        self.assertEqual(keys.pressed[3:-1], TO_FIRST_RESULT)
        self.assertEqual(keys.pressed[-1], (SHIFT, RIGHT))
        keys = FakeKeys()
        load_in_serato("Delilah", "Fred", 1, keys, wait=0)
        self.assertEqual(keys.pressed[-1], (SHIFT, LEFT))

    def test_no_letters_ever_pressed(self):
        keys = FakeKeys()
        load_in_serato("Delilah", "Fred", 1, keys, wait=0)
        self.assertTrue(all(k[0] in (CTRL, SHIFT) or len(k) == 1 and k[0] in (0x25, 0x26, 0x27, 0x28) for k in keys.pressed))

    def test_presses_nothing_without_serato_in_front(self):
        keys = FakeKeys(focus=False)
        self.assertEqual(load_in_serato("Delilah", "Fred", 1, keys, wait=0), "no_focus")
        self.assertEqual(keys.pressed, [])

    def test_presses_no_load_keys_if_you_switched_away_while_it_searched(self):
        keys = FakeKeys(front=False)  # focus() would still succeed: it must not be used here
        self.assertEqual(load_in_serato("Delilah", "Fred", 1, keys, wait=0), "switched_away")
        self.assertEqual(keys.pressed, [(CTRL, ord("F")), (CTRL, ord("A")), (CTRL, ord("V"))])  # the search only

    def test_only_decks_1_and_2(self):
        keys = FakeKeys()
        self.assertEqual(load_in_serato("Delilah", "Fred", 3, keys, wait=0), "bad_deck")
        self.assertEqual(keys.pressed, [])


class RealKeyPresses(unittest.TestCase):
    def test_arrows_are_sent_as_extended_keys(self):
        # Without the flag Windows sends number-pad arrows, and Serato ignores Shift+number-pad-Left.
        from ai_dj.serato_find import _flags
        for vk in (LEFT, RIGHT, 0x26, 0x28):
            self.assertEqual(_flags(vk), 1)
        for vk in (CTRL, SHIFT, ord("F"), ord("V")):
            self.assertEqual(_flags(vk), 0)


if __name__ == "__main__":
    unittest.main()


class ClearSearch(unittest.TestCase):
    def test_clears(self):
        keys = FakeKeys()
        self.assertEqual(clear_serato_search(keys), "ok")
        self.assertEqual(keys.pressed, [(CTRL, ord("F")), (CTRL, ord("A")), (BACKSPACE,)])
        self.assertEqual(keys.clip, "what you copied")  # clipboard untouched

    def test_presses_nothing_unless_serato_is_in_front(self):
        keys = FakeKeys(focus=False)
        self.assertEqual(clear_serato_search(keys), "no_focus")
        self.assertEqual(keys.pressed, [])
        self.assertEqual(clear_serato_search(FakeKeys(serato=False)), "no_serato")
