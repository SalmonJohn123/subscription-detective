"""Category suggestions: the user's own earlier choices and online (Wikidata) lookups.
The internet is never used here: lookups are fakes that answer from a dict."""

import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core.categories import category_from_description
from app.models import CategoryChoice, ServiceLookup, User
from app.services import category_lookup as lookup_module
from app.services.category_lookup import LookupFailed, limited, suggest_category, wikidata_description

from conftest import api_register, post_form

DESCRIPTIONS = {
    "Mubi": "video streaming service",
    "Todoist": "project management software",
    "Nebula": "genus of insects",
    "Tinder": "social network and dating platform",
}


class FakeLookup:
    """Answers like wikidata_description, from DESCRIPTIONS, and counts the calls."""

    def __init__(self, answers=DESCRIPTIONS, fail=False):
        self.answers, self.fail, self.calls = answers, fail, []

    def __call__(self, name):
        self.calls.append(name)
        if self.fail:
            raise LookupFailed("no network")
        return self.answers.get(name)


def new_sub(name, category=""):
    return {"name": name, "cost": "9.99", "billing_cycle": "monthly", "category": category,
            "next_payment": "2026-12-20"}


@pytest.fixture
def user(db_session):
    user = User(username="bob", password_hash="x")
    db_session.add(user)
    db_session.commit()
    return user


# ============================================================
# Description -> category (pure rules in app/core)
# ============================================================
def test_category_from_description():
    assert category_from_description("video streaming service") == "Entertainment"
    assert category_from_description("Chinese video streaming service") == "Entertainment"
    assert category_from_description("project management software") == "Software"
    assert category_from_description("subscription-based service for macOS and iOS applications") == "Software"
    assert category_from_description("multiplayer online cycling video game") == "Health"   # fitness first
    assert category_from_description("online language learning platform") == "Education"


def test_description_must_describe_a_service():
    assert category_from_description("genus of insects") is None
    assert category_from_description("body of interstellar clouds") is None     # "clouds" is not a service
    assert category_from_description("apple cultivar") is None                  # "apple" is not "app"
    assert category_from_description("social network and dating platform") is None   # no matching category
    assert category_from_description("") is None
    assert category_from_description(None) is None


# ============================================================
# Talking to Wikidata (with a fake HTTP function)
# ============================================================
@pytest.fixture
def fake_http(monkeypatch):
    requests = []
    results = {}

    def http(url, timeout):
        params = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        requests.append(params)
        if params["search"] == "boom":
            raise urllib.error.URLError("no network")
        found = results.get(params["search"])
        return {"search": [{"label": params["search"], "description": found}] if found else []}

    monkeypatch.setattr(lookup_module, "HTTP", http)
    return requests, results


def test_wikidata_uses_the_top_match_only(fake_http):
    requests, results = fake_http
    results["Mubi"] = "video streaming service"
    assert wikidata_description("Mubi") == "video streaming service"
    assert requests[0]["limit"] == "1" and requests[0]["language"] == "en" and requests[0]["uselang"] == "en"


def test_wikidata_tries_the_first_word_when_the_full_name_is_unknown(fake_http):
    requests, results = fake_http
    results["Mubi"] = "video streaming service"
    assert wikidata_description("Mubi Premium") == "video streaming service"
    assert [r["search"] for r in requests] == ["Mubi Premium", "Mubi"]


def test_wikidata_searches_chinese_names_in_chinese(fake_http):
    requests, results = fake_http
    results["爱奇艺"] = "Chinese video streaming service"
    assert wikidata_description("爱奇艺") == "Chinese video streaming service"
    assert requests[0]["language"] == "zh" and requests[0]["uselang"] == "en"


def test_wikidata_nothing_found_and_network_errors(fake_http):
    assert wikidata_description("Unheardof") is None
    with pytest.raises(LookupFailed):
        wikidata_description("boom")


def test_limited_lookup_refuses_when_not_allowed():
    fake = FakeLookup()
    allowed = iter([True, False])
    lookup = limited(fake, lambda: next(allowed))
    assert lookup("Mubi") == "video streaming service"
    with pytest.raises(LookupFailed):
        lookup("Mubi")
    assert fake.calls == ["Mubi"]


# ============================================================
# Putting it together (services)
# ============================================================
def test_known_services_need_no_lookup(db_session, user):
    fake = FakeLookup()
    result = suggest_category(db_session, user, "Netflix", lookup=fake)
    assert (result.category, result.source) == ("Entertainment", "known")
    amazon = suggest_category(db_session, user, "Amazon", lookup=fake)
    assert amazon.category is None and len(amazon.candidates) > 1      # ambiguous: no guessing online
    assert fake.calls == []


def test_online_lookup_is_cached(db_session, user):
    fake = FakeLookup()
    first = suggest_category(db_session, user, "Mubi", lookup=fake)
    assert (first.category, first.source, first.description) == ("Entertainment", "online", "video streaming service")
    again = suggest_category(db_session, user, "  MUBI ", lookup=fake)
    assert again.category == "Entertainment"
    assert fake.calls == ["Mubi"]                                         # looked up once
    # Without a lookup (e.g. CSV import) earlier answers are still used
    assert suggest_category(db_session, user, "mubi").category == "Entertainment"


