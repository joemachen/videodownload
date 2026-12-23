import logging
import queue
import threading
from pathlib import Path
from typing import Callable, Optional

import yt_dlp  # type: ignore

from src.config.defaults import AUDIO_ONLY
from src.downloader.converter import (
    ConversionCancelledError,
    ConversionError,
    RokuConverter,
)
from src.downloader.engine import DownloadEngine
from src.downloader.errors import UserCancelled
from src.downloader.models import DownloadJob, DownloadStatus
from src.utils.formatters import format_eta, format_speed

logger = logging.getLogger(__name__)

# Subtitle sidecars yt-dlp may write, in order of preference.
_SUB_LANGS = ("en", "en-US", "en-orig", "en-GB")
_SUB_EXTS = (".srt", ".vtt")


class DownloadWorker(threading.Thread):
    """Runs a single download job in a background daemon thread.

    All GUI updates are posted as typed dicts onto update_queue.
    The main thread drains that queue on a timer — zero GUI
    calls ever happen from this thread.

    Post-download pipeline (both steps run in this same thread):
      1. yt-dlp download + ffmpeg mux  (DOWNLOADING → PROCESSING)
      2. Roku conversion if requested  (CONVERTING → COMPLETE)
    """

    def __init__(
        self,
        job: DownloadJob,
        engine: DownloadEngine,
        update_queue: queue.Queue,
        cancel_event: threading.Event,
        converter: Optional[RokuConverter] = None,
        on_done: Optional[Callable[[], None]] = None,
        on_download_done: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(daemon=True, name=f"worker-{job.job_id[:8]}")
        self.job = job
        self._engine = engine
        self._update_queue = update_queue
        self._cancel_event = cancel_event
        self._converter = converter
        self._done_cb = on_done
        self._download_done_cb = on_download_done

        # Final file on disk per downloaded video (video id → path), filled in
        # by the postprocessor hook. One entry normally; several for a playlist.
        self._files: dict[str, str] = {}
        # Last title sent to the GUI, so it is only re-sent when it changes.
        self._posted_title = job.title

    # ------------------------------------------------------------------
    # Thread entry point
    # ------------------------------------------------------------------

    def run(self) -> None:
        try:
            self._run_job()
        finally:
            if self._done_cb:
                self._done_cb()

    def _run_job(self) -> None:
        job = self.job

        if self._cancel_event.is_set():
            self._post_status(DownloadStatus.CANCELLED)
            return

        self._post_status(DownloadStatus.DOWNLOADING)
        self._post_step("🔍  Connecting to site...")

        try:
            # ── Phase 1: yt-dlp download + mux ───────────────────────────
            self._engine.download(
                job,
                progress_hook=self._make_progress_hook(),
                postprocessor_hook=self._make_pp_hook(),
                status_hook=self._post_step,
                cancel_event=self._cancel_event,
            )
            self._sync_title()

            if self._cancel_event.is_set():
                self._post_status(DownloadStatus.CANCELLED)
                return

            # ── Phase 2: Roku conversion (optional) ───────────────────────
            # Audio-only downloads have no video to make Roku-compatible;
            # converting would only re-encode the audio lossily.
            if job.roku_convert and self._converter and job.quality != AUDIO_ONLY:
                # The network part is over: hand the download slot to the
                # next queued job rather than holding it through a transcode.
                if self._download_done_cb:
                    self._download_done_cb()
                self._run_conversion(list(self._files.values()))
            else:
                self._post_status(DownloadStatus.COMPLETE, title=job.title)

        except UserCancelled:
            logger.info("Download cancelled: %s", job.url)
            self._post_status(DownloadStatus.CANCELLED)

        except yt_dlp.utils.DownloadError as exc:
            msg = str(exc)
            logger.error("Download error for %s: %s", job.url, msg)
            self._post_error(msg + self._tip_for(msg))

        except Exception as exc:
            logger.exception("Unexpected error during download of %s", job.url)
            self._post_error(str(exc))

    def _tip_for(self, msg: str) -> str:
        """What the user can do about this error, or "" if nothing obvious."""
        # The fallback resolver found no stream on a site yt-dlp can't read.
        if "Unsupported URL" in msg or "primarily used for piracy" in msg \
                or "will not be supported" in msg:
            direct = (
                "play the video in your browser, copy the .m3u8 / .mp4 link "
                "from DevTools → Network, and paste it here with the page "
                "address in the Referer box"
            )
            if self._engine.browser_visible:
                return f"\n\nTip: {direct}."
            return (
                "\n\nTip: turn on \"Show browser when finding streams\" in "
                f"Settings and try again. If that fails too, {direct}."
            )

        # Browser cookies that can't be read (recent Chrome / Edge on Windows).
        if "decrypt" in msg.lower() or "cookie database" in msg.lower():
            return (
                "\n\nTip: this browser's cookies can't be read. Sign in with "
                "Firefox and pick Firefox under 'Browser cookies' in Settings."
            )

        # Login-gated video and no cookie source configured.
        if ("Sign in to confirm" in msg or "--cookies" in msg) \
                and not self._engine.has_cookie_source:
            return (
                "\n\nTip: set 'Browser cookies' in Settings to use your login "
                "from that browser."
            )
        return ""

    # ------------------------------------------------------------------
    # Roku conversion
    # ------------------------------------------------------------------

    def _run_conversion(self, files: list[str]) -> None:
        job = self.job

        if not files:
            msg = "Conversion failed: could not determine downloaded file path."
            logger.error("[%s] %s", job.job_id[:8], msg)
            self._post_error(msg)
            return

        self._post_status(DownloadStatus.CONVERTING)

        def progress_cb(pct: float, eta: str) -> None:
            self._post({
                "type":   "progress",
                "job_id": job.job_id,
                "pct":    pct,
                "speed":  "",
                "eta":    eta,
            })

        try:
            for index, input_path in enumerate(files, start=1):
                if len(files) > 1:
                    self._post_step(f"Converting file {index} of {len(files)}")

                subtitle_path = None
                if job.download_subtitles:
                    subtitle_path = self._find_subtitle_path(input_path)
                    if subtitle_path:
                        logger.info("[%s] Subtitle: %s", job.job_id[:8], subtitle_path)
                    else:
                        logger.warning(
                            "[%s] Subtitles requested but none were saved for %s.",
                            job.job_id[:8], Path(input_path).name,
                        )

                out_path = self._converter.convert(  # type: ignore[union-attr]
                    job=job,
                    input_path=input_path,
                    subtitle_path=subtitle_path,
                    progress_cb=progress_cb,
                    cancel_event=self._cancel_event,
                )
                self._post({"type": "filename", "job_id": job.job_id, "filename": out_path})

            self._post_status(DownloadStatus.COMPLETE, title=job.title)

        except ConversionCancelledError:
            self._post_status(DownloadStatus.CANCELLED)

        except ConversionError as exc:
            logger.error("[%s] Conversion error: %s", job.job_id[:8], exc)
            self._post_error(str(exc))

    # ------------------------------------------------------------------
    # Subtitle file detection
    # ------------------------------------------------------------------

    @staticmethod
    def _find_subtitle_path(video_path: str) -> Optional[str]:
        """The subtitle sidecar yt-dlp wrote for `video_path`, if any.

        yt-dlp names sidecars "<video stem>.<lang>.<ext>". Only files carrying
        this video's exact stem are considered — never "the newest .srt in the
        folder", which could belong to a different video.
        """
        video = Path(video_path)
        folder = video.parent
        if not folder.is_dir():
            return None

        prefix = video.stem + "."
        ranked: list[tuple[int, int, Path]] = []
        for candidate in folder.iterdir():
            ext = candidate.suffix.lower()
            if ext not in _SUB_EXTS or not candidate.name.startswith(prefix):
                continue
            # What sits between the stem and the extension: "" or a language
            # tag. A dot in it means this is some longer-named video's file.
            lang = candidate.name[len(prefix):-len(ext)].rstrip(".")
            if "." in lang or not candidate.is_file():
                continue
            lang_rank = _SUB_LANGS.index(lang) if lang in _SUB_LANGS else len(_SUB_LANGS)
            ranked.append((lang_rank, _SUB_EXTS.index(ext), candidate))

        if not ranked:
            return None
        ranked.sort(key=lambda item: item[:2])
        return str(ranked[0][2])

    # ------------------------------------------------------------------
    # yt-dlp progress hook
    # ------------------------------------------------------------------

    def _make_progress_hook(self):
        job = self.job
        cancel = self._cancel_event

        def hook(d: dict) -> None:
            if cancel.is_set():
                raise UserCancelled()

            if d["status"] == "downloading":
                # A split video+audio download reports "finished" after the
                # video part and then starts downloading the audio part.
                if job.status != DownloadStatus.DOWNLOADING:
                    self._post_status(DownloadStatus.DOWNLOADING)
                self._sync_title()   # the engine learns it as the download starts

                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                downloaded = d.get("downloaded_bytes", 0)
                pct = (downloaded / total * 100.0) if total > 0 else 0.0

                speed_raw = d.get("speed") or 0.0
                eta_raw   = d.get("eta") or 0

                self._post({
                    "type":   "progress",
                    "job_id": job.job_id,
                    "pct":    pct,
                    "speed":  format_speed(speed_raw),
                    "eta":    format_eta(eta_raw),
                })

            elif d["status"] == "finished":
                # yt-dlp download phase done; ffmpeg mux may follow
                self._post_status(DownloadStatus.PROCESSING)

        return hook

    # ------------------------------------------------------------------
    # yt-dlp postprocessor hook
    # ------------------------------------------------------------------

    def _make_pp_hook(self):
        job = self.job

        def hook(d: dict) -> None:
            if d["status"] == "finished":
                info = d.get("info_dict") or {}
                filepath = info.get("filepath", "")
                if filepath:
                    # Each postprocessor reports the file as it stands; the
                    # last report per video is the final path. Do NOT post
                    # COMPLETE here — _run_job() does, after any conversion.
                    self._files[str(info.get("id") or filepath)] = filepath
                    self._post({
                        "type":     "filename",
                        "job_id":   job.job_id,
                        "filename": filepath,
                    })

        return hook

    # ------------------------------------------------------------------
    # Messages to the GUI
    # ------------------------------------------------------------------

    def _post(self, msg: dict) -> None:
        self._update_queue.put_nowait(msg)

    def _post_status(self, status: DownloadStatus, title: str = "") -> None:
        self.job.status = status
        msg = {"type": "status", "job_id": self.job.job_id, "status": status}
        if title:
            msg["title"] = title
        self._post(msg)

    def _post_step(self, text: str) -> None:
        """A transient "what is happening now" line; never the job's title."""
        self._post({"type": "step", "job_id": self.job.job_id, "text": text})
        self._sync_title()

    def _post_error(self, message: str) -> None:
        self.job.error_message = message
        self._post({"type": "error", "job_id": self.job.job_id, "message": message})
        self._post_status(DownloadStatus.ERROR)

    def _sync_title(self) -> None:
        """Send the job's title to the GUI if the engine has learned it."""
        title = self.job.title
        if title and title != self._posted_title:
            self._posted_title = title
            self._post({"type": "title", "job_id": self.job.job_id, "title": title})
