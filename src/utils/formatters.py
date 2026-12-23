"""Human-readable formatting helpers for speed and ETA."""


def format_speed(bytes_per_sec: float) -> str:
    """Format bytes/sec as e.g. '19.7 MB/s' or '512 KB/s'."""
    if bytes_per_sec <= 0:
        return ""
    if bytes_per_sec >= 1024 ** 3:
        return f"{bytes_per_sec / 1024 ** 3:.1f} GB/s"
    if bytes_per_sec >= 1024 ** 2:
        return f"{bytes_per_sec / 1024 ** 2:.1f} MB/s"
    if bytes_per_sec >= 1024:
        return f"{bytes_per_sec / 1024:.1f} KB/s"
    return f"{bytes_per_sec:.0f} B/s"


def format_eta(seconds: int | float) -> str:
    """Format seconds remaining as e.g. 'approx. 1m26s' or 'approx. 45s'."""
    if not seconds or seconds <= 0:
        return ""
    s = int(seconds)
    if s < 60:
        return f"approx. {s}s"
    if s < 3600:
        m, sec = divmod(s, 60)
        return f"approx. {m}m{sec:02d}s"
    h, rem = divmod(s, 3600)
    m = rem // 60
    return f"approx. {h}h{m:02d}m"
