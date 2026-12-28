"""Unified economic provider para sa Federal Reserve."""

from app.economic_context.exceptions import (
    UnsupportedEconomicProviderRequestError,
)
from app.economic_context.federal_reserve_calendar import (
    FED_PROVIDER_CODE,
    FederalReserveCalendarAdapter,
)
from app.economic_context.federal_reserve_news import (
    FederalReserveNewsAdapter,
)
from app.economic_context.federal_reserve_observations import (
    FederalReserveObservationAdapter,
)
from app.economic_context.http_transport import (
    EconomicHttpTransport,
)
from app.economic_context.provider_contracts import (
    EconomicProviderBatch,
    EconomicProviderCapability,
    EconomicProviderRequest,
)


class FederalReserveEconomicProvider:
    """Pinagsasama ang Federal Reserve calendar at observations."""

    def __init__(
        self,
        transport: EconomicHttpTransport,
    ) -> None:
        """Inihahanda ang adapters gamit ang shared HTTP transport."""

        self._calendar = FederalReserveCalendarAdapter(transport)

        self._observations = FederalReserveObservationAdapter(transport)

        # Ihanda ang Federal Reserve news adapter.
        self._news = FederalReserveNewsAdapter(transport)

    @property
    def code(self) -> str:
        """Ibinabalik ang permanent Federal Reserve provider code."""

        return FED_PROVIDER_CODE

    @property
    def capabilities(
        self,
    ) -> frozenset[EconomicProviderCapability]:
        """Ibalik ang lahat ng supported Federal Reserve capabilities."""

        return (
            self._calendar.capabilities
            | self._observations.capabilities
            | self._news.capabilities
        )

    def fetch(
        self,
        request: EconomicProviderRequest,
    ) -> EconomicProviderBatch:
        """Ipinapasa ang request sa appropriate Federal Reserve adapter."""

        if request.capability == EconomicProviderCapability.CALENDAR:
            return self._calendar.fetch(request)

        if request.capability == EconomicProviderCapability.OBSERVATIONS:
            return self._observations.fetch(request)

        # Ipadala ang news request sa Federal Reserve news adapter.
        if request.capability == EconomicProviderCapability.NEWS:
            return self._news.fetch(request)

        raise UnsupportedEconomicProviderRequestError(
            f"Federal Reserve does not support capability: {request.capability.value}"
        )
