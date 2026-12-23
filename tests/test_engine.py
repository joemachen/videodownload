"""URL classification, yt-dlp options and filename handling in the engine."""

import unittest

import yt_dlp
from yt_dlp.utils import DownloadError, ExtractorError, UnsupportedError

from src.downloader import engine
from src.downloader.engine import DownloadEngine
from src.downloader.errors import UserCancelled
from src.downloader.models import DownloadJob


def opts_for(quality="Best", roku=False, folder="out", **job_kwargs):
    job = DownloadJob("https://example.com/v", quality, folder, roku_convert=roku, **job_kwargs)
    return DownloadEngine(roku_max_fps=30).build_ydl_opts(job, lambda d: None, lambda d: None)


class UrlClassificationTests(unittest.TestCase):
    def test_direct_media_urls(self):
        self.assertTrue(engine._is_direct_media_url("https://cdn.x/a/master.m3u8?t=1"))
        self.assertTrue(engine._is_direct_media_url("https://cdn.x/a/clip.MP4"))
        self.assertFalse(engine._is_direct_media_url("https://www.youtube.com/watch?v=abc"))

    def test_direct_media_title(self):
        t = engine._direct_media_title
        self.assertEqual(t("https://cdn.x/My%20Clip.mp4", "", "12345678"), "My Clip")
        # generic playlist name → last segment of the Referer
        self.assertEqual(t("https://cdn.x/hls/master.m3u8", "https://site.x/e/abc123", "12345678"), "abc123")
        self.assertEqual(t("https://cdn.x/hls/master.m3u8", "", "12345678abc"), "video-12345678")


class ErrorClassificationTests(unittest.TestCase):
    def test_unsupported(self):
        self.assertTrue(engine._is_unsupported(UnsupportedError("https://x")))
        self.assertTrue(engine._is_unsupported(DownloadError("ERROR: Unsupported URL: https://x")))
        self.assertFalse(engine._is_unsupported(DownloadError("HTTP Error 404")))

    def test_policy_block(self):
        blocked = ExtractorError("This website is no longer supported", expected=True, ie="Piracy")
        self.assertTrue(engine._is_policy_blocked(blocked))
        self.assertFalse(engine._is_policy_blocked(DownloadError("HTTP Error 404")))

    def test_user_cancel_is_not_mistaken_for_either(self):
        cancel = UserCancelled()
        self.assertFalse(engine._is_unsupported(cancel))
        self.assertFalse(engine._is_policy_blocked(cancel))
        # …and is not a DownloadError, so the worker's error path never sees it.
        self.assertNotIsInstance(cancel, DownloadError)


class OptionTests(unittest.TestCase):
    def test_always_capped_at_1080p(self):
        self.assertEqual(opts_for()["format_sort"], ["res:1080", "vcodec:h264", "acodec:aac"])

    def test_roku_mode_prefers_compatible_formats(self):
        self.assertEqual(
            opts_for(roku=True)["format_sort"],
            ["res:1080", "fps:30", "vcodec:h264", "acodec:aac"],
        )

    def test_audio_only_has_no_video_preferences(self):
        self.assertNotIn("format_sort", opts_for("Audio Only", roku=True))

    def test_single_video_from_playlist_links(self):
        self.assertTrue(opts_for()["noplaylist"])

    def test_fragments_are_never_silently_skipped(self):
        o = opts_for()
        self.assertFalse(o["skip_unavailable_fragments"])
        self.assertGreater(o["fragment_retries"], 0)

    def test_referer_and_subtitles(self):
        o = opts_for(referer="https://site.x/page", download_subtitles=True)
        self.assertEqual(o["http_headers"], {"Referer": "https://site.x/page"})
        self.assertTrue(o["writesubtitles"])


class FormatSelectionTests(unittest.TestCase):
    """What yt-dlp actually picks, given a made-up list of formats."""

    @staticmethod
    def video(fid, codec, height, fps):
        return {"format_id": fid, "url": f"http://x/{fid}", "vcodec": codec, "acodec": "none",
                "ext": "mp4" if codec.startswith("avc") else "webm",
                "height": height, "width": height * 16 // 9, "fps": fps,
                "tbr": height * 4, "protocol": "https"}

    @staticmethod
    def audio(fid, codec, ext):
        return {"format_id": fid, "url": f"http://x/{fid}", "vcodec": "none", "acodec": codec,
                "ext": ext, "abr": 128, "tbr": 128, "protocol": "https"}

    def pick(self, videos, roku):
        o = opts_for(roku=roku)
        o.update(simulate=True, logger=type("Quiet", (), {
            "debug": lambda s, m: None, "warning": lambda s, m: None, "error": lambda s, m: None})())
        formats = videos + [self.audio("opus", "opus", "webm"), self.audio("m4a", "mp4a.40.2", "m4a")]
        with yt_dlp.YoutubeDL(o) as ydl:
            info = ydl.process_video_result(
                {"id": "x", "title": "t", "extractor": "test", "extractor_key": "Test",
                 "webpage_url": "http://x", "formats": formats}, download=False)
        return [f["format_id"] for f in info["requested_formats"]]

    def test_4k_source_is_fetched_at_1080p(self):
        videos = [self.video("av1-2160", "av01.0.13M.08", 2160, 60),
                  self.video("vp9-1080", "vp09.00.41.08", 1080, 30),
                  self.video("avc-1080", "avc1.640028", 1080, 30)]
        self.assertNotEqual(self.pick(videos, roku=False)[0], "av1-2160")
        self.assertEqual(self.pick(videos, roku=True), ["avc-1080", "m4a"])

    def test_resolution_beats_codec(self):
        # 1080p exists only as VP9: take it (and convert) rather than drop to 720p.
        videos = [self.video("vp9-1080", "vp09.00.40.08", 1080, 30),
                  self.video("avc-720", "avc1.4D401F", 720, 30)]
        self.assertEqual(self.pick(videos, roku=True)[0], "vp9-1080")


class FilenameTests(unittest.TestCase):
    def prepare(self, title, folder="C:/Videos/100% mine"):
        o = opts_for(folder=folder)
        with yt_dlp.YoutubeDL(o) as ydl:
            return ydl.prepare_filename({"id": "x", "title": title, "ext": "mp4"})

    def test_percent_in_folder_name_is_literal(self):
        self.assertIn("100% mine", self.prepare("Clip").replace("\\", "/"))

    def test_long_titles_are_truncated(self):
        name = self.prepare("word " * 200).replace("\\", "/").rsplit("/", 1)[-1]
        self.assertLessEqual(len(name), 160)
        self.assertTrue(name.endswith(".mp4"))

    def test_literal_stem(self):
        self.assertEqual(engine._literal_stem("50% off %(title)s"), "50 off (title)s")
        self.assertLessEqual(len(engine._literal_stem("é" * 500).encode()), 150)
        self.assertEqual(engine._literal_stem("%%"), "video")


if __name__ == "__main__":
    unittest.main()
