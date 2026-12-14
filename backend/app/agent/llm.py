"""Model-agnostic LangChain chat model factory configured via Settings."""

from __future__ import annotations

from langchain_core.language_models.chat_models import BaseChatModel

from app.config import Settings, settings as default_settings


def get_chat_model(cfg: Settings | None = None, temperature: float = 0.0) -> BaseChatModel:
    """Instantiate the configured chat model (Google Gemini, OpenAI, or Ollama)."""
    cfg = cfg or default_settings
    provider = cfg.llm_provider

    if provider == "google":
        from langchain_google_genai import ChatGoogleGenerativeAI

        if not cfg.google_api_key:
            raise ValueError(
                "GOOGLE_API_KEY is required when LLM_PROVIDER='google'. "
                "Set it in .env or switch LLM_PROVIDER to 'openai' or 'ollama'."
            )
        return ChatGoogleGenerativeAI(
            model=cfg.llm_model,
            google_api_key=cfg.google_api_key,
            temperature=temperature,
            timeout=30,
            max_retries=4,
        )

    if provider == "openai":
        from langchain_openai import ChatOpenAI

        if not cfg.openai_api_key:
            raise ValueError(
                "OPENAI_API_KEY is required when LLM_PROVIDER='openai'."
            )
        return ChatOpenAI(
            model=cfg.llm_model,
            api_key=cfg.openai_api_key,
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
