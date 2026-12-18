from __future__ import annotations

import os
import secrets
from functools import lru_cache
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "ScholarScout"
    app_version: str = "0.3.0"
    environment: str = "local"  # local | production

    # Database: defaults to local SQLite so local execution needs zero cloud config
    database_url: str = "sqlite:///./scholarscout.db"

    # Security & Auth
    jwt_secret_key: str = secrets.token_urlsafe(32)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60 * 24 * 7  # 7 days
    auth_required: bool = False  # Enforced automatically when ENVIRONMENT=production unless explicitly overridden
    cors_origins: str = "*"

    @model_validator(mode="after")
    def _enforce_prod_auth_default(self) -> "Settings":
        if "AUTH_REQUIRED" not in os.environ and (self.environment or "").strip().lower() == "production":
            self.auth_required = True
        return self

    # Rate limiting
    rate_limit_per_minute: int = 60

    # Optional paid / external API keys (never required; never leaked to client)
    serper_api_key: str = ""
    tavily_api_key: str = ""
    hunter_api_key: str = ""
    apollo_api_key: str = ""
    sec_user_agent: str = "ScholarScout/0.3 (contact@localhost)"

    @property
    def normalized_database_url(self) -> str:
        url = (self.database_url or "").strip()
        if url.startswith("postgres://"):
            return url.replace("postgres://", "postgresql://", 1)
        return url or "sqlite:///./scholarscout.db"


@lru_cache
def get_settings() -> Settings:
    return Settings()
