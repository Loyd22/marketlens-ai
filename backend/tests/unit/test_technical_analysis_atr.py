from math import fsum

import pytest

from app.technical_analysis.exceptions import (
    InvalidAnalysisInputError,
    InvalidIndicatorConfigError,
    NumericalCalculationError,
)
from app.technical_analysis.indicators.atr import calculate_atr

REFERENCE_HIGHS = (
    105.0,
    110.0,
    108.0,
    115.0,
    112.0,
    118.0,
)

REFERENCE_LOWS = (
    99.0,
    106.0,
    102.0,
    111.0,
    108.0,
    112.0,
)

REFERENCE_CLOSES = (
    104.0,
    108.0,
    103.0,
    113.0,
    109.0,
    115.0,
)

RTOL = 1e-12
ATOL = 1e-9


def test_atr_reference_values():
    """Sinusuri ang ATR laban sa manually calculated values."""

    results = calculate_atr(
        REFERENCE_HIGHS,
        REFERENCE_LOWS,
        REFERENCE_CLOSES,
        period=3,
    )

    assert results[:2] == (None, None)

    assert results[2:] == pytest.approx(
        (6.0, 8.0, 7.0, 23.0 / 3),
        rel=RTOL,
        abs=ATOL,
    )


def test_empty_inputs():
    """Sinusuri ang behavior kapag walang candle values."""

    assert calculate_atr((), (), (), period=14) == ()


@pytest.mark.parametrize("count", (1, 2, 13))
def test_insufficient_history(count):
    """Sinisiguro na None ang ATR kapag kulang ang history."""

    values = (100.0,) * count

    results = calculate_atr(
        values,
        values,
        values,
        period=14,
    )

    assert results == (None,) * count


def test_exact_minimum_history():
    """Sinusuri ang tamang index ng unang ATR value."""

    highs = (105.0,) * 14
    lows = (95.0,) * 14
    closes = (100.0,) * 14

    results = calculate_atr(highs, lows, closes, period=14)

    assert results == (None,) * 13 + (10.0,)


@pytest.mark.parametrize("period", (2, 14, 500))
def test_flat_prices(period):
    """Sinisiguro na zero ang ATR kapag walang price movement."""

    values = (100.0,) * (period + 10)

    results = calculate_atr(
        values,
        values,
        values,
        period=period,
    )

    assert results[: period - 1] == (None,) * (period - 1)

    assert results[period - 1 :] == (0.0,) * 11


def test_constant_true_range():
    """Sinisiguro na stable ang ATR kapag pareho ang True Range."""

    highs = (105.0,) * 30
    lows = (95.0,) * 30
    closes = (100.0,) * 30

    results = calculate_atr(highs, lows, closes, period=14)

    assert results[13:] == pytest.approx(
        (10.0,) * 17,
        rel=RTOL,
        abs=ATOL,
    )


def test_upward_price_gap():
    """Sinisiguro na kasama ang upward price gap sa True Range."""

    results = calculate_atr(
        highs=(105.0, 118.0),
        lows=(99.0, 112.0),
        closes=(104.0, 115.0),
        period=2,
    )

    # True Ranges: 6 at 14.
    assert results == (None, 10.0)


def test_downward_price_gap():
    """Sinisiguro na kasama ang downward price gap sa True Range."""

    results = calculate_atr(
        highs=(105.0, 95.0),
        lows=(99.0, 90.0),
        closes=(104.0, 93.0),
        period=2,
    )

    # True Ranges: 6 at 14.
    assert results == (None, 10.0)


@pytest.mark.parametrize(
    "period",
    (-1, 0, 1, 501, True, 3.5, "14"),
)
def test_invalid_period(period):
    """Sinisiguro na nire-reject ang invalid ATR period."""

    with pytest.raises(InvalidIndicatorConfigError):
        calculate_atr(
            REFERENCE_HIGHS,
            REFERENCE_LOWS,
            REFERENCE_CLOSES,
            period=period,
        )


@pytest.mark.parametrize(
    ("highs", "lows", "closes"),
    (
        ((105.0,), (), (100.0,)),
        ((), (95.0,), (100.0,)),
        ((105.0,), (95.0,), ()),
    ),
)
def test_mismatched_input_lengths(highs, lows, closes):
    """Sinisiguro na pareho ang bilang ng high, low, at close."""

    with pytest.raises(InvalidAnalysisInputError):
        calculate_atr(highs, lows, closes, period=2)


