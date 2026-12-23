from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.market_data.contracts import Timeframe
from app.technical_analysis.contracts import (
    AnalysisCandle,
    AnalysisDataset,
    CandidateLevel,
    LevelType,
    SwingPoint,
    SwingType,
)
from app.technical_analysis.exceptions import (
    InvalidAnalysisSpecError,
)
from app.technical_analysis.market_structure import (
    detect_swing_points,
)
from app.technical_analysis.support_resistance import (
    derive_candidate_levels,
)

BASE_TIME = datetime(2026, 12, 1, tzinfo=UTC)

DEFAULT_CUTOFF = BASE_TIME + timedelta(minutes=60)


def make_swing(
    swing_type: SwingType,
    price: str,
    offset: int,
) -> SwingPoint:
    """Gumagawa ng sample confirmed swing point para sa tests."""

    return SwingPoint(
        swing_type=swing_type,
        price=Decimal(price),
        pivot_open_time=BASE_TIME + timedelta(minutes=offset),
        confirmed_at=BASE_TIME + timedelta(minutes=offset + 3),
    )


def test_swing_high_becomes_resistance():
    """Sinisiguro na resistance ang level mula sa swing high."""

    swing = make_swing(SwingType.HIGH, "2050", 2)

    results = derive_candidate_levels(
        (swing,),
        as_of=DEFAULT_CUTOFF,
    )

    assert results == (
        CandidateLevel(
            type=LevelType.RESISTANCE,
            price=Decimal("2050"),
            source_pivot_open_time=swing.pivot_open_time,
            available_at=swing.confirmed_at,
        ),
    )


def test_swing_low_becomes_support():
    """Sinisiguro na support ang level mula sa swing low."""

    swing = make_swing(SwingType.LOW, "2020", 2)

    results = derive_candidate_levels(
        (swing,),
        as_of=DEFAULT_CUTOFF,
    )

    assert results == (
        CandidateLevel(
            type=LevelType.SUPPORT,
            price=Decimal("2020"),
            source_pivot_open_time=swing.pivot_open_time,
            available_at=swing.confirmed_at,
        ),
    )


def test_empty_swing_points():
    """Sinisiguro na walang candidate levels kapag walang swings."""

    assert (
        derive_candidate_levels(
            (),
            as_of=DEFAULT_CUTOFF,
        )
        == ()
    )


def test_multiple_candidate_levels():
    """Sinisuri ang derivation ng maraming support at resistance levels."""

    swings = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.LOW, "2020", 6),
        make_swing(SwingType.HIGH, "2080", 10),
        make_swing(SwingType.LOW, "2040", 14),
    )

    results = derive_candidate_levels(
        swings,
        as_of=DEFAULT_CUTOFF,
    )

    assert len(results) == 4

    assert tuple(level.type for level in results) == (
        LevelType.RESISTANCE,
        LevelType.SUPPORT,
        LevelType.RESISTANCE,
        LevelType.SUPPORT,
    )

    assert tuple(level.price for level in results) == (
        Decimal("2050"),
        Decimal("2020"),
        Decimal("2080"),
        Decimal("2040"),
    )


def test_original_decimal_precision_is_preserved():
    """Sinisiguro na exact ang original Decimal price."""

    swing = make_swing(
        SwingType.HIGH,
        "2050.0000000000001",
        2,
    )

    results = derive_candidate_levels(
        (swing,),
        as_of=DEFAULT_CUTOFF,
    )

    assert results[0].price == swing.price

    assert isinstance(results[0].price, Decimal)


def test_equal_price_swings_are_preserved():
    """Sinisiguro na retained ang magkahiwalay na equal-price swings."""

    swings = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.HIGH, "2050", 6),
    )

    results = derive_candidate_levels(
        swings,
        as_of=DEFAULT_CUTOFF,
    )

    assert len(results) == 2
    assert results[0].price == results[1].price

    assert results[0].source_pivot_open_time != results[1].source_pivot_open_time


def test_dual_swing_timestamp():
    """Sinisiguro na allowed ang support at resistance sa parehong pivot."""

    swings = (
        make_swing(SwingType.HIGH, "2080", 2),
        make_swing(SwingType.LOW, "2020", 2),
    )

    results = derive_candidate_levels(
        swings,
        as_of=DEFAULT_CUTOFF,
    )

    assert len(results) == 2

    assert results[0].type == LevelType.RESISTANCE
    assert results[1].type == LevelType.SUPPORT

    assert results[0].source_pivot_open_time == results[1].source_pivot_open_time


