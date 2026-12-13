"""Finding subscriptions in emails (detection rules only, no mailbox)."""

from datetime import date
from decimal import Decimal

import emails as E
import pytest

from app.core.email_scan import (detect, html_to_text, looks_relevant, messages_from_files, parse_message,
                                 registered_domain, scan, split_mbox)

TODAY = date(2026, 12, 6)


def finding(raw):
    return detect(parse_message(raw))


# ---------- Reading ----------
def test_parse_html_email_drops_styles_and_scripts():
    msg = parse_message(E.NETFLIX_RECEIPT)
    assert msg.subject == "Your Netflix payment receipt"
    assert msg.sender_email == "info@account.netflix.com"
    assert msg.date == date(2026, 11, 15)
    assert "Total charged $15.49" in msg.body.replace("\n", " ").replace("  ", " ")
    assert "track()" not in msg.body and "color:red" not in msg.body


def test_unreadable_email_is_skipped():
    assert parse_message(b"not an email at all") is None


def test_html_to_text():
    assert html_to_text("<p>Hello&nbsp;<b>there</b></p><style>x{}</style><div>Bye</div>") == "Hello there\nBye"


def test_split_mbox_respects_escaped_from_lines():
    mbox = (b"From a@x Mon Nov 30 10:00:00 2026\n" + E.SPOTIFY_RECEIPT + b"\n>From the team\n"
            b"From b@y Tue Dec 01 10:00:00 2026\n" + E.TRIAL)
    raws = split_mbox(mbox)
    assert len(raws) == 2
    assert b"\nFrom the team" in raws[0]                       # un-escaped, and did not split the email


def test_messages_from_files():
    msgs = messages_from_files([("a.eml", E.SPOTIFY_RECEIPT), ("b.mbox", b"From x\n" + E.TRIAL)])
    assert [m.subject for m in msgs] == ["Your Spotify Premium receipt", "Your free trial ends soon"]
    with pytest.raises(ValueError):
        messages_from_files([])
    with pytest.raises(ValueError, match="No emails"):
        messages_from_files([("x.eml", b"garbage")])


def test_registered_domain():
    assert registered_domain("info@account.netflix.com") == "netflix.com"
    assert registered_domain("a@mail.shop.co.uk") == "shop.co.uk"


def test_looks_relevant():
    assert looks_relevant("Hello from us", "Netflix <info@account.netflix.com>")      # known sender
    assert looks_relevant("Your receipt", "x@unknown.example")
    assert not looks_relevant("Lunch on Friday?", "friend@example.com")


# ---------- One email ----------
def test_netflix_html_receipt():
    f = finding(E.NETFLIX_RECEIPT)
    assert (f.service, f.known, f.kind) == ("Netflix", True, "receipt")
    assert (f.amount, f.currency) == (Decimal("15.49"), "USD")
    assert f.next_payment == date(2026, 12, 15)


def test_spotify_receipt_cycle_and_date():
    f = finding(E.SPOTIFY_RECEIPT)
    assert f.kind == "receipt"            # the subject says receipt, even though the body says "renews on"
    assert (f.service, f.amount, f.cycle, f.cycle_guessed) == ("Spotify", Decimal("11.99"), "monthly", False)
    assert f.next_payment == date(2026, 12, 20)


def test_paypal_receipt_uses_the_merchant_name():
    f = finding(E.PAYPAL_RECEIPT)
    assert (f.service, f.known) == ("Acme Cloud Storage", False)
    assert (f.amount, f.cycle) == (Decimal("59.99"), "yearly")


def test_cancellation():
    f = finding(E.CANCELLED)
    assert (f.service, f.kind) == ("Hulu", "cancelled")


def test_trial_takes_the_price_after_the_trial():
    f = finding(E.TRIAL)
    assert (f.service, f.kind) == ("Duolingo", "trial")
    assert f.amount == Decimal("12.99")                       # not the $0.00 for today
    assert f.next_payment == date(2026, 12, 8)


def test_chinese_receipt():
    f = finding(E.CHINESE)
    assert f.service == "网易云音乐"
    assert (f.kind, f.amount, f.currency, f.cycle) == ("receipt", Decimal("15.00"), "CNY", "monthly")
    assert f.next_payment == date(2026, 12, 18)


def test_price_change():
    f = finding(E.PRICE_CHANGE)
    assert (f.service, f.kind, f.amount) == ("YouTube Premium", "price_change", Decimal("15.99"))


@pytest.mark.parametrize("raw", [E.PROMOTION, E.SHIPPING])
def test_promotions_and_shop_orders_are_ignored(raw):
    assert finding(raw) is None


