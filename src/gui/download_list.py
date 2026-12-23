"""The list of downloads: one card per job."""

from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from src import desktop
from src.downloader.models import DownloadJob, DownloadStatus
from src.gui import theme
from src.gui.announce import announce
from src.gui.messages import clean_step, explain_error

# status → (symbol, wording, tone). Never colour alone.
_LOOK = {
    DownloadStatus.QUEUED: ("•", "Waiting", "muted"),
    DownloadStatus.DOWNLOADING: ("↓", "Downloading", "active"),
    DownloadStatus.PROCESSING: ("↓", "Finishing up", "active"),
    DownloadStatus.CONVERTING: ("⟳", "Converting for Roku", "active"),
    DownloadStatus.COMPLETE: ("✓", "Finished", "success"),
    DownloadStatus.CANCELLED: ("–", "Cancelled", "muted"),
    DownloadStatus.ERROR: ("✕", "Failed", "error"),
}
FINISHED = (DownloadStatus.COMPLETE, DownloadStatus.CANCELLED, DownloadStatus.ERROR)


class DownloadCard(QFrame):
    def __init__(self, job: DownloadJob, on_cancel, on_retry, on_remove):
        super().__init__()
        self.job = job
        self.status = DownloadStatus.QUEUED
        self._title = job.title
        self._file = ""
        self._error = ""
        self.setObjectName("card")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        layout = QVBoxLayout(self)
        self._title_label = QLabel()
        self._title_label.setObjectName("title")
        self._title_label.setTextFormat(Qt.TextFormat.PlainText)   # titles come from websites
        self._title_label.setWordWrap(True)
        layout.addWidget(self._title_label)

        self._bar = QProgressBar()
        self._bar.setTextVisible(False)
        self._bar.setMaximumHeight(12)
        self._bar.setRange(0, 100)
        layout.addWidget(self._bar)

        row = QHBoxLayout()
        self._status_label = QLabel()
        self._detail_label = QLabel()
        self._detail_label.setObjectName("muted")
        self._detail_label.setTextFormat(Qt.TextFormat.PlainText)
        self._detail_label.setWordWrap(True)
        row.addWidget(self._status_label)
        row.addWidget(self._detail_label, 1)
        layout.addLayout(row)

        self._error_label = QLabel()
        self._error_label.setTextFormat(Qt.TextFormat.PlainText)
        self._error_label.setWordWrap(True)
        self._error_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._error_label.hide()
        layout.addWidget(self._error_label)

        buttons = QHBoxLayout()
        self._buttons = {
            "Cancel": self._button("Cancel", lambda: on_cancel(job.job_id)),
            "Play": self._button("Play", self._play),
            "Show in folder": self._button("Show in folder", self._reveal),
            "Try again": self._button("Try again", lambda: on_retry(self.job)),
            "Remove from list": self._button("Remove from list", lambda: on_remove(job.job_id)),
        }
        for button in self._buttons.values():
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self._refresh()

    def _button(self, text: str, action) -> QPushButton:
        button = QPushButton(text)
        button.clicked.connect(action)
        return button

    @property
    def is_finished(self) -> bool:
        return self.status in FINISHED

    @property
    def title(self) -> str:
        return self._title

    def set_title(self, title: str) -> None:
        self._title = title
        self._refresh()

    def set_file(self, path: str) -> None:
        self._file = path

    def set_step(self, text: str) -> None:
        self._detail_label.setText(clean_step(text))

    def set_progress(self, percent: float, speed: str, eta: str) -> None:
        if percent < 0:
            self._bar.setRange(0, 0)
            self._detail_label.setText(eta)
            return
        self._bar.setRange(0, 100)
        self._bar.setValue(int(percent))
        left = f"{eta.removeprefix('approx. ')} left" if eta else ""
        self._detail_label.setText("  ·  ".join(p for p in (f"{percent:.0f}%", speed, left) if p))

    def set_error(self, message: str) -> None:
        headline, detail = explain_error(message)
        self._error = headline
        self._error_label.setText(f"{headline}\n{detail}" if detail else headline)
        self._error_label.show()

    def set_status(self, status: DownloadStatus) -> None:
        if status == self.status:
            return
        self.status = status
        busy = status == DownloadStatus.PROCESSING
        self._bar.setRange(0, 0 if busy else 100)
        if status in (DownloadStatus.CONVERTING, DownloadStatus.PROCESSING):
            self._bar.setValue(0)
            self._detail_label.clear()
        if self.is_finished:
            self._detail_label.clear()
            self._bar.hide()
        self._refresh()

    def _refresh(self) -> None:
        symbol, wording, tone = _LOOK[self.status]
        self._title_label.setText(self._title)
        self._status_label.setText(f"{symbol} {wording}")
        theme.set_tone(self._status_label, tone)
        summary = f"{self._title}. {wording}."
        self.setAccessibleName(f"{summary} {self._error}" if self._error else summary)
        self._bar.setAccessibleName(f"Progress of {self._title}")

        had_focus = any(b.hasFocus() for b in self._buttons.values())
        visible = {
            "Cancel": not self.is_finished,
            "Play": self.status == DownloadStatus.COMPLETE,
            "Show in folder": self.status == DownloadStatus.COMPLETE,
            "Try again": self.status in (DownloadStatus.ERROR, DownloadStatus.CANCELLED),
            "Remove from list": self.is_finished,
        }
        for name, button in self._buttons.items():
            button.setAccessibleName(f"{name}: {self._title}")
            button.setVisible(visible[name])
        # The focused button may just have disappeared; don't lose the user's place.
        if had_focus and not any(b.hasFocus() for b in self._buttons.values()):
            self.setFocus()

    def _existing_file(self) -> Path | None:
        path = Path(self._file) if self._file else None
        return path if path and path.is_file() else None

    def _play(self) -> None:
        file = self._existing_file()
        if file:
            desktop.open_media(file)
        else:
            self._file_missing()

    def _reveal(self) -> None:
        file = self._existing_file()
        if file:
            desktop.reveal(file)
        else:
            self._file_missing()

    def _file_missing(self) -> None:
        text = "The file has been moved or deleted."
        self._detail_label.setText(text)
        announce(self, text, urgent=True)


