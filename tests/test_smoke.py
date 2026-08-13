import hashlib

from app.crypto_utils import hash_password, verify_password


def test_roundtrip():
    digest, salt = hash_password("correct horse battery staple")
    assert verify_password("correct horse battery staple", digest, salt)
    assert not verify_password("wrong", digest, salt)


def test_hash_uses_versioned_pbkdf2():
    salt = b"0123456789abcdef"
    digest, returned_salt = hash_password("password", salt)
    expected = hashlib.pbkdf2_hmac("sha256", b"password", salt, 600_000).hex().encode()

    assert returned_salt == salt
    assert digest == b"pbkdf2_sha256$600000$" + expected


def test_verifies_unversioned_legacy_pbkdf2_hash():
    salt = b"0123456789abcdef"
    legacy_digest = hashlib.pbkdf2_hmac("sha256", b"password", salt, 600_000).hex().encode()

    assert verify_password("password", legacy_digest, salt)
    assert not verify_password("wrong", legacy_digest, salt)
