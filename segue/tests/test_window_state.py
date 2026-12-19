import json
import tempfile
import unittest
from pathlib import Path

from ai_dj import window_state

SCREEN = [(0, 0, 1920, 1080)]


class WindowStateTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.file = Path(self.dir.name) / "segue-window.json"

    def tearDown(self):
        self.dir.cleanup()

    def test_round_trip(self):
        window_state.save(1500, 80, 380, 700, file=self.file)
        self.assertEqual(window_state.load(SCREEN, file=self.file), {"x": 1500, "y": 80, "width": 380, "height": 700})

    def test_nothing_saved(self):
        self.assertIsNone(window_state.load(SCREEN, file=self.file))
        self.file.write_text("not json")
        self.assertIsNone(window_state.load(SCREEN, file=self.file))

    def test_off_screen_spot_is_ignored(self):
        # Saved on a second monitor that is now unplugged.
        window_state.save(2500, 100, 360, 620, file=self.file)
        self.assertIsNone(window_state.load(SCREEN, file=self.file))
        self.assertIsNotNone(window_state.load(SCREEN + [(1920, 0, 1920, 1080)], file=self.file))

    def test_folded_keeps_the_unfolded_size(self):
        window_state.save(100, 100, 360, 640, file=self.file)
        window_state.save(200, 150, 360, 38, file=self.file)  # moved while folded to the bar
        self.assertEqual(json.loads(self.file.read_text()), {"x": 200, "y": 150, "width": 360, "height": 640})

    def test_strip_spot_leaves_the_panel_spot_alone(self):
        window_state.save(300, 100, 360, 620, file=self.file)
        window_state.save_strip(110, 1046, 1810, 34, file=self.file)
        window_state.save(320, 120, 360, 620, file=self.file)
        self.assertEqual(window_state.load_strip(file=self.file), (110, 1046, 1810, 34))
        self.assertEqual(window_state.load(SCREEN, file=self.file)["x"], 320)
        window_state.forget_strip(file=self.file)
        self.assertIsNone(window_state.load_strip(file=self.file))
        self.assertEqual(window_state.load(SCREEN, file=self.file)["x"], 320)

    def test_docked_size_is_remembered_separately(self):
        self.assertIsNone(window_state.load_dock(file=self.file))
        window_state.save(1220, 500, 700, 580, file=self.file, docked=True)  # widened while docked
        window_state.save(300, 100, 360, 620, file=self.file)  # floated again, other size
        window_state.save(300, 100, 360, 34, file=self.file)  # and folded
        self.assertEqual(window_state.load_dock(file=self.file), (700, 580))
        self.assertEqual(window_state.load(SCREEN, file=self.file)["width"], 360)

    def test_docked_and_folded_reopens_on_screen(self):
        # Docked bottom-right, then folded down into the corner (often by fold while mixing)
        # when Segue closed: it must reopen unfolded in the same corner, not off the screen.
        window_state.save(1560, 576, 360, 456, file=self.file)
        window_state.save(1560, 998, 360, 34, file=self.file, bottom=True)
        self.assertEqual(window_state.load(SCREEN, file=self.file), {"x": 1560, "y": 576, "width": 360, "height": 456})

    def test_spot_that_would_hang_off_the_bottom_is_lifted(self):
        self.file.write_text(json.dumps({"x": 1500, "y": 1000, "width": 360, "height": 620}))
        self.assertEqual(window_state.load(SCREEN, file=self.file)["y"], 460)

    def test_folded_with_no_earlier_size_saves_nothing(self):
        window_state.save(200, 150, 360, 38, file=self.file)
        self.assertFalse(self.file.exists())

    def test_too_big_for_the_screen_is_shrunk(self):
        window_state.save(0, 0, 360, 1400, file=self.file)
        self.assertEqual(window_state.load(SCREEN, file=self.file)["height"], 1080)


if __name__ == "__main__":
    unittest.main()
