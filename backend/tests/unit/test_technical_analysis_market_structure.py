from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.market_data.contracts import Timeframe
from app.technical_analysis.contracts import (
    AnalysisCandle,
    AnalysisDataset,
    SwingPoint,
    SwingType,
)
from app.technical_analysis.exceptions import (
    InvalidAnalysisInputError,
    InvalidAnalysisSpecError,
)
from app.technical_analysis.market_structure import (
    detect_swing_points,
)

BASE_TIME = datetime(2026, 12, 1, tzinfo=UTC)


def make_dataset(
    highs: tuple[str, ...],
    lows: tuple[str, ...] | None = None,
) -> AnalysisDataset:
    """Gumagawa ng valid historical dataset para sa swing detection tests."""

    if lows is None:
        lows = ("1",) * len(highs)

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

    return AnalysisDataset(
        series_id=1,
        timeframe=Timeframe.M1,
        candles=tuple(candles),
    )


def test_detect_swing_high():
    """Sinusuri kung tama ang detection ng swing high."""

    dataset = make_dataset(("100", "105", "112", "107", "103"))

    results = detect_swing_points(
        dataset,
        as_of=BASE_TIME + timedelta(minutes=5),
    )

    assert results == (
        SwingPoint(
            swing_type=SwingType.HIGH,
            price=Decimal("112"),
            pivot_open_time=BASE_TIME + timedelta(minutes=2),
            confirmed_at=BASE_TIME + timedelta(minutes=5),
        ),
    )


def test_detect_swing_low():
    """Sinusuri kung tama ang detection ng swing low."""

    dataset = make_dataset(
        ("120",) * 5,
        ("105", "102", "95", "101", "104"),
    )

    results = detect_swing_points(
        dataset,
        as_of=BASE_TIME + timedelta(minutes=5),
    )

    assert results == (
        SwingPoint(
            swing_type=SwingType.LOW,
            price=Decimal("95"),
            pivot_open_time=BASE_TIME + timedelta(minutes=2),
            confirmed_at=BASE_TIME + timedelta(minutes=5),
        ),
    )


@pytest.mark.parametrize("count", (0, 1, 2, 3, 4))
def test_insufficient_history(count):
    """Sinisiguro na walang swing kapag kulang sa limang candles."""

    dataset = make_dataset(("100",) * count)

    results = detect_swing_points(
        dataset,
        as_of=BASE_TIME + timedelta(minutes=count),
    )

    assert results == ()


@pytest.mark.parametrize(
    "highs",
    (
        ("112", "105", "112", "107", "103"),
        ("100", "112", "112", "107", "103"),
        ("100", "105", "112", "112", "103"),
        ("100", "105", "112", "107", "112"),
    ),
)
def test_equal_highs_are_not_swings(highs):
    """Sinisiguro na rejected ang swing high kapag may equal high."""

    dataset = make_dataset(highs)

    results = detect_swing_points(
        dataset,
        as_of=BASE_TIME + timedelta(minutes=5),
    )

    assert results == ()


@pytest.mark.parametrize(
    "lows",
    (
        ("95", "102", "95", "101", "104"),
        ("105", "95", "95", "101", "104"),
        ("105", "102", "95", "95", "104"),
        ("105", "102", "95", "101", "95"),
    ),
)
def test_equal_lows_are_not_swings(lows):
    """Sinisiguro na rejected ang swing low kapag may equal low."""

    dataset = make_dataset(
        ("120",) * 5,
        lows,
    )

    results = detect_swing_points(
        dataset,
        as_of=BASE_TIME + timedelta(minutes=5),
    )

    assert results == ()


def test_monotonically_increasing_prices():
    """Sinisiguro na walang false pivot sa continuous increase."""

    dataset = make_dataset(("100", "101", "102", "103", "104", "105"))

    results = detect_swing_points(
        dataset,
        as_of=BASE_TIME + timedelta(minutes=6),
    )

    assert results == ()


def test_monotonically_decreasing_prices():
    """Sinisiguro na walang false pivot sa continuous decrease."""

    dataset = make_dataset(("105", "104", "103", "102", "101", "100"))

    results = detect_swing_points(
        dataset,
        as_of=BASE_TIME + timedelta(minutes=6),
    )

    assert results == ()


def test_swing_is_not_available_before_confirmation():
    """Sinisiguro na hindi available ang swing bago ang confirmation."""

    dataset = make_dataset(("100", "105", "112", "107", "103"))

    results = detect_swing_points(
        dataset,
        as_of=BASE_TIME + timedelta(minutes=4),
    )

    assert results == ()


def test_swing_is_not_available_during_right_candle():
    """Sinisiguro na hindi ginagamit ang candle na hindi pa closed sa cutoff."""

    dataset = make_dataset(("100", "105", "112", "107", "103"))

    results = detect_swing_points(
        dataset,
        as_of=BASE_TIME
        + timedelta(
            minutes=4,
            seconds=59,
        ),
    )

    assert results == ()


