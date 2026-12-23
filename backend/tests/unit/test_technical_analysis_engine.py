from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from app.technical_analysis.engine import (
    CALCULATION_VERSION,
    TechnicalAnalysisEngine,
)

from app.market_data.contracts import Timeframe
from app.technical_analysis.contracts import (
    AnalysisAvailability,
    AnalysisCandle,
    AnalysisDataset,
    AnalysisSpec,
    ATRConfig,
    EMAConfig,
    IndicatorResult,
    MACDConfig,
    MACDResult,
    QualityWarningCode,
    RSIConfig,
    SMAConfig,
)
from app.technical_analysis.exceptions import TechnicalAnalysisError
from app.technical_analysis.indicators.ema import calculate_ema

BASE_TIME = datetime(2026, 12, 1, tzinfo=UTC)

RTOL = 1e-12
ATOL = 1e-9


def make_candle(
    offset: int,
    price: int = 2000,
) -> AnalysisCandle:
    """Gumagawa ng valid candle para sa engine tests."""

    close = Decimal(price)

    return AnalysisCandle(
        series_id=1,
        timeframe=Timeframe.M1,
        open_time=BASE_TIME + timedelta(minutes=offset),
        open=close,
        high=close + Decimal("1"),
        low=close - Decimal("1"),
        close=close,
        is_complete=True,
    )


def make_dataset(count: int) -> AnalysisDataset:
    """Gumagawa ng chronological dataset na may constant prices."""

    return AnalysisDataset(
        series_id=1,
        timeframe=Timeframe.M1,
        candles=tuple(make_candle(index) for index in range(count)),
    )


def make_spec(
    start: int,
    end: int,
    indicators: tuple,
) -> AnalysisSpec:
    """Gumagawa ng sample analysis request."""

    return AnalysisSpec(
        start=BASE_TIME + timedelta(minutes=start),
        end=BASE_TIME + timedelta(minutes=end),
        as_of=BASE_TIME + timedelta(minutes=end),
        indicators=indicators,
    )


def test_engine_calculates_all_five_indicators():
    """Sinisiguro na kayang kalkulahin ng engine ang lahat ng indicators."""

    dataset = make_dataset(60)

    spec = make_spec(
        50,
        60,
        (
            SMAConfig(period=3),
            EMAConfig(period=3),
            RSIConfig(period=3),
            MACDConfig(
                fast_period=2,
                slow_period=3,
                signal_period=2,
            ),
            ATRConfig(period=3),
        ),
    )

    result = TechnicalAnalysisEngine().calculate(dataset, spec)

    assert len(result.indicators) == 5

    assert result.availability == AnalysisAvailability.AVAILABLE

    results = {item.indicator_id: item for item in result.indicators}

    expected = {
        "sma_3": 2000.0,
        "ema_3": 2000.0,
        "rsi_3": 50.0,
        "atr_3": 2.0,
    }

    for indicator_id, expected_value in expected.items():
        indicator = results[indicator_id]

        assert isinstance(indicator, IndicatorResult)

        assert len(indicator.points) == 10

        assert all(
            point.value
            == pytest.approx(
                expected_value,
                rel=RTOL,
                abs=ATOL,
            )
            for point in indicator.points
        )

    macd = results["macd_2_3_2"]

    assert isinstance(macd, MACDResult)

    assert len(macd.points) == 10

    for point in macd.points:
        assert point.macd == pytest.approx(0.0, abs=ATOL)
        assert point.signal == pytest.approx(0.0, abs=ATOL)
        assert point.histogram == pytest.approx(0.0, abs=ATOL)


def test_engine_preserves_requested_indicator_order():
    """Sinisiguro na pareho ang request at result indicator order."""

    dataset = make_dataset(40)

    spec = make_spec(
        30,
        40,
        (
            RSIConfig(period=2),
            SMAConfig(period=3),
            EMAConfig(period=2),
        ),
    )

    result = TechnicalAnalysisEngine().calculate(dataset, spec)

    assert tuple(indicator.indicator_id for indicator in result.indicators) == (
        "rsi_2",
        "sma_3",
        "ema_2",
    )


