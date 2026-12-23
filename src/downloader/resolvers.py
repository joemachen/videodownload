"""Fallback media resolvers for sites yt-dlp has no extractor for.

Two tiers, tried in order by `resolve()`:

1. Packed JWPlayer. A family of video file hosts all build their page the same way:
   a JWPlayer `setup()` call carrying the HLS master playlist, hidden inside a
   Dean-Edwards-packed `eval(function(p,a,c,k,e,d){...})` script block. yt-dlp's
   generic extractor does not unpack that, so it gives up with "Unsupported URL"
   even though the stream is plainly recoverable. Cheap: one HTTP fetch.

2. Browser sniffing. Hosts whose player is obfuscated or encrypted
   still have to hand the browser a plain HLS playlist to
   play anything — they just disguise it as `master.txt` or `.css`. So we do
   what a person would do with DevTools: drive a real Chromium through
   Playwright, press play, and capture the first response whose body starts
   with `#EXTM3U`, along with the Referer the browser actually sent. Slow
   (10–45 s) and heavier, so it only runs when tier 1 found nothing.

Both return None whenever they cannot find a stream — the caller is expected to
surface yt-dlp's original error in that case, never a resolver-specific one.
The one exception is user cancellation, raised as UserCancelled so the worker
classifies it like any other cancel.

This is scraping, not an API: it will break when these sites change their player
bootstrap. Failure is soft by design.
"""

import logging
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional
from urllib.parse import urlparse

from curl_cffi import requests  # type: ignore
from yt_dlp.utils import decode_packed_codes, sanitize_filename  # type: ignore

from src.downloader.errors import UserCancelled

logger = logging.getLogger(__name__)

_TIMEOUT = 30

# eval(function(p,a,c,k,e,d){...}('...',N,N,'...'.split('|'),0,{}))
_PACKED_RE = re.compile(r"eval\(function\(p,a,c,k,e,[dr]\).*?\)\)\)", re.S)

# jwplayer(...).setup({sources:[{file:"https://.../master.m3u8?t=..."}]})
_SOURCES_RE = re.compile(
    r"""sources\s*:\s*\[\s*\{[^}]*?\bfile\s*:\s*["']([^"']+)["']""", re.S
)

# Last-resort scan of the unpacked script for a playable URL.
_MEDIA_URL_RE = re.compile(r"""https?://[^\s"'\\]+?\.(?:m3u8|mp4)(?:\?[^\s"'\\]*)?""")

_TITLE_RES = (
    re.compile(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)', re.I),
    re.compile(r"<title>(.*?)</title>", re.I | re.S),
    re.compile(r"<h1[^>]*>(.*?)</h1>", re.I | re.S),
)


@dataclass
class ResolvedMedia:
    """A direct media URL recovered from a page yt-dlp could not parse."""

    url: str
    title: str = ""
    http_headers: dict[str, str] = field(default_factory=dict)


# ──────────────────────────────────────────────────────────────────────
# Public entry point
# ──────────────────────────────────────────────────────────────────────


def resolve(
    page_url: str,
    *,
    browser_visible: bool = False,
    cancel_event: Optional[threading.Event] = None,
    on_step: Optional[Callable[[str], None]] = None,
) -> Optional[ResolvedMedia]:
    """Best-effort recovery of a direct media URL from `page_url`.

    Tries the packed-JWPlayer scrape first, then the browser sniffer. Returns
    None if neither finds a stream. Never raises on its own failures — a
    resolver crash must not mask the real error — except for a user cancel,
    which propagates as UserCancelled.
    """
    try:
        media = _resolve_packed_jwplayer(page_url)
    except Exception:
        logger.exception("Packed-JWPlayer resolver crashed on %s", page_url)
        media = None
    if media:
        return media

    try:
        return _resolve_via_browser(
            page_url, visible=browser_visible, cancel_event=cancel_event, on_step=on_step
        )
    except UserCancelled:
        raise
    except Exception as exc:
        if type(exc).__name__ == "TargetClosedError":
            # The visible browser window was closed before a stream turned up.
            logger.warning(
                "Browser window was closed before a stream was found on %s", page_url
            )
        else:
            logger.exception("Browser resolver crashed on %s", page_url)
        return None


# ──────────────────────────────────────────────────────────────────────
# Packed-JWPlayer resolver
# ──────────────────────────────────────────────────────────────────────


