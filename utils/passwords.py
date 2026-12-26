"""Owner password checks and hashing, shared by hfg-login and hfg-dashboard.

Existing rows hold plain text or Werkzeug hashes; both keep working. New
passwords are written as Argon2id only when PASSWORD_ARGON2_ENABLED=true. Turn it
on after this version of hfg-login, hfg-dashboard and hfg-onboard is live
everywhere: older versions cannot check an Argon2 hash, so a rollback after that
would stop those owners from signing in.
"""
import hmac
import os

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError
from werkzeug.security import check_password_hash

HASH_PREFIXES = ("$argon2", "pbkdf2:", "scrypt:")
# OWASP minimum for Argon2id; 19 MiB per check fits a small Render instance.
_HASHER = PasswordHasher(memory_cost=19456, time_cost=2, parallelism=1)


def is_hashed(stored) -> bool:
    return str(stored or "").startswith(HASH_PREFIXES)


def verify_password(stored, provided) -> bool:
    if not stored or not provided:
        return False
    stored, provided = str(stored), str(provided)
    if stored.startswith("$argon2"):
        try:
            return _HASHER.verify(stored, provided)
        except (Argon2Error, InvalidHashError):
            return False
    if not is_hashed(stored):
        return hmac.compare_digest(stored.encode(), provided.encode())
    try:
        return check_password_hash(stored, provided)
    except Exception:
        return False


def argon2_enabled() -> bool:
    return (os.getenv("PASSWORD_ARGON2_ENABLED") or "").strip().lower() in ("true", "1", "yes", "on")


def password_for_storage(value: str) -> str:
    return _HASHER.hash(value) if argon2_enabled() else value


def needs_upgrade(stored) -> bool:
    """True when a password that was just checked should be stored again as Argon2id."""
    if not stored or not argon2_enabled():
        return False
    return not str(stored).startswith("$argon2") or _HASHER.check_needs_rehash(str(stored))
