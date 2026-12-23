"""Roku-compatible video conversion via ffmpeg.

Provides:
  - get_ffprobe_path()      — locate ffprobe alongside ffmpeg
  - probe_media()           — ffprobe-based, per-stream compatibility report
  - is_roku_compatible()    — yes/no summary of that report
  - RokuConverter           — makes a file Roku-playable (H.264/AAC/MP4),
                              re-encoding only the streams that need it
"""

import json
import logging
import shutil
import subprocess
import threading
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Callable, Optional

from src.downloader.models import DownloadJob
from src.utils.formatters import format_eta

logger = logging.getLogger(__name__)

# Roku-acceptable codec sets
_ROKU_VIDEO_CODECS = {"h264"}
_ROKU_AUDIO_CODECS = {"aac", "ac3"}
_ROKU_MAX_WIDTH = 1920    # H.264 on Roku tops out at 1080p
_ROKU_MAX_HEIGHT = 1080
_DEFAULT_MAX_FPS = 30.0
_HDR_TRANSFERS = {"smpte2084", "arib-std-b67"}  # HDR10 / HLG

# Fit inside 1920x1080 keeping the aspect ratio; never upscale; even dimensions.
_SCALE_FILTER = (
    f"scale='min({_ROKU_MAX_WIDTH},iw)':'min({_ROKU_MAX_HEIGHT},ih)'"
    ":force_original_aspect_ratio=decrease:force_divisible_by=2"
)

# Video encoder settings. NVENC (NVIDIA GPU) is several times faster than
# x264; its constant-quality 23 lands close to x264's CRF 22 visually, at a
# somewhat larger file size.
_X264_ARGS = ["-c:v", "libx264", "-preset", "medium", "-crf", "22"]
_NVENC_ARGS = [
    "-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq",
    "-rc", "vbr", "-cq", "23", "-b:v", "0",
]

# The app runs under pythonw.exe (no console). Without this flag, Windows gives
# every ffmpeg/ffprobe child its OWN new console window — and closing that
# window sends CTRL_CLOSE_EVENT, which kills ffmpeg mid-transcode
# ("received signal 15", exit code 3221225786 / 0xC000013A).
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class ConversionError(RuntimeError):
    """ffmpeg exited with a non-zero return code."""

class ConversionCancelledError(ConversionError):
    """User cancelled during conversion."""


# ---------------------------------------------------------------------------
# ffprobe path detection
# ---------------------------------------------------------------------------

def get_ffprobe_path(ffmpeg_path: str) -> Optional[str]:
    """Find ffprobe by looking next to ffmpeg, then system PATH.

    Returns the absolute path string, or None if not found.
    """
    if not ffmpeg_path:
        return None

    # Sibling to ffmpeg binary
    p = Path(ffmpeg_path)
    for name in ("ffprobe.exe", "ffprobe"):
        candidate = p.parent / name
        if candidate.is_file():
            logger.debug("ffprobe: found sibling at %s", candidate)
            return str(candidate)

    # System PATH
    found = shutil.which("ffprobe")
    if found:
        logger.debug("ffprobe: found on PATH at %s", found)
        return found

    logger.debug("ffprobe: not found — compatibility check will be skipped")
    return None


# ---------------------------------------------------------------------------
# Compatibility check
# ---------------------------------------------------------------------------

@dataclass
class MediaProbe:
    """What ffprobe found, judged stream by stream against Roku's limits.

    An empty `video_issue` / `audio_issue` means that stream can be copied
    as-is; otherwise it holds the reason the stream must be re-encoded.
    """

    format_name: str = ""
    container_ok: bool = False
    duration: float = 0.0
    has_video: bool = False
    video_issue: str = ""
    has_audio: bool = False
    audio_issue: str = ""
    width: int = 0
    height: int = 0
    fps: float = 0.0
    hdr: bool = False

    @property
    def oversized(self) -> bool:
        return self.width > _ROKU_MAX_WIDTH or self.height > _ROKU_MAX_HEIGHT

    def first_issue(self) -> str:
        """Why the file is not Roku-playable as it stands; "" if it is."""
        if not self.container_ok:
            return f"Container is not MP4 (got '{self.format_name}')"
        if not self.has_video:
            return "No compatible video stream found"
        if self.video_issue:
            return self.video_issue
        if not self.has_audio:
            return "No compatible audio stream found"
        return self.audio_issue


