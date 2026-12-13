"""
Read recent emails through the Gmail API after the user signs in with Google (OAuth).

How it works:
1. The user presses "Sign in with Google". We send them to Google's own page,
   asking only for read-only access to Gmail (the gmail.readonly scope).
2. Google sends them back to /scan/google/callback with a one-time code.
3. We swap the code for an access token, read the recent emails, and revoke the
   token straight away. No token, password or email is ever stored.

The client id and secret come from the JSON file downloaded from Google Cloud
(instance/google_client.json by default; it is not in Git).

Only Python's standard library is used to talk to Google (urllib), so there is
no extra package to install.
"""

from __future__ import annotations

import base64
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr
from pathlib import Path

from app.core.email_scan import (PAYMENT_PROCESSORS, SENDER_DOMAINS, MailMessage, gmail_link, parse_message,
                                 registered_domain)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
GMAIL_URL = "https://gmail.googleapis.com/gmail/v1/users/me"
SCOPE = "https://www.googleapis.com/auth/gmail.readonly"

TIMEOUT_SECONDS = 30
WORKERS = 4                  # requests in flight at the same time

# Gmail's usage limits (since May 1, 2026): each user may spend 6,000 "quota units"
# per minute per app. Every request costs units; reading a whole email is the expensive part.
UNITS_PER_MINUTE = 5000      # stay safely below Google's 6,000
COST_LIST = 5                # one page of search results (up to 100 ids)
COST_HEADERS = 20            # one email's sender and subject (format=metadata)
COST_FULL = 60               # one whole email (format=raw)
# How the search results are shared out, so busy senders cannot crowd out the rest:
PER_SERVICE = 6              # newest emails from each known subscription service (its own search) ...
PER_SERVICE_PROMOTIONS = 3   # ... plus this many from its Promotions tab (Gmail files some membership mail there)
PER_SERVICE_LATEST = 3       # ... plus its newest emails whatever words they use (other languages, odd wording)
WINDOW_DAYS = 30             # other emails are searched one 30-day stretch at a time ...
GENERAL_BUDGET = 220         # ... sharing this many results between the stretches
PROMOTIONS_LIMIT = 40        # Gmail's Promotions tab (mostly ads) is searched last, for this many
MAX_LISTED = 300             # emails whose sender / subject are read at most
MAX_FULL_EMAILS = 80         # whole emails downloaded at most
MAX_EXCLUDED = 150           # skipped senders written into one search (keeps it a sane length)
# Known services that are not in SENDER_DOMAINS (they also send lots of non-subscription mail)
EXTRA_SERVICE_DOMAINS = {"Amazon Prime": ("amazon.com",)}

RETRY_SECONDS = 2.0          # first wait when Google is busy (tests set 0)
QUOTA_WAIT_SECONDS = 30.0    # wait when the per-minute limit was hit anyway (tests set 0)

# Gmail searches on its own servers, so only likely emails are listed and downloaded.
# Whole words (Gmail matches words, not parts of words), like PREFILTER in email_scan.
SUBJECT_WORDS = (
    "subscription", "subscriptions", "subscribed", "membership", "premium", "plan", "renew", "renewal",
    "renews", "renewed", "trial", "cancel", "cancelled", "canceled", "cancellation", "receipt", "invoice",
    "payment", "charged", "billing", "bill", "price", "renewing", "expire", "expires", "expiring",
    # Chinese, simplified and traditional (Gmail does not treat 续费 and 續費 as the same word)
    "订阅", "会员", "续费", "续订", "延续", "扣款", "账单", "支付", "付款", "收据", "试用", "取消",
    "訂閱", "會員", "續費", "續訂", "延續", "帳單", "賬單", "收據", "試用",
)

