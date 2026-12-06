"""Budget, reminders, calendar, cash flow and .ics: through the API and the web pages."""

from conftest import post_form

from app.models import User
from app.services.subscriptions import add_sample_subscriptions


def load_samples(db_session, username="alice"):
    user = db_session.query(User).filter_by(username=username).one()
    add_sample_subscriptions(db_session, user)


# ---------- API ----------
def test_insight_endpoints_require_sign_in(client):
    for url in ("/api/budget", "/api/reminders", "/api/calendar", "/api/cashflow", "/api/calendar.ics"):
        assert client.get(url).status_code == 401, url
    assert client.put("/api/budget", json={"monthly_budget": "10"}).status_code == 401


def test_budget_api(alice, db_session):
    load_samples(db_session)
    assert alice.get("/api/budget").json() == {"monthly_budget": None, "status": None}

    data = alice.put("/api/budget", json={"monthly_budget": "100"}).json()
    assert data["monthly_budget"] == "100.00"
    assert data["status"] == {"budget": "100.00", "spent": "93.24", "remaining": "6.76",
                              "percent": 93, "level": "warning"}

    assert alice.put("/api/budget", json={"monthly_budget": 50}).json()["status"]["level"] == "over"
    assert alice.put("/api/budget", json={"monthly_budget": "abc"}).status_code == 422
    assert alice.put("/api/budget", json={"monthly_budget": None}).json()["monthly_budget"] is None


def test_reminders_api(alice, db_session):
    load_samples(db_session)
    reminders = alice.get("/api/reminders").json()
    assert [(r["name"], r["days_left"], r["kind"]) for r in reminders] == [
        ("StreamBox", 0, "soon"), ("CloudDrive Pro", 7, "big")]


def test_calendar_api(alice, db_session):
    load_samples(db_session)
    december = alice.get("/api/calendar").json()            # defaults to this month (Dec 2026)
    assert december["month"] == "2026-12"
    assert [d["date"] for d in december["days"]] == ["2026-12-01", "2026-12-08", "2026-12-15", "2026-12-29"]
    assert december["total"] == "202.25"
    dec_8 = december["days"][1]
    assert dec_8["total"] == "138.75"
    assert [p["name"] for p in dec_8["payments"]] == ["CloudDrive Pro", "CodeVault"]

    january = alice.get("/api/calendar?month=2027-01").json()
    assert "2027-01-10" in [d["date"] for d in january["days"]]          # MedApp starts in January
    assert alice.get("/api/calendar?month=2027-13").status_code == 422


def test_cashflow_api(alice, db_session):
    load_samples(db_session)
    flow = alice.get("/api/cashflow?months=3").json()
    assert flow == [{"month": "2026-12", "amount": "202.25"},
                    {"month": "2027-01", "amount": "83.24"},
                    {"month": "2027-02", "amount": "83.24"}]
    assert alice.get("/api/cashflow?months=0").status_code == 422


def test_ics_download_api(alice, db_session):
    load_samples(db_session)
    response = alice.get("/api/calendar.ics?alarm_days=7")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/calendar")
    assert "attachment" in response.headers["content-disposition"]
    assert "TRIGGER:-P6DT15H" in response.text
    assert response.text.count("BEGIN:VEVENT") == 60
    assert alice.get("/api/calendar.ics?alarm_days=2").status_code == 422


def test_users_only_get_their_own_calendar(alice, db_session, make_client):
    load_samples(db_session)
    bob = make_client()
    bob.post("/api/auth/register", json={"username": "bob", "password": "secret-pass-123"})
    assert bob.get("/api/calendar").json()["days"] == []
    assert "BEGIN:VEVENT" not in bob.get("/api/calendar.ics").text


# ---------- Web pages ----------
def test_dashboard_shows_reminders_chart_and_budget_prompt(alice, db_session):
    load_samples(db_session)
    page = alice.get("/").text
    assert "Coming up" in page
    assert "<strong>StreamBox</strong> renews today" in page
    assert "<strong>CloudDrive Pro</strong> renews in 7 days" in page
    assert "Charges per month, next 12 months" in page
    assert page.count('class="hit"') == 12                        # one hover target per month
    assert "Biggest month: December 2026 ($202.25)" in page
    assert "Set a budget" in page


def test_settings_budget_form(alice, db_session):
    load_samples(db_session)
    response = post_form(alice, "/settings/budget", {"monthly_budget": "100"}, page="/settings")
    assert response.status_code == 303
    page = alice.get("/").text
    assert "Monthly budget set to $100.00" in page
    assert "93%" in page and "Close to the limit" in page
    assert "Budget $100.00" in page                                # line on the chart
    assert 'value="100.00"' in alice.get("/settings").text

    bad = post_form(alice, "/settings/budget", {"monthly_budget": "lots"}, page="/settings")
    assert bad.status_code == 400
    assert "Budget must be a number" in bad.text

    post_form(alice, "/settings/budget", {"monthly_budget": ""}, page="/settings")
    assert "Budget removed" in alice.get("/").text


def test_settings_requires_csrf(alice):
    assert alice.post("/settings/budget", data={"monthly_budget": "5"}).status_code == 400


def test_calendar_page(alice, db_session):
    load_samples(db_session)
    page = alice.get("/calendar").text
    assert "December 2026" in page
    assert "5 payments this month, $202.25 in total" in page   # two on Dec 8
    assert "/calendar?month=2026-11" in page and "/calendar?month=2027-01" in page
    assert 'class="cal-cell today"' in page

    assert "January 2027" in alice.get("/calendar?month=2027-01").text
    assert "December 2026" in alice.get("/calendar?month=nonsense").text   # falls back to this month


def test_calendar_page_and_download_need_sign_in(client):
    assert client.get("/calendar", follow_redirects=False).status_code == 303
    assert client.get("/calendar.ics", follow_redirects=False).status_code == 303
    assert client.get("/settings", follow_redirects=False).status_code == 303


def test_calendar_download_from_web(alice, db_session):
    load_samples(db_session)
    response = alice.get("/calendar.ics?alarm_days=1")
    assert response.status_code == 200
    assert "TRIGGER:-PT15H" in response.text


def test_edit_form_shows_the_next_upcoming_payment(alice, db_session):
    load_samples(db_session)
    gym = next(s for s in alice.get("/api/subscriptions").json() if s["name"] == "GymPass")
    assert gym["next_payment"] == "2026-11-29"                    # stored date is in the past
    assert 'value="2026-12-29"' in alice.get(f"/subscriptions/{gym['id']}/edit").text
