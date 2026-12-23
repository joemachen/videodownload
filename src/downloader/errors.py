"""Exceptions shared across the downloader package."""

from yt_dlp.utils import DownloadCancelled  # type: ignore


class UserCancelled(DownloadCancelled):
    """The user cancelled this job.

    Raised from inside yt-dlp's progress hook (and from the resolver's own
    polling loop). Deriving from yt-dlp's DownloadCancelled matters: yt-dlp
    lets that family pass straight through its retry and error-reporting
    machinery, so a cancel is never retried, wrapped or logged as a failure —
    and the worker can catch it by type rather than by matching message text.
    """

    msg = "Cancelled by user"
