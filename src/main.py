"""Entry point.

    python -m src.main                     run the app
    python -m src.main --self-test FILE    check a build, write the result to FILE
"""

import logging
import sys

from src.paths import logs_dir, restore_child_environment

APP_TITLE = "Video Downloader"
_APP_ID = "VideoDownloader.VHS.1"


def _set_app_id() -> None:
    """Windows: our own taskbar button instead of Python's. Before any window."""
    if sys.platform == "win32":
        import ctypes

        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(_APP_ID)
        except OSError:
            pass


def _show_fatal_error(exc: BaseException) -> None:
    """There is no console, so a failed start must say so itself."""
    text = (f"{APP_TITLE} could not start.\n\n{type(exc).__name__}: {exc}\n\n"
            f"Details are in {logs_dir() / 'errors.log'}")
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        _app = QApplication.instance() or QApplication(sys.argv[:1])
        QMessageBox.critical(None, APP_TITLE, text)
    except Exception:
        if sys.platform == "win32":   # Qt itself is what failed
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, text, APP_TITLE, 0x10)


def main() -> int:
    restore_child_environment()
    _set_app_id()

    from src.logger.setup import configure_logging

    configure_logging()
    try:
        if len(sys.argv) == 3 and sys.argv[1] == "--self-test":
            from src.self_test import run

            return run(sys.argv[2])

        # Imported after logging is set up, so a failing import is reported.
        from PySide6.QtWidgets import QApplication

        from src.single_instance import SingleInstance

        app = QApplication(sys.argv[:1])
        app.setApplicationName(APP_TITLE)
        app.setDesktopFileName("video-downloader")
        instance = SingleInstance()
        if instance.already_running():
            return 0

        from src.app import create_window

        window = create_window(app)
        instance.activated.connect(window.bring_to_front)
        window.show()
    except Exception as exc:
        logging.getLogger(__name__).critical("Startup failed", exc_info=True)
        _show_fatal_error(exc)
        return 1
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
