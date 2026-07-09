from __future__ import annotations

import secrets
from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    openai_api_key: SecretStr = Field(default=SecretStr(""))
    openai_model: str = "gpt-4o-mini"

    alegra_email: str = ""
    alegra_token: SecretStr = Field(default=SecretStr(""))
    alegra_api_base_url: str = "https://api.alegra.com/api/v1"
    alegra_country: str = "CO"

    # Firma de cookies de sesión de acceso. Genera uno fuerte en producción.
    secret_key: SecretStr = Field(default=SecretStr(""))

    # Si se define, la app exige este token para entrar (login / header).
    app_access_token: SecretStr = Field(default=SecretStr(""))

    app_name: str = "Alegra Cofounder"
    approval_required: bool = True
    environment: str = "production"  # development | production

    # Rate limit simple en memoria (por IP)
    rate_limit_per_minute: int = 60

    database_url: str = "sqlite:///./alegra_cofounder.db"

    port: int = 8000
    host: str = "0.0.0.0"

    @field_validator("alegra_email", mode="before")
    @classmethod
    def strip_email(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @property
    def alegra_configured(self) -> bool:
        return bool(self.alegra_email and self.alegra_token.get_secret_value())

    @property
    def openai_configured(self) -> bool:
        return bool(self.openai_api_key.get_secret_value())

    @property
    def access_protection_enabled(self) -> bool:
        return bool(self.app_access_token.get_secret_value())

    @property
    def is_production(self) -> bool:
        return self.environment.lower() not in {"development", "dev", "local"}

    def resolved_secret_key(self) -> str:
        """Clave para firmar cookies. Nunca se expone al cliente."""
        value = self.secret_key.get_secret_value().strip()
        if value:
            return value
        # Solo para desarrollo local sin SECRET_KEY; en prod exige configuración.
        if self.is_production and self.access_protection_enabled:
            raise RuntimeError(
                "SECRET_KEY es obligatorio cuando APP_ACCESS_TOKEN está activo en producción."
            )
        # Ephemeral: no persiste entre reinicios (aceptable solo en dev).
        return secrets.token_urlsafe(48)

    @property
    def sqlalchemy_url(self) -> str:
        url = self.database_url
        if url.startswith("postgres://"):
            return url.replace("postgres://", "postgresql://", 1)
        return url

    def openai_key(self) -> str:
        return self.openai_api_key.get_secret_value()

    def alegra_token_value(self) -> str:
        return self.alegra_token.get_secret_value()

    def access_token_value(self) -> str:
        return self.app_access_token.get_secret_value()


@lru_cache
def get_settings() -> Settings:
    return Settings()
