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
from collections import defaultdict, deque
import json
import re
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
from email.utils import parseaddr, parsedate_to_datetime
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
PROMOTIONS_LIMIT = 40        # maximum extra matches from the Promotions tab
MAX_LISTED = 300             # emails whose sender / subject are read at most
MAX_FULL_EMAILS = 80         # whole emails downloaded at most
MAX_EXCLUDED = 150           # skipped senders written into one search (keeps it a sane length)
# Follow-up searches suggested by the local AI model after the first search
FOLLOWUP_SEARCHES = 8
FOLLOWUP_PER_SEARCH = 8
FOLLOWUP_DOWNLOADS = 60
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
    "expired", "receipts", "invoices", "billed", "autopay", "recurring", "reactivated",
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


# Search these across all tabs, including messages with an uninformative subject.
# Never search for a bare "subscription" in unknown senders' footers.
RECURRING_TERMS = (
    "next billing date", "next renewal date", "next payment date", "recurring payment",
    "recurring charge", "billing cycle", "billed annually", "annual subscription",
    "subscription has been renewed", "membership renews", "will automatically renew",
    "your trial ends", "subscription will renew", "your subscription renews",
    "yearly subscription", "annual membership", "billed yearly", "annual renewal", "每年续费", "每年續費",
    "自动续费", "自動續費", "下次扣款", "下次续费", "下次續費", "连续包月", "连续包年",
)
STATUS_TERMS = (
    "subscription canceled", "subscription cancelled", "subscription has been canceled",
    "subscription has been cancelled", "membership has been canceled", "membership has been cancelled",
    "subscription has expired", "auto renewal disabled", "will not renew", "renewal failed",
    "subscription payment failed", "subscription price change", "subscription refund",
    "your membership will end", "renewal payment failed", "your subscription ends",
    "subscription has been paused", "subscription was canceled", "subscription was cancelled",
    "已取消订阅", "已取消訂閱", "取消自动续费", "取消自動續費", "续费失败", "續費失敗", "会员到期",
)
STRONG_SUBJECTS = (
    "subscription", "subscriptions", "membership", "renewal", "renewed", "renews",
    "recurring", "autopay", "trial", "auto-renewal", "订阅", "訂閱", "续费", "續費", "会员", "會員",
)
PLATFORMS = PAYMENT_PROCESSORS | {"apple.com", "google.com"}
PLATFORM_TERMS = ("receipt", "invoice", "automatic payment", "billing agreement", "subscription",
                  "order receipt", "recurring payment", "收据", "收據", "訂閱", "订阅")


def _epoch(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())


def search_query(since: date, *, until: date | None = None, senders: tuple[str, ...] = (),
                 promotions: bool | None = False, exclude: tuple[str, ...] = (), words: bool = True,
                 terms: tuple[str, ...] = (), subject_only: bool = False) -> str:
    """Default to subject words for unknown senders. Explicit terms are app-owned,
    quoted phrases. promotions=None searches all tabs for specific evidence."""
    parts = [f"after:{_epoch(since)}"]
    if until:
        parts.append(f"before:{_epoch(until)}")
    parts += ["-in:chats", "-in:sent"]
    if promotions is not None:
        parts.append("category:promotions" if promotions else "-category:promotions")
    if senders:
        parts.append(f"from:({' OR '.join(senders)})")
    if exclude:                       # skipped senders (banks, ticket sellers, ...)
        parts.append(f"-from:({' OR '.join(exclude[:MAX_EXCLUDED])})")
    if terms:
        group = " OR ".join(f'"{term}"' for term in terms)
        parts.append(("subject:" if subject_only else "") + f"({group})")
    elif senders:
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


_WORD = re.compile(r"^[^\W_][\w'-]{0,29}$")              # one word, any script; no spaces, colons, quotes
_DOMAIN = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}$")


@dataclass
class FollowUp:
    """One extra search the AI model suggested, as it was actually run."""
    reason: str
    sender: str                   # a domain, or "" for any sender
    words: tuple[str, ...]
    query: str
    found: int = 0                # emails it found that the first search had not downloaded