# ---------- Combining ----------
def all_messages():
    raws = [E.NETFLIX_RECEIPT, E.NETFLIX_OLDER, E.SPOTIFY_RECEIPT, E.PAYPAL_RECEIPT, E.CANCELLED,
            E.TRIAL, E.PROMOTION, E.SHIPPING, E.CHINESE, E.PRICE_CHANGE, E.OLD_EMAIL]
    return [parse_message(r) for r in raws]


def test_scan_groups_by_service_and_keeps_the_latest():
    candidates = {c.name: c for c in scan(all_messages(), TODAY, days=30)}
    assert set(candidates) == {"Netflix", "Spotify", "Acme Cloud Storage", "Hulu", "Duolingo",
                               "网易云音乐", "YouTube Premium"}
    netflix = candidates["Netflix"]
    assert len(netflix.emails) == 1                           # the Oct 15 receipt is 52 days old
    assert netflix.cost == Decimal("15.49")
    assert netflix.next_payment == date(2026, 12, 15) and not netflix.next_payment_estimated
    assert netflix.confidence == "high"

    # over 60 days both receipts count, and the newest price wins
    netflix = next(c for c in scan(all_messages(), TODAY, days=60) if c.name == "Netflix")
    assert [m.date for m in netflix.emails] == [date(2026, 11, 15), date(2026, 10, 15)]
    assert netflix.cost == Decimal("15.49")


def test_scan_only_looks_at_the_last_n_days():
    names = {c.name for c in scan(all_messages(), TODAY, days=10)}
    assert "Spotify" not in names                             # its receipt is from Nov 20
    assert "Duolingo" in names


def test_estimated_next_payment_when_email_has_no_date():
    candidates = {c.name: c for c in scan(all_messages(), TODAY, days=30)}
    acme = candidates["Acme Cloud Storage"]
    assert acme.next_payment == date(2027, 11, 25) and acme.next_payment_estimated
    assert acme.confidence in ("medium", "low")


def test_cancelled_and_trial_kinds_are_kept():
    candidates = {c.name: c for c in scan(all_messages(), TODAY, days=30)}
    assert candidates["Hulu"].kind == "cancelled"
    assert candidates["Duolingo"].kind == "trial"
    assert candidates["Duolingo"].next_payment == date(2026, 12, 8)


def test_email_links():
    from app.core.email_scan import apple_mail_link, gmail_link
    assert gmail_link("abc+1@x.com", "me@gmail.com") == \
        "https://mail.google.com/mail/u/?authuser=me%40gmail.com#search/rfc822msgid%3Aabc%2B1%40x.com"
    assert gmail_link("abc@x.com") == "https://mail.google.com/mail/u/#search/rfc822msgid%3Aabc%40x.com"
    assert gmail_link("") == "" and apple_mail_link("") == ""
    assert apple_mail_link("abc@x.com") == "message://%3Cabc%40x.com%3E"


def test_message_id_is_read():
    raw = b"From: a@b.com\r\nSubject: Hi\r\nMessage-ID: <id-1@b.com>\r\nDate: Tue, 01 Dec 2026 10:00:00 +0000\r\n\r\nx"
    assert parse_message(raw).message_id == "id-1@b.com"


def test_traditional_chinese_renewal_notice():
    raw = E.make_email("Netflix <info@account.netflix.com>", "您的高級方案即將延續", "2026-09-28",
                       text="來信提醒您，高級方案將自動延續，您無需採取任何動作。\n您的方案\n高級\n每月 USD26.99")
    f = finding(raw)
    assert (f.service, f.kind, f.amount, f.currency, f.cycle) == ("Netflix", "upcoming", Decimal("26.99"), "USD", "monthly")
    assert f.message.subject == "您的高級方案即將延續"          # the email itself is shown as it was


def test_to_simplified():
    from app.core.email_scan import to_simplified
    assert to_simplified("訂閱 會員 續費 帳單 試用 收據") == "订阅 会员 续费 账单 试用 收据"
    assert to_simplified("Netflix 每月 USD26.99") == "Netflix 每月 USD26.99"


def test_looks_relevant_in_traditional_chinese():
    assert looks_relevant("您的會員即將續費", "shop@example.com")


def test_new_subscription_confirmed():
    raw = E.make_email("SpaceXAI <noreply@grok.com>", "Your X Subscription is ready", "2026-11-30",
                       text="Thanks for subscribing to SuperGrok. You will be billed $30.00 monthly.")
    f = finding(raw)
    assert (f.service, f.kind, f.amount, f.cycle) == ("SuperGrok", "started", Decimal("30.00"), "monthly")
