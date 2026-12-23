import logging
import queue
import threading
import time
from typing import Optional

from src.downloader.converter import RokuConverter
from src.downloader.engine import DownloadEngine
from src.downloader.models import DownloadJob, DownloadStatus
from src.downloader.worker import DownloadWorker

logger = logging.getLogger(__name__)


class DownloadQueueManager:
    """Manages the download job list and worker threads.

    At most `max_concurrent` jobs download at once; the rest wait in `_pending`
    and start as slots free up. The limit is a plain count guarded by `_lock`,
    so it can be changed while jobs are running. A job gives its slot back as
    soon as its download finishes — the Roku conversion that may follow runs
    on the same worker thread but no longer counts against the limit.
    """

    def __init__(
        self,
        engine: DownloadEngine,
        update_queue: queue.Queue,
        max_concurrent: int = 2,
        converter: Optional[RokuConverter] = None,
    ) -> None:
        self._engine = engine
        self._update_queue = update_queue
        self._converter = converter
        self._max_concurrent = max(1, int(max_concurrent))

        self._jobs: dict[str, DownloadJob] = {}           # job_id → DownloadJob
        self._cancel_events: dict[str, threading.Event] = {}
        self._pending: list[str] = []                      # job_ids waiting for a slot
        self._workers: dict[str, DownloadWorker] = {}      # job_id → live worker
        self._downloading: set[str] = set()                # job_ids holding a slot
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def engine(self) -> DownloadEngine:
        return self._engine

    def add_job(
        self,
        url: str,
        quality: str,
        output_folder: str,
        roku_convert: bool = False,
        download_subtitles: bool = False,
        referer: str = "",
    ) -> DownloadJob:
        job = DownloadJob(
            url=url,
            quality=quality,
            output_folder=output_folder,
            title=url,   # shown until the real title is known
            roku_convert=roku_convert,
            download_subtitles=download_subtitles,
            referer=referer,
        )
        cancel_event = threading.Event()

        with self._lock:
            self._jobs[job.job_id] = job
            self._cancel_events[job.job_id] = cancel_event
            self._pending.append(job.job_id)

        logger.info("Job queued: %s [%s]", url, job.job_id[:8])
        self._try_start_next()
        return job

    def cancel_job(self, job_id: str) -> None:
        with self._lock:
            event = self._cancel_events.get(job_id)
            job = self._jobs.get(job_id)
            # A job still waiting for a slot has no worker to report back, so
            # it is cancelled here. A running job is cancelled by its worker,
            # which posts CANCELLED once it has actually stopped.
            was_pending = job_id in self._pending
            if was_pending:
                self._pending.remove(job_id)

        if event:
            event.set()
        if was_pending:
            if job:
                job.status = DownloadStatus.CANCELLED
            self._update_queue.put_nowait({
                "type": "status",
                "job_id": job_id,
                "status": DownloadStatus.CANCELLED,
            })
        logger.info("Cancel requested: %s", job_id[:8])

    def cancel_all(self) -> None:
        with self._lock:
            job_ids = list(self._pending) + list(self._workers.keys())
        for jid in job_ids:
            self.cancel_job(jid)

    def forget_job(self, job_id: str) -> None:
        """Drop a finished job's bookkeeping (its row was removed from the list)."""
        with self._lock:
            if job_id in self._pending or job_id in self._workers:
                return
            self._jobs.pop(job_id, None)
            self._cancel_events.pop(job_id, None)

    def has_active_jobs(self) -> bool:
        """True if anything is queued or running."""
        with self._lock:
            return bool(self._pending or self._workers)

    def wait_for_workers(self, timeout: float) -> None:
        """Block up to `timeout` seconds for running workers to stop."""
        deadline = time.monotonic() + timeout
        with self._lock:
            workers = list(self._workers.values())
        for worker in workers:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            worker.join(remaining)

    def update_max_concurrent(self, value: int) -> None:
        """Change the concurrency limit.

        Raising it starts waiting jobs at once; lowering it lets running jobs
        finish and simply starts no new one until the count is under the limit.
        """
        with self._lock:
            self._max_concurrent = max(1, int(value))
        self._try_start_next()

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _try_start_next(self) -> None:
        """Start pending jobs until the queue is empty or every slot is used."""
        while True:
            with self._lock:
                if not self._pending or len(self._downloading) >= self._max_concurrent:
                    return
                job_id = self._pending.pop(0)
                job = self._jobs[job_id]
                worker = DownloadWorker(
                    job=job,
                    engine=self._engine,
                    update_queue=self._update_queue,
                    cancel_event=self._cancel_events[job_id],
                    converter=self._converter,
                    on_done=lambda jid=job_id: self._on_worker_done(jid),
                    on_download_done=lambda jid=job_id: self._on_download_done(jid),
                )
                self._workers[job_id] = worker
                self._downloading.add(job_id)

            worker.start()
            logger.debug("Worker started for job %s", job_id[:8])

    def _on_download_done(self, job_id: str) -> None:
        """Called by a worker moving on to conversion: free its download slot."""
        with self._lock:
            self._downloading.discard(job_id)
        self._try_start_next()

    def _on_worker_done(self, job_id: str) -> None:
        """Called on the worker's own thread as it exits."""
        with self._lock:
            self._workers.pop(job_id, None)
            self._downloading.discard(job_id)
        self._try_start_next()
