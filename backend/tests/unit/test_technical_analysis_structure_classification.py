from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.market_data.contracts import Timeframe
from app.technical_analysis.contracts import (
    AnalysisCandle,
    AnalysisDataset,
    MarketStructureDirection,
    SwingPoint,
    SwingType,
)
from app.technical_analysis.market_structure import (
    classify_market_structure,
    classify_swing_points,
    detect_swing_points,
)

BASE_TIME = datetime(2026, 12, 1, tzinfo=UTC)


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


def get_direction(
    swings: tuple[SwingPoint, ...],
) -> MarketStructureDirection:
    """Kino-classify muna ang swings bago kunin ang market direction."""

    classified = classify_swing_points(swings)

    return classify_market_structure(classified)


def test_bullish_market_structure():
    """Sinisiguro na bullish kapag HH at HL ang latest swings."""

    swings = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.LOW, "2020", 6),
        make_swing(SwingType.HIGH, "2070", 10),
        make_swing(SwingType.LOW, "2040", 14),
    )

    assert get_direction(swings) == (MarketStructureDirection.BULLISH)


def test_bearish_market_structure():
    """Sinisiguro na bearish kapag LH at LL ang latest swings."""

    swings = (
        make_swing(SwingType.HIGH, "2070", 2),
        make_swing(SwingType.LOW, "2040", 6),
        make_swing(SwingType.HIGH, "2050", 10),
        make_swing(SwingType.LOW, "2020", 14),
    )

    assert get_direction(swings) == (MarketStructureDirection.BEARISH)


@pytest.mark.parametrize(
    ("latest_high", "latest_low", "expected"),
    (
        ("2070", "2040", MarketStructureDirection.BULLISH),
        ("2030", "2000", MarketStructureDirection.BEARISH),
        ("2070", "2000", MarketStructureDirection.UNDETERMINED),
        ("2030", "2040", MarketStructureDirection.UNDETERMINED),
        ("2050", "2040", MarketStructureDirection.UNDETERMINED),
        ("2050", "2000", MarketStructureDirection.UNDETERMINED),
        ("2070", "2020", MarketStructureDirection.UNDETERMINED),
        ("2030", "2020", MarketStructureDirection.UNDETERMINED),
        ("2050", "2020", MarketStructureDirection.UNDETERMINED),
    ),
)
def test_market_structure_combinations(
    latest_high,
    latest_low,
    expected,
):
    """Sinusuri ang directional, mixed, at equal swing combinations."""

    swings = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.LOW, "2020", 6),
        make_swing(SwingType.HIGH, latest_high, 10),
        make_swing(SwingType.LOW, latest_low, 14),
    )

    assert get_direction(swings) == expected


def test_no_swing_points():
    """Sinisiguro na undetermined kapag walang confirmed swings."""

    assert classify_market_structure(()) == (MarketStructureDirection.UNDETERMINED)


@pytest.mark.parametrize(
    "swing_type",
    (SwingType.HIGH, SwingType.LOW),
)
def test_single_swing_type(swing_type):
    """Sinisiguro na undetermined kapag isang swing type lamang."""

    swings = (
        make_swing(swing_type, "2050", 2),
        make_swing(swing_type, "2070", 6),
    )

    assert get_direction(swings) == (MarketStructureDirection.UNDETERMINED)


def test_initial_high_and_low():
    """Sinisiguro na sapat dapat ang confirmed price comparisons."""

    swings = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.LOW, "2020", 6),
    )

    assert get_direction(swings) == (MarketStructureDirection.UNDETERMINED)


def test_initial_high_with_classified_low():
    """Sinisiguro na hindi sapat ang classified low lamang."""

    swings = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.LOW, "2020", 6),
        make_swing(SwingType.LOW, "2040", 10),
    )

    assert get_direction(swings) == (MarketStructureDirection.UNDETERMINED)


def test_classified_high_with_initial_low():
    """Sinisiguro na hindi sapat ang classified high lamang."""

    swings = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.LOW, "2020", 6),
        make_swing(SwingType.HIGH, "2070", 10),
    )

    assert get_direction(swings) == (MarketStructureDirection.UNDETERMINED)