def test_swing_is_available_exactly_at_confirmation():
    """Sinisiguro na available ang swing sa mismong confirmation time."""

    dataset = make_dataset(("100", "105", "112", "107", "103"))

    cutoff = BASE_TIME + timedelta(minutes=5)

    results = detect_swing_points(
        dataset,
        as_of=cutoff,
    )

    assert len(results) == 1
    assert results[0].confirmed_at == cutoff


def test_multiple_swing_highs():
    """Sinusuri ang detection ng maraming confirmed swing highs."""

    dataset = make_dataset(
        (
            "100",
            "105",
            "112",
            "107",
            "103",
            "108",
            "115",
            "110",
            "106",
        )
    )

    results = detect_swing_points(
        dataset,
        as_of=BASE_TIME + timedelta(minutes=9),
    )

    assert len(results) == 2

    assert tuple(point.price for point in results) == (
        Decimal("112"),
        Decimal("115"),
    )

    assert all(point.swing_type == SwingType.HIGH for point in results)


def test_decimal_precision_is_preserved():
    """Sinisiguro na hindi nawawala ang precision sa price comparison."""

    dataset = make_dataset(
        (
            "2000",
            "2000",
            "2000.0000000000001",
            "2000",
            "2000",
        )
    )

    results = detect_swing_points(
        dataset,
        as_of=BASE_TIME + timedelta(minutes=5),
    )

    assert len(results) == 1

    assert results[0].price == Decimal("2000.0000000000001")


def test_candle_can_be_both_swing_high_and_low():
    """Sinisiguro na parehong pivots ay retained sa isang outside candle."""

    dataset = make_dataset(
        ("105", "106", "120", "107", "108"),
        ("95", "96", "80", "97", "98"),
    )

    results = detect_swing_points(
        dataset,
        as_of=BASE_TIME + timedelta(minutes=5),
    )

    assert len(results) == 2

    assert results[0].swing_type == SwingType.HIGH
    assert results[1].swing_type == SwingType.LOW

    assert results[0].pivot_open_time == results[1].pivot_open_time

    assert results[0].confirmed_at == results[1].confirmed_at


def test_future_candles_do_not_change_cutoff_results():
    """Sinisiguro na hindi naaapektuhan ng future candles ang past swings."""

    original = make_dataset(("100", "105", "112", "107", "103"))

    extended = make_dataset(
        (
            "100",
            "105",
            "112",
            "107",
            "103",
            "500",
            "200",
            "800",
        )
    )

    cutoff = BASE_TIME + timedelta(minutes=5)

    original_results = detect_swing_points(
        original,
        as_of=cutoff,
    )

    extended_results = detect_swing_points(
        extended,
        as_of=cutoff,
    )

    assert original_results == extended_results


def test_confirmed_swings_are_preserved_when_history_grows():
    """Sinisiguro na hindi nawawala ang confirmed swings sa bagong history."""

    dataset = make_dataset(
        (
            "100",
            "105",
            "112",
            "107",
            "103",
            "108",
            "115",
            "110",
            "106",
        )
    )

    original = detect_swing_points(
        dataset,
        as_of=BASE_TIME + timedelta(minutes=5),
    )

    extended = detect_swing_points(
        dataset,
        as_of=BASE_TIME + timedelta(minutes=9),
    )

    assert extended[: len(original)] == original


def test_reject_incomplete_candles():
    """Sinisiguro na rejected ang dataset na may incomplete candle."""

    dataset = make_dataset(("100", "105", "112", "107", "103"))

    incomplete = replace(
        dataset.candles[-1],
        is_complete=False,
    )

    invalid_dataset = replace(
        dataset,
        candles=dataset.candles[:-1] + (incomplete,),
    )

    with pytest.raises(InvalidAnalysisInputError):
        detect_swing_points(
            invalid_dataset,
            as_of=BASE_TIME + timedelta(minutes=5),
        )


def test_reject_duplicate_timestamps():
    """Sinisiguro na rejected ang duplicate candle timestamps."""

    dataset = make_dataset(("100", "105", "112", "107", "103"))

    invalid_dataset = replace(
        dataset,
        candles=dataset.candles + (dataset.candles[-1],),
    )

    with pytest.raises(InvalidAnalysisInputError):
        detect_swing_points(
            invalid_dataset,
            as_of=BASE_TIME + timedelta(minutes=5),
        )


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

    dataset = make_dataset(("100", "105", "112", "107", "103"))

    with pytest.raises(InvalidAnalysisSpecError):
        detect_swing_points(
            dataset,
            as_of=cutoff,
        )


def test_swing_point_is_immutable():
    """Sinisiguro na hindi mababago ang confirmed swing point object."""

    point = SwingPoint(
        swing_type=SwingType.HIGH,
        price=Decimal("112"),
        pivot_open_time=BASE_TIME + timedelta(minutes=2),
        confirmed_at=BASE_TIME + timedelta(minutes=5),
    )

    with pytest.raises(FrozenInstanceError):
        point.price = Decimal("200")
