"""Settings, activity log and About windows."""

from collections import deque

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFrame, QGroupBox, QHBoxLayout,
    QLabel, QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from src import desktop
from src.config.config_manager import ConfigManager
from src.config.defaults import COOKIE_BROWSER_OPTIONS, THEME_OPTIONS
from src.paths import data_dir, logs_dir, redact_home, resource_dir
from src.version import REPO, VERSION

_TEXT_SIZES = {"Normal": 100, "Large (125%)": 125, "Larger (150%)": 150, "Largest (175%)": 175}


class SettingsDialog(QDialog):
    """Changes apply at once; there is nothing to confirm."""

    changed = Signal(str, object)   # config key, new value

    def __init__(self, parent, config: ConfigManager):
        super().__init__(parent)
        self._config = config
        self.setWindowTitle("Settings")
        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        body = QWidget()
        body.setObjectName("listBody")
        layout = QVBoxLayout(body)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        look = self._group(layout, "Appearance")
        self._choice(look, "&Theme", "theme_mode", THEME_OPTIONS)
        self._choice(look, "Text si&ze", "text_scale", _TEXT_SIZES)

        downloads = self._group(layout, "Downloads")
        self._choice(downloads, "Downloads at the same &time", "max_concurrent_downloads",
                     {str(n): n for n in range(1, 5)},
                     "Two suits most people. More can make some sites slow you down.")
        self._check(downloads, "Download English &subtitles", "download_subtitles",
                    "Saved next to the video, or inside it when converting for Roku.")
        self._check(downloads, "Convert for &Roku", "roku_convert",
                    "Makes sure every video plays on a Roku. Most need no conversion; "
                    "the rest can take several minutes each.")

        difficult = self._group(layout, "Difficult sites")
        self._choice(difficult, "Browser &cookies", "cookies_from_browser", COOKIE_BROWSER_OPTIONS,
                     "Lets the app use your sign-in from this browser for videos that need an account. "
                     "Your sign-in goes only to the site you download from. Firefox works best; "
                     "on Windows, Chrome, Edge and Brave usually block this. Leave it on None "
                     "unless a download asks you to sign in.")
        self._check(difficult, "Show &browser when finding streams", "browser_resolver_visible",
                    "Some pages are opened in a hidden Chrome or Edge window to find the video. "
                    "Turn this on if a site asks you to prove you're human.")

        updates = self._group(layout, "Updates")
        self._check(updates, "Tell me when a new &version is available", "check_for_updates",
                    "Asks GitHub when the app starts. Nothing about you or your downloads is sent.")
        layout.addStretch(1)

        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        outer.addWidget(close)
        self.resize(620, 640)

    def _group(self, layout, title: str) -> QVBoxLayout:
        box = QGroupBox(title)
        inner = QVBoxLayout(box)
        layout.addWidget(box)
        return inner

    def _hint(self, layout, control: QWidget, text: str) -> None:
        if text:
            control.setAccessibleDescription(text)
            hint = QLabel(text)
            hint.setObjectName("muted")
            hint.setWordWrap(True)
            layout.addWidget(hint)

    def _check(self, layout, text: str, key: str, hint: str = "") -> None:
        box = QCheckBox(text)
        box.setChecked(bool(self._config.get(key)))
        box.toggled.connect(lambda value: self._store(key, value))
        layout.addWidget(box)
        self._hint(layout, box, hint)

    def _choice(self, layout, text: str, key: str, options: dict, hint: str = "") -> None:
        row = QHBoxLayout()
        label = QLabel(text)
        combo = QComboBox()
        combo.addItems(list(options))
        values = list(options.values())
        current = self._config.get(key)
        combo.setCurrentIndex(values.index(current) if current in values else 0)
        combo.currentIndexChanged.connect(lambda i: self._store(key, values[i]))
        label.setBuddy(combo)
        combo.setAccessibleName(text.replace("&", ""))
        row.addWidget(label)
        row.addWidget(combo)
        row.addStretch(1)
        layout.addLayout(row)
        self._hint(layout, combo, hint)

    def _store(self, key: str, value) -> None:
        self._config.set(key, value)
        self.changed.emit(key, value)


class LogDialog(QDialog):
    """What the app has been doing, for troubleshooting."""

    def __init__(self, parent, lines: deque):
        super().__init__(parent)
        self.setWindowTitle("Activity log")
        layout = QVBoxLayout(self)
        note = QLabel(
            "Useful when something goes wrong. It includes the links you downloaded, "
            "so read it before sending it to anyone.")
        note.setWordWrap(True)
        self._text = QPlainTextEdit("\n".join(lines))
        self._text.setReadOnly(True)
        self._text.setTabChangesFocus(True)
        self._text.setMaximumBlockCount(2000)
        self._text.setAccessibleName("Activity log")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        copy = buttons.addButton("&Copy all", QDialogButtonBox.ButtonRole.ActionRole)
        copy.clicked.connect(lambda: QApplication.clipboard().setText(redact_home(self._text.toPlainText())))
        folder = buttons.addButton("Open log &folder", QDialogButtonBox.ButtonRole.ActionRole)
        folder.clicked.connect(lambda: desktop.open_path(logs_dir()))
        buttons.rejected.connect(self.reject)
        layout.addWidget(note)
        layout.addWidget(self._text, 1)
        layout.addWidget(buttons)
        self.resize(760, 480)

    def append(self, line: str) -> None:
        self._text.appendPlainText(line)


class AboutDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("About and privacy")
        layout = QVBoxLayout(self)
        heading = QLabel(f"Video Downloader {VERSION}")
        heading.setObjectName("heading")
        text = QPlainTextEdit(
            "PRIVACY\n"
            "There are no accounts, ads or tracking. The app connects to the sites you download "
            "from and, unless you turn it off in Settings, to GitHub to look for a new version.\n\n"
            "Your settings and a short activity log, which includes the links you download, stay "
            f"on this computer in:\n{data_dir()}\n"
            "Delete that folder at any time to erase them.\n\n"
            "PLEASE NOTE\n"
            "Only download videos you have the right to download.\n\n"
            "BUILT WITH\n"
            "yt-dlp, FFmpeg, Qt (PySide6), Playwright, Node.js and curl_cffi. Their licences are "
            "in THIRD_PARTY_NOTICES.md, which comes with the app.\n\n"
            f"SOURCE CODE\nhttps://github.com/{REPO}")
        text.setReadOnly(True)
        text.setTabChangesFocus(True)
        text.setFrameShape(QFrame.Shape.NoFrame)
        text.setAccessibleName("About and privacy")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        licences = buttons.addButton("&Licences", QDialogButtonBox.ButtonRole.ActionRole)
        licences.clicked.connect(lambda: desktop.open_path(resource_dir() / "THIRD_PARTY_NOTICES.md"))
        buttons.rejected.connect(self.reject)
        layout.addWidget(heading)
        layout.addWidget(text, 1)
        layout.addWidget(buttons)
        self.resize(600, 480)
