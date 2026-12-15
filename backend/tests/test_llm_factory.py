"""Tests for model-agnostic LLM factory including NVIDIA NIM support."""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.agent.llm import _extract_json_block, get_chat_model
from app.agent.state import SQLGenerationOutput
from app.config import Settings


def test_nvidia_nim_factory_and_byok_override() -> None:
    cfg_missing = Settings(llm_provider="nvidia", llm_model="meta/llama-3.3-70b-instruct", nvidia_api_key=None)
    with pytest.raises(ValueError, match="NVIDIA_API_KEY"):
        get_chat_model(cfg_missing)

    model = get_chat_model(cfg_missing, api_key_override="nvapi-test-key")
    assert getattr(model, "openai_api_base", None) == "https://integrate.api.nvidia.com/v1"
    assert getattr(model, "model_name", None) == "meta/llama-3.3-70b-instruct"


def test_nvidia_nim_structured_output_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = Settings(
        llm_provider="nvidia",
        llm_model="qwen/qwen2.5-coder-32b-instruct",
        nvidia_api_key="nvapi-test-key",
    )
    model = get_chat_model(cfg)

    def fake_parent_with_structured(self, schema, **kwargs):
        class _FailTools:
            def invoke(self, messages, config=None):
                raise RuntimeError("400 BadRequest: tool_choice is not supported by this NIM model")

        return _FailTools()

    def fake_invoke(self, messages, config=None):
        return AIMessage(
            content='```json\n{"sql_query": "SELECT COUNT(*) AS cnt FROM orders", "sql_reasoning": "Count orders"}\n```'
        )

    monkeypatch.setattr(type(model).__mro__[1], "with_structured_output", fake_parent_with_structured)
    monkeypatch.setattr(type(model), "invoke", fake_invoke)

    runnable = model.with_structured_output(SQLGenerationOutput)
    result = runnable.invoke([HumanMessage(content="Count orders")])
    assert isinstance(result, SQLGenerationOutput)
    assert result.sql_query == "SELECT COUNT(*) AS cnt FROM orders"
    assert _extract_json_block('prefix {"a": 1} suffix') == '{"a": 1}'
