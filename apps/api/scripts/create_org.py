#!/usr/bin/env python3
"""Create an organisation with its first admin, or reset a user's password.

For instances with self-signup turned off. Run it on the server; it asks for
what it needs and prints the login details once::

    docker exec -it voicera_launchpad_api python scripts/create_org.py
    docker exec -it voicera_launchpad_api python scripts/create_org.py --reset-password

The password is temporary: the user must choose their own when they sign in, and
it stops working after 7 days. Only its hash is stored, so it cannot be shown again.
A reset signs the user out everywhere and changes nothing else in the account.

Run once after introducing temporary passwords, for the accounts made before::

    docker exec -it voicera_launchpad_api python scripts/create_org.py --require-new-passwords
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_API_ROOT = Path(__file__).resolve().parents[1]
if str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

from pydantic import ValidationError  # noqa: E402

from app.config import settings  # noqa: E402
from app.database import get_database  # noqa: E402
from app.models.schemas import UserCreate  # noqa: E402
from app.services import login_guard, password_service  # noqa: E402
from app.services.user_service import sign_up_user  # noqa: E402


class ScriptError(Exception):
    """A problem to show the operator; nothing was changed."""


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
    password = password_service.new_temporary_password()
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
    db["Users"].update_one(
        {"email": user.email},
        {"$set": {**password_service.temporary_fields(password), "last_logged_in_at": None}},
    )
    if call_limit is not None:
        db["Organizations"].update_one(
            {"org_id": org_id}, {"$set": {"concurrent_call_limit": call_limit}}
        )
    return {"org_id": org_id, "email": user.email, "password": password}


def reset_password(email: str) -> dict[str, str]:
    """Give an existing user a new temporary password."""
    user = get_database()["Users"].find_one({"email": _exact(email.strip())})
    if not user:
        raise ScriptError(f"No account for {email.strip()!r}.")
    password = password_service.reset_to_temporary(user["email"])
    login_guard.clear(user["email"])
    return {"email": user["email"], "password": password}


def _show(details: dict[str, str]) -> None:
    print("\nDone. Copy these now; the password can't be shown again.\n")
    if "org_id" in details:
        print(f"  Organisation id:    {details['org_id']}  (for your records)")
    print(f"  Login page:         {settings.FRONTEND_URL}")
    print(f"  Email:              {details['email']}")
    until = datetime.now(timezone.utc) + timedelta(days=password_service.TEMP_PASSWORD_DAYS)
    print(f"  Temporary password: {details['password']}")
    print(f"\nThey choose their own password when they sign in. This one works until {until:%d %b %Y}.\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--reset-password", action="store_true", help="give an existing user a new temporary password"
    )
    parser.add_argument(
        "--require-new-passwords",
        action="store_true",
        help="ask accounts made before temporary passwords existed for a new one",
    )
    args = parser.parse_args()
    try:
        if args.require_new_passwords:
            print("Every older account will have to choose a new password at its next use.")
            if input("Continue? [y/N] ").strip().lower() != "y":
                raise ScriptError("Cancelled.")
            print(f"Done. Accounts affected: {password_service.require_new_passwords()}")
            return 0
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
