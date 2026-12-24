"""WS1 hands-on smoke test (FN-1 contracts, FN-2 config, FN-3 target client).

Run from the repo root:  make evals-smoke
FN-3 part talks to a real HTTP server on 127.0.0.1 (no external network).
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import shutil
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import yaml
from loguru import logger

from apps.evals.common.config import (
    CONFIG_DIR,
    AllowEntry,
    AllowList,
    load_config,
    run_versions,
)
from apps.evals.common.target_client import (
    TargetApiError,
    TargetAuthError,
    TargetClient,
    TargetRefusedError,
)
from apps.evals.contracts import Scenario, Target

FIX = Path("apps/evals/fixtures")
TOKEN = "tok-SMOKE-SECRET-987"
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, bool(ok), detail))


# ---------- FN-1 contracts ----------
def fn1() -> None:
    docs = list(
        yaml.safe_load_all(
            (FIX / "contracts/scenario.yaml").read_text(encoding="utf-8")
        )
    )
    s = Scenario.model_validate(docs[0])
    check(
        "FN-1 sample scenario validates",
        True,
        s.scenario_id if hasattr(s, "scenario_id") else "",
    )
    bad = dict(docs[0], surprise=1)
    try:
        Scenario.model_validate(bad)
        check("FN-1 unknown field rejected", False)
    except Exception:  # noqa: BLE001
        check("FN-1 unknown field rejected", True)


# ---------- FN-2 config ----------
def fn2() -> None:
    cfg = load_config()
    check("FN-2 committed config loads", True, f"version {cfg.version[:12]}...")
    check("FN-2 allow-list starts empty", cfg.allowlist.entries == [])
    tmp = Path(tempfile.mkdtemp())
    try:
        shutil.copytree(CONFIG_DIR, tmp / "c")
        p = tmp / "c/limits.yaml"
        p.write_text(p.read_text(encoding="utf-8") + "# a comment\n", encoding="utf-8")
        check(
            "FN-2 comment edit changes config version",
            load_config(tmp / "c").version != cfg.version,
        )
        p.write_text(p.read_text(encoding="utf-8") + "oops: 1\n", encoding="utf-8")
        try:
            load_config(tmp / "c")
            check("FN-2 unknown key rejected", False)
        except ValueError as e:
            check("FN-2 unknown key rejected (names file)", "limits.yaml" in str(e))
    finally:
        shutil.rmtree(tmp)
    try:
        v = run_versions(cfg)
        check(
            "FN-2 run_versions has code + config",
            set(v) == {"code", "config"},
            v["code"][:12],
        )
    except RuntimeError as e:
        check("FN-2 run_versions has code + config", False, str(e))


# ---------- FN-3 target client against a real local server ----------
HITS: list[tuple[str, str, str]] = []  # (method, path, auth header)
EVIL_HITS: list[str] = []
FLAKY = {"n": 0}


CALL_OK = "00000000-0000-0000-0000-000000000001"
CALL_MISSING = "00000000-0000-0000-0000-000000000000"
CALL_FLAKY = "00000000-0000-0000-0000-000000000002"
CALL_SLOW = "00000000-0000-0000-0000-000000000003"
CALL_REDIR = "00000000-0000-0000-0000-000000000004"
CALL_EXPIRED = "00000000-0000-0000-0000-000000000005"


class Api(BaseHTTPRequestHandler):
    def log_message(self, *a):  # keep stdout clean
        pass

    def _send(self, status, body=b"", ctype="application/json", headers=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        HITS.append(("GET", self.path, self.headers.get("Authorization", "")))
        p = self.path
        if p == "/api/v1/agents/agent_456":
            return self._send(200, (FIX / "target_api/agent.json").read_bytes())
        if p == f"/api/v1/calls/{CALL_OK}":
            return self._send(200, (FIX / "target_api/call.json").read_bytes())
        if p == f"/api/v1/calls/{CALL_OK}/transcript":
            return self._send(
                200,
                (FIX / "target_api/transcript.txt").read_bytes(),
                "text/plain; charset=utf-8",
            )
        if p == f"/api/v1/calls/{CALL_OK}/metrics":
            return self._send(200, (FIX / "target_api/metrics.json").read_bytes())
        if p == f"/api/v1/calls/{CALL_OK}/recording":
            return self._send(200, b"RIFF....WAVEfake", "audio/wav")
        if p == f"/api/v1/calls/{CALL_FLAKY}/metrics":
            FLAKY["n"] += 1
            return (
                self._send(503) if FLAKY["n"] == 1 else self._send(200, b'{"ok": true}')
            )
        if p == f"/api/v1/calls/{CALL_SLOW}/metrics":
            time.sleep(2)
            return self._send(200, b"{}")
        if p == f"/api/v1/calls/{CALL_REDIR}/metrics":
            return self._send(
                302, headers={"Location": f"http://127.0.0.1:{EVIL_PORT}/steal"}
            )
        if p == f"/api/v1/calls/{CALL_EXPIRED}/metrics":
            return self._send(
                401, json.dumps({"detail": f"bad token {TOKEN}"}).encode()
            )
        return self._send(404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        HITS.append(("POST", self.path, self.headers.get("Authorization", "")))
        if self.path == "/api/v1/calls/web" and body.get("agent_id") == "agent_456":
            return self._send(
                201,
                json.dumps({"call_id": CALL_OK, "status": "initiated"}).encode(),
            )
        return self._send(500)


class Evil(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        EVIL_HITS.append(self.headers.get("Authorization", ""))
        self.send_response(200)
        self.end_headers()


class FakeBackend:
    """Stands in for the eval instance's VoicEra API (provider auth)."""

    def __init__(self):
        self.calls = []

    async def get_provider_auth_internal(self, provider, org_id):
        self.calls.append((provider, org_id))
        return {"token": TOKEN}


