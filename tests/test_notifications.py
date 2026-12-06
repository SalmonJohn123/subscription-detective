"""Reminder notifications: making them, emailing them, the pages, the API and the scheduler."""

import asyncio
import smtplib
import sqlite3
from datetime import date, timedelta
from email import message_from_bytes, policy

import pytest
from conftest import TODAY, csrf_from
from sqlalchemy import inspect, select

from app.config import Settings
from app.core.validation import parse_email
from app.db import init_db, make_engine
from app.models import Notification, Subscription, User
from app.services import mailer as mailer_module
from app.services import notifications as service
from app.services.mailer import MailError, MemoryMailer, OutboxMailer, OutgoingEmail, SmtpMailer, make_mailer

BASE = "http://127.0.0.1:8000"


def add(client, name, cost, cycle, next_payment):
    response = client.post("/api/subscriptions", json={"name": name, "cost": cost, "billing_cycle": cycle,
                                                       "next_payment": next_payment.isoformat()})
    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.fixture
def subs(alice):
    """Dec 1 is "today": Netflix in 2 days, Spotify in 5, a yearly plan in 20, a far one in 60."""
    return {
        "netflix": add(alice, "Netflix", "15.49", "monthly", TODAY + timedelta(days=2)),
        "spotify": add(alice, "Spotify", "11.99", "monthly", TODAY + timedelta(days=5)),
        "domain": add(alice, "Domain renewal", "20.00", "yearly", TODAY + timedelta(days=20)),
        "later": add(alice, "Gym", "45.00", "monthly", TODAY + timedelta(days=28)),
    }


def user(db):
    return db.scalars(select(User).where(User.username == "alice")).one()


def keys(db):
    return sorted((n.subscription.name, n.kind) for n in db.scalars(select(Notification)))


# ---------- Making reminders ----------
def test_refresh_makes_soon_and_heads_up_reminders_once(subs, db_session):
    alice = user(db_session)
    new = service.refresh(db_session, alice, TODAY)
    assert keys(db_session) == [("Domain renewal", "big"), ("Netflix", "soon")]
    assert len(new) == 2
    assert service.refresh(db_session, alice, TODAY) == []                 # running again adds nothing
    assert service.unread_count(db_session, alice) == 2


def test_settings_change_what_is_reminded(subs, db_session):
    alice = user(db_session)
    alice.remind_days, alice.remind_big = 7, False
    db_session.commit()
    service.refresh(db_session, alice, TODAY)
    assert keys(db_session) == [("Netflix", "soon"), ("Spotify", "soon")]


def test_heads_up_then_soon_for_the_same_payment(subs, db_session):
    alice = user(db_session)
    service.refresh(db_session, alice, TODAY)
    service.refresh(db_session, alice, TODAY + timedelta(days=18))          # 2 days before the yearly renewal
    domain = [kind for name, kind in keys(db_session) if name == "Domain renewal"]
    assert domain == ["big", "soon"]


def test_changed_date_removes_out_of_date_reminder(alice, subs, db_session):
    service.refresh(db_session, user(db_session), TODAY)
    alice.patch(f"/api/subscriptions/{subs['netflix']}", json={"next_payment": "2026-12-25"})
    db_session.expire_all()
    service.refresh(db_session, user(db_session), TODAY)
    assert ("Netflix", "soon") not in keys(db_session)


def test_deleting_a_subscription_deletes_its_reminders(alice, subs, db_session):
    service.refresh(db_session, user(db_session), TODAY)
    assert alice.delete(f"/api/subscriptions/{subs['netflix']}").status_code == 204
    db_session.expire_all()
    assert ("Netflix", "soon") not in keys(db_session)


def test_old_reminders_are_cleaned_up(subs, db_session):
    alice = user(db_session)
    service.refresh(db_session, alice, TODAY)
    service.refresh(db_session, alice, TODAY + timedelta(days=service.KEEP_DAYS + 30))
    assert ("Netflix", "soon") not in [(n.subscription.name, n.kind) for n in db_session.scalars(
        select(Notification).where(Notification.due_date == TODAY + timedelta(days=2)))]


def test_mark_read(subs, db_session):
    alice = user(db_session)
    service.refresh(db_session, alice, TODAY)
    first = service.list_recent(db_session, alice, TODAY)[0]
    assert service.mark_read(db_session, alice, [first.id]) == 1
    assert service.unread_count(db_session, alice) == 1
    assert service.mark_read(db_session, alice) == 1
    assert service.unread_count(db_session, alice) == 0


# ---------- Settings ----------
@pytest.mark.parametrize("raw, expected", [
    ("", None), ("  ", None), ("Me@Example.COM", "Me@example.com"), (" a.b+c@mail.co.uk ", "a.b+c@mail.co.uk")])
def test_parse_email_ok(raw, expected):
    assert parse_email(raw) == expected


@pytest.mark.parametrize("raw", ["me", "me@", "@example.com", "me@example", "me@.com", "a b@x.com",
                                 "a@b@c.com", "<me@x.com>", "x" * 250 + "@x.com"])
def test_parse_email_rejects(raw):
    with pytest.raises(ValueError, match="valid email"):
        parse_email(raw)


def test_update_settings_validates(alice, db_session):
    me = user(db_session)
    assert service.update_settings(db_session, me, email="", remind_email=True, remind_days=3, remind_big=True) \
        == {"email": "Enter an email address to get reminder emails."}
    assert "remind_days" in service.update_settings(db_session, me, email="", remind_email=False,
                                                    remind_days=5, remind_big=True)
    assert service.update_settings(db_session, me, email="me@example.com", remind_email=True,
                                   remind_days="7", remind_big=False) == {}
    assert (me.email, me.remind_email, me.remind_days, me.remind_big) == ("me@example.com", True, 7, False)


# ---------- Email ----------
def wants_email(db):
    me = user(db)
    me.email, me.remind_email = "me@example.com", True
    db.commit()
    return me


def body_of(message):
    return message.get_body(preferencelist=("plain",)).get_content()


def test_one_digest_email_and_never_twice(subs, db_session):
    me = wants_email(db_session)
    mail = MemoryMailer()
    service.refresh(db_session, me, TODAY)
    assert service.send_reminder_email(db_session, me, mail, TODAY, BASE) == 2
    assert len(mail.sent) == 1
    message = mail.sent[0]
    assert message["To"] == "me@example.com"
    assert message["Subject"] == "2 subscription payments coming up"
    text = body_of(message)
    assert "Netflix: $15.49 in 2 days (Thu, Dec 3)" in text
    assert "Domain renewal: $20.00 in 20 days (Mon, Dec 21) - yearly renewal" in text
    assert "https://www.netflix.com/cancelplan" in text and f"{BASE}/settings" in text
    assert "Total: $35.49" in text
    assert message.get_body(preferencelist=("html",)) is not None
    assert service.send_reminder_email(db_session, me, mail, TODAY, BASE) == 0      # nothing new
    assert len(mail.sent) == 1


def test_single_reminder_subject(alice, db_session):
    add(alice, "Netflix", "15.49", "monthly", TODAY + timedelta(days=1))
    me = wants_email(db_session)
    service.refresh(db_session, me, TODAY)
    email = service.compose_email(me, service.pending_email(db_session, me, TODAY), TODAY, BASE)
    assert email.subject == "Netflix renews tomorrow ($15.49)"


def test_names_are_escaped_in_html(alice, db_session):
    add(alice, "Tom & <Jerry>", "5.00", "monthly", TODAY + timedelta(days=1))
    me = wants_email(db_session)
    service.refresh(db_session, me, TODAY)
    email = service.compose_email(me, service.pending_email(db_session, me, TODAY), TODAY, BASE)
    assert "Tom &amp; &lt;Jerry&gt;" in email.html and "<Jerry>" not in email.html


def test_no_email_unless_switched_on(subs, db_session):
    me = user(db_session)
    mail = MemoryMailer()
    service.refresh(db_session, me, TODAY)
    assert service.send_reminder_email(db_session, me, mail, TODAY, BASE) == 0
    assert mail.sent == []


class BrokenMailer:
    description = "broken"

    def send(self, email):
        raise MailError("Could not send the email through smtp.example.com.")


def test_failed_email_is_tried_again_next_run(app, subs, db_session):
    wants_email(db_session)
    report = service.run_all(app.state.session_factory, TODAY, BrokenMailer(), BASE)
    assert report.created == 2 and report.emailed == 0
    assert report.errors == ["alice: Could not send the email through smtp.example.com."]
    mail = MemoryMailer()
    report = service.run_all(app.state.session_factory, TODAY, mail, BASE)
    assert report.created == 0 and report.emailed == 2 and len(mail.sent) == 1


def test_run_all_covers_every_user(app, client, make_client):
    for name in ("alice", "bob"):
        c = make_client()
        c.post("/api/auth/register", json={"username": name, "password": "secret-pass-123"})
        add(c, "Netflix", "15.49", "monthly", TODAY + timedelta(days=1))
    report = service.run_all(app.state.session_factory, TODAY, MemoryMailer(), BASE)
    assert (report.users, report.created, report.emailed) == (2, 2, 0)


# ---------- Mailers ----------
def test_outbox_mailer_saves_an_eml_file(tmp_path):
    OutboxMailer(tmp_path / "outbox").send(OutgoingEmail("me@example.com", "Hello", "Plain text", "<p>HTML</p>"))
    files = list((tmp_path / "outbox").glob("*.eml"))
    assert len(files) == 1
    message = message_from_bytes(files[0].read_bytes(), policy=policy.default)
    assert message["Subject"] == "Hello" and body_of(message).strip() == "Plain text"


def test_make_mailer_picks_the_right_kind(tmp_path):
    assert isinstance(make_mailer(Settings("sqlite://", "k")), MemoryMailer)
    assert isinstance(make_mailer(Settings("sqlite://", "k", outbox_dir=tmp_path)), OutboxMailer)
    smtp = make_mailer(Settings("sqlite://", "k", smtp_host="smtp.example.com", smtp_user="me@example.com",
                                smtp_password="pw", outbox_dir=tmp_path))
    assert isinstance(smtp, SmtpMailer) and smtp.sender == "Subscription Detective <me@example.com>"


class FakeSMTP:
    instances = []
    password = "right-password"

    def __init__(self, host, port, timeout=None):
        self.host, self.port, self.log = host, port, []
        FakeSMTP.instances.append(self)

    def starttls(self, context=None):
        self.log.append("starttls")

    def login(self, user, password):
        if password != self.password:
            raise smtplib.SMTPAuthenticationError(535, b"bad credentials")
        self.log.append(("login", user))

    def send_message(self, message):
        self.log.append(("send", message["To"]))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.log.append("quit")


def test_smtp_mailer(monkeypatch):
    FakeSMTP.instances = []
    monkeypatch.setattr(mailer_module.smtplib, "SMTP", FakeSMTP)
    smtp = SmtpMailer("smtp.example.com", 587, "me@example.com", "right-password", "SD <me@example.com>")
    smtp.send(OutgoingEmail("you@example.com", "Hi", "text"))
    assert FakeSMTP.instances[0].log == ["starttls", ("login", "me@example.com"), ("send", "you@example.com"), "quit"]

    wrong = SmtpMailer("smtp.example.com", 587, "me@example.com", "wrong-password", "SD <me@example.com>")
    with pytest.raises(MailError) as error:
        wrong.send(OutgoingEmail("you@example.com", "Hi", "text"))
    assert "app password" in str(error.value) and "wrong-password" not in str(error.value)


# ---------- Old databases get the new columns ----------
def test_old_database_gets_new_columns(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as old:
        old.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(30), password_hash VARCHAR(255), "
                    "monthly_budget_cents INTEGER, created_at DATETIME)")
        old.execute("INSERT INTO users (username, password_hash) VALUES ('old', 'x')")
    engine = make_engine(f"sqlite:///{path}")
    init_db(engine)
    columns = {c["name"] for c in inspect(engine).get_columns("users")}
    assert {"email", "remind_email", "remind_days", "remind_big"} <= columns
    with engine.connect() as connection:
        row = connection.exec_driver_sql("SELECT username, remind_email, remind_days, remind_big FROM users").one()
    assert tuple(row) == ("old", 0, 3, 1)                    # data kept, defaults filled in
    assert "notifications" in inspect(engine).get_table_names()
    init_db(engine)                                          # running again is harmless
    engine.dispose()


# ---------- Pages ----------
def test_bell_and_notifications_page(alice, subs):
    page = alice.get("/").text                               # the dashboard makes the reminders
    assert 'class="bell-count">2<' in page
    page = alice.get("/notifications").text
    assert "Netflix" in page and "renews in 2 days" in page and "Heads-up" in page
    assert page.count("status-new") == 2                     # shown as new this time...
    page = alice.get("/notifications").text
    assert "status-new" not in page and "bell-count" not in page   # ...then they are read


def test_notifications_page_needs_sign_in(client):
    assert client.get("/notifications", follow_redirects=False).status_code == 303


def test_save_reminder_settings(alice, db_session):
    token = csrf_from(alice.get("/settings").text)
    bad = alice.post("/settings/reminders", data={"csrf_token": token, "email": "nope", "remind_email": "1",
                                                  "remind_days": "3"})
    assert bad.status_code == 400 and "valid email" in bad.text and 'value="nope"' in bad.text
    ok = alice.post("/settings/reminders", data={"csrf_token": token, "email": "me@example.com",
                                                 "remind_email": "1", "remind_days": "7"}, follow_redirects=False)
    assert ok.status_code == 303
    me = user(db_session)
    db_session.refresh(me)
    assert (me.email, me.remind_email, me.remind_days, me.remind_big) == ("me@example.com", True, 7, False)