def _resolve_packed_jwplayer(page_url: str) -> Optional[ResolvedMedia]:
    html = _fetch(page_url)
    if not html:
        return None

    media_url = _extract_media_url(html)
    if not media_url.lower().startswith(("http://", "https://")):
        logger.info("No packed JWPlayer stream found on %s", page_url)
        return None

    # Referer only, deliberately. These CDNs fingerprint TLS and reject any
    # request whose User-Agent disagrees with the handshake, so we must NOT set
    # one — the caller fetches through curl_cffi impersonation, which supplies a
    # UA already matching its own fingerprint. Adding a UA here yields 403.
    parsed = urlparse(page_url)
    headers = {"Referer": f"{parsed.scheme}://{parsed.netloc}/"}

    title = _extract_title(html, parsed.netloc)
    logger.info("Resolved %s → %s", page_url, media_url.split("?")[0])
    return ResolvedMedia(url=media_url, title=title, http_headers=headers)


def _fetch(page_url: str) -> str:
    """GET the page with browser impersonation; "" on any failure."""
    try:
        resp = requests.get(
            page_url,
            impersonate="chrome",
            timeout=_TIMEOUT,
            headers={"Referer": page_url},
        )
    except Exception as exc:
        logger.warning("Resolver could not fetch %s: %s", page_url, exc)
        return ""

    if resp.status_code != 200:
        logger.warning("Resolver got HTTP %s for %s", resp.status_code, page_url)
        return ""
    return resp.text


def _extract_media_url(html: str) -> str:
    """Unpack every packed block and return the first stream URL found."""
    for packed in _PACKED_RE.findall(html):
        try:
            unpacked = decode_packed_codes(packed)
        except Exception:
            continue

        match = _SOURCES_RE.search(unpacked)
        if match:
            return match.group(1)

        fallback = _MEDIA_URL_RE.search(unpacked)
        if fallback:
            return fallback.group(0)

    # Some hosts skip the packer entirely and inline the player config.
    match = _SOURCES_RE.search(html)
    return match.group(1) if match else ""


def _extract_title(html: str, netloc: str) -> str:
    """Page title, minus the site's own branding suffix.

    Returned already sanitised for use in a filename; "%" is dropped rather
    than escaped so the result is safe to splice into a yt-dlp outtmpl.
    """
    raw = ""
    for pattern in _TITLE_RES:
        match = pattern.search(html)
        if match:
            raw = re.sub(r"\s+", " ", match.group(1)).strip()
            if raw:
                break
    if not raw:
        return ""

    # "Some Video - Sitename.mp4" → "Some Video"; also "Title · Sitename"
    brand = netloc.removeprefix("www.").split(".")[0]
    raw = re.sub(
        rf"\s*[-–|·]\s*{re.escape(brand)}\b.*$", "", raw, flags=re.I
    ).strip()
    raw = re.sub(r"\.(?:mp4|mkv|avi|m3u8)$", "", raw, flags=re.I).strip()

    return sanitize_filename(raw.replace("%", ""), restricted=False)


# ──────────────────────────────────────────────────────────────────────
# Browser-sniffing resolver
# ──────────────────────────────────────────────────────────────────────

# Only one browser at a time: up to max_concurrent_downloads workers can be in
# the resolver step simultaneously, and each Chromium is a few hundred MB.
_BROWSER_LOCK = threading.Lock()

_BROWSER_BUDGET = 45.0   # seconds from navigation until we give up
_BROWSER_POLL = 0.25     # seconds between checks of captured responses
_CLICK_AFTER = 4.0       # seconds of no playlist before we try pressing play
_MASTER_GRACE = 3.0      # after a media playlist, wait this long for a master
_MAX_BODY = 2 * 1024 * 1024
_NAV_TIMEOUT_MS = 30_000

# Progressive (single-file mp4/webm) players. After the first direct video
# response, keep watching this long so an HLS playlist can still win and so a
# pre-roll ad clip is not mistaken for the feature; then take the largest file.
_PROGRESSIVE_GRACE = 6.0
_MIN_PROGRESSIVE_BYTES = 1024 * 1024   # anything smaller is an ad/preview, keep looking

# Explicit allowlist, not "video/*": HLS/DASH segments arrive as video/MP2T,
# video/iso.segment or video/mp4 (.m4s) and must not be taken for a file.
_PROGRESSIVE_CONTENT_TYPES = frozenset({
    "video/mp4", "video/webm", "video/x-matroska", "video/quicktime",
    "video/x-m4v", "application/mp4",
})
_PROGRESSIVE_EXTS = (".mp4", ".webm", ".mkv", ".mov", ".m4v")
_SEGMENT_EXTS = (".ts", ".m4s", ".m4a", ".aac", ".vtt")