def test_engine_trims_warmup_candles():
    """Sinisiguro na hindi kasama ang warm-up candles sa final output."""

    dataset = make_dataset(20)

    spec = make_spec(
        15,
        20,
        (SMAConfig(period=3),),
    )

    result = TechnicalAnalysisEngine().calculate(dataset, spec)

    indicator = result.indicators[0]

    assert len(indicator.points) == 5

    assert indicator.points[0].open_time == (BASE_TIME + timedelta(minutes=15))

    assert indicator.points[-1].open_time == (BASE_TIME + timedelta(minutes=19))

    assert indicator.metadata.warmup_requested == 2
    assert indicator.metadata.warmup_used == 2
    assert indicator.metadata.input_candle_count == 7

    assert indicator.metadata.calculation_start == (BASE_TIME + timedelta(minutes=13))


def test_engine_uses_correct_available_at():
    """Sinisiguro na available lamang ang indicator pagkatapos ng close."""

    dataset = make_dataset(10)

    spec = make_spec(
        5,
        10,
        (SMAConfig(period=2),),
    )

    result = TechnicalAnalysisEngine().calculate(dataset, spec)

    for point in result.indicators[0].points:
        assert point.available_at == (point.open_time + timedelta(minutes=1))

        assert point.available_at <= spec.as_of


def test_engine_uses_independent_warmup_windows():
    """Sinisiguro na may sariling warm-up window ang bawat indicator."""

    dataset = make_dataset(60)

    spec = make_spec(
        50,
        60,
        (
            SMAConfig(period=3),
            EMAConfig(period=3),
            RSIConfig(period=3),
            ATRConfig(period=3),
        ),
    )

    result = TechnicalAnalysisEngine().calculate(dataset, spec)

    warmup_counts = {
        item.indicator_id: item.metadata.warmup_used for item in result.indicators
    }

    assert warmup_counts == {
        "sma_3": 2,
        "ema_3": 15,
        "rsi_3": 30,
        "atr_3": 30,
    }


def test_engine_matches_direct_ema_calculation():
    """Kinukumpara ang integrated EMA sa independent calculator output."""

    dataset = AnalysisDataset(
        series_id=1,
        timeframe=Timeframe.M1,
        candles=tuple(make_candle(index, 2000 + index % 7) for index in range(50)),
    )

    spec = make_spec(
        40,
        50,
        (EMAConfig(period=3),),
    )

    result = TechnicalAnalysisEngine().calculate(dataset, spec)

    # EMA(3) requires 15 preceding warm-up candles.
    window_closes = tuple(float(candle.close) for candle in dataset.candles[25:])

    expected = calculate_ema(
        window_closes,
        period=3,
    )[15:]

    actual = tuple(point.value for point in result.indicators[0].points)

    assert actual == pytest.approx(
        expected,
        rel=RTOL,
        abs=ATOL,
    )


def test_engine_no_data():
    """Sinisiguro ang NO_DATA kapag walang candles."""

    dataset = make_dataset(0)

    spec = make_spec(
        0,
        10,
        (
            SMAConfig(period=3),
            MACDConfig(),
        ),
    )

    result = TechnicalAnalysisEngine().calculate(dataset, spec)

    assert result.availability == AnalysisAvailability.NO_DATA

    for indicator in result.indicators:
        assert indicator.points == ()
        assert indicator.availability == AnalysisAvailability.NO_DATA
        assert indicator.metadata.calculation_start is None


def test_engine_no_output_candles():
    """Sinisiguro na NO_DATA kung warm-up candles lamang ang available."""

    dataset = make_dataset(5)

    spec = make_spec(
        5,
        10,
        (EMAConfig(period=3),),
    )

    result = TechnicalAnalysisEngine().calculate(dataset, spec)

    assert result.availability == AnalysisAvailability.NO_DATA

    indicator = result.indicators[0]

    assert indicator.points == ()
    assert indicator.metadata.input_candle_count == 0


