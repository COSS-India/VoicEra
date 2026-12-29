#!/usr/bin/env python3
"""Create an organisation with its first admin, or reset a user's password.

For instances with self-signup turned off. Run it on the server; it asks for
what it needs and prints the login details once::

    docker exec -it voicera_launchpad_api python scripts/create_org.py
    docker exec -it voicera_launchpad_api python scripts/create_org.py --reset-password

Only the password's hash is stored, so it cannot be shown again.
"""

from __future__ import annotations

import argparse
import re
import secrets
import sys
from pathlib import Path
from typing import Any

_API_ROOT = Path(__file__).resolve().parents[1]
if str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

from pydantic import ValidationError  # noqa: E402

from app.auth import get_password_hash  # noqa: E402
from app.config import settings  # noqa: E402
from app.database import get_database  # noqa: E402
from app.models.schemas import UserCreate  # noqa: E402
from app.services.user_service import sign_up_user  # noqa: E402

# No characters that are easy to misread when a password is typed from a message.
_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class ScriptError(Exception):
    """A problem to show the operator; nothing was changed."""


def new_password() -> str:
    """16 random characters in four groups, ~92 bits."""
    return "-".join("".join(secrets.choice(_ALPHABET) for _ in range(4)) for _ in range(4))


def _exact(value: str) -> dict[str, Any]:
    """Case-insensitive match on the whole value."""
    return {"$regex": f"^{re.escape(value)}$", "$options": "i"}


def create_org(org_name: str, email: str, name: str, call_limit: int | None) -> dict[str, str]:
    """Create the organisation and its first admin (super_admin)."""
    org_name, email = org_name.strip(), email.strip()
    if not org_name:
        raise ScriptError("Organisation name is required.")
    if call_limit is not None and call_limit < 1:
        raise ScriptError("The call limit must be 1 or more.")
    password = new_password()
    try:
        user = UserCreate(email=email, password=password, organisation_name=org_name, name=name)
    except ValidationError as exc:
        raise ScriptError(f"{email!r} is not a valid email address.") from exc

    db = get_database()
    if db["Organizations"].find_one({"name": _exact(org_name)}):
        raise ScriptError(f"An organisation called {org_name!r} already exists.")
    if db["Users"].find_one({"email": _exact(user.email)}):
        raise ScriptError(f"{user.email} already has an account. Use another email address.")

    result = sign_up_user(user)
    if result["status"] == "fail" and db["Organizations"].find_one({"name": org_name}):
        raise SystemExit(f"Stopped halfway: {result['message']}. Check {org_name!r} before retrying.")
    if result["status"] != "success":
        raise ScriptError(f"{result['message']}.")
    org_id = result["org_id"]
    # Sign-up counts as a login; clear it so the admin still gets the first-login tour.
    db["Users"].update_one({"email": user.email}, {"$set": {"last_logged_in_at": None}})
    if call_limit is not None:
        db["Organizations"].update_one(
            {"org_id": org_id}, {"$set": {"concurrent_call_limit": call_limit}}
        )
    return {"org_id": org_id, "email": user.email, "password": password}


def reset_password(email: str) -> dict[str, str]:
    """Give an existing user a new password."""
    users = get_database()["Users"]
    user = users.find_one({"email": _exact(email.strip())})
    if not user:
        raise ScriptError(f"No account for {email.strip()!r}.")
    password = new_password()
    users.update_one({"email": user["email"]}, {"$set": {"password": get_password_hash(password)}})
    return {"email": user["email"], "password": password}


def _show(details: dict[str, str]) -> None:
    print("\nDone. Copy these now; the password can't be shown again.\n")
    if "org_id" in details:
        print(f"  Organisation id: {details['org_id']}  (for your records)")
    print(f"  Login page:      {settings.FRONTEND_URL}")
    print(f"  Email:           {details['email']}")
    print(f"  Password:        {details['password']}\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--reset-password", action="store_true", help="set a new password for an existing user"
    )
    args = parser.parse_args()
    try:
        if args.reset_password:
            email = input("User's email: ")
            if input(f"Set a new password for {email.strip()}? [y/N] ").strip().lower() != "y":
                raise ScriptError("Cancelled.")
            _show(reset_password(email))
            return 0

        org_name = input("Organisation name: ")
        email = input("First admin's email: ")
        name = input("First admin's name: ")
        default = settings.DEFAULT_ORG_CONCURRENCY_LIMIT
        raw = input(f"Calls at once [{default}]: ").strip()
        if raw and not raw.isdigit():
            raise ScriptError("The call limit must be a number.")
        print(f"\nCreate {org_name.strip()!r} with {email.strip()} as its admin?")
        if input("[y/N] ").strip().lower() != "y":
            raise ScriptError("Cancelled.")
        _show(create_org(org_name, email, name, int(raw) if raw else None))
        return 0
    except ScriptError as exc:
        print(f"\n{exc} Nothing was changed.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
