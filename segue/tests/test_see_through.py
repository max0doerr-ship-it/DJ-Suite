import threading
import unittest

from ai_dj.panel import PanelApi, SeeThrough, opacity_value


class FakeHotkey:
    def __init__(self):
        self.on = False

    def start(self):
        self.on = True

    def stop(self):
        self.on = False


class TestSeeThrough(unittest.TestCase):
    def make(self, after=0.05):
        applied, told = [], threading.Event()
        see = SeeThrough(applied.append, FakeHotkey(), told.set)
        see.REVERT_AFTER = after
        return see, applied, told

    def test_never_fainter_than_40_percent(self):
        self.assertEqual(opacity_value(70), 0.7)
        self.assertEqual(opacity_value(5), 0.4)
        self.assertEqual(opacity_value(250), 1.0)
        for bad in (None, "x", float("nan")):
            self.assertEqual(opacity_value(bad), 1.0)

    def test_goes_back_to_solid_unless_kept(self):
        see, applied, told = self.make()
        see.preview(60)
        self.assertTrue(see._hotkey.on)  # Ctrl+Alt+S works while it's see-through
        self.assertTrue(told.wait(2))
        self.assertEqual(applied, [0.6, 1.0])
        self.assertFalse(see._hotkey.on)

    def test_kept_level_stays(self):
        see, applied, told = self.make()
        see.preview(60)
        see.keep()
        self.assertFalse(told.wait(0.2))
        self.assertEqual(applied, [0.6])
        see.solid()  # the shortcut
        self.assertEqual(applied, [0.6, 1.0])
        self.assertFalse(see._hotkey.on)

    def test_moving_the_slider_again_restarts_the_wait(self):
        see, applied, told = self.make(after=0.3)
        see.preview(60)
        see.preview(80)
        see.keep()
        self.assertFalse(told.wait(0.5))
        self.assertEqual(applied, [0.6, 0.8])

    def test_back_to_100_needs_no_keeping(self):
        see, applied, told = self.make()
        see.preview(60)
        see.preview(100)
        self.assertFalse(told.wait(0.2))
        self.assertEqual(applied, [0.6, 1.0])

    def test_does_nothing_off_windows(self):
        import platform

        if platform.system() != "Windows":
            api = PanelApi()
            self.assertEqual(api.set_opacity(60), 1.0)
            self.assertEqual(api.keep_opacity(), 1.0)


if __name__ == "__main__":
    unittest.main()
