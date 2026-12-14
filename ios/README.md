# Detective for iPhone

A native English SwiftUI app for the existing Subscription Detective FastAPI backend. The visual direction borrows Velto's warm off-white background, forest green cards, lime accents, rounded navigation and spacious typography. It does not embed or copy the reference website.

## Download for teammates

This version is on the `feat/scan-email-links` branch (until it is merged into `main`). The repository is private, so teammates must sign in with a GitHub account that has repository access (the owner adds it under **Settings → Collaborators**).

Requirements: a Mac with Xcode 26.2 and an iOS simulator installed, and Python 3.11 or newer (`python3 --version`). On Windows the iPhone app cannot run (Xcode is macOS only); use the web app instead, see [Getting started](../README.md#getting-started).

```sh
git clone --branch feat/scan-email-links https://github.com/SalmonJohn123/subscription-detective.git
cd subscription-detective
zsh ios/run-backend.command
```

The first start creates `.venv` and installs the dependencies (needs the internet, a minute or two). Keep that terminal running. In Xcode, open `ios/SubscriptionDetective.xcodeproj`, choose the **SubscriptionDetective** scheme and an iPhone simulator, then press **⌘R**. Register a new account in the app. To use the fictional demo instead, run `.venv/bin/python ios/scripts/seed_demo.py` from another terminal in the repository root, then sign in with the credentials below.

You can also select **feat/scan-email-links → Code → Download ZIP** on GitHub and extract it. The same startup steps apply. Each teammate runs their own local backend and database; the owner's accounts, calendar events and `instance/` folder are not included in the source checkout.

**Connect Gmail** needs `instance/google_client.json` and your Gmail address listed as a test user in Google Cloud; see [Connect Gmail](#connect-gmail). Without it, everything except the email scan works.

If the project folder is in an iCloud-synced folder (Desktop or Documents with iCloud Drive), macOS may move files to the cloud and the backend then starts very slowly. Keep the checkout somewhere iCloud does not sync, for example `~/Developer`.

## Open and run

1. Start the API from the repository root:

   ```sh
   .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```

   Alternatively, run `ios/run-backend.command`. It creates the virtual environment and installs dependencies on a fresh checkout.
2. Open `ios/SubscriptionDetective.xcodeproj` in Xcode 26.2 (iOS deployment target: 17.0).
3. Select the **SubscriptionDetective** scheme and an iPhone simulator, then press **⌘R**.
4. Register a new account, or use the local demo below. The simulator connects to `http://127.0.0.1:8000` by default.

No third-party Swift dependencies or API keys are required. Simulator builds do not need an Apple Developer team. For a physical iPhone, configure your signing team and a reachable HTTPS API origin in **Connection settings**; `127.0.0.1` on a phone refers to the phone itself.

## Local demonstration

With the local API running:

```sh
.venv/bin/python ios/scripts/seed_demo.py
```

- Username: `detectivedemo`
- Password: `LocalDemo2026`

This account contains fictional plans and is strictly for local preview. The seed script only connects to `127.0.0.1`; new regular accounts start empty. The app itself has no hard-coded demo login or simulated API responses.

## Connected features

| Screen | Behavior |
|---|---|
| Welcome | Register, sign in, restore cookie session, edit server origin |
| Home | Backend monthly/yearly totals, budget progress, next renewals |
| Plans | Search, category filters, sorting, add/edit/delete, details, provider management link |
| Calendar | Month navigation, per-day filtering, scheduled payments, direct Apple Calendar sync, `.ics` sharing |
| Insights | Category donut chart, 12-month cash-flow bars, budget line, accessible data table |
| Inbox detective | Connect Gmail (Sign in with Google, read-only Gmail API); the server reads the last year in the background (a large scan can take 13 minutes or longer, plus AI follow-up searches) while the app shows progress, AI check summary, evidence with links to each email, individual confirmation before saving (scanned free trials are added as trials) |
| Notifications | Unread count, upcoming reminders, mark all read, subscription detail links |
| Settings | Budget, email/reminder preferences, test email, CSV import preview/confirmation/export, sign out |

Every displayed financial total comes from the backend. Money is decoded into `Decimal`; the server owns billing-cycle and month-end renewal calculations. The existing backend tracks USD only. Non-USD email suggestions require the user to enter a USD amount explicitly before saving.

The only backend addition is authenticated `GET /api/subscriptions/{id}/cancel-link`, which reuses the existing service directory and checks ownership. It returns a destination without cancelling or deleting anything. The rest of the app uses the existing API unchanged.

## Implementation notes

- `APIClient.swift`: URLSession, signed cookie sessions, JSON/multipart, error decoding, HTTPS origin validation.
- `Models.swift`: snake_case API contracts, exact money values, date-only helpers.
- `AppStore.swift`: session state, queued dashboard refresh, account isolation, stale response protection and automatic calendar updates.
- `AppleCalendarSync.swift` / `CalendarSyncPlan.swift`: EventKit persistence, account-scoped reconciliation and exact date-only renewals.
- `Design.swift`: colors and reusable visual components.
- Remaining `*View.swift` files: native screens and sheets.

There is no automatic retry for writes. Import previews must be confirmed. Removing a plan only deletes tracking data; provider cancellation is a separate explicit website action. Changing API origin clears the old session. Password fields are cleared after use and app passwords are not persisted.

## Scope of this local build

- Google OAuth remains the existing backend web flow. Native email scanning uses app passwords or exported files; no Google OAuth credentials were supplied or changed.
- Reminders are in-app and backend email reminders; this build does not implement APNs push notifications. Email delivery requires SMTP configuration; without it the backend writes a local `.eml` outbox.
- Real inbox credentials, real email delivery and physical-device signing were not used during development. File scanning and API workflows can be tested with synthetic input.
- Production deployment, App Store submission, privacy policy and Apple account setup are outside this local simulator build.

## Validation

Run Python regression tests from the repository root:

```sh
.venv/bin/python -m pytest -q
```

Run native contract and UI tests (the local backend must be running):

```sh
xcodebuild -project ios/SubscriptionDetective.xcodeproj \
  -scheme SubscriptionDetective \
  -destination 'platform=iOS Simulator,name=iPhone 17' \
  test CODE_SIGNING_ALLOWED=NO ONLY_ACTIVE_ARCH=YES
```

The UI test registers a unique local account, creates and edits a subscription, removes that test subscription, visits Calendar and Insights, signs out and signs back in. Contract tests cover exact money decoding, date-only round trips, server address validation and backend subscription JSON. Test accounts are isolated from the demo and other users.

### Verified on this machine

- Xcode 26.2, iPhone 17 simulator, iOS 26.2: build succeeded.
- Python suite: 314 passed.
- Native unit tests: 16 passed (4 API/model contracts and 12 calendar reconciliation/configuration tests).
- Real EventKit persistence: 1 passed on the isolated Detective Calendar QA simulator, including one-day event boundaries, repeat-sync identity, price/date updates, alarms, owned-event removal and retained manual/history entries.
- Native end-to-end UI flow: 1 passed, including registration, create/edit/delete, navigation, Apple Calendar settings and sign-out/sign-in.
- Live local HTTP smoke check: authentication, CRUD, summary, budget, calendar, cashflow, cancellation links, category hints, reminders, CSV preview/import/export, email-file scan, `.ics` export and logout passed.
- Populated demo Home, Insights and Calendar visually checked.

The UI test scrolls the detail action into view before tapping, so it remains reliable when the button is near the screen edge.


## Apple Calendar sync

Open **Calendar → Apple Calendar → Enable Apple Calendar sync**, then allow **Full Access** in the system prompt. Updating existing events requires EventKit read/write access. The app only queries events in its dedicated calendar and never uploads Calendar data to the API.

- Creates `Subscription Detective · <username>` in the default writable Calendar account, falling back to a local source when there is no default. If no writable source exists, set up a calendar in Apple Calendar first.
- Uses the backend's next 366 days of payment dates, including month-end rules. Each payment becomes one all-day event.
- Updates after successful subscription changes and foreground refreshes. A failed API fetch never clears the calendar. There is no continuous background or closed-app sync.
- Repeated syncs preserve matching events; amount changes update titles, date changes replace the affected future events, and deleted subscriptions remove their future events.
- Ownership markers plus a per-server/per-account calendar ID prevent updates to other accounts' or manually-created events. Historical events are preserved.
- Reminder options: none, 1, 3 or 7 days before, at 09:00 in the device's current timezone.
- **Pause automatic updates** keeps existing events. **Remove synced future events** asks for confirmation, clears only managed future events and pauses sync.
- Logging out or changing server stops that account's automatic sync without removing its calendar. Changes made directly to managed events in Apple Calendar may be replaced on the next sync.
- iCloud distribution follows the selected Calendar account's own sync settings. This integration is one-way from Detective into Apple Calendar.

The normal iPhone simulator's Calendar permission is left for the user to approve. Tests for reconciliation cover duplicate prevention, price/date changes, ownership, retained history, daylight saving time, invalid dates and paused preferences.

For real EventKit persistence testing, use the **CalendarIntegration** scheme only on a separate simulator named **Detective Calendar QA**. Install the app and grant its Calendar permission on that empty test device, then run `CalendarPersistenceTests`. The test creates a uniquely named calendar, verifies writes, updates and removals, and removes only that test calendar afterward. It is skipped during normal test runs.

## Connect Gmail

The **Connect Gmail** button appears when the backend has Sign in with Google set up
(`instance/google_client.json`, see the main README). The app uses the same OAuth
client and redirect URI as the web version (`http://127.0.0.1:8000/scan/google/callback`),
so nothing extra is needed in Google Cloud for the simulator. Google's page opens in
a system sign-in sheet; afterwards the backend starts the same background scan as the
web page (GET /api/scan/status reports its progress and, when done, the suggestions),
reads Gmail read-only and withdraws the access. The scan keeps going if the app's
screen is closed; opening Inbox detective again picks it up. For a physical iPhone, the backend's HTTPS address must also be added
as an authorized redirect URI (`https://<your server>/scan/google/callback`).
