from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    postgres_db: str
    postgres_user: str
    postgres_password: str = Field(repr=False)

    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5435

    backend_cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]
    )

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Maximum connection time for a Dukascopy HTTP request.
    dukascopy_connect_timeout_seconds: float = Field(
        default=5.0,
        gt=0,
    )

    # Maximum permitted inactivity while reading a response.
    dukascopy_read_timeout_seconds: float = Field(
        default=30.0,
        gt=0,
    )

    # Limit automatic HTTP retries to prevent excessive retry attempts.
    dukascopy_http_retries: int = Field(
        default=2,
        ge=0,
        le=5,
    )

    # Control exponential backoff between eligible HTTP retries.
    dukascopy_retry_backoff_factor: float = Field(
        default=1.0,
        ge=0,
        allow_inf_nan=False,
    )

    # Restrict historical requests to manageable date windows.
    dukascopy_max_request_days: int = Field(
        default=7,
        ge=1,
        le=7,
    )

    # ==============================================
    # Economic Context Provider Configuration
    # ==============================================

    # Hindi muna enabled hanggang handa ang provider adapter.
    economic_bls_enabled: bool = False

    economic_federal_reserve_enabled: bool = False

    # Optional registration key para sa BLS Public Data API.
    economic_bls_api_key: SecretStr | None = Field(
        default=None,
        repr=False,
    )

    # Maximum connection timeout sa economic provider.
    economic_connect_timeout_seconds: float = Field(
        default=5.0,
        gt=0,
        le=60,
        allow_inf_nan=False,
    )

    # Maximum inactivity habang nagbabasa ng response.
    economic_read_timeout_seconds: float = Field(
        default=20.0,
        gt=0,
        le=120,
        allow_inf_nan=False,
    )

    # Limitahan ang response size upang maiwasan ang sobrang memory usage.
    economic_max_response_bytes: int = Field(
        default=5 * 1024 * 1024,
        ge=1024,
        le=50 * 1024 * 1024,
    )

    # Conservative minimum interval sa provider requests.
    economic_min_request_interval_seconds: float = Field(
        default=1.0,
        ge=0.5,
        le=60,
        allow_inf_nan=False,
    )

    @field_validator(
        "economic_bls_api_key",
        mode="before",
    )
    @classmethod
    def normalize_bls_api_key(cls, value):
        """Ituring na missing ang blank optional API key."""

        if isinstance(value, str):
            return value.strip() or None

        return value

    def enabled_economic_provider_codes(
        self,
    ) -> frozenset[str]:
        """Ibalik ang explicitly enabled provider codes."""

        enabled: set[str] = set()

        if self.economic_bls_enabled:
            enabled.add("bls")

        if self.economic_federal_reserve_enabled:
            enabled.add("federal_reserve")

        return frozenset(enabled)


@lru_cache
def get_settings() -> Settings:
    return Settings()