def followup_searches(suggestions: list[tuple[str, str, list[str]]], since: date,
                      skip: frozenset[str] = frozenset()) -> list[FollowUp]:
    """Turn the model's suggestions into safe Gmail searches. The model only chooses a
    sender domain and a few plain words; the search itself is built here, always limited to
    the scan's period and never sent mail or chats. Anything else is dropped."""
    out, queries = [], set()
    for reason, sender, words in suggestions:
        sender = sender.strip().lower().removeprefix("@")
        if "@" in sender:
            sender = sender.split("@")[-1]
        if sender and (not _DOMAIN.match(sender) or len(sender) > 100):
            continue
        if sender:
            sender = registered_domain("x@" + sender)
            if sender in skip:
                continue
        clean = tuple(dict.fromkeys(w.strip().lower() for w in words if _WORD.match(w.strip()) and w.strip().lower() not in {"or", "and", "around"}))[:4]
        if not clean or (not sender and len(clean) < 2):      # one word from anyone is far too wide
            continue
        parts = [f"after:{_epoch(since)}", "-in:chats", "-in:sent"]
        if sender:
            parts.append(f"from:({sender})")
        elif skip:
            parts.append(f"-from:({' OR '.join(sorted(skip)[:MAX_EXCLUDED])})")
        # Without a sender, adding a second word must narrow the search.
        joiner = " OR " if sender else " "
        parts.append("(" + joiner.join(clean) + ")")
        query = " ".join(parts)
        if query not in queries:
            queries.add(query)
            out.append(FollowUp(reason, sender, clean, query))
        if len(out) == FOLLOWUP_SEARCHES:
            break
    return out


def summary_lines(heads: list[tuple[str, str, str]]) -> list[str]:
    """What the first search found, one line per sender, for the model to plan from."""
    by_sender: dict[str, list[str]] = {}
    for _, sender, subject in heads:
        name, address = parseaddr(sender)
        domain = registered_domain(address or sender)
        subjects = by_sender.setdefault(domain, [name] if name else [])
        if len(subjects) < 3 and subject[:80] not in subjects:
            subjects.append(subject[:80])
    return [f"{domain}: " + " | ".join(parts) for domain, parts in by_sender.items()]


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


# 58k units for metadata + raw messages at capacity, plus searches and follow-ups.
THOROUGH = Limits(per_service=12, per_service_promotions=6, per_service_latest=6, general_budget=780,
                  promotions_limit=130, max_listed=1400, max_full=500)


