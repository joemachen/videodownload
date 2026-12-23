"""RokuConverter: command building (pure) and real conversions (need ffmpeg)."""

import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from src.downloader.converter import (
    ConversionCancelledError,
    MediaProbe,
    RokuConverter,
    _NVENC_ARGS,
    _X264_ARGS,
    get_ffprobe_path,
    is_roku_compatible,
    probe_media,
)

FFMPEG = shutil.which("ffmpeg")
FFPROBE = get_ffprobe_path(FFMPEG) if FFMPEG else None


class Job:
    job_id = "testjob0"


class CommandTests(unittest.TestCase):
    def build(self, **kwargs):
        return RokuConverter("ffmpeg", None)._build_command("in.mkv", "out.mp4", None, **kwargs)

    def test_copy_everything(self):
        cmd = self.build(copy_audio=True)
        self.assertIn("copy", cmd[cmd.index("-c:v") + 1])
        self.assertEqual(cmd[cmd.index("-c:a") + 1], "copy")
        self.assertNotIn("-vf", cmd)

    def test_x264_encode_with_scale_and_fps_cap(self):
        cmd = self.build(video_args=_X264_ARGS, scale=True, out_fps=30, level="4.1")
        self.assertEqual(cmd[cmd.index("-c:v") + 1], "libx264")
        self.assertIn("-vf", cmd)
        self.assertEqual(cmd[cmd.index("-r") + 1], "30")
        self.assertEqual(cmd[cmd.index("-c:a") + 1], "aac")

    def test_no_fps_flag_when_source_is_within_limit(self):
        self.assertNotIn("-r", self.build(video_args=_NVENC_ARGS))

    def test_subtitle_mapping(self):
        cmd = RokuConverter("ffmpeg", None)._build_command("in.mp4", "out.mp4", "in.en.srt", copy_audio=True)
        self.assertEqual(cmd.count("-i"), 2)
        self.assertIn("mov_text", cmd)
        self.assertEqual(cmd[-1], "out.mp4")


class ProbeLogicTests(unittest.TestCase):
    def test_first_issue_order(self):
        p = MediaProbe(format_name="matroska,webm", has_video=True, has_audio=True)
        self.assertIn("Container", p.first_issue())
        p = MediaProbe(format_name="mov,mp4", container_ok=True, has_video=True, has_audio=True)
        self.assertEqual(p.first_issue(), "")

    def test_oversized(self):
        self.assertTrue(MediaProbe(width=3840, height=2160).oversized)
        self.assertFalse(MediaProbe(width=1920, height=1080).oversized)


