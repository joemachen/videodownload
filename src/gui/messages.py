"""Plain-language wording for errors and progress steps."""

import re

# First match wins; matched case-insensitively against yt-dlp's message.
_ERRORS = (
    (r"getaddrinfo|name resolution|resolve host|network is unreachable|connection refused|timed out",
     "Couldn't reach the site. Check your internet connection and try again."),
    (r"no space left|not enough space|errno 28", "Your disk is full. Free some space and try again."),
    (r"permission denied|errno 13|access is denied",
     "Couldn't save to that folder. Choose a different download folder."),
    (r"private video", "This video is private."),
    (r"members-only|join this channel", "This video is for channel members only."),
    (r"not a bot", "The site is checking that you're not a robot. Wait a few minutes and try again."),
    (r"sign in to confirm|login required|log in|--cookies",
     "The site wants you to be signed in to see this video."),
    (r"not available in your country|geo.?restrict", "This video isn't available in your country."),
    (r"drm", "This video is copy-protected (DRM) and can't be downloaded."),
    (r"video unavailable|has been removed|http error 404|http error 410",
     "This video doesn't exist or was removed."),
    (r"unsupported url|primarily used for piracy|will not be supported",
     "Couldn't find a video on that page."),
    (r"http error 429|too many requests", "The site is asking us to slow down. Wait a while and try again."),
    (r"http error 403|forbidden",
     "The site refused the download. Try again, and check for a newer version of this app."),
    (r"ffmpeg exited|conversion failed", "The video downloaded, but converting it failed."),
)


def explain_error(message: str) -> tuple[str, str]:
    """(headline in plain words, supporting detail) for a failed download."""
    text = re.sub(r"^ERROR:\s*", "", message.strip())
    body, _, tip = text.partition("\n\nTip: ")
    tip = f"Tip: {tip}" if tip else ""
    for pattern, headline in _ERRORS:
        if re.search(pattern, body, re.I):
            return headline, tip
    first_line = body.splitlines()[0] if body else ""
    if len(first_line) > 300:
        first_line = first_line[:299] + "…"
    return "The download didn't work.", "\n".join(p for p in (first_line, tip) if p)


def clean_step(text: str) -> str:
    """Drop the leading emoji: screen readers read them aloud by name."""
    return re.sub(r"^[^\w'\"(]+", "", text)