def test_latest_swings_override_older_structure():
    """Sinisiguro na latest classifications ang ginagamit."""

    swings = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.LOW, "2020", 6),
        make_swing(SwingType.HIGH, "2070", 10),
        make_swing(SwingType.LOW, "2040", 14),
    )

    assert get_direction(swings) == (MarketStructureDirection.BULLISH)

    extended = swings + (
        make_swing(SwingType.HIGH, "2060", 18),
        make_swing(SwingType.LOW, "2010", 22),
    )

    assert get_direction(extended) == (MarketStructureDirection.BEARISH)


def test_mixed_structure_after_new_swing():
    """Sinisiguro na mixed structure ay hindi forced na directional."""

    swings = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.LOW, "2020", 6),
        make_swing(SwingType.HIGH, "2070", 10),
        make_swing(SwingType.LOW, "2040", 14),
        make_swing(SwingType.HIGH, "2060", 18),
    )

    assert get_direction(swings) == (MarketStructureDirection.UNDETERMINED)


def test_dual_swing_timestamp():
    """Sinisiguro na supported ang high at low sa parehong timestamp."""

    swings = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.LOW, "2020", 2),
        make_swing(SwingType.HIGH, "2070", 6),
        make_swing(SwingType.LOW, "2040", 6),
    )

    assert get_direction(swings) == (MarketStructureDirection.BULLISH)


def test_consecutive_highs_use_latest_classification():
    """Sinisiguro na latest high ang ginagamit kahit consecutive highs."""

    swings = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.LOW, "2020", 6),
        make_swing(SwingType.HIGH, "2070", 10),
        make_swing(SwingType.LOW, "2040", 14),
        make_swing(SwingType.HIGH, "2080", 18),
        make_swing(SwingType.HIGH, "2060", 22),
    )

    assert get_direction(swings) == (MarketStructureDirection.UNDETERMINED)


def test_classification_does_not_modify_inputs():
    """Sinisiguro na hindi binabago ang original classified swings."""

    swings = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.LOW, "2020", 6),
    )

    classified = classify_swing_points(swings)
    original = tuple(classified)

    classify_market_structure(classified)

    assert classified == original


def test_market_structure_is_deterministic():
    """Sinisiguro na pareho ang direction para sa parehong input."""

    swings = (
        make_swing(SwingType.HIGH, "2050", 2),
        make_swing(SwingType.LOW, "2020", 6),
        make_swing(SwingType.HIGH, "2070", 10),
        make_swing(SwingType.LOW, "2040", 14),
    )

    classified = classify_swing_points(swings)

    first = classify_market_structure(classified)
    second = classify_market_structure(classified)

    assert first == second


def test_market_structure_respects_confirmation_cutoff():
    """Sinusuri ang buong pipeline at protection laban sa look-ahead bias."""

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

    candles = []

    for index, (high, low) in enumerate(zip(highs, lows, strict=True)):
        high_price = Decimal(high)
        low_price = Decimal(low)

        candles.append(
            AnalysisCandle(
                series_id=1,
                timeframe=Timeframe.M1,
                open_time=BASE_TIME + timedelta(minutes=index),
                open=low_price,
                high=high_price,
                low=low_price,
                close=low_price,
                is_complete=True,
            )
        )

    dataset = AnalysisDataset(
        series_id=1,
        timeframe=Timeframe.M1,
        candles=tuple(candles),
    )

    # Hindi pa confirmed ang latest Higher Low.
    early_swings = detect_swing_points(
        dataset,
        as_of=BASE_TIME + timedelta(minutes=10),
    )

    early_direction = get_direction(early_swings)

    assert early_direction == (MarketStructureDirection.UNDETERMINED)

    # Confirmed na ang latest Higher Low.
    confirmed_swings = detect_swing_points(
        dataset,
        as_of=BASE_TIME + timedelta(minutes=11),
    )

    confirmed_direction = get_direction(confirmed_swings)

    assert confirmed_direction == (MarketStructureDirection.BULLISH)
