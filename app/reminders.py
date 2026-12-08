"""
Run the reminder job once, for every user, then exit:

    .venv/Scripts/python.exe -m app.reminders     (Windows)
    .venv/bin/python -m app.reminders             (macOS)

The web server already does this every hour while it runs. This command is for when
it should happen without the server: Windows Task Scheduler, cron, or a hosting
platform's scheduled job. Running it twice is harmless (nothing is sent twice).
"""

from __future__ import annotations

from datetime import date

from app.config import load_settings
from app.db import init_db, make_engine, make_session_factory
from app.services.mailer import make_mailer
from app.services.notifications import run_all


def main() -> int:
    settings = load_settings()
    engine = make_engine(settings.database_url)
    init_db(engine)
    mailer = make_mailer(settings)
    report = run_all(make_session_factory(engine), date.today(), mailer, settings.base_url)
    print(f"Checked {report.users} user(s): {report.created} new reminder(s), {report.emailed} emailed.")
    print(mailer.description)
    for problem in report.errors:
        print("Problem:", problem)
    engine.dispose()
    return 1 if report.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