# Words searched in the whole text of a known service's emails. Only words about a
# subscription: "payment", "price" or "cancel" are in every Amazon order confirmation,
# and those orders would take the service's few places ("Welcome to Prime" says only
# "membership", "plan type: free trial" and "renews").
SERVICE_WORDS = (
    "subscription", "subscriptions", "subscribed", "membership", "trial", "renew", "renews", "renewal",
    "renewed", "renewing", "cancelled", "canceled", "cancellation",
    "订阅", "会员", "续费", "续订", "延续", "方案", "试用",
    "訂閱", "會員", "續費", "續訂", "延續", "試用",
)


def _epoch(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())


def search_query(since: date, *, until: date | None = None, senders: tuple[str, ...] = (),
                 promotions: bool = False, exclude: tuple[str, ...] = (), words: bool = True) -> str:
    """Billing words, optionally from some senders or before a date. Gmail sorts mail into
    tabs with its own model; the Promotions tab is mostly ads.

    Without senders the words must be in the subject: almost every newsletter says "manage
    your subscription" at the bottom. With senders (a known service) the words may be
    anywhere in the email, like Gmail's own search box: "Your Netflix account" says
    "membership" only in the text. A sender alone is still not enough, because every
    Uber Eats order comes from uber.com."""
    parts = [f"after:{_epoch(since)}"]
    if until:
        parts.append(f"before:{_epoch(until)}")
    parts += ["-in:chats", "-in:sent", "category:promotions" if promotions else "-category:promotions"]
    if senders:
        parts.append(f"from:({' OR '.join(senders)})")
    if exclude:                       # skipped senders (banks, ticket sellers, ...)
        parts.append(f"-from:({' OR '.join(exclude[:MAX_EXCLUDED])})")
    if senders:
        if words:
            parts.append(f"({' OR '.join(SERVICE_WORDS)})")
    else:
        parts.append(f"subject:({' OR '.join(SUBJECT_WORDS)})")
    return " ".join(parts)


def service_domains() -> dict[str, tuple[str, ...]]:
    """Known service -> its sender domains (some services send from several)."""
    groups: dict[str, list[str]] = {}
    for domain, name in SENDER_DOMAINS.items():
        groups.setdefault(name, []).append(domain)
    for name, domains in EXTRA_SERVICE_DOMAINS.items():
        groups.setdefault(name, []).extend(domains)
    return {name: tuple(sorted(domains)) for name, domains in sorted(groups.items())}


def time_windows(since: date, today: date) -> list[tuple[date, date | None]]:
    """(after, before) stretches of WINDOW_DAYS, newest first; the newest has no end."""
    windows, until, start = [], None, today + timedelta(days=1)
    while True:
        start -= timedelta(days=WINDOW_DAYS)
        if start <= since:
            windows.append((since, until))
            return windows
        windows.append((start, until))
        until = start


@dataclass(frozen=True)
class Limits:
    """How much one scan may read. More means a longer wait (Gmail's per-minute quota)."""
    per_service: int
    per_service_promotions: int
    per_service_latest: int
    general_budget: int
    promotions_limit: int
    max_listed: int
    max_full: int


def standard_limits() -> Limits:
    """About 2-3 minutes for a year (read when called, so tests can change the numbers)."""
    return Limits(PER_SERVICE, PER_SERVICE_PROMOTIONS, PER_SERVICE_LATEST, GENERAL_BUDGET, PROMOTIONS_LIMIT,
                  MAX_LISTED, MAX_FULL_EMAILS)


# About 7 minutes for a year: 700 senders / subjects (14,000 units) + 300 whole emails (18,000)
THOROUGH = Limits(per_service=12, per_service_promotions=6, per_service_latest=6, general_budget=520,
                  promotions_limit=120, max_listed=700, max_full=300)


