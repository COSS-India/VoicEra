"""gpt-5 models reject temperature/max_tokens; other models are untouched."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from apps.providers.one_shot_llm import call_openai_compatible
from apps.providers.reasoning_params import apply_reasoning_params
from apps.providers.registry import llm_settings
from apps.runtime.services.language_switch.settings import _mapping_for_kind


@pytest.mark.parametrize("model", ["gpt-5-mini", "openai/gpt-5"])
def test_gpt5_params_rewritten(model):
    out = apply_reasoning_params(model, {"temperature": 0, "top_p": 1, "max_tokens": 150})
    assert out.pop("reasoning_effort", None) == ("minimal" if model == "gpt-5-mini" else None)
    assert out == {"max_completion_tokens": 150}


def test_minimal_effort_only_for_direct_gpt5():
    assert apply_reasoning_params("gpt-5-mini", {})["reasoning_effort"] == "minimal"
    assert "reasoning_effort" not in apply_reasoning_params("openai/gpt-5-mini", {})
    assert "reasoning_effort" not in apply_reasoning_params("llama-3.1-8b-instant", {})


def test_nest_extra():
    out = apply_reasoning_params("gpt-5", {"max_tokens": 5}, nest_extra=True)
    assert out == {"max_completion_tokens": 5, "extra": {"reasoning_effort": "minimal"}}


def test_non_gpt5_unchanged():
    params = {"temperature": 0, "max_tokens": 150}
    assert apply_reasoning_params("llama-3.1-8b-instant", params) == params


def test_llm_settings_gpt5():
    cfg = SimpleNamespace(model="gpt-5-nano", temperature=0.0, max_tokens=150)
    assert llm_settings(cfg) == {
        "model": "gpt-5-nano",
        "max_completion_tokens": 150,
        "extra": {"reasoning_effort": "minimal"},
    }


def test_llm_settings_other_model():
    cfg = SimpleNamespace(model="gpt-4o", temperature=0.3, max_tokens=150)
    assert llm_settings(cfg) == {"model": "gpt-4o", "temperature": 0.3, "max_tokens": 150}


def test_language_switch_mapping_gpt5():
    cfg = {"model": "gpt-5-mini", "temperature": 0, "max_tokens": 99}
    assert _mapping_for_kind("llm", cfg) == {
        "model": "gpt-5-mini",
        "max_completion_tokens": 99,
        "reasoning_effort": "minimal",
    }


def _call(model, max_tokens):
    client = MagicMock()
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="ok"), finish_reason="stop")]
    )
    with patch("apps.providers.one_shot_llm.OpenAI", return_value=client):
        call_openai_compatible("k", None, model, [{"role": "user", "content": "hi"}], max_tokens=max_tokens)
    return client.chat.completions.create.call_args.kwargs


def test_one_shot_gpt5_kwargs():
    kw = _call("gpt-5-nano", 50)
    assert "temperature" not in kw and "max_tokens" not in kw
    assert kw["max_completion_tokens"] == 50
    assert kw["reasoning_effort"] == "minimal"
    assert "max_completion_tokens" not in _call("gpt-5-nano", None)


def test_one_shot_other_model_kwargs():
    kw = _call("llama-3.1-8b-instant", 50)
    assert kw["temperature"] == 0.1 and kw["max_tokens"] == 50
    assert "reasoning_effort" not in kw


def test_language_switch_mapping_becomes_pipecat_extra():
    from pipecat.services.openai.base_llm import OpenAILLMSettings

    delta = OpenAILLMSettings.from_mapping(_mapping_for_kind("llm", {"model": "gpt-5-mini", "max_tokens": 9}))
    assert delta.extra == {"reasoning_effort": "minimal"}
    assert delta.max_completion_tokens == 9
