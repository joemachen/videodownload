"""Builds the installer for the system it runs on.

    pip install -r packaging/requirements-build.txt
    python packaging/build.py 2026.12.22

The result is written to release/. Windows also needs Inno Setup.
"""

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import textwrap
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD, DIST, RELEASE = ROOT / "build", ROOT / "dist", ROOT / "release"

# ffmpeg builds, pinned by checksum. To update, change URLs and checksums together.
_BTBN = "https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-11-30-12-45/"
_MARTIN = "https://ffmpeg.martin-riedl.de/download/macos/"
FFMPEG = {
    ("win32", "x64"): [
        (_BTBN + "ffmpeg-n9.1-7-gb19b76de55-win64-gpl-shared-9.1.zip",
         "65b78c3dd8e2885e1ac98f8ff39ae04fde4d88e9373fe30f24b87a4644ff3df4")],
    ("linux", "x64"): [
        (_BTBN + "ffmpeg-n9.1-7-gb19b76de55-linux64-gpl-shared-9.1.tar.xz",
         "85073619134aceab23f39b27e60fc7fed27a59e15b40ad12555b172bf4b595a5")],
    ("darwin", "arm64"): [
        (_MARTIN + "arm64/1795207104_9.1/ffmpeg.zip",
         "1f66e9a690a7f1c9e60b012379f8869c11818d1797f45b21dbb2f2564ba61ae1"),
        (_MARTIN + "arm64/1795207104_9.1/ffprobe.zip",
         "6ef2df5f575042923a28537ab37adf936f28bf3e7b85de23a1447ed447ec1dbd")],
    ("darwin", "x64"): [
        (_MARTIN + "amd64/1795212433_9.1/ffmpeg.zip",
         "35b3d82cccc2c1d644d49d15f5e57eb913a08ef68f798042c90eecec62c51f1e"),
        (_MARTIN + "amd64/1795212433_9.1/ffprobe.zip",
         "41ca7b7cba7992e33f1da3f1bf54db8ec103a4d387b1bfac3162062e8b1074ad")],
}


def run(*cmd, **kwargs) -> None:
    print("+", *cmd, flush=True)
    subprocess.run([str(c) for c in cmd], check=True, **kwargs)


def download(url: str, sha256: str) -> Path:
    path = BUILD / "downloads" / f"{sha256[:12]}-{url.rsplit('/', 1)[-1]}"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        request = urllib.request.Request(url, headers={"User-Agent": "VideoDownloader-build"})
        with urllib.request.urlopen(request, timeout=120) as response, open(path, "wb") as out:
            shutil.copyfileobj(response, out)
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != sha256:
        path.unlink()
        raise SystemExit(f"Checksum mismatch for {url}: {actual}")
    return path


def fetch_ffmpeg(arch: str) -> Path:
    """A folder with ffmpeg and ffprobe (Linux: bin/ and lib/ inside it)."""
    raw, out = BUILD / "ffmpeg-raw", BUILD / "ffmpeg"
    for folder in (raw, out):
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
    for url, sha256 in FFMPEG[(sys.platform, arch)]:
        archive = download(url, sha256)
        if archive.suffix == ".zip":
            with zipfile.ZipFile(archive) as z:
                z.extractall(raw)
        else:
            with tarfile.open(archive) as t:
                t.extractall(raw, filter="data")

    if sys.platform == "darwin":
        for name in ("ffmpeg", "ffprobe"):
            shutil.copy2(raw / name, out / name)
            (out / name).chmod(0o755)
        return out
    top = next(raw.iterdir())
    if sys.platform == "win32":
        for file in (top / "bin").iterdir():
            if file.name != "ffplay.exe" and file.suffix in (".exe", ".dll"):
                shutil.copy2(file, out)
    else:
        (out / "bin").mkdir()
        for name in ("ffmpeg", "ffprobe"):
            shutil.copy2(top / "bin" / name, out / "bin")
        shutil.copytree(top / "lib", out / "lib", symlinks=True,
                        ignore=shutil.ignore_patterns("pkgconfig", "*.a"))
    return out


