"""Blue Dots ``call_output`` provider: KKB Slim output from AI DPG logs + transcript."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from app.config import settings
from app.services.call_output.base import CallOutputNotReady, CallOutputResult
from app.services.call_output.bluedots import schema
from app.services.call_output.bluedots.llm import OutputParseError, extractor_from_settings
from app.services.call_output.bluedots.loki import fetch_call_lines
from app.services.call_output.bluedots.signals import CallSignals, extract
from app.services.call_transcript_service import try_load_turns

logger = logging.getLogger(__name__)

_SPOKEN = re.compile(r"\w", re.UNICODE)


def _as_utc(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return None


def _load_transcript(call: dict[str, Any]) -> list[dict[str, Any]]:
    return try_load_turns(call) or []


def caller_turns(turns: list[dict[str, Any]]) -> int:
    return sum(
        1 for turn in turns
        if turn.get("speaker") != "agent" and _SPOKEN.search(str(turn.get("text") or ""))
    )


def call_facts(call: dict[str, Any], signals: CallSignals, turns: list[dict[str, Any]]) -> schema.CallFacts:
    facts = schema.CallFacts(
        seeker_name=schema.seeker_name_from(call),
        input_location=schema.input_location_from(call),
        caller_turns=caller_turns(turns),
        phases=signals.phases,
    )
    for tool_call in signals.tools:
        facts.calls[tool_call.tool] = facts.calls.get(tool_call.tool, 0) + 1
        bucket = facts.successes if tool_call.ok else facts.failures
        bucket[tool_call.tool] = bucket.get(tool_call.tool, 0) + 1
    facts.under_18 = refused_as_under_18(signals)
    return facts


# Signals' answer when a number belongs to someone under 18 (box, 2026-12-02).
UNDER_18_ERROR = "U18_NOT_ALLOWED"


def refused_as_under_18(signals: CallSignals) -> bool:
    return any(
        t.tool == "fetch_profile" and not t.ok and UNDER_18_ERROR in f"{t.result or ''} {t.error or ''}"
        for t in signals.tools
    )


def _tool_for_model(call: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {"tool": call.tool, "status": "success" if call.ok else "failure"}
    if call.error:
        entry["error"] = call.error
    # Only apply_job's job_id goes to the model: it names the job applied to.
    # Other arguments carry the caller's phone, name, age and so on, which the
    # model does not need. Results are not given either: AI DPG cuts them at
    # 2,000 characters, so a job list usually lacks the jobs actually read out,
    # and the model then listed the jobs it could see instead (box, 2026-11-24).
    job_id = applied_job_id(call)
    if job_id:
        entry["arguments"] = {"job_id": job_id}
    return entry


# apply_job names the job in one of these arguments. AI DPG sends job_item_id
# (box, 2026-12-01); job_id is kept for older logs.
APPLY_JOB_ID_KEYS = ("job_item_id", "job_id")


def applied_job_id(call: Any) -> str | None:
    """The job an apply_job call applied to, or None (other tools, or not logged)."""
    if call.tool != "apply_job":
        return None
    arguments = call.arguments or {}
    for key in APPLY_JOB_ID_KEYS:
        value = arguments.get(key)
        if value not in (None, ""):
            return str(value)
    return None


def _applied_ids(signals: CallSignals, *, ok: bool) -> list[str]:
    ids: list[str] = []
    for call in signals.tools:
        job_id = applied_job_id(call)
        if job_id and call.ok == ok and job_id not in ids:
            ids.append(job_id)
    return ids


JOB_LISTS = ("jobs_recommended", "jobs_applied", "jobs_failed_to_apply")


def keep_known_job_ids(output: dict[str, Any], signals: CallSignals) -> dict[str, str]:
    """Reset any job_id that is not an apply_job call's job_id to "NA" (the model must not invent one)."""
    seen = set(_applied_ids(signals, ok=True)) | set(_applied_ids(signals, ok=False))
    sources: dict[str, str] = {}
    for name in JOB_LISTS:
        for job in output.get(name) or []:
            job_id = str(job.get("job_id") or "NA")
            if job_id != "NA" and job_id not in seen:  # exact match
                job["job_id"] = "NA"
                sources[name] = "job_id not in any tool call: reset to NA"
    return sources


