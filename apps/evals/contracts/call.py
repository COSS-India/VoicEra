"""TestCall: one placed call and its files. FrameLogLine: one line of ``frames.jsonl``."""

from __future__ import annotations

from typing import ClassVar, Literal

from apps.evals.contracts.common import (
    SCHEMA_VERSION,
    CallerMode,
    ConditionTag,
    ContractModel,
)


class TestCall(ContractModel):
    """One call placed against a target."""

    __test__: ClassVar[bool] = False  # not a pytest class

    schema_version: str = SCHEMA_VERSION
    call_ref: str
    """The eval agent's own id for the call."""
    call_id: str | None
    """The target's own id for the call (S1-R2)."""
    run_id: str
    scenario_id: str
    scenario_version: str
    target_id: str
    caller_mode: CallerMode
    condition: ConditionTag
    concurrency_level: int | None = None
    status: Literal["valid", "invalid"]
    """Whether the call is usable for scoring (S1-R8)."""
    end_reason: Literal[
        "scenario_end",
        "caller_ended",
        "max_turns",
        "bot_ended",
        "timeout",
        "error",
    ]
    """Who ended the call: ``scenario_end`` = the script was played to the end;
    ``caller_ended`` = our simulated caller hung up, satisfied or not;
    ``max_turns`` = the simulated caller used all its turns; ``bot_ended`` = the
    target hung up; ``timeout`` = the call hit its time limit; ``error`` = the
    call failed. None of them says whether the agent did well."""
    error: str | None = None
    """Short cause when the call failed or a recording could not be saved,
    else None. Never holds a token, a URL or raw exception text (X-R19)."""
    files: dict[str, str]
    """Name to file. Names are ``caller_track.wav``, ``bot_track.wav``,
    ``frames.jsonl``, ``server_transcript``, ``server_metrics``,
    ``server_recording`` and ``simulated_texts``."""
    simulated: dict | None = None
    """LLM model id, prompt version, temperature and ``goal_met`` of a
    simulated caller (S1-R18); ``goal_met`` is the caller's own opinion, not a
    pass, and None when the call broke before the caller decided to end."""


class FrameLogLine(ContractModel):
    """One line of ``frames.jsonl``. Times are seconds from one monotonic clock
    (S1-R5)."""

    seq: int
    t: float
    dir: Literal["sent", "recv"]
    type: str
    samples: int | None = None
    rate: int | None = None
    speech: bool | None = None
    text: str | None = None