def installer_windows(version: str) -> None:
    iscc = shutil.which("iscc") or next(
        (str(p) for v in ("PROGRAMFILES(X86)", "PROGRAMFILES")
         for p in Path(os.environ[v]).glob("Inno Setup */ISCC.exe")), None)
    if not iscc:
        raise SystemExit("Inno Setup is not installed.")
    run(iscc, "/Qp", f"/DVersion={version}", ROOT / "packaging" / "windows.iss")


def installer_mac(arch: str) -> None:
    stage = BUILD / "dmg"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    run("ditto", DIST / "Video Downloader.app", stage / "Video Downloader.app")
    (stage / "Applications").symlink_to("/Applications")
    label = "AppleSilicon" if arch == "arm64" else "Intel"
    run("hdiutil", "create", "-volname", "Video Downloader", "-srcfolder", stage, "-ov",
        "-format", "UDZO", RELEASE / f"VideoDownloader-Mac-{label}.dmg")


def installer_linux(version: str) -> None:
    from PIL import Image

    stage = BUILD / "deb"
    shutil.rmtree(stage, ignore_errors=True)
    shutil.copytree(DIST / "VideoDownloader", stage / "opt/video-downloader", symlinks=True)
    (stage / "usr/bin").mkdir(parents=True)
    (stage / "usr/bin/video-downloader").symlink_to("/opt/video-downloader/VideoDownloader")
    icons = stage / "usr/share/icons/hicolor/256x256/apps"
    icons.mkdir(parents=True)
    Image.open(ROOT / "assets/icon.png").resize((256, 256)).save(icons / "video-downloader.png")
    (stage / "usr/share/applications").mkdir(parents=True)
    (stage / "usr/share/applications/video-downloader.desktop").write_text(textwrap.dedent("""\
        [Desktop Entry]
        Type=Application
        Name=Video Downloader
        Comment=Save videos from the web
        Exec=video-downloader
        Icon=video-downloader
        Categories=AudioVideo;Video;Network;
        Keywords=video;download;youtube;
        """))
    size = sum(f.lstat().st_size for f in stage.rglob("*") if not f.is_dir()) // 1024
    (stage / "DEBIAN").mkdir()
    (stage / "DEBIAN/control").write_text(textwrap.dedent(f"""\
        Package: video-downloader
        Version: {version}
        Architecture: amd64
        Maintainer: joemachen <6393078+joemachen@users.noreply.github.com>
        Installed-Size: {size}
        Section: video
        Priority: optional
        Homepage: https://github.com/joemachen/videodownload
        Depends: libc6 (>= 2.35), libegl1, libgl1, libfontconfig1, libdbus-1-3, libglib2.0-0, libxkbcommon-x11-0, libxcb-cursor0, libxcb-icccm4, libxcb-image0, libxcb-keysyms1, libxcb-render-util0, libxcb-shape0, libxcb-xinerama0, libxcb-xkb1, xdg-utils
        Description: Save videos from the web
         A small, accessible window around yt-dlp and FFmpeg.
        """))
    run("dpkg-deb", "--root-owner-group", "-Zxz", "--build", stage,
        RELEASE / "VideoDownloader-Linux-Mint.deb")


def main() -> None:
    version = sys.argv[1]
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    RELEASE.mkdir(exist_ok=True)
    ffmpeg = fetch_ffmpeg(arch)

    version_file = ROOT / "src" / "version.py"
    original = version_file.read_text(encoding="utf-8")
    try:
        version_file.write_text(original.replace('VERSION = "dev"', f'VERSION = "{version}"'), encoding="utf-8")
        run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", DIST,
            "--workpath", BUILD / "pyinstaller", ROOT / "packaging" / "VideoDownloader.spec",
            env={**os.environ, "FFMPEG_DIR": str(ffmpeg), "APP_VERSION": version})
    finally:
        version_file.write_text(original, encoding="utf-8", newline="\n")

    if sys.platform == "darwin":
        installer_mac(arch)
        return
    shutil.copytree(ffmpeg, DIST / "VideoDownloader" / "_internal" / "bin", symlinks=True)
    if sys.platform == "win32":
        installer_windows(version)
    else:
        installer_linux(version)


if __name__ == "__main__":
    main()
