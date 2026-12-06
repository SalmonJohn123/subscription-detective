"""Password hashing and safe redirects."""

from app.deps import safe_next
from app.security import hash_password, verify_password


def test_hash_is_not_the_password_and_verifies():
    stored = hash_password("hunter2-hunter2")
    assert "hunter2" not in stored
    assert stored.startswith("scrypt$")
    assert verify_password("hunter2-hunter2", stored)
    assert not verify_password("hunter2-hunter3", stored)


def test_same_password_gets_different_hashes():
    # each hash uses its own random salt
    assert hash_password("same-password") != hash_password("same-password")


def test_verify_rejects_garbage():
    assert not verify_password("x", "")
    assert not verify_password("x", "md5$abc")
    assert not verify_password("x", "scrypt$a$b$c$d$e")


def test_safe_next_only_allows_local_paths():
    assert safe_next("/subscriptions") == "/subscriptions"
    assert safe_next("https://evil.example") == "/"
    assert safe_next("//evil.example") == "/"
    assert safe_next(None) == "/"
    assert safe_next("") == "/"
