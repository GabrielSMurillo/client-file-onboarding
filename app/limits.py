"""A request limit per visitor for the public demo.

Counts live in memory, which is exact only because the service runs at most one instance.
"""

import os
import threading
import time
from collections import Counter

from fastapi import Request

WINDOW_SECONDS = 60


class RateLimiter:
    def __init__(self, reads: int, writes: int, clock=time.monotonic):
        self._limits = {"read": reads, "write": writes}
        self._clock = clock
        self._lock = threading.Lock()
        self._window = None
        self._counts: Counter = Counter()

    def allow(self, visitor: str, kind: str) -> bool:
        window = int(self._clock() // WINDOW_SECONDS)
        with self._lock:
            if window != self._window:
                # Starting over each minute also bounds the memory used.
                self._window, self._counts = window, Counter()
            self._counts[visitor, kind] += 1
            return self._counts[visitor, kind] <= self._limits[kind]


def visitor_address(request: Request) -> str:
    """The caller's address. On Cloud Run only the last forwarded entry can be trusted."""
    forwarded = request.headers.get("x-forwarded-for")
    if os.getenv("K_SERVICE") and forwarded:
        return forwarded.rpartition(",")[2].strip()
    return request.client.host if request.client else "unknown"
