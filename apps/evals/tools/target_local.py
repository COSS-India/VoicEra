"""Hands-on: TargetClient against the local VoicEra stack (`make application-up`).

Run from the voicERA repo root:
    make evals-target-local [CALL_ID=...] [AGENT_ID=...]

It asks for your dashboard login and never prints a token. No IDs are needed:
the newest websocket agent and its latest completed call are used. Pass CALL_ID
or AGENT_ID only to choose another.
"""

import asyncio
import dataclasses
import getpass
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from apps.evals.tools._pick import (
    NoWebsocketAgent,
    TokenAlreadyStored,
    resolve_agent_and_call,
    store_target_token,
)

API = os.environ.get("LOCAL_API_URL", "http://localhost:8000")
TARGET_ID = "local-stack"


def env_value(key: str) -> str:
    for line in Path(".env").read_text().splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1].strip().strip("\"'")
    return ""


async def login_and_store_token(
    call_id: str | None, agent_id: str | None
) -> tuple[str, str, str | None, str]:
    """Step 1: log in, save the token as provider auth `voicera_target.local-stack`."""
    email = input("Dashboard email: ")
    password = getpass.getpass("Password: ")
    async with httpx.AsyncClient(base_url=API + "/api/v1", timeout=20) as api:
        r = await api.post("/users/login", json={"email": email, "password": password})
        r.raise_for_status()
        token, org = r.json()["access_token"], r.json()["org_id"]
        api.headers["Authorization"] = f"Bearer {token}"
        agent_id, call_id = await resolve_agent_and_call(api, org, call_id, agent_id)
        print("1b. agent ->", agent_id, "| call ->", call_id or "none (new web call)")
        await store_target_token(api, token, TARGET_ID)
    return org, agent_id, call_id, token


async def exercise(client, call_id: str | None) -> None:
    if call_id is not None:
        await client.require_call(call_id)
        print("3b. call found ->", call_id)
    agent = await client.get_agent()
    client.check_agent(agent)
    print("4. agent ->", agent["agent_id"], agent["agent_category"])
    new_id = await client.register_web_call()
    print(
        "5. web call registered ->",
        new_id,
        (await client.get_call(new_id))["status"],
    )
    cid = call_id or new_id
    transcript = await client.get_transcript(cid)
    metrics = await client.get_metrics(cid)
    recording = await client.get_recording(cid)
    print(
        f"6. call {cid}: transcript",
        None if transcript is None else f"{len(transcript)} chars",
        "| metrics",
        None if metrics is None else sorted(metrics)[:6],
        "| recording",
        None if recording is None else f"{len(recording)} bytes",
    )
    print(
        "7. missing call ->",
        await client.get_transcript("00000000-0000-0000-0000-000000000000"),
    )


async def main(call_id: str | None, agent_id: str | None) -> None:
    from apps.evals.common.config import AllowEntry, AllowList, load_config
    from apps.evals.common.storage import EXTCALLS, open_store
    from apps.evals.common.target_client import (
        TargetClient,
        TargetRefusedError,
        token_ref_for,
    )
    from apps.evals.contracts import Target

    token_ref = token_ref_for(TARGET_ID)
    org, agent_id, call_id, token = await login_and_store_token(call_id, agent_id)
    try:
        # The real provider-auth lookup: bot token via INTERNAL_API_KEY, then GET /auth/<token_ref>.
        os.environ["API_BASE_URL"] = API + "/api/v1"
        os.environ["INTERNAL_API_KEY"] = env_value("INTERNAL_API_KEY")
        os.environ["EVAL_ORG_ID"] = org
        for s in ("HOST", "PORT", "USER", "PASSWORD", "DATABASE"):
            os.environ.setdefault(f"MONGODB_{s}", env_value(f"MONGODB_{s}"))
        for s in ("AUTH_SOURCE", "AUTH_MECHANISM"):
            os.environ.setdefault(f"MONGODB_{s}", env_value(f"MONGODB_{s}"))
        started = datetime.now(timezone.utc)
        store = open_store()

        target = Target(
            target_id=TARGET_ID,
            label="Local stack",
            runtime_ws_base="ws://localhost:7860",
            api_base_url=API,
            org_id=org,
            agent_id=agent_id,
            token_ref=token_ref,
        )
        cfg = load_config()
        try:
            await TargetClient.open(target, cfg, store=store)
        except TargetRefusedError as exc:
            print("2. not on allow-list ->", type(exc).__name__, exc)

        cfg = dataclasses.replace(
            cfg,
            allowlist=AllowList(
                entries=[
                    AllowEntry(
                        runtime_host="localhost:7860",
                        api_host=urlsplit(API).netloc,
                        agent_id=target.agent_id,
                        production=False,
                    )
                ]
            ),
        )
        async with await TargetClient.open(target, cfg, store=store) as client:
            print("3. opened ->", client)
            await exercise(client, call_id)
        count = store.db[EXTCALLS].count_documents({"started_at": {"$gte": started}})
        print(f"call log: {count} entries")
    finally:
        async with httpx.AsyncClient(base_url=API + "/api/v1") as api:
            r = await api.delete(
                f"/auth/{token_ref}",
                headers={"Authorization": f"Bearer {token}"},
            )
        print(f"8. {token_ref} removed ->", r.status_code)


if __name__ == "__main__":
    from apps.evals.common.target_client import (
        TargetApiError,
        TargetAuthError,
        TargetRefusedError,
    )

    try:
        asyncio.run(
            main(
                sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else None,
                sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] else None,
            )
        )
    except (
        NoWebsocketAgent,
        TokenAlreadyStored,
        TargetRefusedError,
        TargetAuthError,
        TargetApiError,
        ValueError,
        httpx.HTTPStatusError,
    ) as exc:
        sys.exit(f"stopped: {type(exc).__name__}: {exc}")
