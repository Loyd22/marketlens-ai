"""Unit tests for dashboard candle-query service orchestration."""

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.schemas.market_data_query import CandleQueryParams
from app.services.market_data_query_service import (
    MarketDataQueryService,
    SeriesNotFoundError,
    SeriesUnavailableError,
)

BASE_TIME = datetime(2026, 11, 1, tzinfo=timezone.utc)


def make_series(
    *,
    active: bool = True,
) -> SimpleNamespace:
    """Build a registered financial identity for mocked service tests."""
    return SimpleNamespace(
        id=1,
        instrument=SimpleNamespace(
            symbol="XAU/USD",
            is_active=active,
        ),
        source=SimpleNamespace(
            code="dukascopy",
            is_active=True,
        ),
        feed_code="default",
        quote_type="bid",
        price_unit="USD",
    )


def make_candle(
    hour: int,
    *,
    volume: Decimal | None = None,
    revision_number: int = 1,
) -> SimpleNamespace:
    """Gumagawa ng sample canonical candle na may revision metadata."""

    price = Decimal("2700.00000000") + Decimal(hour)

    return SimpleNamespace(
        open_time=BASE_TIME + timedelta(hours=hour),
        open=price,
        high=price + Decimal("2.00000000"),
        low=price - Decimal("2.00000000"),
        close=price + Decimal("1.00000000"),
        volume=volume,
        is_complete=True,
        current_revision_number=revision_number,
    )


@pytest.fixture
def service() -> MarketDataQueryService:
    """Build a query service with isolated mocked repositories."""
    instance = MarketDataQueryService(Mock())
    instance._series_repository = Mock()
    instance._candle_repository = Mock()

    instance._series_repository.get_by_id.return_value = make_series()

    return instance


def test_latest_page_returns_valid_response(
    service: MarketDataQueryService,
) -> None:
    """Build an ascending candle response with a backward cursor."""
    candles = [make_candle(3), make_candle(4), make_candle(5)]
    service._candle_repository.list_complete_page.return_value = (
        candles,
        True,
    )

    query = CandleQueryParams(
        series_id=1,
        timeframe="H1",
        limit=3,
    )

    result = service.get_candle_page(query=query)

    assert result.series.instrument == "XAU/USD"
    assert result.series.source == "dukascopy"
    assert result.series.quote_type.value == "bid"
    assert result.timeframe.value == "H1"

    assert [c.open_time for c in result.candles] == [
        candle.open_time for candle in candles
    ]

    assert result.pagination.has_more is True
    assert result.pagination.next_before == candles[0].open_time

    assert result.metadata.latest_available_open_time == candles[-1].open_time
    assert result.metadata.coverage_status == "unverified"

    service._candle_repository.list_complete_page.assert_called_once_with(
        series_id=1,
        timeframe="H1",
        limit=3,
        before=None,
        start_time=None,
        end_time=None,
    )


def test_older_page_uses_global_latest_metadata(
    service: MarketDataQueryService,
) -> None:
    """Do not confuse an older page's last candle with latest available."""
    older_candles = [make_candle(0), make_candle(1)]
    newest_candle = make_candle(10)

    service._candle_repository.list_complete_page.side_effect = [
        (older_candles, True),
        ([newest_candle], True),
    ]

    query = CandleQueryParams(
        series_id=1,
        timeframe="H1",
        before=BASE_TIME + timedelta(hours=2),
        limit=2,
    )

    result = service.get_candle_page(query=query)

    assert len(result.candles) == 2
    assert result.pagination.next_before == BASE_TIME
    assert result.metadata.latest_available_open_time == newest_candle.open_time

    assert service._candle_repository.list_complete_page.call_count == 2

    latest_lookup = service._candle_repository.list_complete_page.call_args_list[1]
    assert latest_lookup.kwargs == {
        "series_id": 1,
        "timeframe": "H1",
        "limit": 1,
    }


