from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.market_data.contracts import Timeframe
from app.technical_analysis.contracts import (
    AnalysisAvailability,
    AnalysisCandle,
    AnalysisDataset,
    AnalysisSpec,
    EMAConfig,
    MarketStructureDirection,
    QualityWarningCode,
    SMAConfig,
)
from app.technical_analysis.engine import TechnicalAnalysisEngine
from app.technical_analysis.exceptions import (
    InvalidAnalysisSpecError,
    InvalidIndicatorConfigError,
)
from app.technical_analysis.warmup import (
    STRUCTURAL_CONTEXT_CANDLES,
    build_warmup_plan,
    select_structure_window,
)

BASE_TIME = datetime(2026, 12, 1, tzinfo=UTC)


def make_dataset(count: int) -> AnalysisDataset:
    """Gumagawa ng sample chronological dataset para sa integration tests."""

    candles = []

    for index in range(count):
        price = Decimal(2000 + index % 7)

        candles.append(
            AnalysisCandle(
                series_id=1,
                timeframe=Timeframe.M1,
                open_time=BASE_TIME + timedelta(minutes=index),
                open=price,
                high=price + Decimal("1"),
                low=price - Decimal("1"),
                close=price,
                is_complete=True,
            )
        )

    return AnalysisDataset(
        series_id=1,
        timeframe=Timeframe.M1,
        candles=tuple(candles),
    )


def make_bullish_dataset() -> AnalysisDataset:
    """Gumagawa ng dataset na may confirmed HH at HL structure."""

    highs = (
        "100",
        "105",
        "112",
        "107",
        "103",
        "108",
        "115",
        "110",
        "106",
        "109",
        "111",
    )

    lows = (
        "95",
        "95",
        "95",
        "95",
        "90",
        "95",
        "95",
        "95",
        "92",
        "95",
        "95",
    )

    candles = tuple(
        AnalysisCandle(
            series_id=1,
            timeframe=Timeframe.M1,
            open_time=BASE_TIME + timedelta(minutes=index),
            open=Decimal(low),
            high=Decimal(high),
            low=Decimal(low),
            close=Decimal(low),
            is_complete=True,
        )
        for index, (high, low) in enumerate(zip(highs, lows, strict=True))
    )

    return AnalysisDataset(
        series_id=1,
        timeframe=Timeframe.M1,
        candles=candles,
    )


def make_spec(
    start: int,
    end: int,
    indicators: tuple = (),
    *,
    market_structure: bool = True,
) -> AnalysisSpec:
    """Gumagawa ng sample analysis specification."""

    return AnalysisSpec(
        start=BASE_TIME + timedelta(minutes=start),
        end=BASE_TIME + timedelta(minutes=end),
        as_of=BASE_TIME + timedelta(minutes=end),
        indicators=indicators,
        market_structure=market_structure,
    )


def test_numerical_only_request():
    """Sinisiguro na compatible pa rin ang numerical-only analysis."""

    dataset = make_dataset(30)

    spec = make_spec(
        20,
        30,
        (SMAConfig(period=3),),
        market_structure=False,
    )

    result = TechnicalAnalysisEngine().calculate(dataset, spec)

    assert len(result.indicators) == 1
    assert result.market_structure is None


def test_structure_only_request():
    """Sinisiguro na supported ang request na walang numerical indicator."""

    dataset = make_bullish_dataset()

    spec = make_spec(0, 11)

    result = TechnicalAnalysisEngine().calculate(dataset, spec)

    assert result.indicators == ()
    assert result.market_structure is not None

    assert result.market_structure.direction == (MarketStructureDirection.BULLISH)

    assert result.availability == AnalysisAvailability.AVAILABLE


def test_combined_analysis_request():
    """Sinisiguro na gumagana ang numerical at market structure analysis."""

    dataset = make_bullish_dataset()

    spec = make_spec(
        5,
        11,
        (SMAConfig(period=3),),
    )

    result = TechnicalAnalysisEngine().calculate(dataset, spec)

    assert len(result.indicators) == 1
    assert result.market_structure is not None

    assert result.market_structure.direction == (MarketStructureDirection.BULLISH)


