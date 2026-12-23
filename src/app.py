"""Wires config, downloader and window together."""

import logging
import queue
import re
import subprocess
import threading
from importlib import metadata
from pathlib import Path

from PySide6.QtCore import QStandardPaths
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from src.config.config_manager import ConfigManager
from src.downloader.converter import RokuConverter, get_ffprobe_path
from src.downloader.engine import DownloadEngine
from src.downloader.ffmpeg_detector import detect_ffmpeg
from src.downloader.queue_manager import DownloadQueueManager
from src.gui import theme
from src.gui.main_window import MainWindow
from src.logger.gui_handler import GUILogHandler
from src.paths import resource_dir
from src.version import VERSION

logger = logging.getLogger(__name__)


def _log_versions(ffmpeg_path: str | None) -> None:
    """Log the versions of the things that break. Runs on its own thread."""
    logger.info("Video Downloader %s", VERSION)
    for package in ("yt-dlp", "curl_cffi", "playwright", "PySide6-Essentials"):
        try:
            logger.info("%s %s", package, metadata.version(package))
        except metadata.PackageNotFoundError:
            pass
    if ffmpeg_path:
        try:
            out = subprocess.run(
                [ffmpeg_path, "-version"], capture_output=True, text=True, timeout=10,
                stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout
            match = re.search(r"ffmpeg version (\S+)", out)
            logger.info("ffmpeg %s", match.group(1) if match else "?")
        except (OSError, subprocess.TimeoutExpired):
            logger.warning("ffmpeg could not be started")


def create_window(app: QApplication) -> MainWindow:
    config = ConfigManager()
    folder = Path(config.get("download_folder") or "")
    if not folder.is_dir():
        # Some systems name or place the Downloads folder differently.
        location = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
        config.set("download_folder", str(Path(location)))

    app.setWindowIcon(QIcon(str(resource_dir() / "assets" / "icon.ico")))
    theme.apply(app, config.get("theme_mode"), config.get("text_scale"))

    updates: queue.Queue = queue.Queue()
    log_queue: queue.Queue = queue.Queue()
    logging.getLogger().addHandler(GUILogHandler(log_queue))

    ffmpeg_path = detect_ffmpeg(config.get("ffmpeg_path", ""))
    ffprobe_path = get_ffprobe_path(ffmpeg_path) if ffmpeg_path else None
    threading.Thread(target=_log_versions, args=(ffmpeg_path,), daemon=True, name="versions").start()

    max_fps = config.get("roku_max_fps", 30)
    converter = RokuConverter(
        ffmpeg_path, ffprobe_path, max_fps=max_fps, video_encoder=config.get("video_encoder", "auto"),
    ) if ffmpeg_path else None
    manager = DownloadQueueManager(
        engine=DownloadEngine(
            ffmpeg_path=ffmpeg_path,
            cookies_from_browser=config.get("cookies_from_browser", "none"),
            cookie_file=config.get("cookie_file", ""),
            browser_visible=config.get("browser_resolver_visible", False),
            roku_max_fps=max_fps,
        ),
        update_queue=updates,
        max_concurrent=config.get("max_concurrent_downloads", 2),
        converter=converter,
    )

    def shut_down() -> None:
        # Workers are daemon threads: without this, ffmpeg or a resolver
        # browser they started would carry on after the app is gone.
        manager.cancel_all()
        if converter:
            converter.kill_all()
        manager.wait_for_workers(timeout=5.0)

    window = MainWindow(config, manager, updates, log_queue, bool(ffmpeg_path), on_quit=shut_down)
    if config.get("check_for_updates") and VERSION != "dev":
        window.check_for_updates()
    logger.info("Application started.")
    return window
