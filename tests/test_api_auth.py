"""Registering, signing in and out through the JSON API."""

from conftest import PASSWORD, api_register

from app.models import User


def test_register_signs_in(client):
    user = api_register(client, "Alice")
    assert user["username"] == "alice"           # stored in lowercase
    assert client.get("/api/auth/me").json() == user


def test_register_rejects_taken_username_ignoring_case(client, make_client):
    api_register(client, "alice")
    other = make_client()
    response = other.post("/api/auth/register", json={"username": "ALICE", "password": PASSWORD})
    assert response.status_code == 409


def test_register_validates_input(client):
    short_password = client.post("/api/auth/register", json={"username": "bob", "password": "short"})
    assert short_password.status_code == 422
    bad_name = client.post("/api/auth/register", json={"username": "a b", "password": PASSWORD})
    assert bad_name.status_code == 422


def test_password_is_not_stored_in_plain_text(client, db_session):
    api_register(client, "alice")
    user = db_session.query(User).one()
    assert PASSWORD not in user.password_hash


def test_login_and_logout(client):
    api_register(client, "alice")
    client.post("/api/auth/logout")
    assert client.get("/api/auth/me").status_code == 401

    wrong = client.post("/api/auth/login", json={"username": "alice", "password": "wrong-password"})
    assert wrong.status_code == 401
    unknown = client.post("/api/auth/login", json={"username": "nobody", "password": PASSWORD})
    assert unknown.status_code == 401
    assert wrong.json() == unknown.json()          # same message: does not reveal which usernames exist

    ok = client.post("/api/auth/login", json={"username": "ALICE", "password": PASSWORD})
    assert ok.status_code == 200
    assert client.get("/api/auth/me").json()["username"] == "alice"


def test_session_cookie_cannot_be_forged(client):
    api_register(client, "alice")
    client.cookies.set("sd_session", "eyJ1c2VyX2lkIjogMX0=.fake.signature")
    assert client.get("/api/auth/me").status_code == 401
