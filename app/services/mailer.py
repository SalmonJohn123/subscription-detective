"""
Sending email: reminder emails and the "send a test email" button.

Three ways, chosen from the settings (see make_mailer):
- SmtpMailer: really sends, through a mail server such as Gmail's (smtp.gmail.com
  with an app password), set with SD_SMTP_HOST / SD_SMTP_USER / SD_SMTP_PASSWORD.
- OutboxMailer: no mail server set up, so each email is saved as an .eml file in
  instance/outbox. Double-click one to open it in a mail app. Good for trying it out.
- MemoryMailer: keeps emails in a list (used by the tests).

The SMTP password only ever comes from an environment variable; it is never stored
in the database or shown on a page.
"""

from __future__ import annotations

import smtplib
import ssl
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path

from app.config import PROJECT_ROOT, Settings

TIMEOUT_SECONDS = 20


class MailError(Exception):
    """Sending failed; the message is safe to show (it never contains the password)."""


@dataclass
class OutgoingEmail:
    to: str
    subject: str
    text: str
    html: str | None = None


def build_message(email: OutgoingEmail, sender: str) -> EmailMessage:
    """A standard email with a plain-text part and (optionally) an HTML part.
    EmailMessage refuses line breaks in headers, so a subject or address can never
    smuggle in extra headers."""
    message = EmailMessage()
    message["From"] = sender
    message["To"] = email.to
    message["Subject"] = email.subject
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid(domain="subscription-detective.local")
    message.set_content(email.text)
    if email.html:
        message.add_alternative(email.html, subtype="html")
    return message


class MemoryMailer:
    description = "Emails are not sent (kept in memory)."

    def __init__(self, sender: str = "Subscription Detective <reminders@localhost>"):
        self.sender = sender
        self.sent: list[EmailMessage] = []

    def send(self, email: OutgoingEmail) -> None:
        self.sent.append(build_message(email, self.sender))


@dataclass
class OutboxMailer:
    folder: Path
    sender: str = "Subscription Detective <reminders@localhost>"
    description: str = field(init=False)

    def __post_init__(self):
        try:
            where = self.folder.resolve().relative_to(PROJECT_ROOT).as_posix()     # e.g. instance/outbox
        except ValueError:
            where = str(self.folder)
        self.description = f"No mail server is set up, so emails are saved as files in {where}."

    def send(self, email: OutgoingEmail) -> None:
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            name = f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}.eml"
            (self.folder / name).write_bytes(bytes(build_message(email, self.sender)))
        except OSError:
            raise MailError(f"Could not save the email in {self.folder}.") from None


@dataclass
class SmtpMailer:
    host: str
    port: int
    username: str | None
    password: str | None
    sender: str
    description: str = field(init=False)

    def __post_init__(self):
        self.description = f"Emails are sent through {self.host}."

    def send(self, email: OutgoingEmail) -> None:
        message = build_message(email, self.sender)
        context = ssl.create_default_context()
        try:
            if self.port == 465:                       # SSL from the start
                server = smtplib.SMTP_SSL(self.host, self.port, timeout=TIMEOUT_SECONDS, context=context)
            else:                                      # plain, then upgraded with STARTTLS
                server = smtplib.SMTP(self.host, self.port, timeout=TIMEOUT_SECONDS)
                server.starttls(context=context)
            with server:
                if self.username:
                    server.login(self.username, self.password or "")
                server.send_message(message)
        except smtplib.SMTPAuthenticationError:
            raise MailError(f"{self.host} did not accept the sign-in. Check SD_SMTP_USER and SD_SMTP_PASSWORD "
                            "(for Gmail, use an app password).") from None
        except (smtplib.SMTPException, OSError):
            raise MailError(f"Could not send the email through {self.host}. Please try again later.") from None


def make_mailer(settings: Settings):
    if settings.smtp_host:
        sender = settings.mail_from or settings.smtp_user or "reminders@localhost"
        return SmtpMailer(settings.smtp_host, settings.smtp_port, settings.smtp_user, settings.smtp_password,
                          f"Subscription Detective <{sender}>" if "<" not in sender else sender)
    if settings.outbox_dir:
        return OutboxMailer(settings.outbox_dir)
    return MemoryMailer()
