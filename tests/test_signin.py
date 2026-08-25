from app.crypto_utils import hash_password
from app.signin import (is_locked_out, record_failure, sign_in, session_is_live,
                        verify_credentials)


def store_with(username="ada", password="correct horse"):
    digest, salt = hash_password(password, b"s-1")
    return {username: {"salt": salt,
                       "digest": digest,
                       "failures": 0}}


def test_the_right_password_verifies_and_a_wrong_one_does_not():
    store = store_with()
    assert verify_credentials(store, "ada", "correct horse") is True
    assert verify_credentials(store, "ada", "wrong") is False
    assert verify_credentials(store, "nobody", "correct horse") is False


def test_failures_accumulate_until_the_account_locks():
    store = store_with()
    for _ in range(5):
        record_failure(store, "ada")
    assert is_locked_out(store, "ada") is True


def test_a_successful_sign_in_returns_a_live_session_and_clears_failures():
    store = store_with()
    record_failure(store, "ada")
    result = sign_in(store, "ada", "correct horse", audit=[])
    assert result["ok"] is True
    assert store["ada"]["failures"] == 0
    assert session_is_live(result["session"]) is True


def test_a_bad_password_is_reported_not_raised():
    store = store_with()
    result = sign_in(store, "ada", "wrong", audit=[])
    assert result == {"ok": False, "reason": "bad-credentials"}
    assert store["ada"]["failures"] == 1
