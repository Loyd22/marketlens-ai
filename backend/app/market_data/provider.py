from abc import ABC, abstractmethod

from app.market_data.contracts import MarketDataRequest, ProviderCandle


class MarketDataProvider(ABC):
    """Define the common interface for historical market data providers."""

    @property
    @abstractmethod
    def provider_code(self) -> str:
        """Return the unique code identifying this market data provider."""
        ...

    @abstractmethod
    def fetch_candles(
        self,
        request: MarketDataRequest,
    ) -> list[ProviderCandle]:
        """Retrieve standardized historical candles for the given request.

        The implementation must return candles in chronological order
        within the requested start-inclusive and end-exclusive range.

        An empty list represents no returned candles, not proof that
        the requested historical range has complete coverage.

        Known provider failures must be translated into the appropriate
        MarketDataProviderError subclasses.
        """
        ...
