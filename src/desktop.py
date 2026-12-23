"""Opening files and folders, and "download finished" notifications."""

import logging
import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

logger = logging.getLogger(__name__)

# Only media is ever opened. The name comes from a website, so anything else
# (a program, a script) is shown in its folder instead of being run.
_PLAYABLE = {
    ".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".flv", ".ts", ".3gp", ".ogv",
    ".m4a", ".mp3", ".aac", ".ogg", ".opus", ".wav", ".flac",
}


def open_path(path: str | Path) -> bool:
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def open_media(path: Path) -> bool:
    if path.suffix.lower() not in _PLAYABLE:
        return reveal(path)
    return open_path(path)


def reveal(path: Path) -> bool:
    """Show the file selected in the file manager, or at least its folder."""
    try:
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(str(path))])
            return True
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(path)])
            return True
    except OSError as exc:
        logger.warning("Could not show the file: %s", exc)
    return open_path(path.parent)


def open_web(url: str) -> bool:
    return QDesktopServices.openUrl(QUrl(url))


class Notifier:
    """System notification, only while the user is looking at something else."""

    def __init__(self, window) -> None:
        self._window = window
        self._tray: QSystemTrayIcon | None = None
        self._hide = QTimer(window)
        self._hide.setSingleShot(True)
        self._hide.timeout.connect(self._hide_tray)

    def notify(self, title: str, message: str) -> None:
        if self._window.isActiveWindow():
            return
        QApplication.alert(self._window)   # taskbar flash / dock bounce
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        if self._tray is None:
            self._tray = QSystemTrayIcon(self._window.windowIcon(), self._window)
            self._tray.setToolTip("Video Downloader")
            self._tray.messageClicked.connect(self._window.bring_to_front)
            self._tray.activated.connect(lambda _reason: self._window.bring_to_front())
        self._tray.show()
        self._tray.showMessage(title, message, self._window.windowIcon(), 8000)
        self._hide.start(15000)

    def _hide_tray(self) -> None:
        if self._tray:
            self._tray.hide()
