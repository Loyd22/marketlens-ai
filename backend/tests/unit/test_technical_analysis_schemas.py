"""Unit tests for technical analysis API schemas."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.market_data.contracts import QuoteType, Timeframe
from app.schemas.market_data_query import SeriesMetadata
from app.schemas.technical_analysis import (
    IndicatorPointResponse,
    TechnicalAnalysisRequest,
    TechnicalAnalysisResponse,
    build_technical_analysis_response,
)
from app.services.technical_analysis_service import (
    TechnicalAnalysisServiceResult,
)
from app.technical_analysis.contracts import (
    AnalysisAvailability,
    AnalysisCandle,
    AnalysisDataset,
    AnalysisSpec,
    CandidateLevel,
    ClassifiedSwingPoint,
    EMAConfig,
    LevelType,
    MACDConfig,
    MarketStructureDirection,
    MarketStructureResult,
    SMAConfig,
    SwingClassification,
    SwingPoint,
    SwingType,
)
from app.technical_analysis.engine import TechnicalAnalysisEngine
from app.technical_analysis.exceptions import InvalidAnalysisSpecError
from app.technical_analysis.provenance import (
    build_analysis_provenance,
)

BASE_TIME = datetime(2026, 1, 5, tzinfo=UTC)


@pytest.fixture
def request_payload() -> dict:
    """Gumagawa ng valid technical analysis request payload."""

    return {
        "series_id": 1,
        "timeframe": "M5",
        "start": "2026-01-05T00:05:00Z",
        "end": "2026-01-05T00:25:00Z",
        "indicators": [
            {
                "type": "ema",
                "period": 20,
            },
            {
                "type": "macd",
                "fast_period": 12,
                "slow_period": 26,
                "signal_period": 9,
            },
        ],
        "market_structure": False,
    }


def test_valid_request_converts_to_domain_spec(
    request_payload,
):
    """Tinitiyak na tama ang conversion mula JSON request patungong domain."""

    request = TechnicalAnalysisRequest.model_validate(request_payload)

    spec = request.to_spec(now=BASE_TIME + timedelta(hours=1))

    assert request.series_id == 1
    assert request.timeframe == Timeframe.M5

    assert spec.indicators == (
        EMAConfig(period=20),
        MACDConfig(
            fast_period=12,
            slow_period=26,
            signal_period=9,
        ),
    )

    assert spec.as_of == spec.end


def test_request_normalizes_timestamp_to_utc(
    request_payload,
):
    """Tinitiyak na kino-convert sa UTC ang timezone-aware timestamp."""

    request_payload["start"] = "2026-01-05T08:05:00+08:00"

    request = TechnicalAnalysisRequest.model_validate(request_payload)

    assert request.start == (BASE_TIME + timedelta(minutes=5))

    assert request.start.utcoffset() == timedelta(0)


@pytest.mark.parametrize(
    "field,value",
    [
        ("series_id", 0),
        ("series_id", True),
        ("series_id", "1"),
        ("series_id", 9_223_372_036_854_775_808),
        ("timeframe", "M3"),
        ("start", "2026-01-05T00:05:00"),
        ("start", "2026-01-05T00:06:00Z"),
        ("start", 1767571500),
        ("end", "2026-01-05T00:00:00Z"),
        ("market_structure", "true"),
    ],
)
def test_invalid_request_fields_are_rejected(
    request_payload,
    field,
    value,
):
    """Tinitiyak na nire-reject ang invalid request fields."""

    request_payload[field] = value

    with pytest.raises(ValidationError):
        TechnicalAnalysisRequest.model_validate(request_payload)


@pytest.mark.parametrize(
    "indicator",
    [
        {"type": "unsupported"},
        {"type": "ema", "period": 1},
        {"type": "ema", "period": 501},
        {"type": "ema", "period": True},
        {"type": "ema", "period": "20"},
        {"type": "ema", "fast_period": 12},
        {
            "type": "macd",
            "fast_period": 26,
            "slow_period": 12,
        },
        {
            "type": "macd",
            "signal_period": 201,
        },
        {"period": 20},
    ],
)
def test_invalid_indicator_configs_are_rejected(
    request_payload,
    indicator,
):
    """Tinitiyak na nire-reject ang invalid indicator configurations."""

    request_payload["indicators"] = [indicator]

    with pytest.raises(ValidationError):
        TechnicalAnalysisRequest.model_validate(request_payload)


def test_duplicate_indicators_are_rejected(
    request_payload,
):
    """Tinitiyak na hindi maaaring maulit ang parehong indicator config."""

    request_payload["indicators"] = [
        {"type": "ema", "period": 20},
        {"type": "ema", "period": 20},
    ]

    with pytest.raises(
        ValidationError,
        match="Duplicate indicator",
    ):
        TechnicalAnalysisRequest.model_validate(request_payload)


def test_different_periods_are_allowed(
    request_payload,
):
    """Tinitiyak na maaaring gumamit ng maraming EMA periods."""

    request_payload["indicators"] = [
        {"type": "ema", "period": 20},
        {"type": "ema", "period": 50},
    ]

    request = TechnicalAnalysisRequest.model_validate(request_payload)

    assert len(request.indicators) == 2


def test_indicator_limit_is_enforced(
    request_payload,
):
    """Tinitiyak na hindi lalampas sa allowed indicator count."""

    request_payload["indicators"] = [
        {"type": "ema", "period": period} for period in range(2, 13)
    ]

    with pytest.raises(ValidationError):
        TechnicalAnalysisRequest.model_validate(request_payload)


def test_structure_only_request_is_allowed(
    request_payload,
):
    """Tinitiyak na valid ang market structure-only request."""

    request_payload["indicators"] = []
    request_payload["market_structure"] = True

    request = TechnicalAnalysisRequest.model_validate(request_payload)

    spec = request.to_spec(now=BASE_TIME + timedelta(hours=1))

    assert spec.indicators == ()
    assert spec.market_structure is True


def test_empty_analysis_selection_is_rejected(
    request_payload,
):
    """Tinitiyak na may requested analysis component."""

    request_payload["indicators"] = []
    request_payload["market_structure"] = False

    with pytest.raises(ValidationError):
        TechnicalAnalysisRequest.model_validate(request_payload)


def test_unknown_request_fields_are_rejected(
    request_payload,
):
    """Tinitiyak na hindi tinatanggap ang unsupported request fields."""

    request_payload["unknown_field"] = "unexpected"

    with pytest.raises(ValidationError):
        TechnicalAnalysisRequest.model_validate(request_payload)


def test_client_cannot_override_analysis_cutoff(
    request_payload,
):
    """Tinitiyak na server-derived ang analysis cutoff."""

    request_payload["as_of"] = "2026-01-05T00:15:00Z"

    with pytest.raises(ValidationError):
        TechnicalAnalysisRequest.model_validate(request_payload)


def test_cutoff_does_not_exceed_current_time(
    request_payload,
):
    """Tinitiyak na hindi lumalagpas sa current server time ang cutoff."""

    request = TechnicalAnalysisRequest.model_validate(request_payload)

    now = BASE_TIME + timedelta(minutes=12)

    spec = request.to_spec(now=now)

    assert spec.as_of == now
    assert spec.as_of < spec.end


def test_future_only_range_is_rejected(
    request_payload,
):
    """Tinitiyak na nire-reject ang range na hindi pa nagsisimula."""

    request = TechnicalAnalysisRequest.model_validate(request_payload)

    with pytest.raises(InvalidAnalysisSpecError):
        request.to_spec(now=BASE_TIME)


# ============================================================
# Response serialization tests
# ============================================================


@pytest.fixture
def service_result() -> TechnicalAnalysisServiceResult:
    """Gumagawa ng tunay na calculation result nang walang database."""

    candles = tuple(
        AnalysisCandle(
            series_id=1,
            timeframe=Timeframe.M5,
            open_time=(BASE_TIME + timedelta(minutes=minute)),
            open=Decimal("2000.00000000"),
            high=Decimal("2010.00000000"),
            low=Decimal("1990.00000000"),
            close=Decimal("2005.00000000"),
            is_complete=True,
            revision_number=1,
        )
        for minute in (0, 5, 10, 15, 20)
    )

    dataset = AnalysisDataset(
        series_id=1,
        timeframe=Timeframe.M5,
        candles=candles,
    )

    spec = AnalysisSpec(
        start=BASE_TIME + timedelta(minutes=5),
        end=BASE_TIME + timedelta(minutes=25),
        as_of=BASE_TIME + timedelta(minutes=25),
        indicators=(
            SMAConfig(period=2),
            MACDConfig(),
        ),
    )

    analysis = TechnicalAnalysisEngine().calculate(
        dataset=dataset,
        spec=spec,
    )

    return TechnicalAnalysisServiceResult(
        series=SeriesMetadata(
            id=1,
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


def test_service_result_maps_to_api_response(
    service_result,
):
    """Tinitiyak na kino-convert ang buong service result sa response."""

    response = build_technical_analysis_response(service_result)

    assert isinstance(
        response,
        TechnicalAnalysisResponse,
    )

    assert response.series_id == 1
    assert response.series.id == 1
    assert response.timeframe == Timeframe.M5

    assert len(response.indicators) == 2
    assert response.market_structure is None

    assert response.provenance.input_candle_count == 5
    assert response.provenance.output_candle_count == 4

    assert response.calculation_version == (
        service_result.provenance.calculation_version
    )


def test_response_serializes_indicators_correctly(
    service_result,
):
    """Tinitiyak na tama ang numerical at null indicator outputs."""

    response = build_technical_analysis_response(service_result)

    payload = response.model_dump(mode="json")

    sma = payload["indicators"][0]
    macd = payload["indicators"][1]

    assert sma["type"] == "sma"
    assert sma["indicator_id"] == "sma_2"
    assert sma["parameters"] == {"period": 2}

    assert sma["points"][0]["value"] == pytest.approx(2005.0)

    assert macd["type"] == "macd"
    assert macd["indicator_id"] == "macd_12_26_9"

    assert macd["points"][0]["macd"] is None
    assert macd["points"][0]["signal"] is None
    assert macd["points"][0]["histogram"] is None


def test_response_serializes_utc_timestamps(
    service_result,
):
    """Tinitiyak na ISO 8601 UTC Z format ang response timestamps."""

    response = build_technical_analysis_response(service_result)

    payload = response.model_dump(mode="json")

    assert payload["analysis_range"]["start"] == ("2026-01-05T00:05:00Z")

    first_point = payload["indicators"][0]["points"][0]

    assert first_point["open_time"] == ("2026-01-05T00:05:00Z")

    assert first_point["available_at"] == ("2026-01-05T00:10:00Z")


def test_market_structure_serialization(
    service_result,
):
    """Tinitiyak na tama ang structure timestamps at Decimal prices."""

    pivot_time = BASE_TIME + timedelta(minutes=5)
    confirmed_at = BASE_TIME + timedelta(minutes=20)

    swing = ClassifiedSwingPoint(
        point=SwingPoint(
            swing_type=SwingType.HIGH,
            price=Decimal("2010.12345678"),
            pivot_open_time=pivot_time,
            confirmed_at=confirmed_at,
        ),
        classification=SwingClassification.INITIAL,
    )

    level = CandidateLevel(
        type=LevelType.RESISTANCE,
        price=Decimal("2010.12345678"),
        source_pivot_open_time=pivot_time,
        available_at=confirmed_at,
    )

    market_structure = MarketStructureResult(
        direction=MarketStructureDirection.UNDETERMINED,
        as_of=service_result.analysis.as_of,
        swings=(swing,),
        candidate_levels=(level,),
        latest_high=swing,
        latest_low=None,
        availability=AnalysisAvailability.AVAILABLE,
        metadata=(service_result.analysis.indicators[0].metadata),
    )

    updated_analysis = replace(
        service_result.analysis,
        market_structure=market_structure,
    )

    updated_result = replace(
        service_result,
        analysis=updated_analysis,
    )

    response = build_technical_analysis_response(updated_result)

    payload = response.model_dump(mode="json")

    structure = payload["market_structure"]
    event = structure["events"][0]

    assert structure["state"]["trend"] == "undetermined"

    assert event["type"] == "high"
    assert event["classification"] == "initial"
    assert event["price"] == "2010.12345678"

    assert event["pivot_open_time"] == ("2026-01-05T00:05:00Z")

    assert event["confirmation_open_time"] == ("2026-01-05T00:15:00Z")

    assert event["available_at"] == ("2026-01-05T00:20:00Z")

    assert structure["candidate_levels"][0]["price"] == ("2010.12345678")

    assert structure["state"]["latest_swing_low"] is None


@pytest.mark.parametrize(
    "value",
    [
        float("nan"),
        float("inf"),
        float("-inf"),
    ],
)
def test_nonfinite_indicator_values_are_rejected(value):
    """Tinitiyak na hindi lumalabas sa API ang NaN at Infinity."""

    with pytest.raises(ValidationError):
        IndicatorPointResponse(
            open_time=BASE_TIME,
            available_at=(BASE_TIME + timedelta(minutes=5)),
            value=value,
        )


def test_provenance_is_included_in_json(
    service_result,
):
    """Tinitiyak na kasama ang dataset identity sa serialized response."""

    response = build_technical_analysis_response(service_result)

    payload = response.model_dump(mode="json")

    provenance = payload["provenance"]

    assert provenance["input_fingerprint"] == (
        service_result.provenance.input_fingerprint
    )

    assert provenance["output_fingerprint"] == (
        service_result.provenance.output_fingerprint
    )

    assert provenance["snapshot_mode"] == "repeatable_read"
    assert provenance["revision_policy"] == "latest_canonical"
