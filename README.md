# Subscription Detective

## Native iPhone app

The English SwiftUI app lives in [`ios/`](ios/README.md). Open
`ios/SubscriptionDetective.xcodeproj` in Xcode and run it on an iPhone simulator
with the local API running. See the iOS guide for setup, demo credentials and tests.

A small web app for tracking recurring subscriptions: what you pay per month
and per year, which renewals are coming up, and how much you could save.

It grew out of a CS 5001 terminal project; the original billing, validation
and category logic now lives in `app/core/` and powers a FastAPI web app.

## Trying it out (teammates)

The latest version, with the iPhone app, is on the `feat/scan-email-links` branch
until it is merged into `main`. The repository is private: ask the owner to add your
GitHub account under **Settings → Collaborators** first.

| Your computer | What you can run | How |
|---|---|---|
| Mac with Xcode | The iPhone app (in the simulator) **and** the web app | [iOS guide](ios/README.md#download-for-teammates) |
| Windows (or a Mac without Xcode) | The web app, in your browser | [Getting started](#getting-started) |

Xcode and the iOS simulator only exist for macOS, so the iPhone app cannot run on
Windows. Everyone runs their own server and database on their own computer: you start
with an empty account and nobody else sees your data.

```bash
git clone --branch feat/scan-email-links https://github.com/SalmonJohn123/subscription-detective.git
```

Or on GitHub choose the branch, then **Code → Download ZIP**.

**Gmail scan (optional).** It needs `instance/google_client.json`, which is never in
Git. Either set up your own in about 5 minutes ([Setting up Sign in with Google](#setting-up-sign-in-with-google)),
or ask the owner to add your Gmail address as a test user in Google Cloud and to send
you the file directly (never commit it or post it anywhere public). Everything else
works without it.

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
- Free trials: tick **This is a free trial** when adding a subscription; the next
  payment date is the day the trial ends and the first charge is made. Trials get
  their own section at the top of the Subscriptions page with a countdown and a
  Cancel button, and a reminder at least 3 days before the first charge (even if
  your normal reminders are 1 day). After that date it is a normal subscription.
  Trials found by the email scan are added as trials. In the API, send
  `"trial": true`; subscriptions report `trial_ends`.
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
  cancellations from the last year and suggests subscriptions to add.
  Press **Sign in with Google** (read-only Gmail access, see
  [Setting up Sign in with Google](#setting-up-sign-in-with-google)). Only Gmail is
  supported for now. Each suggestion shows the email it came from; nothing is
  added until you tick it and press **Add selected**. For testing, developers can send
  [`examples/sample-emails.mbox`](examples/sample-emails.mbox) (made-up emails) to
  `POST /api/scan/upload`; the page has no upload form.
  Outlook and other providers are planned for later.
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
6. Save it as `instance/google_client.json` (not in Git; never commit it or post it
   publicly: it holds the client secret) and restart the server.

Open the app at `http://127.0.0.1:8000` (not `localhost`), because Google only
returns to the registered address. In Testing mode Google shows an "unverified app"
warning; that is expected for your own app.

Gmail lets each user spend 6,000 quota units a minute: a search costs 5, reading an
email's sender and subject 20, a whole email 60. Every scan looks at the last year,
thoroughly: it searches on Gmail's side, reads at most 700 senders / subjects and
downloads at most 300 whole emails, pacing its requests, so it takes about 7 minutes
(the numbers are `gmail_api.THOROUGH`; a lighter `standard_limits()` is still in the
code). Google scans run in the background:
the page shows what it is doing ("Reading senders and subjects 240 of 700") and
turns into the results when it is done, so a long scan never runs into a browser's
time limit. The running scan is kept in memory only and forgotten once shown.

The search looks for billing words in the subject ("receipt", "subscription",
"renewal", ...); a known sender alone is not enough, because busy senders such as
Uber Eats would fill the list with food orders. Searches are cheap, so the room is
shared out instead of going to the newest emails:

1. every known subscription service (Netflix, Spotify, Amazon Prime, ...) gets its own
   search and keeps its newest 6 emails, plus 3 from its Promotions tab (Gmail files
   some membership and trial emails there). Here the words may be anywhere in the
   email, like Gmail's own search box ("Welcome to Prime" says "membership" and "free
   trial" only in the text), but only subscription words count (membership, trial,
   renew, subscription, ...): "payment" or "cancel" appear in every Amazon order, and
   the orders would take the service's few places. Its newest 3 emails are read too,
   whatever words they use (another language, unusual wording);
2. other emails are searched one 30-day stretch at a time, so older months get room too;
3. Gmail's Promotions tab (mostly ads) is searched last, if there is room;
4. when choosing what to download, repeats are dropped (the same subject apart from
   numbers) and senders take turns: one email from every sender first, then a second
   from each, and so on (each kind of PayPal receipt counts as its own sender).

Under **Gmail search details** the results page lists how many emails each known
service's searches found. The results page shows each step's count ("found by Gmail search → read → recognized
by the rules → removed by the AI check → subscriptions") and says when Gmail found more
than one scan can read.

Chinese emails work in simplified and traditional characters: the search has both
spellings (续费 / 續費, 订阅 / 訂閱, 延续 / 延續, ...), and the rules turn traditional
characters into simplified before reading ("您的高級方案即將延續" is a renewal notice).

Some senders send plenty of "payment" and "receipt" emails but never a subscription:
banks, ticket sellers, airlines, pharmacies. A built-in list of them is always left out
of the search, and on a results page you can tick more senders under **All emails
checked** ("Skip ticked senders in future scans"). Your list is in **Settings →
Email scan: skipped senders**, where you can also remove a sender again.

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
numbers) are asked about once, and the check gives up after 5 minutes and keeps
the rest. It starts on each email as soon as Gmail has sent it, while the scan is
still waiting for quota to download the others, and asks two questions at a time
(the very first alone, so a stopped Ollama is noticed after one try). Most answers
are ready when the download finishes, so the check adds little to the scan's time.

How the rules and the model work together:

- the rules found a price **and** a renewal date ("Renewal date: April 22, 2027 …
  $7.49 per month"): kept without asking, because ads don't state those and a small
  model sometimes gets such emails wrong;
- the rules found something else: the model decides whether it stays;
- the rules found nothing, but the email talks about a subscription ("Notion Plus is
  now yours … your subscription"): the model is asked as well, and a "yes" turns it
  into a suggestion after all (at most 60 such emails per scan).

The model sees the sender, the subject, the lines that mention a plan, price or date,
and then the start of the email; marketing emails tend to bury those facts.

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
| GET | `/api/reminders` | Upcoming renewals worth a reminder (uses your reminder settings; `kind` is `soon`, `big` or `trial`) |
| GET | `/api/notifications` | Your reminders and how many are unread |
| POST | `/api/notifications/read` | Mark some (`ids`) or all reminders as read |
| GET, PUT | `/api/notifications/settings` | Reminder settings: email, days before, heads-up |
| POST | `/api/notifications/test-email` | Send a test email to your address |
| GET | `/api/calendar?month=2026-12` | Payments in one month, by day |
| GET | `/api/cashflow?months=12` | What is charged in each coming month |
| GET | `/api/calendar.ics?alarm_days=3` | Calendar file for the next 12 months |
| GET | `/api/export.csv` | All subscriptions as CSV |
| POST | `/api/import?mode=skip&dry_run=true` | Upload a CSV: check it (dry run) or import it |
| POST | `/api/scan/upload?days=30` | Scan uploaded `.eml` / `.mbox` files (API only, for testing) |
| GET / POST | `/api/scan/skipped-senders` | Senders scans leave out: yours and the built-in list / add some |
| DELETE | `/api/scan/skipped-senders/{domain}` | Let scans look at a sender again |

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
    gmail_api.py   Sign in with Google (OAuth) and the Gmail API, paced to Gmail's quota
    notifications.py  reminders: making them (never twice), the bell, digest emails
    mailer.py      sending email: SMTP, or .eml files in instance/outbox
    scan_review.py    compares scan results with your list (new / already tracked / cancelled)
    throttle.py    per-user rate limit (email scans, online lookups)
    ai_check.py    optional second opinion on scanned emails from a local model (Ollama)
    skipped_senders.py  senders scans leave out (banks, ticket sellers, and your own picks)
    scan_jobs.py   Google scans running in the background, with progress (memory only)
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
  - No email password is ever asked for. Emails are processed in memory and thrown
    away; only the subscriptions you choose are saved. Each user can run at most
    5 scans per 10 minutes.
  - Sign in with Google asks only for read-only Gmail access, so nothing in Gmail
    is changed or marked as read. The sign-in carries a
    random one-time `state` value, so a forged reply is rejected. The access token
    is used for one scan and revoked at Google straight after; no token is stored.
  - AI check: emails go only to the Ollama server in `SD_OLLAMA_URL`, which is this
    computer by default (if you point it at another machine, emails travel there).
    The address comes from configuration, never from a request. The model can only
    remove suggestions, never add any; an email that tries to instruct the model
    ("ignore your instructions") can at worst hide a suggestion, and removed emails
    are listed on the results page.
  - API uploads are limited to 25 MB and 2,000 emails. HTML emails are turned into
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
