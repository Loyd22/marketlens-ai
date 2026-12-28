"""Unit tests for economic provider configuration."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def make_settings(**overrides) -> Settings:
    """Gumawa ng isolated settings para sa unit tests."""

    values = {
        "postgres_db": "unit_test",
        "postgres_user": "test_user",
        "postgres_password": "test_password",
        **overrides,
    }

    return Settings(
        _env_file=None,
        **values,
    )


def test_providers_disabled_by_default(monkeypatch):
    """Dapat disabled ang providers kung walang configuration."""

    monkeypatch.delenv(
        "ECONOMIC_BLS_ENABLED",
        raising=False,
    )

    monkeypatch.delenv(
        "ECONOMIC_FEDERAL_RESERVE_ENABLED",
        raising=False,
    )

    settings = make_settings()

    assert settings.economic_bls_enabled is False
    assert settings.economic_federal_reserve_enabled is False

    assert settings.enabled_economic_provider_codes() == (frozenset())


def test_enable_bls_provider():
    """Dapat kasama ang enabled BLS provider code."""

    settings = make_settings(
        economic_bls_enabled=True,
        economic_federal_reserve_enabled=False,
    )

    assert settings.enabled_economic_provider_codes() == (frozenset({"bls"}))


def test_enable_both_providers():
    """Dapat kasama ang parehong enabled providers."""

    settings = make_settings(
        economic_bls_enabled=True,
        economic_federal_reserve_enabled=True,
    )

    assert settings.enabled_economic_provider_codes() == (
        frozenset(
            {
                "bls",
                "federal_reserve",
            }
        )
    )


def test_environment_provider_configuration(
    monkeypatch,
):
    """Dapat mabasa ang provider flags mula sa environment."""

    monkeypatch.setenv(
        "ECONOMIC_BLS_ENABLED",
        "true",
    )

    monkeypatch.setenv(
        "ECONOMIC_FEDERAL_RESERVE_ENABLED",
        "false",
    )

    settings = make_settings()

    assert settings.economic_bls_enabled is True
    assert settings.economic_federal_reserve_enabled is False


def test_optional_bls_api_key():
    """Dapat gumana kahit walang BLS registration key."""

    settings = make_settings(
        economic_bls_api_key=None,
    )

    assert settings.economic_bls_api_key is None


def test_blank_bls_api_key():
    """Dapat ituring na missing ang blank API key."""

    settings = make_settings(
        economic_bls_api_key="   ",
    )

    assert settings.economic_bls_api_key is None


def test_api_key_hidden_from_repr():
    """Hindi dapat makita ang secret sa settings representation."""

    secret = "synthetic-secret-for-testing"

    settings = make_settings(
        economic_bls_api_key=secret,
    )

    assert settings.economic_bls_api_key is not None

    assert settings.economic_bls_api_key.get_secret_value() == secret

    assert secret not in repr(settings)


@pytest.mark.parametrize(
    "field,value",
    [
        (
            "economic_connect_timeout_seconds",
            0,
        ),
        (
            "economic_read_timeout_seconds",
            -1,
        ),
        (
            "economic_max_response_bytes",
            0,
        ),
        (
            "economic_min_request_interval_seconds",
            0,
        ),
    ],
)
def test_reject_invalid_transport_configuration(
    field,
    value,
):
    """Dapat tanggihan ang invalid transport settings."""

    with pytest.raises(ValidationError):
        make_settings(**{field: value})
