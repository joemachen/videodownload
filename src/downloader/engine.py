import logging
import re
from pathlib import Path
from typing import Optional
from urllib.parse import unquote, urlparse

import yt_dlp  # type: ignore
from curl_cffi import requests as _curl  # type: ignore
from yt_dlp.networking.impersonate import ImpersonateTarget  # type: ignore
from yt_dlp.utils import ExtractorError, UnsupportedError, sanitize_filename  # type: ignore

from src.config.defaults import AUDIO_ONLY, FORMAT_MAP
from src.downloader import resolvers
from src.downloader.models import DownloadJob
from src.paths import bundled_node

logger = logging.getLogger(__name__)

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def _retry_backoff(n: int) -> float:
    """Seconds to sleep before retry attempt n (0-based): 1, 2, 3 … capped at 10."""
    return float(min(n + 1, 10))


def _is_unsupported(exc: Exception) -> bool:
    """True if `exc` means "yt-dlp has no extractor for this URL".

    extract_info() funnels ExtractorErrors through report_error(), which
    re-raises them as DownloadError while keeping the original exception in
    `.exc_info` — so unwrap that rather than matching on the message text.
    """
    if isinstance(exc, UnsupportedError):
        return True

    exc_info = getattr(exc, "exc_info", None)
    if exc_info and isinstance(exc_info[1], UnsupportedError):
        return True

    # Last resort, in case a future yt-dlp stops preserving exc_info.
    return "Unsupported URL" in str(exc)


def _policy_block_ie_names() -> frozenset[str]:
    """IE_NAMEs of yt-dlp's stub extractors that refuse a site on project policy.

    KnownDRMIE is deliberately left out: a site that is DRM-only has no stream
    the resolvers could recover, so falling through would only burn a browser
    run and then fail anyway.
    """
    try:
        from yt_dlp.extractor.unsupported import (  # type: ignore
            KnownLiabilityIE,
            KnownPiracyIE,
        )

        return frozenset({KnownPiracyIE.IE_NAME, KnownLiabilityIE.IE_NAME})
    except Exception:  # future yt-dlp may move or rename these
        return frozenset({"Piracy", "Liability"})


_POLICY_BLOCK_IES = _policy_block_ie_names()
_POLICY_BLOCK_PHRASES = ("primarily used for piracy", "will not be supported")


def _is_policy_blocked(exc: Exception) -> bool:
    """True if yt-dlp refused the URL on project policy rather than inability.

    yt-dlp ships stub extractors (KnownPiracyIE, KnownLiabilityIE) that claim
    URLs for sites the maintainers have delisted and raise a plain, "expected"
    ExtractorError — not UnsupportedError — so neither the generic extractor
    nor our _is_unsupported() fallback ever sees them. The site itself is
    usually still scrapable, so treat these exactly like "no extractor" and
    hand the URL to the resolvers.
    """
    inner: BaseException = exc
    exc_info = getattr(exc, "exc_info", None)
    if exc_info and exc_info[1] is not None:
        inner = exc_info[1]

    if isinstance(inner, ExtractorError) and getattr(inner, "ie", None) in _POLICY_BLOCK_IES:
        return True

    # Last resort, in case a future yt-dlp stops tagging the extractor name.
    msg = str(exc)
    return any(phrase in msg for phrase in _POLICY_BLOCK_PHRASES)


# Title capped at 150 bytes so a long title plus the folder stays inside
# Windows' 260-character path limit (and leaves room for ".en.srt" etc.).
_MAX_TITLE_BYTES = 150
_OUTTMPL = f"%(title).{_MAX_TITLE_BYTES}B.%(ext)s"


def _literal_stem(title: str) -> str:
    """`title` made safe to splice into an outtmpl as fixed text."""
    stem = title.replace("%", "").strip()
    encoded = stem.encode("utf-8")[:_MAX_TITLE_BYTES]
    return encoded.decode("utf-8", errors="ignore").strip() or "video"


_DIRECT_MEDIA_EXTS = (".m3u8", ".mpd", ".mp4", ".webm", ".mkv", ".mov", ".m4v")

# Playlist/segment names that say nothing about the content; a direct link
# ending in one of these gets its filename from the Referer instead.
_GENERIC_STEMS = {"master", "index", "playlist", "manifest", "video", "stream", "hls", "media"}


def _is_direct_media_url(url: str) -> bool:
    """True if `url` points straight at a stream or media file.

    These URLs (typically copied from the browser's DevTools Network tab)
    carry no page to scrape, so the generic extractor's info fetch is skipped
    and the download goes straight to yt-dlp's HLS/HTTP downloaders.
    """
    path = urlparse(url).path.lower()
    return path.endswith(_DIRECT_MEDIA_EXTS)


