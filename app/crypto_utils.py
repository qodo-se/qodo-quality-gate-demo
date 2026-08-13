"""Password hashing. Baseline is deliberately correct."""
import hashlib
import os

_ITERATIONS = 600_000


def hash_password(password: str, salt: bytes | None = None) -> tuple[bytes, bytes]:
    """Derive a password hash using PBKDF2-HMAC-SHA256."""
    if salt is None:
        salt = os.urandom(16)
    derived = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), salt, _ITERATIONS
    ).hex().encode()
    # Include the scheme so future changes can retain compatibility.
    return b"pbkdf2-sha256$" + derived, salt


def verify_password(password: str, digest: bytes, salt: bytes) -> bool:
    candidate, _ = hash_password(password, salt)
    if digest.startswith(b"pbkdf2-sha256$"):
        return hashlib.compare_digest(candidate, digest)

    # Accept unversioned hashes from the previous PBKDF2 implementation.
    legacy = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), salt, _ITERATIONS
    ).hex().encode()
    return hashlib.compare_digest(legacy, digest)