def test_reject_request_without_analysis_components():
    """Sinisiguro na may requested analysis component."""

    dataset = make_dataset(10)

    spec = make_spec(
        0,
        10,
        (),
        market_structure=False,
    )

    with pytest.raises(InvalidIndicatorConfigError):
        TechnicalAnalysisEngine().calculate(dataset, spec)


def test_reject_invalid_structure_flag():
    """Sinisiguro na boolean lamang ang market_structure flag."""

    dataset = make_dataset(10)

    spec = make_spec(
        0,
        10,
        (),
        market_structure="true",
    )

    with pytest.raises(InvalidAnalysisSpecError):
        TechnicalAnalysisEngine().calculate(dataset, spec)


def test_structure_only_warmup_plan():
    """Sinusuri ang historical requirements ng structure-only request."""

    plan = build_warmup_plan(
        (),
        market_structure=True,
    )

    assert plan.requirements == ()

    assert plan.structure_context_candles == (STRUCTURAL_CONTEXT_CANDLES)

    assert plan.shared_warmup_candles == (STRUCTURAL_CONTEXT_CANDLES)


def test_combined_warmup_plan():
    """Sinisiguro na maximum requirement ang ginagamit sa shared retrieval."""

    plan = build_warmup_plan(
        (EMAConfig(period=20),),
        market_structure=True,
    )

    assert plan.requirements[0].warmup_candles == 100
    assert plan.structure_context_candles == 500
    assert plan.shared_warmup_candles == 500


def test_numerical_warmup_can_exceed_structure_context():
    """Sinisiguro na retained ang mas malaking numerical requirement."""

    plan = build_warmup_plan(
        (EMAConfig(period=500),),
        market_structure=True,
    )

    assert plan.requirements[0].warmup_candles == 2500
    assert plan.structure_context_candles == 500
    assert plan.shared_warmup_candles == 2500


def test_structure_context_is_bounded():
    """Sinisiguro na maximum 500 preceding candles ang structural context."""

    dataset = make_dataset(1000)

    spec = make_spec(900, 1000)

    window = select_structure_window(dataset, spec)

    assert window.warmup_requested == 500
    assert window.warmup_used == 500
    assert window.output_count == 100

    assert len(window.candles) == 600

    assert window.candles[0].open_time == (BASE_TIME + timedelta(minutes=400))


def test_structure_no_data():
    """Sinisiguro ang NO_DATA kapag walang market candles."""

    dataset = make_dataset(0)

    result = TechnicalAnalysisEngine().calculate(
        dataset,
        make_spec(0, 10),
    )

    structure = result.market_structure

    assert structure is not None
    assert structure.availability == AnalysisAvailability.NO_DATA

    assert structure.direction == (MarketStructureDirection.UNDETERMINED)

    assert structure.swings == ()
    assert structure.candidate_levels == ()


def test_structure_no_output_candles():
    """Sinisiguro na NO_DATA kapag preceding history lamang ang available."""

    dataset = make_dataset(10)

    result = TechnicalAnalysisEngine().calculate(
        dataset,
        make_spec(10, 20),
    )

    structure = result.market_structure

    assert structure is not None
    assert structure.availability == AnalysisAvailability.NO_DATA
    assert structure.metadata.input_candle_count == 0


def test_structure_insufficient_history():
    """Sinisiguro na insufficient history kapag kulang sa limang candles."""

    dataset = make_dataset(4)

    result = TechnicalAnalysisEngine().calculate(
        dataset,
        make_spec(0, 4),
    )

    structure = result.market_structure

    assert structure is not None

    assert structure.availability == (AnalysisAvailability.INSUFFICIENT_HISTORY)

    assert structure.direction == (MarketStructureDirection.UNDETERMINED)


def test_available_but_undetermined_structure():
    """Sinisiguro na valid result ang undetermined kapag sapat ang candles."""

    dataset = make_dataset(5)

    result = TechnicalAnalysisEngine().calculate(
        dataset,
        make_spec(0, 5),
    )

    structure = result.market_structure

    assert structure is not None
    assert structure.availability == AnalysisAvailability.AVAILABLE

    assert structure.direction == (MarketStructureDirection.UNDETERMINED)


