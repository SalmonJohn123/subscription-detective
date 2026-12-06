# Subscription Detective

A small web app for tracking recurring subscriptions: what you pay per month
and per year, which renewals are coming up, and how much you could save.

It grew out of a CS 5001 terminal project; the original billing, validation
and category logic now lives in `app/core/` and powers a FastAPI web app.

## Status

| Phase | What | State |
|---|---|---|
| 1 | Project skeleton, database, core logic, home page | Done |
| 2 | Sign-in, multiple users, manage subscriptions | Next |
| 3 | Renewals, calendar, budget, charts | Planned |
| 4 | CSV import / export | Planned |
| 5 | Email scan API (last 30 days) | Planned |

## Getting started (Windows, PowerShell)

Requires Python 3.11 or newer.

```powershell
# 1. Create a virtual environment (an isolated place for this project's packages)
py -m venv .venv

# 2. Install the app plus the test tools
.venv\Scripts\python.exe -m pip install -e ".[dev]"

# 3. Start the development server (--reload restarts it when code changes)
.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

Then open:

- http://127.0.0.1:8000 — the web app
- http://127.0.0.1:8000/docs — interactive API documentation (try requests in the browser)

Stop the server with `Ctrl+C`.

## Running the tests

```powershell
.venv\Scripts\python.exe -m pytest
```

Each test gets its own temporary database, so tests never touch your real data.

## Project layout

```
app/
  core/          Plain-Python business rules (no web, no database)
    billing.py     costs per cycle, due-date arithmetic
    analytics.py   totals, categories, upcoming payments, budget, cash flow
    categories.py  standard categories and auto-detection of known services
    validation.py  input checks shared by forms, API and importers
    samples.py     the six benchmark subscriptions
  api/           JSON endpoints (listed at /docs)
  web/           HTML pages and template helpers
  templates/     Jinja2 page templates
  static/        CSS
  models.py      database tables (SQLAlchemy)
  db.py          database connection
  config.py      settings
  main.py        creates the FastAPI app
tests/           pytest test suite
instance/        local database and secret key (created on first run, not in Git)
```

## Design notes

- **Money is exact.** Amounts are `Decimal` in Python and whole cents (integers)
  in the database, so there are no floating-point rounding errors.
- **Core logic has no dependencies.** `app/core` knows nothing about FastAPI or
  SQLAlchemy, so it is easy to test and reused by every part of the app.
- **Due dates do not drift.** A plan billed on the 31st is charged on the last
  day of shorter months and returns to the 31st afterwards.

## Configuration

| Environment variable | Default | Purpose |
|---|---|---|
| `SD_DATABASE_URL` | `sqlite:///instance/app.db` | Where data is stored |
| `SD_SECRET_KEY` | random, saved in `instance/secret_key` | Signs login cookies |
