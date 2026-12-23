# Architecture

## Module Map

```
src/
├── main.py              Entry point: single instance → logging → window; --self-test
├── app.py               Wires config, queue manager and window
├── paths.py             Bundled files, per-user data folder, home-folder redaction
├── version.py           VERSION, written by packaging/build.py
├── updates.py           Asks GitHub for a newer release (never installs anything)
├── desktop.py           Open / reveal files, notifications
├── single_instance.py   Second start brings the first window forward
├── self_test.py         Checks a packaged build; run by the workflow
├── config/              Defaults, format map, JSON settings
├── logger/              Rotating log files and the in-app log
├── downloader/
│   ├── engine.py        yt-dlp wrapper; builds options, runs downloads
│   ├── resolvers.py     Fallback for sites yt-dlp can't extract
│   ├── converter.py     ffmpeg conversion to H.264/AAC/MP4
│   ├── worker.py        One thread per download
│   ├── queue_manager.py Concurrency limit; manages workers
│   ├── ffmpeg_detector.py, models.py, errors.py
└── gui/                 PySide6 (Qt), chosen because it speaks to screen readers
    ├── main_window.py   Menus, update banner; drains worker messages every 100 ms
    ├── download_form.py Links, quality, folder
    ├── download_list.py One card per job
    ├── dialogs.py       Settings, activity log, About
    ├── theme.py         Colours (WCAG AA, tested), text size, high contrast
    ├── messages.py      Plain-language errors
    └── announce.py      Screen-reader announcements
packaging/               build.py, PyInstaller spec, Inno Setup script, icon drawing
.github/workflows/       Build, test the installed app on each system, release
```

## Threading Model

```
Main Thread (Qt event loop)
│
└── QTimer(100 ms) → MainWindow._poll()
        Drains update_queue → updates DownloadCard widgets
        Drains log_queue → activity log

Worker Thread (daemon, one per active download)
│
├── DownloadEngine.download(job)
│       yt-dlp blocks here
│
├── progress_hook(d) ← called by yt-dlp
│       Puts {"type": "progress", ...} onto update_queue
│       Checks cancel_event; raises UserCancelled if set
│
└── On finish/error → puts {"type": "status", ...} onto update_queue
```

## Update Message Schema

| type | fields | meaning |
|---|---|---|
| `progress` | job_id, pct, speed, eta | Download progress update |
| `status` | job_id, status, [title] | Status change (DOWNLOADING → PROCESSING → CONVERTING → COMPLETE / ERROR / CANCELLED) |
| `title` | job_id, title | The video's real title, once known. Never a progress step |
| `step` | job_id, text | Transient "what is happening now" line, shown beside the status |
| `filename` | job_id, filename | Path of the file on disk (updated again after conversion) |
| `error` | job_id, message | Error detail string, shown on the row |

## Unsupported-Site Fallback

When yt-dlp has no extractor for a URL it raises `UnsupportedError` (surfaced as
`DownloadError: Unsupported URL`). When it has a stub extractor that refuses the
site on project policy, it raises an `ExtractorError` tagged `ie="Piracy"` or
`"Liability"`. `DownloadEngine` catches exactly those two cases and retries via
`resolvers.resolve()`:

```
extract_info(url)
│
├── success ─────────────────────────→ download(url)          [normal path]
│
└── UnsupportedError  /  policy refusal (KnownPiracyIE, KnownLiabilityIE)
        │
        └── resolvers.resolve(url)
                │
                ├── Tier 1: packed JWPlayer
                │     fetch page (curl_cffi, chrome impersonation)
                │     unpack eval(function(p,a,c,k,e,d){…}) block
                │     read jwplayer sources[0].file
                │
                ├── Tier 2: browser sniffing (only if tier 1 found nothing)
                │     Playwright → installed Chrome, else Edge, else bundled Chromium
                │     load page, press play, watch every response
                │     first body starting "#EXTM3U" wins (master preferred)
                │     else a direct video file (video/mp4, video/webm, …):
                │       seen via 200/206 Range responses, never read;
                │       after a 6 s grace the largest file ≥ 1 MB wins
                │       (HLS beats it; smaller clips = ads, keep watching)
                │     Referer = what the browser actually sent
                │     + Cookie header for the media URL, if the page set any
                │
                ├── ResolvedMedia ───→ download(media_url)     [fallback path]
                │                        + Referer header
                │                        + outtmpl from page title
                │                        + "/best" format fallback
                │
                └── None ────────────→ re-raise original error
```

Tier 2 is serialised by a module lock (one browser at a time, whatever
`max_concurrent_downloads` is), budgets 45 s per page, and polls the worker's
`cancel_event` so a cancel takes effect mid-sniff. It needs no browser download
when Chrome or Edge is installed; `venv/Scripts/python -m playwright install
chromium` adds Playwright's own build as a last resort (when run from source). The Settings checkbox
"Show browser when finding streams" (`browser_resolver_visible`) runs it headed
for sites that refuse to play headless.

