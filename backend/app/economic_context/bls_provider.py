"""Unified economic provider para sa Bureau of Labor Statistics."""

from app.economic_context.bls_calendar import (
    BLS_PROVIDER_CODE,
    BlsCalendarAdapter,
)
from app.economic_context.bls_news import BlsNewsAdapter
from app.economic_context.bls_observations import (
    BlsObservationAdapter,
)
from app.economic_context.exceptions import (
    UnsupportedEconomicProviderRequestError,
)
from app.economic_context.http_transport import (
    EconomicHttpTransport,
)
from app.economic_context.provider_contracts import (
    EconomicProviderBatch,
    EconomicProviderCapability,
    EconomicProviderRequest,
)


class BlsEconomicProvider:
    """Pinagsasama ang BLS calendar at observation adapters."""

    def __init__(
        self,
        transport: EconomicHttpTransport,
    ) -> None:
        """Inihahanda ang adapters gamit ang iisang transport."""

        self._calendar = BlsCalendarAdapter(transport)

        self._observations = BlsObservationAdapter(transport)

        # Ihanda ang BLS economic news adapter.
        self._news = BlsNewsAdapter(transport)

    @property
    def code(self) -> str:
        """Ibinabalik ang permanenteng BLS provider code."""

        return BLS_PROVIDER_CODE

    @property
    def capabilities(
        self,
    ) -> frozenset[EconomicProviderCapability]:
        """Ibalik ang lahat ng supported BLS capabilities."""

        return (
            self._calendar.capabilities
            | self._observations.capabilities
            | self._news.capabilities
        )

    def fetch(
        self,
        request: EconomicProviderRequest,
    ) -> EconomicProviderBatch:
        """Ipinapasa ang request sa tamang economic adapter."""

        if request.capability == EconomicProviderCapability.CALENDAR:
            return self._calendar.fetch(request)

        if request.capability == EconomicProviderCapability.OBSERVATIONS:
            return self._observations.fetch(request)

        # Ipadala ang news request sa BLS news adapter.
        if request.capability == EconomicProviderCapability.NEWS:
            return self._news.fetch(request)

        raise UnsupportedEconomicProviderRequestError(
            f"BLS does not support capability: {request.capability.value}"
        )
