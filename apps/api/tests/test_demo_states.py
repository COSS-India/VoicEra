"""Knowledge base v12: the caller's state is found during the call, never assumed.

Build spec ("Language and state are independent"): a call starts with national
cards only; the agent asks "Which state are you in?" once, only when the answer
differs by state; a state with no cards gets the national answer."""

from __future__ import annotations

import copy
import re
from pathlib import Path

import pytest

from app.services.demo import builder, kb
from app.services.demo import flows as fe


@pytest.fixture(scope="module")
def v12():
    return kb._bundled()


# --- loader -------------------------------------------------------------------------------------


def _sheets() -> dict[str, list[list[str]]]:
    """A tiny v12-style knowledge base: a States tab, state columns, branch rows."""
    return {
        "Templates": [
            ["template_id", "name", "job", "description", "example_uses", "q1", "q2", "q3", "records_fields", "greeting_pattern", "active", "default_flow"],
            ["T-ANSWER", "Citizen helpline", "ANSWER", "Answers questions.", "Bills", "About?", "Know?", "Language?", "topic_asked", "Hello.", "Yes", "F-ANSWER"],
        ],
        "Sectors": [
            ["sector_id", "name", "description", "example_topics", "main_helpline", "demo_state", "active", "display_order"],
            ["S-IDDOCS", "Identity documents", "Certificates.", "Caste certificate", "—", "All", "Yes", "2"],
            ["S-HEALTH", "Health", "Hospitals.", "Insurance", "108", "All", "Yes", "1"],
        ],
        "States": [
            ["state_code", "name", "language", "demo_city", "active"],
            ["IN", "All India (national)", "—", "—", "Yes"],
            ["KA", "Karnataka", "Kannada", "Bengaluru", "Yes"],
            ["TN", "Tamil Nadu", "Tamil", "Chennai", "Yes"],
        ],
        "Knowledge cards": [
            ["card_id", "sector_id", "type", "title", "who_its_for", "answer", "steps", "documents", "fee_and_time", "where_to_go", "source_link", "state", "status", "keywords"],
            ["K-IDDC-01", "S-IDDOCS", "FAQ", "Certificates in India", "Anyone", "States issue them.", "", "", "", "", "", "IN", "Verified", "caste"],
            ["K-IDDC-KA-02", "S-IDDOCS", "Service", "Certificates in Karnataka", "Residents", "Apply on Nadakacheri; helpline 080-22230282.", "", "", "", "", "", "KA", "Verified", ""],
            ["K-IDDC-TN-01", "S-IDDOCS", "Service", "Certificates in Tamil Nadu", "Residents", "Apply at e-Sevai.", "", "", "", "", "", "TN", "Partly verified", ""],
            ["K-IDDC-BR-01", "S-IDDOCS", "Service", "Certificates in Bihar", "Residents", "RTPS.", "", "", "", "", "", "BR", "Verified", ""],
        ],
        "Contacts": [
            ["contact_id", "sector_id", "name", "number_or_link", "when_to_use", "hours", "scope", "status", "state"],
            ["C-001", "ALL", "Emergency", "112", "Emergencies", "24x7", "National", "Verified", "IN"],
            ["C-002", "S-IDDOCS", "Nadakacheri", "1902", "Certificates", "Office hours", "State", "Verified", "KA"],
        ],
        "Question flows": [
            ["flow_id", "flow_name", "sector_id", "template_id", "starts_when", "step", "asks_for", "question", "answer_type", "if_answer", "then", "default_next", "state"],
            ["F-IDDC-IN-CERT", "Certificates", "S-IDDOCS", "T-ANSWER", "Asks about a certificate", "1", "state", "Which state do you live in?", "choice", "Karnataka", "→ K-IDDC-KA-02 (Certificates in Karnataka)", "end", "IN"],
            ["F-IDDC-IN-CERT", "Certificates", "S-IDDOCS", "T-ANSWER", "", "1", "state", "Which state do you live in?", "choice", "Tamil Nadu", "→ K-IDDC-TN-01 (Certificates in Tamil Nadu)", "end", "TN"],
            ["F-IDDC-IN-CERT", "Certificates", "S-IDDOCS", "T-ANSWER", "", "1", "state", "Which state do you live in?", "choice", "Other state", "Say the state revenue office issues it", "end", "IN"],
            ["F-IDDC-KA-DELAY", "Delay", "S-IDDOCS", "T-ANSWER", "Certificate is late", "1", "status", "Did you apply?", "yes_no", "No", "→ K-IDDC-KA-02 (Certificates in Karnataka)", "end", "KA"],
            ["F-IDDC-IN-BROKEN", "Broken", "S-IDDOCS", "T-ANSWER", "Never", "1", "a", "A?", "text", "", "", "step 3", "IN"],
            ["F-IDDC-IN-BROKEN", "Broken", "S-IDDOCS", "T-ANSWER", "", "3", "b", "B?", "text", "", "", "end", "IN"],
        ],
        "Demo records": [
            ["record_id", "sector_id", "template_id", "person (fictional)", "details", "date_or_ref", "what_the_agent_does", "state"],
            ["D-001", "S-IDDOCS", "T-ANSWER", "Basavaraj", "Caste certificate", "Ref KA-001", "Explains", "KA"],
        ],
        "Role cards (testing)": [
            ["role_id", "sector_id", "template_id", "you_are (shown to tester)", "try_asking", "good_call_looks_like", "state"],
            ["R-001", "S-IDDOCS", "T-ANSWER", "Lakshmi.", "Where do I apply?", "Gives Nadakacheri 080-22230282", "KA"],
        ],
        "Guardrails": [["rule_id", "applies_to", "rule", "what_the_agent_says"], ["G-01", "All", "Say AI.", "I'm an AI assistant."]],
        "Organisations": [
            ["org_id", "name", "org_type", "sector_ids", "states_served", "what_they_do", "how_to_reach", "status", "active", "cost_to_caller"],
            ["O-1", "Skill centre", "Government", "S-IDDOCS", "KA", "Training", "Visit", "Verified", "Yes", "Free"],
            ["O-2", "Old NGO", "NGO", "S-IDDOCS", "KA", "Help", "Call", "Draft – verify", "Yes", "Free"],
        ],
    }


