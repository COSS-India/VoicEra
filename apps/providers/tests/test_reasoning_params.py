from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from apps.providers.one_shot_llm import call_openai_compatible
from apps.providers.reasoning_params import apply_reasoning_params
from apps.providers.registry import llm_settings
from apps.runtime.services.language_switch.settings import _mapping_for_kind


def test_listed_model_rewritten():
    out = apply_reasoning_params("gpt-5-mini", {"model": "gpt-5-mini", "temperature": 0.3, "top_p": 0.9, "max_tokens": 50})
    assert out == {"model": "gpt-5-mini", "max_completion_tokens": 50, "reasoning_effort": "minimal"}


@pytest.mark.parametrize("model", ["gpt-4.1", "llama-3.1-8b-instant", "openai/gpt-5"])
def test_other_models_unchanged(model):
    params = {"model": model, "temperature": 0.3, "max_tokens": 50}
    assert apply_reasoning_params(model, dict(params)) == params


def test_llm_settings_nests_extra():
    cfg = SimpleNamespace(model="gpt-5", temperature=0.3, max_tokens=80)
    assert llm_settings(cfg) == {
        "model": "gpt-5",
        "max_completion_tokens": 80,
        "extra": {"reasoning_effort": "minimal"},
    }


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("gpt-5-nano", {"max_completion_tokens": 7, "reasoning_effort": "minimal"}),
        ("gpt-4.1", {"temperature": 0.1, "max_tokens": 7}),
    ],
)
def test_one_shot_kwargs(model, expected):
    client = MagicMock()
    client.chat.completions.create.return_value.choices = [
        SimpleNamespace(message=SimpleNamespace(content="ok"), finish_reason="stop")
    ]
    with patch("apps.providers.one_shot_llm.OpenAI", return_value=client):
        call_openai_compatible("k", None, model, [{"role": "user", "content": "hi"}], max_tokens=7)
    kwargs = client.chat.completions.create.call_args.kwargs
    assert kwargs == {"model": model, "messages": [{"role": "user", "content": "hi"}], **expected}


def test_language_switch_mapping():
    config = {"model": "gpt-5", "temperature": 0.2, "top_p": 1, "max_tokens": 30}
    assert _mapping_for_kind("llm", config) == {
        "model": "gpt-5",
        "max_completion_tokens": 30,
        "reasoning_effort": "minimal",
    }
