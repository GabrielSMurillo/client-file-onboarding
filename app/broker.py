"""At-least-once delivery with retries and a dead-letter handler.

This in-process broker has the contract of a managed queue: a message can arrive more than
once, and after MAX_ATTEMPTS failures it goes to the dead-letter handler. Messages waiting in
memory are lost on restart, so a deployment needs a durable broker behind the same interface.
"""

import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 4


class LocalBroker:
    def __init__(
        self,
        handle: Callable[[str, int], None],
        dead_letter: Callable[[str, str], None],
        base_delay: float = 1.0,
    ):
        self._handle = handle
        self._dead_letter = dead_letter
        self._base_delay = base_delay
        self._pool = ThreadPoolExecutor(max_workers=4)
        self._closed = threading.Event()

    def publish(self, file_id: str) -> None:
        self._pool.submit(self._deliver, file_id)

    def _deliver(self, file_id: str) -> None:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                return self._handle(file_id, attempt)
            except Exception as error:
                log.warning("file=%s attempt=%d failed: %s", file_id, attempt, error)
                last = str(error)
            if attempt < MAX_ATTEMPTS and self._closed.wait(self._base_delay * 2 ** (attempt - 1)):
                return None
        try:
            self._dead_letter(file_id, last)
        except Exception:
            log.exception("file=%s could not be dead-lettered", file_id)

    def close(self) -> None:
        self._closed.set()
        self._pool.shutdown(cancel_futures=True)
