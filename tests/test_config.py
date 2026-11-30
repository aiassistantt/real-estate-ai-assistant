import pytest
from pydantic import ValidationError

from app.core.config import Settings

DB = "postgresql+psycopg://user:pass@localhost:5432/test"


def test_production_rejects_mock_providers() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            app_env="production",
            ai_provider="mock",
            whatsapp_provider="mock",
            database_url=DB,
            whatsapp_verify_signature=True,
        )


def test_anthropic_requires_api_key() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            app_env="local",
            ai_provider="anthropic",
            anthropic_api_key=None,
            whatsapp_provider="mock",
            database_url=DB,
        )


def test_cloud_requires_whatsapp_credentials() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            app_env="local",
            ai_provider="mock",
            whatsapp_provider="cloud",
            database_url=DB,
        )


def test_production_rejects_disabled_signature() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            app_env="production",
            ai_provider="anthropic",
            anthropic_api_key="key",
            whatsapp_provider="cloud",
            whatsapp_access_token="token",
            whatsapp_phone_number_id="123",
            whatsapp_verify_token="verify",
            whatsapp_app_secret="secret",
            whatsapp_verify_signature=False,
            database_url=DB,
        )


def test_openrouter_requires_api_key() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            app_env="local",
            ai_provider="openrouter",
            openrouter_api_key=None,
            whatsapp_provider="mock",
            database_url=DB,
        )
