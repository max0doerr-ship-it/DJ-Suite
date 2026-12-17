import unittest
from pathlib import Path

from ai_dj.panel import dock_rect, strip_rect


class DockTest(unittest.TestCase):
    def test_bottom_right_flush_and_track_list_tall(self):
        # 1920x1080 screen with a 48 px taskbar, panel 360 wide, 100% scaling.
        x, y, w, h = dock_rect((0, 0, 1920, 1032), 360, 1.0)
        self.assertEqual((x + w, y + h), (1920, 1032))
        self.assertEqual(w, 360)
        self.assertEqual(h, round(1032 * 0.46))

    def test_width_kept_within_limits_and_scaled(self):
        self.assertEqual(dock_rect((0, 0, 2880, 1752), 300, 1.5)[2], 450)  # 300 pt at 150%
        self.assertEqual(dock_rect((0, 0, 1920, 1032), 900, 1.0)[2], 420)

    def test_small_screen_gets_a_usable_height(self):
        self.assertEqual(dock_rect((0, 0, 1280, 600), 360, 1.0)[3], 340)

    def test_second_monitor(self):
        x, y, w, h = dock_rect((1920, 0, 3840, 1080), 360, 1.0)
        self.assertEqual((x, x + w, y + h), (3480, 3840, 1080))

    def test_docked_size_from_last_time_is_kept(self):
        # Widened to 700 and made taller while docked last time: it docks at that size again.
        x, y, w, h = dock_rect((0, 0, 1920, 1080), 700, 1.0, 600)
        self.assertEqual((x + w, y + h, w, h), (1920, 1080, 700, 600))
        self.assertEqual(dock_rect((0, 0, 1920, 1080), 1900, 1.0, 2000)[2:], (round(1920 * 0.7), 1080))


class StripTest(unittest.TestCase):
    def test_along_the_bottom_past_autoplay(self):
        # Serato full screen on a 1920x1200 laptop at 150%.
        x, y, w, h = strip_rect((0, 0, 1920, 1200), 1.5)
        self.assertEqual((x, x + w, y + h, h), (165, 1920, 1200, 36))  # 24 pt, Serato's bottom bar

    def test_full_width_covers_autoplay(self):
        self.assertEqual(strip_rect((0, 0, 1920, 1080), 1.0, full=True), (0, 1056, 1920, 24))

    def test_moved_strip_kept_unless_off_serato(self):
        self.assertEqual(strip_rect((0, 0, 1920, 1080), 1.0, (400, 1056, 900, 24)), (400, 1056, 900, 24))
        self.assertEqual(strip_rect((0, 0, 1920, 1080), 1.0, (2400, 1056, 900, 24))[0], 110)  # Serato moved screens

    def test_hotkeys_are_ctrl_alt_space_arrows_and_enter(self):
        from ai_dj.panel import _WindowsKeys
        keys = {**_WindowsKeys.TOGGLE, **_WindowsKeys.NAV}
        self.assertEqual(sorted(n for _, n in keys.values()), ["find", "next", "prev", "strip"])
        self.assertEqual(_WindowsKeys.TOGGLE[1][0], 0x20)


if __name__ == "__main__":
    unittest.main()


class ResizeGripTest(unittest.TestCase):
    def test_every_edge_and_corner_resizes(self):
        from ai_dj import panel
        names = ["left", "right", "top", "topleft", "topright", "bottom", "bottomleft", "bottomright"]
        self.assertEqual([panel._HIT[n] for n in names], list(range(10, 18)))  # Win32 HTLEFT..HTBOTTOMRIGHT
        ui = (Path(panel.__file__).parent / "ui.html").read_text(encoding="utf-8")
        for n in names:
            self.assertIn(f".grip.{n}", ui)