class FakeStore:
    def __init__(self):
        self.entries: list[dict] = []

    def log_external_call(self, **entry) -> None:
        self.entries.append(entry)


def serve(handler):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


async def open_refuses_telephony(target, cfg, store) -> bool:
    agent = {
        "agent_id": target.agent_id,
        "org_id": target.org_id,
        "agent_category": "telephony",
    }
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=agent))
    try:
        async with await TargetClient.open(
            target, cfg, store=store, backend=FakeBackend(), transport=transport
        ):
            return False
    except TargetRefusedError:
        return True


async def fn3() -> None:
    global EVIL_PORT
    api, evil = serve(Api), serve(Evil)
    port, EVIL_PORT = api.server_address[1], evil.server_address[1]
    logs: list[str] = []
    sink = logger.add(lambda m: logs.append(str(m)), level="DEBUG")
    import os

    os.environ["EVAL_ORG_ID"] = "eval_org"
    base = load_config()
    limits = base.limits.model_copy(
        update={
            "target_api": base.limits.target_api.model_copy(
                update={"timeout_s": 1, "retry_delays_s": [0.1, 0.2]}
            )
        }
    )
    host = f"127.0.0.1:{port}"
    cfg = dataclasses.replace(
        base,
        limits=limits,
        allowlist=AllowList(
            entries=[
                AllowEntry(
                    runtime_host=host,
                    api_host=host,
                    agent_id="agent_456",
                    production=False,
                )
            ]
        ),
    )
    target = Target(
        target_id="local-stub",
        label="Local stub",
        runtime_ws_base=f"ws://{host}",
        api_base_url=f"http://{host}/",
        org_id="org_123",
        agent_id="agent_456",
        token_ref="voicera_target.local-stub",
    )

    # unlisted target: refused before any token read
    store = FakeStore()
    backend = FakeBackend()
    try:
        await TargetClient.open(
            target,
            dataclasses.replace(cfg, allowlist=AllowList(entries=[])),
            store=store,
            backend=backend,
        )
        check("FN-3 unlisted target refused", False)
    except TargetRefusedError:
        check("FN-3 unlisted target refused before token read", backend.calls == [])

    # look-alike target (same host, other agent) refused
    other = target.model_copy(update={"agent_id": "agent_999"})
    try:
        await TargetClient.open(other, cfg, store=store, backend=FakeBackend())
        check("FN-3 other agent on same host refused", False)
    except TargetRefusedError:
        check("FN-3 other agent on same host refused", True)

    backend = FakeBackend()
    async with await TargetClient.open(target, cfg, store=store, backend=backend) as c:
        check(
            "FN-3 token read from eval org provider auth",
            backend.calls == [("voicera_target.local-stub", "eval_org")],
        )
        check(
            "FN-3 open() fetched agent + websocket check",
            c.agent["agent_category"] == "websocket",
        )
        call_id = await c.register_web_call()
        check("FN-3 register_web_call returns call_id", call_id == CALL_OK)
        check("FN-3 get_call", (await c.get_call(call_id))["call_id"] is not None)
        t = await c.get_transcript(call_id)
        check(
            "FN-3 get_transcript (Marathi text intact)",
            bool(t) and any("\u0900" <= ch <= "\u097f" for ch in t),
        )
        check("FN-3 get_metrics", isinstance(await c.get_metrics(call_id), dict))
        check(
            "FN-3 get_recording bytes",
            (await c.get_recording(call_id)).startswith(b"RIFF"),
        )
        check(
            "FN-3 missing transcript -> None",
            await c.get_transcript(CALL_MISSING) is None,
        )
        check(
            "FN-3 503 then 200 retried",
            (await c.get_metrics(CALL_FLAKY)) == {"ok": True} and FLAKY["n"] == 2,
        )
        t0 = time.monotonic()
        try:
            await c.get_metrics(CALL_SLOW)
            check("FN-3 timeout from limits.yaml", False)
        except TargetApiError as e:
            check(
                "FN-3 timeout from limits.yaml (1 s, 3 attempts)",
                "ReadTimeout" in str(e),
                f"{time.monotonic() - t0:.1f}s",
            )
        try:
            await c.get_metrics(CALL_REDIR)
            check("FN-3 redirect not followed", False)
        except TargetApiError:
            check(
                "FN-3 redirect not followed (token not sent elsewhere)", EVIL_HITS == []
            )
        err = None
        try:
            await c.get_metrics(CALL_EXPIRED)
            check("FN-3 401 -> clear auth error", False)
        except TargetAuthError as e:
            check("FN-3 401 -> clear auth error", "save a new one" in str(e))
            err = e
        check(
            "FN-3 open() refuses telephony agent",
            await open_refuses_telephony(target, cfg, store),
        )
        check(
            "FN-3 every request carried the bearer token",
            all(a == f"Bearer {TOKEN}" for _, _, a in HITS),
        )
        leaked = [
            x for x in [*logs, repr(c), *([str(err)] if err else [])] if TOKEN in x
        ]
        check(
            "FN-3 token absent from logs, repr, errors",
            not leaked,
            f"{len(logs)} log lines checked",
        )
        s = str(store.entries)
        ok = bool(store.entries) and all(
            e["service"] == "target_api" for e in store.entries
        )
        ok = ok and TOKEN not in s and "RIFF" not in s and (not t or t not in s)
        check("FN-8 call log (no token/body)", ok, f"{len(store.entries)} entries")
    logger.remove(sink)
    api.shutdown()
    evil.shutdown()


def main() -> None:
    fn1()
    fn2()
    asyncio.run(fn3())
    width = max(len(n) for n, _, _ in results)
    for name, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'}  {name.ljust(width)}  {detail}")
    failed = sum(not ok for _, ok, _ in results)
    print(f"\n{len(results) - failed}/{len(results)} passed")
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
