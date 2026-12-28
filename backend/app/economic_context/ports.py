"""Ports for external economic data providers."""

from typing import Protocol

from app.economic_context.provider_contracts import (
    EconomicProviderBatch,
    EconomicProviderCapability,
    EconomicProviderRequest,
)


class EconomicProvider(Protocol):
    """Standard interface na dapat sundin ng economic providers."""

    @property
    def code(self) -> str:
        """Ibalik ang unique provider identity."""
        ...

    @property
    def capabilities(
        self,
    ) -> frozenset[EconomicProviderCapability]:
        """Ibalik ang supported capabilities ng provider."""
        ...

    def fetch(
        self,
        request: EconomicProviderRequest,
    ) -> EconomicProviderBatch:
        """Kumuha at mag-normalize ng requested economic data."""
        ...
