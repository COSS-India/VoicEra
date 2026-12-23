"""Public demo builder (/try): server-built agents, fixed-stack test calls, the
runtime's demo tools, usage caps and saving after sign-in."""

from __future__ import annotations

import io
import re
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app import rbac
from app.auth import create_access_token
from app.config import get_settings, settings
from app.services import auth_service, try_agent, try_stack
from app.services.demo import calls, sources

ANSWERS = {"template_id": "T-ANSWER", "sector_id": "S-AGRI", "language": "kn"}
KN = {"answers": ANSWERS}
EN = {"answers": {**ANSWERS, "language": "en"}}
FAKE_MODELS = {
    "stt_config": {"kind": "stt", "provider": "openai", "model": "gpt-4o-transcribe", "language": "kn"},
    "tts_config": {"kind": "tts", "provider": "openai", "model": "gpt-4o-mini-tts", "language": "kn", "voice": "alloy"},
    "llm_config": {"kind": "llm", "provider": "openai", "model": "gpt-4.1"},
}
API_KEY = "internal-test-key-0000000000"


class _FakeCompletions:
    def __init__(self) -> None:
        self.replies: list[str] = []
        self.calls: list[dict] = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        text = self.replies.pop(0) if self.replies else "1. ನಮಸ್ಕಾರ\n2. ಇದು ಡೆಮೊ ಕರೆ."
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])


@pytest.fixture
def fake_llm(monkeypatch: pytest.MonkeyPatch):
    completions = _FakeCompletions()
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    monkeypatch.setattr(try_agent, "_client", lambda: (client, "openai", "gpt-4.1"))
    monkeypatch.setattr(try_agent, "_NOTICES", {"en": try_agent.builder.NOTICE})
    return completions


@pytest.fixture
def stack(monkeypatch: pytest.MonkeyPatch):
    seen: list[set] = []

    def build(language, usable, **kw):
        seen.append(set(usable))
        return {k: dict(v, language=language) if k != "llm_config" else dict(v) for k, v in FAKE_MODELS.items()}

    monkeypatch.setattr(try_stack, "build_models", build)
    monkeypatch.setattr(try_stack, "describe", lambda models: {"stt": "AI4Bharat IndicConformer", "llm": "OpenAI · gpt-4.1", "tts": "Maya 2"})
    return seen


