"""Model-agnostic LangChain chat model factory configured via Settings."""

from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableLambda
from pydantic import BaseModel

from app.config import Settings, settings as default_settings


def _extract_json_block(text: str) -> str:
    cleaned = text.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if fence_match:
        return fence_match.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned


def _build_nvidia_chat_model(
    model_name: str,
    api_key: str,
    base_url: str,
    temperature: float,
) -> BaseChatModel:
    from langchain_openai import ChatOpenAI

    class NvidiaNimChatModel(ChatOpenAI):
        """OpenAI-compatible NVIDIA NIM client with resilient structured output handling."""

        def with_structured_output(self, schema: Any, **kwargs: Any) -> Any:
            method = kwargs.pop("method", "function_calling")
            primary = super().with_structured_output(schema, method=method, **kwargs)
            base_llm = self

            def _invoke_with_fallback(messages: Any, config: Any = None) -> Any:
                try:
                    return primary.invoke(messages, config=config)
                except Exception as exc:
                    err_low = str(exc).lower()
                    # Fall back to JSON-schema-guided prompting if a NIM model lacks tool calling.
                    if (
                        "tool" not in err_low
                        and "function" not in err_low
                        and "json_schema" not in err_low
                        and "none" not in err_low
                        and "validation" not in err_low
                    ):
                        raise
                    if not (isinstance(schema, type) and issubclass(schema, BaseModel)):
                        raise
                    schema_json = json.dumps(schema.model_json_schema())
                    augmented = list(messages) + [
                        HumanMessage(
                            content=(
                                "Return ONLY a valid JSON object matching this JSON schema "
                                f"(no markdown, no extra text):\n{schema_json}"
                            )
                        )
                    ]
                    raw_resp = base_llm.invoke(augmented, config=config)
                    content = getattr(raw_resp, "content", raw_resp)
                    if isinstance(content, list):
                        content = " ".join(
                            p.get("text", "") for p in content if isinstance(p, dict)
                        )
                    return schema.model_validate_json(_extract_json_block(str(content)))

            return RunnableLambda(_invoke_with_fallback)

    return NvidiaNimChatModel(
        model=model_name,
        api_key=api_key,
        base_url=base_url,
        temperature=temperature,
        timeout=45,
        max_retries=3,
    )


def get_chat_model(
    cfg: Settings | None = None,
    temperature: float = 0.0,
    api_key_override: str | None = None,
) -> BaseChatModel:
    """Instantiate the configured chat model (Google Gemini, OpenAI, Ollama, or NVIDIA NIM)."""
    cfg = cfg or default_settings
    provider = cfg.llm_provider

    if provider == "google":
        from langchain_google_genai import ChatGoogleGenerativeAI

        api_key = (api_key_override or "").strip() or cfg.google_api_key
        if not api_key:
            raise ValueError(
                "GOOGLE_API_KEY is required when LLM_PROVIDER='google'. "
                "Set it in .env or provide X-LLM-API-Key header."
            )
        return ChatGoogleGenerativeAI(
            model=cfg.llm_model,
            google_api_key=api_key,
            temperature=temperature,
            timeout=30,
            max_retries=4,
        )

    if provider == "openai":
        from langchain_openai import ChatOpenAI

        api_key = (api_key_override or "").strip() or cfg.openai_api_key
        if not api_key:
            raise ValueError(
                "OPENAI_API_KEY is required when LLM_PROVIDER='openai'."
            )
        return ChatOpenAI(
            model=cfg.llm_model,
            api_key=api_key,
            temperature=temperature,
        )

    if provider == "nvidia":
        api_key = (api_key_override or "").strip() or cfg.nvidia_api_key
        if not api_key:
            raise ValueError(
                "NVIDIA_API_KEY is required when LLM_PROVIDER='nvidia'. "
                "Set it in .env or provide X-LLM-API-Key header."
            )
        return _build_nvidia_chat_model(
            model_name=cfg.llm_model,
            api_key=api_key,
            base_url=cfg.nvidia_base_url,
            temperature=temperature,
        )

    if provider == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(
            model=cfg.llm_model,
            base_url=cfg.ollama_base_url,
            temperature=temperature,
        )

    raise ValueError(f"Unsupported LLM provider: {provider}")
