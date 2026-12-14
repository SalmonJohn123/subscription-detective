"""
Google scans run in the background, so a long (thorough) scan never hits a browser's
time limit for one page. The page shows progress and turns into the results when done.

Jobs live in memory only: one per user, thrown away once the results are shown or
after KEEP_MINUTES. Like the rest of the email scan, nothing is written to disk.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from app.services.gmail_api import SearchStats
from app.services.scan_review import ScanReview

KEEP_MINUTES = 30


@dataclass
class ScanJob:
    days: int
    detail: str                       # "standard" or "thorough"
    stats: SearchStats = field(default_factory=SearchStats)
    started: float = field(default_factory=time.monotonic)
    finished_at: float | None = None
    finished: bool = False
    result: ScanReview | None = None
    error: str = ""
    status_code: int = 200

    @property
    def seconds(self) -> int:
        return int(time.monotonic() - self.started)


def _in_a_thread(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="gmail-scan", daemon=True).start()


class ScanJobs:
    def __init__(self, runner: Callable[[Callable[[], None]], None] = _in_a_thread):
        self.runner = runner          # tests run the work straight away instead
        self._jobs: dict[int, ScanJob] = {}
        self._lock = threading.Lock()

    def get(self, user_id: int) -> ScanJob | None:
        with self._lock:
            job = self._jobs.get(user_id)
            if job and job.finished_at is not None and time.monotonic() - job.finished_at > KEEP_MINUTES * 60:
                del self._jobs[user_id]
                return None
            return job

    def running(self, user_id: int) -> bool:
        job = self.get(user_id)
        return job is not None and not job.finished

    def start(self, user_id: int, job: ScanJob, work: Callable[[ScanJob], None]) -> ScanJob:
        with self._lock:
            self._jobs[user_id] = job

        def run():
            try:
                work(job)
            finally:
                job.finished_at = time.monotonic()
                job.finished = True

        self.runner(run)
        return job

    def pop_finished(self, user_id: int) -> ScanJob | None:
        with self._lock:
            job = self._jobs.get(user_id)
            if job and job.finished:
                return self._jobs.pop(user_id)
            return None