@pytest.fixture
def client(vault_env, secure_db, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "PROVIDER_AUTH_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "INTERNAL_API_KEY", API_KEY)
    get_settings.cache_clear()
    rbac.invalidate_cache()
    monkeypatch.setattr(try_agent, "_indexes_ready", False)
    monkeypatch.setattr(calls, "_indexes_ready", False)
    monkeypatch.setattr(sources, "_indexes_ready", False)
    import app.main as main_module

    yield TestClient(main_module.app)
    rbac.invalidate_cache()


def _ip(n: int) -> dict[str, str]:
    return {"X-Forwarded-For": f"203.0.113.{n}"}


def _prepare(client, body=KN, ip=1):
    r = client.post("/api/v1/try/prepare", json=body, headers=_ip(ip))
    assert r.status_code == 200, r.text
    return r.json()


def _tool(client, prep, call_id, name, **args):
    r = client.post(
        "/api/v1/try/runtime/tool",
        json={"org_id": prep["org_id"], "agent_id": prep["agent_id"], "call_id": call_id, "name": name, "args": args},
        headers={"X-API-Key": API_KEY},
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_catalogue_lists_templates_sectors_and_twelve_languages(client):
    body = client.get("/api/v1/try/catalogue").json()
    assert [t["template_id"] for t in body["templates"]] == ["T-ANSWER", "T-INFORM", "T-GUIDE", "T-REMIND", "T-COLLECT", "T-RESOLVE", "T-CONNECT"]
    assert len(body["sectors"]) == 14 and body["sectors"][0]["sector_id"] == "S-HEALTH" and body["kb_version"]
    codes = [lang["code"] for lang in body["languages"]]
    assert codes[:6] == ["kn", "hi", "en", "mr", "ta", "te"] and len(codes) == 12 and codes[-1] == "as"
    assert body["languages"][-1]["beta"] and body["languages"][0]["native"] == "ಕನ್ನಡ"
    assert "prompt" not in str(body).lower()


def test_sources_show_the_sector_knowledge_and_flows(client):
    body = client.get("/api/v1/try/sources", params={"template_id": "T-ANSWER", "sector_id": "S-AGRI"}).json()
    assert body["cards"]["count"] == 47 and len(body["cards"]["preview"]) == 4
    assert body["cards"]["verified"] + body["cards"]["partly_verified"] == 47
    assert [f["flow_id"] for f in body["flows"]][0] == "F-ANSWER" and len(body["flows"]) == 4
    assert body["role"]["you_are"].startswith("Lakshmi")
    complaints = client.get("/api/v1/try/sources", params={"template_id": "T-RESOLVE", "sector_id": "S-CIVIC"}).json()["complaints"]
    assert {c["flow_id"] for c in complaints} == {"F-POWE-OUTAGE", "F-POWE-WATER", "F-MUNI-CIVIC", "F-CIVC-IN-POWERCUT"} and all(c["goes_to"] for c in complaints)
    assert client.get("/api/v1/try/sources", params={"template_id": "T-X", "sector_id": "S-AGRI"}).status_code == 400


def test_agent_returns_the_greeting_in_language_and_never_the_prompt(client, fake_llm, stack):
    fake_llm.replies = ["1. ನಮಸ್ಕಾರ, ನಾನು ಕೃಷಿ ಸಹಾಯವಾಣಿ ಸಹಾಯಕ. ನಿಮಗೆ ಹೇಗೆ ಸಹಾಯ ಮಾಡಲಿ?\n2. ಇದು ಮಾದರಿ ಮಾಹಿತಿಯೊಂದಿಗೆ AI ಡೆಮೊ ಕರೆ."]
    r = client.post("/api/v1/try/agent", json=KN, headers=_ip(1))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["greeting"].startswith("ನಮಸ್ಕಾರ") and body["greeting_english"].startswith("Hello, I'm the agriculture helpline")
    assert body["notice"] == "ಇದು ಮಾದರಿ ಮಾಹಿತಿಯೊಂದಿಗೆ AI ಡೆಮೊ ಕರೆ." and body["notice"] in body["opening"]
    assert body["cards"] == 47 and body["flows"] == 4 and body["stack"]["llm"] == "OpenAI · gpt-4.1"
    assert "system_prompt" not in str(body) and "# Role" not in str(body)


def test_english_agent_needs_no_model_call(client, fake_llm, stack):
    body = client.post("/api/v1/try/agent", json=EN, headers=_ip(2)).json()
    assert body["greeting_english"] is None and body["opening"].startswith("Hello, I'm the agriculture helpline assistant. This is an AI demo call")
    assert not fake_llm.calls


def test_agent_reports_when_no_voice_stack_is_available(client, fake_llm, monkeypatch):
    def none(language, usable, **kw):
        raise try_stack.StackError("No voice provider is available for this language yet.")

    monkeypatch.setattr(try_stack, "build_models", none)
    body = client.post("/api/v1/try/agent", json=EN).json()
    assert body["stack"] is None and "aren't available yet" in body["stack_error"]


@pytest.mark.parametrize(
    "answers",
    [
        {**ANSWERS, "template_id": "T-NOPE"},
        {**ANSWERS, "sector_id": "S-NOPE"},
        {**ANSWERS, "language": "xx"},
        {**ANSWERS, "template_id": "T-INFORM", "sector_id": "S-AGRI"},  # no sample announcement for agriculture
    ],
)
def test_agent_rejects_unknown_ids_and_missing_inputs(client, fake_llm, stack, answers):
    assert client.post("/api/v1/try/agent", json={"answers": answers}).status_code in (400, 422)


def test_prepare_creates_a_hidden_short_lived_demo_agent(client, secure_db, fake_llm, stack):
    prep = _prepare(client, EN)
    assert prep["org_id"] == try_agent.PREVIEW_ORG_ID and prep["preview_token"]
    agent = secure_db["Agents"].find_one({"agent_id": prep["agent_id"]})
    config = agent["config"]
    assert config["demo"]["preview"] and config["demo"]["template_id"] == "T-ANSWER" and config["demo"]["chosen_cards"] == 47
    assert "K-DISA-10" in config["demo"]["card_ids"] and config["demo"]["caller_state"] is None
    assert config["prompts"]["greeting_message"] == prep["opening"] and try_agent.builder.NOTICE in prep["opening"]
    prompt = config["prompts"]["system_prompt"]
    assert "K-AGRI-IN-02 · " in prompt and "<state>" in prompt
    # The caller's state isn't assumed (not from the language either): national cards only until it is known.
    assert "for Agriculture services in India. Caller's state: <caller_state>not known yet</caller_state>." in prompt
    assert not re.search(r"K-AGRI-(?:KA|TN|TS|MH|UP|DL)-\d+ ·", prompt)
    assert "F-AGRI-CROPLOSS · " in prompt and "(only for callers in Karnataka: know their state first)" in prompt
    assert config["behaviour"]["automatic_call_ending"]["enabled"] is False
    assert agent["try_preview"]["token_hash"] != prep["preview_token"]  # only a hash is stored
    org = secure_db["Organizations"].find_one({"org_id": try_agent.PREVIEW_ORG_ID})
    assert org["status"] == "active" and not secure_db["Memberships"].find_one({"org_id": try_agent.PREVIEW_ORG_ID})


def test_an_edited_greeting_still_carries_the_ai_and_demo_notice(client, secure_db, fake_llm, stack):
    prep = _prepare(client, {**EN, "greeting": "Hi, farmers' helpline here. What do you need?"})
    assert prep["opening"] == "Hi, farmers' helpline here. This is an AI demo call with sample information. What do you need?"


def test_a_preview_agent_can_speak_several_languages(client, secure_db, fake_llm, stack, monkeypatch):
    phrases = {"en": try_agent.CALL_PHRASES_EN, "hi": ["h-hold", "h-there", "h-bye"], "kn": ["k-hold", "k-there", "k-bye"]}

    async def call_phrases(code):
        return phrases.get(code, [])

    monkeypatch.setattr(try_agent, "call_phrases", call_phrases)
    prep = _prepare(client, {"answers": {**EN["answers"], "extra_languages": ["hi", "kn"]}}, ip=11)
    config = secure_db["Agents"].find_one({"agent_id": prep["agent_id"]})["config"]
    assert config["language"] == {"primary": "en", "secondary": ["hi", "kn"]}
    # A stack per language, for the runtime to switch between.
    assert {code: config["models"][code]["stt_config"]["language"] for code in ("en", "hi", "kn")} == {
        "en": "en", "hi": "hi", "kn": "kn"
    }
    # The fixed lines in every language, for the runtime to pick the caller's.
    behaviour = config["behaviour"]
    assert behaviour["hold_messages"] == [try_agent.CALL_PHRASES_EN[0]] and behaviour["user_online_detection_enabled"]
    assert behaviour["messages_by_language"]["kn"] == {
        "hold_messages": ["k-hold"],
        "user_online_detection_message": "k-there",
        "user_online_detection_closing_message": "k-bye",
    }
    assert set(behaviour["messages_by_language"]) == {"en", "hi", "kn"}
    assert "call switch_language" in config["prompts"]["system_prompt"]

    # A language without its lines: none at all, rather than some in the wrong language.
    del phrases["kn"]
    partial = _prepare(client, {"answers": {**EN["answers"], "extra_languages": ["kn"]}}, ip=14)
    partial_behaviour = secure_db["Agents"].find_one({"agent_id": partial["agent_id"]})["config"]["behaviour"]
    assert partial_behaviour["hold_messages"] == [] and not partial_behaviour["messages_by_language"]

    single = secure_db["Agents"].find_one({"agent_id": _prepare(client, EN, ip=12)["agent_id"]})["config"]
    assert single["language"] == {"primary": "en", "secondary": []} and set(single["models"]) == {"en"}
    assert single["behaviour"]["hold_messages"] and not single["behaviour"]["messages_by_language"]

    too_many = {"answers": {**EN["answers"], "extra_languages": ["hi", "kn", "ta"]}}
    assert client.post("/api/v1/try/prepare", json=too_many, headers=_ip(13)).status_code == 422
    unknown = {"answers": {**EN["answers"], "extra_languages": ["xx"]}}
    assert client.post("/api/v1/try/prepare", json=unknown, headers=_ip(13)).status_code == 400


def test_saving_keeps_every_language(client, secure_db, fake_llm, stack):
    secure_db["Organizations"].insert_one({"org_id": "ws05", "name": "WS", "status": "active"})
    secure_db["Memberships"].insert_one({"email": "o@ws5.example", "org_id": "ws05", "role": "super_admin"})
    auth_service.upsert_provider_auth("ws05", "openai", {"api_key": "sk-test-0000000000000000000000000000000000"})
    token = create_access_token({"sub": "o@ws5.example", "org_id": "ws05", "role": "super_admin"})
    body = {"answers": {**EN["answers"], "extra_languages": ["hi"]}}
    r = client.post("/api/v1/try/save", json=body, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    saved = secure_db["Agents"].find_one({"agent_id": r.json()["agent_id"]})
    assert saved["name"].endswith("English, Hindi")
    assert saved["config"]["language"]["secondary"] == ["hi"] and set(saved["config"]["models"]) == {"en", "hi"}


def test_visitors_with_the_same_picks_get_separate_agents(client, secure_db, fake_llm, stack):
    ids = [_prepare(client, EN, ip=9)["agent_id"] for _ in range(2)]
    assert len({secure_db["Agents"].find_one({"agent_id": i})["name"] for i in ids}) == 2


def test_call_needs_the_preview_token_and_opens_call_state(client, secure_db, fake_llm, stack):
    prep = _prepare(client, EN, ip=2)
    assert client.post("/api/v1/try/call", json={"agent_id": prep["agent_id"], "preview_token": "wrong"}).status_code == 404
    ok = client.post("/api/v1/try/call", json={"agent_id": prep["agent_id"], "preview_token": prep["preview_token"]})
    assert ok.status_code == 200
    state = secure_db["DemoCalls"].find_one({"call_id": ok.json()["call_id"]})
    assert state["preview"] and state["state"]["active_flow"] == "F-ANSWER"


def test_expired_preview_agents_are_refused_and_swept_with_their_calls(client, secure_db, fake_llm, stack):
    prep = _prepare(client, EN, ip=3)
    call_id = client.post("/api/v1/try/call", json={"agent_id": prep["agent_id"], "preview_token": prep["preview_token"]}).json()["call_id"]
    secure_db["Agents"].update_one({"agent_id": prep["agent_id"]}, {"$set": {"try_preview.expires_at": "2000-01-01T00:00:00+00:00"}})
    assert client.post("/api/v1/try/call", json={"agent_id": prep["agent_id"], "preview_token": prep["preview_token"]}).status_code == 404
    _prepare(client, EN, ip=3)
    assert not secure_db["Agents"].find_one({"agent_id": prep["agent_id"]})
    assert not secure_db["DemoCalls"].find_one({"call_id": call_id}) and not secure_db["CallLogs"].find_one({"call_id": call_id})


def test_runtime_tools_drive_the_flow_on_the_server(client, secure_db, fake_llm, stack):
    prep = _prepare(client, EN, ip=4)
    call_id = client.post("/api/v1/try/call", json={"agent_id": prep["agent_id"], "preview_token": prep["preview_token"]}).json()["call_id"]
    bad = client.post("/api/v1/try/runtime/tool", json={"org_id": prep["org_id"], "agent_id": prep["agent_id"], "call_id": call_id, "name": "get_card"})
    assert bad.status_code == 401

    found = _tool(client, prep, call_id, "search_cards", query="PM-KISAN instalment not received", state="IN")
    assert found["cards"][0]["card_id"] == "K-AGRI-IN-02" and "Active flow: F-ANSWER" in found["state_block"]
    assert "Caller's state: not known yet" in found["state_block"] and "caller_state" not in found
    # A Karnataka flow or card needs the caller's state first.
    assert "only for callers in Karnataka" in _tool(client, prep, call_id, "start_flow", flow_id="F-AGRI-CROPLOSS")["error"]
    assert "Which state are you in?" in _tool(client, prep, call_id, "get_card", card_id="K-AGRI-KA-03")["error"]
    # The caller says Karnataka: its cards and flows come into reach, and the role line is updated.
    in_ka = _tool(client, prep, call_id, "search_cards", query="crop loss insurance claim", state="Karnataka")
    assert in_ka["caller_state"] == "Karnataka (KA)" and "Caller's state: Karnataka (KA)" in in_ka["state_block"]
    assert "K-AGRI-KA-03" in {c["card_id"] for c in in_ka["cards"]}
    assert "Tamil Nadu" in _tool(client, prep, call_id, "get_card", card_id="K-AGRI-TN-01")["error"]
    started = _tool(client, prep, call_id, "start_flow", flow_id="F-AGRI-CROPLOSS")
    assert started["step"]["question"] == "Is the crop insured under crop insurance?"
    nxt = _tool(client, prep, call_id, "record_slot", asks_for="insured", value="yes", branch_matched=False)
    assert nxt["next"]["asks_for"] == "when"
    done = _tool(client, prep, call_id, "record_slot", asks_for="when", value="yesterday", branch_matched=False)
    assert done["next"]["asks_for"] == "crop"
    assert _tool(client, prep, call_id, "start_flow", flow_id="F-HEAL-TB")["error"].startswith("F-HEAL-TB isn't one of this agent's flows")
    assert _tool(client, prep, call_id, "get_card", card_id="K-HEAL-01")["error"]
    _tool(client, prep, call_id, "log_gap", caller_text="Tomato price in Belagavi? My number is 9845012345")
    gap = secure_db["DemoGaps"].find_one({"sector_id": "S-AGRI"})
    assert gap and "9845012345" not in gap["text"]
    ended = _tool(client, prep, call_id, "end_call", records={"topic_asked": ["PM-KISAN not received", "crop loss"], "answered": "partly", "referred_to": ["bank"], "extra": "x"})
    assert ended["ok"]

    ref = {"agent_id": prep["agent_id"], "preview_token": prep["preview_token"], "call_id": call_id}
    summary = client.post("/api/v1/try/summary", json={**ref, "transcript": []}).json()
    fields = {f["key"]: f["value"] for f in summary["fields"]}
    assert fields == {"topic_asked": ["PM-KISAN not received", "crop loss"], "answered": "partly", "referred_to": ["bank"]}
    assert summary["recorded_by_agent"] and summary["flows"] == []  # the crop-loss flow was still running
    assert {"K-AGRI-IN-02", "K-AGRI-IN-03"} <= {c["card_id"] for c in summary["cards"]} and summary["gaps"]
    assert not fake_llm.calls
    progress = client.post("/api/v1/try/progress", json=ref).json()
    assert progress["turns"] and any(t["flow_id"] == "F-AGRI-CROPLOSS" for t in progress["turns"])


def test_summary_is_read_from_the_transcript_when_the_caller_hung_up(client, fake_llm, stack):
    prep = _prepare(client, EN, ip=5)
    call_id = client.post("/api/v1/try/call", json={"agent_id": prep["agent_id"], "preview_token": prep["preview_token"]}).json()["call_id"]
    ref = {"agent_id": prep["agent_id"], "preview_token": prep["preview_token"], "call_id": call_id}
    silent = client.post("/api/v1/try/summary", json={**ref, "transcript": [{"role": "agent", "text": "Hello?"}]}).json()
    assert all(f["value"] is None for f in silent["fields"]) and not fake_llm.calls
    fake_llm.replies = ['{"topic_asked": ["crop loss"], "answered": "yes", "referred_to": "Call 9845012345", "made_up": 1}']
    transcript = [{"role": "agent", "text": "How can I help?"}, {"role": "user", "text": "My crop was damaged."}]
    body = client.post("/api/v1/try/summary", json={**ref, "transcript": transcript}).json()
    fields = {f["key"]: f["value"] for f in body["fields"]}
    assert fields["topic_asked"] == ["crop loss"] and fields["answered"] == "yes" and "9845012345" not in fields["referred_to"]
    assert not body["recorded_by_agent"] and set(fields) == {"topic_asked", "answered", "referred_to"}


def test_summary_needs_the_preview_token(client, fake_llm, stack):
    prep = _prepare(client, EN, ip=6)
    r = client.post("/api/v1/try/summary", json={"agent_id": prep["agent_id"], "preview_token": "nope", "call_id": "c1"})
    assert r.status_code == 404


def test_calls_are_capped_per_ip(client, fake_llm, stack, monkeypatch):
    monkeypatch.setattr(settings, "TRY_CALLS_PER_IP_HOUR", 2)
    codes = [client.post("/api/v1/try/prepare", json=EN, headers=_ip(14)).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    assert client.post("/api/v1/try/prepare", json=EN, headers=_ip(15)).status_code == 200
    spoofed = client.post("/api/v1/try/prepare", json=EN, headers={"X-Forwarded-For": "1.2.3.4, 203.0.113.14"})
    assert spoofed.status_code == 429


def test_no_limits_by_default(client, fake_llm, stack, monkeypatch):
    for name in ("TRY_CALLS_PER_IP_HOUR", "TRY_CALLS_PER_DAY", "TRY_BROWSER_TRIES", "TRY_BROWSER_TRIES_PER_IP"):
        monkeypatch.setattr(settings, name, 0)
    codes = {client.post("/api/v1/try/prepare", json=EN, headers=_ip(18)).status_code for _ in range(8)}
    assert codes == {200}


def test_turns_are_capped_per_day(client, fake_llm, stack, monkeypatch):
    monkeypatch.setattr(settings, "TRY_TURNS_PER_DAY", 1)
    assert client.post("/api/v1/try/agent", json=KN, headers=_ip(16)).status_code == 200
    assert client.post("/api/v1/try/agent", json=KN, headers=_ip(17)).status_code == 429


def test_translate_returns_one_english_line_per_text(client, fake_llm):
    fake_llm.replies = ["1. Hello\n2. Yes, two acres"]
    body = client.post("/api/v1/try/translate", json={"language": "kn", "texts": ["ನಮಸ್ಕಾರ", "ಹೌದು", ""]}).json()
    assert body["english"] == ["Hello", "Yes, two acres", None]


def test_route_uses_the_router_prompt_and_only_known_ids(client, fake_llm):
    fake_llm.replies = ['{"template_id": "T-REMIND", "sector_id": "S-HEALTH", "topic": "vaccines", "language": "kn", "confidence": 0.9, "ask_next": "q2", "reason": "ok"}']
    body = client.post("/api/v1/try/route", json={"text": "Remind mothers about vaccines in Kannada"}).json()
    assert body["template_id"] == "T-REMIND" and body["sector_id"] == "S-HEALTH" and body["ask_next"] == "q2" and body["source"] == "model"
    assert "Remind mothers about vaccines in Kannada" in fake_llm.calls[0]["messages"][0]["content"]


def test_uploaded_document_becomes_session_cards(client, secure_db, fake_llm, stack):
    text = ("Crop insurance claims for paddy must be filed within seventy two hours of the damage. " * 4 + "\n\n") * 3
    r = client.post("/api/v1/try/sources/upload", files={"file": ("circular.txt", io.BytesIO(text.encode()), "text/plain")})
    assert r.status_code == 200, r.text
    source = r.json()
    assert source["card_count"] >= 1 and secure_db["DemoSessionSources"].find_one({"source_id": source["source_id"]})
    body = client.post("/api/v1/try/agent", json={"answers": {**EN["answers"], "source_ids": [source["source_id"]]}}).json()
    assert body["cards"] == 47 + source["card_count"] and body["session_cards"] == source["card_count"]
    only = client.post("/api/v1/try/agent", json={"answers": {**EN["answers"], "sample_knowledge": False, "source_ids": [source["source_id"]]}}).json()
    assert only["cards"] == source["card_count"]
    bad = client.post("/api/v1/try/sources/upload", files={"file": ("x.exe", io.BytesIO(b"MZ"), "application/octet-stream")})
    assert bad.status_code == 400


@pytest.mark.parametrize(
    "url",
    ["http://127.0.0.1/admin", "http://169.254.169.254/latest/meta-data", "file:///etc/passwd", "https://user:pw@example.com/", "http://example.com:8080/"],
)
def test_links_to_private_or_odd_addresses_are_refused(client, url):
    r = client.post("/api/v1/try/sources/link", json={"url": url})
    assert r.status_code == 400


def test_save_needs_sign_in_and_uses_the_workspace_providers(client, secure_db, fake_llm, stack):
    assert client.post("/api/v1/try/save", json=EN).status_code in (401, 403)
    secure_db["Organizations"].insert_one({"org_id": "ws01", "name": "WS", "status": "active"})
    secure_db["Memberships"].insert_one({"email": "o@ws.example", "org_id": "ws01", "role": "super_admin"})
    auth_service.upsert_provider_auth("ws01", "openai", {"api_key": "sk-test-0000000000000000000000000000000000"})
    token = create_access_token({"sub": "o@ws.example", "org_id": "ws01", "role": "super_admin"})
    r = client.post("/api/v1/try/save", json={**EN, "greeting": "Hello farmers. How can I help?"}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    saved = secure_db["Agents"].find_one({"agent_id": r.json()["agent_id"]})
    assert saved["org_id"] == "ws01" and "try_preview" not in saved
    assert saved["config"]["demo"]["preview"] is False and saved["config"]["demo"]["kb_version"]
    assert saved["config"]["prompts"]["greeting_message"] == "Hello farmers. This is an AI demo call with sample information. How can I help?"
    assert "openai" in stack[-1]
    again = client.post("/api/v1/try/save", json=EN, headers={"Authorization": f"Bearer {token}"})
    assert again.status_code == 200 and again.json()["agent_id"] != r.json()["agent_id"]


def test_disabled_preview_is_not_found(client, monkeypatch):
    monkeypatch.setattr(settings, "TRY_ENABLED", False)
    assert client.get("/api/v1/try/catalogue").status_code == 404


def test_model_config_matches_the_wizard():
    """Port of the wizard's modelConfigFromSettings: vendor language code and field defaults."""
    from apps.providers.base import Kind

    cfg = try_stack.model_config(Kind.TTS, "openai", "kn")
    assert cfg["provider"] == "openai" and cfg["model"] and cfg["voice"] == "alloy" and "language" in cfg


def test_stack_never_guesses_an_unconfirmed_provider(monkeypatch):
    """A provider nobody confirmed gives a call that connects and stays silent, so it's refused."""
    monkeypatch.setattr(settings, "TRY_STT_PROVIDERS", "openai")
    monkeypatch.setattr(settings, "TRY_TTS_PROVIDERS", "openai")
    monkeypatch.setattr(settings, "TRY_LLM_PROVIDER", "openai")
    monkeypatch.setattr(settings, "TRY_LLM_MODEL", "")
    with pytest.raises(try_stack.StackError):
        try_stack.build_models("en", set())
    models = try_stack.build_models("en", {"openai"})
    assert {m["provider"] for m in models.values()} == {"openai"}
    # The call uses the preview's model, not the provider catalog's default.
    assert models["llm_config"]["model"] == try_stack.PREVIEW_LLM_MODELS["openai"]


def test_an_openai_key_alone_covers_english_and_hindi_calls(monkeypatch):
    """OpenAI has no Kannada voice: Kannada needs another provider."""
    monkeypatch.setattr(settings, "TRY_LLM_MODEL", "")
    assert try_stack.build_models("hi", {"openai"})["tts_config"]["provider"] == "openai"
    with pytest.raises(try_stack.StackError):
        try_stack.build_models("kn", {"openai"})
    assert try_stack.build_models("kn", {"openai", "sarvam"})["tts_config"]["provider"] == "sarvam"


def test_catalogue_marks_which_languages_can_be_called(client, monkeypatch):
    monkeypatch.setattr(try_agent.auth_service, "available_providers", lambda org_id: ["openai"])
    langs = {lang["code"]: lang["call_ready"] for lang in client.get("/api/v1/try/catalogue").json()["languages"]}
    assert langs["en"] and langs["hi"] and not langs["kn"]


def test_connected_providers_come_first(monkeypatch):
    monkeypatch.setattr(settings, "TRY_LLM_PROVIDER", "openai")
    monkeypatch.setattr(settings, "TRY_LLM_MODEL", "")
    models = try_stack.build_models("en", {"groq", "openai"})
    assert models["llm_config"]["provider"] == "openai"
    models = try_stack.build_models("en", {"groq", "sarvam"})
    assert models["llm_config"]["provider"] == "groq"
    assert models["llm_config"]["model"] != try_stack.PREVIEW_LLM_MODELS["openai"]


def test_text_model_falls_back_to_a_lent_provider(client, secure_db, monkeypatch):
    """No TRY key, but the platform lends Groq: the preview uses Groq with its preview model."""
    import app.config as config_module

    def put(name, value):
        # Other test modules may have swapped app.config.settings; set both copies.
        for target in {id(try_agent.settings): try_agent.settings, id(config_module.settings): config_module.settings}.values():
            monkeypatch.setattr(target, name, value)

    for name, value in {
        "TRY_LLM_PROVIDER": "openai", "TRY_LLM_API_KEY": "", "TRY_KEY_ORG_ID": "", "KB_EMBEDDING_API_KEY": "",
        "COPILOT_LLM_PROVIDER": "openai", "COPILOT_LLM_API_KEY": "", "DEFAULT_PROVIDERS_ORG_ID": "",
    }.items():
        put(name, value)
    assert try_agent.resolve_text_model() is None
    put("DEFAULT_PROVIDERS_ORG_ID", "lender01")
    put("DEFAULT_PROVIDERS", "groq")
    auth_service.upsert_provider_auth("lender01", "groq", {"api_key": "gsk_test_000000000000000000000000000000000000"})
    provider, model, key, source = try_agent.resolve_text_model()
    assert (provider, model) == ("groq", "openai/gpt-oss-120b") and key.startswith("gsk_test") and "DEFAULT_PROVIDERS" in source


def test_missing_text_model_says_so(client, monkeypatch):
    monkeypatch.setattr(try_agent, "resolve_text_model", lambda: None)
    monkeypatch.setattr(try_agent, "_NOTICES", {"en": try_agent.builder.NOTICE})
    r = client.post("/api/v1/try/agent", json=KN)
    assert r.status_code == 503 and "AI model" in r.json()["detail"]


# --- phone test calls -------------------------------------------------------------------

VISITOR = "+919876500011"


@pytest.fixture
def phone(monkeypatch: pytest.MonkeyPatch):
    """A configured telephony account with the dial itself faked (no real call)."""
    from unittest.mock import AsyncMock

    from app.services import outbound_call_service

    monkeypatch.setattr(settings, "TRY_PHONE_PROVIDER", "plivo")
    monkeypatch.setattr(settings, "TRY_PHONE_AUTH_ID", "MAFAKEAUTHID000000000")
    monkeypatch.setattr(settings, "TRY_PHONE_AUTH_TOKEN", "fake-token-0000000000000000000000")
    monkeypatch.setattr(settings, "TRY_PHONE_NUMBER", "+918000000101")
    monkeypatch.setattr(settings, "SANDBOX_PHONE_NUMBER", "+918000000202")
    monkeypatch.setattr(settings, "VOICE_SERVER_BASE_URL", "https://voice.example.org")
    dial = AsyncMock(side_effect=lambda provider, **kw: {"status": "success", "call_uuid": f"sid-{dial.await_count}"})
    monkeypatch.setattr(outbound_call_service, "initiate_outbound", dial)
    return dial


def _phone(client, prep, number=VISITOR, ip=1, headers=None, path="/api/v1/try/phone"):
    return client.post(
        path,
        json={"agent_id": prep["agent_id"], "preview_token": prep["preview_token"], "phone": number},
        headers={**_ip(ip), **(headers or {})},
    )


def test_phone_calls_are_off_until_a_telephony_account_is_set(client, secure_db, fake_llm, stack):
    assert client.get("/api/v1/try/catalogue").json()["phone"]["available"] is False
    r = _phone(client, _prepare(client, EN))
    assert r.status_code == 503 and "browser" in r.json()["detail"]


def test_one_free_phone_call_then_sign_up(client, secure_db, fake_llm, stack, phone):
    info = client.get("/api/v1/try/catalogue").json()["phone"]
    assert info["available"] is True and info["free_calls"] == 1 and info["caller_id"] != "+918000000101"
    prep = _prepare(client, EN)
    first = _phone(client, prep)
    assert first.status_code == 200, first.text
    assert VISITOR not in first.text and first.json()["to"].endswith("0011")
    assert phone.await_args.kwargs["from_number"] == "+918000000101" and phone.await_args.kwargs["to_number"] == VISITOR
    log = secure_db["CallLogs"].find_one({"call_id": first.json()["call_id"]})
    assert log["to_number"] != VISITOR and "billed_org_id" not in log
    agent = secure_db["Agents"].find_one({"agent_id": prep["agent_id"]})
    assert agent["agent_category"] == "telephony" and agent["telephony"]["provider"] == "plivo"
    # While it rings, nobody can dial this number again.
    busy = _phone(client, prep)
    assert busy.status_code == 409 and busy.json()["detail"]["code"] == "already_calling"
    # Answered: the free call is used. Same visitor, or the same number from anywhere: sign up first.
    secure_db["CallLogs"].update_one({"call_id": first.json()["call_id"]}, {"$set": {"call_response": "answered"}})
    again = _phone(client, prep)
    assert again.status_code == 403 and again.json()["detail"]["code"] == "phone_call_used"
    assert "Sign up" in again.json()["detail"]["message"] and again.json()["detail"]["resets_at"] is None
    assert _phone(client, prep, ip=2).status_code == 403
    assert _phone(client, prep, number="+919876500022", ip=3).status_code == 200
    # Nothing stored holds the visitor's number in the clear.
    for name in ("TryPhoneDials", "CallLogs", "TryTurns"):
        assert all("9876500011" not in str(doc) for doc in secure_db[name].find({}))


def test_a_browser_call_still_works_after_a_phone_call(client, secure_db, fake_llm, stack, phone):
    prep = _prepare(client, EN)
    assert _phone(client, prep).status_code == 200
    r = client.post("/api/v1/try/call", json={"agent_id": prep["agent_id"], "preview_token": prep["preview_token"]})
    assert r.status_code == 200, r.text
    assert secure_db["Agents"].find_one({"agent_id": prep["agent_id"]})["agent_category"] == "websocket"


def test_phone_call_needs_the_preview_token_and_a_real_number(client, secure_db, fake_llm, stack, phone):
    prep = _prepare(client, EN)
    bad = client.post("/api/v1/try/phone", json={"agent_id": prep["agent_id"], "preview_token": "wrong", "phone": VISITOR})
    assert bad.status_code == 404
    r = _phone(client, prep, number="call me maybe")
    assert r.status_code == 400 and "country code" in r.json()["detail"] and "maybe" not in r.json()["detail"]
    # A wrong number is refused before it is dialled (it would only come back as "no answer").
    for wrong in ("987654321", "+91 98765 4321"):
        r = _phone(client, prep, number=wrong)
        assert r.status_code == 400 and "country code" in r.json()["detail"], wrong
    assert phone.await_count == 0


def test_phone_status_follows_the_call_log(client, secure_db, fake_llm, stack, phone):
    prep = _prepare(client, EN)
    call_id = _phone(client, prep).json()["call_id"]
    ref = {"agent_id": prep["agent_id"], "preview_token": prep["preview_token"], "call_id": call_id}
    ringing = client.post("/api/v1/try/phone/status", json=ref).json()
    assert ringing["status"] == "ringing" and ringing["ended"] is False
    secure_db["CallLogs"].update_one(
        {"call_id": call_id},
        {"$set": {"status": "completed", "call_response": "answered", "end_time_utc": "2026-11-30T10:00:00+00:00", "duration": 64.0}},
    )
    done = client.post("/api/v1/try/phone/status", json=ref, headers=_ip(1)).json()
    assert {k: done[k] for k in ("status", "answered", "ended", "seconds", "counted", "transcript")} == {
        "status": "completed", "answered": True, "ended": True, "seconds": 64, "counted": True, "transcript": []
    }
    assert done["allowance"]["phone"] == {"limit": 1, "used": 1, "left": 0, "retries_left": 3}
    assert client.post("/api/v1/try/phone/status", json={**ref, "preview_token": "wrong"}).status_code == 404


def test_phone_status_says_how_an_unanswered_call_ended(client, secure_db, fake_llm, stack, phone):
    prep = _prepare(client, EN)
    call_id = _phone(client, prep).json()["call_id"]
    ref = {"agent_id": prep["agent_id"], "preview_token": prep["preview_token"], "call_id": call_id}
    assert client.post("/api/v1/try/phone/status", json=ref).json()["response"] == "pending"
    secure_db["CallLogs"].update_one(
        {"call_id": call_id},
        {"$set": {"status": "completed", "call_response": "failed", "end_time_utc": "2026-11-30T10:00:00+00:00"}},
    )
    done = client.post("/api/v1/try/phone/status", json=ref).json()
    assert done["ended"] and not done["answered"] and done["response"] == "failed"


def test_signed_in_phone_calls_use_the_sandbox_number_and_its_minutes(client, secure_db, fake_llm, stack, phone):
    secure_db["Organizations"].insert_one({"org_id": "ws02", "name": "WS", "status": "active"})
    secure_db["Memberships"].insert_one({"email": "o@ws2.example", "org_id": "ws02", "role": "super_admin"})
    token = create_access_token({"sub": "o@ws2.example", "org_id": "ws02", "role": "super_admin"})
    headers = {"Authorization": f"Bearer {token}"}
    prep = _prepare(client, EN)
    assert _phone(client, prep, path="/api/v1/try/phone/workspace").status_code in (401, 403)
    first = _phone(client, prep, headers=headers, path="/api/v1/try/phone/workspace")
    second = _phone(client, prep, headers=headers, path="/api/v1/try/phone/workspace")
    assert first.status_code == 200 and second.status_code == 200  # no free-call cap once signed in
    assert phone.await_args.kwargs["from_number"] == "+918000000202"
    log = secure_db["CallLogs"].find_one({"call_id": first.json()["call_id"]})
    assert log["billed_org_id"] == "ws02"
    # The preview agent expiring keeps the billed log (the workspace's minutes are counted from it).
    secure_db["Agents"].update_one({"agent_id": prep["agent_id"]}, {"$set": {"try_preview.expires_at": "2000-01-01T00:00:00+00:00"}})
    try_agent._sweep_expired()
    assert secure_db["CallLogs"].count_documents({"billed_org_id": "ws02"}) == 2


def test_signed_in_builder_calls_show_in_the_workspace_call_history(client, secure_db, fake_llm, stack):
    for org_id in ("ws03", "ws04"):
        secure_db["Organizations"].insert_one({"org_id": org_id, "name": org_id, "status": "active"})
        secure_db["Memberships"].insert_one({"email": f"o@{org_id}.example", "org_id": org_id, "role": "super_admin"})
    mine, other = (
        {"Authorization": f"Bearer {create_access_token({'sub': f'o@{o}.example', 'org_id': o, 'role': 'super_admin'})}"}
        for o in ("ws03", "ws04")
    )
    prep = _prepare(client, EN)
    ref = {"agent_id": prep["agent_id"], "preview_token": prep["preview_token"]}
    call_id = client.post("/api/v1/try/call", json=ref, headers=mine).json()["call_id"]
    client.post("/api/v1/try/call", json=ref)  # signed out: billed to nobody

    for query in ("", "?exclude_campaign=true&call_type=web"):
        listed = client.get(f"/api/v1/calls/org/ws03{query}", headers=mine).json()
        assert [c["call_id"] for c in listed["calls"]] == [call_id] and listed["total"] == 1
    assert client.get(f"/api/v1/calls/{call_id}", headers=mine).json()["call_id"] == call_id
    assert client.get("/api/v1/calls/org/ws04", headers=other).json()["total"] == 0
    assert client.get(f"/api/v1/calls/{call_id}", headers=other).status_code == 404

    # Its metrics (kept under the preview workspace) can be read, but the call can't be acted on.
    secure_db["CallMetrics"].insert_one({"call_id": call_id, "org_id": try_agent.PREVIEW_ORG_ID, "recorded_at": "2026-12-21T10:00:00+00:00"})
    assert client.get(f"/api/v1/calls/{call_id}/metrics", headers=mine).status_code == 200
    assert client.put(f"/api/v1/calls/{call_id}/metrics", json={}, headers=mine).status_code == 404
    assert client.post(f"/api/v1/calls/{call_id}/analyze", headers=mine).status_code == 404


def test_preview_calls_can_run_on_an_openai_compatible_server(monkeypatch):
    """TRY_LLM_PROVIDER=openai_compatible,openai: the call's AI model is the team's own
    server (e.g. Gemma) when it's set up, and OpenAI when it isn't."""
    monkeypatch.setattr(settings, "TRY_STT_PROVIDERS", "openai")
    monkeypatch.setattr(settings, "TRY_TTS_PROVIDERS", "openai")
    monkeypatch.setattr(settings, "TRY_LLM_PROVIDER", "openai_compatible,openai")
    monkeypatch.setattr(settings, "TRY_LLM_MODEL", "")
    llm = try_stack.build_models("en", {"openai", "openai_compatible"})["llm_config"]
    assert (llm["provider"], llm["model"]) == ("openai_compatible", "gemma-4-26b-a4b")
    # The server's address is a stored secret, never part of the agent's config.
    assert "base_url" not in llm and "api_key" not in llm
    fallback = try_stack.build_models("en", {"openai"})["llm_config"]
    assert (fallback["provider"], fallback["model"]) == ("openai", try_stack.PREVIEW_LLM_MODELS["openai"])


# --- how builder agents handle the call ----------------------------------------------------


def test_builder_agents_keep_the_greeting_whole_and_check_on_silent_callers():
    b = try_agent.call_behaviour(try_agent.CALL_PHRASES_EN, preview=True)
    assert b["ignore_user_speech_before_greeting"] is True  # the AI notice is always heard
    assert b["interruption_min_words"] == 1  # a word interrupts, a noise doesn't
    assert b["hold_messages"] == ["One moment, let me check."] and b["hold_message_timeout_seconds"] == 1.8
    assert b["user_online_detection_enabled"] is True and b["user_online_detection_seconds"] == 10
    assert b["user_online_detection_message"] == "Are you still there?"
    assert "vad" not in b and "vad_idle" not in b  # the runtime's phone-line defaults apply
    signed_in = try_agent.call_behaviour(try_agent.CALL_PHRASES_EN, preview=False)
    assert signed_in["user_online_detection_seconds"] == 12 and signed_in["call_timeout_seconds"] is None


def test_without_translated_phrases_the_agent_goes_without_filler_or_check():
    b = try_agent.call_behaviour([], preview=False)
    assert b["hold_messages"] == [] and b["hold_message_timeout_seconds"] is None
    assert b["user_online_detection_enabled"] is False
    assert b["ignore_user_speech_before_greeting"] is True and b["interruption_min_words"] == 1


def test_call_phrases_are_translated_once_and_a_failure_is_not_fatal(monkeypatch):
    calls: list[str] = []

    async def translate(language, lines):
        calls.append(language)
        if language == "xx":
            raise try_agent.TryError("no")
        return [f"{language}:{line}" for line in lines]

    monkeypatch.setattr(try_agent, "_translate_lines", translate)
    monkeypatch.setattr(try_agent, "_CALL_PHRASES", {"en": try_agent.CALL_PHRASES_EN})
    import asyncio

    assert asyncio.run(try_agent.call_phrases("en")) == try_agent.CALL_PHRASES_EN
    ta = asyncio.run(try_agent.call_phrases("ta"))
    assert ta[0] == "ta:One moment, let me check." and len(ta) == 3
    asyncio.run(try_agent.call_phrases("ta"))
    assert calls == ["ta"]  # cached
    assert asyncio.run(try_agent.call_phrases("xx")) == []
