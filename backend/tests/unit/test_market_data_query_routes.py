"""HTTP contract tests for read-only market-data endpoints."""

from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.api.market_data_routes import get_query_service
from app.main import app
from app.schemas.market_data_query import (
    CandlePageResponse,
    CandleResponse,
    HistoricalDataMetadata,
    PaginationMetadata,
    SeriesMetadata,
)
from app.services.market_data_query_service import (
    SeriesNotFoundError,
    SeriesUnavailableError,
)

UTC = timezone.utc
BASE_TIME = datetime(2026, 11, 1, 10, tzinfo=UTC)


def make_series() -> SeriesMetadata:
    """Create valid financial identity metadata for HTTP tests."""
    return SeriesMetadata(
        id=1,
        instrument="XAU/USD",
        source="dukascopy",
        feed="default",
        quote_type="bid",
        price_unit="USD",
    )


def make_page() -> CandlePageResponse:
    """Create a complete API response using exact Decimal prices."""
    return CandlePageResponse(
        series=make_series(),
        timeframe="H1",
        candles=[
            CandleResponse(
                open_time=BASE_TIME,
                open=Decimal("2700.10000000"),
                high=Decimal("2704.00000000"),
                low=Decimal("2698.00000000"),
                close=Decimal("2702.50000000"),
                volume=None,
                is_complete=True,
                revision_number=2,
            )
        ],
        pagination=PaginationMetadata(
            has_more=False,
            next_before=None,
        ),
        metadata=HistoricalDataMetadata(
            latest_available_open_time=BASE_TIME,
        ),
    )


@pytest.fixture
def api() -> tuple[TestClient, Mock]:
    """Replace the service dependency to test routes without PostgreSQL."""
    service = Mock()
    service.list_series_metadata.return_value = [make_series()]
    service.get_candle_page.return_value = make_page()

    # FastAPI injects this mock instead of opening a DB session.
    app.dependency_overrides[get_query_service] = lambda: service

    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client, service
    finally:
        # Prevent the override from affecting unrelated application tests.
        app.dependency_overrides.pop(get_query_service, None)


def test_series_discovery_returns_metadata(
    api: tuple[TestClient, Mock],
) -> None:
    """Return registered financial identities through the HTTP API."""
    client, service = api

    response = client.get("/api/v1/market-data/series?limit=20")

    assert response.status_code == 200

    payload = response.json()
    assert len(payload) == 1
    assert payload[0]["instrument"] == "XAU/USD"
    assert payload[0]["source"] == "dukascopy"
    assert payload[0]["quote_type"] == "bid"

    service.list_series_metadata.assert_called_once_with(limit=20)


@pytest.mark.parametrize("limit", ["0", "-1", "101", "invalid"])
def test_series_discovery_rejects_invalid_limits(
    api: tuple[TestClient, Mock],
    limit: str,
) -> None:
    """Reject invalid discovery limits before calling the service."""
    client, service = api

    response = client.get(
        "/api/v1/market-data/series",
        params={"limit": limit},
    )

    assert response.status_code == 422
    service.list_series_metadata.assert_not_called()


def test_candles_return_exact_financial_json(
    api: tuple[TestClient, Mock],
) -> None:
    """Preserve prices, timestamps, and metadata through HTTP."""
    client, service = api

    response = client.get(
        "/api/v1/market-data/candles",
        params={
            "series_id": 1,
            "timeframe": "H1",
            "limit": 200,
        },
    )

    assert response.status_code == 200

    payload = response.json()

    assert payload["series"]["instrument"] == "XAU/USD"
    assert payload["timeframe"] == "H1"
    assert payload["candles"][0]["open"] == "2700.10000000"
    assert payload["candles"][0]["revision_number"] == 2
    assert payload["candles"][0]["volume"] is None
    assert payload["candles"][0]["open_time"] == "2026-11-01T10:00:00Z"
    assert payload["pagination"]["has_more"] is False
    assert payload["metadata"]["coverage_status"] == "unverified"

    query = service.get_candle_page.call_args.kwargs["query"]
    assert query.series_id == 1
    assert query.timeframe.value == "H1"
    assert query.limit == 200