def test_preserves_chronological_order():
    """Sinisiguro na retained ang original chronological swing order."""

    swings = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.LOW, "2020", 6),
        make_swing(SwingType.HIGH, "2080", 10),
    )

    results = derive_candidate_levels(
        swings,
        as_of=DEFAULT_CUTOFF,
    )

    assert tuple(level.source_pivot_open_time for level in results) == tuple(
        swing.pivot_open_time for swing in swings
    )


def test_level_unavailable_before_confirmation():
    """Sinisiguro na hindi available ang level bago ma-confirm."""

    swing = make_swing(SwingType.HIGH, "2050", 2)

    cutoff = swing.confirmed_at - timedelta(seconds=1)

    results = derive_candidate_levels(
        (swing,),
        as_of=cutoff,
    )

    assert results == ()


def test_level_available_exactly_at_confirmation():
    """Sinisiguro na available ang level sa mismong confirmation time."""

    swing = make_swing(SwingType.LOW, "2020", 2)

    results = derive_candidate_levels(
        (swing,),
        as_of=swing.confirmed_at,
    )

    assert len(results) == 1

    assert results[0].available_at == swing.confirmed_at


def test_excludes_future_candidate_levels():
    """Sinisiguro na hindi kasama ang future levels sa historical analysis."""

    swings = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.LOW, "2020", 6),
        make_swing(SwingType.HIGH, "2080", 10),
    )

    cutoff = BASE_TIME + timedelta(minutes=9)

    results = derive_candidate_levels(
        swings,
        as_of=cutoff,
    )

    assert len(results) == 2

    assert all(level.available_at <= cutoff for level in results)


def test_prefix_invariance():
    """Sinisiguro na hindi binabago ng future swings ang past levels."""

    original = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.LOW, "2020", 6),
    )

    extended = original + (
        make_swing(SwingType.HIGH, "2080", 10),
        make_swing(SwingType.LOW, "2040", 14),
    )

    cutoff = BASE_TIME + timedelta(minutes=9)

    original_results = derive_candidate_levels(
        original,
        as_of=cutoff,
    )

    extended_results = derive_candidate_levels(
        extended,
        as_of=cutoff,
    )

    assert original_results == extended_results


@pytest.mark.parametrize(
    "cutoff",
    (
        datetime(2026, 12, 1),
        datetime(
            2026,
            12,
            1,
            tzinfo=timezone(timedelta(hours=8)),
        ),
        None,
    ),
)
def test_invalid_cutoff(cutoff):
    """Sinisiguro na UTC datetime lamang ang valid cutoff."""

    swing = make_swing(SwingType.HIGH, "2050", 2)

    with pytest.raises(InvalidAnalysisSpecError):
        derive_candidate_levels(
            (swing,),
            as_of=cutoff,
        )


def test_input_is_not_modified():
    """Sinisiguro na hindi binabago ang original swing points."""

    swings = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.LOW, "2020", 6),
    )

    original = tuple(swings)

    derive_candidate_levels(
        swings,
        as_of=DEFAULT_CUTOFF,
    )

    assert swings == original


def test_candidate_level_is_immutable():
    """Sinisiguro na immutable ang generated candidate level."""

    swing = make_swing(SwingType.HIGH, "2050", 2)

    level = derive_candidate_levels(
        (swing,),
        as_of=DEFAULT_CUTOFF,
    )[0]

    with pytest.raises(FrozenInstanceError):
        level.price = Decimal("3000")


def test_full_swing_detection_and_level_derivation():
    """Sinusuri ang full pipeline mula candles hanggang candidate levels."""

    highs = ("105", "106", "120", "107", "108")
    lows = ("95", "96", "80", "97", "98")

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

    dataset = AnalysisDataset(
        series_id=1,
        timeframe=Timeframe.M1,
        candles=candles,
    )

    early_cutoff = BASE_TIME + timedelta(minutes=4)

    early_swings = detect_swing_points(
        dataset,
        as_of=early_cutoff,
    )

    assert (
        derive_candidate_levels(
            early_swings,
            as_of=early_cutoff,
        )
        == ()
    )

    confirmed_cutoff = BASE_TIME + timedelta(minutes=5)

    confirmed_swings = detect_swing_points(
        dataset,
        as_of=confirmed_cutoff,
    )

    levels = derive_candidate_levels(
        confirmed_swings,
        as_of=confirmed_cutoff,
    )

    assert len(levels) == 2

    assert levels[0].type == LevelType.RESISTANCE
    assert levels[0].price == Decimal("120")

    assert levels[1].type == LevelType.SUPPORT
    assert levels[1].price == Decimal("80")

    assert all(level.available_at == confirmed_cutoff for level in levels)
