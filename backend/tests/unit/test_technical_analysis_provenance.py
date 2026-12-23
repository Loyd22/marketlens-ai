"""Unit tests for technical analysis data provenance."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.market_data.contracts import Timeframe
from app.technical_analysis.contracts import (
    AnalysisCandle,
    AnalysisDataset,
    AnalysisSpec,
    SMAConfig,
)
from app.technical_analysis.engine import CALCULATION_VERSION
from app.technical_analysis.provenance import (
    build_analysis_provenance,
)

BASE_TIME = datetime(2026, 1, 5, tzinfo=UTC)


def make_candle(minute: int) -> AnalysisCandle:
    """Gumagawa ng sample M5 candle para sa unit tests."""

    return AnalysisCandle(
        series_id=1,
        timeframe=Timeframe.M5,
        open_time=BASE_TIME + timedelta(minutes=minute),
        open=Decimal("2000.00000000"),
        high=Decimal("2010.00000000"),
        low=Decimal("1990.00000000"),
        close=Decimal("2005.00000000"),
        is_complete=True,
        revision_number=1,
    )


@pytest.fixture
def dataset() -> AnalysisDataset:
    """Gumagawa ng dataset na may warm-up at output candles."""

    return AnalysisDataset(
        series_id=1,
        timeframe=Timeframe.M5,
        candles=(
            make_candle(0),
            make_candle(5),
            make_candle(10),
        ),
    )


@pytest.fixture
def spec() -> AnalysisSpec:
    """Gumagawa ng analysis specification para sa tests."""

    return AnalysisSpec(
        start=BASE_TIME + timedelta(minutes=5),
        end=BASE_TIME + timedelta(minutes=15),
        as_of=BASE_TIME + timedelta(minutes=15),
        indicators=(SMAConfig(period=2),),
    )


def test_fingerprint_is_deterministic(dataset, spec):
    """Tinitiyak na pareho ang fingerprint kapag pareho ang data."""

    first = build_analysis_provenance(
        dataset,
        spec,
        computed_at=BASE_TIME,
    )

    second = build_analysis_provenance(
        dataset,
        spec,
        computed_at=BASE_TIME + timedelta(hours=1),
    )

    assert first.input_fingerprint == second.input_fingerprint
    assert first.output_fingerprint == second.output_fingerprint
    assert first.computed_at != second.computed_at
    assert len(first.input_fingerprint) == 64
    assert len(first.output_fingerprint) == 64


def test_provenance_candle_counts(dataset, spec):
    """Tinitiyak na tama ang bilang ng bawat uri ng candle."""

    result = build_analysis_provenance(
        dataset,
        spec,
        computed_at=BASE_TIME,
    )

    assert result.input_candle_count == 3
    assert result.warmup_candle_count == 1
    assert result.output_candle_count == 2
    assert result.first_input_open_time == BASE_TIME
    assert result.last_input_open_time == (BASE_TIME + timedelta(minutes=10))


def test_warmup_correction_changes_only_input_fingerprint(
    dataset,
    spec,
):
    """Tinitiyak na nakikita ang pagbabago sa warm-up data."""

    original = build_analysis_provenance(
        dataset,
        spec,
        computed_at=BASE_TIME,
    )

    updated_candle = replace(
        dataset.candles[0],
        close=Decimal("2006.00000000"),
        revision_number=2,
    )

    updated_dataset = replace(
        dataset,
        candles=(
            updated_candle,
            *dataset.candles[1:],
        ),
    )

    updated = build_analysis_provenance(
        updated_dataset,
        spec,
        computed_at=BASE_TIME,
    )

    assert original.input_fingerprint != updated.input_fingerprint
    assert original.output_fingerprint == updated.output_fingerprint


def test_output_correction_changes_both_fingerprints(
    dataset,
    spec,
):
    """Tinitiyak na parehong nagbabago ang hashes kapag output data ang binago."""

    original = build_analysis_provenance(
        dataset,
        spec,
        computed_at=BASE_TIME,
    )

    updated_candle = replace(
        dataset.candles[-1],
        close=Decimal("2007.00000000"),
        revision_number=2,
    )

    updated_dataset = replace(
        dataset,
        candles=(
            *dataset.candles[:-1],
            updated_candle,
        ),
    )

    updated = build_analysis_provenance(
        updated_dataset,
        spec,
        computed_at=BASE_TIME,
    )

    assert original.input_fingerprint != updated.input_fingerprint
    assert original.output_fingerprint != updated.output_fingerprint


def test_revision_change_updates_fingerprint(dataset, spec):
    """Tinitiyak na nakikita rin ang revision kahit pareho ang presyo."""

    original = build_analysis_provenance(
        dataset,
        spec,
        computed_at=BASE_TIME,
    )

    revised_candle = replace(
        dataset.candles[-1],
        revision_number=2,
    )

    revised_dataset = replace(
        dataset,
        candles=(
            *dataset.candles[:-1],
            revised_candle,
        ),
    )

    revised = build_analysis_provenance(
        revised_dataset,
        spec,
        computed_at=BASE_TIME,
    )

    assert original.input_fingerprint != revised.input_fingerprint
    assert original.output_fingerprint != revised.output_fingerprint


def test_equivalent_decimal_values_have_same_fingerprint(
    dataset,
    spec,
):
    """Tinitiyak na hindi nakakaapekto ang trailing decimal zeros."""

    original = build_analysis_provenance(
        dataset,
        spec,
        computed_at=BASE_TIME,
    )

    normalized_candle = replace(
        dataset.candles[0],
        close=Decimal("2005"),
    )

    normalized_dataset = replace(
        dataset,
        candles=(
            normalized_candle,
            *dataset.candles[1:],
        ),
    )

    normalized = build_analysis_provenance(
        normalized_dataset,
        spec,
        computed_at=BASE_TIME,
    )

    assert original.input_fingerprint == normalized.input_fingerprint


def test_series_identity_changes_fingerprint(dataset, spec):
    """Tinitiyak na magkaiba ang hashes ng magkaibang market series."""

    original = build_analysis_provenance(
        dataset,
        spec,
        computed_at=BASE_TIME,
    )

    different_series = replace(
        dataset,
        series_id=2,
        candles=tuple(replace(candle, series_id=2) for candle in dataset.candles),
    )

    updated = build_analysis_provenance(
        different_series,
        spec,
        computed_at=BASE_TIME,
    )

    assert original.input_fingerprint != updated.input_fingerprint


def test_empty_dataset_has_valid_provenance(dataset, spec):
    """Tinitiyak na ligtas pa rin ang provenance kapag walang candles."""

    empty_dataset = replace(
        dataset,
        candles=(),
    )

    result = build_analysis_provenance(
        empty_dataset,
        spec,
        computed_at=BASE_TIME,
    )

    assert result.input_candle_count == 0
    assert result.warmup_candle_count == 0
    assert result.output_candle_count == 0
    assert result.first_input_open_time is None
    assert result.last_input_open_time is None
    assert result.input_fingerprint == result.output_fingerprint


def test_provenance_contains_calculation_version(dataset, spec):
    """Tinitiyak na nakatala ang version at snapshot policy."""

    result = build_analysis_provenance(
        dataset,
        spec,
        computed_at=BASE_TIME,
    )

    assert result.calculation_version == CALCULATION_VERSION
    assert result.fingerprint_version == "1.0.0"
    assert result.snapshot_mode == "repeatable_read"
    assert result.revision_policy == "latest_canonical"
    assert result.computed_at.tzinfo == UTC