@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe not on PATH")
class RealConversionTests(unittest.TestCase):
    """Small generated clips through the real ffmpeg. CPU encoder, for determinism."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.conv = RokuConverter(FFMPEG, FFPROBE, video_encoder="x264")
        self.cancel = threading.Event()

    def make(self, name, vcodec, acodec, size="320x240", rate=25, dur="1", extra=()):
        path = self.dir / name
        subprocess.run(
            [FFMPEG, "-y", "-v", "error",
             "-f", "lavfi", "-i", f"testsrc=size={size}:rate={rate}:duration={dur}",
             "-f", "lavfi", "-i", f"sine=duration={dur}",
             "-c:v", vcodec, "-pix_fmt", "yuv420p", *extra, "-c:a", acodec, "-shortest", str(path)],
            check=True, stdin=subprocess.DEVNULL,
        )
        return path

    def convert(self, path, subtitle=None, conv=None):
        return Path((conv or self.conv).convert(
            Job, str(path), str(subtitle) if subtitle else None, lambda pct, eta: None, self.cancel))

    def video_md5(self, path):
        return subprocess.run(
            [FFMPEG, "-v", "error", "-i", str(path), "-map", "0:v:0", "-c", "copy", "-f", "md5", "-"],
            capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.strip()

    def assertCompatible(self, path):
        ok, reason = is_roku_compatible(str(path), FFPROBE)
        self.assertTrue(ok, reason)

    def test_webm_becomes_mp4_and_original_is_removed(self):
        src = self.make("clip.webm", "libvpx", "libvorbis")
        out = self.convert(src)
        self.assertEqual(out.name, "clip.mp4")
        self.assertFalse(src.exists())
        self.assertFalse((self.dir / "clip_roku.mp4").exists())
        self.assertCompatible(out)

    def test_unrelated_mp4_is_not_overwritten(self):
        src = self.make("taken.webm", "libvpx", "libvorbis")
        (self.dir / "taken.mp4").write_text("unrelated")
        out = self.convert(src)
        self.assertEqual(out.name, "taken_roku.mp4")
        self.assertEqual((self.dir / "taken.mp4").read_text(), "unrelated")

    def test_compatible_file_is_left_alone(self):
        src = self.make("ok.mp4", "libx264", "aac")
        before = src.read_bytes()
        self.assertEqual(self.convert(src), src)
        self.assertEqual(src.read_bytes(), before)

    def test_wrong_audio_only_copies_the_video(self):
        src = self.make("a.mkv", "libx264", "libopus")
        md5 = self.video_md5(src)
        out = self.convert(src)
        self.assertEqual(self.video_md5(out), md5)
        self.assertCompatible(out)

    def test_wrong_container_only_is_a_remux(self):
        src = self.make("b.mkv", "libx264", "aac")
        md5 = self.video_md5(src)
        out = self.convert(src)
        self.assertEqual(out.name, "b.mp4")
        self.assertEqual(self.video_md5(out), md5)

    def test_frame_rate_only_capped_when_over_limit(self):
        out = self.convert(self.make("f24.webm", "libvpx", "libvorbis", rate=24))
        self.assertAlmostEqual(probe_media(str(out), FFPROBE)[0].fps, 24, delta=0.1)
        out = self.convert(self.make("f60.webm", "libvpx", "libvorbis", rate=60))
        self.assertAlmostEqual(probe_media(str(out), FFPROBE)[0].fps, 30, delta=0.1)

    def test_higher_fps_limit_is_honoured(self):
        src = self.make("g60.mp4", "libx264", "aac", rate=60)
        self.assertFalse(is_roku_compatible(str(src), FFPROBE, 30)[0])
        conv60 = RokuConverter(FFMPEG, FFPROBE, max_fps=60, video_encoder="x264")
        self.assertEqual(self.convert(src, conv=conv60), src)

    def test_above_1080p_is_scaled_down(self):
        src = self.make("uhd.mp4", "libx264", "aac", size="2560x1440", extra=("-preset", "ultrafast"))
        self.assertFalse(is_roku_compatible(str(src), FFPROBE)[0])
        probe = probe_media(str(self.convert(src)), FFPROBE)[0]
        self.assertEqual((probe.width, probe.height), (1920, 1080))

    def test_subtitles_are_embedded_without_reencoding(self):
        src = self.make("s.mp4", "libx264", "aac")
        srt = self.dir / "s.en.srt"
        srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nhello\n")
        md5 = self.video_md5(src)
        out = self.convert(src, subtitle=srt)
        codecs = subprocess.run(
            [FFPROBE, "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(out)],
            capture_output=True, text=True).stdout.split()
        self.assertIn("mov_text", codecs)
        self.assertEqual(self.video_md5(out), md5)

    def test_cancel_cleans_up_and_keeps_original(self):
        src = self.make("c.webm", "libvpx", "libvorbis")
        self.cancel.set()
        with self.assertRaises(ConversionCancelledError):
            self.convert(src)
        self.assertTrue(src.exists())
        self.assertFalse((self.dir / "c_roku.mp4").exists())

    def test_waiting_encode_can_be_cancelled(self):
        src = self.make("w.webm", "libvpx", "libvorbis")
        self.conv._encode_slot.acquire()          # another encode "in progress"
        self.addCleanup(self.conv._encode_slot.release)
        result = {}

        def run():
            try:
                self.convert(src)
            except Exception as exc:
                result["error"] = type(exc).__name__

        thread = threading.Thread(target=run)
        thread.start()
        thread.join(0.6)
        self.assertTrue(thread.is_alive(), "should be waiting for the encode slot")
        self.cancel.set()
        thread.join(3)
        self.assertEqual(result.get("error"), "ConversionCancelledError")


if __name__ == "__main__":
    unittest.main()
