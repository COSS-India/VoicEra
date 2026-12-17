"""OpenAI catalog: retired models must not be offered."""

from apps.providers.cloud.openai.catalog import LLM_MODELS


def test_retired_openai_llm_models_not_listed():
    assert "gpt-4.1-nano" not in LLM_MODELS
    assert "gpt-3.5-turbo" not in LLM_MODELS
