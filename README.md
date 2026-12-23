# Video Downloader

Paste a link, get the video. A small, free app for Windows, Mac and Linux Mint.

## Download

| Your computer | Download |
|---|---|
| **Windows** 10 or 11 | [VideoDownloader-Windows-Setup.exe](https://github.com/joemachen/videodownload/releases/latest/download/VideoDownloader-Windows-Setup.exe) |
| **Mac** with an M-series chip (M1 or newer) | [VideoDownloader-Mac-AppleSilicon.dmg](https://github.com/joemachen/videodownload/releases/latest/download/VideoDownloader-Mac-AppleSilicon.dmg) |
| **Mac** with an Intel chip | [VideoDownloader-Mac-Intel.dmg](https://github.com/joemachen/videodownload/releases/latest/download/VideoDownloader-Mac-Intel.dmg) |
| **Linux Mint** 21 or 22 | [VideoDownloader-Linux-Mint.deb](https://github.com/joemachen/videodownload/releases/latest/download/VideoDownloader-Linux-Mint.deb) |

Macs need macOS 14 or newer. Not sure which chip you have? Apple menu → **About This Mac**.

## Installing

The app isn't registered with Microsoft or Apple (that costs money every year), so your
computer will warn you the first time. Only continue if you got the file from this page.

**Windows:** open the file. If you see "Windows protected your PC", click **More info**,
then **Run anyway**.

**Mac:** open the file and drag the app to Applications. Open it once; your Mac will refuse.
Then go to **System Settings → Privacy & Security**, scroll down, and click **Open Anyway**.

**Linux Mint:** double-click the file and click **Install**. It then appears in the menu
under Sound & Video.

## Using it

1. Copy a video's link from your browser.
2. Paste it into the app and press **Enter**. You can paste several at once.
3. When it says **Finished**, click **Play** or **Show in folder**.

Videos are saved at up to 1080p in your Downloads folder unless you choose otherwise.

**Something failed?** Get the newest version first: sites change often, and that fixes most
problems. The app tells you when there is one. Some sites also need Google Chrome or
Microsoft Edge installed.

Please only download videos you have the right to download.

## Privacy

- No accounts, no ads, no tracking.
- The app connects to the sites you download from and, unless you switch it off in Settings,
  to GitHub to look for a new version.
- Settings and a short activity log (it includes the links you download) stay on your
  computer. **Help → About and privacy** shows where.
- Your browser sign-ins are never read unless you turn on **Browser cookies** in Settings.

## Accessibility

- Everything works from the keyboard, with visible focus. Shortcuts are listed in the menus.
- Controls are labelled for screen readers (Narrator, NVDA, VoiceOver, Orca), and finished or
  failed downloads are announced.
- Light, dark and high-contrast display, and text up to 175%.
- Status is always written out, never shown by colour alone.

If something gets in your way, please [open an issue](https://github.com/joemachen/videodownload/issues).

## Checking a download

Each file is built from this public code by GitHub, not on anyone's own computer. To verify one:

```
gh attestation verify VideoDownloader-Windows-Setup.exe --repo joemachen/videodownload
```

Checksums are in `SHA256SUMS.txt` on the [release page](https://github.com/joemachen/videodownload/releases/latest).

## For developers

On Windows, `launch.vbs` sets up and runs the app from source (Python 3.10+). Elsewhere:

```
python -m venv venv
venv/bin/pip install -r requirements.txt
venv/bin/python -m src.main
```

Tests: `python -m unittest discover -s tests -t .`

To publish a release, run the **Build** workflow from the Actions tab. It also runs weekly and
publishes by itself when yt-dlp has a new version. How the code fits together is in
[ARCHITECTURE.md](ARCHITECTURE.md); licences are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