@dataclass
class SearchStats:
    """What the Gmail part of a scan did (shown on the results page), and how far it is."""
    searches: int = 0
    listed: int = 0               # different emails the searches found (within their limits)
    more_available: bool = False  # a search had more results than its share: some emails were not looked at
    headers_read: int = 0
    downloaded: int = 0
    by_service: dict[str, int] = field(default_factory=dict)   # known service -> emails its searches found
    stage: str = ""               # what it is doing now, for the progress page
    done: int = 0
    total: int = 0

    def start(self, stage: str, total: int = 0) -> None:
        self.stage, self.done, self.total = stage, 0, total


class _Pacer:
    """Spends the quota evenly: a request costing 60 units waits until 60 units' worth of
    time has passed since the last one. Shared by all threads, so the whole scan stays
    under `units_per_minute` in any minute."""

    def __init__(self, units_per_minute: float):
        self.seconds_per_unit = 60 / units_per_minute
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self, cost: int) -> None:
        if cost <= 0:
            return
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next)
            self._next = start + cost * self.seconds_per_unit
        if start > now:
            time.sleep(start - now)


PACER = _Pacer(UNITS_PER_MINUTE)       # tests swap in a faster one


class GmailError(Exception):
    """A problem to show to the user (never contains a token or secret)."""


@dataclass(frozen=True)
class GoogleClient:
    client_id: str
    client_secret: str
    redirect_uris: tuple[str, ...]


def load_client(path: Path | None) -> GoogleClient | None:
    """Read the client JSON from Google Cloud, or None if it is missing or broken."""
    if path is None or not Path(path).is_file():
        return None
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        info = data.get("web") or data.get("installed") or {}
        client = GoogleClient(str(info["client_id"]), str(info["client_secret"]),
                              tuple(info.get("redirect_uris") or ()))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return client if client.client_id and client.client_secret else None


class AppSignIns:
    """Google sign-ins started from the iPhone app.

    The app shows Google's page in a separate sign-in browser that has no session
    cookie, so the web flow (which keeps the state in the session) cannot be used.
    Instead the state is kept here, tied to the user who started it:
    start -> Google -> /scan/google/callback stores the one-time code -> back to the
    app -> the app (signed in as the same user) finishes the scan with the state."""

    TTL_SECONDS = 600

    def __init__(self):
        self._pending: dict[str, dict] = {}
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        for state in [k for k, v in self._pending.items() if now - v["created"] > self.TTL_SECONDS]:
            del self._pending[state]

    def start(self, user_id: int, days: int) -> str:
        state = "app-" + secrets.token_urlsafe(24)
        with self._lock:
            now = time.monotonic()
            self._prune(now)
            self._pending[state] = {"user_id": user_id, "days": days, "created": now, "code": "", "error": ""}
        return state

    def receive(self, state: str, code: str, error: str) -> bool:
        """Google came back. True if `state` belongs to a sign-in started in the app."""
        with self._lock:
            self._prune(time.monotonic())
            pending = self._pending.get(state)
            if pending is None or pending["code"] or pending["error"]:
                return False
            pending["code"], pending["error"] = code, error or ("" if code else "no_code")
            return True

    def take(self, state: str, user_id: int) -> dict | None:
        """The finished sign-in, once, and only for the user who started it."""
        with self._lock:
            self._prune(time.monotonic())
            pending = self._pending.get(state)
            if pending is None or pending["user_id"] != user_id or not (pending["code"] or pending["error"]):
                return None
            return self._pending.pop(state)


def authorization_url(client: GoogleClient, redirect_uri: str, state: str) -> str:
    """Google's sign-in page, asking for read-only Gmail access."""
    return AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client.client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": SCOPE,
        "state": state,              # proves the reply belongs to the sign-in we started
        "access_type": "online",     # no long-lived refresh token
    })


# ---------- Talking to Google ----------
def _http(method: str, url: str, *, data: dict | None = None, token: str | None = None) -> dict:
    """One HTTPS request to Google; returns the JSON reply."""
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    request = urllib.request.Request(url, data=body, method=method)
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    if body is not None:
        request.add_header("Content-Type", "application/x-www-form-urlencoded")
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        payload = response.read()
    return json.loads(payload) if payload else {}


