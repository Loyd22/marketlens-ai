"""Unit tests for technical analysis domain contracts."""

from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.market_data.contracts import Timeframe
from app.technical_analysis.contracts import (
    AnalysisAvailability,
    AnalysisCandle,
    AnalysisDataset,
    AnalysisResult,
    AnalysisSpec,
    ATRConfig,
    CalculationMetadata,
    EMAConfig,
    IndicatorPoint,
    IndicatorResult,
    MACDConfig,
    MACDPoint,
    MACDResult,
    QualityWarning,
    QualityWarningCode,
    RSIConfig,
    SMAConfig,
    get_indicator_id,
)
from app.technical_analysis.exceptions import (
    AnalysisLimitExceededError,
    InvalidAnalysisInputError,
    InvalidIndicatorConfigError,
    NumericalCalculationError,
    TechnicalAnalysisError,
)

BASE_TIME = datetime(2026, 11, 16, 10, tzinfo=timezone.utc)
CLOSE_TIME = BASE_TIME + timedelta(hours=1)


@pytest.fixture
def candle() -> AnalysisCandle:
    """Gumagawa ng reusable historical candle para sa tests."""

    return AnalysisCandle(
        series_id=1,
        timeframe=Timeframe.H1,
        open_time=BASE_TIME,
        open=Decimal("2600.12345678"),
        high=Decimal("2610.00000000"),
        low=Decimal("2598.00000000"),
        close=Decimal("2605.00000000"),
        is_complete=True,
        revision_number=1,
    )


@pytest.fixture
def metadata() -> CalculationMetadata:
    """Gumagawa ng sample calculation metadata."""

    return CalculationMetadata(
        calculation_start=BASE_TIME,
        output_start=BASE_TIME,
        output_end=CLOSE_TIME,
        warmup_requested=100,
        warmup_used=0,
        input_candle_count=1,
        calculation_version="1.0",
    )


# ============================================================
# Historical candle contracts
# ============================================================


def test_analysis_candle_preserves_decimal_prices(
    candle: AnalysisCandle,
) -> None:
    """Sinisigurong hindi nawawala ang original price precision."""

    assert isinstance(candle.open, Decimal)
    assert candle.open == Decimal("2600.12345678")
    assert candle.timeframe is Timeframe.H1
    assert candle.is_complete is True
    assert candle.revision_number == 1


def test_analysis_candle_is_frozen(
    candle: AnalysisCandle,
) -> None:
    """Sinisigurong hindi basta mababago ang candle fields."""

    with pytest.raises(FrozenInstanceError):
        candle.close = Decimal("2700")


def test_analysis_dataset_preserves_candles(
    candle: AnalysisCandle,
) -> None:
    """Sinisigurong naitatago ang candle collection sa dataset."""

    dataset = AnalysisDataset(
        series_id=1,
        timeframe=Timeframe.H1,
        candles=(candle,),
    )

    assert dataset.series_id == 1
    assert dataset.timeframe is Timeframe.H1
    assert dataset.candles == (candle,)
    assert isinstance(dataset.candles, tuple)


def test_analysis_dataset_supports_empty_history() -> None:
    """Sinisigurong nare-represent ang walang historical data."""

    dataset = AnalysisDataset(
        series_id=1,
        timeframe=Timeframe.H1,
        candles=(),
    )

    assert dataset.candles == ()


# ============================================================
# Indicator configurations
# ============================================================


def test_default_indicator_periods() -> None:
    """Sinisigurong nasusunod ang approved default parameters."""

    assert SMAConfig().period == 20
    assert EMAConfig().period == 20
    assert RSIConfig().period == 14
    assert ATRConfig().period == 14

    macd = MACDConfig()

    assert macd.fast_period == 12
    assert macd.slow_period == 26
    assert macd.signal_period == 9


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        (SMAConfig(period=20), "sma_20"),
        (EMAConfig(period=20), "ema_20"),
        (EMAConfig(period=50), "ema_50"),
        (EMAConfig(period=200), "ema_200"),
        (RSIConfig(period=14), "rsi_14"),
        (ATRConfig(period=14), "atr_14"),
        (MACDConfig(), "macd_12_26_9"),
        (
            MACDConfig(
                fast_period=5,
                slow_period=15,
                signal_period=3,
            ),
            "macd_5_15_3",
        ),
    ],
)
def test_indicator_identifier(config, expected: str) -> None:
    """Sinisigurong deterministic ang indicator identifiers."""

    assert get_indicator_id(config) == expected


def test_indicator_configuration_is_frozen() -> None:
    """Sinisigurong immutable ang indicator configuration."""

    config = EMAConfig(period=20)

    with pytest.raises(FrozenInstanceError):
        config.period = 50