def test_v12_tabs_load_with_the_state_gate_and_branch_rows():
    snap = kb.build_snapshot(kb.read_kb_sheets(_sheets()))
    assert list(snap["states"]) == ["IN", "KA", "TN"] and list(snap["sectors"]) == ["S-HEALTH", "S-IDDOCS"]  # display_order
    assert set(snap["cards"]) == {"K-IDDC-01", "K-IDDC-KA-02", "K-IDDC-TN-01"}  # BR isn't one of the states
    assert any("K-IDDC-BR-01 (state 'BR')" in line for line in snap["report"]["left_out"])
    assert set(snap["organisations"]) == {"O-1"} and snap["organisations"]["O-1"]["states_served"] == ["KA"]
    step = snap["flows"]["F-IDDC-IN-CERT"]["steps"][0]
    assert [b["if_answer"] for b in step["branches"]] == ["Karnataka", "Tamil Nadu", "Other state"]
    assert step["branches"][0]["then"]["cards"] == ["K-IDDC-KA-02"]  # a v12 state card id is a link
    assert snap["flows"]["F-IDDC-IN-CERT"]["state"] == "IN" and snap["flows"]["F-IDDC-KA-DELAY"]["state"] == "KA"
    # A broken flow is left out and reported; the rest still loads.
    assert "F-IDDC-IN-BROKEN" not in snap["flows"] and any("F-IDDC-IN-BROKEN" in line for line in snap["report"]["left_out"])
    # The templates' default flow comes from the built-in copy when the workbook has none.
    assert snap["flows"]["F-ANSWER"]["steps"][0]["asks_for"] == "topic"
    assert any("F-ANSWER isn't in the workbook" in n for n in snap["report"]["notes"])


def test_published_helplines_may_be_quoted_but_other_numbers_block_the_load():
    kb.build_snapshot(kb.read_kb_sheets(_sheets()))  # 080-22230282 is on a loaded card
    sheets = _sheets()
    sheets["Role cards (testing)"][1][5] = "Gives 9845012345"
    with pytest.raises(kb.KnowledgeBaseError, match="R-001: looks like a real phone"):
        kb.build_snapshot(kb.read_kb_sheets(sheets))


