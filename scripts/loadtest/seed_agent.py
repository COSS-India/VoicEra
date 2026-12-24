#!/usr/bin/env python3
"""Create a test org, dummy provider keys and one agent in the load-test stack.

Prints the org and agent ids for bench_e2e_calls.py. Safe to run again: it
logs in if the user exists and reuses an agent with the same name.

    python3 scripts/loadtest/seed_agent.py --api http://127.0.0.1:18000/api/v1
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
import urllib.error
import urllib.request

AGENT_NAME = "Load test (Bodhan + Gemma)"


def call(method: str, url: str, body: dict | None = None, token: str | None = None):
    req = urllib.request.Request(url, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(errors="replace")


def agent_config(lang: str, voice: str) -> dict:
    return {
        "schema_version": 1,
        "prompts": {
            "system_prompt": (
                "You are a helpful support assistant on a phone call. "
                "Answer in one or two short sentences."
            ),
            "greeting_message": "Hello! How can I help you today?",
        },
        "language": {"primary": lang, "secondary": []},
        "models": {
            lang: {
                "stt_config": {
                    "provider": "bodhan",
                    "model": "indic-transcribe-realtime",
                    "language": lang,
                },
                "tts_config": {
                    "provider": "bodhan",
                    "model": "IndicSpeak-v2",
                    "language": lang,
                    "voice": voice,
                },
                "llm_config": {"provider": "gemma4", "model": "gemma-4-26b-a4b"},
            }
        },
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--api", default="http://127.0.0.1:18000/api/v1")
    ap.add_argument("--email", default="loadtest@example.com")
    ap.add_argument("--password", default=None, help="default: a new random one")
    ap.add_argument("--language", default="en")
    ap.add_argument("--voice", default="s_014199", help="a Bodhan voice for --language")
    a = ap.parse_args()
    api = a.api.rstrip("/")
    password = a.password or secrets.token_urlsafe(16)

    # The API takes a while to start after `up -d`.
    for _ in range(60):
        try:
            urllib.request.urlopen(
                api.rsplit("/api/", 1)[0] + "/docs", timeout=3
            ).close()
            break
        except (urllib.error.URLError, OSError):
            time.sleep(2)
    else:
        sys.exit(f"API not reachable at {api} after 2 minutes")

    status, out = call(
        "POST",
        f"{api}/users/signup",
        {"email": a.email, "password": password, "organisation_name": "Load test"},
    )
    if status not in (200, 201):
        if a.password is None:
            sys.exit(
                f"signup failed ({status}): {out}\nUser exists? Re-run with its --password."
            )
        status, out = call(
            "POST", f"{api}/users/login", {"email": a.email, "password": password}
        )
        if status != 200:
            sys.exit(f"login failed ({status}): {out}")
    token = out.get("access_token") or out.get("token")
    if not token:
        sys.exit(f"no token in response: {out}")

    # The mock ignores keys, but the runtime refuses to build Bodhan without them.
    status, out = call(
        "POST",
        f"{api}/auth",
        {
            "provider": "bodhan",
            "auth": {"stt_api_key": "loadtest", "tts_api_key": "loadtest"},
        },
        token,
    )
    if status not in (200, 201):
        sys.exit(f"storing Bodhan keys failed ({status}): {out}")

    status, agents = call("GET", f"{api}/agents", token=token)
    agent = (
        next((x for x in agents or [] if x.get("name") == AGENT_NAME), None)
        if status == 200
        else None
    )
    if agent is None:
        status, agent = call(
            "POST",
            f"{api}/agents",
            {
                "name": AGENT_NAME,
                "agent_category": "websocket",
                "config": agent_config(a.language, a.voice),
            },
            token,
        )
        if status not in (200, 201):
            sys.exit(f"creating the agent failed ({status}): {agent}")

    print(json.dumps({"org_id": agent["org_id"], "agent_id": agent["agent_id"]}))
    if a.password is None:
        print(f"login: {a.email} / {password}", file=sys.stderr)


if __name__ == "__main__":
    main()
