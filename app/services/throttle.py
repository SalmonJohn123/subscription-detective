"""A simple per-user rate limit, kept in memory."""

from __future__ import annotations

import time
from collections import defaultdict, deque


class ScanThrottle:
    """At most `limit` attempts per user per `window` seconds (Gmail scans, online lookups)."""

    def __init__(self, limit: int = 5, window: float = 600):
        self.limit, self.window = limit, window
        self._attempts: dict[int, deque] = defaultdict(deque)

    def allow(self, user_id: int) -> bool:
        now = time.monotonic()
        attempts = self._attempts[user_id]
        while attempts and now - attempts[0] > self.window:
            attempts.popleft()
        if len(attempts) >= self.limit:
            return False
        attempts.append(now)
        return True