# Tests replace this with a fake Google
HTTP = _http


def _google_reason(error: urllib.error.HTTPError) -> str:
    """Google's own explanation from an error reply, e.g. "Gmail API has not been used in project ..."."""
    try:
        body = json.loads(error.read() or b"{}")
        message = body.get("error", {}).get("message", "") if isinstance(body.get("error"), dict) else ""
    except Exception:
        return ""
    return " ".join(str(message).split())[:400]


def _is_rate_limit(code: int, reason: str) -> bool:
    """Google says "slow down" with 429, or with 403 and a quota / rate-limit message."""
    return code == 429 or (code == 403 and any(w in reason.lower() for w in ("quota", "rate limit", "ratelimit")))


def _call(method: str, url: str, *, cost: int = 0, messages: dict[int, str] | None = None, **kwargs) -> dict:
    """HTTP with friendly errors, retrying when Google is busy. `cost` is the request's
    price in Gmail quota units (0 for sign-in requests, which are not counted)."""
    messages = messages or {}
    for attempt in range(4):
        PACER.wait(cost)
        try:
            return HTTP(method, url, **kwargs)
        except urllib.error.HTTPError as error:      # Google answered with an error code
            if error.code in messages:
                raise GmailError(messages[error.code]) from None
            reason = _google_reason(error)
            if _is_rate_limit(error.code, reason):
                # The limit is per minute, so short waits do not help
                if attempt < 2:
                    time.sleep(QUOTA_WAIT_SECONDS)
                    continue
                break
            if error.code in (500, 502, 503):
                if attempt < 3:
                    time.sleep(RETRY_SECONDS * 2 ** attempt)
                    continue
                raise GmailError("Gmail is having problems right now. Please try again later.") from None
            if error.code in (401, 403):
                raise GmailError(
                    "Google did not allow reading your Gmail. Make sure the Gmail API is enabled in your "
                    "Google Cloud project and that you allowed reading email when signing in."
                    + (f" Google says: {reason}" if reason else "")) from None
            raise GmailError(f"Gmail returned an error ({error.code}). Please try again.") from None
        except (urllib.error.URLError, OSError, ValueError):
            raise GmailError("Could not reach Google. Check your internet connection and try again.") from None
    raise GmailError("Gmail's usage limit was reached for now. Please wait a minute and try again.")


def exchange_code(client: GoogleClient, code: str, redirect_uri: str) -> str:
    """Swap the one-time code from Google for an access token."""
    reply = _call("POST", TOKEN_URL, data={
        "code": code, "client_id": client.client_id, "client_secret": client.client_secret,
        "redirect_uri": redirect_uri, "grant_type": "authorization_code",
    }, messages={400: "The Google sign-in expired or was already used. Please sign in again.",
                 401: "Google did not accept this app's client id / secret. Download the JSON file "
                      "from Google Cloud again."})
    token = reply.get("access_token")
    if not token:
        raise GmailError("Google sign-in failed. Please try again.")
    if SCOPE not in str(reply.get("scope", "")).split():
        revoke(token)
        raise GmailError("Reading email was not allowed. Sign in again and tick the box that lets "
                         "Subscription Detective view your email.")
    return token


def revoke(token: str) -> None:
    """Withdraw the permission at Google. Best effort: the token also expires within an hour."""
    try:
        HTTP("POST", REVOKE_URL, data={"token": token})
    except Exception:
        pass


def _search(token: str, query: str, limit: int, stats: SearchStats, cutoff_matters: bool = True) -> list[str]:
    """Up to `limit` ids for one Gmail search, newest first (5 units per page of results)."""
    ids, page_token = [], None
    while len(ids) < limit:
        params = {"q": query, "maxResults": min(100, limit - len(ids))}
        if page_token:
            params["pageToken"] = page_token
        reply = _call("GET", f"{GMAIL_URL}/messages?{urllib.parse.urlencode(params)}", token=token, cost=COST_LIST)
        stats.searches += 1
        ids += [m["id"] for m in reply.get("messages", []) if m.get("id")]
        page_token = reply.get("nextPageToken")
        if not page_token:
            return ids
    if cutoff_matters:
        stats.more_available = True
    return ids[:limit]


