"""Concurrency limit, cancellation and slot handling of DownloadQueueManager."""

import queue
import threading
import time
import unittest

from src.downloader.models import DownloadStatus
from src.downloader.queue_manager import DownloadQueueManager


class FakeEngine:
    """Stands in for DownloadEngine: 'downloads' until released or cancelled."""

    has_cookie_source = False
    browser_visible = False

    def __init__(self, hold: bool = True):
        self.running = 0
        self.peak = 0
        self.started: list[str] = []
        self.release = threading.Event()
        if not hold:
            self.release.set()
        self._lock = threading.Lock()

    def download(self, job, progress_hook, postprocessor_hook, status_hook=None, cancel_event=None):
        with self._lock:
            self.running += 1
            self.peak = max(self.peak, self.running)
            self.started.append(job.url)
        try:
            job.title = "Title of " + job.url
            status_hook("working")
            while not self.release.is_set():
                progress_hook({"status": "downloading", "downloaded_bytes": 1, "total_bytes": 10})
                time.sleep(0.01)
            postprocessor_hook({"status": "finished", "info_dict": {"id": job.url, "filepath": job.url}})
        finally:
            with self._lock:
                self.running -= 1


class SlowConverter:
    def __init__(self):
        self.go = threading.Event()
        self.active = 0

    def convert(self, job, input_path, subtitle_path, progress_cb, cancel_event):
        self.active += 1
        self.go.wait(5)
        return input_path

    def kill_all(self):
        pass


def wait_until(predicate, timeout: float = 3.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def drain(q: queue.Queue) -> list[dict]:
    out = []
    while True:
        try:
            out.append(q.get_nowait())
        except queue.Empty:
            return out


class QueueManagerTests(unittest.TestCase):
    def setUp(self):
        self.engine = FakeEngine()
        self.q: queue.Queue = queue.Queue()
        self.qm = DownloadQueueManager(self.engine, self.q, max_concurrent=1)
        self.addCleanup(self._shutdown)

    def _shutdown(self):
        self.qm.cancel_all()
        self.engine.release.set()
        self.qm.wait_for_workers(3)

    def add(self, n: int):
        return [self.qm.add_job(f"u{i}", "Best", "out") for i in range(n)]

    def test_limit_is_respected(self):
        self.add(4)
        self.assertTrue(wait_until(lambda: self.engine.running == 1))
        time.sleep(0.1)
        self.assertEqual(self.engine.peak, 1)

    def test_resetting_limit_does_not_leak_slots(self):
        self.add(4)
        wait_until(lambda: self.engine.running == 1)
        for _ in range(5):
            self.qm.update_max_concurrent(1)
        time.sleep(0.1)
        self.assertEqual(self.engine.peak, 1)

    def test_raising_limit_starts_waiting_jobs(self):
        self.add(4)
        wait_until(lambda: self.engine.running == 1)
        self.qm.update_max_concurrent(3)
        self.assertTrue(wait_until(lambda: self.engine.running == 3))

    def test_new_job_shows_url_until_title_known(self):
        job = self.qm.add_job("https://example.com/v", "Best", "out")
        self.assertTrue(wait_until(lambda: job.title.startswith("Title of")))
        msgs = drain(self.q)
        self.assertIn("step", {m["type"] for m in msgs})
        titles = [m["title"] for m in msgs if m["type"] == "title"]
        self.assertEqual(titles, ["Title of https://example.com/v"])

    def test_cancel_pending_job_is_immediate(self):
        jobs = self.add(2)
        wait_until(lambda: self.engine.running == 1)
        drain(self.q)
        self.qm.cancel_job(jobs[1].job_id)
        statuses = [m["status"] for m in drain(self.q) if m["type"] == "status"]
        self.assertEqual(statuses, [DownloadStatus.CANCELLED])
        self.assertNotIn("u1", self.engine.started)

    def test_cancel_running_job_is_reported_by_its_worker(self):
        job = self.add(1)[0]
        wait_until(lambda: self.engine.running == 1)
        self.qm.cancel_job(job.job_id)
        self.assertTrue(wait_until(lambda: job.status == DownloadStatus.CANCELLED))
        self.assertTrue(wait_until(lambda: self.engine.running == 0))
        cancelled = [m for m in drain(self.q)
                     if m["type"] == "status" and m["status"] == DownloadStatus.CANCELLED]
        self.assertEqual(len(cancelled), 1)

    def test_cancel_all_and_wait(self):
        self.add(3)
        wait_until(lambda: self.engine.running == 1)
        self.assertTrue(self.qm.has_active_jobs())
        self.qm.cancel_all()
        self.qm.wait_for_workers(3)
        self.assertFalse(self.qm.has_active_jobs())

    def test_forget_job_only_when_finished(self):
        job = self.add(1)[0]
        wait_until(lambda: self.engine.running == 1)
        self.qm.forget_job(job.job_id)
        self.assertIn(job.job_id, self.qm._jobs)
        self.qm.cancel_job(job.job_id)
        self.qm.wait_for_workers(3)
        self.qm.forget_job(job.job_id)
        self.assertNotIn(job.job_id, self.qm._jobs)


class ConversionSlotTests(unittest.TestCase):
    def test_download_slot_is_freed_during_conversion(self):
        engine, converter, q = FakeEngine(hold=False), SlowConverter(), queue.Queue()
        qm = DownloadQueueManager(engine, q, max_concurrent=1, converter=converter)
        for i in range(3):
            qm.add_job(f"u{i}", "Best", "out", roku_convert=True)
        # With a limit of 1, all three downloads still run, because each job
        # hands its slot back when it moves on to conversion.
        self.assertTrue(wait_until(lambda: converter.active == 3))
        self.assertEqual(len(engine.started), 3)
        converter.go.set()
        qm.wait_for_workers(3)
        self.assertFalse(qm.has_active_jobs())

    def test_audio_only_is_never_converted(self):
        engine, converter, q = FakeEngine(hold=False), SlowConverter(), queue.Queue()
        qm = DownloadQueueManager(engine, q, max_concurrent=1, converter=converter)
        job = qm.add_job("u", "Audio Only", "out", roku_convert=True)
        self.assertTrue(wait_until(lambda: job.status == DownloadStatus.COMPLETE))
        self.assertEqual(converter.active, 0)


if __name__ == "__main__":
    unittest.main()