class DownloadList(QWidget):
    def __init__(self, on_cancel: Callable, on_retry: Callable, on_removed: Callable, focus_fallback: QWidget):
        super().__init__()
        self._on_cancel, self._on_retry, self._on_removed = on_cancel, on_retry, on_removed
        self._focus_fallback = focus_fallback
        self.cards: dict[str, DownloadCard] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        heading = QLabel("Downloads")
        heading.setObjectName("heading")
        self.clear_button = QPushButton("Clear &finished")
        self.clear_button.setAccessibleDescription("Removes finished downloads from this list. Files are kept.")
        self.clear_button.clicked.connect(self.clear_finished)
        header.addWidget(heading, 1)
        header.addWidget(self.clear_button)
        layout.addLayout(header)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setMinimumHeight(150)
        self._scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._scroll.setAccessibleName("Downloads")
        body = QWidget()
        body.setObjectName("listBody")
        self._body = QVBoxLayout(body)
        self._empty = QLabel("Nothing here yet. Paste a link above to start.")
        self._empty.setObjectName("muted")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.setWordWrap(True)
        self._body.addWidget(self._empty)
        self._body.addStretch(1)
        self._scroll.setWidget(body)
        layout.addWidget(self._scroll, 1)
        self._refresh()

    def add(self, job: DownloadJob) -> DownloadCard:
        card = DownloadCard(job, self._on_cancel, self._on_retry, self.remove)
        self.cards[job.job_id] = card
        self._body.insertWidget(self._body.count() - 1, card)
        self._refresh()
        QTimer.singleShot(0, lambda: self._scroll.ensureWidgetVisible(card) if job.job_id in self.cards else None)
        return card

    def remove(self, job_id: str) -> None:
        card = self.cards.get(job_id)
        if card is None or not card.is_finished:
            return
        ids = list(self.cards)
        index = ids.index(job_id)
        had_focus = card.isAncestorOf(self.focusWidget()) if self.focusWidget() else False
        del self.cards[job_id]
        self._body.removeWidget(card)
        card.hide()
        card.deleteLater()
        if had_focus:
            rest = list(self.cards.values())
            (rest[min(index, len(rest) - 1)] if rest else self._focus_fallback).setFocus()
        self._refresh()
        self._on_removed(job_id)

    def clear_finished(self) -> None:
        for job_id in [j for j, card in self.cards.items() if card.is_finished]:
            self.remove(job_id)
        if not self.clear_button.isEnabled():
            self._focus_fallback.setFocus()

    def refresh(self) -> None:
        self._refresh()

    def _refresh(self) -> None:
        self._empty.setVisible(not self.cards)
        self.clear_button.setEnabled(any(c.is_finished for c in self.cards.values()))