@dataclass
class SearchStats:
    """What the Gmail part of a scan did (shown on the results page), and how far it is."""
    searches: int = 0
    listed: int = 0               # different emails the searches found (within their limits)
    more_available: bool = False  # a search had more results than its share: some emails were not looked at
    headers_read: int = 0
    downloaded: int = 0
    by_service: dict[str, int] = field(default_factory=dict)   # known service -> emails its searches found
    route_hits: dict[str, int] = field(default_factory=dict)
    route_selected: dict[str, int] = field(default_factory=dict)
    followups: list[FollowUp] = field(default_factory=list)    # searches the AI model suggested
    followup_note: str = ""       # why there were no follow-up searches, if something went wrong
    followup_downloaded: int = 0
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

    The app shows Google's page in a system sign-in sheet that has no session cookie, so
    the web flow (which keeps the state in the session) cannot be used. Instead each state
    is kept here with the user who started it: start -> Google -> /scan/google/callback
    claims it (once, within TTL_SECONDS) and starts that user's background scan -> back to
    the app, which follows the scan with GET /api/scan/status."""

    TTL_SECONDS = 600

    def __init__(self):
        self._pending: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        for state in [k for k, (_, created) in self._pending.items() if now - created > self.TTL_SECONDS]:
            del self._pending[state]

    def start(self, user_id: int) -> str:
        state = "app-" + secrets.token_urlsafe(24)
        with self._lock:
            now = time.monotonic()
            self._prune(now)
            self._pending[state] = (user_id, now)
        return state

    def claim(self, state: str) -> int | None:
        """Google came back: the user who started this sign-in in the app, or None
        (not an app sign-in, already used, or expired)."""
        with self._lock:
            self._prune(time.monotonic())
            pending = self._pending.pop(state, None)
        return pending[0] if pending else None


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


def _interleave(groups, weights=None):
    """Take turns across queues, redistributing unused slots and skipping duplicate IDs."""
    active = deque((iter(group), weight) for group, weight in
                   zip(groups, weights or [1] * len(groups), strict=True))
    seen = set()
    while active:
        items, weight = active.popleft()
        taken = 0
        for item in items:
            if item not in seen:
                seen.add(item)
                yield item
                taken += 1
                if taken == weight:
                    active.append((items, weight))
                    break


def _message_ids(token: str, since: date, today: date, stats: SearchStats,
                 skip: frozenset[str] = frozenset(), limits: Limits | None = None,
                 evidence: dict[str, set[str]] | None = None) -> list[str]:
    """Share the header budget across routes, then across senders or months within each."""
    limits = limits or standard_limits()
    exclude = tuple(sorted(skip))
    windows = time_windows(since, today)
    per_window = max(10, limits.general_budget // len(windows))
    services = {name: tuple(d for d in domains if d not in skip)
                for name, domains in service_domains().items()}

    def service_search(pair):
        name, domains = pair
        ids = []
        for promo, words, cap in [(False, True, limits.per_service),
                                  (True, True, limits.per_service_promotions),
                                  (False, False, limits.per_service_latest)]:
            if cap:
                query = search_query(since, senders=domains, promotions=promo, words=words)
                ids.extend(_search(token, query, cap, stats, False))
        return name, list(dict.fromkeys(ids))

    def window_search(window):
        after, before = window

        def query(terms=(), subject=False, promotions=None):
            return search_query(after, until=before, exclude=exclude, terms=terms,
                                subject_only=subject, promotions=promotions)

        return {
            "Subject": _search(token, query(promotions=False), per_window, stats),
            "Subscription subjects": _search(token, query(STRONG_SUBJECTS, True), per_window // 2, stats),
            "Renewal phrases": _search(token, query(RECURRING_TERMS), per_window // 2, stats),
            "Status changes": _search(token, query(STATUS_TERMS), per_window // 2, stats),
        }

    def platform_search(domain):
        # A burst of recent purchases must not bury older app subscriptions.
        # Spread each platform's requests across the same windows as the subject search.
        cap = max(4, per_window // 3)
        batches = []
        for after, before in windows:
            query = search_query(after, until=before, senders=(domain,), promotions=None, terms=PLATFORM_TERMS)
            batches.append(_search(token, query, cap, stats))
        return list(_interleave(batches))

    # Fail fast on auth or quota errors before scheduling concurrent requests.
    months = [window_search(windows[0])]
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        known = dict(pool.map(service_search, [(k, v) for k, v in services.items() if v]))
        stats.by_service = {name: len(ids) for name, ids in known.items() if ids}
        months.extend(pool.map(window_search, windows[1:]))
        platforms = list(pool.map(platform_search, sorted(PLATFORMS - skip)))

    routes = {"Known services": list(_interleave(list(known.values())))}
    for name in months[0]:
        routes[name] = list(_interleave([m[name] for m in months]))
    routes["Billing platforms"] = list(_interleave(platforms))
    routes["Promotions"] = (_search(token, search_query(since, promotions=True, exclude=exclude),
                                     limits.promotions_limit, stats) if limits.promotions_limit else [])

    # Attribute overlapping hits to every matching route for diagnostics and ranking.
    weights = {"Known services": 5, "Subject": 3, "Subscription subjects": 3, "Renewal phrases": 3,
               "Status changes": 2, "Billing platforms": 3, "Promotions": 1}
    merged = list(_interleave(list(routes.values()), [weights[k] for k in routes]))
    if len(merged) > limits.max_listed:
        stats.more_available = True
    ids = merged[:limits.max_listed]
    selected = set(ids)
    for route, hits in routes.items():
        matches = selected.intersection(hits)
        stats.route_hits[route] = len(hits)
        stats.route_selected[route] = len(matches)
        if evidence is not None:
            for mid in matches:
                evidence.setdefault(mid, set()).add(route)
    return ids


def _sender_and_subject(token: str, message_id: str) -> tuple[str, str, str, date | None]:
    query = urllib.parse.urlencode({
        "format": "metadata", "metadataHeaders": ["From", "Subject", "Date"],
        "fields": "internalDate,payload(headers)",
    }, doseq=True)
    reply = _call("GET", f"{GMAIL_URL}/messages/{urllib.parse.quote(message_id)}?{query}",
                  token=token, cost=COST_HEADERS)
    headers = {h.get("name", "").lower(): h.get("value", "") for h in reply.get("payload", {}).get("headers", [])}
    try:
        day = datetime.fromtimestamp(int(reply["internalDate"]) / 1000, timezone.utc).date()
    except (KeyError, TypeError, ValueError, OSError, OverflowError):
        try:
            day = parsedate_to_datetime(headers.get("date", "")).date()
        except (TypeError, ValueError, OverflowError):
            day = None
    return message_id, headers.get("from", ""), headers.get("subject", ""), day


_STATUS = re.compile(r"\b(?:cancelled|canceled|cancellation|expired|refunded|refund|failed|declined|paused)\b"
                     r"|price (?:change|increase)|取消|退款|到期|失败|失敗", re.I)
_RECURRING = re.compile(r"\b(?:subscriptions?|membership|renew\w*|recurring|trial|autopay|annual|yearly)\b"
                        r"|订阅|訂閱|续费|續費|会员|會員|试用|試用", re.I)
_RECEIPT = re.compile(r"\b(?:payments?|receipts?|invoices?|charged|paid|billing)\b|收据|收據|付款|扣款|账单|帳單", re.I)
_REFERENCE = re.compile(r"#\d+|\b\d{4,}\b")


def pick_emails(heads: list[tuple[str, str, str]], limit: int | None = None, *,
                dates: dict[str, date | None] | None = None,
                evidence: dict[str, set[str]] | None = None) -> list[str]:
    """Prefer distinct events and merchants. Keep cross-month evidence and avoid
    collapsing platform receipts whose actual service is only visible in the body."""
    limit = MAX_FULL_EMAILS if limit is None else limit
    dates, evidence = dates or {}, evidence or {}
    groups = defaultdict(list)
    for mid, sender, subject in heads:
        domain = registered_domain(parseaddr(sender)[1] or sender)
        title = " ".join(_REFERENCE.sub("#", subject.casefold()).split())
        groups[domain, title].append(mid)

    # Keep each platform in its own rotation, even if all its receipts look identical.
    primary, history, platforms, extras = (defaultdict(list) for _ in range(4))
    for (domain, title), ids in groups.items():
        ids.sort(key=lambda mid: dates.get(mid) or date.min, reverse=True)
        months = set()
        for index, mid in enumerate(ids):
            routes = evidence.get(mid, set())
            status = "Status changes" in routes or _STATUS.search(title)
            recurring = "Renewal phrases" in routes or _RECURRING.search(title)
            receipt = _RECEIPT.search(title) or "Billing platforms" in routes
            priority = 0 if status else 1 if recurring else 2 if receipt else 3
            day = dates.get(mid)
            month = (day.year, day.month) if day else None
            entry = (priority, -(day or date.min).toordinal(), mid)
            if domain in PLATFORMS and (receipt or recurring or status):
                platforms[domain].append(entry)
            elif index == 0 or status:
                primary[domain].append(entry)
            elif (status or recurring or receipt) and month and month not in months and len(months) < 4:
                history[domain].append(entry)
            elif status or recurring or receipt:
                extras[domain].append(entry)
            months.add(month)

    def rotate(queues):
        for rows in queues.values():
            rows.sort(key=lambda row: row[:2])
        ordered = sorted(queues.values(), key=lambda rows: rows[0][:2])
        return list(_interleave([[mid for _, _, mid in rows] for rows in ordered]))

    # One first pass for varied evidence. Additional repeats fill otherwise unused slots.
    picks = list(_interleave([rotate(primary), rotate(platforms), rotate(history)]))
    if len(picks) < limit:
        picks.extend(rotate(extras))
    return list(dict.fromkeys(picks))[:limit]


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
                 planner=None, on_message: Callable[[MailMessage], None] | None = None) -> list[MailMessage]:
    """Emails received since `since` that look like receipts / billing emails.

    1. Gmail searches by sender, subject, and specific phrases in independent queues.
    2. When needed, rank headers by evidence, sender and month (20 units each).
    3. Download the chosen emails whole (60 units each).
    4. With a planner (the local AI model), it looks at what was found and suggests up to
       8 more searches; their new emails are downloaded too (at most FOLLOWUP_DOWNLOADS).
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
    evidence = {}
    ids = _message_ids(token, since, today or date.today(), stats, skip, limits, evidence)
    stats.listed = len(ids)
    heads = []
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        if len(ids) > limits.max_full:
            stats.start("Reading senders, subjects and dates", len(ids))
            rows = list(pool.map(counted(_sender_and_subject), ids))
            heads = [(mid, sender, subject) for mid, sender, subject, _ in rows
                     if registered_domain(parseaddr(sender)[1] or sender) not in skip]
            dates = {mid: day for mid, _, _, day in rows}
            stats.headers_read = len(rows)
            ids = pick_emails(heads, limits.max_full, dates=dates, evidence=evidence)
            stats.more_available = True
        stats.start("Downloading emails", len(ids))
        messages = [m for m in pool.map(counted(download), ids) if m]
        messages = [m for m in messages if registered_domain(m.sender_email) not in skip]
        if planner is not None:
            messages += _follow_up(token, since, skip, planner, stats, pool, counted(download), set(ids),
                                   heads or [("", f"{m.sender_name} <{m.sender_email}>", m.subject) for m in messages])
    stats.downloaded = len(messages)
    return messages


