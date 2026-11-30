"""Application configuration loaded from environment variables."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings.

    Every value can be supplied through an environment variable with the
    matching upper-case name (for example ``APP_ENV`` or ``DATABASE_URL``).
    A local ``.env`` file is read automatically when present.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "Real Estate AI Assistant"
    app_env: Literal["local", "staging", "production"] = "local"
    app_version: str = "0.1.0"
    debug: bool = False

    log_level: str = "INFO"

    database_url: SecretStr = Field(
        ...,
        description=(
            "SQLAlchemy database URL. Required; supplied via env or .env. "
            "Treat as a secret."
        ),
    )

    # --- AI provider -------------------------------------------------------
    ai_provider: Literal["mock", "anthropic", "openrouter"] = "mock"

    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-sonnet-4-5"
    anthropic_max_tokens: int = 700
    anthropic_timeout_seconds: float = 30.0

    openrouter_api_key: SecretStr | None = None
    openrouter_model: str = "deepseek/deepseek-v4.1-flash-1017"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_max_tokens: int = 700
    openrouter_timeout_seconds: float = 40.0
    openrouter_http_referer: str | None = None
    openrouter_app_title: str = "Real Estate AI Assistant"

    # --- WhatsApp provider -------------------------------------------------
    whatsapp_provider: Literal["mock", "cloud"] = "mock"
    whatsapp_access_token: SecretStr | None = None
    whatsapp_phone_number_id: str | None = None
    whatsapp_verify_token: SecretStr | None = None
    whatsapp_app_secret: SecretStr | None = None
    whatsapp_api_version: str = "v21.0"
    whatsapp_verify_signature: bool = True
    whatsapp_timeout_seconds: float = 15.0

    # --- Dialogue ----------------------------------------------------------
    conversation_history_limit: int = 20

    # --- Worker ------------------------------------------------------------
    worker_poll_seconds: float = 1.0
    worker_max_attempts: int = 5

    @field_validator(
        "anthropic_api_key",
        "openrouter_api_key",
        "openrouter_http_referer",
        "whatsapp_access_token",
        "whatsapp_verify_token",
        "whatsapp_app_secret",
        "whatsapp_phone_number_id",
        mode="before",
    )
    @classmethod
    def blank_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def validate_providers(self) -> "Settings":
        if self.ai_provider == "anthropic" and not self.anthropic_api_key:
            raise ValueError(
                "ANTHROPIC_API_KEY is required when AI_PROVIDER=anthropic"
            )

        if self.ai_provider == "openrouter" and not self.openrouter_api_key:
            raise ValueError(
                "OPENROUTER_API_KEY is required when AI_PROVIDER=openrouter"
            )

        if self.whatsapp_provider == "cloud":
            missing = [
                name
                for name, value in (
                    ("WHATSAPP_ACCESS_TOKEN", self.whatsapp_access_token),
                    ("WHATSAPP_PHONE_NUMBER_ID", self.whatsapp_phone_number_id),
                    ("WHATSAPP_VERIFY_TOKEN", self.whatsapp_verify_token),
                    ("WHATSAPP_APP_SECRET", self.whatsapp_app_secret),
                )
                if not value
            ]
            if missing:
                raise ValueError(
                    "Missing required WhatsApp settings: " + ", ".join(missing)
                )

        if (
            self.whatsapp_provider == "cloud"
            and not self.whatsapp_verify_signature
        ):
            raise ValueError(
                "WHATSAPP_VERIFY_SIGNATURE must stay enabled "
                "when WHATSAPP_PROVIDER=cloud"
            )

        if self.app_env == "production" and "mock" in (
            self.ai_provider,
            self.whatsapp_provider,
        ):
            raise ValueError(
                "Mock providers are not allowed in production"
            )

        return self

    @property
    def sqlalchemy_dsn(self) -> str:
        return self.database_url.get_secret_value()

    @property
    def docs_enabled(self) -> bool:
        """Keep interactive docs off in production unless debug is enabled."""
        return self.app_env != "production" or self.debug

    @property
    def anthropic_key(self) -> str | None:
        return (
            self.anthropic_api_key.get_secret_value()
            if self.anthropic_api_key
            else None
        )

    @property
    def openrouter_key(self) -> str | None:
        return (
            self.openrouter_api_key.get_secret_value()
            if self.openrouter_api_key
            else None
        )

    @property
    def whatsapp_token(self) -> str | None:
        return (
            self.whatsapp_access_token.get_secret_value()
            if self.whatsapp_access_token
            else None
        )

    @property
    def whatsapp_verify_secret(self) -> str | None:
        return (
            self.whatsapp_verify_token.get_secret_value()
            if self.whatsapp_verify_token
            else None
        )

    @property
    def whatsapp_signing_secret(self) -> str | None:
        return (
            self.whatsapp_app_secret.get_secret_value()
            if self.whatsapp_app_secret
            else None
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
