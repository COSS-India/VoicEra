"""Tests for passage loading, brief prompt, and LLM brief builder."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from loguru import logger

from apps.evals.caller.brief import (
    Passage,
    load_brief_prompt,
    load_passages,
    open_brief_builder,
)
from apps.evals.caller.services import ServiceFailed
from apps.evals.contracts import Brief, Scenario
from apps.evals.tests.caller.place_call_helpers import RUN_ID
from apps.evals.tests.caller.test_caller_llm import (
    KEY,
    OPENAI_URL,
    OPENROUTER_URL,
    _chat_ok,
    _extcalls,
    _setup,
    _sim_settings,
)
from apps.evals.tests.common.test_storage import FIXTURES

pytestmark = pytest.mark.asyncio

PASSAGES_FILE = FIXTURES.parent / "passages.yaml"
WHO = "quiet first-time caller in a hurry"
INFO_PASSAGE = Passage(id="info-01", text="A card blocks after three wrong PIN tries and unlocks after 24 hours.")
Q_PASSAGE = Passage(
    id="survey-01", text="Library staff call members for feedback.",
    questions=["Did you visit last month?", "What did you borrow?", "Want a reminder?"],
)
GOOD_Q_ANS = [{"number": 1, "answer": "yes"}, {"number": 2, "answer": "a novel"}, {"number": 3, "answer": "no"}]


def _reply(**overrides: Any) -> dict[str, Any]:
    return {
        "role": "card holder", "problem": "card blocked after wrong PIN",
        "style": "short polite sentences", "goal": "learn how to unblock the card",
        "end_rule": "end once unblock steps are given",
        "facts": [{"name": "card_state", "value": "blocked"}], "answers": [],
    } | overrides


def _ok(**overrides: Any) -> httpx.Response:
    return _chat_ok(json.dumps(_reply(**overrides)))


def _assert_strict_schema(rf: dict[str, Any]) -> None:
    assert rf["type"] == "json_schema" and rf["json_schema"]["strict"] is True
    root = rf["json_schema"]["schema"]
    fact_item, ans_item = root["properties"]["facts"]["items"], root["properties"]["answers"]["items"]
    for obj, keys in (
        (root, {"role", "problem", "style", "goal", "end_rule", "facts", "answers"}),
        (fact_item, {"name", "value"}),
        (ans_item, {"number", "answer"}),
    ):
        assert obj["type"] == "object" and obj["additionalProperties"] is False
        assert set(obj["required"]) == set(obj["properties"]) == keys
    assert ans_item["properties"]["number"]["type"] == "integer" and ans_item["properties"]["answer"]["type"] == "string"


@pytest.fixture(autouse=True)
def _org_id(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVAL_ORG_ID", "eval_org")


@pytest.fixture
def logs() -> Iterator[list[str]]:
    lines: list[str] = []
    sink = logger.add(lines.append, level="DEBUG")
    yield lines
    logger.remove(sink)


async def test_info_passage_builds_brief_valid_in_scenario() -> None:
    raw = _reply(facts=[{"name": "card_state", "value": "blocked"}, {"name": "wait", "value": "24h"}])
    setup, _ = _setup(lambda _: _chat_ok(json.dumps(raw)))
    build = await open_brief_builder(_sim_settings(), setup=setup, run_id=RUN_ID)
    brief = await build(INFO_PASSAGE, WHO)
    assert brief == Brief(
        role=raw["role"], problem=raw["problem"], style=raw["style"], goal=raw["goal"],
        end_rule=raw["end_rule"], facts={"card_state": "blocked", "wait": "24h"},
        source_passage_id=INFO_PASSAGE.id,
    )
    scenario_data = yaml.safe_load((FIXTURES / "scenario_simulated.yaml").read_text(encoding="utf-8"))
    scenario_data["brief"] = brief.model_dump()
    assert Scenario.model_validate(scenario_data).brief == brief


async def test_question_passage_preserves_order_own_facts_and_marathi() -> None:
    qs = ["तुम्ही गेल्या महिन्यात ग्रंथालयात आला होता का?", "तुम्ही कोणते पुस्तक घेतले होते?", "तुम्हाला आठवण कॉल हवा का?"]
    passage = Passage(id="mr-survey", text="ग्रंथालय सदस्यांना अभिप्रायासाठी कॉल करते.", questions=qs)
    raw = _reply(
        facts=[{"name": "सदस्य", "value": "नियमित"}],
        answers=[{"number": 3, "answer": "हो, नक्की"}, {"number": 1, "answer": "नाही"}, {"number": 2, "answer": "कथासंग्रह"}],
    )
    setup, _ = _setup(lambda _: _chat_ok(json.dumps(raw)))
    build = await open_brief_builder(_sim_settings(), setup=setup, run_id=RUN_ID)
    brief = await build(passage, "ग्रंथालय सदस्य")
    assert brief.source_passage_id == "mr-survey" and brief.facts["सदस्य"] == "नियमित"
    assert [(k, v) for k, v in brief.facts.items() if k in qs] == [(qs[0], "नाही"), (qs[1], "कथासंग्रह"), (qs[2], "हो, नक्की")]
    assert len(brief.facts) == 4


def _assert_request_settings(
    body: dict[str, Any], settings: Any, effort: str | None
) -> None:
    assert body["model"] == settings.llm_model
    assert body["temperature"] == settings.llm_temperature
    if effort is None:
        assert "reasoning_effort" not in body
    else:
        assert body["reasoning_effort"] == effort


def _assert_user_message(
    user_msg: dict[str, str], passage: Passage, who: str
) -> None:
    assert user_msg["role"] == "user"
    assert passage.text in user_msg["content"]
    assert who in user_msg["content"]
    lines = user_msg["content"].splitlines()
    for idx, q in enumerate(passage.questions, 1):
        assert any(str(idx) in line and q in line for line in lines)


@pytest.mark.parametrize(
    ("provider", "url", "effort", "is_question"),
    [("openai", OPENAI_URL, "none", False), ("openrouter", OPENROUTER_URL, None, True)],
    ids=["openai-info", "openrouter-questions"],
)
async def test_request_shape_prompt_schema_and_extcall(
    provider: str, url: str, effort: str | None, is_question: bool
) -> None:
    passage = Q_PASSAGE if is_question else INFO_PASSAGE
    resp = _ok(answers=GOOD_Q_ANS) if is_question else _ok()
    requests: list[httpx.Request] = []
    setup, backend = _setup(lambda r: (requests.append(r), resp)[1])
    settings = _sim_settings(llm_provider=provider, llm_reasoning_effort=effort)
    build = await open_brief_builder(settings, setup=setup, run_id=RUN_ID)
    await build(passage, WHO)
    assert backend.calls == [(provider, "eval_org")]
    (req,) = requests
    assert req.method == "POST"
    assert str(req.url) == url
    assert req.headers["authorization"] == f"Bearer {KEY}"
    body = json.loads(req.content)
    _assert_request_settings(body, settings, effort)
    _assert_strict_schema(body["response_format"])
    prompt = load_brief_prompt()
    sys_msg, user_msg = body["messages"]
    expected_sys = prompt.questions if is_question else prompt.information
    assert sys_msg == {"role": "system", "content": expected_sys}
    assert passage.text not in sys_msg["content"]
    assert WHO not in sys_msg["content"]
    _assert_user_message(user_msg, passage, WHO)
    (rec,) = _extcalls(setup)
    assert (rec["service"], rec["data_type"], rec["status"]) == (provider, "passage", "200")


_E_UNREAD = "OpenAI wrote no usable brief: unreadable reply"
_E_NOVAL = "OpenAI wrote no usable brief: a fact has no value"
_E_DUP = "OpenAI wrote no usable brief: a fact is given twice"
_E_NOQ2 = "OpenAI wrote no usable brief: no answer to question 2"
_E_MISMATCH = "OpenAI wrote no usable brief: answers do not match the questions"

BAD_CASES: list[tuple[str, Passage, httpx.Response, str]] = [
    ("not-json", INFO_PASSAGE, _chat_ok("not json"), _E_UNREAD),
    ("missing-key", INFO_PASSAGE, _chat_ok(json.dumps({k: v for k, v in _reply().items() if k != "goal"})), _E_UNREAD),
    ("extra-key", INFO_PASSAGE, _ok(extra="x"), _E_UNREAD),
    ("blank-role", INFO_PASSAGE, _ok(role="  "), _E_UNREAD),
    ("blank-problem", INFO_PASSAGE, _ok(problem=""), _E_UNREAD),
    ("blank-style", INFO_PASSAGE, _ok(style="\t"), _E_UNREAD),
    ("blank-goal", INFO_PASSAGE, _ok(goal=" "), _E_UNREAD),
    ("blank-end-rule", INFO_PASSAGE, _ok(end_rule=""), _E_UNREAD),
    ("null-content", INFO_PASSAGE, _chat_ok(None), _E_UNREAD),
    ("empty-choices", INFO_PASSAGE, httpx.Response(200, json={"choices": []}), _E_UNREAD),
    ("blank-fact-val", INFO_PASSAGE, _ok(facts=[{"name": "k", "value": " "}]), _E_NOVAL),
    ("fact-not-spec", INFO_PASSAGE, _ok(facts=[{"name": "k", "value": " Not Specified. "}]), _E_NOVAL),
    ("fact-unknown", INFO_PASSAGE, _ok(facts=[{"name": "k", "value": "UNKNOWN."}]), _E_NOVAL),
    ("fact-na", INFO_PASSAGE, _ok(facts=[{"name": "k", "value": " n/a "}]), _E_NOVAL),
    ("blank-fact-name", INFO_PASSAGE, _ok(facts=[{"name": " ", "value": "ok"}]), _E_NOVAL),
    ("dup-fact", INFO_PASSAGE, _ok(facts=[{"name": "k", "value": "a"}, {"name": "k", "value": "b"}]), _E_DUP),
    ("fact-named-as-question", Q_PASSAGE, _ok(answers=GOOD_Q_ANS, facts=[{"name": Q_PASSAGE.questions[0], "value": "x"}]), _E_DUP),
    ("missing-q2", Q_PASSAGE, _ok(answers=[{"number": 1, "answer": "a"}, {"number": 3, "answer": "c"}]), _E_NOQ2),
    ("blank-q2", Q_PASSAGE, _ok(answers=[{"number": 1, "answer": "a"}, {"number": 2, "answer": "  "}, {"number": 3, "answer": "c"}]), _E_NOQ2),
    ("not-spec-q2", Q_PASSAGE, _ok(answers=[{"number": 1, "answer": "a"}, {"number": 2, "answer": "not specified."}, {"number": 3, "answer": "c"}]), _E_NOQ2),
    ("ans-num-0", Q_PASSAGE, _ok(answers=[{"number": 0, "answer": "x"}, {"number": 1, "answer": "a"}, {"number": 2, "answer": "b"}, {"number": 3, "answer": "c"}]), _E_MISMATCH),
    ("ans-num-4", Q_PASSAGE, _ok(answers=[{"number": 1, "answer": "a"}, {"number": 2, "answer": "b"}, {"number": 4, "answer": "d"}]), _E_MISMATCH),
    ("ans-dup-num", Q_PASSAGE, _ok(answers=[{"number": 1, "answer": "a"}, {"number": 1, "answer": "b"}, {"number": 2, "answer": "c"}]), _E_MISMATCH),
    ("info-has-ans", INFO_PASSAGE, _ok(answers=[{"number": 1, "answer": "a"}]), _E_MISMATCH),
]


@pytest.mark.parametrize("case", [(p, r, m) for _, p, r, m in BAD_CASES], ids=[i for i, *_ in BAD_CASES])
async def test_unusable_reply_retried_once_then_fails(
    logs: list[str], case: tuple[Passage, httpx.Response, str]
) -> None:
    passage, bad_resp, expected = case
    good_resp = _ok(answers=GOOD_Q_ANS) if passage.questions else _ok()
    replies = [bad_resp, good_resp]
    setup_ok, _ = _setup(lambda _: replies.pop(0))
    build_ok = await open_brief_builder(_sim_settings(), setup=setup_ok, run_id=RUN_ID)
    assert (await build_ok(passage, WHO)).source_passage_id == passage.id and replies == []

    fail_calls: list[httpx.Request] = []
    setup_fail, _ = _setup(lambda r: (fail_calls.append(r), bad_resp)[1])
    build_fail = await open_brief_builder(_sim_settings(), setup=setup_fail, run_id=RUN_ID)
    with pytest.raises(ServiceFailed) as exc:
        await build_fail(passage, WHO)
    assert len(fail_calls) == 2 and str(exc.value) == expected
    joined = "\n".join(logs)
    assert all(s not in str(exc.value) and s not in joined for s in (KEY, passage.text, WHO))


async def test_real_negative_answers_are_kept() -> None:
    vals = ["No", "none", "I do not know"]
    raw = _reply(
        facts=[{"name": f"f{i}", "value": v} for i, v in enumerate(vals, 1)],
        answers=[{"number": i, "answer": v} for i, v in enumerate(vals, 1)],
    )
    setup, _ = _setup(lambda _: _chat_ok(json.dumps(raw)))
    build = await open_brief_builder(_sim_settings(), setup=setup, run_id=RUN_ID)
    brief = await build(Q_PASSAGE, WHO)
    assert [brief.facts[f"f{i}"] for i in range(1, 4)] == vals
    assert [brief.facts[q] for q in Q_PASSAGE.questions] == vals


async def test_http_401_fails_once_without_leaking(logs: list[str]) -> None:
    calls: list[httpx.Request] = []
    resp = httpx.Response(401, text=f"denied {KEY} {INFO_PASSAGE.text} {WHO}")
    setup, _ = _setup(lambda r: (calls.append(r), resp)[1])
    build = await open_brief_builder(_sim_settings(), setup=setup, run_id=RUN_ID)
    with pytest.raises(ServiceFailed) as exc:
        await build(INFO_PASSAGE, WHO)
    assert len(calls) == 1 and str(exc.value) == "OpenAI brief writer failed: HTTP 401"
    joined = "\n".join(logs)
    assert all(s not in str(exc.value) and s not in joined for s in (KEY, INFO_PASSAGE.text, WHO))


@pytest.mark.parametrize("who", ["", "   \t\n "], ids=["empty", "spaces"])
async def test_blank_who_raises_before_request(who: str) -> None:
    calls: list[httpx.Request] = []
    setup, _ = _setup(lambda r: (calls.append(r), _ok())[1])
    build = await open_brief_builder(_sim_settings(), setup=setup, run_id=RUN_ID)
    with pytest.raises(ValueError):
        await build(INFO_PASSAGE, who)
    assert calls == []


async def test_load_passages_sample_and_duplicate_id(tmp_path: Path) -> None:
    loaded = load_passages(PASSAGES_FILE)
    assert set(loaded) == {"sample-card-info", "sample-feedback-survey"}
    assert loaded["sample-card-info"].questions == [] and len(loaded["sample-feedback-survey"].questions) == 3
    dup = tmp_path / "dup.yaml"
    dup.write_text("- id: dup-42\n  text: one\n- id: dup-42\n  text: two\n", encoding="utf-8")
    with pytest.raises(ValueError, match="dup-42"):
        load_passages(dup)


@pytest.mark.parametrize(
    "raw",
    ["- id: '  '\n  text: hi\n", "- id: p1\n  text: '  '\n", "- id: p1\n  text: hi\n  questions: ['  ']\n",
     "- id: p1\n  text: hi\n  questions: ['same?', 'same?']\n",
     "- id: p1\n  text: hi\n  extra: 1\n", "id: p1\ntext: hi\n", ""],
    ids=["blank-id", "blank-text", "blank-question", "question-twice", "unknown-key", "not-a-list", "empty"],
)
async def test_load_passages_rejects_invalid(tmp_path: Path, raw: str) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text(raw, encoding="utf-8")
    with pytest.raises(ValueError):
        load_passages(path)


async def test_shipped_prompt_loads_and_is_domain_free() -> None:
    prompt = load_brief_prompt()
    assert prompt.version.strip()
    combined = f"{prompt.information}\n{prompt.questions}".lower()
    for word in ("farm", "crop", "agri", "pest", "cotton", "soil", "bank", "कापूस", "शेत", "पीक"):
        assert word not in combined


async def test_concurrent_builds_do_not_mix() -> None:
    async def _handler(req: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0)
        match = re.search(r"unique-passage-(\d{2})", json.loads(req.content)["messages"][-1]["content"])
        assert match is not None
        idx = match.group(1)
        return _ok(role=f"role-{idx}", facts=[{"name": "tag", "value": f"v-{idx}"}])

    setup, _ = _setup(_handler)
    build = await open_brief_builder(_sim_settings(), setup=setup, run_id=RUN_ID)
    passages = [Passage(id=f"p-{i:02d}", text=f"unique-passage-{i:02d}") for i in range(20)]
    briefs = await asyncio.gather(*(build(p, f"caller-{i:02d}") for i, p in enumerate(passages)))
    for i, brief in enumerate(briefs):
        assert brief.source_passage_id == f"p-{i:02d}"
        assert brief.role == f"role-{i:02d}" and brief.facts == {"tag": f"v-{i:02d}"}
