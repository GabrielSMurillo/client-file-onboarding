"""At-least-once delivery with retries and a dead-letter handler.

Both brokers share one contract: a message can arrive more than once, and after MAX_ATTEMPTS
failures it goes to the dead-letter handler. LocalBroker runs in this process and loses waiting
messages on restart. PubSubBroker only publishes: Pub/Sub keeps the message, calls the push
endpoints in app/push.py, waits between attempts and forwards dead letters.
"""

import base64
import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import google.auth
from google.auth.transport.requests import AuthorizedSession
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 5  # The lowest limit Pub/Sub accepts. infra/pubsub.tf uses the same number.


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


class PubSubBroker:
    """Publish through the REST API, which starts faster than the gRPC client library."""

    def __init__(self, topic: str, session=None):
        self._url = f"https://pubsub.googleapis.com/v1/{topic}:publish"
        self._session = session or _google_session()

    def publish(self, file_id: str) -> None:
        data = base64.b64encode(file_id.encode()).decode()
        response = self._session.post(self._url, json={"messages": [{"data": data}]}, timeout=10)
        response.raise_for_status()

    def close(self) -> None:
        self._session.close()


def _google_session() -> AuthorizedSession:
    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/pubsub"])
    session = AuthorizedSession(credentials)
    # A repeated publish is safe: a second delivery of the same file changes nothing.
    retry = Retry(
        total=3, backoff_factor=0.2, status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=None,
    )  # fmt: skip
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session
