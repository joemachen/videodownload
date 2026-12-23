from pathlib import Path

CONFIG_DEFAULTS: dict = {
    "download_folder": str(Path.home() / "Downloads"),
    "default_quality": "Best",
    "theme_mode": "system",
    "text_scale": 100,           # percent of the system text size
    "window_size": [900, 700],
    "check_for_updates": True,   # ask GitHub for a newer version at startup
    "ffmpeg_path": "",
    "max_concurrent_downloads": 2,
    "roku_convert": False,       # transcode to H.264/AAC/MP4 after download
    "download_subtitles": True,  # fetch English subtitles
    # Reuse a browser's YouTube login for age-restricted / members-only videos.
    # One of: none | firefox | chrome | edge | brave | opera | vivaldi
    "cookies_from_browser": "none",
    # Advanced (config.json only): path to a Netscape-format cookies.txt export.
    # Takes precedence over cookies_from_browser when set.
    "cookie_file": "",
    # Show the Playwright browser window while the fallback resolver hunts for
    # a stream. Off = headless. Turn on for sites that refuse to play hidden.
    "browser_resolver_visible": False,
    # Advanced (config.json only). Highest frame rate your Roku plays; video
    # above it is re-encoded down to it. 30 is safe on every model; many
    # current models handle 60, which avoids re-encoding 60 fps video.
    "roku_max_fps": 30,
    # Advanced (config.json only). "auto" = encode on the NVIDIA GPU when one
    # is available (much faster), else on the CPU. "x264" = always the CPU
    # (slower, slightly smaller files).
    "video_encoder": "auto",
}

# Appearance choices offered in the Settings panel (display label → CTk mode)
THEME_OPTIONS: dict[str, str] = {
    "Match my system": "system",
    "Light": "light",
    "Dark": "dark",
}

# Browsers offered in the Settings panel dropdown (display label → yt-dlp name)
COOKIE_BROWSER_OPTIONS: dict[str, str] = {
    "None":    "none",
    "Firefox": "firefox",
    "Chrome":  "chrome",
    "Edge":    "edge",
    "Brave":   "brave",
}

# Maps UI quality labels to yt-dlp format strings
FORMAT_MAP: dict[str, str] = {
    "Best":       "bestvideo+bestaudio/best",
    "1080p":      "bestvideo[height<=1080]+bestaudio/best[height<=1080]",
    "720p":       "bestvideo[height<=720]+bestaudio/best[height<=720]",
    "480p":       "bestvideo[height<=480]+bestaudio/best[height<=480]",
    "Audio Only": "bestaudio[ext=m4a]/bestaudio",
}

# The one quality with no video stream; Roku conversion is skipped for it.
AUDIO_ONLY = "Audio Only"

QUALITY_OPTIONS: list[str] = list(FORMAT_MAP.keys())