def test_explicit_range_passes_correct_boundaries(
    service: MarketDataQueryService,
) -> None:
    """Forward validated half-open range boundaries to the repository."""
    service._candle_repository.list_complete_page.side_effect = [
        ([make_candle(4)], False),
        ([make_candle(10)], False),
    ]

    query = CandleQueryParams(
        series_id=1,
        timeframe="H1",
        limit=10,
        start=BASE_TIME + timedelta(hours=3),
        end=BASE_TIME + timedelta(hours=5),
    )

    result = service.get_candle_page(query=query)

    assert len(result.candles) == 1
    assert result.pagination.has_more is False
    assert result.pagination.next_before is None

    first_lookup = service._candle_repository.list_complete_page.call_args_list[0]
    assert first_lookup.kwargs["start_time"] == query.start
    assert first_lookup.kwargs["end_time"] == query.end
    assert first_lookup.kwargs["limit"] == 10


def test_empty_latest_page_returns_honest_metadata(
    service: MarketDataQueryService,
) -> None:
    """Return an empty page without inventing historical availability."""
    service._candle_repository.list_complete_page.return_value = (
        [],
        False,
    )

    result = service.get_candle_page(
        query=CandleQueryParams(
            series_id=1,
            timeframe="M15",
        )
    )

    assert result.candles == []
    assert result.pagination.has_more is False
    assert result.pagination.next_before is None
    assert result.metadata.latest_available_open_time is None
    assert result.metadata.coverage_status == "unverified"


def test_empty_older_page_can_report_global_latest(
    service: MarketDataQueryService,
) -> None:
    """An empty older range does not imply the series has no candles."""
    service._candle_repository.list_complete_page.side_effect = [
        ([], False),
        ([make_candle(10)], False),
    ]

    result = service.get_candle_page(
        query=CandleQueryParams(
            series_id=1,
            timeframe="H1",
            before=BASE_TIME,
        )
    )

    assert result.candles == []
    assert result.pagination.has_more is False
    assert result.metadata.latest_available_open_time == make_candle(10).open_time


def test_prices_and_nullable_volume_serialize_exactly(
    service: MarketDataQueryService,
) -> None:
    """Preserve Decimal strings and null volume in the final API JSON."""
    service._candle_repository.list_complete_page.return_value = (
        [make_candle(0)],
        False,
    )

    result = service.get_candle_page(
        query=CandleQueryParams(
            series_id=1,
            timeframe="H1",
        )
    )
    payload = json.loads(result.model_dump_json())

    assert payload["candles"][0]["open"] == "2700.00000000"
    assert payload["candles"][0]["volume"] is None
    assert payload["candles"][0]["open_time"] == ("2026-11-01T00:00:00Z")
    assert payload["metadata"]["data_mode"] == "historical"


def test_unknown_series_does_not_query_candles(
    service: MarketDataQueryService,
) -> None:
    """Stop before database candle access when the series is missing."""
    service._series_repository.get_by_id.return_value = None

    with pytest.raises(SeriesNotFoundError):
        service.get_candle_page(
            query=CandleQueryParams(
                series_id=999,
                timeframe="H1",
            )
        )

    service._candle_repository.list_complete_page.assert_not_called()


def test_inactive_series_does_not_query_candles(
    service: MarketDataQueryService,
) -> None:
    """Never read candles through an inactive financial identity."""
    service._series_repository.get_by_id.return_value = make_series(active=False)

    with pytest.raises(SeriesUnavailableError):
        service.get_candle_page(
            query=CandleQueryParams(
                series_id=1,
                timeframe="H1",
            )
        )

    service._candle_repository.list_complete_page.assert_not_called()


def test_impossible_empty_page_is_rejected(
    service: MarketDataQueryService,
) -> None:
    """Detect a repository response that advertises nonexistent pages."""
    service._candle_repository.list_complete_page.return_value = (
        [],
        True,
    )

    with pytest.raises(
        RuntimeError,
        match="has_more without candles",
    ):
        service.get_candle_page(
            query=CandleQueryParams(
                series_id=1,
                timeframe="H1",
            )
        )


def test_candle_response_preserves_stored_revision(
    service: MarketDataQueryService,
) -> None:
    """Tinitiyak na ginagamit ang actual stored candle revision."""

    service._candle_repository.list_complete_page.return_value = (
        [make_candle(0, revision_number=3)],
        False,
    )

    result = service.get_candle_page(
        query=CandleQueryParams(
            series_id=1,
            timeframe="H1",
        )
    )

    assert result.candles[0].revision_number == 3