@pytest.mark.parametrize(
    ("high", "low", "close"),
    (
        (95.0, 105.0, 100.0),
        (105.0, 95.0, 110.0),
        (105.0, 95.0, 90.0),
    ),
)
def test_invalid_candle_range(high, low, close):
    """Sinisiguro na valid ang candle high, low, at close."""

    with pytest.raises(InvalidAnalysisInputError):
        calculate_atr(
            (high,),
            (low,),
            (close,),
            period=2,
        )


@pytest.mark.parametrize("field", ("high", "low", "close"))
@pytest.mark.parametrize(
    "invalid_value",
    (
        float("nan"),
        float("inf"),
        float("-inf"),
        None,
        True,
        "100.0",
        100,
    ),
)
def test_invalid_numeric_input(field, invalid_value):
    """Sinisiguro na valid ang lahat ng numerical input sequences."""

    highs = list(REFERENCE_HIGHS)
    lows = list(REFERENCE_LOWS)
    closes = list(REFERENCE_CLOSES)

    inputs = {
        "high": highs,
        "low": lows,
        "close": closes,
    }

    inputs[field][0] = invalid_value

    with pytest.raises(InvalidAnalysisInputError):
        calculate_atr(
            highs,
            lows,
            closes,
            period=3,
        )


def test_prefix_invariance():
    """Sinisiguro na hindi binabago ng future candles ang past ATR."""

    original_results = calculate_atr(
        REFERENCE_HIGHS,
        REFERENCE_LOWS,
        REFERENCE_CLOSES,
        period=3,
    )

    extended_results = calculate_atr(
        REFERENCE_HIGHS + (200.0, 190.0),
        REFERENCE_LOWS + (180.0, 170.0),
        REFERENCE_CLOSES + (190.0, 180.0),
        period=3,
    )

    assert extended_results[: len(original_results)] == (original_results)


def test_inputs_are_not_modified():
    """Sinisiguro na hindi mino-modify ang original inputs."""

    highs = list(REFERENCE_HIGHS)
    lows = list(REFERENCE_LOWS)
    closes = list(REFERENCE_CLOSES)

    original_highs = highs.copy()
    original_lows = lows.copy()
    original_closes = closes.copy()

    calculate_atr(highs, lows, closes, period=3)

    assert highs == original_highs
    assert lows == original_lows
    assert closes == original_closes


def test_atr_against_direct_wilder_formula():
    """Kinukumpara ang ATR sa original Wilder mathematical formula."""

    closes = tuple(2000.0 + ((index * 17) % 41) / 100 for index in range(7000))

    highs = tuple(close + 0.2 for close in closes)
    lows = tuple(close - 0.2 for close in closes)

    period = 14

    true_ranges = [highs[0] - lows[0]]

    for index in range(1, len(closes)):
        true_ranges.append(
            max(
                highs[index] - lows[index],
                abs(highs[index] - closes[index - 1]),
                abs(lows[index] - closes[index - 1]),
            )
        )

    previous_atr = fsum(true_ranges[:period]) / period

    expected = [previous_atr]

    for true_range in true_ranges[period:]:
        previous_atr = (previous_atr * (period - 1) + true_range) / period

        expected.append(previous_atr)

    results = calculate_atr(
        highs,
        lows,
        closes,
        period=period,
    )

    assert len(results) == len(closes)
    assert results[: period - 1] == (None,) * (period - 1)

    assert results[period - 1 :] == pytest.approx(
        expected,
        rel=RTOL,
        abs=ATOL,
    )

    assert all(value is not None and value >= 0.0 for value in results[period - 1 :])


def test_true_range_overflow():
    """Sinisiguro na controlled exception ang True Range overflow."""

    with pytest.raises(NumericalCalculationError):
        calculate_atr(
            highs=(1e308, 1e308),
            lows=(-1e308, -1e308),
            closes=(0.0, 0.0),
            period=2,
        )


def test_initial_atr_overflow():
    """Sinisiguro na controlled exception ang ATR initialization overflow."""

    with pytest.raises(NumericalCalculationError):
        calculate_atr(
            highs=(1e308, 1e308),
            lows=(0.0, 0.0),
            closes=(0.0, 0.0),
            period=2,
        )
