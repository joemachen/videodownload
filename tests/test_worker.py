"""Subtitle matching and error tips in DownloadWorker."""

import tempfile
import unittest
from pathlib import Path

from src.downloader.worker import DownloadWorker


class SubtitleFinderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def touch(self, *names):
        for name in names:
            (self.dir / name).write_text("x")

    def find(self, video):
        found = DownloadWorker._find_subtitle_path(str(self.dir / video))
        return Path(found).name if found else None

    def test_only_this_videos_subtitles(self):
        self.touch("My Video.mp4", "Other.en.srt", "My Video.extra.en.srt")
        self.assertIsNone(self.find("My Video.mp4"))

    def test_language_preference(self):
        self.touch("My Video.mp4", "My Video.en-GB.vtt", "My Video.fr.srt", "My Video.en.vtt")
        self.assertEqual(self.find("My Video.mp4"), "My Video.en.vtt")

    def test_srt_preferred_over_vtt(self):
        self.touch("My Video.mp4", "My Video.en.vtt", "My Video.en.srt")
        self.assertEqual(self.find("My Video.mp4"), "My Video.en.srt")

    def test_no_language_tag(self):
        self.touch("My Video.mp4", "My Video.srt")
        self.assertEqual(self.find("My Video.mp4"), "My Video.srt")

    def test_missing_folder(self):
        self.assertIsNone(DownloadWorker._find_subtitle_path(str(self.dir / "nope" / "v.mp4")))


class FakeEngine:
    def __init__(self, browser_visible=False, has_cookie_source=False):
        self.browser_visible = browser_visible
        self.has_cookie_source = has_cookie_source


class TipTests(unittest.TestCase):
    def tip(self, msg, **engine):
        holder = type("Holder", (), {"_engine": FakeEngine(**engine)})()
        return DownloadWorker._tip_for(holder, msg)

    def test_unsupported_site_suggests_visible_browser(self):
        self.assertIn("Show browser", self.tip("ERROR: Unsupported URL: https://x"))

    def test_unsupported_site_with_browser_already_visible(self):
        tip = self.tip("ERROR: Unsupported URL: https://x", browser_visible=True)
        self.assertNotIn("Show browser", tip)
        self.assertIn("Referer", tip)

    def test_cookie_decryption_points_to_firefox(self):
        self.assertIn("Firefox", self.tip("Failed to decrypt with DPAPI"))

    def test_login_required_without_cookies(self):
        self.assertIn("Browser cookies", self.tip("Sign in to confirm your age"))
        self.assertEqual(self.tip("Sign in to confirm your age", has_cookie_source=True), "")

    def test_ordinary_error_has_no_tip(self):
        self.assertEqual(self.tip("HTTP Error 404: Not Found"), "")


if __name__ == "__main__":
    unittest.main()
