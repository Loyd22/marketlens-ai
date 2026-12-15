from functools import lru_cache
from pathlib import Path

from pydantic import Field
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


@lru_cache
def get_settings() -> Settings:
    return Settings()