def probe_media(
    filepath: str, ffprobe_path: str, max_fps: float = _DEFAULT_MAX_FPS
) -> tuple[Optional[MediaProbe], str]:
    """Run ffprobe on filepath. Returns (probe, "") or (None, error)."""
    cmd = [
        ffprobe_path, "-v", "quiet",
        "-print_format", "json",
        "-show_streams", "-show_format",
        filepath,
    ]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=True,
            creationflags=_NO_WINDOW,
        )
        data = json.loads(result.stdout)
    except subprocess.TimeoutExpired:
        return None, "ffprobe timed out"
    except subprocess.CalledProcessError as exc:
        return None, f"ffprobe failed (exit {exc.returncode})"
    except (ValueError, OSError) as exc:
        return None, f"ffprobe parse error: {exc}"

    fmt = data.get("format", {})
    probe = MediaProbe(format_name=fmt.get("format_name", ""))
    probe.container_ok = "mp4" in probe.format_name or "mov" in probe.format_name
    try:
        probe.duration = float(fmt.get("duration", 0) or 0)
    except (TypeError, ValueError):
        probe.duration = 0.0

    for s in data.get("streams", []):
        ctype = s.get("codec_type")

        if ctype == "video" and not probe.has_video:
            # Embedded cover art is reported as a video stream; not the video.
            if (s.get("disposition") or {}).get("attached_pic"):
                continue
            probe.has_video = True
            probe.width = int(s.get("width") or 0)
            probe.height = int(s.get("height") or 0)
            try:
                probe.fps = float(Fraction(s.get("avg_frame_rate", "0/1")))
            except (ValueError, ZeroDivisionError):
                probe.fps = 0.0
            color_transfer = s.get("color_transfer", "")
            probe.hdr = color_transfer in _HDR_TRANSFERS

            vcodec = s.get("codec_name", "")
            pix_fmt = s.get("pix_fmt", "")
            if vcodec not in _ROKU_VIDEO_CODECS:
                probe.video_issue = f"Video codec is '{vcodec}', not H.264"
            elif pix_fmt != "yuv420p":
                probe.video_issue = f"Pixel format is '{pix_fmt}', not yuv420p"
            elif probe.hdr:
                probe.video_issue = (
                    f"HDR content detected ({color_transfer}) — "
                    "Roku requires SDR H.264. Conversion will proceed but "
                    "colors may appear washed out without tonemapping."
                )
            elif probe.oversized:
                probe.video_issue = (
                    f"Resolution {probe.width}x{probe.height} exceeds Roku's "
                    f"H.264 limit of {_ROKU_MAX_WIDTH}x{_ROKU_MAX_HEIGHT}"
                )
            elif probe.fps > max_fps:
                probe.video_issue = (
                    f"Frame rate {probe.fps:.2f}fps exceeds Roku limit of {max_fps:g}fps"
                )

        elif ctype == "audio" and not probe.has_audio:
            probe.has_audio = True
            acodec = s.get("codec_name", "")
            channels = s.get("channels", 0)
            if acodec not in _ROKU_AUDIO_CODECS:
                probe.audio_issue = f"Audio codec is '{acodec}', not AAC or AC-3"
            elif channels > 2:
                probe.audio_issue = (
                    f"Audio has {channels} channels; Roku requires stereo (≤2)"
                )

    return probe, ""


def is_roku_compatible(
    filepath: str, ffprobe_path: str, max_fps: float = _DEFAULT_MAX_FPS
) -> tuple[bool, str]:
    """Run ffprobe on filepath and check Roku compatibility.

    Returns (True, "") if compatible, or (False, reason) if not.
    Checks: MP4 container, H.264 video, yuv420p, ≤1080p, ≤max_fps, no HDR
            (PQ/HLG), AAC/AC-3 audio, ≤2 channels.
    """
    probe, error = probe_media(filepath, ffprobe_path, max_fps)
    if probe is None:
        return False, error
    issue = probe.first_issue()
    return (not issue), issue


# ---------------------------------------------------------------------------
# Roku converter
# ---------------------------------------------------------------------------

