"""End-to-end HTTP integration tests for the market-data query API."""

from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.database import get_db_session
from app.main import app
from app.models.instrument import Instrument
from app.models.market_candle import MarketCandle
from app.models.market_data_series import MarketDataSeries
from app.models.market_data_source import MarketDataSource

BASE_TIME = datetime(2026, 11, 1, tzinfo=timezone.utc)
CANDLE_URL = "/api/v1/market-data/candles"
SERIES_URL = "/api/v1/market-data/series"


@pytest.fixture
def http_case(db_session: Session) -> Iterator[dict[str, object]]:
    """Build isolated test records and a real FastAPI HTTP client."""
    suffix = uuid4().hex[:10]

    instrument = Instrument(
        symbol=f"E/{suffix}",
        base_currency="XAU",
        quote_currency="USD",
        display_name="HTTP Integration Gold",
    )

    source = MarketDataSource(
        code=f"http_{suffix}",
        name="HTTP Integration Provider",
    )

    db_session.add_all([instrument, source])
    db_session.flush()

    # Create distinct BID and ASK series for isolation checks.
    bid_series = MarketDataSeries(
        instrument_id=instrument.id,
        source_id=source.id,
        feed_code="default",
        quote_type="bid",
        price_unit="USD",
    )

    ask_series = MarketDataSeries(
        instrument_id=instrument.id,
        source_id=source.id,
        feed_code="default",
        quote_type="ask",
        price_unit="USD",
    )

    db_session.add_all([bid_series, ask_series])
    db_session.flush()

    def insert_candle(
        *,
        series_id: int,
        hour: int,
        timeframe: str = "H1",
        is_complete: bool = True,
    ) -> None:
        """Insert one valid synthetic candle into the test transaction."""
        price = Decimal("2700.00000000") + Decimal(hour)

        db_session.add(
            MarketCandle(
                series_id=series_id,
                timeframe=timeframe,
                open_time=BASE_TIME + timedelta(hours=hour),
                open=price,
                high=price + Decimal("2.00000000"),
                low=price - Decimal("2.00000000"),
                close=price + Decimal("1.00000000"),
                volume=None,
                is_complete=is_complete,
                current_revision_number=1,
            )
        )

    # Six complete BID H1 candles, followed by one incomplete candle.
    for hour in range(6):
        insert_candle(series_id=bid_series.id, hour=hour)

    insert_candle(
        series_id=bid_series.id,
        hour=6,
        is_complete=False,
    )

    # These records must not appear in BID H1 queries.
    insert_candle(series_id=ask_series.id, hour=7)
    insert_candle(
        series_id=bid_series.id,
        hour=8,
        timeframe="M15",
    )
    db_session.flush()

    # Inject the existing rollback-protected PostgreSQL session.
    def override_db_session() -> Iterator[Session]:
        """Provide the test session instead of the application database."""
        yield db_session

    app.dependency_overrides[get_db_session] = override_db_session

    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            yield {
                "client": client,
                "bid_id": bid_series.id,
                "ask_id": ask_series.id,
                "instrument": instrument,
                "source": source,
            }
    finally:
        # Always restore the application's dependency configuration.
        app.dependency_overrides.pop(get_db_session, None)


def candle_hours(payload: dict) -> list[int]:
    """Extract the opening-hour offsets from an HTTP candle response."""
    return [
        int(
            (
                datetime.fromisoformat(candle["open_time"].replace("Z", "+00:00"))
                - BASE_TIME
            ).total_seconds()
            // 3600
        )
        for candle in payload["candles"]
    ]


def test_http_latest_page_reads_real_postgresql(
    http_case: dict[str, object],
) -> None:
    """Verify the complete HTTP-to-database query path."""
    client = http_case["client"]
    bid_id = http_case["bid_id"]

    response = client.get(
        CANDLE_URL,
        params={
            "series_id": bid_id,
            "timeframe": "H1",
            "limit": 3,
        },
    )

    assert response.status_code == 200
    payload = response.json()

    assert candle_hours(payload) == [3, 4, 5]
    assert payload["series"]["id"] == bid_id
    assert payload["series"]["quote_type"] == "bid"
    assert payload["pagination"]["has_more"] is True
    assert payload["candles"][0]["open"] == "2703.00000000"
    # Tinitiyak na galing sa stored database candle ang revision metadata.
    assert all(candle["revision_number"] == 1 for candle in payload["candles"])
    assert payload["candles"][0]["volume"] is None

    # The incomplete candle at hour 6 must not affect freshness.
    assert payload["metadata"]["latest_available_open_time"] == ("2026-11-01T05:00:00Z")
    assert payload["metadata"]["coverage_status"] == "unverified"


