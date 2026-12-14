"""
Google scans run in the background, so a long (thorough) scan never hits a browser's
time limit for one page. The page shows progress and turns into the results when done.

Jobs live in memory only: one per user, thrown away once the results are shown or
after KEEP_MINUTES. Like the rest of the email scan, nothing is written to disk.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta

from app.models import User
from app.services import gmail_api, skipped_senders
from app.services.gmail_api import SearchStats
from app.services.scan_review import ScanReview, review

KEEP_MINUTES = 30
# Every Google scan reads the last year, thoroughly (see gmail_api.THOROUGH for the request budget)
SCAN_DAYS = 365

log = logging.getLogger(__name__)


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


def start_gmail_scan(app, user_id: int, client: gmail_api.GoogleClient, code: str, redirect_uri: str,
                     today: date) -> ScanJob:
    """Start the background scan for a Google sign-in (the web page and the iPhone app both use it):
    sign in with the code, read Gmail (with the AI model's follow-up searches), review the emails.
    The AI check starts on each email as soon as it is downloaded (Gmail's quota makes
    downloading slow), so most answers are ready when the download is done."""
    days, limits = SCAN_DAYS, gmail_api.THOROUGH

    def work(job: ScanJob) -> None:
        checker = app.state.ai_checker
        early = None
        try:
            with app.state.session_factory() as session:
                owner = session.get(User, user_id)
                skip = skipped_senders.skip_set(session, owner)
                early = checker.early(skip) if checker else None
                messages, search = gmail_api.scan_gmail(client, code, redirect_uri, today - timedelta(days=days),
                                                        today, skip, limits, job.stats,
                                                        planner=checker.plan_searches if checker else None,
                                                        on_message=early.add if early else None)
                job.result = review(session, owner, messages, today, days, checker, search, skip,
                                    progress=job.stats, early=early)
        except gmail_api.GmailError as problem:
            job.error, job.status_code = str(problem), 400
        except Exception:
            log.exception("Gmail scan failed")
            job.error, job.status_code = "The scan stopped unexpectedly. Please try again.", 500
        finally:
            if early is not None:
                early.close()               # a failed scan: drop questions not asked yet

    return app.state.scan_jobs.start(user_id, ScanJob(days=days, detail="thorough"), work)


def fail_scan(app, user_id: int, message: str, status_code: int = 400) -> ScanJob:
    """A scan that could not start (e.g. the sign-in was cancelled in the iPhone app): its
    progress shows the problem, like a scan that failed."""
    def work(job: ScanJob) -> None:
        job.error, job.status_code = message, status_code
    return app.state.scan_jobs.start(user_id, ScanJob(days=SCAN_DAYS, detail="thorough"), work)
