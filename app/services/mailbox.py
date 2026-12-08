"""
Read recent emails from a mailbox over IMAP, the standard protocol mail apps use.

Privacy and safety rules:
- Only the providers listed below can be used; the server never connects to an
  address typed in by a user.
- The password (an "app password") is used for this one connection only. It is
  never saved, logged or sent back.
- The inbox is opened read-only and emails are fetched with BODY.PEEK, so
  nothing is changed and no email is marked as read.
- First only subject / sender headers are downloaded; full emails only for the
  ones that look like receipts or billing emails. Emails stay in memory and are
  thrown away after the scan.
"""

from __future__ import annotations

import imaplib
import ssl
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import date
from email import message_from_bytes, policy

from app.core.email_scan import MailMessage, gmail_link, looks_relevant, parse_message


@dataclass(frozen=True)
class Provider:
    name: str
    host: str
    app_password_help: str      # where to create an app password


PROVIDERS = {
    "gmail": Provider("Gmail", "imap.gmail.com", "https://myaccount.google.com/apppasswords"),
    "yahoo": Provider("Yahoo Mail", "imap.mail.yahoo.com", "https://login.yahoo.com/account/security"),
    "icloud": Provider("iCloud Mail", "imap.mail.me.com", "https://account.apple.com/"),
    "aol": Provider("AOL Mail", "imap.aol.com", "https://login.aol.com/account/security"),
}

IMAP_PORT = 993
TIMEOUT_SECONDS = 30
MAX_HEADERS = 1500          # newest emails checked by subject / sender
MAX_FULL_EMAILS = 200       # full emails downloaded at most
PARTIAL_BYTES = 150_000     # only the first 150 KB of each email (receipts are small)

# Tests replace this with a fake mailbox
IMAP_FACTORY = imaplib.IMAP4_SSL

_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


class MailboxError(Exception):
    """A problem to show to the user (never contains the password)."""


def _imap_date(d: date) -> str:
    return f"{d.day:02d}-{_MONTHS[d.month - 1]}-{d.year}"      # IMAP wants e.g. 06-Dec-2026


def _batches(items: list, size: int):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def fetch_recent(provider_key: str, address: str, password: str, since: date) -> list[MailMessage]:
    """Emails received since `since` that look like receipts / billing emails."""
    provider = PROVIDERS.get(provider_key)
    if provider is None:
        raise MailboxError("Unknown email provider.")
    if not address.strip() or not password:
        raise MailboxError("Enter your email address and an app password.")

    try:
        conn = IMAP_FACTORY(provider.host, IMAP_PORT, ssl_context=ssl.create_default_context(),
                            timeout=TIMEOUT_SECONDS)
    except (OSError, imaplib.IMAP4.error):
        raise MailboxError(f"Could not connect to {provider.name}. Check your internet connection "
                           "and try again.") from None
    try:
        try:
            conn.login(address.strip(), password)
        except imaplib.IMAP4.error:
            raise MailboxError(
                f"{provider.name} did not accept the sign-in. Use an app password (not your normal "
                f"password) and make sure IMAP is enabled. Create one at {provider.app_password_help}") from None

        status, _ = conn.select("INBOX", readonly=True)
        if status != "OK":
            raise MailboxError("Could not open the inbox.")
        status, data = conn.search(None, "SINCE", _imap_date(since))
        ids = data[0].split() if status == "OK" and data and data[0] else []
        ids = ids[-MAX_HEADERS:]

        # Step 1: subject and sender only
        relevant = []
        for batch in _batches(ids, 100):
            status, data = conn.fetch(b",".join(batch), "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])")
            if status != "OK":
                continue
            for item in data:
                if isinstance(item, tuple) and len(item) == 2:
                    headers = message_from_bytes(item[1], policy=policy.default)
                    if looks_relevant(str(headers.get("Subject", "")), str(headers.get("From", ""))):
                        relevant.append(item[0].split()[0])

        # Step 2: the start of each relevant email
        messages = []
        for batch in _batches(relevant[-MAX_FULL_EMAILS:], 25):
            status, data = conn.fetch(b",".join(batch), f"(BODY.PEEK[]<0.{PARTIAL_BYTES}>)")
            if status != "OK":
                continue
            for item in data:
                if isinstance(item, tuple) and len(item) == 2:
                    message = parse_message(item[1])
                    if message:
                        if provider_key == "gmail":
                            message.link = gmail_link(message.message_id, address.strip())
                        messages.append(message)
        return messages
    except (OSError, imaplib.IMAP4.error):
        raise MailboxError(f"The connection to {provider.name} was interrupted. Please try again.") from None
    finally:
        try:
            conn.logout()
        except Exception:
            pass


class ScanThrottle:
    """At most `limit` mailbox sign-ins per user per `window` seconds, so the app
    cannot be used to guess someone's mail password."""

    def __init__(self, limit: int = 5, window: float = 600):
        self.limit, self.window = limit, window
        self._attempts: dict[int, deque] = defaultdict(deque)

    def allow(self, user_id: int) -> bool:
        now = time.monotonic()
        attempts = self._attempts[user_id]
        while attempts and now - attempts[0] > self.window:
            attempts.popleft()
        if len(attempts) >= self.limit:
            return False
        attempts.append(now)
        return True
