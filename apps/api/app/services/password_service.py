"""Temporary passwords, and replacing them with the user's own.

``Users`` fields:
  must_change_password      on while the password is one the team handed out
  temp_password_expires_at  when that password stops working (absent = never)
  password_version          goes up on every change; tokens from before it stop working
"""

from __future__ import annotations

import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from app.auth import get_password_hash, verify_password
from app.database import get_database

logger = logging.getLogger(__name__)

TEMP_PASSWORD_DAYS = 7
MAX_BYTES = 72  # bcrypt ignores anything after this
# No characters that are easy to misread when a password is typed from a message.
_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"

RULES_MESSAGE = "Use at least 8 characters, with one uppercase letter, one number and one symbol."
TOO_LONG_MESSAGE = "That password is too long. Use 72 characters or fewer."
SAME_MESSAGE = "Choose a password different from the temporary one."


class PasswordError(Exception):
    """A password that can't be saved; ``code`` tells the app which message to show."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


def new_temporary_password() -> str:
    """16 random characters in four groups, ~92 bits."""
    return "-".join("".join(secrets.choice(_ALPHABET) for _ in range(4)) for _ in range(4))


def check_rules(password: str) -> None:
    """Keep in step with frontend/src/lib/password-rules.ts."""
    if len(password.encode("utf-8")) > MAX_BYTES:
        raise PasswordError("weak_password", TOO_LONG_MESSAGE)
    wanted = (r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9\s]")
    if len(password) < 8 or not all(re.search(pattern, password) for pattern in wanted):
        raise PasswordError("weak_password", RULES_MESSAGE)


def temporary_fields(password: str) -> dict[str, Any]:
    """``Users`` fields for an account whose password is ``password`` until first sign-in."""
    expires = datetime.now(timezone.utc) + timedelta(days=TEMP_PASSWORD_DAYS)
    return {
        "password": get_password_hash(password),
        "must_change_password": True,
        "temp_password_expires_at": expires.isoformat(),
    }


def temporary_expired(user: dict[str, Any]) -> bool:
    expires = user.get("temp_password_expires_at")
    if not user.get("must_change_password") or not expires:
        return False
    return datetime.now(timezone.utc) >= datetime.fromisoformat(expires)


def set_own_password(email: str, new_password: str) -> None:
    """Replace a temporary password; the temporary one stops working at once."""
    check_rules(new_password)
    users = get_database()["Users"]
    user = users.find_one({"email": email})
    if not user or not user.get("must_change_password"):
        raise PasswordError("not_temporary", "This account already has its own password.")
    if verify_password(new_password, user["password"]):
        raise PasswordError("same_password", SAME_MESSAGE)
    result = users.update_one(
        # Matching the old hash: a reset that lands in between wins.
        {"email": email, "password": user["password"]},
        {
            "$set": {"password": get_password_hash(new_password), "must_change_password": False},
            "$unset": {"temp_password_expires_at": ""},
            "$inc": {"password_version": 1},
        },
    )
    if not result.matched_count:
        raise PasswordError("password_reset", "Your password was reset. Sign in again.")
    logger.info("User set their own password: %s", email)


def reset_to_temporary(email: str) -> str:
    """Give an existing account a new temporary password. Nothing else changes."""
    password = new_temporary_password()
    get_database()["Users"].update_one(
        {"email": email},
        {
            "$set": {**temporary_fields(password), "reset_token_used": True},
            "$inc": {"password_version": 1},
        },
    )
    logger.info("Password reset by the team: %s", email)
    return password


def require_new_passwords() -> int:
    """Ask every account from before this feature for a new password at next use.

    Their current password lets them in to set one, so it does not expire.
    """
    result = get_database()["Users"].update_many(
        {"must_change_password": {"$exists": False}}, {"$set": {"must_change_password": True}}
    )
    return int(result.modified_count)
