"""Top of the window: links, quality, folder and the Download button."""

import os
import re
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from src import desktop
from src.config.config_manager import ConfigManager
from src.config.defaults import QUALITY_OPTIONS
from src.gui import theme
from src.gui.announce import announce

_BARE_LINK = re.compile(r"^[\w-]+(\.[\w-]+)+(:\d+)?/\S*$")


def normalise_link(text: str) -> str:
    """The link ready to use, or "" if it isn't a web address.

    Only http(s) is accepted. "youtube.com/watch?v=…" gains its https://.
    """
    if _BARE_LINK.match(text):
        text = "https://" + text
    try:
        parsed = urlparse(text)
        valid = parsed.scheme.lower() in ("http", "https") and bool(parsed.hostname)
    except ValueError:
        valid = False
    return text if valid else ""


class LinkBox(QPlainTextEdit):
    submitted = Signal()

    def keyPressEvent(self, event) -> None:
        enter = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        if enter and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.submitted.emit()
            return
        super().keyPressEvent(event)


class DownloadForm(QWidget):
    def __init__(self, config: ConfigManager, on_download: Callable[[str, str, str, str], None]):
        super().__init__()
        self._config = config
        self._on_download = on_download

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        # Links
        label = QLabel("Video &links")
        label.setObjectName("fieldLabel")
        hint = QLabel("Paste one or more links, then press Enter. Shift+Enter starts a new line.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        self.links = LinkBox()
        self.links.setAccessibleName("Video links")
        self.links.setAccessibleDescription(hint.text())
        self.links.setTabChangesFocus(True)
        self.links.submitted.connect(self.submit)
        label.setBuddy(self.links)
        paste = QPushButton("&Paste")
        paste.setAccessibleName("Paste links from the clipboard")
        paste.clicked.connect(self.paste)
        row = QHBoxLayout()
        row.addWidget(self.links, 1)
        row.addWidget(paste, 0, Qt.AlignmentFlag.AlignTop)
        layout.addWidget(label)
        layout.addWidget(hint)
        layout.addLayout(row)

        # Problem with the input: next to the field it is about
        self._problem = QLabel()
        self._problem.setWordWrap(True)
        self._problem.hide()
        layout.addWidget(self._problem)

        # Quality and folder
        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        quality_label = QLabel("&Quality")
        quality_label.setObjectName("fieldLabel")
        self.quality = QComboBox()
        self.quality.addItems(QUALITY_OPTIONS)
        self.quality.setItemText(0, "Best (up to 1080p)")
        self.quality.setItemText(QUALITY_OPTIONS.index("Audio Only"), "Audio only")
        saved = config.get("default_quality", "Best")
        self.quality.setCurrentIndex(QUALITY_OPTIONS.index(saved) if saved in QUALITY_OPTIONS else 0)
        self.quality.currentIndexChanged.connect(
            lambda i: config.set("default_quality", QUALITY_OPTIONS[i]))
        self.quality.setAccessibleName("Quality")
        quality_label.setBuddy(self.quality)
        grid.addWidget(quality_label, 0, 0)
        grid.addWidget(self.quality, 0, 1, Qt.AlignmentFlag.AlignLeft)

        folder_label = QLabel("&Save to")
        folder_label.setObjectName("fieldLabel")
        self.folder = QLineEdit(config.get("download_folder", ""))
        self.folder.setAccessibleName("Save to folder")
        self.folder.editingFinished.connect(self._remember_folder)
        folder_label.setBuddy(self.folder)
        change = QPushButton("&Change…")
        change.setAccessibleName("Change download folder")
        change.clicked.connect(self._choose_folder)
        show = QPushButton("&Open folder")
        show.setAccessibleName("Open download folder")
        show.clicked.connect(self.open_folder)
        grid.addWidget(folder_label, 1, 0)
        grid.addWidget(self.folder, 1, 1)
        grid.addWidget(change, 1, 2)
        grid.addWidget(show, 1, 3)
        layout.addLayout(grid)

        # Rarely needed: hidden until asked for
        self._advanced = QCheckBox("Add a &Referer (only for .m3u8 or .mp4 links)")
        self._referer_box = QWidget()
        referer_row = QHBoxLayout(self._referer_box)
        referer_row.setContentsMargins(0, 0, 0, 0)
        referer_label = QLabel("Page the link came from (Referer)")
        self.referer = QLineEdit()
        self.referer.setPlaceholderText("https://…")
        self.referer.setAccessibleName(referer_label.text())
        self.referer.returnPressed.connect(self.submit)
        referer_label.setBuddy(self.referer)
        referer_row.addWidget(referer_label)
        referer_row.addWidget(self.referer, 1)
        self._referer_box.hide()
        self._advanced.toggled.connect(self._referer_box.setVisible)
        layout.addWidget(self._advanced)
        layout.addWidget(self._referer_box)

        self.button = QPushButton("&Download")
        self.button.setObjectName("primary")
        self.button.clicked.connect(self.submit)
        layout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignLeft)
        self.fit_text()

    def fit_text(self) -> None:
        """Keep the link box three lines tall at any text size."""
        self.links.setFixedHeight(self.links.fontMetrics().lineSpacing() * 3 + 26)

    def paste(self) -> None:
        text = "\n".join(QApplication.clipboard().text().split())
        if not text:
            self._show_problem("The clipboard is empty. Copy a video link first.", self.links)
            return
        existing = self.links.toPlainText().strip()
        self.links.setPlainText(f"{existing}\n{text}" if existing else text)
        self.links.moveCursor(self.links.textCursor().MoveOperation.End)
        self.links.setFocus()

    def open_folder(self) -> None:
        folder = self.folder.text().strip()
        if not Path(folder).is_dir() or not desktop.open_path(folder):
            self._show_problem("That folder doesn't exist yet. Choose another one.", self.folder)

    def _choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose a download folder", self.folder.text())
        if folder:
            self.folder.setText(os.path.normpath(folder))
            self._remember_folder()

    def _remember_folder(self) -> None:
        folder = self.folder.text().strip()
        if folder and folder != self._config.get("download_folder"):
            self._config.set("download_folder", folder)

    def _show_problem(self, text: str, field: QWidget) -> None:
        self._problem.setText(f"⚠ {text}")
        theme.set_tone(self._problem, "error")
        self._problem.show()
        field.setFocus()
        announce(self, text, urgent=True)

    def submit(self) -> None:
        entries = list(dict.fromkeys(self.links.toPlainText().split()))
        links = [normalise_link(entry) for entry in entries]
        if not entries:
            return self._show_problem("Paste a video link first.", self.links)
        if not all(links):
            bad = entries[links.index("")]
            return self._show_problem(
                f"This isn't a web link: {bad[:80]}. Links start with https://. "
                "Nothing was added.", self.links)

        referer = ""
        if self._advanced.isChecked() and self.referer.text().strip():
            referer = normalise_link(self.referer.text().strip())
            if not referer:
                return self._show_problem("The Referer must be a full page address (https://…).", self.referer)

        folder = os.path.expanduser(self.folder.text().strip())
        if not folder or not os.path.isabs(folder):
            return self._show_problem("Choose a folder to save to.", self.folder)
        try:
            Path(folder).mkdir(parents=True, exist_ok=True)
            writable = os.access(folder, os.W_OK)
        except OSError:
            writable = False
        if not writable:
            return self._show_problem("Can't save to that folder. Choose another one.", self.folder)

        self._remember_folder()
        self._problem.hide()
        self.links.clear()
        self.referer.clear()
        self._advanced.setChecked(False)
        self.links.setFocus()
        quality = QUALITY_OPTIONS[self.quality.currentIndex()]
        for link in links:
            self._on_download(link, quality, folder, referer)
        announce(self, "Download added" if len(links) == 1 else f"{len(links)} downloads added")
