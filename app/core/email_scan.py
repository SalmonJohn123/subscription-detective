"""
Find subscriptions in emails: receipts, renewal notices, trial endings, price
changes and cancellations.

This module only works on email *content* that it is given: it never connects
to a mailbox and never stores anything. Detection is rule-based (keywords and
patterns), so every suggestion can be explained, and the user always reviews
the results before anything is added.

An email becomes a finding only if it
1. is about a subscription (a known service sends it, or it mentions a
   subscription / membership / renewal ...), and
2. reads like one of the five kinds above (promotions like "3 months for $0.99"
   usually do not, so they are left out).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from email import message_from_bytes, policy
from email.utils import parseaddr, parsedate_to_datetime
from urllib.parse import quote, urlencode
from html.parser import HTMLParser

from app.core.billing import nth_due_date, roll_forward
from app.core.categories import KNOWN_SERVICES

MAX_BODY_CHARS = 20_000          # receipts are short; this is plenty
MAX_UPLOAD_BYTES = 25_000_000
MAX_MESSAGES = 2000


@dataclass
class MailMessage:
    subject: str
    sender_name: str
    sender_email: str
    date: date
    body: str
    message_id: str = ""     # the email's Message-ID header, without < >
    link: str = ""           # where the user can open this email (webmail), if known


def gmail_link(message_id: str, account: str = "") -> str:
    """A Gmail web link that opens one email, found by its Message-ID.
    `account` picks the right Google account when several are signed in."""
    if not message_id:
        return ""
    query = "?" + urlencode({"authuser": account}) if account else ""
    return f"https://mail.google.com/mail/u/{query}#search/" + quote(f"rfc822msgid:{message_id}", safe="")


def apple_mail_link(message_id: str) -> str:
    """A message: link that opens the email in Apple Mail (iPhone, iPad, Mac),
    if the account it was sent to is set up there."""
    return "message://" + quote(f"<{message_id}>", safe="") if message_id else ""


# ============================================================
# Reading emails
# ============================================================
class _TextExtractor(HTMLParser):
    """HTML email -> plain text (drops <script>, <style> and <head>)."""
    BLOCK_TAGS = {"br", "p", "div", "tr", "li", "h1", "h2", "h3", "h4", "table", "section"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self._skip += 1
        elif tag in self.BLOCK_TAGS:
            self.parts.append("\n")
        elif tag == "td":
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head") and self._skip:
            self._skip -= 1
        elif tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(markup: str) -> str:
    parser = _TextExtractor()
    parser.feed(markup)
    parser.close()
    text = re.sub(r"[ \t\xa0‌]+", " ", "".join(parser.parts))
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def parse_message(raw: bytes) -> MailMessage | None:
    """One raw email (RFC 822 bytes) -> MailMessage, or None if it cannot be read."""
    try:
        msg = message_from_bytes(raw, policy=policy.default)
        sent = parsedate_to_datetime(str(msg["Date"])).date()
    except Exception:                       # untrusted input: any parsing problem means "skip it"
        return None
    subject = " ".join(str(msg.get("Subject", "") or "").split())
    name, address = parseaddr(str(msg.get("From", "") or ""))
    message_id = " ".join(str(msg.get("Message-ID", "") or "").split()).strip("<>")
    body = ""
    try:
        part = msg.get_body(preferencelist=("plain", "html"))
        if part is not None:
            content = part.get_content()
            body = html_to_text(content) if part.get_content_type() == "text/html" else content
    except Exception:
        body = ""
    return MailMessage(subject, name.strip(), address.strip().lower(), sent, body[:MAX_BODY_CHARS],
                       message_id=message_id[:500])


_MBOX_FROM_LINE = re.compile(rb"^From [^\r\n]*\r?\n", re.M)


def split_mbox(data: bytes) -> list[bytes]:
    """An .mbox file (many emails in one file, e.g. a Google Takeout export) -> raw emails."""
    starts = [m.start() for m in _MBOX_FROM_LINE.finditer(data)]
    messages = []
    for i, start in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else len(data)
        chunk = data[start:end].split(b"\n", 1)
        if len(chunk) == 2:
            # lines in the body that start with "From " were escaped as ">From " when saved
            messages.append(re.sub(rb"^>(>*From )", rb"\1", chunk[1], flags=re.M))
    return messages


def messages_from_files(files: list[tuple[str, bytes]]) -> list[MailMessage]:
    """Uploaded .eml / .mbox files -> emails. Raises ValueError for unusable uploads."""
    if not files:
        raise ValueError("Please choose at least one .eml or .mbox file.")
    if sum(len(data) for _, data in files) > MAX_UPLOAD_BYTES:
        raise ValueError(f"The files are too large together (limit {MAX_UPLOAD_BYTES // 1_000_000} MB). "
                         "Export fewer emails, or scan your Gmail instead.")
    raws: list[bytes] = []
    for name, data in files:
        if name.lower().endswith(".mbox") or data.startswith(b"From "):
            raws.extend(split_mbox(data))
        else:
            raws.append(data)
    messages = [m for m in (parse_message(raw) for raw in raws[-MAX_MESSAGES:]) if m]
    if not messages:
        raise ValueError("No emails could be read from these files. Use .eml files or an .mbox export.")
    return messages


# ============================================================
# Patterns
# ============================================================
def _rx(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.I)


# Traditional Chinese characters that appear in billing emails, mapped to simplified, so
# one set of Chinese rules reads both ("您的高級方案即將延續" -> "您的高级方案即将延续").
_TRADITIONAL = ("訂订閱阅會会員员續续費费帳账賬账單单試试據据將将動动價价漲涨調调銷销確确認认額额實实總总計计"
                "個个們们時时間间過过達达終终結结開开啟启證证號号戶户錢钱幣币換换變变舊旧處处務务經经預预約约"
                "應应這这為为於于與与從从後后還还進进當当現现發发劃划繳缴優优減减訊讯郵邮綁绑體体驗验級级")
_TO_SIMPLIFIED = str.maketrans(_TRADITIONAL[0::2], _TRADITIONAL[1::2])


def to_simplified(text: str) -> str:
    return text.translate(_TO_SIMPLIFIED)


SUBSCRIPTION_SIGNAL = _rx(
    r"subscri|membership|\bmember\b|premium|\bplan\b|renew|recurring|auto-?pay|billing|"
    r"free trial|订阅|会员|续费|续订|自动延续|自动扣款|连续包月")

# Ordered: the first kind that matches wins
KINDS = [
    ("cancelled", _rx(r"\b(has been|have been|was|is now|been|successfully) cancel+ed\b|cancellation (is |has been )?"
                      r"confirm|subscription (has )?ended|sorry to see you go|已取消|取消成功|退订成功")),
    ("price_change", _rx(r"price (change|increase|update)|(new|updated) (price|pricing)|prices? (is|are|will be) "
                         r"(changing|going up|increasing)|涨价|价格调整|价格变更|调整价格")),
    ("trial", _rx(r"free trial|trial (period )?(ends|ending|will end|is ending|expires)|your trial|试用")),
    ("upcoming", _rx(r"(will|is going to|is set to) (auto[- ]?)?renew|upcoming (renewal|payment|charge|bill)|"
                     r"renews (on|soon|in)|renewal (reminder|notice)|(will|we'll|we will) (be )?charge|"
                     r"即将续费|即将扣款|续费提醒|到期提醒|即将延续|自动延续|即将续订|自动续订")),
    # A new subscription confirmed ("Your X Subscription is ready", "Thanks for subscribing")
    ("started", _rx(r"subscription is (now )?(ready|active|confirmed|live)|(subscription|membership) (has )?"
                    r"(started|begun|been activated|is now active)|thanks? (you )?for subscribing|you('re| are) "
                    r"(now )?subscribed to|welcome to (your )?[\w+ ]{1,30}(premium|plus|pro|membership)\b|"
                    r"订阅成功|开通成功|会员已开通|已成功开通|订阅已生效")),
    ("receipt", _rx(r"receipt|invoice|payment (received|confirm|successful|processed|was successful)|"
                    r"thank(s| you) for your (payment|purchase|subscription|order)|you('ve| have) been (charged|billed)|"
                    r"successfully (renewed|charged|paid)|has been renewed|billing statement|was successful|"
                    r"收据|账单|扣款成功|支付成功|续费成功|付款成功")),
]

# Cheap first check on subject and sender only (used before downloading full emails)
PREFILTER = _rx(r"subscri|membership|premium|plan\b|renew|trial|cancel|receipt|invoice|payment|charged|billing|"
                r"\bbill\b|order|price|订阅|会员|续费|续订|延续|扣款|账单|支付|试用|取消")

AMOUNT = re.compile(
    r"(?P<cur>US\$|USD ?|CA\$|A\$|\$|€|£|¥|￥|EUR ?|GBP ?|CNY ?|RMB ?)\s?(?P<num>\d{1,6}(?:,\d{3})*(?:\.\d{1,2})?)"
    r"|(?P<num2>\d{1,6}(?:,\d{3})*(?:\.\d{2})?) ?(?P<cur2>USD|EUR|GBP|CNY|元)", re.I)
_CURRENCY_CODES = {"$": "USD", "us$": "USD", "usd": "USD", "ca$": "CAD", "a$": "AUD", "€": "EUR", "eur": "EUR",
                   "£": "GBP", "gbp": "GBP", "¥": "CNY", "￥": "CNY", "cny": "CNY", "rmb": "CNY", "元": "CNY"}
AMOUNT_LINE_HINT = _rx(r"total|amount|charged|charge|paid|billed|price|renew|plan|subscription|"
                       r"合计|总计|金额|实付|价格|扣款")

CYCLES = [
    ("quarterly", _rx(r"quarterly|every (3|three) months|3-month|per quarter|每季度|季付|包季")),
    ("yearly", _rx(r"/ ?(yr|year)\b|per year|a year\b|annual|yearly|every year|12 months|每年|年付|包年|/年")),
    ("weekly", _rx(r"/ ?(wk|week)\b|per week|a week\b|weekly|every week|每周|周付")),
    ("monthly", _rx(r"/ ?(mo|month)\b|per month|a month\b|monthly|every month|每月|月付|包月|/月")),
]

DATE_KEYWORDS = _rx(r"renew\w*|next (billing|payment|charge|bill)|will be (charged|billed)|billing date|"
                    r"due( date| on)?|trial (ends|ending|will end|expires)|ends on|expires? on|"
                    r"续费|扣款|到期|下次")
_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_MONTH_NAME = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
DATE_PATTERNS = [
    (re.compile(_MONTH_NAME + r"\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", re.I), ("mon", "d", "y")),
    (re.compile(r"(\d{1,2})\s+" + _MONTH_NAME + r",?\s+(\d{4})", re.I), ("d", "mon", "y")),
    (re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})"), ("y", "m", "d")),
    (re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})"), ("m", "d", "y")),
    (re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日"), ("y", "m", "d")),
]

# Sender domain -> service name
SENDER_DOMAINS = {
    "netflix.com": "Netflix", "spotify.com": "Spotify", "hulu.com": "Hulu", "hulumail.com": "Hulu",
    "disneyplus.com": "Disney+", "youtube.com": "YouTube Premium", "hbomax.com": "HBO Max", "max.com": "HBO Max",
    "paramountplus.com": "Paramount+", "peacocktv.com": "Peacock", "crunchyroll.com": "Crunchyroll",
    "audible.com": "Audible", "tidal.com": "Tidal", "pandora.com": "Pandora", "deezer.com": "Deezer",
    "adobe.com": "Adobe Creative Cloud", "dropbox.com": "Dropbox", "openai.com": "ChatGPT Plus",
    "anthropic.com": "Claude Pro", "grok.com": "SuperGrok", "x.ai": "SuperGrok", "github.com": "GitHub Copilot", "1password.com": "1Password",
    "notion.so": "Notion", "canva.com": "Canva", "grammarly.com": "Grammarly", "zoom.us": "Zoom",
    "slack.com": "Slack", "evernote.com": "Evernote", "nordvpn.com": "NordVPN", "expressvpn.com": "ExpressVPN",
    "duolingo.com": "Duolingo", "coursera.org": "Coursera Plus", "masterclass.com": "MasterClass",
    "skillshare.com": "Skillshare", "medium.com": "Medium", "scribd.com": "Scribd",
    "nytimes.com": "New York Times", "wsj.com": "Wall Street Journal", "washpost.com": "Washington Post",
    "economist.com": "The Economist", "peloton.com": "Peloton", "onepeloton.com": "Peloton",
    "headspace.com": "Headspace", "calm.com": "Calm", "strava.com": "Strava", "noom.com": "Noom",
    "playstation.com": "PlayStation Plus", "xbox.com": "Xbox Game Pass", "nintendo.com": "Nintendo Switch Online",
    "uber.com": "Uber One", "doordash.com": "DashPass", "instacart.com": "Instacart+", "walmart.com": "Walmart+",
    "costco.com": "Costco", "hellofresh.com": "HelloFresh", "blueapron.com": "Blue Apron",
    "microsoft.com": "Microsoft 365", "apple.com": "Apple", "google.com": "Google",
}
# These send receipts on behalf of other companies: the merchant name is in the email
PAYMENT_PROCESSORS = {"paypal.com", "stripe.com", "squareup.com", "paddle.com", "fastspring.com", "gumroad.com"}

# Senders that send lots of "payment" / "receipt" / "bill" emails but no subscriptions:
# banks and cards (statements, payment alerts), money transfers, tickets, travel and
# healthcare. Scans skip them; each user can add more (app/services/skipped_senders.py).
NOT_SUBSCRIPTION_DOMAINS = frozenset({
    "bankofamerica.com", "chase.com", "wellsfargo.com", "citi.com", "citibank.com",
    "capitalone.com", "discover.com", "usbank.com", "pnc.com", "tdbank.com", "ally.com", "americanexpress.com",
    "synchronybank.com", "venmo.com", "zellepay.com", "cash.app", "wise.com", "remitly.com",
    "ticketmaster.com", "livenation.com", "stubhub.com", "seatgeek.com", "axs.com", "eventbrite.com",
    "united.com", "delta.com", "aa.com", "southwest.com", "jetblue.com", "alaskaair.com", "expedia.com",
    "booking.com", "airbnb.com", "hotels.com", "lenscrafters.com", "cvs.com", "walgreens.com",
})

DISPLAY_NAMES = {
    "youtube premium": "YouTube Premium", "youtube music": "YouTube Music", "youtube tv": "YouTube TV",
    "chatgpt plus": "ChatGPT Plus", "icloud": "iCloud", "icloud+": "iCloud+", "hbo max": "HBO Max",
    "espn+": "ESPN+", "nyt": "NYT", "wsj": "WSJ", "github copilot": "GitHub Copilot", "nordvpn": "NordVPN",
    "expressvpn": "ExpressVPN", "fubotv": "fuboTV", "ps plus": "PS Plus", "linkedin learning": "LinkedIn Learning",
    "masterclass": "MasterClass", "hellofresh": "HelloFresh", "dashpass": "DashPass", "myfitnesspal": "MyFitnessPal",
    "doordash": "DoorDash", "soundcloud": "SoundCloud", "geforce now": "GeForce NOW", "iqiyi": "iQIYI",
}
_GENERIC_SENDER_WORDS = _rx(r"\b(billing|team|support|no-?reply|do-?not-?reply|receipts?|payments?|notifications?|"
                            r"accounts?|customer( service| care)?|service|info|hello|news|mail|via .*)\b")


# ============================================================
# Detecting one email
# ============================================================
@dataclass
class Finding:
    service: str
    known: bool                 # a service we recognise (by sender or by name)
    kind: str                   # cancelled / price_change / trial / upcoming / started / receipt
    amount: Decimal | None
    currency: str
    cycle: str
    cycle_guessed: bool
    next_payment: date | None   # a date stated in the email (renewal / trial end), if any
    message: MailMessage


def display_name(key: str) -> str:
    return DISPLAY_NAMES.get(key, key.title().replace("'S", "'s"))


def registered_domain(address: str) -> str:
    """"billing@account.netflix.com" -> "netflix.com" ("x@mail.example.co.uk" -> "example.co.uk")."""
    domain = address.rsplit("@", 1)[-1].lower().strip(".")
    parts = domain.split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net", "ac") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


_KNOWN_BY_LENGTH = sorted(KNOWN_SERVICES, key=len, reverse=True)


def find_known_service(text: str) -> str | None:
    """The longest known service name that appears in the text as whole words."""
    lowered = text.lower()
    for key in _KNOWN_BY_LENGTH:
        if re.search(r"(?<![\w+])" + re.escape(key) + r"(?![\w+])", lowered):
            return key
    return None


def identify_service(msg: MailMessage) -> tuple[str | None, bool]:
    domain = registered_domain(msg.sender_email)
    if domain in SENDER_DOMAINS:
        # a big company with many products: a product named in the subject is more precise
        if domain in ("apple.com", "google.com", "microsoft.com", "amazon.com"):
            key = find_known_service(msg.subject)
            if key:
                return display_name(key), True
        return SENDER_DOMAINS[domain], True

    key = find_known_service(msg.subject)
    if key:
        return display_name(key), True

    # "Your receipt from Acme Cloud #1234-5678" (PayPal, Stripe and many shops)
    m = re.search(r"(?:receipt|invoice|payment) (?:from|to) ([^#\n|:]+?)(?:\s+#|\s*\[|\s*\(|\s*$|\s+-\s|\s+was\b|\s+for\b)",
                  msg.subject, re.I)
    if m:
        return m.group(1).strip(" .,"), False
    if domain in PAYMENT_PROCESSORS:
        return None, False

    name = _GENERIC_SENDER_WORDS.sub("", msg.sender_name).strip(" -|,.")
    if name and "@" not in name:
        return name, False
    label = domain.split(".")[0]
    return (label.capitalize(), False) if label else (None, False)


def _amounts(text: str) -> list[tuple[Decimal, str, int]]:
    """Every money amount in the text: (value, currency code, position)."""
    found = []
    for m in AMOUNT.finditer(text):
        number = (m.group("num") or m.group("num2")).replace(",", "")
        currency = (m.group("cur") or m.group("cur2") or "$").strip().lower()
        try:
            found.append((Decimal(number), _CURRENCY_CODES.get(currency, currency.upper()), m.start()))
        except InvalidOperation:
            continue
    return found


def find_amount(subject: str, body: str) -> tuple[Decimal | None, str, int | None, str]:
    """The most likely charged amount. Lines that mention total / charged / price ... win;
    non-zero amounts beat $0.00 (a free trial "$0.00 today, then $9.99/month").
    Returns (amount, currency, position in text, text searched)."""
    text = subject + "\n" + body
    best = None
    position = 0
    for line in text.splitlines(keepends=True):
        hint = 2 if AMOUNT_LINE_HINT.search(line) else 0
        if re.search(r"total", line, re.I):
            hint = 3
        for value, currency, offset in _amounts(line):
            score = (value > 0, hint)
            if best is None or score > best[0]:
                best = (score, value, currency, position + offset)
        position += len(line)
    if best is None:
        return None, "USD", None, text
    return best[1], best[2], best[3], text


def find_cycle(text: str, near: int | None) -> tuple[str, bool]:
    """Billing cycle: first look right around the amount, then anywhere. Default monthly (guessed)."""
    if near is not None:
        window = text[max(0, near - 80): near + 80]
        for cycle, pattern in CYCLES:
            if pattern.search(window):
                return cycle, False
    for cycle, pattern in CYCLES:
        if pattern.search(text):
            return cycle, False
    return "monthly", True


def _date_from_match(m: re.Match, order: tuple) -> date | None:
    parts = dict(zip(order, m.groups()))
    try:
        month = _MONTHS[parts["mon"][:3].lower()] if "mon" in parts else int(parts["m"])
        return date(int(parts["y"]), month, int(parts["d"]))
    except (ValueError, KeyError):
        return None


def find_stated_date(text: str, sent: date) -> date | None:
    """A date that follows words like "renews on" / "next billing date" / "trial ends"."""
    for keyword in DATE_KEYWORDS.finditer(text):
        window = text[keyword.end(): keyword.end() + 80]
        hits = []
        for pattern, order in DATE_PATTERNS:
            for m in pattern.finditer(window):
                d = _date_from_match(m, order)
                if d and sent - timedelta(days=1) <= d <= sent + timedelta(days=400):
                    hits.append((m.start(), d))
        if hits:
            return min(hits)[1]
    return None


def detect(msg: MailMessage, kind: str | None = None) -> Finding | None:
    """A Finding if the email is about a subscription. `kind` (from the AI check) skips the
    kind rules for an email they missed."""
    subject, body = to_simplified(msg.subject), to_simplified(msg.body[:6000])
    text = subject + "\n" + body
    trusted = kind is not None
    # The subject says best what an email is ("Your receipt"); the body is checked only if it doesn't
    kind = kind or next((name for name, pattern in KINDS if pattern.search(subject)), None) \
        or next((name for name, pattern in KINDS if pattern.search(text)), None)
    if kind is None:
        return None
    service, known = identify_service(msg)
    if not service:
        return None
    if not known and not trusted and not SUBSCRIPTION_SIGNAL.search(text):
        return None                         # a one-off shop receipt, not a subscription

    amount, currency, position, searched = find_amount(subject, body)
    cycle, guessed = find_cycle(searched, position)
    return Finding(service=service, known=known, kind=kind, amount=amount, currency=currency,
                   cycle=cycle, cycle_guessed=guessed, next_payment=find_stated_date(text, msg.date),
                   message=msg)


def looks_relevant(subject: str, sender: str) -> bool:
    """Quick check on just the subject and sender, before downloading a whole email."""
    _, address = parseaddr(sender)
    return registered_domain(address or sender) in SENDER_DOMAINS or bool(PREFILTER.search(to_simplified(subject)))


# ============================================================
# Combining emails into suggestions
# ============================================================
@dataclass
class Candidate:
    name: str
    cost: Decimal | None
    currency: str
    billing_cycle: str
    cycle_guessed: bool
    next_payment: date
    next_payment_estimated: bool
    kind: str                   # kind of the most recent email
    confidence: str             # high / medium / low
    emails: list[MailMessage] = field(default_factory=list)   # newest first


def _confidence(known: bool, amount, stated_date, kind: str, count: int) -> str:
    score = 2 * known + 2 * (amount is not None and amount > 0) + (stated_date is not None) \
        + (kind in ("receipt", "upcoming", "started")) + (count > 1)
    return "high" if score >= 5 else "medium" if score >= 3 else "low"


def scan(messages: list[MailMessage], today: date, days: int = 30,
         kinds: dict[int, str] | None = None) -> list[Candidate]:
    """Suggestions from the emails of the last `days` days, one per service. `kinds` gives
    the kind of emails the rules missed but the AI check recognised (by id of the email)."""
    since = today - timedelta(days=days)
    kinds = kinds or {}
    findings = [f for f in (detect(m, kinds.get(id(m))) for m in messages
                            if since <= m.date <= today + timedelta(days=1)) if f]

    groups: dict[str, list[Finding]] = {}
    for finding in findings:
        groups.setdefault(finding.service.lower(), []).append(finding)

    candidates = []
    for group in groups.values():
        group.sort(key=lambda f: f.message.date, reverse=True)          # newest first
        latest = group[0]
        priced = next((f for f in group if f.amount and f.kind != "cancelled"), None) \
            or next((f for f in group if f.amount is not None), None)
        source = priced or latest
        cycle_source = next((f for f in group if not f.cycle_guessed), source)

        stated = next((f.next_payment for f in group if f.next_payment and f.next_payment >= today), None)
        if stated:
            next_payment, estimated = stated, False
        else:
            base = source.message.date
            next_payment = roll_forward(nth_due_date(base, cycle_source.cycle, 1), cycle_source.cycle, today)[0]
            estimated = True

        amount = source.amount if source.amount and source.amount > 0 else None
        candidates.append(Candidate(
            name=latest.service, cost=amount, currency=source.currency,
            billing_cycle=cycle_source.cycle, cycle_guessed=cycle_source.cycle_guessed,
            next_payment=next_payment, next_payment_estimated=estimated, kind=latest.kind,
            confidence=_confidence(any(f.known for f in group), amount, stated, latest.kind, len(group)),
            emails=[f.message for f in group],
        ))
    order = {"high": 0, "medium": 1, "low": 2}
    candidates.sort(key=lambda c: (order[c.confidence], c.name.lower()))
    return candidates
