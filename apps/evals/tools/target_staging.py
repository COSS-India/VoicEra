"""Hands-on: TargetClient against STAGING, with the local stack as the eval instance.

The local stack (`make application-up`) holds the staging token as provider auth
`voicera_target`, the way the real eval instance will. Staging is only the target.

Run from the voicERA repo root:
    make evals-target-staging CALL_ID=... [AGENT_ID=...]

CALL_ID   a past staging call; its transcript, metrics and recording are read.
AGENT_ID  optional: the agent to test. Default: the agent of CALL_ID, or the newest websocket agent if that agent is gone.
Registers one web call on staging (FN-3 scope); it stays in_progress there.
Never prints a token.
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

LOCAL = os.environ.get("LOCAL_API_URL", "http://localhost:8000")
STAGING = os.environ.get("STAGING_URL", "https://staging.voicera.world").rstrip("/")
STAGING_HOST = urlsplit(STAGING).netloc


def env_value(key: str) -> str:
    for line in Path(".env").read_text().splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1].strip().strip("\"'")
    return ""


async def login(base: str, who: str) -> tuple[str, str]:
    email = input(f"{who} email: ")
    password = getpass.getpass(f"{who} password: ")
    async with httpx.AsyncClient(base_url=base + "/api/v1", timeout=20) as api:
        r = await api.post("/users/login", json={"email": email, "password": password})
    r.raise_for_status()
    return r.json()["access_token"], r.json()["org_id"]


async def store_staging_token(
    call_id: str, agent_id: str | None
) -> tuple[str, str, str, str]:
    """Staging login gives the target token; local login stores it as voicera_target."""
    s_token, s_org = await login(STAGING, "STAGING")
    if not agent_id:
        sh = {"Authorization": f"Bearer {s_token}"}
        async with httpx.AsyncClient(base_url=STAGING + "/api/v1", timeout=20) as api:
            r = await api.get(f"/calls/{call_id}", headers=sh)
            r.raise_for_status()
            agent_id = r.json()["agent_id"]
            print("0. agent of call", call_id, "->", agent_id)
            a = await api.get(f"/agents/{agent_id}", headers=sh)
            if a.status_code == 404:
                r = await api.get("/agents", headers=sh)
                r.raise_for_status()
                ws = next(
                    (x for x in r.json() if x.get("agent_category") == "websocket"),
                    None,
                )
                if ws is None:
                    sys.exit(
                        "No websocket agent in this staging org; create one or pass AGENT_ID="
                    )
                old_id, agent_id = agent_id, ws["agent_id"]
                print(
                    f"0b. agent {old_id} not found on staging; "
                    f"using newest websocket agent {agent_id} ({ws.get('name', '')})"
                )
            elif a.status_code != 200:
                a.raise_for_status()
    l_token, l_org = await login(LOCAL, "LOCAL (eval instance)")
    h = {"Authorization": f"Bearer {l_token}"}
    async with httpx.AsyncClient(base_url=LOCAL + "/api/v1") as api:
        check = await api.get("/auth/voicera_target", headers=h)
        print("1a. existing voicera_target ->", check.status_code)
        if check.status_code == 200:
            sys.exit(
                "voicera_target is already saved in this org; these tools would overwrite it. "
                "Remove it in the dashboard or use another org."
            )
        if check.status_code != 404:
            check.raise_for_status()
        r = await api.post(
            "/auth",
            json={"provider": "voicera_target", "auth": {"token": s_token}},
            headers=h,
        )
    print("1. staging token stored in LOCAL provider auth ->", r.status_code)
    r.raise_for_status()
    return s_org, l_org, agent_id, l_token


async def read_call(client, call_id: str) -> None:
    print("6. call", call_id, "status", (await client.get_call(call_id)).get("status"))
    transcript = await client.get_transcript(call_id)
    metrics = await client.get_metrics(call_id)
    recording = await client.get_recording(call_id)
    print(
        "   transcript",
        None if transcript is None else f"{len(transcript)} chars",
        "| metrics",
        None if metrics is None else sorted(metrics)[:6],
        "| recording",
        None if recording is None else f"{len(recording)} bytes",
    )


async def exercise(client, call_id: str) -> None:
    await client.require_call(call_id)
    print("3b. call found ->", call_id)
    agent = await client.get_agent()
    client.check_agent(agent)
    print("4. staging agent ->", agent["agent_id"], agent["agent_category"])
    new_id = await client.register_web_call()
    print(
        "5. web call registered ->",
        new_id,
        (await client.get_call(new_id))["status"],
    )
    await read_call(client, call_id)
    print(
        "7. missing call ->",
        await client.get_transcript("00000000-0000-0000-0000-000000000000"),
    )


async def main(call_id: str, agent_id: str | None) -> None:
    from apps.evals.common.config import AllowEntry, AllowList, load_config
    from apps.evals.common.storage import EXTCALLS, open_store
    from apps.evals.common.target_client import TargetClient, TargetRefusedError
    from apps.evals.contracts import Target

    s_org, l_org, agent_id, l_token = await store_staging_token(call_id, agent_id)
    try:
        os.environ["API_BASE_URL"] = LOCAL + "/api/v1"  # eval instance = local stack
        os.environ["INTERNAL_API_KEY"] = env_value("INTERNAL_API_KEY")
        os.environ["EVAL_ORG_ID"] = l_org
        for s in ("HOST", "PORT", "USER", "PASSWORD", "DATABASE"):
            os.environ.setdefault(f"MONGODB_{s}", env_value(f"MONGODB_{s}"))
        for s in ("AUTH_SOURCE", "AUTH_MECHANISM"):
            os.environ.setdefault(f"MONGODB_{s}", env_value(f"MONGODB_{s}"))
        started = datetime.now(timezone.utc)
        store = open_store()

        target = Target(
            target_id="staging",
            label="Staging",
            runtime_ws_base=f"wss://{STAGING_HOST}",
            api_base_url=STAGING,
            org_id=s_org,
            agent_id=agent_id,
            token_ref="voicera_target",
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
                        runtime_host=STAGING_HOST,
                        api_host=STAGING_HOST,
                        agent_id=agent_id,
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
        async with httpx.AsyncClient(base_url=LOCAL + "/api/v1") as api:
            r = await api.delete(
                "/auth/voicera_target",
                headers={"Authorization": f"Bearer {l_token}"},
            )
        print("8. voicera_target removed ->", r.status_code)


if __name__ == "__main__":
    if not 2 <= len(sys.argv) <= 3:
        sys.exit(__doc__)
    from apps.evals.common.target_client import (
        TargetApiError,
        TargetAuthError,
        TargetRefusedError,
    )

    try:
        asyncio.run(main(sys.argv[1], sys.argv[2] if len(sys.argv) == 3 else None))
    except (
        TargetRefusedError,
        TargetAuthError,
        TargetApiError,
        ValueError,
        httpx.HTTPStatusError,
    ) as exc:
        sys.exit(f"stopped: {type(exc).__name__}: {exc}")
