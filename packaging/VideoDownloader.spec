# PyInstaller recipe. Run through packaging/build.py, not directly.
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import copy_metadata

ROOT = Path(SPECPATH).parent
MAC = sys.platform == "darwin"

datas = [(str(ROOT / "assets"), "assets"), (str(ROOT / "THIRD_PARTY_NOTICES.md"), ".")]
for package in ("yt-dlp", "curl_cffi", "playwright", "PySide6-Essentials"):
    datas += copy_metadata(package)

# On the Mac everything must be in place before the app is signed. Elsewhere
# build.py copies ffmpeg in afterwards, untouched.
binaries = [(str(f), "bin") for f in Path(os.environ["FFMPEG_DIR"]).iterdir()] if MAC else []

a = Analysis(
    [str(ROOT / "packaging" / "launch.py")],
    pathex=[str(ROOT)],
    datas=datas,
    binaries=binaries,
    # mutagen only embeds cover art, which this app doesn't do.
    excludes=["tkinter", "PIL", "imageio_ffmpeg", "mutagen", "numpy", "PySide6.QtTest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, exclude_binaries=True, name="VideoDownloader", console=False, upx=False,
    icon=str(ROOT / "assets" / ("icon.png" if MAC else "icon.ico")),
)
coll = COLLECT(exe, a.binaries, a.datas, name="VideoDownloader", upx=False)
if MAC:
    app = BUNDLE(
        coll, name="Video Downloader.app", icon=str(ROOT / "assets" / "icon.png"),
        bundle_identifier="io.github.joemachen.videodownload",
        version=os.environ["APP_VERSION"],
        info_plist={"NSHighResolutionCapable": True, "LSMinimumSystemVersion": "14.0"},
    )
