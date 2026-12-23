import logging
import shutil
from pathlib import Path
from typing import Optional

from src.paths import bundled_tool

logger = logging.getLogger(__name__)


def detect_ffmpeg(configured_path: str = "") -> Optional[str]:
    """Locate an ffmpeg binary using a 5-level cascade.

    Level 1: User-configured absolute path (from config["ffmpeg_path"]).
    Level 1b: The copy shipped with the installed app.
    Level 2: System PATH via shutil.which().
    Level 3: imageio-ffmpeg bundled binary (installed via pip).
    Level 4: Return None — app still starts, muxing unavailable.

    Returns the absolute path to ffmpeg, or None if not found.
    """
    # Level 1 — user override
    if configured_path:
        p = Path(configured_path)
        if p.is_file():
            logger.info("ffmpeg: using user-configured path: %s", p)
            return str(p)
        else:
            logger.warning(
                "ffmpeg: configured path does not exist: %s — falling back.", p
            )

    # Level 1b — shipped with the installed app
    shipped = bundled_tool("ffmpeg")
    if shipped:
        logger.info("ffmpeg: using the copy shipped with the app")
        return shipped

    # Level 2 — system PATH
    found = shutil.which("ffmpeg")
    if found:
        logger.info("ffmpeg: found in system PATH: %s", found)
        return found

    # Level 3 — imageio-ffmpeg bundled binary
    try:
        import imageio_ffmpeg  # type: ignore
        bundled = imageio_ffmpeg.get_ffmpeg_exe()
        if bundled and Path(bundled).is_file():
            logger.warning(
                "ffmpeg: using bundled imageio-ffmpeg binary: %s", bundled
            )
            return bundled
    except Exception as exc:
        logger.debug("imageio-ffmpeg not available: %s", exc)

    # Level 4 — not found
    logger.error(
        "ffmpeg not found. Audio+video merging will not work. "
        "Install ffmpeg (https://ffmpeg.org) or set ffmpeg_path in config.json."
    )
    return None
