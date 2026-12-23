"""Checks that a packaged build has everything it needs. Used by the release
workflow, on each system, against the finished app."""

import os
import subprocess
import tempfile
import threading
import traceback
from pathlib import Path


def _run(*cmd: str) -> str:
    result = subprocess.run(
        cmd, capture_output=True, text=True, timeout=90, stdin=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise RuntimeError(f"{cmd[0]} exited {result.returncode}: {result.stderr[-500:]}")
    return result.stdout.splitlines()[0] if result.stdout else "ok"


def _tools() -> str:
    from src.paths import FROZEN, bundled_node, bundled_tool
    from src.downloader.converter import get_ffprobe_path
    from src.downloader.ffmpeg_detector import detect_ffmpeg

    ffmpeg = bundled_tool("ffmpeg") if FROZEN else detect_ffmpeg()
    return "; ".join((_run(ffmpeg, "-version"), _run(get_ffprobe_path(ffmpeg), "-version"),
                      _run(bundled_node(), "--version")))


def _convert() -> str:
    from src.downloader.converter import RokuConverter, get_ffprobe_path, is_roku_compatible
    from src.downloader.ffmpeg_detector import detect_ffmpeg
    from src.downloader.models import DownloadJob

    ffmpeg = detect_ffmpeg()
    ffprobe = get_ffprobe_path(ffmpeg)
    with tempfile.TemporaryDirectory() as folder:
        clip = str(Path(folder) / "clip ü.webm")
        _run(ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10:duration=1",
             "-f", "lavfi", "-i", "sine=duration=1", "-c:v", "libvpx", "-c:a", "libopus", clip)
        out = RokuConverter(ffmpeg, ffprobe).convert(
            DownloadJob("test", "Best", folder), clip, None, lambda *_: None, threading.Event())
        ok, reason = is_roku_compatible(out, ffprobe)
        if not ok:
            raise RuntimeError(reason)
    return "ok"


def _ytdlp() -> str:
    import yt_dlp
    import yt_dlp_ejs.yt.solver as solver
    from curl_cffi import requests  # noqa: F401
    from src.downloader.engine import DownloadEngine
    from src.downloader.models import DownloadJob

    opts = DownloadEngine().build_ydl_opts(
        DownloadJob("https://example.com", "Best", "."), lambda d: None, lambda d: None)
    with yt_dlp.YoutubeDL(opts) as ydl:   # raises if impersonation is unavailable
        runtimes = [name for name, r in ydl._js_runtimes.items() if r and r.info and r.info.supported]
    if not runtimes:
        raise RuntimeError("no JavaScript runtime for YouTube")
    if not solver.core():
        raise RuntimeError("YouTube solver scripts missing")
    return f"{yt_dlp.version.__version__}, runtimes {runtimes}"


def _browser_driver() -> str:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        return p.chromium.name


def _window() -> str:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from src.app import create_window

    app = QApplication.instance() or QApplication([])
    window = create_window(app)
    window.show()
    app.processEvents()
    if app.windowIcon().isNull():
        raise RuntimeError("icon missing")
    window.close()
    return "ok"


def run(report: str) -> int:
    lines, failed = [], False
    for check in (_tools, _convert, _ytdlp, _browser_driver, _window):
        try:
            lines.append(f"PASS {check.__name__}: {check()}")
        except Exception:
            failed = True
            lines.append(f"FAIL {check.__name__}:\n{traceback.format_exc()}")
    Path(report).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return int(failed)