def test_a_folder_of_workbooks_is_merged_by_tab(monkeypatch, tmp_path: Path):
    for name in ("00 Shared.xlsx", "01 Health.xlsx", "~$01 Health.xlsx"):
        (tmp_path / name).write_bytes(b"")
    sheets = _sheets()
    shared = {k: sheets[k] for k in ("Templates", "Sectors", "States", "Guardrails")}
    sector = {k: v for k, v in sheets.items() if k not in shared}
    sector["Knowledge cards"] = [sheets["Knowledge cards"][0] + ["city"]] + [r + [""] for r in sheets["Knowledge cards"][1:]]
    books = {"00 Shared.xlsx": shared, "01 Health.xlsx": sector}
    monkeypatch.setattr(kb, "read_workbook", lambda p: books[Path(p).name])
    merged = kb.read_kb(tmp_path)
    assert "Knowledge" in merged and "Role cards" in merged and "Knowledge cards" not in merged
    assert merged["Knowledge"][0][-1] == "city" and len(merged["Knowledge"]) == 5
    assert kb._source_name(tmp_path) == f"{tmp_path.name} (2 workbooks)"
    assert kb.build_snapshot(merged)["states"]


# --- states -----------------------------------------------------------------------------------------


def test_places_resolve_to_a_state_or_stay_words(v12):
    assert builder.resolve_state(v12, "KA") == ("KA", None)
    assert builder.resolve_state(v12, "I live in Bengaluru") == ("KA", None)
    assert builder.resolve_state(v12, "uttar pradesh") == ("UP", None)
    assert builder.resolve_state(v12, "Bihar") == (None, "Bihar")
    assert builder.resolve_state(v12, "IN") == (None, None) and builder.resolve_state(v12, "") == (None, None)


def _ctx(snap, template_id="T-ANSWER", sector_id="S-IDDOCS"):
    config = builder.assemble(snap, {"template_id": template_id, "sector_id": sector_id, "language": "hi"})
    return config, builder.flow_ctx(snap, config)


def test_a_hindi_call_starts_with_national_cards_and_no_state(v12):
    config, _ = _ctx(v12)
    assert config["caller_state"] is None  # never assumed from the language
    _, state_text = builder.initial_state_text(v12, config, "Hello.")
    prompt = builder.system_prompt(v12, config, "Hello.", state_text)
    assert "Caller's state: <caller_state>not known yet</caller_state>" in prompt
    cards = prompt.split("## Organisations")[0].split("## Knowledge cards")[1]
    ids = re.findall(r"^(K-[A-Z]+(?:-[A-Z]{2})?-\d+) · ", cards, re.M)
    assert len(ids) >= 10 and all(builder.row_state(v12["cards"][c]) == "IN" for c in ids)
    assert "Never assume the caller's state from their language" in prompt
    assert "State codes: KA Karnataka, TN Tamil Nadu, TS Telangana, MH Maharashtra, UP Uttar Pradesh, DL Delhi, IN national" in prompt
    assert "मैं समझ गई" in prompt  # the Hindi feminine-voice example


def test_branches_pick_the_callers_state_and_set_it(v12):
    snap = kb.build_snapshot(kb.read_kb_sheets(_sheets()))
    config, ctx = _ctx(snap)
    state = fe.new_state("F-ANSWER")
    with pytest.raises(fe.FlowError, match="only for callers in Karnataka"):
        fe.start_flow(ctx, state, "F-IDDC-KA-DELAY")
    fe.start_flow(ctx, state, "F-IDDC-IN-CERT")
    out = fe.record_slot(ctx, state, "state", "Tamil Nadu", True)
    assert [c["card_id"] for c in out["cards"]] == ["K-IDDC-TN-01"] and state["caller_state"] == "TN"
    assert "Caller's state: Tamil Nadu (TN)" in fe.state_block(ctx, state)
    with pytest.raises(fe.FlowError, match="this caller is in Tamil Nadu"):
        fe.start_flow(ctx, state, "F-IDDC-KA-DELAY")


def test_an_unknown_state_gets_the_catch_all_branch_and_national_answers(v12):
    snap = kb.build_snapshot(kb.read_kb_sheets(_sheets()))
    _, ctx = _ctx(snap)
    state = fe.new_state("F-ANSWER")
    fe.start_flow(ctx, state, "F-IDDC-IN-CERT")
    out = fe.record_slot(ctx, state, "state", "Bihar", True)
    assert "state revenue office" in out["say"] and state["caller_state"] is None and state["caller_state_other"] == "Bihar"
    block = fe.state_block(ctx, state)
    assert "Caller's state: Bihar. There are no cards for it yet: give the national answer" in block
    assert fe.caller_state_text(ctx, state) == "Bihar (no cards for this state yet: give national answers)"