# Cloudflare's "Just a moment..." interstitial. A headless browser cannot pass
# it, so there is no point burning the budget; a visible browser hands the
# check to the user and waits this long for them to complete it.
_CHALLENGE_WAIT = 120.0
_CHALLENGE_MARKERS = ("cdn-cgi/challenge-platform", "challenges.cloudflare.com")
_CHALLENGE_TITLES = ("just a moment", "attention required", "security verification")

# Resource types worth inspecting. Segments disguised as fonts/CSS still load
# via XHR/fetch from the player script, so their resource type is "xhr"/"fetch".
_SNIFF_TYPES = {"xhr", "fetch", "other", "media"}

# Content types that are definitely not a playlist; skipped without a body read.
_SKIP_CONTENT_TYPES = ("image/", "video/", "audio/", "font/")

# Installed browsers first (no download needed); None = Playwright's own build.
_BROWSER_CHANNELS = ("chrome", "msedge", None)

_PLAY_SELECTORS = (
    ".jw-icon-display",            # JW Player big play button
    ".jw-display-icon-container",
    ".vjs-big-play-button",        # Video.js
    ".plyr__control--overlaid",    # Plyr
    "button[aria-label*='Play' i]",
    "video",
)

_INSTALL_HINT = (
    "Browser resolver unavailable: %s. Install Google Chrome or Microsoft Edge "
    "to download from sites that need it."
)


def _check_cancel(cancel_event: Optional[threading.Event]) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise UserCancelled()


def _resolve_via_browser(
    page_url: str,
    *,
    visible: bool,
    cancel_event: Optional[threading.Event],
    on_step: Optional[Callable[[str], None]],
) -> Optional[ResolvedMedia]:
    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except ImportError as exc:
        logger.warning(_INSTALL_HINT, exc)
        return None

    if on_step:
        on_step("🌐  Opening page in browser to find the stream...")

    with _BROWSER_LOCK:
        _check_cancel(cancel_event)
        with sync_playwright() as p:
            browser = _launch(p, headless=not visible)
            if browser is None:
                return None
            try:
                return _sniff(browser, page_url, cancel_event, visible=visible, on_step=on_step)
            finally:
                try:
                    browser.close()
                except Exception:
                    pass


def _launch(p, headless: bool):
    """First browser that starts, in `_BROWSER_CHANNELS` order; None if none."""
    args = ["--autoplay-policy=no-user-gesture-required", "--mute-audio"]
    for channel in _BROWSER_CHANNELS:
        label = channel or "bundled chromium"
        kwargs: dict = {"headless": headless, "args": args}
        if channel:
            kwargs["channel"] = channel
        try:
            browser = p.chromium.launch(**kwargs)
        except Exception as exc:
            logger.debug("Could not launch %s: %s", label, str(exc).splitlines()[0])
            continue
        logger.info(
            "Browser resolver using %s (%s)", label, "headless" if headless else "visible"
        )
        return browser

    logger.warning(_INSTALL_HINT, "no Chrome, Edge or bundled Chromium could be launched")
    return None


def _plain_user_agent(browser) -> str:
    """A normal Chrome UA for this build; headless Chromium would say HeadlessChrome."""
    major = (browser.version or "120").split(".")[0]
    system = {
        "win32": "Windows NT 10.0; Win64; x64",
        "darwin": "Macintosh; Intel Mac OS X 10_15_7",
    }.get(sys.platform, "X11; Linux x86_64")
    return (
        f"Mozilla/5.0 ({system}) AppleWebKit/537.36 "
        f"(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
    )


