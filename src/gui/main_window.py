"""The main window: assembles the form and list, and drains worker messages."""

import logging
import queue
from collections import deque

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

from src import desktop
from src.config.config_manager import ConfigManager
from src.downloader.models import DownloadJob, DownloadStatus
from src.downloader.queue_manager import DownloadQueueManager
from src.gui import theme
from src.gui.announce import announce
from src.gui.dialogs import AboutDialog, LogDialog, SettingsDialog
from src.gui.download_form import DownloadForm
from src.gui.download_list import DownloadList
from src.updates import UpdateChecker
from src.version import RELEASES_URL

logger = logging.getLogger(__name__)

_POLL_MS = 100


class MainWindow(QMainWindow):
    def __init__(self, config: ConfigManager, manager: DownloadQueueManager,
                 update_queue: queue.Queue, log_queue: queue.Queue, ffmpeg_found: bool, on_quit=None):
        super().__init__()
        self._config = config
        self._manager = manager
        self._updates = update_queue
        self._log_queue = log_queue
        self._log_lines: deque[str] = deque(maxlen=2000)
        self._log_dialog: LogDialog | None = None
        self._on_quit = on_quit
        self._notifier = desktop.Notifier(self)
        self._manual_check = False
        self._checker = UpdateChecker()
        self._checker.finished.connect(self._on_update_checked)

        self.setWindowTitle("Video Downloader")
        self.setMinimumSize(560, 520)
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(16, 12, 16, 8)
        layout.setSpacing(10)
        # Large text on a small screen: scroll rather than run off the edge.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll.setWidget(central)
        central.setAutoFillBackground(False)
        scroll.viewport().setAutoFillBackground(False)
        self.setCentralWidget(scroll)

        self._banner = QFrame()
        self._banner.setObjectName("banner")
        banner_row = QHBoxLayout(self._banner)
        self._banner_text = QLabel()
        self._banner_text.setWordWrap(True)
        get = QPushButton("Get the new version")
        get.clicked.connect(lambda: desktop.open_web(RELEASES_URL))
        later = QPushButton("Not now")
        later.clicked.connect(self._dismiss_banner)
        banner_row.addWidget(self._banner_text, 1)
        banner_row.addWidget(get)
        banner_row.addWidget(later)
        self._banner.hide()
        layout.addWidget(self._banner)

        if not ffmpeg_found:
            warning = QLabel("⚠ ffmpeg is missing, so some videos can't be saved. Reinstalling the app fixes this.")
            warning.setWordWrap(True)
            theme.set_tone(warning, "warning")
            layout.addWidget(warning)

        self.form = DownloadForm(config, self._start_download)
        layout.addWidget(self.form)
        self.list = DownloadList(manager.cancel_job, self._retry, manager.forget_job, self.form.links)
        layout.addWidget(self.list, 1)
        self._build_menu()
        self._refresh_summary()

        width, height = config.get("window_size", [900, 700])
        self.resize(int(width), int(height))
        self.form.links.setFocus()

        QApplication.styleHints().colorSchemeChanged.connect(self._on_system_theme)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll)
        self._timer.start(_POLL_MS)

    # ── Menus ────────────────────────────────────────────────────────────

    def _build_menu(self) -> None:
        def add(menu, text, slot, shortcut=None, role=None):
            action = QAction(text, self)
            action.triggered.connect(lambda _checked=False: slot())
            if shortcut:
                action.setShortcut(QKeySequence(shortcut))
            if role is not None:
                action.setMenuRole(role)
            menu.addAction(action)
            return action

        role = QAction.MenuRole
        file = self.menuBar().addMenu("&File")
        add(file, "&Go to video links", self.form.links.setFocus, "Ctrl+L")
        add(file, "&Open download folder", self.form.open_folder, "Ctrl+O")
        file.addSeparator()
        add(file, "&Settings…", self.show_settings, "Ctrl+,", role.PreferencesRole)
        add(file, "&Quit", self.close, "Ctrl+Q", role.QuitRole)

        downloads = self.menuBar().addMenu("&Downloads")
        add(downloads, "&Cancel all", self._manager.cancel_all)
        add(downloads, "Clear &finished", self.list.clear_finished, "Ctrl+Shift+Delete")

        help_menu = self.menuBar().addMenu("&Help")
        add(help_menu, "Check for a &new version", self.check_for_updates_now)
        add(help_menu, "Activity &log", self.show_log, "Ctrl+Shift+L")
        add(help_menu, "&About and privacy", lambda: AboutDialog(self).exec(), None, role.AboutRole)

    def show_settings(self) -> None:
        dialog = SettingsDialog(self, self._config)
        dialog.changed.connect(self._on_setting)
        dialog.exec()

    def show_log(self) -> None:
        if self._log_dialog is None:
            self._log_dialog = LogDialog(self, self._log_lines)
            self._log_dialog.finished.connect(self._log_closed)
        self._log_dialog.show()
        self._log_dialog.raise_()
        self._log_dialog.activateWindow()

    def _log_closed(self) -> None:
        self._log_dialog.deleteLater()
        self._log_dialog = None

    def _on_setting(self, key: str, value) -> None:
        if key in ("theme_mode", "text_scale"):
            self.apply_theme()
        elif key == "max_concurrent_downloads":
            self._manager.update_max_concurrent(value)
        elif key == "cookies_from_browser":
            self._manager.engine.set_cookies_from_browser(value)
        elif key == "browser_resolver_visible":
            self._manager.engine.set_browser_visible(value)

    def apply_theme(self) -> None:
        theme.apply(QApplication.instance(), self._config.get("theme_mode"), self._config.get("text_scale"))
        self.form.fit_text()

    def _on_system_theme(self) -> None:
        if self._config.get("theme_mode") == "system":
            QTimer.singleShot(0, self.apply_theme)

    # ── New versions ─────────────────────────────────────────────────────

    def check_for_updates(self) -> None:
        self._checker.start()

    def check_for_updates_now(self) -> None:
        self._manual_check = True
        self._checker.start()

    def _on_update_checked(self, newer: str, ok: bool) -> None:
        manual, self._manual_check = self._manual_check, False
        if newer:
            text = f"Version {newer} is available. Sites change often, so newer versions fail less."
            self._banner_text.setText(text)
            self._banner.show()
            announce(self, text)
        elif manual:
            QMessageBox.information(self, "Video Downloader", (
                "You have the newest version." if ok else
                "Couldn't check for a new version. Check your internet connection and try again."))

    def _dismiss_banner(self) -> None:
        self._banner.hide()
        self.form.links.setFocus()

    # ── Downloads ────────────────────────────────────────────────────────

    def _start_download(self, url: str, quality: str, folder: str, referer: str = "") -> None:
        job = self._manager.add_job(
            url=url, quality=quality, output_folder=folder, referer=referer,
            roku_convert=self._config.get("roku_convert"),
            download_subtitles=self._config.get("download_subtitles"),
        )
        self.list.add(job)
        self._refresh_summary()

    def _retry(self, job: DownloadJob) -> None:
        self.list.remove(job.job_id)
        self._start_download(job.url, job.quality, job.output_folder, job.referer)
        list(self.list.cards.values())[-1].setFocus()

    def _poll(self) -> None:
        # yt-dlp reports progress far more often than we redraw: keep only the
        # newest per job, applied before any other message for that job.
        progress: dict[str, dict] = {}
        try:
            while True:
                msg = self._updates.get_nowait()
                if msg["type"] == "progress":
                    progress[msg["job_id"]] = msg
                    continue
                held = progress.pop(msg["job_id"], None)
                if held:
                    self._handle(held)
                self._handle(msg)
        except queue.Empty:
            pass
        for held in progress.values():
            self._handle(held)
        try:
            while True:
                line = self._log_queue.get_nowait()
                self._log_lines.append(line)
                if self._log_dialog:
                    self._log_dialog.append(line)
        except queue.Empty:
            pass

    def _handle(self, msg: dict) -> None:
        card = self.list.cards.get(msg["job_id"])
        if card is None:
            return
        kind = msg["type"]
        if kind == "progress":
            card.set_progress(msg["pct"], msg.get("speed", ""), msg.get("eta", ""))
        elif kind == "title":
            card.set_title(msg["title"])
        elif kind == "step":
            card.set_step(msg["text"])
        elif kind == "filename":
            card.set_file(msg["filename"])
        elif kind == "error":
            card.set_error(msg["message"])
        elif kind == "status":
            if msg.get("title"):
                card.set_title(msg["title"])
            card.set_status(msg["status"])
            self._on_status(card, msg["status"])

    def _on_status(self, card, status: DownloadStatus) -> None:
        self.list.refresh()
        self._refresh_summary()
        if status == DownloadStatus.COMPLETE:
            announce(self, f"Finished: {card.title}")
            self._notifier.notify("Download finished", card.title)
        elif status == DownloadStatus.ERROR:
            announce(self, card.accessibleName(), urgent=True)
            self._notifier.notify("Download failed", card.title)
        elif status == DownloadStatus.CANCELLED:
            announce(self, f"Cancelled: {card.title}")

    def _refresh_summary(self) -> None:
        cards = self.list.cards.values()
        waiting = sum(c.status == DownloadStatus.QUEUED for c in cards)
        active = sum(not c.is_finished for c in cards) - waiting
        finished = sum(c.status == DownloadStatus.COMPLETE for c in cards)
        failed = sum(c.status == DownloadStatus.ERROR for c in cards)
        parts = [f"{n} {word}" for n, word in (
            (active, "in progress"), (waiting, "waiting"), (finished, "finished"), (failed, "failed")) if n]
        self.statusBar().showMessage(", ".join(parts) or "Ready")

    # ── Window ───────────────────────────────────────────────────────────

    def bring_to_front(self) -> None:
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event) -> None:
        if self._manager.has_active_jobs():
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("Downloads in progress")
            box.setText("Downloads are still running. Cancel them and quit?")
            keep = box.addButton("Keep downloading", QMessageBox.ButtonRole.RejectRole)
            box.addButton("Cancel downloads and quit", QMessageBox.ButtonRole.DestructiveRole)
            box.setDefaultButton(keep)
            box.setEscapeButton(keep)
            box.exec()
            if box.clickedButton() is keep:
                event.ignore()
                return
        self._timer.stop()
        if not self.isMaximized():
            self._config.set("window_size", [self.width(), self.height()])
        self.hide()
        if self._on_quit:
            self._on_quit()
        event.accept()
        QApplication.quit()
