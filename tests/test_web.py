"""The HTML pages: sign-up/sign-in forms, the dashboard, and the subscription forms."""

from conftest import PASSWORD, api_register, csrf_from, post_form

NETFLIX_FORM = {"name": "Netflix", "cost": "15.49", "billing_cycle": "monthly",
                "category": "", "next_payment": "2026-12-15", "notes": "Family plan"}


def web_register(client, username="alice"):
    return post_form(client, "/register",
                     {"username": username, "password": PASSWORD, "confirm_password": PASSWORD})


# ---------- Signing up and in ----------
def test_register_form_signs_in_and_shows_dashboard(client):
    response = web_register(client)
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    page = client.get("/").text
    assert "Hi, alice" in page
    assert "Welcome, alice" in page                  # flash message
    assert "Welcome, alice" not in client.get("/").text   # ...shown only once


def test_register_form_errors_are_shown(client):
    response = post_form(client, "/register",
                         {"username": "alice", "password": PASSWORD, "confirm_password": "different-pass"})
    assert response.status_code == 400
    assert "do not match" in response.text
    assert 'value="alice"' in response.text          # the form keeps what was typed


def test_login_form(client):
    api_register(client, "alice")
    client.post("/api/auth/logout")

    wrong = post_form(client, "/login", {"username": "alice", "password": "nope-nope"})
    assert wrong.status_code == 400
    assert "Wrong username or password" in wrong.text

    ok = post_form(client, "/login", {"username": "alice", "password": PASSWORD, "next": "/subscriptions"})
    assert ok.status_code == 303
    assert ok.headers["location"] == "/subscriptions"


def test_login_never_redirects_to_another_site(client):
    api_register(client, "alice")
    client.post("/api/auth/logout")
    response = post_form(client, "/login",
                         {"username": "alice", "password": PASSWORD, "next": "https://evil.example"})
    assert response.headers["location"] == "/"


def test_logout_form(alice):
    response = post_form(alice, "/logout", {}, page="/")
    assert response.status_code == 303
    assert "Create account" in alice.get("/").text       # back to the public landing page


def test_pages_need_sign_in(client):
    response = client.get("/subscriptions", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login?next=/subscriptions"
    assert client.get("/subscriptions/new", follow_redirects=False).status_code == 303


# ---------- CSRF ----------
def test_forms_without_csrf_token_are_rejected(alice):
    response = alice.post("/subscriptions/new", data=NETFLIX_FORM)
    assert response.status_code == 400
    assert "expired" in response.text
    response = alice.post("/subscriptions/new", data={**NETFLIX_FORM, "csrf_token": "guess"})
    assert response.status_code == 400
    assert alice.get("/api/subscriptions").json() == []


def test_sign_in_gives_a_new_csrf_token(client):
    before = csrf_from(client.get("/register").text)
    web_register(client)
    after = csrf_from(client.get("/").text)
    assert before != after


# ---------- Subscriptions ----------
def test_add_subscription_through_the_form(alice):
    response = post_form(alice, "/subscriptions/new", NETFLIX_FORM)
    assert response.status_code == 303
    page = alice.get("/subscriptions").text
    assert "Netflix was added (Entertainment)" in page
    assert "$15.49" in page
    assert "Family plan" in page


def test_form_errors_keep_the_typed_values(alice):
    response = post_form(alice, "/subscriptions/new", {**NETFLIX_FORM, "cost": "abc"})
    assert response.status_code == 400
    assert "Please fix the highlighted fields" in response.text
    assert 'value="Netflix"' in response.text


def test_duplicate_name_error_on_form(alice):
    post_form(alice, "/subscriptions/new", NETFLIX_FORM)
    response = post_form(alice, "/subscriptions/new", {**NETFLIX_FORM, "name": "netflix"})
    assert response.status_code == 400
    assert "already have a subscription called" in response.text


def test_edit_and_delete_through_the_forms(alice):
    post_form(alice, "/subscriptions/new", NETFLIX_FORM)
    sub_id = alice.get("/api/subscriptions").json()[0]["id"]

    edit_url = f"/subscriptions/{sub_id}/edit"
    assert 'value="15.49"' in alice.get(edit_url).text
    response = post_form(alice, edit_url, {**NETFLIX_FORM, "cost": "17.99", "category": "Entertainment"})
    assert response.status_code == 303
    assert alice.get(f"/api/subscriptions/{sub_id}").json()["cost"] == "17.99"

    response = post_form(alice, f"/subscriptions/{sub_id}/delete", {}, page="/subscriptions")
    assert response.status_code == 303
    assert "Netflix was deleted" in alice.get("/subscriptions").text
    assert alice.get("/api/subscriptions").json() == []


def test_list_search_and_sort(alice):
    post_form(alice, "/subscriptions/load-samples", {}, page="/")
    page = alice.get("/subscriptions?sort=cost").text
    # most expensive per month first: GymPass 45.50 > CodeVault 18.75 > StreamBox 12.00
    assert page.index("GymPass") < page.index("CodeVault") < page.index("StreamBox")

    found = alice.get("/subscriptions?q=health").text
    assert "GymPass" in found and "MedApp" in found
    assert "StreamBox" not in found

    assert alice.get("/subscriptions?sort=nonsense").status_code == 200


def test_load_samples_fills_the_dashboard(alice):
    assert "No subscriptions yet" in alice.get("/").text
    response = post_form(alice, "/subscriptions/load-samples", {}, page="/")
    assert response.status_code == 303
    page = alice.get("/").text
    assert "Added 6 sample subscription(s)" in page
    assert "$93.24" in page and "$1,118.88" in page


def test_other_users_pages_are_not_found(alice, make_client):
    post_form(alice, "/subscriptions/new", NETFLIX_FORM)
    sub_id = alice.get("/api/subscriptions").json()[0]["id"]

    bob = make_client()
    web_register(bob, "bob")
    assert bob.get(f"/subscriptions/{sub_id}/edit").status_code == 404
    token = csrf_from(bob.get("/").text)
    assert bob.post(f"/subscriptions/{sub_id}/delete", data={"csrf_token": token}).status_code == 404
    assert "Netflix" not in bob.get("/subscriptions").text
    assert len(alice.get("/api/subscriptions").json()) == 1


def test_unknown_page_shows_html_404_but_api_returns_json(client):
    page = client.get("/no-such-page")
    assert page.status_code == 404
    assert "Page not found" in page.text
    api = client.get("/api/no-such-endpoint")
    assert api.status_code == 404
    assert api.json() == {"detail": "Not Found"}