def test_nothing_found_is_cached_too_but_failures_are_not(db_session, user):
    fake = FakeLookup()
    assert suggest_category(db_session, user, "Unheardof", lookup=fake).category is None
    assert suggest_category(db_session, user, "Unheardof", lookup=fake).category is None
    assert fake.calls == ["Unheardof"]

    broken = FakeLookup(fail=True)
    assert suggest_category(db_session, user, "Todoist", lookup=broken).category is None
    working = FakeLookup()
    assert suggest_category(db_session, user, "Todoist", lookup=working).category == "Software"
    assert working.calls == ["Todoist"]


def test_old_answers_are_looked_up_again(db_session, user):
    db_session.add(ServiceLookup(name_key="mubi", description=None,
                                 looked_up_at=datetime.now(timezone.utc) - timedelta(days=200)))
    db_session.commit()
    assert suggest_category(db_session, user, "Mubi").category is None          # no lookup: use the old answer
    fake = FakeLookup()
    assert suggest_category(db_session, user, "Mubi", lookup=fake).category == "Entertainment"
    assert fake.calls == ["Mubi"]


def test_wrong_meanings_and_short_names_give_no_suggestion(db_session, user):
    fake = FakeLookup()
    nebula = suggest_category(db_session, user, "Nebula", lookup=fake)
    assert nebula.category is None and nebula.description == "genus of insects"
    assert suggest_category(db_session, user, "Mu", lookup=fake).category is None
    assert fake.calls == ["Nebula"]


# ============================================================
# Through the app
# ============================================================
def test_online_lookup_is_off_unless_configured(app):
    assert app.state.category_lookup is None


def test_new_subscription_with_empty_category_is_looked_up(app, alice):
    app.state.category_lookup = FakeLookup()
    response = alice.post("/api/subscriptions", json=new_sub("Todoist"))
    assert response.status_code == 201
    assert response.json()["category"] == "Software"


def test_web_form_uses_the_lookup_too(app, alice):
    app.state.category_lookup = FakeLookup()
    response = post_form(alice, "/subscriptions/new", new_sub("Mubi"))
    assert response.status_code == 303
    assert alice.get("/api/subscriptions").json()[0]["category"] == "Entertainment"


def test_unknown_and_offline_fall_back_to_other(app, alice):
    app.state.category_lookup = FakeLookup(fail=True)
    assert alice.post("/api/subscriptions", json=new_sub("Mubi")).json()["category"] == "Other"


def test_a_changed_category_is_remembered(app, alice, db_session):
    app.state.category_lookup = FakeLookup()
    sub = alice.post("/api/subscriptions", json=new_sub("Nebula")).json()
    assert sub["category"] == "Other"                                    # insects are not a service
    alice.patch(f"/api/subscriptions/{sub['id']}", json={"category": "Entertainment"})
    alice.delete(f"/api/subscriptions/{sub['id']}")

    again = alice.post("/api/subscriptions", json=new_sub("NEBULA")).json()
    assert again["category"] == "Entertainment"
    hint = alice.get("/api/categories/suggest?name=nebula").json()
    assert (hint["suggested"], hint["source"]) == ("Entertainment", "yours")


def test_your_choice_beats_the_built_in_list(alice):
    alice.post("/api/subscriptions", json=new_sub("Netflix", "Family"))
    hint = alice.get("/api/categories/suggest?name=netflix").json()
    assert (hint["suggested"], hint["source"]) == ("Family", "yours")


def test_editing_other_fields_remembers_nothing(alice, db_session):
    sub = alice.post("/api/subscriptions", json=new_sub("Mubi")).json()              # no lookup: Other
    alice.patch(f"/api/subscriptions/{sub['id']}", json={"cost": "5.00", "category": "Other"})
    assert db_session.scalars(select(CategoryChoice)).all() == []


def test_choices_are_per_user(app, alice, make_client):
    alice.post("/api/subscriptions", json=new_sub("Mubi", "Movies"))
    bob = make_client()
    api_register(bob, "bob")
    assert bob.get("/api/categories/suggest?name=Mubi").json()["suggested"] is None


def test_suggest_endpoint_looks_up_online_only_when_asked_and_signed_in(app, client, alice):
    fake = FakeLookup()
    app.state.category_lookup = fake
    assert alice.get("/api/categories/suggest?name=Mubi").json()["suggested"] is None
    assert fake.calls == []
    hint = alice.get("/api/categories/suggest?name=Mubi&online=true").json()
    assert hint == {"suggested": "Entertainment", "source": "online",
                    "description": "video streaming service", "candidates": []}

    alice.post("/api/auth/logout")
    alice.get("/api/categories/suggest?name=Todoist&online=true")
    assert fake.calls == ["Mubi"]                         # signed out: never looked up


def test_online_lookups_are_rate_limited(app, alice):
    fake = FakeLookup(answers={})
    app.state.category_lookup = fake
    for i in range(40):
        alice.get(f"/api/categories/suggest?name=Unknown{i}&online=true")
    assert len(fake.calls) == 30