def _sniff(
    browser,
    page_url: str,
    cancel_event: Optional[threading.Event],
    *,
    visible: bool = False,
    on_step: Optional[Callable[[str], None]] = None,
) -> Optional[ResolvedMedia]:
    context = browser.new_context(
        user_agent=_plain_user_agent(browser),
        viewport={"width": 1280, "height": 720},
    )
    page = context.new_page()

    # Ad popunders open new tabs; close anything that is not our page.
    context.on("page", lambda extra: extra.close() if extra is not page else None)
    page.on("dialog", lambda dialog: dialog.dismiss())

    # Playwright tags handlers with an attribute, so a bound builtin like
    # list.append cannot be registered directly; wrap it.
    responses: list = []
    page.on("response", lambda resp: responses.append(resp))

    try:
        page.goto(page_url, wait_until="domcontentloaded", timeout=_NAV_TIMEOUT_MS)
    except Exception as exc:
        logger.warning(
            "Browser resolver could not open %s: %s", page_url, str(exc).splitlines()[0]
        )
        if not page.url.startswith("http"):
            return None

    if _is_challenge_page(page):
        if not visible:
            logger.warning(
                "Browser resolver hit a Cloudflare verification page on %s; a headless "
                "browser cannot pass it. Turn on \"Show browser when finding streams\" "
                "in Settings and complete the check yourself.", page_url,
            )
            if on_step:
                on_step("🛡️  Site requires human verification — enable the visible browser in Settings")
            return None
        if not _await_challenge(page, cancel_event, on_step):
            return None

    start = time.monotonic()
    deadline = start + _BROWSER_BUDGET
    media_hit = None
    media_deadline = 0.0
    # Direct video files seen so far: url -> (total bytes, response). A
    # progressive player fetches the same file in many Range requests, so one
    # URL shows up repeatedly; the dict keeps one entry per file.
    prog_hits: dict[str, tuple[int, object]] = {}
    prog_deadline = 0.0
    clicked = False
    seen = 0

    while time.monotonic() < deadline:
        _check_cancel(cancel_event)

        new = responses[seen:]
        seen = len(responses)
        for resp in new:
            size = _progressive_size(resp)
            if size is not None:
                prev = prog_hits.get(resp.url)
                if prev is None or size > prev[0]:
                    prog_hits[resp.url] = (size, resp)
                if prog_deadline == 0.0:
                    prog_deadline = time.monotonic() + _PROGRESSIVE_GRACE
                continue
            kind = _classify(resp)
            if kind == "master":
                return _make_resolved(resp, page)
            if kind == "media" and media_hit is None:
                media_hit = resp
                media_deadline = time.monotonic() + _MASTER_GRACE

        # HLS always wins over a direct file: a site that serves both is using
        # the mp4 for a preview/ad and the playlist for the feature.
        if media_hit is not None and time.monotonic() >= media_deadline:
            return _make_resolved(media_hit, page)

        if prog_hits and media_hit is None and time.monotonic() >= prog_deadline:
            size, resp = _best_progressive(prog_hits)
            if size == 0 or size >= _MIN_PROGRESSIVE_BYTES:
                return _make_resolved(resp, page, kind="video file")
            # Only small clips so far (pre-roll ad, preview): keep watching.
            prog_deadline = time.monotonic() + _PROGRESSIVE_GRACE

        if not clicked and time.monotonic() - start >= _CLICK_AFTER:
            clicked = True
            _press_play(page)

        page.wait_for_timeout(int(_BROWSER_POLL * 1000))

    if prog_hits:
        # Budget spent and nothing bigger ever came: take what we have rather
        # than fail — a short video is legitimately under the threshold.
        size, resp = _best_progressive(prog_hits)
        logger.info("Browser resolver settling for a %d-byte video file", size)
        return _make_resolved(resp, page, kind="video file")

    logger.info("Browser resolver saw no stream on %s", page_url)
    return None


def _is_challenge_page(page) -> bool:
    """True if the browser is parked on a bot-verification interstitial."""
    try:
        title = (page.title() or "").lower()
        if any(t in title for t in _CHALLENGE_TITLES):
            return True
        html = page.content()
        return any(m in html for m in _CHALLENGE_MARKERS)
    except Exception:
        return False


def _await_challenge(page, cancel_event, on_step) -> bool:
    """Visible browser: wait for the user to clear the verification page.

    The check is theirs to complete — this only watches for the interstitial
    to go away, then returns True so sniffing can start on the real page.
    False on timeout or cancel.
    """
    logger.info("Waiting up to %.0f s for the user to pass site verification", _CHALLENGE_WAIT)
    if on_step:
        on_step("🛡️  Complete the security check in the browser window...")
    try:
        page.bring_to_front()
    except Exception:
        pass
    until = time.monotonic() + _CHALLENGE_WAIT
    while time.monotonic() < until:
        _check_cancel(cancel_event)
        page.wait_for_timeout(500)
        if not _is_challenge_page(page):
            logger.info("Verification cleared; sniffing %s", page.url)
            if on_step:
                on_step("🌐  Verified — watching for the stream...")
            return True
    logger.warning("Site verification was not completed within %.0f s", _CHALLENGE_WAIT)
    return False


