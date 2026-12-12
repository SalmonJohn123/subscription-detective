# Subscription Detective

A small web app for tracking recurring subscriptions: what you pay per month
and per year, which renewals are coming up, and how much you could save.

It grew out of a CS 5001 terminal project; the original billing, validation
and category logic now lives in `app/core/` and powers a FastAPI web app.

## Status

| Phase | What | State |
|---|---|---|
| 1 | Project skeleton, database, core logic, home page | Done |
| 2 | Sign-in, multiple users, manage subscriptions | Done |
| 3 | Renewals, calendar, budget, charts | Done |
| 4 | CSV import / export | Done |
| 5 | Email scan (last 30 days) | Done |
| 6 | Reminder notifications (in the app and by email) | Done |

## Getting started

Requires Python 3.11 or newer. The same code runs on Windows and macOS; only the
path to the virtual environment's Python differs:

| | Windows (PowerShell) | macOS (Terminal) |
|---|---|---|
| Python in `.venv` | `.venv\Scripts\python.exe` | `.venv/bin/python` |

**Windows (PowerShell)**

```powershell
# 1. Create a virtual environment (an isolated place for this project's packages)
py -m venv .venv

# 2. Install the app plus the test tools
.venv\Scripts\python.exe -m pip install -e ".[dev]"

# 3. Start the development server (--reload restarts it when code changes)
.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

**macOS (Terminal)** — install Python from python.org or with `brew install python` first.

```bash
# 1. Create a virtual environment
python3 -m venv .venv

# 2. Install the app plus the test tools
.venv/bin/python -m pip install -e ".[dev]"

# 3. Start the development server
.venv/bin/python -m uvicorn app.main:app --reload
```

In the rest of this file, commands are shown for Windows; on a Mac use
`.venv/bin/python` instead of `.venv\Scripts\python.exe` (and `export NAME=value`
instead of `$env:NAME = "value"`).

Then open:

- http://127.0.0.1:8000 — the web app
- http://127.0.0.1:8000/docs — interactive API documentation (try requests in the browser)

Stop the server with `Ctrl+C`.

Create an account at http://127.0.0.1:8000/register. A new account is empty:
add subscriptions yourself, or press **Load sample data** on the dashboard.

### Moving to another computer

Git holds the code only. Your data and keys live in `instance/` (database,
`secret_key`, `google_client.json`), which is never committed, and `.venv/` only
works on the computer that made it. So on the new computer:

1. `git clone` the repository (or copy the folder **without** `.venv/`).
2. Create `.venv` and install, as above.
3. Copy the old `instance/` folder into the project folder (USB stick, AirDrop...)
   to keep your subscriptions, sign-ins and the Google client. Without it the app
   starts with an empty database.

Keep the project out of folders synced by OneDrive / iCloud Drive / Dropbox on both
computers: syncing a live SQLite database between two machines can damage it.

## Features so far

- Accounts: sign up, sign in, sign out. Each user only ever sees their own data.
- Subscriptions: add, edit, delete, search and sort. Leave the category empty and
  it is detected from the name ("Netflix" -> Entertainment); while typing, the form
  suggests a category ("amazon" -> Amazon Music, Amazon Prime, ...).
- Category suggestions, in this order: the category **you** picked for that name
  before (change it once and it is remembered), the built-in list of well-known
  services, then a short **online lookup** on Wikidata for names it does not know
  ("Mubi" -> "video streaming service" -> Entertainment; Chinese names work too).
  The form shows what Wikidata said, and the suggestion is only used if you click
  it or leave the category empty. Only the name is sent; answers are cached.
- Dashboard: monthly and yearly totals, spending by category, payments due this week.
  Payment dates in the past roll forward to the next renewal automatically.
- Renewal reminders: anything due within 1, 3 or 7 days (your choice), plus a 30-day
  heads-up for yearly and quarterly renewals (the big, easy-to-forget charges).
- Notifications: a bell in the top bar counts new reminders; the Notifications page
  lists them with Cancel and Edit buttons. Switch on **reminder emails** under
  **Settings** to get one email whenever there is something new (never the same
  reminder twice). See [Reminder emails](#reminder-emails).
- Budget: set a monthly budget under **Settings**; the dashboard shows how much
  of it you use (warning at 80%, alert above 100%).
- Charts: what is actually charged in each of the next 12 months, with the
  budget line, hover details, and a table view.
- Calendar: a month grid of payments, and a `.ics` download (with reminders
  1, 3 or 7 days before) for Google Calendar, Apple Calendar or Outlook.
- Cancel buttons: open the official account page of 100+ known services
  (or a web search for unknown ones) to cancel there.
- CSV export and import: download everything for Excel / Google Sheets, or add
  many subscriptions at once. Import shows a preview first (new / update / skip /
  error per row) and saves only after you confirm. Try it with
  [`examples/sample-import.csv`](examples/sample-import.csv).
- Email scan: finds receipts, renewal notices, free trials, price changes and
  cancellations from the last 7 to 90 days and suggests subscriptions to add.
  For Gmail, press **Sign in with Google** (read-only access, see
  [Setting up Sign in with Google](#setting-up-sign-in-with-google)); or sign in to
  Gmail, Yahoo, iCloud or AOL with an **app password**; or upload `.eml` / `.mbox` files. Each suggestion shows the email it came from; nothing is
  added until you tick it and press **Add selected**. Try it with
  [`examples/sample-emails.mbox`](examples/sample-emails.mbox) (made-up emails).
  Outlook.com needs a Microsoft sign-in (OAuth) and is planned for later.
- AI check for the email scan (optional): a small AI model running on your own
  computer double-checks what the rules found and removes ads, ride receipts and
  one-off orders. Removed emails are listed under the results so you can check them.
  See [AI check](#ai-check).

## Setting up Sign in with Google

Optional: the Gmail button only appears once this is done. It takes about 5 minutes
in the [Google Cloud console](https://console.cloud.google.com/), and is free.

1. Create a project, then under **APIs & Services → Library** enable the **Gmail API**.
2. Under **Google Auth Platform** (OAuth consent screen) choose **External**. New apps
   start in **Testing** mode; leave it there (publishing needs a Google review).
3. **Audience → Test users**: add the Gmail addresses that may sign in (up to 100).
4. **Data Access**: add the scope `https://www.googleapis.com/auth/gmail.readonly`.
5. **Clients → Create client**, type **Web application**, authorized redirect URI
   `http://127.0.0.1:8000/scan/google/callback`. Download the JSON file.