def test_find_help_nearby_lists_organisations_by_state(v12):
    config, ctx = _ctx(v12, "T-CONNECT", "S-LABOUR")
    assert len(config["org_ids"]) == 12 and config["flows"][0] == "F-CONNECT"
    _, state_text = builder.initial_state_text(v12, config, "Hello.")
    prompt = builder.system_prompt(v12, config, "Hello.", state_text)
    assert "# Task: connect the caller to help nearby" in prompt and "Name only organisations from the Organisations list for the caller's state." in prompt
    orgs = prompt.split("## Organisations you may suggest")[1].split("## Contacts")[0]
    assert orgs.count("\n") >= 12 and "\nKA · " in orgs and "\nDL · " in orgs
    shown = builder.sources(v12, "T-CONNECT", "S-LABOUR")["organisations"]
    assert len(shown) == 12 and {"DL"} == set(next(o for o in shown if o["org_id"] == "O-LABO-DL-01")["states_served"])
    state = fe.new_state("F-CONNECT")
    fe.set_caller_state(ctx, state, "Delhi")
    block = fe.state_block(ctx, state)
    assert "Organisations in Delhi: " in block and "Organisations in Delhi: none" not in block


def test_an_outbound_demo_takes_its_state_from_the_record(v12):
    config = builder.assemble(v12, {"template_id": "T-REMIND", "sector_id": "S-HEALTH", "language": "kn"})
    record = v12["demo_records"][config["demo_record_id"]]
    assert config["caller_state"] == builder.row_state(record) == "KA"
    _, state_text = builder.initial_state_text(v12, config, "Hello.")
    prompt = builder.system_prompt(v12, config, "Hello.", state_text)
    assert "Caller's state: <caller_state>Karnataka (KA)</caller_state>" in prompt and "Caller's state: Karnataka (KA)" in state_text


def test_the_router_knows_the_states(v12):
    prompt = builder.router_prompt(v12, "Warn people in Lucknow about power cuts")
    assert '"code": "UP"' in prompt and "{{" not in prompt and "S-CIVIC" in prompt
    route = builder._validated_route(v12, {"template_id": "T-INFORM", "sector_id": "S-CIVIC", "state": "UP", "ask_next": "q2"}, "x")
    assert route["state"] == "UP"
    assert builder._validated_route(v12, {"template_id": "T-INFORM", "state": "BR"}, "x")["state"] is None


def test_the_snapshot_is_not_mutated_by_calls(v12):
    before = copy.deepcopy(v12["flows"]["F-IDDC-IN-CERT"])
    _, ctx = _ctx(v12)
    state = fe.new_state("F-ANSWER")
    fe.start_flow(ctx, state, "F-IDDC-IN-CERT")
    fe.record_slot(ctx, state, state["log"][-1] and fe.step_view(ctx, "F-IDDC-IN-CERT", 1)["asks_for"], "Karnataka", True)
    assert v12["flows"]["F-IDDC-IN-CERT"] == before


def test_the_topic_picks_the_matching_sample_case(v12):
    polio = builder.demo_record(v12, "T-REMIND", "S-HEALTH", "Call parents about their baby's polio drops")
    assert "Polio" in polio["details"]
    assert builder.demo_record(v12, "T-REMIND", "S-HEALTH")["details"] == "Measles-rubella first dose due"  # no topic: the first
    shown = builder.sources(v12, "T-REMIND", "S-HEALTH", "remind parents about polio drops")
    assert "Polio" in shown["reminder"]
    config = builder.assemble(v12, {"template_id": "T-REMIND", "sector_id": "S-HEALTH", "language": "kn", "topic": "polio drops"})
    assert "Polio" in config["options"]["reminder"]


# --- Suggested documents ------------------------------------------------------------------------


def _suggested(snap, template_id, sector_id, topic=""):
    return builder.sources(snap, template_id, sector_id, topic)["cards"]["suggested"]


