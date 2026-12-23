from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Optional
import uuid


class DownloadStatus(Enum):
    QUEUED = auto()
    DOWNLOADING = auto()
    PROCESSING = auto()   # ffmpeg mux stage (yt-dlp merging streams)
    CONVERTING = auto()   # Roku re-encode in progress
    COMPLETE = auto()
    CANCELLED = auto()
    ERROR = auto()


# Human-readable labels and colors for each status
STATUS_LABEL: dict[DownloadStatus, str] = {
    DownloadStatus.QUEUED:      "Queued",
    DownloadStatus.DOWNLOADING: "Downloading",
    DownloadStatus.PROCESSING:  "Processing",
    DownloadStatus.CONVERTING:  "Converting for Roku",
    DownloadStatus.COMPLETE:    "Complete",
    DownloadStatus.CANCELLED:   "Cancelled",
    DownloadStatus.ERROR:       "Error",
}

# (light mode, dark mode)
STATUS_COLOR: dict[DownloadStatus, tuple[str, str]] = {
    DownloadStatus.QUEUED:      ("#666666", "#888888"),
    DownloadStatus.DOWNLOADING: ("#1f6aa5", "#3a9bd5"),
    DownloadStatus.PROCESSING:  ("#a86a00", "#e0a020"),
    DownloadStatus.CONVERTING:  ("#b85c00", "#e67e22"),
    DownloadStatus.COMPLETE:    ("#1e8449", "#2ecc71"),
    DownloadStatus.CANCELLED:   ("#666666", "#888888"),
    DownloadStatus.ERROR:       ("#c0392b", "#e74c3c"),
}


@dataclass
class DownloadJob:
    url: str
    quality: str
    output_folder: str
    job_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    status: DownloadStatus = DownloadStatus.QUEUED
    title: str = "Fetching info..."
    error_message: str = ""
    roku_convert: bool = False          # transcode to Roku-compatible H.264/AAC/MP4
    download_subtitles: bool = False    # fetch English subtitles
    referer: str = ""                  # page the URL was copied from; sent as Referer
