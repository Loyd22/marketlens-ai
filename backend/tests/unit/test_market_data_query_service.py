"""Unit tests for the read-only financial series query service."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.services.market_data_query_service import (
    MarketDataQueryService,
    SeriesNotFoundError,
    SeriesUnavailableError,
)


def make_series(
    *,
    series_id: int = 1,
    instrument_active: bool = True,
    source_active: bool = True,
    quote_type: str = "bid",
    feed_code: str = "default",
) -> SimpleNamespace:
    """Create an ORM-like series object for isolated service tests."""
    return SimpleNamespace(
        id=series_id,
        instrument=SimpleNamespace(
            symbol="XAU/USD",
            is_active=instrument_active,
        ),
        source=SimpleNamespace(
            code="dukascopy",
            is_active=source_active,
        ),
        feed_code=feed_code,
        quote_type=quote_type,
        price_unit="USD",
    )


@pytest.fixture
def service() -> MarketDataQueryService:
    """Create a query service with a mocked persistence repository."""
    instance = MarketDataQueryService(Mock())
    instance._series_repository = Mock()
    return instance


def test_get_series_metadata(
    service: MarketDataQueryService,
) -> None:
    """Return the complete identity of a registered series."""
    service._series_repository.get_by_id.return_value = make_series()

    result = service.get_series_metadata(series_id=1)

    assert result.id == 1
    assert result.instrument == "XAU/USD"
    assert result.source == "dukascopy"
    assert result.feed == "default"
    assert result.quote_type.value == "bid"
    assert result.price_unit == "USD"

    service._series_repository.get_by_id.assert_called_once_with(1)


def test_unknown_series_is_rejected(
    service: MarketDataQueryService,
) -> None:
    """Raise an explicit error for an unregistered series."""
    service._series_repository.get_by_id.return_value = None

    with pytest.raises(SeriesNotFoundError):
        service.get_series_metadata(series_id=999)

    service._series_repository.get_by_id.assert_called_once_with(999)


@pytest.mark.parametrize(
    ("instrument_active", "source_active"),
    [
        (False, True),
        (True, False),
        (False, False),
    ],
)
def test_inactive_identities_are_rejected(
    service: MarketDataQueryService,
    instrument_active: bool,
    source_active: bool,
) -> None:
    """Reject a disabled instrument or market-data source."""
    service._series_repository.get_by_id.return_value = make_series(
        instrument_active=instrument_active,
        source_active=source_active,
    )

    with pytest.raises(SeriesUnavailableError):
        service.get_series_metadata(series_id=1)


@pytest.mark.parametrize("series_id", [0, -1])
def test_invalid_id_is_rejected_before_lookup(
    service: MarketDataQueryService,
    series_id: int,
) -> None:
    """Reject nonpositive series IDs without querying the repository."""
    with pytest.raises(ValueError):
        service.get_series_metadata(series_id=series_id)

    service._series_repository.get_by_id.assert_not_called()


def test_discovery_preserves_distinct_series(
    service: MarketDataQueryService,
) -> None:
    """Keep different quote types as separate financial identities."""
    service._series_repository.list_active.return_value = [
        make_series(series_id=2, quote_type="bid"),
        make_series(series_id=3, quote_type="ask"),
    ]

    results = service.list_series_metadata(limit=20)

    assert [item.id for item in results] == [2, 3]
    assert [item.quote_type.value for item in results] == [
        "bid",
        "ask",
    ]

    service._series_repository.list_active.assert_called_once_with(limit=20)


def test_empty_discovery_returns_empty_list(
    service: MarketDataQueryService,
) -> None:
    """An empty repository discovery returns an empty response list."""
    service._series_repository.list_active.return_value = []

    assert service.list_series_metadata() == []


def test_discovery_passes_limit_to_repository(
    service: MarketDataQueryService,
) -> None:
    """Forward the bounded discovery limit without modifying it."""
    service._series_repository.list_active.return_value = []

    service.list_series_metadata(limit=25)

    service._series_repository.list_active.assert_called_once_with(limit=25)
