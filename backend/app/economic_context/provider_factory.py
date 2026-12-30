"""Factory para sa configured economic provider adapters."""

from app.core.config import Settings
from app.economic_context.bls_provider import (
    BlsEconomicProvider,
)
from app.economic_context.federal_reserve_provider import (
    FederalReserveEconomicProvider,
)
from app.economic_context.http_transport import (
    EconomicHttpTransport,
)
from app.economic_context.provider_registry import (
    EconomicProviderRegistry,
    build_provider_registry,
)


def create_economic_provider_registry(
    settings: Settings,
    transport: EconomicHttpTransport,
) -> EconomicProviderRegistry:
    """Buuin ang registry ng enabled economic providers."""

    providers = (
        BlsEconomicProvider(transport),
        FederalReserveEconomicProvider(transport),
    )

    return build_provider_registry(
        providers,
        enabled_codes=settings.enabled_economic_provider_codes(),
    )