def test_unsupported_configuration_raises_error() -> None:
    """Sinisigurong nare-reject ang unsupported configuration type."""

    with pytest.raises(InvalidIndicatorConfigError):
        get_indicator_id(object())


# ============================================================
# Analysis specification
# ============================================================


def test_analysis_spec_preserves_requested_configuration() -> None:
    """Sinisigurong tama ang requested range at indicators."""

    spec = AnalysisSpec(
        start=BASE_TIME,
        end=CLOSE_TIME,
        as_of=CLOSE_TIME,
        indicators=(EMAConfig(), RSIConfig()),
    )

    assert spec.start == BASE_TIME
    assert spec.end == CLOSE_TIME
    assert spec.as_of == CLOSE_TIME
    assert len(spec.indicators) == 2


# ============================================================
# Numerical output contracts
# ============================================================


def test_indicator_point_supports_unavailable_value() -> None:
    """Sinisigurong null ang representation ng unavailable value."""

    point = IndicatorPoint(
        open_time=BASE_TIME,
        available_at=CLOSE_TIME,
        value=None,
    )

    assert point.value is None
    assert point.open_time == BASE_TIME
    assert point.available_at == CLOSE_TIME


def test_indicator_point_preserves_valid_zero() -> None:
    """Sinisigurong hindi napapalitan ng None ang valid zero."""

    point = IndicatorPoint(
        open_time=BASE_TIME,
        available_at=CLOSE_TIME,
        value=0.0,
    )

    assert point.value == 0.0
    assert point.value is not None


def test_macd_point_supports_partial_availability() -> None:
    """Sinisigurong independent ang availability ng MACD outputs."""

    point = MACDPoint(
        open_time=BASE_TIME,
        available_at=CLOSE_TIME,
        macd=5.0,
        signal=None,
        histogram=None,
    )

    assert point.macd == 5.0
    assert point.signal is None
    assert point.histogram is None


def test_indicator_result_identifier(
    metadata: CalculationMetadata,
) -> None:
    """Sinisigurong tama ang identifier ng indicator result."""

    result = IndicatorResult(
        config=EMAConfig(period=50),
        points=(),
        availability=AnalysisAvailability.NO_DATA,
        metadata=metadata,
    )

    assert result.indicator_id == "ema_50"
    assert result.warnings == ()


def test_macd_result_identifier(
    metadata: CalculationMetadata,
) -> None:
    """Sinisigurong tama ang identifier ng MACD result."""

    result = MACDResult(
        config=MACDConfig(),
        points=(),
        availability=AnalysisAvailability.NO_DATA,
        metadata=metadata,
    )

    assert result.indicator_id == "macd_12_26_9"


# ============================================================
# Data quality and complete analysis result
# ============================================================


def test_quality_warning_is_independent_of_availability(
    metadata: CalculationMetadata,
) -> None:
    """Sinisigurong magkaiba ang availability at data quality."""

    warning = QualityWarning(
        code=QualityWarningCode.COVERAGE_UNVERIFIED,
        message="Historical coverage has not been verified.",
    )

    point = IndicatorPoint(
        open_time=BASE_TIME,
        available_at=CLOSE_TIME,
        value=2605.0,
    )

    result = IndicatorResult(
        config=EMAConfig(),
        points=(point,),
        availability=AnalysisAvailability.AVAILABLE,
        metadata=metadata,
        warnings=(warning,),
    )

    assert result.availability is AnalysisAvailability.AVAILABLE
    assert len(result.warnings) == 1
    assert result.warnings[0].code is QualityWarningCode.COVERAGE_UNVERIFIED


def test_analysis_result_supports_no_data() -> None:
    """Sinisigurong nare-represent ang no-data analysis result."""

    result = AnalysisResult(
        series_id=1,
        timeframe=Timeframe.H1,
        start=BASE_TIME,
        end=CLOSE_TIME,
        as_of=CLOSE_TIME,
        indicators=(),
        availability=AnalysisAvailability.NO_DATA,
    )

    assert result.availability is AnalysisAvailability.NO_DATA
    assert result.indicators == ()
    assert result.warnings == ()


# ============================================================
# Domain exception hierarchy
# ============================================================


@pytest.mark.parametrize(
    "error_type",
    [
        InvalidAnalysisInputError,
        InvalidIndicatorConfigError,
        AnalysisLimitExceededError,
        NumericalCalculationError,
    ],
)
def test_exception_hierarchy(
    error_type: type[TechnicalAnalysisError],
) -> None:
    """Sinisigurong iisa ang parent technical analysis exception."""

    with pytest.raises(TechnicalAnalysisError):
        raise error_type("Test domain error")
