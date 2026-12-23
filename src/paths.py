"""Where the app finds its bundled files and keeps its own data.

Run from source, settings and logs live in the project folder. An installed
copy sits in a folder it may not write to, so it uses the standard per-user
location of each system instead.
"""

import os
import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
_PROJECT = Path(__file__).resolve().parents[1]
_APP_DIR = "VideoDownloader"


def resource_dir() -> Path:
    """Read-only files shipped with the app (assets, bin)."""
    return Path(getattr(sys, "_MEIPASS", _PROJECT))


def data_dir() -> Path:
    """Settings and logs. Created if missing."""
    override = os.environ.get("VIDEODOWNLOADER_DATA_DIR")
    if override:
        path = Path(override)
    elif not FROZEN:
        path = _PROJECT
    elif sys.platform == "win32":
        path = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / _APP_DIR
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / _APP_DIR
    else:
        path = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / _APP_DIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def logs_dir() -> Path:
    path = data_dir() / "logs"
    path.mkdir(exist_ok=True)
    return path


def bundled_tool(name: str) -> str | None:
    """Path of an executable shipped in bin/ (ffmpeg, ffprobe), or None."""
    suffix = ".exe" if sys.platform == "win32" else ""
    for folder in (resource_dir() / "bin", resource_dir() / "bin" / "bin"):
        path = folder / (name + suffix)
        if path.is_file():
            return str(path)
    return None


def bundled_node() -> str | None:
    """The Node.js that ships inside Playwright; YouTube needs a JS runtime."""
    try:
        import playwright
    except ImportError:
        return None
    name = "node.exe" if sys.platform == "win32" else "node"
    path = Path(playwright.__file__).parent / "driver" / name
    return str(path) if path.is_file() else None


def redact_home(text: str) -> str:
    """Replace the home folder with "~": its name is usually the person's own."""
    home = str(Path.home())
    for form in (home.replace("\\", "\\\\"), home, home.replace("\\", "/")):
        text = text.replace(form, "~")
    return text


def restore_child_environment() -> None:
    """Linux: stop programs we launch from loading our bundled libraries.

    PyInstaller points LD_LIBRARY_PATH at the bundle. The browser, the file
    manager and ffmpeg would inherit it and can crash on mismatched versions.
    """
    if FROZEN and sys.platform.startswith("linux"):
        original = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
        if original:
            os.environ["LD_LIBRARY_PATH"] = original
        else:
            os.environ.pop("LD_LIBRARY_PATH", None)