def _is_hls_playlist(url: str, referer: str) -> bool:
    """True if fetching `url` returns an HLS playlist, whatever its extension.

    Some hosts disguise their playlists and segments as .txt / .css / .woff
    files so they don't show up under an "m3u8" filter in DevTools. The
    extension says nothing, so look at the first bytes instead. Only called
    when the user supplied a Referer, i.e. explicitly flagged a direct link.
    """
    try:
        resp = _curl.get(
            url, impersonate="chrome", timeout=15,
            headers={"Referer": referer}, stream=True,
        )
        try:
            head = b""
            for chunk in resp.iter_content():
                head += chunk
                if len(head) >= 64:
                    break
        finally:
            resp.close()
    except Exception as exc:
        logger.debug("HLS probe failed for %s: %s", url.split("?")[0], exc)
        return False
    return head.lstrip().startswith(b"#EXTM3U")


def _direct_media_title(url: str, referer: str, job_id: str) -> str:
    """A filename stem for a direct media link.

    Prefers the file's own name; when that is a generic playlist name like
    "master", falls back to the last path segment of the Referer (usually the
    host's file code), and finally to the job id.
    """
    stem = unquote(Path(urlparse(url).path).stem)
    if stem and stem.lower() not in _GENERIC_STEMS:
        return sanitize_filename(stem.replace("%", ""), restricted=False)

    if referer:
        segments = [seg for seg in urlparse(referer).path.split("/") if seg]
        if segments:
            return sanitize_filename(unquote(segments[-1]).replace("%", ""), restricted=False)

    return f"video-{job_id[:8]}"


class _YtdlpLogger:
    """Routes yt-dlp's internal messages through Python logging → app.log.

    Also strips ANSI color escape codes that yt-dlp emits for terminals.
    """

    _log = logging.getLogger("yt-dlp")

    def debug(self, msg: str) -> None:
        self._log.debug(_strip_ansi(msg))

    def warning(self, msg: str) -> None:
        self._log.warning(_strip_ansi(msg))

    def error(self, msg: str) -> None:
        self._log.error(_strip_ansi(msg))