def test_http_cursor_retrieves_older_page_without_duplicates(
    http_case: dict[str, object],
) -> None:
    """Verify keyset pagination across two actual HTTP requests."""
    client = http_case["client"]
    bid_id = http_case["bid_id"]

    first = client.get(
        CANDLE_URL,
        params={
            "series_id": bid_id,
            "timeframe": "H1",
            "limit": 3,
        },
    )

    assert first.status_code == 200
    first_payload = first.json()
    cursor = first_payload["pagination"]["next_before"]

    assert cursor == "2026-11-01T03:00:00Z"

    second = client.get(
        CANDLE_URL,
        params={
            "series_id": bid_id,
            "timeframe": "H1",
            "limit": 3,
            "before": cursor,
        },
    )

    assert second.status_code == 200
    second_payload = second.json()

    assert candle_hours(first_payload) == [3, 4, 5]
    assert candle_hours(second_payload) == [0, 1, 2]
    assert second_payload["pagination"]["has_more"] is False
    assert second_payload["pagination"]["next_before"] is None

    assert set(candle_hours(first_payload)).isdisjoint(candle_hours(second_payload))

    # Even an older page reports the global latest complete candle.
    assert second_payload["metadata"]["latest_available_open_time"] == (
        "2026-11-01T05:00:00Z"
    )


def test_http_range_returns_newest_matching_records(
    http_case: dict[str, object],
) -> None:
    """Verify half-open range queries and bounded selection over HTTP."""
    client = http_case["client"]

    response = client.get(
        CANDLE_URL,
        params={
            "series_id": http_case["bid_id"],
            "timeframe": "H1",
            "start": "2026-11-01T01:00:00Z",
            "end": "2026-11-01T05:00:00Z",
            "limit": 2,
        },
    )

    assert response.status_code == 200
    payload = response.json()

    assert candle_hours(payload) == [3, 4]
    assert payload["pagination"]["has_more"] is True
    assert payload["pagination"]["next_before"] == ("2026-11-01T03:00:00Z")


def test_http_does_not_mix_financial_series(
    http_case: dict[str, object],
) -> None:
    """Ensure BID and ASK price streams remain separate."""
    client = http_case["client"]

    response = client.get(
        CANDLE_URL,
        params={
            "series_id": http_case["ask_id"],
            "timeframe": "H1",
        },
    )

    assert response.status_code == 200
    payload = response.json()

    assert candle_hours(payload) == [7]
    assert payload["series"]["quote_type"] == "ask"


def test_http_does_not_mix_timeframes(
    http_case: dict[str, object],
) -> None:
    """Ensure that candle timeframes remain independently queryable."""
    client = http_case["client"]

    response = client.get(
        CANDLE_URL,
        params={
            "series_id": http_case["bid_id"],
            "timeframe": "M15",
        },
    )

    assert response.status_code == 200
    assert candle_hours(response.json()) == [8]


def test_http_empty_page_is_successful(
    http_case: dict[str, object],
) -> None:
    """Return a valid empty page for a timeframe with no stored data."""
    client = http_case["client"]

    response = client.get(
        CANDLE_URL,
        params={
            "series_id": http_case["bid_id"],
            "timeframe": "M5",
        },
    )

    assert response.status_code == 200
    payload = response.json()

    assert payload["candles"] == []
    assert payload["pagination"]["has_more"] is False
    assert payload["metadata"]["latest_available_open_time"] is None


def test_http_inactive_source_returns_404(
    http_case: dict[str, object],
    db_session: Session,
) -> None:
    """Refuse candle access when the registered provider is disabled."""
    source = http_case["source"]
    source.is_active = False
    db_session.flush()

    client = http_case["client"]

    response = client.get(
        CANDLE_URL,
        params={
            "series_id": http_case["bid_id"],
            "timeframe": "H1",
        },
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "Market data series not found"}


def test_http_unknown_series_returns_404(
    http_case: dict[str, object],
) -> None:
    """Return a controlled error for an unregistered series ID."""
    client = http_case["client"]

    response = client.get(
        CANDLE_URL,
        params={
            "series_id": 999999999999999,
            "timeframe": "H1",
        },
    )

    assert response.status_code == 404


@pytest.mark.parametrize(
    "params",
    [
        {"series_id": 0, "timeframe": "H1"},
        {"series_id": 1, "timeframe": "H2"},
        {"series_id": 1, "timeframe": "H1", "limit": 5001},
        {
            "series_id": 1,
            "timeframe": "H1",
            "before": "2026-11-01T05:00:00",
        },
        {
            "series_id": 1,
            "timeframe": "H1",
            "start": "2026-11-01T05:00:00Z",
        },
    ],
)
def test_http_invalid_query_returns_422(
    http_case: dict[str, object],
    params: dict,
) -> None:
    """Reject invalid queries before executing financial-data reads."""
    client = http_case["client"]

    response = client.get(CANDLE_URL, params=params)

    assert response.status_code == 422


def test_http_discovery_is_bounded(
    http_case: dict[str, object],
) -> None:
    """Verify that financial-series discovery respects its page limit."""
    client = http_case["client"]

    response = client.get(
        SERIES_URL,
        params={"limit": 10},
    )

    assert response.status_code == 200
    payload = response.json()

    assert isinstance(payload, list)
    assert len(payload) <= 10
    assert all("quote_type" in series for series in payload)