Sites behind a Cloudflare "Just a moment..." interstitial are
detected before sniffing starts. Headless, the resolver gives up at once with a
hint to enable the visible browser, instead of spending the 45 s budget on the
challenge page. Headed, it brings the window forward, asks the user to complete
the check, waits up to 120 s for the interstitial to clear, and only then
starts the budget. The check is never automated.

Two errors trigger the fallback, and only these — 404s, age gates and geo
blocks propagate untouched, so the resolver never masks a real failure:

- `UnsupportedError`: yt-dlp has no extractor for the site.
- A policy refusal from yt-dlp's stub extractors `KnownPiracyIE` and
  `KnownLiabilityIE` (`yt_dlp/extractor/unsupported.py`). These claim URLs for
  sites the maintainers have delisted and raise a
  plain `ExtractorError` with `.ie` set to `"Piracy"` / `"Liability"`, so the
  generic extractor never runs. `_is_policy_blocked()` in `engine.py` detects
  that tag (falling back to the message text) and routes the URL to the
  resolvers as if no extractor existed. `KnownDRMIE` is deliberately excluded:
  a DRM-only site has no stream the resolvers could recover.

**These CDNs fingerprint TLS.** Requests must go through curl_cffi impersonation,
and no `User-Agent` may be set: a UA that disagrees with the TLS handshake is
rejected with 403. `Referer` is required; `Origin` is not needed.

## Direct Stream Links (DevTools workaround)

Some hosts serve their player through obfuscated, encrypted
JavaScript that neither yt-dlp nor the packed-JWPlayer resolver can read. The
escape hatch is manual: play the video in a browser, copy the `.m3u8` / `.mp4`
URL from the DevTools Network tab, and paste it into the app together with the
page URL in the **Referer** field.

`DownloadEngine.download()` recognises a URL whose path ends in a media
extension (`_is_direct_media_url`) and skips the `extract_info` phase entirely,
treating it as a `ResolvedMedia` with the user's Referer (or, if left blank,
the stream's own origin). The filename comes from the media file's name, or —
when that is a generic playlist name like `master` — from the last path
segment of the Referer (usually the host's file code). The Referer is also
attached on the normal path when supplied, which is harmless for sites that
don't need it.

## ffmpeg Detection Cascade

1. `config["ffmpeg_path"]` — user override (absolute path)
2. The copy shipped with the installed app
3. `shutil.which("ffmpeg")` — system PATH
4. `imageio_ffmpeg.get_ffmpeg_exe()` — pip binary, when run from source
5. `None` — log ERROR; app starts but muxing unavailable

## Config Keys (`config.json`)

Run from source, the file is in the project folder. Installed copies keep it in
`%LOCALAPPDATA%\VideoDownloader`, `~/Library/Application Support/VideoDownloader`
or `~/.local/share/VideoDownloader`.

| Key | Default | Description |
|---|---|---|
| `download_folder` | `~/Downloads` | Where files are saved |
| `default_quality` | `Best` | Last quality chosen in the dropdown. Every quality is capped at 1080p |
| `theme_mode` | `system` | `dark`, `light` or `system` |
| `text_scale` | `100` | Text size, percent |
| `check_for_updates` | `true` | Ask GitHub for a newer release at startup |
| `window_size` | `[900, 700]` | Saved on close |
| `ffmpeg_path` | `""` | Empty = auto-detect |
| `roku_convert` | `false` | Make every download Roku-compatible (see Roku Conversion) |
| `download_subtitles` | `true` | Fetch English subtitles; embedded when converting for Roku |
| `cookies_from_browser` | `none` | Browser whose login cookies yt-dlp reuses (`firefox`, `chrome`, `edge`, `brave`) |
| `cookie_file` | `""` | Netscape `cookies.txt`; wins over `cookies_from_browser` |
| `browser_resolver_visible` | `false` | Show the Playwright browser on the fallback path |
| `max_concurrent_downloads` | `2` | Max parallel downloads (a job frees its slot when it moves on to conversion) |
| `roku_max_fps` | `30` | Highest frame rate left untouched; video above it is re-encoded down to it. Set 60 if your Roku plays 1080p60 |
| `video_encoder` | `auto` | `auto` = NVIDIA GPU (h264_nvenc) when available, else x264. `x264` = always CPU |

## Roku Conversion

With "Convert for Roku" on, the engine first steers yt-dlp toward formats the
Roku already plays (`format_sort`: ≤1080p, frame rate within `roku_max_fps`,
H.264, AAC), so most downloads need no conversion at all. Afterwards
`RokuConverter` probes the file and re-encodes only what is wrong:

| Video | Audio | Container | Action |
|---|---|---|---|
| ok | ok | MP4 | nothing (or a stream-copy mux if subtitles are being embedded) |
| ok | ok | other | remux, both streams copied |
| ok | wrong | any | copy video, re-encode audio to stereo AAC |
| wrong | any | any | re-encode video (NVENC or x264), scaled to fit 1080p if larger, frame rate capped only if over the limit |

Video re-encodes run one at a time across all jobs; stream copies are never
queued behind them.