def _message_ids(token: str, since: date, today: date, stats: SearchStats,
                 skip: frozenset[str] = frozenset(), limits: Limits | None = None) -> list[str]:
    """Ids of likely emails. Searching is cheap, so it is split up and every part gets
    its own share; otherwise the newest results (often one busy sender) take all the room:
    1. each known subscription service: its newest emails with subscription words, a few from
       the Promotions tab (Gmail puts some "your membership" and trial emails there), and
       its very newest emails whatever words they use (other languages, unusual wording)
    2. everything else, one 30-day stretch at a time, so older months get room too
    3. the Promotions tab, if there is room left
    Skipped senders are left out of 2 and 3 (and a skipped service gets no search)."""
    limits = limits or standard_limits()
    exclude = tuple(sorted(skip))
    windows = time_windows(since, today)
    per_window = max(10, limits.general_budget // len(windows))
    window_queries = [search_query(after, until=before, exclude=exclude) for after, before in windows]
    services = [(name, domains) for name, domains in service_domains().items() if not set(domains) <= skip]

    def for_service(service: tuple[str, tuple[str, ...]]) -> list[str]:
        name, domains = service
        found = (_search(token, search_query(since, senders=domains), limits.per_service, stats, False)
                 + _search(token, search_query(since, senders=domains, promotions=True),
                           limits.per_service_promotions, stats, False)
                 + _search(token, search_query(since, senders=domains, words=False),
                           limits.per_service_latest, stats, False))
        unique = list(dict.fromkeys(found))
        if unique:
            stats.by_service[name] = len(unique)
        return unique

    # The first search runs alone: if Google refuses, stop before sending many at once
    first = _search(token, window_queries[0], per_window, stats)
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        by_service = list(pool.map(for_service, services))
        by_window = [first] + list(pool.map(lambda q: _search(token, q, per_window, stats), window_queries[1:]))

    ids, seen = [], set()
    for found in by_service + by_window:
        for message_id in found:
            if message_id not in seen:
                seen.add(message_id)
                ids.append(message_id)
    room = min(limits.promotions_limit, limits.max_listed - len(ids))
    if room > 0:
        for message_id in _search(token, search_query(since, promotions=True, exclude=exclude), room, stats):
            if message_id not in seen:
                seen.add(message_id)
                ids.append(message_id)
    if len(ids) > limits.max_listed:
        stats.more_available = True
    return ids[:limits.max_listed]


def _sender_and_subject(token: str, message_id: str) -> tuple[str, str, str]:
    query = urllib.parse.urlencode({"format": "metadata", "metadataHeaders": ["From", "Subject"]}, doseq=True)
    reply = _call("GET", f"{GMAIL_URL}/messages/{urllib.parse.quote(message_id)}?{query}",
                  token=token, cost=COST_HEADERS)
    headers = {h.get("name", "").lower(): h.get("value", "") for h in reply.get("payload", {}).get("headers", [])}
    return message_id, headers.get("from", ""), headers.get("subject", "")


def pick_emails(heads: list[tuple[str, str, str]], limit: int | None = None) -> list[str]:
    """Choose which emails to download from (id, sender, subject), in search order.

    1. One email per kind of message: a service sends the same "Your receipt" every month
       and one is enough. Numbers are ignored, so "Order #123" and "Order #456" match.
    2. Senders take turns: first one email from every sender, then a second from each,
       and so on. A sender with 500 emails gets no more turns than one with a single email.
       Each kind of receipt from a payment service such as PayPal counts as its own sender,
       since PayPal pays many different companies."""
    limit = MAX_FULL_EMAILS if limit is None else limit
    seen, queues = set(), {}
    for message_id, sender, subject in heads:
        _, address = parseaddr(sender)
        domain = registered_domain(address or sender)
        key = (domain, " ".join("".join(ch for ch in subject.lower() if not ch.isdigit()).split()))
        if key in seen:
            continue
        seen.add(key)
        queues.setdefault(key if domain in PAYMENT_PROCESSORS else domain, []).append(message_id)
    picked, turn = [], 0
    while len(picked) < limit:
        round_ = [queue[turn] for queue in queues.values() if turn < len(queue)]
        if not round_:
            break
        picked += round_[:limit - len(picked)]
        turn += 1
    return picked


def _full_message(token: str, message_id: str) -> MailMessage | None:
    reply = _call("GET", f"{GMAIL_URL}/messages/{urllib.parse.quote(message_id)}?format=raw",
                  token=token, cost=COST_FULL)
    raw = reply.get("raw", "")
    try:
        data = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    except ValueError:
        return None
    message = parse_message(data)
    if message:
        # Gmail adds Delivered-To: the signed-in address, so the link opens the right account
        headers = BytesParser(policy=policy.default).parsebytes(data, headersonly=True)
        _, account = parseaddr(str(headers.get("Delivered-To", "") or ""))
        message.link = (gmail_link(message.message_id, account)
                        or f"https://mail.google.com/mail/u/0/#all/{urllib.parse.quote(message_id)}")
    return message


def fetch_recent(token: str, since: date, today: date | None = None, stats: SearchStats | None = None,
                 skip: frozenset[str] = frozenset(), limits: Limits | None = None,
                 on_message: Callable[[MailMessage], None] | None = None) -> list[MailMessage]:
    """Emails received since `since` that look like receipts / billing emails.

    1. Gmail searches by subject words, in parts that each get a share (cheap).
    2. If there are many, read just sender + subject; drop repeats; senders take turns (20 units each).
    3. Download the chosen emails whole (60 units each).
    Requests are paced to stay under Gmail's per-minute limit, so a big inbox takes longer.
    `on_message` is called with each email as soon as it is downloaded (the AI check starts
    on it while the rest are still waiting for quota)."""
    stats = stats if stats is not None else SearchStats()
    limits = limits or standard_limits()

    def download(token_: str, message_id: str) -> MailMessage | None:
        message = _full_message(token_, message_id)
        if message is not None and on_message is not None:
            on_message(message)
        return message

    def counted(fetch):
        def run(message_id):
            result = fetch(token, message_id)
            stats.done += 1
            return result
        return run

    stats.start("Searching Gmail")
    ids = _message_ids(token, since, today or date.today(), stats, skip, limits)
    stats.listed = len(ids)
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        if len(ids) > limits.max_full:
            stats.start("Reading senders and subjects", len(ids))
            heads = list(pool.map(counted(_sender_and_subject), ids))
            stats.headers_read = len(heads)
            ids = pick_emails(heads, limits.max_full)
        stats.start("Downloading emails", len(ids))
        messages = [m for m in pool.map(counted(download), ids) if m]
    stats.downloaded = len(messages)
    return messages


def scan_gmail(client: GoogleClient, code: str, redirect_uri: str, since: date,
               today: date | None = None, skip: frozenset[str] = frozenset(), limits: Limits | None = None,
               stats: SearchStats | None = None,
               on_message: Callable[[MailMessage], None] | None = None) -> tuple[list[MailMessage], SearchStats]:
    """The whole visit: code -> token -> emails, then the token is revoked."""
    stats = stats if stats is not None else SearchStats()
    stats.start("Signing in to Gmail")
    token = exchange_code(client, code, redirect_uri)
    try:
        return fetch_recent(token, since, today, stats, skip, limits, on_message), stats
    finally:
        revoke(token)