class RokuConverter:
    """Makes a downloaded video Roku-compatible (H.264/AAC/MP4).

    Only what is wrong gets re-encoded: a file whose video is fine but whose
    audio or container is not keeps its video untouched, which takes seconds
    instead of minutes.

    Thread-safe: one instance is shared across all DownloadWorker threads.
    Video re-encodes run one at a time (each already uses every core, or the
    one GPU encoder); stream copies are never held up behind them.
    """

    def __init__(
        self,
        ffmpeg_path: str,
        ffprobe_path: Optional[str],
        max_fps: float = _DEFAULT_MAX_FPS,
        video_encoder: str = "auto",
    ) -> None:
        self._ffmpeg_path = ffmpeg_path
        self._ffprobe_path = ffprobe_path
        self._max_fps = float(max_fps) if max_fps and float(max_fps) > 0 else _DEFAULT_MAX_FPS
        # "auto" = NVENC when this machine has it, else x264. "x264" = always x264.
        self._encoder_pref = (video_encoder or "auto").lower()
        self._nvenc_ok: Optional[bool] = None     # None = not tested yet
        self._nvenc_lock = threading.Lock()
        self._encode_slot = threading.Semaphore(1)
        # ffmpeg children currently running, so kill_all() can stop them.
        self._procs: set[subprocess.Popen] = set()
        self._procs_lock = threading.Lock()

    def kill_all(self) -> None:
        """Kill every running ffmpeg. Called at shutdown so none is orphaned."""
        with self._procs_lock:
            procs = list(self._procs)
        for proc in procs:
            try:
                proc.kill()
            except OSError:
                pass

    # ------------------------------------------------------------------
    # Public
    # ------------------------------------------------------------------

    def convert(
        self,
        job: DownloadJob,
        input_path: str,
        subtitle_path: Optional[str],
        progress_cb: Callable[[float, str], None],
        cancel_event: threading.Event,
    ) -> str:
        """Convert input_path to Roku-compatible MP4.

        Returns the path of the resulting file, which always ends in .mp4: an
        .mp4 input is replaced in place, any other input (.webm, .mkv, …) is
        replaced by "<stem>.mp4" and the original deleted.
        If already compatible, returns input_path at once — unless a subtitle
        file was supplied, in which case it is muxed in without re-encoding.
        On cancel/error, partial output is deleted and the original is intact.
        """
        tag = job.job_id[:8]
        has_subtitle = bool(subtitle_path and Path(subtitle_path).is_file())

        # ── 1. Work out which streams actually need re-encoding ───────────
        probe: Optional[MediaProbe] = None
        if self._ffprobe_path:
            probe, error = probe_media(input_path, self._ffprobe_path, self._max_fps)
            if probe is None:
                logger.warning("[%s] %s — converting everything.", tag, error)
        else:
            logger.info("[%s] ffprobe not available — converting everything.", tag)

        copy_video = copy_audio = False
        if probe is not None:
            if not probe.has_video:
                logger.info("[%s] No video stream — nothing to convert.", tag)
                progress_cb(100.0, "")
                return input_path

            copy_video = not probe.video_issue
            copy_audio = not probe.audio_issue    # also true when there is no audio

            if copy_video and copy_audio and probe.container_ok and not has_subtitle:
                logger.info("[%s] Already Roku-compatible — skipping conversion.", tag)
                progress_cb(100.0, "")
                return input_path

            for issue in (probe.video_issue, probe.audio_issue):
                if issue:
                    logger.info("[%s] %s", tag, issue)
            if probe.hdr:
                logger.warning("[%s] HDR WARNING: %s", tag, probe.video_issue)
            logger.info(
                "[%s] Plan: video %s, audio %s%s.", tag,
                "copy" if copy_video else "re-encode",
                "copy" if copy_audio else "re-encode",
                ", embed subtitles" if has_subtitle else "",
            )

        total_secs = probe.duration if probe else 0.0

        # ── 2. Output shape for a video re-encode ─────────────────────────
        # Known source: scale only if it is over 1080p, and cap the frame rate
        # only if it is over the limit (never pad 24 fps up to 30).
        # Unknown source (no ffprobe): apply both; each is a no-op when the
        # source is already within limits, except that the rate becomes fixed.
        scale = probe.oversized if probe else True
        out_fps: Optional[float] = self._max_fps
        if probe and probe.fps <= self._max_fps:
            out_fps = None
        level = "4.2" if (out_fps or (probe.fps if probe else 0.0)) > 30 else "4.1"

        # ── 3. Build output path ──────────────────────────────────────────
        p = Path(input_path)
        output_path = p.with_name(p.stem + "_roku.mp4")

        def run(encoder_args: Optional[list[str]]) -> None:
            cmd = self._build_command(
                input_path, str(output_path),
                subtitle_path if has_subtitle else None,
                video_args=encoder_args,
                copy_audio=copy_audio,
                scale=scale, out_fps=out_fps, level=level,
            )
            logger.debug("[%s] ffmpeg cmd: %s", tag, " ".join(cmd))
            try:
                self._run_ffmpeg(cmd, total_secs, progress_cb, cancel_event)
            except ConversionError:
                _safe_delete(output_path)
                raise

        # ── 4. Run ffmpeg ─────────────────────────────────────────────────
        if copy_video:
            run(None)
        else:
            self._wait_for_encode_slot(progress_cb, cancel_event)
            try:
                if self._use_nvenc():
                    try:
                        run(_NVENC_ARGS)
                    except ConversionCancelledError:
                        raise
                    except ConversionError as exc:
                        logger.warning(
                            "[%s] GPU encode failed (%s) — retrying on CPU.",
                            tag, str(exc)[:200],
                        )
                        run(_X264_ARGS)
                else:
                    run(_X264_ARGS)
            finally:
                self._encode_slot.release()

        # ── 5. Swap the result in for the original (same folder, same FS) ─
        # The result is MP4 whatever the input was, so it must not keep a
        # .webm / .mkv name.
        logger.info("[%s] Conversion complete — replacing original.", tag)
        try:
            if p.suffix.lower() == ".mp4":
                output_path.replace(p)
                return str(p)

            final_path = p.with_suffix(".mp4")
            if final_path.exists():
                # An unrelated file already owns that name: leave it alone and
                # keep the result under its "_roku.mp4" name.
                final_path = output_path
            else:
                output_path.replace(final_path)
            p.unlink(missing_ok=True)
            return str(final_path)
        except OSError as exc:
            _safe_delete(output_path)
            raise ConversionError(f"Could not replace the original file: {exc}") from exc

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _wait_for_encode_slot(
        self,
        progress_cb: Callable[[float, str], None],
        cancel_event: threading.Event,
    ) -> None:
        """Block until no other video re-encode is running; honours cancel."""
        announced = False
        while not self._encode_slot.acquire(timeout=0.25):
            if cancel_event.is_set():
                raise ConversionCancelledError("Cancelled by user")
            if not announced:
                progress_cb(-1.0, "Waiting for another conversion to finish…")
                announced = True
        if cancel_event.is_set():
            self._encode_slot.release()
            raise ConversionCancelledError("Cancelled by user")

    def _use_nvenc(self) -> bool:
        """True if video should be encoded on the NVIDIA GPU. Tested once."""
        if self._encoder_pref == "x264":
            return False
        with self._nvenc_lock:
            if self._nvenc_ok is None:
                self._nvenc_ok = self._test_nvenc()
                logger.info(
                    "Video encoder: %s",
                    "NVIDIA GPU (h264_nvenc)" if self._nvenc_ok else "CPU (libx264)",
                )
            return self._nvenc_ok

    def _test_nvenc(self) -> bool:
        """Encode a few blank frames with the real settings; True if it works.

        Listing encoders is not enough: ffmpeg builds include h264_nvenc on
        machines with no NVIDIA GPU or an outdated driver.
        """
        cmd = [
            self._ffmpeg_path, "-v", "error", "-f", "lavfi",
            "-i", "color=black:size=320x240:rate=30:duration=0.2",
            *_NVENC_ARGS, "-profile:v", "high", "-pix_fmt", "yuv420p",
            "-f", "null", "-",
        ]
        try:
            result = subprocess.run(
                cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
                stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.debug("NVENC test could not run: %s", exc)
            return False
        if result.returncode != 0:
            logger.debug("NVENC unavailable: %s", result.stderr.strip()[-300:])
        return result.returncode == 0

    def _build_command(
        self,
        input_path: str,
        output_path: str,
        subtitle_path: Optional[str],
        video_args: Optional[list[str]] = None,
        copy_audio: bool = False,
        scale: bool = False,
        out_fps: Optional[float] = None,
        level: str = "4.1",
    ) -> list[str]:
        """Assemble the ffmpeg argument list.

        video_args=None copies the video stream untouched; otherwise it is the
        encoder selection (_X264_ARGS / _NVENC_ARGS) and the video is
        re-encoded, scaled to fit 1080p if `scale`, at `out_fps` if given.
        """
        cmd: list[str] = [self._ffmpeg_path, "-y"]

        # Inputs
        cmd += ["-i", input_path]
        if subtitle_path:
            cmd += ["-i", subtitle_path]

        # Video
        if video_args is None:
            cmd += ["-c:v", "copy"]
        else:
            cmd += [
                *video_args,
                "-profile:v", "high",
                "-level:v", level,
                "-pix_fmt", "yuv420p",
            ]
            if scale:
                cmd += ["-vf", _SCALE_FILTER]
            if out_fps:
                cmd += ["-r", f"{out_fps:g}"]
            cmd += ["-fps_mode", "cfr"]

        # Audio
        if copy_audio:
            cmd += ["-c:a", "copy"]
        else:
            cmd += ["-c:a", "aac", "-b:a", "192k", "-ac", "2"]

        # Stream mapping (explicit when subtitle input exists)
        if subtitle_path:
            cmd += [
                "-map", "0:v:0",
                "-map", "0:a:0?",
                "-map", "1:s:0",
                "-c:s", "mov_text",
                "-metadata:s:s:0", "language=eng",
            ]

        # Container / metadata
        cmd += [
            "-movflags", "+faststart",
            "-avoid_negative_ts", "make_zero",
            "-map_metadata", "0",
        ]

        # Progress pipe
        cmd += ["-progress", "pipe:1", "-nostats"]

        cmd.append(output_path)
        return cmd

    def _run_ffmpeg(
        self,
        cmd: list[str],
        total_secs: float,
        progress_cb: Callable[[float, str], None],
        cancel_event: threading.Event,
    ) -> None:
        """Run ffmpeg, parse -progress output, drive progress_cb.

        Progress convention for the callback:
          pct >= 0   → determinate progress (0–100)
          pct == -1  → indeterminate (duration unknown); second arg is speed string
        """
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace",
            bufsize=1,
            creationflags=_NO_WINDOW,
        )
        with self._procs_lock:
            self._procs.add(proc)

        # ── Drain stderr in a background thread ──────────────────────────
        # CRITICAL: reading stdout line-by-line while stderr fills its pipe
        # buffer (64 KB on Windows) causes a deadlock — ffmpeg blocks writing
        # stderr, we block reading stdout, neither makes progress.
        stderr_lines: list[str] = []

        def _drain_stderr() -> None:
            assert proc.stderr is not None
            for line in proc.stderr:
                stderr_lines.append(line)

        stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
        stderr_thread.start()

        # ── Parse -progress pipe:1 output ────────────────────────────────
        # ffmpeg emits blocks of key=value pairs ending with "progress=continue"
        # or "progress=end". We accumulate per-block and emit one update each
        # time we see a progress= line so we don't spam the queue.
        current_speed = ""
        elapsed_secs = 0.0

        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                if cancel_event.is_set():
                    proc.kill()
                    proc.wait()
                    raise ConversionCancelledError("Cancelled by user")

                line = line.strip()
                if "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                value = value.strip()

                if key == "speed" and value not in ("N/A", "0x"):
                    current_speed = f"{value} speed"

                elif key == "out_time_ms":
                    try:
                        elapsed_secs = max(0.0, int(value) / 1_000_000)
                    except ValueError:
                        pass

                elif key == "progress":
                    if value == "end":
                        progress_cb(100.0, "")
                    else:
                        # Emit one update per ffmpeg progress block (~every 0.5s)
                        if total_secs > 0:
                            pct = min(99.9, elapsed_secs / total_secs * 100.0)
                            remaining = max(0.0, total_secs - elapsed_secs)
                            progress_cb(pct, format_eta(remaining))
                        else:
                            # Duration unknown → indeterminate; pass speed as info
                            progress_cb(-1.0, current_speed)

        finally:
            stderr_thread.join(timeout=10)
            proc.wait()
            for pipe in (proc.stdout, proc.stderr):
                if pipe:
                    pipe.close()
            with self._procs_lock:
                self._procs.discard(proc)

        # ffmpeg killed from outside (kill_all at shutdown) ends the loop above
        # without passing the in-loop check; that is still a cancel, not an error.
        if cancel_event.is_set():
            raise ConversionCancelledError("Cancelled by user")

        stderr_text = "".join(stderr_lines)
        if proc.returncode not in (0, None):
            snippet = stderr_text[-600:].strip() if stderr_text else "no stderr output"
            raise ConversionError(
                f"ffmpeg exited with code {proc.returncode}. Details: {snippet}"
            )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _safe_delete(path) -> None:
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass
