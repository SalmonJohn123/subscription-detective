"""Free trials: marking a subscription as a trial, the Free trials section, and the reminder before the first charge."""

import re
from datetime import date, timedelta

import emails as E
import pytest
from conftest import TODAY, csrf_from, post_form, scan_emails
from sqlalchemy import select

from app.core.analytics import renewal_reminders
from app.models import Notification, Subscription, User
from app.services import notifications

FORM = {"name": "Duolingo", "cost": "12.99", "billing_cycle": "monthly", "category": "",
        "next_payment": (TODAY + timedelta(days=5)).isoformat(), "notes": ""}


def add_trial(client, name="Duolingo", days=5, cost="12.99", cycle="monthly"):
    response = client.post("/api/subscriptions", json={
        "name": name, "cost": cost, "billing_cycle": cycle,
        "next_payment": (TODAY + timedelta(days=days)).isoformat(), "trial": True})
    assert response.status_code == 201, response.text
    return response.json()


def sub_named(db, name):
    db.expire_all()
    return db.scalars(select(Subscription).where(Subscription.name == name)).one()


# ---------- Saving ----------
def test_web_form_marks_a_trial(alice, db_session):
    response = post_form(alice, "/subscriptions/new", {**FORM, "trial": "1"})
    assert response.status_code == 303
    sub = sub_named(db_session, "Duolingo")
    assert sub.trial_ends == TODAY + timedelta(days=5) == sub.next_payment
    assert sub.on_trial(TODAY) and sub.on_trial(sub.trial_ends)
    assert not sub.on_trial(sub.trial_ends + timedelta(days=1))           # charged: a normal subscription now


def test_unticked_box_is_not_a_trial(alice, db_session):
    post_form(alice, "/subscriptions/new", FORM)
    assert sub_named(db_session, "Duolingo").trial_ends is None


def test_editing_moves_or_ends_the_trial(alice, db_session):
    sub_id = add_trial(alice)["id"]
    edit_page = alice.get(f"/subscriptions/{sub_id}/edit").text
    assert re.search(r'name="trial" value="1" id="sub-trial" checked', edit_page)

    later = (TODAY + timedelta(days=9)).isoformat()
    post_form(alice, f"/subscriptions/{sub_id}/edit", {**FORM, "next_payment": later, "trial": "1"})
    assert sub_named(db_session, "Duolingo").trial_ends.isoformat() == later

    post_form(alice, f"/subscriptions/{sub_id}/edit", {**FORM, "next_payment": later})   # box unticked
    assert sub_named(db_session, "Duolingo").trial_ends is None


def test_api_trial_field(alice):
    data = add_trial(alice)
    assert data["trial_ends"] == (TODAY + timedelta(days=5)).isoformat()
    moved = alice.patch(f"/api/subscriptions/{data['id']}", json={"next_payment": "2026-12-20"}).json()
    assert moved["trial_ends"] == "2026-12-20"                            # the trial follows the date
    assert alice.patch(f"/api/subscriptions/{data['id']}", json={"cost": "9.99"}).json()["trial_ends"] == "2026-12-20"
    ended = alice.patch(f"/api/subscriptions/{data['id']}", json={"trial": False}).json()
    assert ended["trial_ends"] is None
    normal = alice.post("/api/subscriptions", json={"name": "Netflix", "cost": "15.49", "billing_cycle": "monthly",
                                                    "next_payment": "2026-12-15"}).json()
    assert normal["trial_ends"] is None


