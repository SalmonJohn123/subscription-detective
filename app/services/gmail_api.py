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
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timezone
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr
from pathlib import Path

from app.core.email_scan import SENDER_DOMAINS, MailMessage, gmail_link, parse_message, registered_domain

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
MAX_LISTED = 200             # newest matching emails looked at (sender / subject)
MAX_FULL_EMAILS = 50         # whole emails downloaded at most

RETRY_SECONDS = 2.0          # first wait when Google is busy (tests set 0)
QUOTA_WAIT_SECONDS = 30.0    # wait when the per-minute limit was hit anyway (tests set 0)

# Gmail searches on its own servers, so only likely emails are listed and downloaded.
# Whole words (Gmail matches words, not parts of words), like PREFILTER in email_scan.
SUBJECT_WORDS = (
    "subscription", "subscriptions", "subscribed", "membership", "premium", "plan", "renew", "renewal",
    "renews", "renewed", "trial", "cancel", "cancelled", "canceled", "cancellation", "receipt", "invoice",
    "payment", "charged", "billing", "bill", "price",
    "订阅", "会员", "续费", "扣款", "账单", "支付", "试用", "取消",
)


def search_query(since: date) -> str:
    after = int(datetime(since.year, since.month, since.day, tzinfo=timezone.utc).timestamp())
    words = " OR ".join(SUBJECT_WORDS)
    senders = " OR ".join(sorted(SENDER_DOMAINS))
    return f"after:{after} -in:chats -in:sent (subject:({words}) OR from:({senders}))"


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


def _message_ids(token: str, since: date) -> list[str]:
    """Ids of likely emails, newest first. Gmail does the searching."""
    ids, page_token = [], None
    while len(ids) < MAX_LISTED:
        params = {"q": search_query(since), "maxResults": 100}
        if page_token:
            params["pageToken"] = page_token
        reply = _call("GET", f"{GMAIL_URL}/messages?{urllib.parse.urlencode(params)}", token=token, cost=COST_LIST)
        ids += [m["id"] for m in reply.get("messages", []) if m.get("id")]
        page_token = reply.get("nextPageToken")
        if not page_token:
            break
    return ids[:MAX_LISTED]


def _sender_and_subject(token: str, message_id: str) -> tuple[str, str, str]:
    query = urllib.parse.urlencode({"format": "metadata", "metadataHeaders": ["From", "Subject"]}, doseq=True)
    reply = _call("GET", f"{GMAIL_URL}/messages/{urllib.parse.quote(message_id)}?{query}",
                  token=token, cost=COST_HEADERS)
    headers = {h.get("name", "").lower(): h.get("value", "") for h in reply.get("payload", {}).get("headers", [])}
    return message_id, headers.get("from", ""), headers.get("subject", "")


def pick_emails(heads: list[tuple[str, str, str]], limit: int | None = None) -> list[str]:
    """From (id, sender, subject), newest first, keep one email per kind of message:
    a service sends the same "Your receipt" every month, and the newest one is enough
    (old ones only cost quota). Numbers are ignored, so "Order #123" and "Order #456" match."""
    seen, picked = set(), []
    for message_id, sender, subject in heads:
        _, address = parseaddr(sender)
        template = "".join(ch for ch in subject.lower() if not ch.isdigit()).split()
        key = (registered_domain(address or sender), " ".join(template))
        if key not in seen:
            seen.add(key)
            picked.append(message_id)
    return picked[:MAX_FULL_EMAILS if limit is None else limit]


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


def fetch_recent(token: str, since: date) -> list[MailMessage]:
    """Emails received since `since` that look like receipts / billing emails.

    1. Gmail searches by subject words and known senders (cheap).
    2. If there are many, read just sender + subject and drop repeats (20 units each).
    3. Download the chosen emails whole (60 units each).
    Requests are paced to stay under Gmail's per-minute limit, so a big inbox takes longer."""
    ids = _message_ids(token, since)
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        if len(ids) > MAX_FULL_EMAILS:
            heads = list(pool.map(lambda message_id: _sender_and_subject(token, message_id), ids))
            ids = pick_emails(heads)
        messages = list(pool.map(lambda message_id: _full_message(token, message_id), ids))
    return [m for m in messages if m]


def scan_gmail(client: GoogleClient, code: str, redirect_uri: str, since: date) -> list[MailMessage]:
    """The whole visit: code -> token -> emails, then the token is revoked."""
    token = exchange_code(client, code, redirect_uri)
    try:
        return fetch_recent(token, since)
    finally:
        revoke(token)
