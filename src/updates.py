"""Asks GitHub whether a newer release exists.

One plain request to GitHub's public API; nothing about the user or their
downloads is sent. It can be turned off in Settings. The app never downloads
or installs anything by itself: it only offers to open the download page.
"""

import json
import logging
import re
import ssl
import threading
import urllib.request

from PySide6.QtCore import QObject, Signal

from src.version import REPO, VERSION

logger = logging.getLogger(__name__)

_API = f"https://api.github.com/repos/{REPO}/releases/latest"


def parse_version(text: str) -> tuple[int, ...]:
    """"v2026.12.22.1" → (2026, 12, 22, 1); () if it isn't a version."""
    match = re.fullmatch(r"v?(\d+(?:\.\d+)*)", text.strip())
    return tuple(int(part) for part in match.group(1).split(".")) if match else ()


def is_newer(latest: str, current: str) -> bool:
    new, old = parse_version(latest), parse_version(current)
    return bool(new and old and new > old)


class UpdateChecker(QObject):
    finished = Signal(str, bool)   # newer version ("" if none), check succeeded

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name="update-check").start()

    def _run(self) -> None:
        newer, ok = "", False
        try:
            import certifi

            request = urllib.request.Request(_API, headers={
                "User-Agent": "VideoDownloader", "Accept": "application/vnd.github+json",
            })
            context = ssl.create_default_context(cafile=certifi.where())
            with urllib.request.urlopen(request, timeout=10, context=context) as response:
                tag = str(json.loads(response.read(1_000_000)).get("tag_name", ""))
            ok = True
            if is_newer(tag, VERSION):
                newer = tag.removeprefix("v")
        except Exception as exc:
            logger.info("Could not check for a new version: %s", exc)
        try:
            self.finished.emit(newer, ok)
        except RuntimeError:
            pass   # the window closed while we were asking