# ---------- The Free trials section ----------
def test_free_trials_section_lists_trials_soonest_first(alice):
    add_trial(alice, "Duolingo", days=5)
    add_trial(alice, "Audible", days=1)
    alice.post("/api/subscriptions", json={"name": "Netflix", "cost": "15.49", "billing_cycle": "monthly",
                                           "next_payment": "2026-12-15"})
    page = " ".join(alice.get("/subscriptions").text.split())
    section = page.split('id="trials-heading"')[1].split("</section>")[0]
    assert section.index("Audible") < section.index("Duolingo")
    assert "Netflix" not in section
    assert "ends tomorrow" in section and "ends in 5 days" in section
    assert 'class="trial trial-urgent"' in section                        # 1 day left: highlighted
    assert "first charge $12.99, then monthly" in section
    assert page.count('<span class="tag tag-trial">Trial</span>') == 2   # tagged in the table too


def test_free_trials_section_when_there_are_none(alice):
    page = alice.get("/subscriptions").text
    assert "No free trials right now" in page


def test_ended_trial_leaves_the_section(alice, app):
    add_trial(alice, days=2)
    app.state.today = lambda: TODAY + timedelta(days=3)
    page = alice.get("/subscriptions").text
    assert "No free trials right now" in page and "tag-trial" not in page


# ---------- Reminders ----------
def test_trial_reminder_comes_at_least_three_days_early(alice, db_session):
    add_trial(alice, days=3)
    db_session.query(User).filter_by(username="alice").one().remind_days = 1     # normal payments: 1 day
    db_session.commit()
    alice.get("/subscriptions")                                           # refreshes the reminders
    kinds = [(n.subscription.name, n.kind) for n in db_session.scalars(select(Notification))]
    assert kinds == [("Duolingo", "trial")]


def test_trial_reminder_replaces_the_normal_one():
    class Sub:
        name, cost, billing_cycle, category = "Duolingo", 12.99, "yearly", "Education"
        next_payment = trial_ends = TODAY + timedelta(days=2)
    reminders = renewal_reminders([Sub()], TODAY)
    assert [r.kind for r in reminders] == ["trial"]
    Sub.trial_ends = None
    assert [r.kind for r in renewal_reminders([Sub()], TODAY)] == ["soon"]


def test_notification_page_dashboard_and_email_say_trial(alice, db_session):
    add_trial(alice, days=2)
    page = " ".join(alice.get("/notifications").text.split())
    assert "Free trial</span> <strong>Duolingo</strong> trial ends in 2 days" in page
    assert "First charge $12.99" in page
    assert "Duolingo</strong> free trial ends in 2 days, then charged" in " ".join(alice.get("/").text.split())

    user = db_session.query(User).filter_by(username="alice").one()
    pending = notifications.pending_email(db_session, user, TODAY)
    email = notifications.compose_email(user, pending, TODAY, "http://127.0.0.1:8000")
    assert email.subject == "Your Duolingo free trial ends in 2 days (then $12.99)"
    assert "free trial ends in 2 days (Thu, Dec 3), then $12.99 monthly. Cancel before then" in email.text


def test_api_reminders_report_trials(alice):
    add_trial(alice, days=2)
    assert [r["kind"] for r in alice.get("/api/reminders").json()] == ["trial"]


# ---------- Email scan ----------
@pytest.fixture
def scan_day(app):
    app.state.today = lambda: date(2026, 12, 6)


def test_trial_found_by_email_scan_is_added_as_a_trial(alice, scan_day, monkeypatch, db_session):
    page = scan_emails(alice, monkeypatch, E.TRIAL).text
    index = re.search(r'name="name_(\d+)" value="Duolingo"', page).group(1)
    assert f'name="trial_{index}" value="1"' in page
    form = dict(re.findall(r'name="((?:csrf_token|count|(?:name|cost|category|notes|next_payment|trial)_\d+))" '
                           r'value="([^"]*)"', page))
    form[f"billing_cycle_{index}"] = "monthly"
    form[f"add_{index}"] = "1"
    if not form.get(f"cost_{index}"):
        form[f"cost_{index}"] = "6.99"
    alice.post("/scan/add", data=form, follow_redirects=False)
    sub = sub_named(db_session, "Duolingo")
    assert sub.trial_ends == sub.next_payment
