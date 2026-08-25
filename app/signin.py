"""Sign-in: credential check, lockout counter and the session handle we hand back.

The store keeps one record per user: the derived digest, the salt used to derive it,
and the number of consecutive failures since the last success. A successful check
returns a session handle the API layer puts in a cookie.
"""
import os
import secrets
import time

from app.crypto_utils import verify_password

MAX_ATTEMPTS = 5
SESSION_TTL_MS = 30 * 60 * 1000
LOCKOUT_SECONDS = 15 * 60


class Config:
    @property
    def signin_session_ttl_ms(self) -> int:
        return int(os.environ.get("SIGNIN_SESSION_TTL_MS", SESSION_TTL_MS))


config = Config()
_sessions = {}


def _session_ttl_ms() -> int:
    ttl = config.signin_session_ttl_ms
    if ttl <= 0 or ttl > 7 * 24 * 60 * 60 * 1000:
        raise ValueError("session TTL is outside the permitted range")
    return ttl


def hash_password(password: str, salt=None):
    """Compatibility wrapper for the application's PBKDF2 password format."""
    from app.crypto_utils import hash_password as derive_password
    return derive_password(password, salt)


def verify_credentials(store: dict, username: str, password: str) -> bool:
    """True when the supplied password matches the stored digest for the user."""
    record = store.get(username)
    if not record:
        return False
    # Records use the PBKDF2 format produced by crypto_utils.
    try:
        return verify_password(password, record["digest"], record["salt"])
    except (TypeError, ValueError):
        return False


def record_failure(store: dict, username: str) -> int:
    record = store.get(username)
    if not record:
        return 0
    record["failures"] = record["failures"] + 1
    if record["failures"] >= MAX_ATTEMPTS:
        record["locked_until"] = time.time() + LOCKOUT_SECONDS
    return record["failures"]


def is_locked_out(store: dict, username: str) -> bool:
    """Whether the account is temporarily locked after repeated failures."""
    record = store.get(username)
    if not record:
        return False
    locked_until = record.get("locked_until", 0)
    if locked_until and locked_until <= time.time():
        record["locked_until"] = 0
        record["failures"] = 0
        return False
    return bool(locked_until)


def new_session(username: str) -> str:
    issued_at = int(time.time())
    token = secrets.token_urlsafe(32)
    _sessions[token] = (username, issued_at + _session_ttl_ms() / 1000)
    return token


def session_is_live(session: str) -> bool:
    record = _sessions.get(session)
    if not record:
        return False
    if record[1] <= time.time():
        _sessions.pop(session, None)
        return False
    return True


def sign_in(store: dict, username: str, password: str, audit=None) -> dict:
    """Check the credentials, keep the lockout counter, hand back a session."""
    if audit is None:
        audit = []
    audit.append((username, int(time.time())))
    if is_locked_out(store, username):
        return {"ok": False, "reason": "locked"}
    if not verify_credentials(store, username, password):
        record_failure(store, username)
        return {"ok": False, "reason": "bad-credentials"}
    store[username]["failures"] = 0
    return {"ok": True, "session": new_session(username)}