def test_engine_insufficient_history():
    """Sinisiguro ang INSUFFICIENT_HISTORY kapag walang valid values."""

    dataset = make_dataset(3)

    spec = make_spec(
        0,
        3,
        (SMAConfig(period=5),),
    )

    result = TechnicalAnalysisEngine().calculate(dataset, spec)

    assert result.availability == (AnalysisAvailability.INSUFFICIENT_HISTORY)

    indicator = result.indicators[0]

    assert len(indicator.points) == 3

    assert all(point.value is None for point in indicator.points)


def test_engine_partial_availability():
    """Sinisiguro ang PARTIALLY_AVAILABLE kapag may null at valid values."""

    dataset = make_dataset(5)

    spec = make_spec(
        0,
        5,
        (SMAConfig(period=3),),
    )

    result = TechnicalAnalysisEngine().calculate(dataset, spec)

    assert result.availability == (AnalysisAvailability.PARTIALLY_AVAILABLE)

    values = tuple(point.value for point in result.indicators[0].points)

    assert values == (
        None,
        None,
        2000.0,
        2000.0,
        2000.0,
    )


def test_engine_mixed_indicator_availability():
    """Sinusuri ang overall status kapag magkaiba ang indicator availability."""

    dataset = make_dataset(5)

    spec = make_spec(
        3,
        5,
        (
            SMAConfig(period=2),
            RSIConfig(period=14),
        ),
    )

    result = TechnicalAnalysisEngine().calculate(dataset, spec)

    assert result.indicators[0].availability == (AnalysisAvailability.AVAILABLE)

    assert result.indicators[1].availability == (
        AnalysisAvailability.INSUFFICIENT_HISTORY
    )

    assert result.availability == (AnalysisAvailability.PARTIALLY_AVAILABLE)


def test_engine_partial_macd_availability():
    """Sinisiguro na partial ang MACD kapag wala pang signal at histogram."""

    dataset = make_dataset(3)

    spec = make_spec(
        0,
        3,
        (
            MACDConfig(
                fast_period=2,
                slow_period=3,
                signal_period=2,
            ),
        ),
    )

    result = TechnicalAnalysisEngine().calculate(dataset, spec)

    indicator = result.indicators[0]

    assert isinstance(indicator, MACDResult)

    assert indicator.availability == (AnalysisAvailability.PARTIALLY_AVAILABLE)

    assert indicator.points[-1].macd is not None
    assert indicator.points[-1].signal is None
    assert indicator.points[-1].histogram is None


def test_engine_limited_warmup_warning():
    """Sinisiguro na may warning kapag kulang ang warm-up history."""

    dataset = make_dataset(5)

    spec = make_spec(
        3,
        5,
        (EMAConfig(period=2),),
    )

    result = TechnicalAnalysisEngine().calculate(dataset, spec)

    indicator = result.indicators[0]

    assert indicator.availability == AnalysisAvailability.AVAILABLE

    assert indicator.metadata.warmup_requested == 10
    assert indicator.metadata.warmup_used == 3

    assert QualityWarningCode.LIMITED_WARMUP in {
        warning.code for warning in indicator.warnings
    }


def test_engine_preserves_timestamp_gaps():
    """Sinisiguro na hindi gumagawa ng artificial candles ang engine."""

    dataset = AnalysisDataset(
        series_id=1,
        timeframe=Timeframe.M1,
        candles=(
            make_candle(0),
            make_candle(1),
            make_candle(3),
            make_candle(4),
        ),
    )

    spec = make_spec(
        0,
        5,
        (SMAConfig(period=2),),
    )

    result = TechnicalAnalysisEngine().calculate(dataset, spec)

    indicator = result.indicators[0]

    assert len(indicator.points) == 4

    assert tuple(point.open_time for point in indicator.points) == tuple(
        candle.open_time for candle in dataset.candles
    )

    assert QualityWarningCode.UNKNOWN_GAP in {
        warning.code for warning in indicator.warnings
    }


