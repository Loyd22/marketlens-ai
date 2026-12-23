"""HTTP route tests for the technical analysis API."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import partial
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.api.technical_analysis_routes import (
    get_technical_analysis_service,
)
from app.main import app
from app.market_data.contracts import QuoteType, Timeframe
from app.schemas.market_data_query import SeriesMetadata
from app.services.market_data_query_service import (
    SeriesNotFoundError,
    SeriesUnavailableError,
)
from app.services.technical_analysis_service import (
    InvalidStoredMarketDataError,
    TechnicalAnalysisService,
    TechnicalAnalysisServiceResult,
)
from app.technical_analysis.contracts import (
    AnalysisCandle,
    AnalysisDataset,
    AnalysisSpec,
)
from app.technical_analysis.engine import TechnicalAnalysisEngine
from app.technical_analysis.exceptions import (
    AnalysisLimitExceededError,
    InvalidAnalysisInputError,
    InvalidAnalysisSpecError,
    InvalidIndicatorConfigError,
    NumericalCalculationError,
)
from app.technical_analysis.provenance import (
    build_analysis_provenance,
)

ENDPOINT = "/api/v1/technical-analysis/calculate"

BASE_TIME = datetime(2026, 1, 5, tzinfo=UTC)


@pytest.fixture
def request_payload() -> dict:
    """Gumagawa ng valid technical analysis HTTP request."""

    return {
        "series_id": 1,
        "timeframe": "M5",
        "start": "2026-01-05T00:05:00Z",
        "end": "2026-01-05T00:15:00Z",
        "indicators": [
            {
                "type": "sma",
                "period": 2,
            }
        ],
        "market_structure": False,
    }


def make_service_result(
    *,
    series_id: int,
    timeframe: Timeframe,
    spec: AnalysisSpec,
    offsets: tuple[int, ...] = (0, 5, 10),
) -> TechnicalAnalysisServiceResult:
    """Gumagawa ng tunay na calculation result mula sa sample candles."""

    candles = tuple(
        AnalysisCandle(
            series_id=series_id,
            timeframe=timeframe,
            open_time=(BASE_TIME + timedelta(minutes=minute)),
            open=Decimal("2000"),
            high=Decimal("2010"),
            low=Decimal("1990"),
            close=Decimal("2005"),
            is_complete=True,
            revision_number=1,
        )
        for minute in offsets
    )

    dataset = AnalysisDataset(
        series_id=series_id,
        timeframe=timeframe,
        candles=candles,
    )

    analysis = TechnicalAnalysisEngine().calculate(
        dataset=dataset,
        spec=spec,
    )

    return TechnicalAnalysisServiceResult(
        series=SeriesMetadata(
            id=series_id,
            instrument="XAU/USD",
            source="dukascopy",
            feed="XAUUSD",
            quote_type=QuoteType.BID,
            price_unit="USD",
        ),
        analysis=analysis,
        provenance=build_analysis_provenance(
            dataset,
            spec,
            computed_at=BASE_TIME + timedelta(hours=1),
        ),
    )


@pytest.fixture
def mock_service() -> Mock:
    """Gumagawa ng mock service na hindi gumagamit ng PostgreSQL."""

    service = Mock(spec=TechnicalAnalysisService)

    service.calculate.side_effect = make_service_result

    return service


@pytest.fixture
def client(
    monkeypatch,
    mock_service,
) -> Iterator[TestClient]:
    """Gumagawa ng FastAPI test client na may overridden service."""

    monkeypatch.setitem(
        app.dependency_overrides,
        get_technical_analysis_service,
        lambda: mock_service,
    )

    with TestClient(app) as test_client:
        yield test_client


# ============================================================
# Successful requests
# ============================================================


def test_calculate_technical_analysis(
    client,
    mock_service,
    request_payload,
):
    """Tinitiyak na successful ang request at tama ang calculation result."""

    response = client.post(
        ENDPOINT,
        json=request_payload,
    )

    assert response.status_code == 200

    payload = response.json()

    assert payload["series_id"] == 1
    assert payload["timeframe"] == "M5"

    assert payload["data_quality"]["availability"] == "available"

    indicator = payload["indicators"][0]

    assert indicator["indicator_id"] == "sma_2"
    assert len(indicator["points"]) == 2

    assert indicator["points"][0]["value"] == pytest.approx(2005.0)

    assert indicator["points"][1]["value"] == pytest.approx(2005.0)

    assert payload["market_structure"] is None

    assert payload["provenance"]["input_candle_count"] == 3
    assert payload["provenance"]["output_candle_count"] == 2

    mock_service.calculate.assert_called_once()

    arguments = mock_service.calculate.call_args.kwargs

    assert arguments["series_id"] == 1
    assert arguments["timeframe"] == Timeframe.M5
    assert isinstance(arguments["spec"], AnalysisSpec)


def test_no_data_returns_http_200(
    client,
    mock_service,
    request_payload,
):
    """Tinitiyak na valid response ang empty historical data."""

    mock_service.calculate.side_effect = partial(
        make_service_result,
        offsets=(),
    )

    response = client.post(
        ENDPOINT,
        json=request_payload,
    )

    assert response.status_code == 200

    payload = response.json()

    assert payload["data_quality"]["availability"] == "no_data"

    assert payload["indicators"][0]["points"] == []

    assert payload["provenance"]["input_candle_count"] == 0
    assert payload["provenance"]["output_candle_count"] == 0


def test_insufficient_history_returns_http_200(
    client,
    mock_service,
    request_payload,
):
    """Tinitiyak na hindi HTTP error ang insufficient indicator history."""

    mock_service.calculate.side_effect = partial(
        make_service_result,
        offsets=(5,),
    )

    response = client.post(
        ENDPOINT,
        json=request_payload,
    )

    assert response.status_code == 200

    payload = response.json()

    assert payload["data_quality"]["availability"] == "insufficient_history"

    assert payload["indicators"][0]["points"][0]["value"] is None


def test_market_structure_only_request(
    client,
    request_payload,
):
    """Tinitiyak na supported ang market structure-only API request."""

    request_payload["indicators"] = []
    request_payload["market_structure"] = True

    response = client.post(
        ENDPOINT,
        json=request_payload,
    )

    assert response.status_code == 200

    payload = response.json()

    assert payload["indicators"] == []

    assert payload["market_structure"] is not None

    assert payload["market_structure"]["state"]["trend"] == ("undetermined")


# ============================================================
# Request validation failures
# ============================================================


@pytest.mark.parametrize(
    "field,value",
    [
        ("series_id", 0),
        ("timeframe", "M3"),
        ("indicators", []),
        (
            "indicators",
            [{"type": "ema", "period": 0}],
        ),
        (
            "indicators",
            [
                {"type": "ema", "period": 20},
                {"type": "ema", "period": 20},
            ],
        ),
        ("start", "2026-01-05T00:06:00Z"),
    ],
)
def test_invalid_requests_return_http_422(
    client,
    mock_service,
    request_payload,
    field,
    value,
):
    """Tinitiyak na nire-reject ang invalid request bago ang calculation."""

    request_payload[field] = value

    response = client.post(
        ENDPOINT,
        json=request_payload,
    )

    assert response.status_code == 422

    mock_service.calculate.assert_not_called()


def test_future_only_range_returns_http_422(
    client,
    mock_service,
    request_payload,
):
    """Tinitiyak na invalid ang range na nasa future pa lamang."""

    request_payload["start"] = "9999-01-01T00:00:00Z"
    request_payload["end"] = "9999-01-01T00:10:00Z"

    response = client.post(
        ENDPOINT,
        json=request_payload,
    )

    assert response.status_code == 422

    mock_service.calculate.assert_not_called()


@pytest.mark.parametrize(
    "error",
    [
        InvalidAnalysisSpecError("Invalid analysis specification"),
        InvalidIndicatorConfigError("Invalid indicator configuration"),
        AnalysisLimitExceededError("Maximum output candle limit exceeded"),
    ],
)
def test_domain_request_errors_return_http_422(
    client,
    mock_service,
    request_payload,
    error,
):
    """Tinitiyak ang HTTP mapping ng domain request exceptions."""

    mock_service.calculate.side_effect = error

    response = client.post(
        ENDPOINT,
        json=request_payload,
    )

    assert response.status_code == 422
    assert response.json()["detail"] == str(error)


# ============================================================
# Financial series errors
# ============================================================


@pytest.mark.parametrize(
    "error",
    [
        SeriesNotFoundError("Series does not exist"),
        SeriesUnavailableError("Series is inactive"),
    ],
)
def test_unavailable_series_returns_http_404(
    client,
    mock_service,
    request_payload,
    error,
):
    """Tinitiyak na 404 ang missing o inactive financial series."""

    mock_service.calculate.side_effect = error

    response = client.post(
        ENDPOINT,
        json=request_payload,
    )

    assert response.status_code == 404

    assert response.json()["detail"] == ("Market data series not found")


# ============================================================
# Internal calculation and database failures
# ============================================================


@pytest.mark.parametrize(
    "error",
    [
        InvalidStoredMarketDataError("Internal stored data details"),
        InvalidAnalysisInputError("Internal dataset validation details"),
        NumericalCalculationError("Internal numerical calculation details"),
    ],
)
def test_internal_analysis_errors_return_http_500(
    client,
    mock_service,
    request_payload,
    error,
):
    """Tinitiyak na ligtas ang internal error response."""

    mock_service.calculate.side_effect = error

    response = client.post(
        ENDPOINT,
        json=request_payload,
    )

    assert response.status_code == 500

    assert response.json()["detail"] == ("Technical analysis failed")

    assert str(error) not in response.text


def test_database_failure_returns_http_503(
    client,
    mock_service,
    request_payload,
):
    """Tinitiyak na 503 ang database failure nang walang sensitive details."""

    mock_service.calculate.side_effect = SQLAlchemyError(
        "Internal database connection details"
    )

    response = client.post(
        ENDPOINT,
        json=request_payload,
    )

    assert response.status_code == 503

    assert response.json()["detail"] == ("Database unavailable")

    assert "Internal database connection details" not in response.text


# ============================================================
# API registration
# ============================================================


def test_endpoint_is_registered_in_openapi(client):
    """Tinitiyak na kasama ang endpoint sa FastAPI OpenAPI documentation."""

    response = client.get("/openapi.json")

    assert response.status_code == 200

    paths = response.json()["paths"]

    assert ENDPOINT in paths
    assert "post" in paths[ENDPOINT]
