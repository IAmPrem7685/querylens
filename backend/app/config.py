"""Application settings loaded from environment variables."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Central configuration for QueryLens backend."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llm_provider: Literal["google", "openai", "ollama", "nvidia"] = "google"
    llm_model: str = "gemini-3.5-flash-lite"

    google_api_key: str | None = None
    openai_api_key: str | None = None
    ollama_base_url: str = "http://localhost:11434"
    nvidia_api_key: str | None = None
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"

    sql_query_timeout_seconds: int = Field(default=10, ge=1, le=120)
    sql_default_limit: int = Field(default=5000, ge=1, le=50000)
    max_agent_retries: int = Field(default=3, ge=1, le=5)

    max_upload_size_mb: int = Field(default=50, ge=1, le=500)
    session_ttl_minutes: int = Field(default=60, ge=5)
    rate_limit_enabled: bool = True
    rate_limit_requests_per_hour: int = Field(default=15, ge=1, le=10000)
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    sample_data_dir: Path = Field(
        default_factory=lambda: Path(__file__).resolve().parents[2] / "sample_data"
    )

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def resolved_sample_data_dir(self) -> Path:
        if self.sample_data_dir.exists():
            return self.sample_data_dir
        repo_default = Path(__file__).resolve().parents[2] / "sample_data"
        if repo_default.exists():
            return repo_default
        return self.sample_data_dir


settings = Settings()
