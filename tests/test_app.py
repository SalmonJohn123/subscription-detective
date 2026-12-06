from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

from app.models import Subscription, User


def test_home_page_shows_sample_preview(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "$93.24" in response.text
    assert "$1,118.88" in response.text


def test_health_and_meta(client):
    assert client.get("/api/health").json()["status"] == "ok"
    meta = client.get("/api/meta").json()
    assert meta["billing_cycles"] == ["weekly", "monthly", "quarterly", "yearly"]
    assert meta["categories"][0]["name"] == "Entertainment"


def test_api_docs_available(client):
    assert client.get("/docs").status_code == 200


def test_tables_are_created(client, app):
    tables = inspect(app.state.engine).get_table_names()
    assert {"users", "subscriptions"} <= set(tables)


def make_user(session, username="alice"):
    user = User(username=username, password_hash="x")
    session.add(user)
    session.commit()
    return user


def make_sub(user, name, cost="12.99"):
    sub = Subscription(user=user, cost=Decimal(cost), billing_cycle="monthly",
                       category="Entertainment", next_payment=date(2026, 12, 1))
    sub.set_name(name)
    return sub


def test_money_is_stored_as_cents(db_session):
    user = make_user(db_session)
    db_session.add(make_sub(user, "Netflix", "15.49"))
    db_session.commit()
    stored = db_session.scalars(select(Subscription)).one()
    assert stored.cost_cents == 1549
    assert stored.cost == Decimal("15.49")


def test_subscription_names_unique_per_user_ignoring_case(db_session):
    alice = make_user(db_session, "alice")
    bob = make_user(db_session, "bob")
    db_session.add_all([make_sub(alice, "Netflix"), make_sub(bob, "Netflix")])   # different users: fine
    db_session.commit()

    db_session.add(make_sub(alice, "NETFLIX"))                                    # same user: rejected
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_deleting_user_deletes_their_subscriptions(db_session):
    user = make_user(db_session)
    db_session.add(make_sub(user, "Netflix"))
    db_session.commit()
    db_session.delete(user)
    db_session.commit()
    assert db_session.scalars(select(Subscription)).all() == []