def test_suggested_cards_are_led_by_the_ones_the_call_needs(v12):
    assert _suggested(v12, "T-RESOLVE", "S-POLICE")[0] == "K-POLI-02"  # cyber fraud, in its own flow
    polio = _suggested(v12, "T-INFORM", "S-HEALTH", "polio drops")
    assert "Polio" in v12["cards"][polio[0]]["title"]
    titles = [v12["cards"][c]["title"] for c in _suggested(v12, "T-RESOLVE", "S-HEALTH")]
    assert "Complain about a Delhi government health facility" in titles  # a Service, but about complaints


def test_every_use_case_but_the_helpline_suggests_some_of_a_sectors_cards(v12):
    types = {c["type"] for c in v12["cards"].values()}
    assert {t for ts in builder.SUGGESTED_TYPES.values() for t in ts} <= types
    for template_id in v12["templates"]:
        for sector_id in v12["sectors"]:
            suggested, cards = _suggested(v12, template_id, sector_id), builder.cards_for(v12, sector_id)
            if template_id == "T-ANSWER":
                assert suggested == []
            else:
                assert len(suggested) == len(set(suggested)) and set(suggested) < set(cards) and suggested, (template_id, sector_id)


# --- Guides: several services -------------------------------------------------------------------


def _guide_services(snap, sector_id="S-CIVIC"):
    return [c["card_id"] for c in builder.sources(snap, "T-GUIDE", sector_id)["services"]]


def test_a_guide_can_walk_people_through_several_services(v12):
    services = _guide_services(v12)[:3]
    config = builder.assemble(v12, {"template_id": "T-GUIDE", "sector_id": "S-CIVIC", "language": "en", "service_card_ids": services})
    assert config["options"]["service_card_ids"] == services
    assert config["options"]["service_card_id"] is None
    assert all(c in config["card_ids"] for c in services)
    # The greeting names the sector's services, not one of them.
    assert config["values"]["service"] == "civic services"
    prompt = builder.system_prompt(v12, config, "Hello.", "")
    assert "set this agent up for 3 services" in prompt
    assert all(v12["cards"][c]["title"] in prompt for c in services)
    assert "Ask which one the caller needs" in prompt


def test_select_all_services_and_one_service_still_work(v12):
    every = _guide_services(v12)
    config = builder.assemble(v12, {"template_id": "T-GUIDE", "sector_id": "S-CIVIC", "language": "en", "service_card_ids": every})
    assert all(c in config["card_ids"] for c in every)
    # One service (and older saved agents that send only service_card_id): the greeting names it.
    one = builder.assemble(v12, {"template_id": "T-GUIDE", "sector_id": "S-CIVIC", "language": "en", "service_card_id": every[1]})
    assert one["options"]["service_card_id"] == every[1]
    assert one["options"]["service_card_ids"] == [every[1]]
    assert "set this agent up for: " in builder.system_prompt(v12, one, "Hello.", "")


def test_a_service_from_another_sector_is_refused(v12):
    other = _guide_services(v12, "S-HEALTH")[0]
    with pytest.raises(builder.BuildError):
        builder.assemble(v12, {"template_id": "T-GUIDE", "sector_id": "S-CIVIC", "language": "en", "service_card_ids": [other]})


def test_every_job_and_topic_gets_the_state_rule(v12):
    """The rule for all agents: never assume the state from the language, answer
    national questions straight away, ask "Which state are you in?" once only when
    the answer differs, and give the national answer for a state not covered."""
    inbound = {"T-ANSWER", "T-GUIDE", "T-CONNECT"}
    checked = 0
    for t in v12["templates"].values():
        if t.get("active", "Yes") != "Yes":
            continue
        for sid, s in v12["sectors"].items():
            if s.get("active", "Yes") != "Yes":
                continue
            try:
                config = builder.assemble(v12, {"template_id": t["template_id"], "sector_id": sid, "language": "hi"})
            except builder.BuildError:
                continue  # an outbound job with no sample case for this topic
            _, state_text = builder.initial_state_text(v12, config, "Hello.")
            prompt = builder.system_prompt(v12, config, "Hello.", state_text)
            assert "Never assume the caller's state from their language. Answer national questions straight away." in prompt
            assert 'ask once: "Which state are you in?"' in prompt
            assert "give the national answer and say you don't have that state's details yet" in prompt
            if t["template_id"] in inbound:
                assert "<caller_state>not known yet</caller_state>" in prompt, (t["template_id"], sid)
            checked += 1
    assert checked >= 3 * 14