6. Save it as `instance/google_client.json` (not in Git; never share the secret in it)
   and restart the server.

Open the app at `http://127.0.0.1:8000` (not `localhost`), because Google only
returns to the registered address. In Testing mode Google shows an "unverified app"
warning; that is expected for your own app.

Gmail lets each user spend 6,000 quota units a minute (one whole email costs 60), so
the scan searches on Gmail's side, downloads at most 50 emails (one per kind of
message), and paces its requests. A scan takes up to about a minute and a half.

## AI check

The email scan's rules look for words like "receipt" and known senders, so they
also catch ads ("Start your free trial of Premium"), ride receipts from Uber and
other emails that are not subscriptions. With **Ollama** running, a small AI model
reads each email the rules picked and answers one question: is this about a
recurring paid subscription? Everything runs on your computer; no email is sent
anywhere else.

1. Install Ollama from [ollama.com](https://ollama.com/download) and start it.
2. Download the model once (about 2.5 GB):

   ```
   ollama pull qwen3:4b
   ```

3. Restart the server. The next scan's results say "AI check (qwen3:4b) looked at …".

Without Ollama the scan works as before and the results page says the AI check
was skipped. To use another model set `SD_OLLAMA_MODEL` (for example `qwen3:8b`,
more accurate and still fast on a graphics card); to switch the check off set
`SD_OLLAMA_URL=off`. Similar emails (the same sender and subject apart from
numbers) are asked about once, and the check gives up after 4 minutes and keeps
the rest.

## Reminder emails

The server checks for reminders when it starts and then every hour. Without a mail
server, emails are saved as `.eml` files in `instance/outbox` (double-click one to
open it), so you can try everything without sending real email.

To really send them, set these before starting the server, for example with Gmail
(create an [app password](https://myaccount.google.com/apppasswords) for it):

```powershell
$env:SD_SMTP_HOST = "smtp.gmail.com"
$env:SD_SMTP_USER = "you@gmail.com"
$env:SD_SMTP_PASSWORD = "the 16-character app password"
.venv\Scripts\python.exe -m uvicorn app.main:app
```

```bash
# macOS
export SD_SMTP_HOST=smtp.gmail.com SD_SMTP_USER=you@gmail.com
export SD_SMTP_PASSWORD="the 16-character app password"
.venv/bin/python -m uvicorn app.main:app
```

The password is read from the environment only; it is never stored or shown. To run
the reminder job without the server (Windows Task Scheduler, cron on macOS, a
hosting platform's scheduled job), use the command below. Running it twice sends
nothing twice.

```powershell
.venv\Scripts\python.exe -m app.reminders     # Windows
.venv/bin/python -m app.reminders               # macOS
```

## Using the API

Everything the web pages do is also available as JSON. Open `/docs`, call
`POST /api/auth/register` or `POST /api/auth/login` with "Try it out", and the
browser keeps the session cookie for the other calls.

| Method | Path | What it does |
|---|---|---|
| POST | `/api/auth/register` | Create an account (and sign in) |
| POST | `/api/auth/login` / `/api/auth/logout` | Sign in / out |
| GET | `/api/auth/me` | Who is signed in |
| GET, POST | `/api/subscriptions` | List / add subscriptions |
| GET, PATCH, DELETE | `/api/subscriptions/{id}` | Read / change / remove one |
| GET | `/api/summary?days=7` | Totals, categories, upcoming payments |
| GET | `/api/categories/suggest?name=...&online=true` | Category suggestion for a name (`source`: yours / known / online) |
| GET, PUT | `/api/budget` | Read / set the monthly budget (`null` removes it) |
| GET | `/api/reminders` | Upcoming renewals worth a reminder (uses your reminder settings) |
| GET | `/api/notifications` | Your reminders and how many are unread |
| POST | `/api/notifications/read` | Mark some (`ids`) or all reminders as read |
| GET, PUT | `/api/notifications/settings` | Reminder settings: email, days before, heads-up |
| POST | `/api/notifications/test-email` | Send a test email to your address |
| GET | `/api/calendar?month=2026-12` | Payments in one month, by day |
| GET | `/api/cashflow?months=12` | What is charged in each coming month |
| GET | `/api/calendar.ics?alarm_days=3` | Calendar file for the next 12 months |
| GET | `/api/export.csv` | All subscriptions as CSV |
| POST | `/api/import?mode=skip&dry_run=true` | Upload a CSV: check it (dry run) or import it |
| POST | `/api/scan/mailbox` | Scan an inbox over IMAP (provider, address, app password, days) |
| POST | `/api/scan/upload?days=30` | Scan uploaded `.eml` / `.mbox` files |

Sign in with Google is a browser redirect, so it is on the web page only. The scan endpoints only return suggestions; add the ones you want with
`POST /api/subscriptions`.

## Running the tests

```powershell
.venv\Scripts\python.exe -m pytest     # Windows
.venv/bin/python -m pytest              # macOS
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
    ics.py         calendar (.ics) file export
    csv_format.py  reading / writing CSV files (flexible headers, dates, formula protection)
    service_links.py  official account pages for the Cancel buttons
    email_scan.py  reading emails and spotting subscriptions in them (rules, no AI)
    samples.py     the six benchmark subscriptions
  services/      Operations shared by the web pages and the API
    users.py       accounts and sign-in
    subscriptions.py  validated create / update / delete, always per user
    category_lookup.py  category suggestions: your earlier choices, known services, Wikidata
    csv_transfer.py   CSV export, and import with preview
    mailbox.py     read-only IMAP fetch for Gmail / Yahoo / iCloud / AOL, scan rate limit
    gmail_api.py   Sign in with Google (OAuth) and the Gmail API, paced to Gmail's quota
    notifications.py  reminders: making them (never twice), the bell, digest emails
    mailer.py      sending email: SMTP, or .eml files in instance/outbox
    scan_review.py    compares scan results with your list (new / already tracked / cancelled)
    ai_check.py    optional second opinion on scanned emails from a local model (Ollama)
  api/           JSON endpoints (listed at /docs)
  web/           HTML pages, template helpers, SVG chart geometry (charts.py)
  templates/     Jinja2 page templates
  static/        CSS and the form's category hint (app.js)
  security.py    password hashing, CSRF tokens
  deps.py        "who is signed in" checks used by every page and endpoint
  models.py      database tables (SQLAlchemy)
  db.py          database connection
  config.py      settings
  main.py        creates the FastAPI app (and the hourly reminder job)
  reminders.py   "python -m app.reminders": run the reminder job once
tests/           pytest test suite
examples/        a sample CSV and a sample mailbox to try import and email scan with
instance/        local database and secret key (created on first run, not in Git)
```

## Design notes

- **Money is exact.** Amounts are `Decimal` in Python and whole cents (integers)
  in the database, so there are no floating-point rounding errors.
- **Core logic has no dependencies.** `app/core` knows nothing about FastAPI or
  SQLAlchemy, so it is easy to test and reused by every part of the app.
- **Due dates do not drift.** A plan billed on the 31st is charged on the last
  day of shorter months and returns to the 31st afterwards.
- **One set of rules.** The web forms and the JSON API call the same service
  functions, so validation and duplicate checks can never disagree.
- **Charts without a library.** Python computes the bar positions and the page
  draws plain SVG, so nothing is loaded from the internet and every number is
  also available as a table.
- **Old databases are upgraded in place.** When the app starts, new tables are
  created and new columns are added to existing tables (never renamed or removed),
  so an existing `instance/app.db` keeps all its data.
- **Online help, offline first.** An unknown service name may be looked up on
  Wikidata, but known names never are, a slow network gives up after 3 seconds
  (the category is then "Other"), and the rules that turn a description into a
  category live in `app/core` like all the others.
- **Stored dates are anchors.** A subscription keeps its original due date;
  upcoming dates are calculated from it, so a date in the past never needs
  updating and month-end dates never drift.

## Security notes

- Passwords are stored only as salted **scrypt** hashes, never as text.
- The login cookie is signed with the secret key, so it cannot be edited to
  pretend to be another user. It is `HttpOnly` and `SameSite=Lax`.
- Every HTML form carries a **CSRF token**, so other websites cannot submit
  forms on a signed-in user's behalf.
- Asking for another user's subscription gives "not found", exactly like an id
  that does not exist.
- Wrong username and wrong password give the same message, and sign-in redirects
  only go to pages on this site.
- CSV export puts a `'` in front of cells starting with `=`, `+`, `-` or `@`, so a
  spreadsheet shows them as text instead of running them as formulas. Import
  removes it again. Uploads are limited to 1 MB and 1,000 rows.
- Reminder emails: the SMTP password comes only from an environment variable. Emails
  are built with Python's `EmailMessage`, which rejects line breaks in headers, and
  names are HTML-escaped in the email body.
- Category lookups send only the service name to Wikidata (never a price, note,
  account or user name), only for signed-in users, at most 30 per user every 10
  minutes. The shared cache stores the name and Wikidata's public description,
  not who asked. Set `SD_CATEGORY_LOOKUP=off` to never look anything up online.
- Email scan:
  - The app password is used for one scan and never saved or logged; you can
    revoke it in your email account at any time.
  - The inbox is opened **read-only** and messages are fetched with `PEEK`, so
    nothing is changed or marked as read. Only headers are read first; bodies
    are fetched only for likely subscription emails, and only part of each.
  - Emails are processed in memory and thrown away; only the subscriptions you
    choose are saved.
  - The app only connects to the four known IMAP servers (never an address from
    the request), and each user can run at most 5 scans per 10 minutes.
  - Sign in with Google asks only for read-only Gmail access. The sign-in carries a
    random one-time `state` value, so a forged reply is rejected. The access token
    is used for one scan and revoked at Google straight after; no token is stored.
  - AI check: emails go only to the Ollama server in `SD_OLLAMA_URL`, which is this
    computer by default (if you point it at another machine, emails travel there).
    The address comes from configuration, never from a request. The model can only
    remove suggestions, never add any; an email that tries to instruct the model
    ("ignore your instructions") can at worst hide a suggestion, and removed emails
    are listed on the results page.
  - Uploads are limited to 25 MB and 2,000 emails. HTML emails are turned into
    plain text; their scripts, images and links are never loaded.

## Configuration

| Environment variable | Default | Purpose |
|---|---|---|
| `SD_DATABASE_URL` | `sqlite:///instance/app.db` | Where data is stored |
| `SD_SECRET_KEY` | random, saved in `instance/secret_key` | Signs login cookies |
| `SD_GOOGLE_CLIENT_FILE` | `instance/google_client.json` | OAuth client for Sign in with Google |
| `SD_SMTP_HOST`, `SD_SMTP_PORT` | none, `587` | Mail server for reminder emails (465 = SSL) |
| `SD_SMTP_USER`, `SD_SMTP_PASSWORD` | none | Mail server sign-in |
| `SD_MAIL_FROM` | `SD_SMTP_USER` | Sender address of reminder emails |
| `SD_BASE_URL` | `http://127.0.0.1:8000` | The app's address, for links in emails |
| `SD_REMINDER_INTERVAL_MINUTES` | `60` | How often the server checks reminders (`0` = never) |
| `SD_CATEGORY_LOOKUP` | `on` | Look unknown service names up on Wikidata (`off` = never) |
| `SD_OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama server for the email scan's AI check (`off` = no AI check) |
| `SD_OLLAMA_MODEL` | `qwen3:4b` | Model the AI check uses |
