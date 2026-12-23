from math import fsum

import pytest

from app.technical_analysis.exceptions import (
    InvalidAnalysisInputError,
    InvalidIndicatorConfigError,
    NumericalCalculationError,
)
from app.technical_analysis.indicators.rsi import calculate_rsi

REFERENCE_VALUES = (
    100.0,
    102.0,
    101.0,
    104.0,
    102.0,
    105.0,
)

RTOL = 1e-12
ATOL = 1e-9


def test_rsi_reference_values():
    """Sinusuri ang RSI laban sa manually calculated values."""

    results = calculate_rsi(REFERENCE_VALUES, period=3)

    assert results[:3] == (None, None, None)

    assert results[3:] == pytest.approx(
        (
            100.0 * 5 / 6,
            100.0 * 10 / 18,
            100.0 * 47 / 63,
        ),
        rel=RTOL,
        abs=ATOL,
    )


def test_empty_inputs():
    """Sinusuri ang behavior kapag walang input values."""

    assert calculate_rsi((), period=14) == ()


@pytest.mark.parametrize("count", (1, 2, 13, 14))
def test_insufficient_history(count):
    """Sinisiguro na None kapag kulang ang price changes."""

    values = (100.0,) * count

    assert calculate_rsi(values, period=14) == (None,) * count


def test_exact_minimum_history():
    """Sinusuri kung nasa tamang index ang unang RSI value."""

    values = (100.0,) * 15

    results = calculate_rsi(values, period=14)

    assert results[:14] == (None,) * 14
    assert results[14] == 50.0


@pytest.mark.parametrize("period", (2, 14, 500))
def test_constant_prices(period):
    """Sinisiguro na RSI 50 kapag walang price movement."""

    values = (100.0,) * (period + 10)

    results = calculate_rsi(values, period=period)

    assert results[:period] == (None,) * period
    assert results[period:] == (50.0,) * 10


@pytest.mark.parametrize("period", (2, 14, 500))
def test_continuously_increasing_prices(period):
    """Sinisiguro na RSI 100 kapag walang losses."""

    values = tuple(100.0 + index for index in range(period + 10))

    results = calculate_rsi(values, period=period)

    assert results[:period] == (None,) * period
    assert results[period:] == (100.0,) * 10


@pytest.mark.parametrize("period", (2, 14, 500))
def test_continuously_decreasing_prices(period):
    """Sinisiguro na RSI 0 kapag walang gains."""

    values = tuple(1000.0 - index for index in range(period + 10))

    results = calculate_rsi(values, period=period)

    assert results[:period] == (None,) * period
    assert results[period:] == (0.0,) * 10


@pytest.mark.parametrize(
    "period",
    (-1, 0, 1, 501, True, 3.5, "14"),
)
def test_invalid_period(period):
    """Sinisiguro na nire-reject ang invalid RSI period."""

    with pytest.raises(InvalidIndicatorConfigError):
        calculate_rsi(REFERENCE_VALUES, period=period)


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
def test_invalid_numeric_input(invalid_value):
    """Sinisiguro na nire-reject ang invalid numerical inputs."""

    values = (100.0, invalid_value, 104.0, 106.0)

    with pytest.raises(InvalidAnalysisInputError):
        calculate_rsi(values, period=3)


def test_output_length_matches_input():
    """Sinisiguro na may output slot para sa bawat input candle."""

    results = calculate_rsi(REFERENCE_VALUES, period=3)

    assert len(results) == len(REFERENCE_VALUES)


def test_prefix_invariance():
    """Sinisiguro na hindi naaapektuhan ng future prices ang past RSI."""

    original_results = calculate_rsi(
        REFERENCE_VALUES,
        period=3,
    )

    extended_results = calculate_rsi(
        REFERENCE_VALUES + (500.0, 200.0, 800.0),
        period=3,
    )

    assert extended_results[: len(REFERENCE_VALUES)] == (original_results)


def test_input_is_not_modified():
    """Sinisiguro na hindi mino-modify ang original input."""

    values = list(REFERENCE_VALUES)
    original_values = values.copy()

    calculate_rsi(values, period=3)

    assert values == original_values


def test_rsi_bounds_on_large_dataset():
    """Sinisiguro na nasa 0 hanggang 100 ang lahat ng RSI values."""

    values = tuple(2000.0 + ((index * 17) % 41) / 100 for index in range(7000))

    results = calculate_rsi(values, period=14)

    assert len(results) == len(values)

    assert results[:14] == (None,) * 14

    assert all(value is not None and 0.0 <= value <= 100.0 for value in results[14:])


def test_rsi_against_direct_wilder_formula():
    """Kinukumpara ang stable implementation sa original Wilder formula."""

    values = tuple(2000.0 + ((index * 17) % 41) / 100 for index in range(1000))

    period = 14

    changes = [values[index] - values[index - 1] for index in range(1, len(values))]

    gains = [max(change, 0.0) for change in changes]
    losses = [max(-change, 0.0) for change in changes]

    average_gain = fsum(gains[:period]) / period
    average_loss = fsum(losses[:period]) / period

    expected = [100.0 - 100.0 / (1.0 + average_gain / average_loss)]

    for gain, loss in zip(
        gains[period:],
        losses[period:],
        strict=True,
    ):
        average_gain = (average_gain * (period - 1) + gain) / period

        average_loss = (average_loss * (period - 1) + loss) / period

        expected.append(100.0 - 100.0 / (1.0 + average_gain / average_loss))

    results = calculate_rsi(values, period=period)

    assert results[period:] == pytest.approx(
        expected,
        rel=RTOL,
        abs=ATOL,
    )


def test_flat_prices_after_upward_movement():
    """Sinisiguro na retained ang upward momentum sa smoothing."""

    values = (
        100.0,
        102.0,
        104.0,
        104.0,
        104.0,
        104.0,
    )

    results = calculate_rsi(values, period=2)

    assert results[2:] == (100.0,) * 4


def test_price_change_overflow():
    """Sinisiguro na controlled exception ang price change overflow."""

    values = (1e308, -1e308, 1e308)

    with pytest.raises(NumericalCalculationError):
        calculate_rsi(values, period=2)


def test_initial_average_overflow():
    """Sinisiguro na controlled exception ang initialization overflow."""

    values = (
        1.0,
        1e308,
        1.0,
        1e308,
    )

    with pytest.raises(NumericalCalculationError):
        calculate_rsi(values, period=3)