def test_valid_backward_cursor_reaches_service(
    api: tuple[TestClient, Mock],
) -> None:
    """Parse an aware exclusive cursor before invoking the query service."""
    client, service = api

    response = client.get(
        "/api/v1/market-data/candles",
        params={
            "series_id": 1,
            "timeframe": "H1",
            "before": "2026-11-01T10:00:00Z",
        },
    )

    assert response.status_code == 200

    query = service.get_candle_page.call_args.kwargs["query"]
    assert query.before == BASE_TIME


def test_valid_explicit_range_reaches_service(
    api: tuple[TestClient, Mock],
) -> None:
    """Pass validated half-open time boundaries to the service."""
    client, service = api

    response = client.get(
        "/api/v1/market-data/candles",
        params={
            "series_id": 1,
            "timeframe": "H1",
            "start": "2026-11-01T08:00:00Z",
            "end": "2026-11-01T12:00:00Z",
        },
    )

    assert response.status_code == 200

    query = service.get_candle_page.call_args.kwargs["query"]
    assert query.start < query.end


@pytest.mark.parametrize(
    "params",
    [
        {"timeframe": "H1"},
        {"series_id": "0", "timeframe": "H1"},
        {"series_id": "1", "timeframe": "H2"},
        {"series_id": "1", "timeframe": "H1", "limit": "5001"},
        {"series_id": "1", "timeframe": "H1", "limit": "0"},
        {
            "series_id": "1",
            "timeframe": "H1",
            "before": "2026-11-01T10:00:00",
        },
        {
            "series_id": "1",
            "timeframe": "H1",
            "start": "2026-11-01T10:00:00Z",
        },
        {
            "series_id": "1",
            "timeframe": "H1",
            "start": "2026-11-01T12:00:00Z",
            "end": "2026-11-01T10:00:00Z",
        },
        {
            "series_id": "1",
            "timeframe": "H1",
            "before": "2026-11-01T10:00:00Z",
            "start": "2026-11-01T08:00:00Z",
            "end": "2026-11-01T12:00:00Z",
        },
        {
            "series_id": "1",
            "timeframe": "H1",
            "unexpected": "value",
        },
    ],
)
def test_invalid_candle_queries_return_422(
    api: tuple[TestClient, Mock],
    params: dict[str, str],
) -> None:
    """Reject malformed or conflicting queries at the HTTP boundary."""
    client, service = api

    response = client.get(
        "/api/v1/market-data/candles",
        params=params,
    )

    assert response.status_code == 422
    service.get_candle_page.assert_not_called()


@pytest.mark.parametrize(
    "error",
    [
        SeriesNotFoundError("Unknown series"),
        SeriesUnavailableError("Inactive series"),
    ],
)
def test_unknown_or_inactive_series_returns_404(
    api: tuple[TestClient, Mock],
    error: Exception,
) -> None:
    """Hide internal series-availability details from API callers."""
    client, service = api
    service.get_candle_page.side_effect = error

    response = client.get(
        "/api/v1/market-data/candles",
        params={"series_id": 1, "timeframe": "H1"},
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "Market data series not found"}


@pytest.mark.parametrize("endpoint", ["series", "candles"])
def test_database_failure_returns_503(
    api: tuple[TestClient, Mock],
    endpoint: str,
) -> None:
    """Return a safe error message when PostgreSQL is unavailable."""
    client, service = api

    database_error = OperationalError(
        "SELECT private_data",
        {},
        Exception("secret database details"),
    )

    if endpoint == "series":
        service.list_series_metadata.side_effect = database_error
        response = client.get("/api/v1/market-data/series")
    else:
        service.get_candle_page.side_effect = database_error
        response = client.get(
            "/api/v1/market-data/candles",
            params={"series_id": 1, "timeframe": "H1"},
        )

    assert response.status_code == 503
    assert response.json() == {"detail": "Database unavailable"}
    assert "private_data" not in response.text
    assert "secret" not in response.text


def test_unexpected_failure_is_not_reported_as_success(
    api: tuple[TestClient, Mock],
) -> None:
    """Allow unexpected programming failures to become server errors."""
    client, service = api
    service.get_candle_page.side_effect = RuntimeError("Unexpected internal error")

    response = client.get(
        "/api/v1/market-data/candles",
        params={"series_id": 1, "timeframe": "H1"},
    )

    assert response.status_code == 500
    assert "Unexpected internal error" not in response.text


def test_existing_health_endpoint_still_works(
    api: tuple[TestClient, Mock],
) -> None:
    """Ensure router registration preserves the original health endpoint."""
    client, _ = api

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"
