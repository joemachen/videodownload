import logging
import queue


class GUILogHandler(logging.Handler):
    """A logging handler that enqueues formatted records for the GUI log panel.

    Worker threads must never touch the GUI directly. This handler puts
    formatted strings onto a thread-safe queue; the main thread drains
    it on a timer and appends to the LogPanel widget.
    """

    def __init__(self, log_queue: queue.Queue) -> None:
        super().__init__()
        self._queue = log_queue
        fmt = logging.Formatter(
            "%(asctime)s  %(levelname)-8s  %(message)s",
            datefmt="%H:%M:%S",
        )
        self.setFormatter(fmt)
        self.setLevel(logging.INFO)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            self._queue.put_nowait(msg)
        except Exception:
            self.handleError(record)