def fill_applied_job_ids(output: dict[str, Any], signals: CallSignals) -> dict[str, str]:
    """Give every application its apply_job job_id, so it never depends on the model copying it.

    Jobs the model left at "NA" get the unused IDs in application order; an application the
    model did not list is added with only its job_id (and failure_reason) known.
    """
    errors = {applied_job_id(t): t.error for t in signals.tools if applied_job_id(t) and not t.ok}
    sources: dict[str, str] = {}
    for name, ok, keys in (
        ("jobs_applied", True, schema.JOB_KEYS),
        ("jobs_failed_to_apply", False, schema.FAILED_JOB_KEYS),
    ):
        ids = _applied_ids(signals, ok=ok)
        jobs = output.get(name)
        if not ids or not isinstance(jobs, list):
            continue
        listed = {str(job.get("job_id")) for job in jobs}
        unused = [job_id for job_id in ids if job_id not in listed]
        filled = 0
        for job in jobs:
            if unused and str(job.get("job_id") or "NA") == "NA":
                job["job_id"] = unused.pop(0)
                filled += 1
        for job_id in unused:
            job = {key: schema.NA for key in keys}
            job["job_id"] = job_id
            if "failure_reason" in job:
                job["failure_reason"] = errors.get(job_id) or schema.NA
            jobs.append(job)
            filled += 1
        if filled:
            sources[name] = "job_id from apply_job tool calls, in application order"
    return sources


def unanswered_output(call: dict[str, Any]) -> dict[str, Any]:
    return schema.unanswered_output(schema.seeker_name_from(call))


class BlueDotsCallOutputProvider:
    name = "bluedots"

    def unanswered_output(self, call: dict[str, Any]) -> dict[str, Any]:
        return unanswered_output(call)

    async def compute(
        self,
        call: dict[str, Any],
        agent: dict[str, Any],
        *,
        client: httpx.AsyncClient,
        now: datetime | None = None,
    ) -> CallOutputResult:
        base_url = (settings.BLUEDOTS_LOKI_URL or "").strip()
        if not base_url:
            raise RuntimeError("BLUEDOTS_LOKI_URL is not set")
        extractor = extractor_from_settings()
        current = now or datetime.now(timezone.utc)
        call_id = str(call["call_id"])
        started = _as_utc(call.get("start_time_utc")) or _as_utc(call.get("created_at")) or current
        ended = _as_utc(call.get("end_time_utc")) or current

        lines = await fetch_call_lines(
            client,
            base_url=base_url,
            selector=settings.BLUEDOTS_LOKI_SELECTOR,
            call_id=call_id,
            start=started - timedelta(minutes=2),
            end=min(current, ended + timedelta(minutes=10)),
            timeout=settings.BLUEDOTS_LOKI_TIMEOUT_SECONDS,
        )
        signals = extract(lines)
        grace = timedelta(seconds=settings.CALL_OUTPUT_LOG_GRACE_SECONDS)
        if signals.empty and current < ended + grace:
            raise CallOutputNotReady("no Agent Core log lines for this call yet")

        turns = _load_transcript(call)
        facts = call_facts(call, signals, turns)
        meta: dict[str, Any] = {
            **signals.to_dict(),
            "schema": schema.SCHEMA,
            "spec": schema.SPEC_SOURCE,
            "transcript_turns": len(turns),
            "caller_turns": facts.caller_turns,
            "log_lines": len(lines),
            "llm_model": None,
        }

        if not facts.caller_turns:
            # Picked up, but the seeker never spoke: no model call needed.
            output = schema.answered_silent_output(schema.seeker_name_from(call), under_18=facts.under_18)
            meta["sources"] = {"*": "answered, no caller speech in the transcript"}
            return CallOutputResult(output=output, signals=meta)

        if extractor is None:
            # Retried, then ``failed``; recompute once the settings are in.
            raise RuntimeError("CALL_OUTPUT_LLM_BASE_URL / CALL_OUTPUT_LLM_MODEL are not set")

        inputs = {"seeker_name": facts.seeker_name, "location": facts.input_location}
        tool_calls = [_tool_for_model(t) for t in signals.tools]
        try:
            raw = await extractor.extract(
                client, turns, inputs=inputs, tool_calls=tool_calls, phases=signals.phases
            )
        except (httpx.HTTPError, OutputParseError) as exc:
            raise CallOutputNotReady(f"output model failed: {exc}") from exc

        output, sources = schema.apply_facts(schema.normalise(raw), facts)
        sources.update(keep_known_job_ids(output, signals))
        sources.update(fill_applied_job_ids(output, signals))
        meta["sources"] = sources
        meta["llm_model"] = extractor.model
        return CallOutputResult(output=output, signals=meta)
