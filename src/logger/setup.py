import logging
import sys
from logging.handlers import RotatingFileHandler

from src.paths import logs_dir as get_logs_dir


def configure_logging() -> None:
    """Set up application-wide logging.

    - Terminal (stderr): WARNING+ only — stays quiet during normal use.
    - logs/app.log: DEBUG+, rotating 1MB × 2 backups.
    - logs/errors.log: ERROR+, rotating 512KB × 1 backup.
      (The logs name every URL downloaded, so they are kept short: enough
      to diagnose a recent problem, not a permanent history.)
    - sys.excepthook: unhandled exceptions land in errors.log.
    """
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)

    fmt = logging.Formatter(
        "%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    logs_dir = get_logs_dir()

    # --- Terminal handler (WARNING+) ---
    # pythonw.exe sets sys.stderr to None — skip if there is no terminal.
    if sys.stderr is not None:
        stream_handler = logging.StreamHandler(sys.stderr)
        stream_handler.setLevel(logging.WARNING)
        stream_handler.setFormatter(fmt)
        root.addHandler(stream_handler)

    # --- app.log (DEBUG+) ---
    app_handler = RotatingFileHandler(
        logs_dir / "app.log",
        maxBytes=1 * 1024 * 1024,
        backupCount=2,
        encoding="utf-8",
    )
    app_handler.setLevel(logging.DEBUG)
    app_handler.setFormatter(fmt)
    root.addHandler(app_handler)

    # --- errors.log (ERROR+) ---
    error_handler = RotatingFileHandler(
        logs_dir / "errors.log",
        maxBytes=512 * 1024,
        backupCount=1,
        encoding="utf-8",
    )
    error_handler.setLevel(logging.ERROR)
    error_handler.setFormatter(fmt)
    root.addHandler(error_handler)

    # --- Global exception hook ---
    def _excepthook(exc_type, exc_value, exc_tb):
        logging.getLogger("uncaught").critical(
            "Unhandled exception", exc_info=(exc_type, exc_value, exc_tb)
        )

    sys.excepthook = _excepthook

    logging.getLogger(__name__).info("Logging configured.")
