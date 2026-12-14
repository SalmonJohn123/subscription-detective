"""Sample emails for the email-scan tests (all made up)."""

import zlib
from email.message import EmailMessage
from email.utils import format_datetime
from datetime import datetime, timezone


def make_email(sender: str, subject: str, sent: str, text: str = "", html: str = "") -> bytes:
    """Build a raw email. `sent` is YYYY-MM-DD."""
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = "me@example.com"
    msg["Subject"] = subject
    msg["Date"] = format_datetime(datetime.fromisoformat(sent).replace(hour=9, tzinfo=timezone.utc))
    msg["Message-ID"] = f"<{sent}.{zlib.crc32(subject.encode())}@mail.example.com>"
    if text:
        msg.set_content(text)
    if html:
        if text:
            msg.add_alternative(html, subtype="html")
        else:
            msg.set_content(html, subtype="html")
    return bytes(msg)


NETFLIX_RECEIPT = make_email(
    "Netflix <info@account.netflix.com>", "Your Netflix payment receipt", "2026-11-15",
    html="""<html><head><style>p{color:red}</style></head><body>
    <h1>Thanks for your payment</h1>
    <table><tr><td>Plan</td><td>Standard</td></tr>
    <tr><td>Total charged</td><td>$15.49</td></tr></table>
    <p>Your next billing date is December 15, 2026.</p>
    <script>track()</script></body></html>""")

NETFLIX_OLDER = make_email(
    "Netflix <info@account.netflix.com>", "Your Netflix payment receipt", "2026-10-15",
    text="Thanks for your payment.\nTotal charged: $13.99\n")

SPOTIFY_RECEIPT = make_email(
    "Spotify <no-reply@spotify.com>", "Your Spotify Premium receipt", "2026-11-20",
    text="Hi there,\nThanks for being Premium.\nPremium Individual   $11.99 / month\n"
         "Total $11.99\nYour plan renews on Dec 20, 2026.\n")

PAYPAL_RECEIPT = make_email(
    "service@paypal.com", "Receipt for your payment to Acme Cloud Storage", "2026-11-25",
    text="You sent an automatic payment of $59.99 USD to Acme Cloud Storage.\n"
         "Description: Annual subscription renewal\n")

CANCELLED = make_email(
    "Hulu <hulu@hulumail.com>", "Your subscription has been cancelled", "2026-11-28",
    text="We're sorry to see you go. Your Hulu subscription has been cancelled and will end on Dec 10, 2026.\n")

TRIAL = make_email(
    "Duolingo <hello@duolingo.com>", "Your free trial ends soon", "2026-12-01",
    text="Your Super Duolingo free trial ends on December 8, 2026.\n"
         "After that you'll be charged $12.99 per month unless you cancel.\nToday: $0.00\n")

PROMOTION = make_email(
    "Spotify <no-reply@spotify.com>", "Get 3 months of Premium for $0.99", "2026-11-30",
    text="Limited time offer! Try Premium for 3 months for just $0.99.\n")

SHIPPING = make_email(
    "Shop <orders@shop.example>", "Your order has shipped", "2026-11-29",
    text="Your order #123 for $45.00 is on its way.\n")

CHINESE = make_email(
    "网易云音乐 <vip@music.163.com>", "黑胶VIP续费成功", "2026-11-18",
    text="您的黑胶VIP会员已续费成功，扣款金额 ¥15.00，连续包月。下次扣款日期：2026年12月18日。\n")

PRICE_CHANGE = make_email(
    "YouTube <no-reply@youtube.com>", "An update to your YouTube Premium price", "2026-11-22",
    text="We're writing to let you know about a price change. Your new price will be $15.99/month "
         "starting with your next billing date on January 3, 2027.\n")

OLD_EMAIL = make_email(
    "Spotify <no-reply@spotify.com>", "Your Spotify Premium receipt", "2026-08-01",
    text="Total $10.99\n")
