"""Application configuration loaded from environment variables and .env."""

from __future__ import annotations

from functools import lru_cache
from zoneinfo import ZoneInfo

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed runtime settings validated via pydantic-settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    BOT_TOKEN: SecretStr
    ADMIN_ID: int
    GEMINI_API_KEY: SecretStr
    GEMINI_MODEL: str = "gemini-3.8-flash"
    GEMINI_TIMEOUT_SECONDS: int = Field(default=45, ge=5, le=300)

    GROQ_API_KEY: SecretStr | None = None
    GROQ_MODEL: str = "qwen/qwen3.8-27b"
    GROQ_TIMEOUT_SECONDS: int = Field(default=30, ge=5, le=300)

    OPENROUTER_API_KEY: SecretStr | None = None
    OPENROUTER_MODEL: str = "openrouter/free"
    OPENROUTER_TIMEOUT_SECONDS: int = Field(default=45, ge=5, le=300)

    TAVILY_API_KEY: SecretStr
    SUPABASE_URL: str
    SUPABASE_KEY: SecretStr

    SCHEDULER_POLL_INTERVAL_SECONDS: int = Field(default=30, ge=5, le=3600)
    TIMEZONE: str = "Asia/Tashkent"
    LOG_LEVEL: str = "INFO"

    @field_validator("GROQ_API_KEY", "OPENROUTER_API_KEY", mode="before")
    @classmethod
    def _empty_secret_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("SUPABASE_URL")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.strip().rstrip("/")

    @field_validator("TIMEZONE")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        ZoneInfo(value)
        return value

    @property
    def tz(self) -> ZoneInfo:
        """Return the configured ZoneInfo object (defaults to Asia/Tashkent)."""
        return ZoneInfo(self.TIMEZONE)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