def _best_progressive(hits: dict) -> tuple[int, object]:
    """The largest direct video file seen; unknown sizes (0) rank lowest."""
    return max(hits.values(), key=lambda pair: pair[0])


def _progressive_size(resp) -> Optional[int]:
    """Total byte size if `resp` is a direct video file (mp4/webm/…), else None.

    Progressive players fetch the file with Range requests, so most hits are
    206s carrying "Content-Range: bytes 0-1023/123456789"; the number after the
    slash is the whole file's size. Returns 0 for "a video, size unknown".
    The body is never read — it is the video itself.
    """
    try:
        if resp.status not in (200, 206):
            return None
        if resp.request.resource_type not in _SNIFF_TYPES:
            return None
        headers = resp.headers
        ctype = headers.get("content-type", "").lower().split(";")[0].strip()
        path = urlparse(resp.url).path.lower()
        if path.endswith(_SEGMENT_EXTS):
            return None
        is_video = ctype in _PROGRESSIVE_CONTENT_TYPES or (
            ctype in ("application/octet-stream", "binary/octet-stream", "")
            and path.endswith(_PROGRESSIVE_EXTS)
        )
        if not is_video:
            return None
        crange = headers.get("content-range", "")
        total = crange.rsplit("/", 1)[-1].strip() if "/" in crange else headers.get("content-length", "")
        return int(total) if total.isdigit() else 0
    except Exception:
        return None


def _classify(resp) -> Optional[str]:
    """"master" / "media" if `resp` is an HLS playlist, else None."""
    try:
        if resp.status != 200:
            return None
        if resp.request.resource_type not in _SNIFF_TYPES:
            return None
        headers = resp.headers
        length = headers.get("content-length")
        if length and int(length) > _MAX_BODY:
            return None
        ctype = headers.get("content-type", "").lower()
        if ctype.startswith(_SKIP_CONTENT_TYPES) and "mpegurl" not in ctype:
            return None
        body = resp.body()
    except Exception:
        return None

    if not body[:64].lstrip().startswith(b"#EXTM3U"):
        return None
    if b"#EXT-X-STREAM-INF" in body:
        return "master"
    if b"#EXTINF" in body:
        return "media"
    return "master"


def _make_resolved(resp, page, kind: str = "playlist") -> ResolvedMedia:
    url = resp.url
    referer = ""
    try:
        referer = resp.request.all_headers().get("referer", "")
    except Exception:
        referer = resp.request.headers.get("referer", "")
    if not referer:
        parsed = urlparse(page.url)
        referer = f"{parsed.scheme}://{parsed.netloc}/"

    headers = {"Referer": referer}

    # Direct files are often gated on a session cookie the page set; the
    # playlist path rarely is. Hand yt-dlp whatever the browser would send.
    try:
        cookies = page.context.cookies([url])
        if cookies:
            headers["Cookie"] = "; ".join(f"{c['name']}={c['value']}" for c in cookies)
    except Exception:
        pass

    title = ""
    try:
        title = _extract_title(page.content(), urlparse(page.url).netloc)
    except Exception:
        pass

    logger.info(
        "Browser resolver found %s %s (referer %s%s)",
        kind, url.split("?")[0], referer, ", with cookies" if "Cookie" in headers else "",
    )
    return ResolvedMedia(url=url, title=title, http_headers=headers)


def _press_play(page) -> None:
    """Click the first visible play control in any frame, else the player area."""
    for frame in page.frames:
        for selector in _PLAY_SELECTORS:
            try:
                target = frame.locator(selector).first
                if target.count() and target.is_visible():
                    target.click(timeout=2000, force=True)
                    logger.debug("Pressed play via %s in %s", selector, frame.url)
                    return
            except Exception:
                continue

    try:
        best = None
        for frame_el in page.locator("iframe").all():
            box = frame_el.bounding_box()
            if box and (
                best is None or box["width"] * box["height"] > best["width"] * best["height"]
            ):
                best = box
        if best:
            page.mouse.click(best["x"] + best["width"] / 2, best["y"] + best["height"] / 2)
        else:
            size = page.viewport_size or {"width": 1280, "height": 720}
            page.mouse.click(size["width"] / 2, size["height"] / 2)
        logger.debug("Pressed play by clicking the player area")
    except Exception:
        pass