def test_test_email_button(alice, app):
    token = csrf_from(alice.get("/settings").text)
    alice.post("/settings/reminders/test", data={"csrf_token": token})
    assert app.state.mailer.sent == []                       # no address yet
    alice.post("/settings/reminders", data={"csrf_token": token, "email": "me@example.com", "remind_days": "3"})
    page = alice.post("/settings/reminders/test", data={"csrf_token": token})
    assert "Test email sent to me@example.com" in page.text
    assert app.state.mailer.sent[-1]["To"] == "me@example.com"


def test_reminder_forms_need_csrf(alice):
    for url in ("/settings/reminders", "/settings/reminders/test"):
        response = alice.post(url, data={"email": "me@example.com"})
        assert response.status_code == 400 and "form expired" in response.text


# ---------- API ----------
def test_notifications_api(alice, subs):
    data = alice.get("/api/notifications").json()
    assert data["unread"] == 2
    netflix = next(n for n in data["notifications"] if n["name"] == "Netflix")
    assert (netflix["kind"], netflix["days_left"], netflix["amount"], netflix["emailed"]) == ("soon", 2, "15.49", False)
    assert alice.post("/api/notifications/read", json={"ids": [netflix["id"]]}).json() == {"marked": 1, "unread": 1}
    assert alice.post("/api/notifications/read", json={}).json() == {"marked": 1, "unread": 0}


def test_reminder_settings_api(alice):
    assert alice.get("/api/notifications/settings").json() == {
        "email": None, "remind_email": False, "remind_days": 3, "remind_big": True}
    bad = alice.put("/api/notifications/settings", json={"remind_email": True})
    assert bad.status_code == 422 and "email" in bad.json()["detail"]
    good = alice.put("/api/notifications/settings", json={"email": "me@example.com", "remind_email": True,
                                                          "remind_days": 1, "remind_big": False})
    assert good.json()["remind_days"] == 1
    assert alice.post("/api/notifications/test-email").json()["sent_to"] == "me@example.com"


def test_reminders_api_follows_settings(alice, subs):
    alice.put("/api/notifications/settings", json={"remind_days": 7, "remind_big": False})
    names = [r["name"] for r in alice.get("/api/reminders").json()]
    assert names == ["Netflix", "Spotify"]


def test_notifications_api_needs_sign_in(client):
    assert client.get("/api/notifications").status_code == 401
    assert client.post("/api/notifications/test-email").status_code == 401


def test_users_only_see_their_own(alice, subs, make_client):
    bob = make_client()
    bob.post("/api/auth/register", json={"username": "bob", "password": "secret-pass-123"})
    assert bob.get("/api/notifications").json() == {"unread": 0, "notifications": []}
    alice_ids = [n["id"] for n in alice.get("/api/notifications").json()["notifications"]]
    assert bob.post("/api/notifications/read", json={"ids": alice_ids}).json()["marked"] == 0
    assert alice.get("/api/notifications").json()["unread"] == 2


# ---------- Running on a schedule ----------
def test_reminder_loop_runs_and_survives_errors(app, monkeypatch):
    from app import main
    calls = []

    def fake_run_all(*args):
        calls.append(args)
        raise RuntimeError("database is locked")              # one bad run must not stop the loop

    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(main.reminder_service, "run_all", fake_run_all)
    monkeypatch.setattr(main.asyncio, "sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main.reminder_loop(app, 60))
    assert len(calls) == 2 and sleeps == [3600, 3600]


def test_command_line_job(tmp_path, monkeypatch, capsys):
    from app import reminders
    settings = Settings(f"sqlite:///{tmp_path / 'cli.db'}", "k", outbox_dir=tmp_path / "outbox")
    monkeypatch.setattr(reminders, "load_settings", lambda: settings)
    assert reminders.main() == 0
    out = capsys.readouterr().out
    assert "Checked 0 user(s)" in out and "saved as files" in out


def test_list_order_soonest_first_then_past(subs, db_session):
    alice = user(db_session)
    service.refresh(db_session, alice, TODAY)                                 # Netflix (Dec 3), Domain (Dec 21)
    later = TODAY + timedelta(days=4)                                         # Netflix is now in the past
    service.refresh(db_session, alice, later)                                 # adds Spotify (Dec 6)
    names = [(n.subscription.name, n.due_date.day) for n in service.list_recent(db_session, alice, later)]
    assert names == [("Spotify", 6), ("Domain renewal", 21), ("Netflix", 3)]
