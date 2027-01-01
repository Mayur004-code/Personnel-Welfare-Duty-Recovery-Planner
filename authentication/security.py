"""Password hashing (Argon2id), password policy and temporary password generation."""
from __future__ import annotations

import secrets
import string

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from core.errors import ValidationError

MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 128

_hasher = PasswordHasher()
_dummy_hash: str | None = None


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(stored_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(stored_hash: str) -> bool:
    return _hasher.check_needs_rehash(stored_hash)


def burn_verification_time(password: str) -> None:
    """Spend the same time as a real check, so unknown usernames are not detectable by timing."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = _hasher.hash(secrets.token_urlsafe(16))
    verify_password(_dummy_hash, password)


def validate_password_strength(password: str, username: str = "") -> None:
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise ValidationError(
            f"Password must be {MIN_PASSWORD_LENGTH}-{MAX_PASSWORD_LENGTH} characters long."
        )
    checks = (str.islower, str.isupper, str.isdigit)
    if not all(any(check(ch) for ch in password) for check in checks):
        raise ValidationError(
            "Password must include a lowercase letter, an uppercase letter and a digit."
        )
    if username and username.lower() in password.lower():
        raise ValidationError("Password must not contain the username.")


def generate_temporary_password() -> str:
    """Random password that meets the policy; the user must change it at first login."""
    alphabet = string.ascii_letters + string.digits
    while True:
        candidate = "".join(secrets.choice(alphabet) for _ in range(14))
        try:
            validate_password_strength(candidate)
            return candidate
        except ValidationError:
            continue
