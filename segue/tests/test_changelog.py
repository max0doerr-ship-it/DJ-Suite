import tempfile
import unittest
from pathlib import Path

import ai_dj
from ai_dj import changelog

ROOT = Path(__file__).resolve().parent.parent


class TestChangelog(unittest.TestCase):
    def test_every_version_has_notes(self):
        notes = changelog.sections((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))
        for v in ["0.1.0", "0.2.0", "0.3.0", "0.4.0", "0.5.0", "0.6.0", ai_dj.__version__]:
            self.assertIn(v, notes)
        for v, text in notes.items():
            self.assertTrue(text.startswith("- "), v)
        versions = [tuple(map(int, v.split("."))) for v in notes]
        self.assertEqual(versions, sorted(versions, reverse=True))  # newest first

    def _files(self, d, seen=None, updated=False):
        d = Path(d)
        log = d / "CHANGELOG.md"
        log.write_text("# x\n\n## 2.0.0\n\n- New thing\n\n## 1.0.0\n\n- Old thing\n")
        if seen is not None:
            (d / "seen-version.txt").write_text(seen)
        if updated:
            (d / "ai_dj.old").mkdir()
        return dict(path=log, seen_file=d / "seen-version.txt", app_dir=d)

    def test_shown_once_after_update(self):
        with tempfile.TemporaryDirectory() as d:
            f = self._files(d, seen="1.0.0")
            self.assertEqual(changelog.whats_new("2.0.0", **f), "- New thing")
            changelog.mark_seen("2.0.0", f["seen_file"])
            self.assertIsNone(changelog.whats_new("2.0.0", **f))

    def test_not_shown_on_fresh_install(self):
        with tempfile.TemporaryDirectory() as d:
            f = self._files(d)
            self.assertIsNone(changelog.whats_new("2.0.0", **f))
            self.assertEqual(f["seen_file"].read_text(), "2.0.0")

    def test_shown_after_update_from_before_this_feature(self):
        with tempfile.TemporaryDirectory() as d:
            f = self._files(d, updated=True)
            self.assertEqual(changelog.whats_new("2.0.0", **f), "- New thing")


class WhatsNewCardTest(unittest.TestCase):
    """1.5.0's long notes pushed Got it below a docked panel and the card couldn't be closed."""

    def test_card_fits_the_panel_and_can_always_be_closed(self):
        ui = (Path(__file__).resolve().parent.parent / "ai_dj" / "ui.html").read_text(encoding="utf-8")
        self.assertIn("#news:not([hidden]) { display: flex; flex-direction: column; max-height: calc(100vh - 72px)", ui)
        self.assertIn('id="news-x"', ui)  # close button at the top of the card
        self.assertIn('$("#news-ok").onclick = $("#news-x").onclick = closeNews', ui)
        self.assertIn('e.key === "Escape" && !$("#news").hidden', ui)