class DownloadEngine:
    """Wraps yt-dlp. Stateless — receives a DownloadJob and callbacks, runs download."""

    def __init__(
        self,
        ffmpeg_path: Optional[str] = None,
        cookies_from_browser: str = "none",
        cookie_file: str = "",
        browser_visible: bool = False,
        roku_max_fps: float = 30,
    ) -> None:
        self._roku_max_fps = roku_max_fps
        self._ffmpeg_path = ffmpeg_path
        self._cookies_from_browser = (cookies_from_browser or "none").lower()
        self._cookie_file = cookie_file or ""
        self._browser_visible = bool(browser_visible)

    def set_browser_visible(self, visible: bool) -> None:
        """Show the sniffing browser window on the fallback path; next download."""
        self._browser_visible = bool(visible)
        logger.info("Browser resolver window: %s", "visible" if self._browser_visible else "hidden")

    def set_cookies_from_browser(self, browser: str) -> None:
        """Update the browser cookie source; takes effect on the next download."""
        self._cookies_from_browser = (browser or "none").lower()
        logger.info("Browser cookies source set to: %s", self._cookies_from_browser)

    @property
    def browser_visible(self) -> bool:
        return self._browser_visible

    @property
    def has_cookie_source(self) -> bool:
        return bool(self._cookie_file) or self._cookies_from_browser != "none"

    def build_ydl_opts(
        self,
        job: DownloadJob,
        progress_hook,
        postprocessor_hook,
    ) -> dict:
        fmt = FORMAT_MAP.get(job.quality, FORMAT_MAP["Best"])
        opts: dict = {
            "format": fmt,
            # The folder goes in "paths", not into the template string: a "%"
            # in a folder name would otherwise be read as a template field.
            "paths": {"home": job.output_folder},
            "outtmpl": _OUTTMPL,
            "quiet": True,
            # Progress reaches the GUI through progress_hooks. Without this,
            # yt-dlp also formats a progress line per tick for the logger,
            # which made up over 99% of app.log.
            "noprogress": True,
            "no_warnings": False,
            "logger": _YtdlpLogger(),
            "progress_hooks": [progress_hook],
            "postprocessor_hooks": [postprocessor_hook],
            "merge_output_format": "mp4",
            "writethumbnail": False,
            # A video link that also names a playlist ("watch?v=…&list=…")
            # downloads just that video, not the whole list.
            "noplaylist": True,
            "writesubtitles": False,
            # Network resilience. When yt-dlp is driven through its Python API
            # these all default to 0 (the CLI defaults them to 10), so a single
            # dropped connection — e.g. a CDN closing a stale keep-alive socket,
            # seen as "curl: (56) Connection closed abruptly" — failed the
            # fragment outright. Worse, skip_unavailable_fragments defaults to
            # True, so the fragment was silently dropped and the finished file
            # had holes in it. Retry with a short backoff instead, and abort
            # loudly if a fragment still can't be fetched.
            "retries": 10,
            "fragment_retries": 10,
            "retry_sleep_functions": {"http": _retry_backoff, "fragment": _retry_backoff},
            "skip_unavailable_fragments": False,
            # Cloudflare / anti-bot bypass via curl_cffi browser impersonation.
            # ImpersonateTarget() with no args = "use any available target".
            "impersonate": ImpersonateTarget(),
            "extractor_args": {
                "generic": {"impersonate": [""]},
                # Age-gated videos (with cookies) only get 360p from yt-dlp's
                # default clients (web_creator needs a PO token). web_safari's
                # HLS streams need no token and reach 1080p. "default" keeps
                # the normal client set, so regular videos are unaffected.
                "youtube": {"player_client": ["default", "web_safari"]},
            },
            # YouTube extraction needs a JS runtime (via yt-dlp-ejs). yt-dlp only
            # enables deno by default; also allow node so an existing Node.js
            # install on PATH is used. Runtimes that aren't found are skipped.
            # The Node.js inside Playwright means none has to be installed.
            "js_runtimes": {"deno": {}, "node": {"path": bundled_node()}},
        }
        if self._ffmpeg_path:
            opts["ffmpeg_location"] = self._ffmpeg_path

        # Never fetch more than 1080p: prefer the largest resolution up to
        # 1080p among the formats the quality selector allows. (A preference,
        # not a filter — a video that somehow only exists above 1080p still
        # downloads, and Roku mode then scales it down.)
        #
        # Within that resolution, prefer H.264 and AAC: every player on every
        # system opens them, which is not true of VP9 or AV1. Roku mode also
        # keeps the frame rate within its limit, so most files need no
        # transcode afterwards. Nothing is excluded: a video that only exists
        # as VP9/AV1 is still downloaded.
        if job.quality != AUDIO_ONLY:
            opts["format_sort"] = ["res:1080"]
            if job.roku_convert:
                opts["format_sort"].append(f"fps:{self._roku_max_fps:g}")
            opts["format_sort"] += ["vcodec:h264", "acodec:aac"]

        # Referer only — see resolvers.py for why no User-Agent is set here.
        if job.referer:
            opts["http_headers"] = {"Referer": job.referer}

        # Browser cookies → lets yt-dlp reuse the user's YouTube login for
        # age-restricted / members-only videos. An explicit cookies.txt export
        # wins over the live browser jar. Firefox is read from a temp copy of
        # its cookie DB, so it works while the browser is open.
        if self._cookie_file:
            opts["cookiefile"] = self._cookie_file
        elif self._cookies_from_browser != "none":
            opts["cookiesfrombrowser"] = (self._cookies_from_browser,)

        # Subtitle download — yt-dlp writes <title>.<lang>.srt alongside the video.
        # We handle embedding ourselves (in RokuConverter) to avoid yt-dlp's own
        # subtitle postprocessor interfering with our conversion step.
        if job.download_subtitles:
            opts.update({
                "writesubtitles":    True,
                "writeautomaticsub": True,   # fallback to auto-captions if no manual subs
                "subtitleslangs":    ["en", "en-US", "en-orig", "en-GB"],
                "subtitlesformat":   "srt/vtt/best",
                "embedsubtitles":    False,  # we embed in RokuConverter if converting
            })

        return opts

    def download(
        self,
        job: DownloadJob,
        progress_hook,
        postprocessor_hook,
        status_hook=None,
        cancel_event=None,
    ) -> None:
        """Download job.url.

        status_hook(text) is called at each phase so the GUI can show
        verbose step-by-step feedback during the info-fetch stage.
        cancel_event, if given, lets the slow browser-resolver step be
        aborted; yt-dlp's own download is cancelled via the progress hook.
        """

        def step(text: str) -> None:
            logger.debug("Fetch step [%s]: %s", job.job_id[:8], text)
            if status_hook:
                status_hook(text)

        opts = self.build_ydl_opts(job, progress_hook, postprocessor_hook)
        logger.info("Starting download: %s [%s]", job.url, job.quality)

        # A direct stream link has no page to scrape: skip straight to the
        # download with the Referer the user supplied.
        if _is_direct_media_url(job.url) or (
            job.referer and _is_hls_playlist(job.url, job.referer)
        ):
            resolved = self._direct_media(job, step)
        else:
            # ── Normal path: one yt-dlp run extracts and downloads ────────
            # (Extracting first just to learn the title, then downloading,
            # made every site do its metadata round-trips twice.) The title
            # arrives with the first progress callback instead.
            def titled_progress_hook(d: dict) -> None:
                title = (d.get("info_dict") or {}).get("title")
                if title:
                    job.title = title
                progress_hook(d)

            opts["progress_hooks"] = [titled_progress_hook]
            step("🔍  Fetching page info...")
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    ydl.extract_info(job.url, download=True)
                return
            except Exception as exc:
                # No extractor for this site — or yt-dlp has one that only
                # exists to refuse the site on project policy: try to recover
                # the stream URL ourselves. Any other failure (404, login
                # wall, network) is final; retrying would only repeat it.
                policy_blocked = _is_policy_blocked(exc)
                if not (policy_blocked or _is_unsupported(exc)):
                    raise
                resolved = self._resolve_unsupported(
                    job, step, cancel_event, policy_blocked=policy_blocked
                )
                if resolved is None:
                    raise

        # ── Direct / resolver path: download the media URL itself ─────────
        opts = self._build_resolved_opts(
            job, resolved, progress_hook, postprocessor_hook
        )
        step("⬇️  Starting download...")
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([resolved.url])

    # ------------------------------------------------------------------
    # Unsupported-site fallback
    # ------------------------------------------------------------------

    def _direct_media(self, job: DownloadJob, step) -> "resolvers.ResolvedMedia":
        """Wrap a pasted stream/media URL as if a resolver had recovered it.

        The Referer is the page the user copied the link from; without one,
        the stream's own origin is sent, which satisfies some CDNs.
        """
        parsed = urlparse(job.url)
        referer = job.referer or f"{parsed.scheme}://{parsed.netloc}/"
        title = _direct_media_title(job.url, job.referer, job.job_id)
        job.title = title
        step(f"🔗  Direct stream link — downloading as '{title}'")
        logger.info("Direct media URL %s (referer %s)", job.url.split("?")[0], referer)
        return resolvers.ResolvedMedia(
            url=job.url, title=title, http_headers={"Referer": referer}
        )

    def _resolve_unsupported(
        self, job: DownloadJob, step, cancel_event=None, *, policy_blocked: bool = False
    ) -> Optional["resolvers.ResolvedMedia"]:
        """Ask the resolvers for a direct media URL. None if unrecoverable."""
        if policy_blocked:
            logger.info("yt-dlp refuses %s on project policy; using resolvers", job.url)
            step("🧩  yt-dlp declines this site by policy — trying direct resolver...")
        else:
            step("🧩  No extractor for this site — trying direct resolver...")
        resolved = resolvers.resolve(
            job.url,
            browser_visible=self._browser_visible,
            cancel_event=cancel_event,
            on_step=step,
        )

        if resolved is None:
            logger.warning("Resolver found no stream for %s", job.url)
            return None

        if resolved.title:
            job.title = resolved.title
        step(f"✅  Recovered stream: {job.title[:55]}")
        return resolved

    def _build_resolved_opts(
        self,
        job: DownloadJob,
        resolved: "resolvers.ResolvedMedia",
        progress_hook,
        postprocessor_hook,
    ) -> dict:
        """ydl_opts for downloading a resolver-recovered media URL.

        Differs from the normal path in two ways: the output name comes from the
        scraped page title (the URL itself would name every file "master"), and
        the format selector gains a plain "best" fallback because these hosts
        typically publish a single muxed HLS variant that selectors like
        "bestvideo+bestaudio" cannot match.
        """
        opts = self.build_ydl_opts(job, progress_hook, postprocessor_hook)
        opts["http_headers"] = {
            **opts.get("http_headers", {}),
            **resolved.http_headers,
        }

        title = resolved.title or Path(urlparse(resolved.url).path).stem or "video"
        opts["outtmpl"] = f"{_literal_stem(title)}.%(ext)s"

        fmt = opts.get("format", "")
        if fmt and not fmt.endswith("/best"):
            opts["format"] = f"{fmt}/best"

        return opts
