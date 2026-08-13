"""Password hashing. Baseline is deliberately correct."""
import hashlib
import os

_ITERATIONS = 600_000
_HASH_VERSION = b"pbkdf2_sha256"


def hash_password(password: str, salt: bytes | None = None) -> tuple[bytes, bytes]:
    """Derive a versioned password hash using PBKDF2-HMAC-SHA256."""
    if salt is None:
        salt = os.urandom(16)
    derived = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), salt, _ITERATIONS
    ).hex().encode()
    digest = b"$".join((_HASH_VERSION, str(_ITERATIONS).encode(), derived))
    return digest, salt


def verify_password(password: str, digest: bytes, salt: bytes) -> bool:
    """Verify current hashes and unversioned hashes from the previous release."""
    parts = digest.split(b"$", 2)
    if len(parts) == 3 and parts[:2] == [_HASH_VERSION, str(_ITERATIONS).encode()]:
        candidate, _ = hash_password(password, salt)
    else:
        # Previous releases stored the PBKDF2 hex digest without a version tag.
        candidate = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), salt, _ITERATIONS
        ).hex().encode()
    return hashlib.compare_digest(candidate, digest)