def test_structure_uses_preceding_swings():
    """Sinisiguro na ginagamit ang preceding swings sa classification."""

    dataset = make_bullish_dataset()

    spec = make_spec(7, 11)

    result = TechnicalAnalysisEngine().calculate(dataset, spec)

    structure = result.market_structure

    assert structure is not None

    assert structure.direction == (MarketStructureDirection.BULLISH)

    assert all(
        spec.start <= swing.point.pivot_open_time < spec.end
        for swing in structure.swings
    )

    # May historical candidate levels mula bago ang output start.
    assert any(
        level.source_pivot_open_time < spec.start
        for level in structure.candidate_levels
    )

    assert structure.latest_high is not None
    assert structure.latest_low is not None


def test_candidate_levels_respect_cutoff():
    """Sinisiguro na cutoff-confirmed levels lamang ang nire-return."""

    dataset = make_bullish_dataset()

    spec = make_spec(0, 11)

    result = TechnicalAnalysisEngine().calculate(dataset, spec)

    structure = result.market_structure

    assert structure is not None
    assert len(structure.candidate_levels) > 0

    assert all(level.available_at <= spec.as_of for level in structure.candidate_levels)

    assert all(swing.point.confirmed_at <= spec.as_of for swing in structure.swings)


def test_combined_analysis_preserves_numerical_results():
    """Sinisiguro na hindi nagbabago ang numerical indicator results."""

    dataset = make_dataset(600)

    engine = TechnicalAnalysisEngine()

    numerical_only = engine.calculate(
        dataset,
        make_spec(
            550,
            600,
            (EMAConfig(period=20),),
            market_structure=False,
        ),
    )

    combined = engine.calculate(
        dataset,
        make_spec(
            550,
            600,
            (EMAConfig(period=20),),
            market_structure=True,
        ),
    )

    assert combined.indicators == numerical_only.indicators


def test_adding_numerical_indicator_preserves_structure():
    """Sinisiguro na independent ang structural calculation window."""

    dataset = make_dataset(1000)

    engine = TechnicalAnalysisEngine()

    structure_only = engine.calculate(
        dataset,
        make_spec(900, 1000),
    )

    combined = engine.calculate(
        dataset,
        make_spec(
            900,
            1000,
            (EMAConfig(period=500),),
        ),
    )

    assert combined.market_structure == (structure_only.market_structure)


def test_structure_limited_context_warning():
    """Sinisiguro na reported ang limited structural context."""

    dataset = make_bullish_dataset()

    result = TechnicalAnalysisEngine().calculate(
        dataset,
        make_spec(0, 11),
    )

    structure = result.market_structure

    assert structure is not None

    assert structure.metadata.warmup_requested == 500
    assert structure.metadata.warmup_used == 0

    assert QualityWarningCode.LIMITED_WARMUP in {
        warning.code for warning in structure.warnings
    }

    assert QualityWarningCode.LIMITED_WARMUP in {
        warning.code for warning in result.warnings
    }


def test_combined_partial_availability():
    """Sinusuri ang overall availability kapag kulang ang isang component."""

    dataset = make_dataset(10)

    result = TechnicalAnalysisEngine().calculate(
        dataset,
        make_spec(
            0,
            10,
            (SMAConfig(period=20),),
        ),
    )

    assert result.market_structure is not None

    assert result.market_structure.availability == (AnalysisAvailability.AVAILABLE)

    assert result.indicators[0].availability == (
        AnalysisAvailability.INSUFFICIENT_HISTORY
    )

    assert result.availability == (AnalysisAvailability.PARTIALLY_AVAILABLE)


def test_integrated_analysis_is_deterministic():
    """Sinisiguro na pareho ang result para sa parehong inputs."""

    dataset = make_bullish_dataset()

    spec = make_spec(
        5,
        11,
        (SMAConfig(period=3),),
    )

    engine = TechnicalAnalysisEngine()

    first = engine.calculate(dataset, spec)
    second = engine.calculate(dataset, spec)

    assert first == second
