from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.market_data.contracts import (
    MarketDataRequest,
    ProviderCandle,
    QuoteType,
    Timeframe,
)
from app.market_data.exceptions import (
    ProviderTimeoutError,
    RetryableProviderError,
)
from app.market_data.provider import MarketDataProvider


class FakeMarketDataProvider(MarketDataProvider):
    """Provide deterministic market data without external network calls."""

    @property
    def provider_code(self) -> str:
        """Return the identifier of the fake provider."""

        return "fake"

    def fetch_candles(
        self,
        request: MarketDataRequest,
    ) -> list[ProviderCandle]:
        """Return one predetermined candle for the requested range."""

        return [
            ProviderCandle(
                open_time=request.start_time,
                open=Decimal("3899.992"),
                high=Decimal("3900.252"),
                low=Decimal("3882.325"),
                close=Decimal("3888.943"),
                volume=Decimal("3.68862"),
                is_complete=True,
            )
        ]


class IncompleteMarketDataProvider(MarketDataProvider):
    """Demonstrate a provider missing a required abstract method."""

    @property
    def provider_code(self) -> str:
        """Return the identifier of the incomplete provider."""

        return "incomplete"


class FailingMarketDataProvider(FakeMarketDataProvider):
    """Simulate a temporary provider failure."""

    def fetch_candles(
        self,
        request: MarketDataRequest,
    ) -> list[ProviderCandle]:
        """Raise a deterministic timeout for failure-path testing."""

        raise ProviderTimeoutError("Simulated provider timeout")


class EmptyMarketDataProvider(FakeMarketDataProvider):
    """Simulate a successful request with no returned candles."""

    def fetch_candles(
        self,
        request: MarketDataRequest,
    ) -> list[ProviderCandle]:
        """Return an empty historical dataset."""

        return []


@pytest.fixture
def market_data_request() -> MarketDataRequest:
    """Create a reusable request for provider interface tests."""

    return MarketDataRequest(
        instrument="XAU/USD",
        feed_code="default",
        timeframe=Timeframe.H1,
        quote_type=QuoteType.BID,
        start_time=datetime(2026, 11, 16, tzinfo=timezone.utc),
        end_time=datetime(2026, 11, 17, tzinfo=timezone.utc),
    )


def test_abstract_provider_cannot_be_instantiated() -> None:
    """Prevent direct instantiation of the abstract provider."""

    with pytest.raises(TypeError):
        MarketDataProvider()


def test_incomplete_provider_cannot_be_instantiated() -> None:
    """Require concrete implementations of abstract members."""

    with pytest.raises(TypeError):
        IncompleteMarketDataProvider()


def test_concrete_provider_can_be_instantiated() -> None:
    """Allow a provider implementing all required members."""

    provider = FakeMarketDataProvider()

    assert isinstance(provider, MarketDataProvider)
    assert provider.provider_code == "fake"


def test_provider_returns_canonical_candles(
    market_data_request: MarketDataRequest,
) -> None:
    """Verify that a concrete provider returns canonical candle objects."""

    provider: MarketDataProvider = FakeMarketDataProvider()

    candles = provider.fetch_candles(market_data_request)

    assert isinstance(candles, list)
    assert len(candles) == 1

    candle = candles[0]

    assert isinstance(candle, ProviderCandle)
    assert candle.open_time == market_data_request.start_time
    assert candle.open == Decimal("3899.992")
    assert candle.is_complete is True

    assert all(
        market_data_request.start_time <= item.open_time < market_data_request.end_time
        for item in candles
    )


def test_provider_can_return_empty_dataset(
    market_data_request: MarketDataRequest,
) -> None:
    """Allow empty results without assuming complete coverage."""

    provider: MarketDataProvider = EmptyMarketDataProvider()

    assert provider.fetch_candles(market_data_request) == []


def test_provider_failure_uses_exception_hierarchy(
    market_data_request: MarketDataRequest,
) -> None:
    """Allow callers to handle provider failures through a common category."""

    provider: MarketDataProvider = FailingMarketDataProvider()

    with pytest.raises(
        RetryableProviderError,
        match="Simulated provider timeout",
    ):
        provider.fetch_candles(market_data_request)
