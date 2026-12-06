"""Subscription endpoints: create, read, update, delete, summary, and user isolation."""

import json

from conftest import api_register

from app.models import User
from app.services.subscriptions import add_sample_subscriptions

NETFLIX = {"name": "Netflix", "cost": "15.49", "billing_cycle": "monthly", "next_payment": "2026-12-15"}


def test_endpoints_require_sign_in(client):
    assert client.get("/api/subscriptions").status_code == 401
    assert client.post("/api/subscriptions", json=NETFLIX).status_code == 401
    assert client.get("/api/summary").status_code == 401


def test_create_and_list(alice):
    response = alice.post("/api/subscriptions", json=NETFLIX)
    assert response.status_code == 201
    sub = response.json()
    assert sub["name"] == "Netflix"
    assert sub["cost"] == "15.49"
    assert sub["category"] == "Entertainment"      # detected from the name
    assert sub["annual_cost"] == "185.88"
    assert alice.get("/api/subscriptions").json() == [sub]


def test_create_accepts_number_cost_and_explicit_category(alice):
    body = {**NETFLIX, "name": "Team Chat", "cost": 8, "category": "productivity"}
    sub = alice.post("/api/subscriptions", json=body).json()
    assert sub["cost"] == "8.00"
    assert sub["category"] == "Software"           # mapped to a standard category

    custom = alice.post("/api/subscriptions", json={**NETFLIX, "name": "Vet Plan", "category": "pets"}).json()
    assert custom["category"] == "Pets"            # custom categories are kept (tidied up)


def test_unknown_name_without_category_becomes_other(alice):
    sub = alice.post("/api/subscriptions", json={**NETFLIX, "name": "Zzyzx Club"}).json()
    assert sub["category"] == "Other"


def test_validation_errors_are_reported_per_field(alice):
    body = {"name": "", "cost": "-3", "billing_cycle": "daily", "next_payment": "12/15/2026"}
    response = alice.post("/api/subscriptions", json=body)
    assert response.status_code == 422
    errors = response.json()["detail"]["errors"]
    assert set(errors) == {"name", "cost", "billing_cycle", "next_payment"}


def test_duplicate_name_is_rejected_ignoring_case(alice):
    alice.post("/api/subscriptions", json=NETFLIX)
    response = alice.post("/api/subscriptions", json={**NETFLIX, "name": "NETFLIX"})
    assert response.status_code == 409


def test_patch_changes_only_given_fields(alice):
    sub = alice.post("/api/subscriptions", json=NETFLIX).json()
    response = alice.patch(f"/api/subscriptions/{sub['id']}", json={"cost": "17.99"})
    assert response.status_code == 200
    updated = response.json()
    assert updated["cost"] == "17.99"
    assert updated["name"] == "Netflix"
    assert updated["next_payment"] == "2026-12-15"

    bad = alice.patch(f"/api/subscriptions/{sub['id']}", json={"billing_cycle": "hourly"})
    assert bad.status_code == 422


def test_patch_rename_to_existing_name_conflicts(alice):
    alice.post("/api/subscriptions", json=NETFLIX)
    other = alice.post("/api/subscriptions", json={**NETFLIX, "name": "Hulu"}).json()
    response = alice.patch(f"/api/subscriptions/{other['id']}", json={"name": "netflix"})
    assert response.status_code == 409


def test_delete(alice):
    sub = alice.post("/api/subscriptions", json=NETFLIX).json()
    assert alice.delete(f"/api/subscriptions/{sub['id']}").status_code == 204
    assert alice.get(f"/api/subscriptions/{sub['id']}").status_code == 404
    assert alice.get("/api/subscriptions").json() == []


def test_users_cannot_see_or_change_each_others_data(alice, make_client):
    sub = alice.post("/api/subscriptions", json=NETFLIX).json()

    bob = make_client()
    api_register(bob, "bob")
    assert bob.get("/api/subscriptions").json() == []
    # Someone else's id behaves exactly like a missing one
    assert bob.get(f"/api/subscriptions/{sub['id']}").status_code == 404
    assert bob.patch(f"/api/subscriptions/{sub['id']}", json={"cost": "1"}).status_code == 404
    assert bob.delete(f"/api/subscriptions/{sub['id']}").status_code == 404
    # Bob may use the same name as Alice
    assert bob.post("/api/subscriptions", json=NETFLIX).status_code == 201

    assert alice.get(f"/api/subscriptions/{sub['id']}").json()["cost"] == "15.49"


def test_summary_matches_benchmark(alice, db_session):
    user = db_session.query(User).filter_by(username="alice").one()
    assert add_sample_subscriptions(db_session, user) == 6

    summary = alice.get("/api/summary").json()      # today = 2026-12-01, next 7 days
    assert summary["count"] == 6
    assert summary["total_monthly"] == "93.24"
    assert summary["total_annual"] == "1118.88"
    assert [p["name"] for p in summary["upcoming"]] == ["StreamBox", "CloudDrive Pro", "CodeVault"]
    assert alice.get("/api/summary?days=400").status_code == 422


def test_json_body_with_wrong_content_type_is_refused(alice):
    # A plain HTML form on another site cannot send application/json,
    # so the API must not accept a JSON-looking body sent as text/plain.
    response = alice.post("/api/subscriptions", content=json.dumps(NETFLIX),
                          headers={"Content-Type": "text/plain"})
    assert response.status_code == 422


def test_category_suggest(client):
    assert client.get("/api/categories/suggest?name=Spotify").json()["suggested"] == "Music"
    amazon = client.get("/api/categories/suggest?name=amazon").json()
    assert amazon["suggested"] is None
    assert len(amazon["candidates"]) > 1
