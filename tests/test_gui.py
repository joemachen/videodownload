"""The window: accessibility guarantees and behaviour, without a display."""

import os
import queue
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QLineEdit, QPlainTextEdit, QWidget

from src import desktop, updates
from src.config import config_manager
from src.downloader.models import DownloadJob, DownloadStatus
from src.gui import theme
from src.gui.dialogs import AboutDialog, LogDialog, SettingsDialog
from src.gui.download_form import normalise_link
from src.gui.main_window import MainWindow
from src.gui.messages import clean_step, explain_error
from src.paths import redact_home

app = QApplication.instance() or QApplication([])


def contrast(a: str, b: str) -> float:
    def luminance(colour):
        parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b_ = [p / 12.92 if p <= 0.03928 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
        return 0.2126 * r + 0.7152 * g + 0.0722 * b_
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


class FakeManager:
    engine = mock.Mock()

    def __init__(self):
        self.jobs, self.cancelled, self.forgotten, self.active = [], [], [], False

    def add_job(self, **kw):
        job = DownloadJob(kw["url"], kw["quality"], kw["output_folder"], title=kw["url"], referer=kw["referer"])
        self.jobs.append(job)
        return job

    def cancel_job(self, job_id): self.cancelled.append(job_id)
    def cancel_all(self): pass
    def forget_job(self, job_id): self.forgotten.append(job_id)
    def has_active_jobs(self): return self.active
    def update_max_concurrent(self, n): pass


class WindowCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.object(config_manager, "_CONFIG_PATH", Path(tmp.name) / "config.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config = config_manager.ConfigManager()
        self.config.set("download_folder", tmp.name)
        self.manager, self.queue = FakeManager(), queue.Queue()
        theme.apply(app, "light", 100)
        self.window = MainWindow(self.config, self.manager, self.queue, queue.Queue(), True)
        self.window.show()
        self.window.activateWindow()
        app.processEvents()
        self.addCleanup(self.window.deleteLater)

    def add(self, text="https://example.com/v"):
        self.window.form.links.setPlainText(text)
        QTest.keyClick(self.window.form.links, Qt.Key.Key_Return)
        app.processEvents()
        return list(self.window.list.cards.values())

    def post(self, card, **msg):
        self.queue.put({"job_id": card.job.job_id, **msg})
        self.window._poll()


class AccessibilityTests(WindowCase):
    def assertNamed(self, root):
        for kind in (QAbstractButton, QComboBox, QLineEdit, QPlainTextEdit):
            for widget in root.findChildren(kind):
                if widget.focusPolicy() != Qt.FocusPolicy.NoFocus and not widget.objectName().startswith("qt_"):
                    name = widget.accessibleName() or (widget.text() if isinstance(widget, QAbstractButton) else "")
                    self.assertTrue(name, f"unnamed {widget}")

    def test_every_control_has_a_name(self):
        self.add()
        self.assertNamed(self.window)
        for dialog in (SettingsDialog(self.window, self.config), LogDialog(self.window, []), AboutDialog(self.window)):
            self.assertNamed(dialog)

    def test_colours_meet_wcag_aa(self):
        for c in (theme.LIGHT, theme.DARK):
            for back in ("window", "card"):
                for text in ("text", "muted", "accent", "success", "error", "warning"):
                    self.assertGreaterEqual(contrast(c[text], c[back]), 4.5, (text, back))
                self.assertGreaterEqual(contrast(c["border"], c[back]), 3.0)
            self.assertGreaterEqual(contrast(c["text"], c["hover"]), 4.5)
            self.assertGreaterEqual(contrast(c["on_accent"], c["accent"]), 4.5)
            self.assertGreaterEqual(contrast(c["on_accent"], c["accent_hover"]), 4.5)

    def test_tab_reaches_everything_and_never_gets_stuck(self):
        self.add()
        seen = []
        for _ in range(40):
            seen.append(app.focusWidget())
            QTest.keyClick(app.focusWidget(), Qt.Key.Key_Tab)
        form = self.window.form
        card = next(iter(self.window.list.cards.values()))
        for widget in (form.links, form.quality, form.folder, form.button, card, card._buttons["Cancel"]):
            self.assertIn(widget, seen)

    def test_explicit_theme_wins_over_the_system(self):
        for mode, colours in (("light", theme.LIGHT), ("dark", theme.DARK)):
            theme.apply(app, mode, 100)
            self.assertEqual(app.palette().window().color().name(), colours["window"])

    def test_card_says_what_state_it_is_in(self):
        card = self.add()[0]
        self.post(card, type="title", title="My clip")
        self.post(card, type="error", message="ERROR: Private video")
        self.post(card, type="status", status=DownloadStatus.ERROR)
        self.assertEqual(card.accessibleName(), "My clip. Failed. This video is private.")

    def test_focus_survives_finish_and_removal(self):
        first, second = self.add("https://a.com/1 https://a.com/2")
        first._buttons["Cancel"].setFocus()
        self.post(first, type="status", status=DownloadStatus.COMPLETE)
        self.assertIs(app.focusWidget(), first)
        first._buttons["Remove from list"].setFocus()
        first._buttons["Remove from list"].click()
        self.assertIs(app.focusWidget(), second)

    def test_window_still_fits_a_small_screen_at_the_largest_text(self):
        self.config.set("text_scale", 175)
        self.window.apply_theme()
        app.processEvents()
        self.window.resize(600, 540)
        app.processEvents()
        self.assertEqual((self.window.width(), self.window.height()), (600, 540))


class BehaviourTests(WindowCase):
    def test_links(self):
        self.assertEqual(normalise_link("youtube.com/watch?v=a"), "https://youtube.com/watch?v=a")
        self.assertEqual(normalise_link("https://x.com/1"), "https://x.com/1")
        for bad in ("hello", "file:///etc/passwd", "javascript:alert(1)", "https://", "C:/x", "https://[bad"):
            self.assertEqual(normalise_link(bad), "", bad)

    def test_enter_queues_each_link_once(self):
        self.add("https://a.com/1\nhttps://a.com/2 https://a.com/1")
        self.assertEqual([j.url for j in self.manager.jobs], ["https://a.com/1", "https://a.com/2"])
        self.assertEqual(self.window.form.links.toPlainText(), "")

    def test_a_bad_link_queues_nothing_and_keeps_the_text(self):
        self.add("https://a.com/1 oops")
        self.assertEqual(self.manager.jobs, [])
        self.assertIn("oops", self.window.form._problem.text())
        self.assertIn("a.com", self.window.form.links.toPlainText())

    def test_progress_then_finish(self):
        card = self.add()[0]
        self.post(card, type="status", status=DownloadStatus.DOWNLOADING)
        self.post(card, type="progress", pct=42.0, speed="1.0 MB/s", eta="approx. 45s")
        self.assertEqual(card._bar.value(), 42)
        self.assertIn("45s left", card._detail_label.text())
        self.post(card, type="status", status=DownloadStatus.COMPLETE, title="Done")
        self.assertTrue(card._buttons["Play"].isVisible())
        self.window.list.clear_finished()
        self.assertEqual(self.window.list.cards, {})
        self.assertEqual(self.manager.forgotten, [card.job.job_id])

    def test_retry_replaces_the_card(self):
        card = self.add()[0]
        self.post(card, type="status", status=DownloadStatus.ERROR)
        card._buttons["Try again"].click()
        self.assertEqual(len(self.window.list.cards), 1)
        self.assertEqual(len(self.manager.jobs), 2)

    def test_only_media_is_ever_opened(self):
        with mock.patch.object(desktop, "open_path") as opened, mock.patch.object(desktop, "reveal") as shown:
            desktop.open_media(Path("a.mp4"))
            opened.assert_called_once()
            desktop.open_media(Path("a.exe"))
            opened.assert_called_once()
            shown.assert_called_once()

    def test_messages(self):
        self.assertEqual(explain_error("ERROR: [x] 1: Video unavailable")[0], "This video doesn't exist or was removed.")
        self.assertEqual(explain_error("ERROR: Unsupported URL: x\n\nTip: do this.")[1], "Tip: do this.")
        self.assertIn("odd thing", explain_error("ERROR: odd thing")[1])
        self.assertEqual(clean_step("🔍  Fetching page"), "Fetching page")

    def test_home_folder_is_redacted(self):
        self.assertEqual(redact_home(f"saved {Path.home()}!"), "saved ~!")

    def test_versions(self):
        self.assertTrue(updates.is_newer("v2026.12.22.1", "2026.12.22"))
        self.assertFalse(updates.is_newer("v2026.12.22", "2026.12.22"))
        self.assertFalse(updates.is_newer("v2026.12.22", "dev"))
        self.assertFalse(updates.is_newer("<script>", "2026.12.22"))


if __name__ == "__main__":
    unittest.main()