def test_engine_warns_about_unverified_coverage():
    """Sinisiguro na transparent ang unverified historical coverage."""

    dataset = make_dataset(10)

    spec = make_spec(
        5,
        10,
        (SMAConfig(period=3),),
    )

    result = TechnicalAnalysisEngine().calculate(dataset, spec)

    assert QualityWarningCode.COVERAGE_UNVERIFIED in {
        warning.code for warning in result.warnings
    }


def test_engine_adding_indicator_preserves_existing_results():
    """Sinisiguro na hindi binabago ng bagong indicator ang lumang result."""

    dataset = AnalysisDataset(
        series_id=1,
        timeframe=Timeframe.M1,
        candles=tuple(make_candle(index, 2000 + index % 9) for index in range(60)),
    )

    first_spec = make_spec(
        50,
        60,
        (EMAConfig(period=3),),
    )

    expanded_spec = make_spec(
        50,
        60,
        (
            EMAConfig(period=3),
            RSIConfig(period=5),
            ATRConfig(period=4),
        ),
    )

    engine = TechnicalAnalysisEngine()

    first = engine.calculate(dataset, first_spec)
    expanded = engine.calculate(dataset, expanded_spec)

    assert first.indicators[0] == expanded.indicators[0]


def test_engine_prefix_invariance():
    """Sinisiguro na hindi binabago ng future candles ang past results."""

    candles = tuple(make_candle(index, 2000 + index % 11) for index in range(60))

    original_dataset = AnalysisDataset(
        series_id=1,
        timeframe=Timeframe.M1,
        candles=candles[:50],
    )

    extended_dataset = AnalysisDataset(
        series_id=1,
        timeframe=Timeframe.M1,
        candles=candles,
    )

    indicators = (
        SMAConfig(period=3),
        EMAConfig(period=3),
        RSIConfig(period=3),
        MACDConfig(2, 3, 2),
        ATRConfig(period=3),
    )

    engine = TechnicalAnalysisEngine()

    original = engine.calculate(
        original_dataset,
        make_spec(40, 50, indicators),
    )

    extended = engine.calculate(
        extended_dataset,
        make_spec(40, 60, indicators),
    )

    for first, second in zip(
        original.indicators,
        extended.indicators,
        strict=True,
    ):
        assert second.points[: len(first.points)] == first.points


def test_engine_rejects_future_candles():
    """Sinisiguro na nire-reject ang candle na hindi pa complete sa as_of."""

    dataset = make_dataset(10)

    spec = AnalysisSpec(
        start=BASE_TIME,
        end=BASE_TIME + timedelta(minutes=10),
        as_of=BASE_TIME + timedelta(minutes=9, seconds=30),
        indicators=(SMAConfig(period=3),),
    )

    with pytest.raises(TechnicalAnalysisError):
        TechnicalAnalysisEngine().calculate(dataset, spec)


def test_engine_records_metadata():
    """Sinisiguro na tama ang recorded calculation metadata."""

    dataset = make_dataset(20)

    spec = make_spec(
        15,
        20,
        (SMAConfig(period=3),),
    )

    result = TechnicalAnalysisEngine().calculate(dataset, spec)

    metadata = result.indicators[0].metadata

    assert metadata.calculation_version == CALCULATION_VERSION

    assert metadata.output_start == spec.start
    assert metadata.output_end == spec.end

    assert result.series_id == dataset.series_id
    assert result.timeframe == dataset.timeframe
    assert result.as_of == spec.as_of


def test_engine_is_deterministic():
    """Sinisiguro na pareho ang result kapag pareho ang inputs."""

    dataset = make_dataset(50)

    spec = make_spec(
        40,
        50,
        (
            SMAConfig(period=3),
            EMAConfig(period=3),
            RSIConfig(period=3),
        ),
    )

    engine = TechnicalAnalysisEngine()

    first = engine.calculate(dataset, spec)
    second = engine.calculate(dataset, spec)

    assert first == second