def _follow_up(token, since, skip, planner, stats, pool, download, downloaded: set[str],
               heads: list[tuple[str, str, str]]) -> list[MailMessage]:
    """The "agent" step: the model reads what the first search found and suggests more searches."""
    stats.start("AI is planning follow-up searches")
    try:
        suggestions = planner(summary_lines(heads))
    except Exception as problem:            # the model is optional: never let it stop the scan
        stats.followup_note = f"No follow-up searches: {problem}"
        return []
    stats.followups = followup_searches(suggestions, since, skip)
    stats.start("Follow-up searches", len(stats.followups))
    fresh: list[str] = []
    for followup in stats.followups:
        room = min(FOLLOWUP_PER_SEARCH, FOLLOWUP_DOWNLOADS - len(fresh))
        hits = _search(token, followup.query, FOLLOWUP_PER_SEARCH * 3, stats, False) if room else []
        found = [i for i in hits if i not in downloaded and i not in fresh][:room]
        followup.found = len(found)
        fresh += found
        stats.done += 1
    stats.start("Downloading follow-up emails", len(fresh))
    more = [m for m in pool.map(download, fresh) if m]
    more = [m for m in more if registered_domain(m.sender_email) not in skip]
    stats.followup_downloaded = len(more)
    return more


def scan_gmail(client: GoogleClient, code: str, redirect_uri: str, since: date,
               today: date | None = None, skip: frozenset[str] = frozenset(), limits: Limits | None = None,
               stats: SearchStats | None = None, planner=None,
               on_message: Callable[[MailMessage], None] | None = None) -> tuple[list[MailMessage], SearchStats]:
    """The whole visit: code -> token -> emails, then the token is revoked."""
    stats = stats if stats is not None else SearchStats()
    stats.start("Signing in to Gmail")
    token = exchange_code(client, code, redirect_uri)
    try:
        return fetch_recent(token, since, today, stats, skip, limits, planner, on_message), stats
    finally:
        revoke(token)
