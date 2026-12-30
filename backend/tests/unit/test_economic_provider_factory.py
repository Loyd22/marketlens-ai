"""Unit tests para sa economic provider factory."""

from unittest.mock import Mock

import pytest

from app.core.config import Settings
from app.economic_context.http_transport import (
    EconomicHttpTransport,
)
from app.economic_context.provider_contracts import (
    EconomicProviderCapability,
)
from app.economic_context.provider_factory import (
    create_economic_provider_registry,
)


@pytest.mark.parametrize(
    ("bls_enabled", "fed_enabled", "expected"),
    [
        (False, False, ()),
        (True, False, ("bls",)),
        (False, True, ("federal_reserve",)),
        (
            True,
            True,
            ("bls", "federal_reserve"),
        ),
    ],
)
def test_registry_respects_provider_settings(
    bls_enabled: bool,
    fed_enabled: bool,
    expected: tuple[str, ...],
) -> None:
    """Tiyaking enabled providers lamang ang nasa registry."""

    settings = Settings(
        postgres_db="marketlens_test",
        postgres_user="test",
        postgres_password="test",
        economic_bls_enabled=bls_enabled,
        economic_federal_reserve_enabled=fed_enabled,
    )

    transport = Mock(spec=EconomicHttpTransport)

    registry = create_economic_provider_registry(
        settings,
        transport,
    )

    assert registry.registered_codes() == expected

    # Walang network request sa provider initialization.
    transport.get.assert_not_called()


def test_federal_reserve_capabilities() -> None:
    """Tiyaking registered ang supported Federal Reserve capabilities."""

    settings = Settings(
        postgres_db="marketlens_test",
        postgres_user="test",
        postgres_password="test",
        economic_bls_enabled=False,
        economic_federal_reserve_enabled=True,
    )

    transport = Mock(spec=EconomicHttpTransport)

    registry = create_economic_provider_registry(
        settings,
        transport,
    )

    provider = registry.get("federal_reserve")

    assert provider.capabilities == frozenset(
        {
            EconomicProviderCapability.CALENDAR,
            EconomicProviderCapability.OBSERVATIONS,
            EconomicProviderCapability.NEWS,
        }
    )
