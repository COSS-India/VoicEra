"""OpenAI catalog: retired models must not be offered."""

from apps.providers.cloud.openai.catalog import DEFAULT_LLM_MODEL, LLM_MODELS


def test_retired_openai_llm_models_not_listed():
    assert "gpt-4.1-nano" not in LLM_MODELS
    assert "gpt-3.5-turbo" not in LLM_MODELS


def test_gpt4_models_removed_and_default_is_cheapest_gpt5():
    assert "gpt-4.1" not in LLM_MODELS
    assert "gpt-4.1-mini" not in LLM_MODELS
    assert DEFAULT_LLM_MODEL == "gpt-5-nano"
