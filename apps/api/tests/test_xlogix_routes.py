"""xlogix tenant, number and extension routes."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.config import settings
from app.routers import xlogix
from app.services import agent_telephony_service, xlogix_service
from app.services.phone_number_service import PhoneNumberError, PhoneNumberNotFoundError
from apps.telephony.providers.xlogix import XlogixApiError

KEY = {"X-API-Key": "internal"}
NUMBER = "+918012345678"
TENANT = {"org_id": "org1", "name": "City Clinic", "email": "admin@clinic.example"}


class FakeXlogix:
    """The distributor and the account client, on one set of data."""

    def __init__(self) -> None:
        self.accounts: dict[str, dict[str, Any]] = {}
        self.numbers: list[str] = []
        self.error: XlogixApiError | None = None

    def _check(self) -> None:
        if self.error:
            raise self.error

    async def list_accounts(self) -> list[dict[str, Any]]:
        self._check()
        return list(self.accounts.values())

    async def find_account(self, reference: str) -> dict[str, Any] | None:
        self._check()
        return self.accounts.get(reference)

    async def create_account(self, *, reference: str, **fields: Any) -> dict[str, Any]:
        self._check()
        self.accounts[reference] = {"account_id": "XA1", "reference": reference, **fields}
        return {**self.accounts[reference], "auth_token": "first"}

    async def update_account(self, account_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        assert account_id == "XA1"
        return {"account_id": account_id, **changes}

    async def delete_account(self, account_id: str) -> None:
        assert account_id == "XA1"
        self.accounts.clear()

    async def rotate_token(self, account_id: str) -> str:
        return "second"

    async def list_numbers(self, account_id: str) -> list[dict[str, Any]]:
        return [{"number": n} for n in self.numbers]

    async def add_number(self, account_id: str, number: str, name: str | None) -> dict[str, Any]:
        self.numbers.append(number)
        return {"number": number, "name": name, "answer_url": None}

    async def remove_number(self, account_id: str, number: str) -> None:
        self.numbers.remove(number)

    async def list_extensions(self) -> list[dict[str, Any]]:
        self._check()
        return [{"extension": "1001", "name": "Front desk"}]

    async def add_extension(self, extension: str, name: str, email: str | None) -> dict[str, Any]:
        self._check()
        return {"extension": extension, "name": name, "sip_password": "shown once"}

    async def rename_extension(self, extension: str, name: str) -> dict[str, Any]:
        return {"extension": extension, "name": name}

    async def delete_extension(self, extension: str) -> None:
        self._check()


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch):
    fake = FakeXlogix()
    state: dict[str, Any] = {
        "xlogix": fake,
        "auth": {},
        "inventory": {},
        "attach_error": None,
        "auth_error": None,
        "user": {"email": "a@b.example", "org_id": "org1", "role": "admin"},
    }

    def upsert(org_id: str, provider: str, auth: dict[str, Any]) -> None:
        if state["auth_error"]:
            raise state["auth_error"]
        state["auth"][(org_id, provider)] = auth

    async def attach(org_id: str, number: str, provider: str) -> None:
        if state["attach_error"]:
            raise state["attach_error"]
        state["inventory"][number] = (org_id, provider)

    async def remove(org_id: str, number: str) -> None:
        if state["inventory"].pop(number, None) is None:
            raise PhoneNumberNotFoundError()

    auth = xlogix_service.auth_service
    monkeypatch.setenv("XLOGIX_BASE_URL", "https://pbx.example.com/partner/v1")
    monkeypatch.setattr(settings, "INTERNAL_API_KEY", "internal")
    monkeypatch.setattr(settings, "XLOGIX_DISTRIBUTOR_ID", "XD1")
    monkeypatch.setattr(settings, "XLOGIX_DISTRIBUTOR_TOKEN", "dt")
    monkeypatch.setattr(xlogix_service, "XlogixDistributor", lambda *_: fake)
    monkeypatch.setattr(
        xlogix_service.org_service,
        "get_organisation",
        lambda org_id: {"org_id": org_id} if org_id == "org1" else None,
    )
    monkeypatch.setattr(auth, "upsert_provider_auth", upsert)
    monkeypatch.setattr(
        auth, "get_provider_auth", lambda org, provider, **_: state["auth"].get((org, provider))
    )
    monkeypatch.setattr(
        auth, "delete_provider_auth", lambda org, provider: state["auth"].pop((org, provider), None)
    )
    monkeypatch.setattr(xlogix_service.phone_number_service, "attach", attach)
    monkeypatch.setattr(xlogix_service.phone_number_service, "remove", remove)
    monkeypatch.setattr(agent_telephony_service, "load_telephony_client", lambda *_: fake)

    app = FastAPI()
    app.include_router(xlogix.router)
    app.dependency_overrides[get_current_user] = lambda: state["user"]
    state["client"] = TestClient(app, raise_server_exceptions=False)
    return state


def test_tenant_lifecycle(env) -> None:
    client = env["client"]
    created = client.post("/xlogix/tenants", headers=KEY, json=TENANT)
    assert created.status_code == 201
    assert "auth_token" not in created.json()
    assert env["auth"][("org1", "xlogix")] == {"auth_id": "XA1", "auth_token": "first"}
    assert client.post("/xlogix/tenants", headers=KEY, json=TENANT).status_code == 409
    assert len(client.get("/xlogix/tenants", headers=KEY).json()) == 1

    changed = client.patch("/xlogix/tenants/org1", headers=KEY, json={"active": False})
    assert changed.json() == {"account_id": "XA1", "active": False}
    rotated = client.post("/xlogix/tenants/org1/token", headers=KEY)
    assert rotated.status_code == 200 and "second" not in rotated.text
    assert env["auth"][("org1", "xlogix")]["auth_token"] == "second"

    assert client.delete("/xlogix/tenants/org1", headers=KEY).status_code == 204
    assert env["auth"] == {} and env["xlogix"].accounts == {}
    assert client.get("/xlogix/tenants/org1", headers=KEY).status_code == 404


def test_unsaved_credentials_undo_the_tenant(env) -> None:
    env["auth_error"] = RuntimeError("no encryption key")
    assert env["client"].post("/xlogix/tenants", headers=KEY, json=TENANT).status_code == 500
    assert env["xlogix"].accounts == {}


def test_numbers_follow_the_inventory(env) -> None:
    client, fake = env["client"], env["xlogix"]
    client.post("/xlogix/tenants", headers=KEY, json=TENANT)
    path = "/xlogix/tenants/org1/numbers"
    assert client.post(path, headers=KEY, json={"number": "80123"}).status_code == 422
    assert client.post(path, headers=KEY, json={"number": NUMBER}).status_code == 201
    assert env["inventory"] == {NUMBER: ("org1", "xlogix")}
    assert client.get(path, headers=KEY).json() == [{"number": NUMBER}]
    assert client.delete("/xlogix/tenants/org1", headers=KEY).status_code == 409

    assert client.delete(f"{path}/{NUMBER}", headers=KEY).status_code == 204
    assert env["inventory"] == {} and fake.numbers == []

    env["attach_error"] = PhoneNumberError("taken", status_code=409)
    assert client.post(path, headers=KEY, json={"number": NUMBER}).status_code == 409
    assert fake.numbers == []


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/xlogix/tenants"),
        ("POST", "/xlogix/tenants"),
        ("GET", "/xlogix/tenants/org1"),
        ("PATCH", "/xlogix/tenants/org1"),
        ("DELETE", "/xlogix/tenants/org1"),
        ("POST", "/xlogix/tenants/org1/token"),
        ("GET", "/xlogix/tenants/org1/numbers"),
        ("POST", "/xlogix/tenants/org1/numbers"),
        ("DELETE", f"/xlogix/tenants/org1/numbers/{NUMBER}"),
    ],
)
def test_tenants_need_the_internal_key(env, method: str, path: str) -> None:
    # The signed-in organisation admin of the fixture is not enough.
    assert env["client"].request(method, path).status_code == 401
    assert env["client"].request(method, path, headers={"X-API-Key": "x"}).status_code == 401


def test_off_until_configured(env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "XLOGIX_DISTRIBUTOR_TOKEN", "")
    assert env["client"].get("/xlogix/tenants", headers=KEY).status_code == 503


def test_unknown_organisation(env) -> None:
    body = {**TENANT, "org_id": "org9"}
    assert env["client"].post("/xlogix/tenants", headers=KEY, json=body).status_code == 404
    assert env["xlogix"].accounts == {}


@pytest.mark.parametrize(("theirs", "ours"), [(409, 409), (401, 502), (500, 502), (None, 502)])
def test_xlogix_errors(env, theirs: int | None, ours: int) -> None:
    env["xlogix"].error = XlogixApiError("xlogix: no", status_code=theirs)
    answer = env["client"].get("/xlogix/extensions")
    assert (answer.status_code, answer.json()["detail"]) == (ours, "xlogix: no")


def test_extensions_are_for_organisation_admins(env) -> None:
    client = env["client"]
    assert client.get("/xlogix/extensions").json()[0]["extension"] == "1001"
    body = {"extension": "1002", "name": "Billing"}
    created = client.post("/xlogix/extensions", json=body)
    assert created.status_code == 201 and created.json()["sip_password"] == "shown once"
    assert client.patch("/xlogix/extensions/1002", json={"name": "Desk"}).json()["name"] == "Desk"
    assert client.delete("/xlogix/extensions/1002").status_code == 204

    env["user"] = {**env["user"], "role": "member"}
    assert client.get("/xlogix/extensions").status_code == 403
    assert client.post("/xlogix/extensions", json=body).status_code == 403
