"""Unit tests for the economic provider registry."""

from datetime import UTC, datetime

import pytest

from app.economic_context.exceptions import (
    EconomicDataConflictError,
    InvalidEconomicContractError,
    UnsupportedEconomicProviderRequestError,
)
from app.economic_context.provider_contracts import (
    EconomicProviderBatch,
    EconomicProviderCapability,
    EconomicProviderRequest,
    ProviderCoverage,
)
from app.economic_context.provider_registry import (
    EconomicProviderRegistry,
    build_provider_registry,
)


class FakeEconomicProvider:
    """Synthetic provider na walang real network requests."""

    def __init__(
        self,
        code: str,
        capabilities: frozenset[EconomicProviderCapability],
    ) -> None:
        """Ihanda ang synthetic provider identity."""

        self.code = code
        self.capabilities = capabilities

    def fetch(
        self,
        request: EconomicProviderRequest,
    ) -> EconomicProviderBatch:
        """Magbalik ng synthetic empty result para sa unit tests."""

        return EconomicProviderBatch(
            provider_code=self.code,
            request=request,
            coverage=ProviderCoverage.COMPLETE,
        )


@pytest.fixture
def bls_provider():
    """Gumawa ng synthetic BLS provider."""

    return FakeEconomicProvider(
        code="bls",
        capabilities=frozenset(
            {
                EconomicProviderCapability.CALENDAR,
                EconomicProviderCapability.OBSERVATIONS,
            }
        ),
    )


@pytest.fixture
def fed_provider():
    """Gumawa ng synthetic Federal Reserve provider."""

    return FakeEconomicProvider(
        code="federal_reserve",
        capabilities=frozenset(
            {
                EconomicProviderCapability.NEWS,
            }
        ),
    )


def test_register_provider(bls_provider):
    """Dapat ma-register at makuha ang provider."""

    registry = EconomicProviderRegistry()

    registry.register(bls_provider)

    assert registry.get("bls") is bls_provider


def test_reject_duplicate_provider(bls_provider):
    """Hindi dapat madoble ang provider identity."""

    registry = EconomicProviderRegistry([bls_provider])

    with pytest.raises(EconomicDataConflictError):
        registry.register(bls_provider)


def test_resolve_supported_capability(bls_provider):
    """Dapat ma-resolve ang supported capability."""

    registry = EconomicProviderRegistry([bls_provider])

    result = registry.resolve(
        "bls",
        EconomicProviderCapability.CALENDAR,
    )

    assert result is bls_provider


def test_reject_unsupported_capability(bls_provider):
    """Dapat tanggihan ang unsupported capability."""

    registry = EconomicProviderRegistry([bls_provider])

    with pytest.raises(UnsupportedEconomicProviderRequestError):
        registry.resolve(
            "bls",
            EconomicProviderCapability.NEWS,
        )


def test_reject_unknown_provider():
    """Dapat tanggihan ang unregistered provider."""

    registry = EconomicProviderRegistry()

    with pytest.raises(UnsupportedEconomicProviderRequestError):
        registry.get("unknown")


def test_reject_empty_capabilities():
    """Dapat may supported capability ang provider."""

    registry = EconomicProviderRegistry()

    provider = FakeEconomicProvider(
        code="empty_provider",
        capabilities=frozenset(),
    )

    with pytest.raises(InvalidEconomicContractError):
        registry.register(provider)


def test_registered_codes(
    bls_provider,
    fed_provider,
):
    """Dapat deterministic ang provider code ordering."""

    registry = EconomicProviderRegistry([fed_provider, bls_provider])

    assert registry.registered_codes() == (
        "bls",
        "federal_reserve",
    )


def test_check_provider_support(bls_provider):
    """Dapat tama ang availability ng capability."""

    registry = EconomicProviderRegistry([bls_provider])

    assert registry.supports(
        "bls",
        EconomicProviderCapability.CALENDAR,
    )

    assert not registry.supports(
        "bls",
        EconomicProviderCapability.NEWS,
    )


def test_build_enabled_registry(
    bls_provider,
    fed_provider,
):
    """Enabled adapters lamang ang dapat ma-register."""

    registry = build_provider_registry(
        [bls_provider, fed_provider],
        enabled_codes=frozenset({"bls"}),
    )

    assert registry.registered_codes() == ("bls",)


def test_reject_enabled_provider_without_adapter():
    """Dapat explicit ang missing enabled adapter."""

    with pytest.raises(InvalidEconomicContractError):
        build_provider_registry(
            [],
            enabled_codes=frozenset({"federal_reserve"}),
        )


def test_disabled_providers_create_empty_registry(
    bls_provider,
):
    """Hindi dapat ma-register ang disabled provider."""

    registry = build_provider_registry(
        [bls_provider],
        enabled_codes=frozenset(),
    )

    assert registry.registered_codes() == ()


def test_fetch_through_provider_interface(
    bls_provider,
):
    """Dapat gumana ang standard provider fetch interface."""

    registry = EconomicProviderRegistry([bls_provider])

    request = EconomicProviderRequest(
        capability=EconomicProviderCapability.CALENDAR,
        requested_start=datetime(2026, 2, 1, tzinfo=UTC),
        requested_end=datetime(2026, 2, 11, tzinfo=UTC),
    )

    provider = registry.resolve(
        "bls",
        request.capability,
    )

    batch = provider.fetch(request)

    assert batch.provider_code == "bls"
    assert batch.request == request
    assert batch.record_count == 0
