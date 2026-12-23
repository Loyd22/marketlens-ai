from math import fsum

import pytest
from app.technical_analysis.indicators.ema import calculate_ema
from app.technical_analysis.indicators.sma import calculate_sma

from app.technical_analysis.exceptions import (
    InvalidAnalysisInputError,
    InvalidIndicatorConfigError,
    NumericalCalculationError,
)

REFERENCE_VALUES = (
    100.0,
    102.0,
    104.0,
    110.0,
    108.0,
    106.0,
)

RTOL = 1e-12
ATOL = 1e-9


def test_sma_reference_values():
    """Sinusuri ang SMA laban sa known mathematical results."""

    results = calculate_sma(REFERENCE_VALUES, period=3)

    assert results[:2] == (None, None)

    assert results[2:] == pytest.approx(
        (102.0, 316.0 / 3, 322.0 / 3, 108.0),
        rel=RTOL,
        abs=ATOL,
    )


def test_ema_reference_values():
    """Sinusuri ang EMA gamit ang known mathematical results."""

    results = calculate_ema(REFERENCE_VALUES, period=3)

    assert results[:2] == (None, None)

    assert results[2:] == pytest.approx(
        (102.0, 106.0, 107.0, 106.5),
        rel=RTOL,
        abs=ATOL,
    )


@pytest.mark.parametrize(
    "calculator",
    (calculate_sma, calculate_ema),
)
def test_empty_inputs(calculator):
    """Sinusuri ang behavior kapag walang input values."""

    assert calculator((), period=3) == ()


@pytest.mark.parametrize(
    "calculator",
    (calculate_sma, calculate_ema),
)
def test_insufficient_history(calculator):
    """Sinisiguro na None ang output kapag kulang ang history."""

    results = calculator((100.0, 102.0), period=3)

    assert results == (None, None)


@pytest.mark.parametrize(
    "calculator",
    (calculate_sma, calculate_ema),
)
def test_exact_minimum_history(calculator):
    """Sinusuri kung tama ang unang available indicator value."""

    results = calculator(
        (100.0, 102.0, 104.0),
        period=3,
    )

    assert results == (None, None, 102.0)


@pytest.mark.parametrize(
    "calculator",
    (calculate_sma, calculate_ema),
)
@pytest.mark.parametrize("period", (2, 20, 500))
def test_constant_values(calculator, period):
    """Sinisiguro na stable ang resulta kapag pareho ang prices."""

    values = (100.0,) * (period + 10)

    results = calculator(values, period=period)

    assert len(results) == len(values)

    assert results[: period - 1] == (None,) * (period - 1)

    assert results[period - 1 :] == pytest.approx(
        (100.0,) * 11,
        rel=RTOL,
        abs=ATOL,
    )


@pytest.mark.parametrize(
    "calculator",
    (calculate_sma, calculate_ema),
)
@pytest.mark.parametrize(
    "period",
    (-1, 0, 1, 501, True, 3.5, "3"),
)
def test_invalid_period(calculator, period):
    """Sinisiguro na nire-reject ang invalid indicator period."""

    with pytest.raises(InvalidIndicatorConfigError):
        calculator(REFERENCE_VALUES, period=period)


@pytest.mark.parametrize(
    "calculator",
    (calculate_sma, calculate_ema),
)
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
def test_invalid_numeric_input(calculator, invalid_value):
    """Sinisiguro na nire-reject ang invalid numerical values."""

    with pytest.raises(InvalidAnalysisInputError):
        calculator(
            (100.0, invalid_value, 104.0),
            period=3,
        )


@pytest.mark.parametrize(
    "calculator",
    (calculate_sma, calculate_ema),
)
def test_prefix_invariance(calculator):
    """Sinisiguro na hindi binabago ng future values ang past results."""

    original = calculate_inputs = REFERENCE_VALUES

    extended = calculate_inputs + (500.0, 200.0, 800.0)

    original_results = calculator(original, period=3)

    extended_results = calculator(extended, period=3)

    assert extended_results[: len(original)] == original_results


@pytest.mark.parametrize(
    "calculator",
    (calculate_sma, calculate_ema),
)
def test_input_is_not_modified(calculator):
    """Sinisiguro na hindi mino-modify ang original input."""

    values = list(REFERENCE_VALUES)

    original_values = values.copy()

    calculator(values, period=3)

    assert values == original_values


def test_sma_against_direct_window_calculation():
    """Kinukumpara ang rolling SMA sa direct mathematical calculation."""

    values = tuple(2000.0 + ((index * 17) % 41) / 100 for index in range(7000))

    period = 20

    results = calculate_sma(values, period=period)

    expected = tuple(
        fsum(values[index - period + 1 : index + 1]) / period
        for index in range(period - 1, len(values))
    )

    assert results[period - 1 :] == pytest.approx(
        expected,
        rel=RTOL,
        abs=ATOL,
    )


def test_sma_rolling_precision():
    """Sinusuri ang precision kapag tinanggal ang malaking value."""

    results = calculate_sma(
        (1e16, 1.0, 1.0),
        period=2,
    )

    assert results[-1] == pytest.approx(
        1.0,
        rel=RTOL,
        abs=ATOL,
    )


def test_ema_accepts_signed_values():
    """Sinisiguro na reusable ang EMA para sa MACD signal line."""

    results = calculate_ema(
        (-2.0, 2.0, 4.0, -4.0),
        period=2,
    )

    assert results[0] is None

    assert results[1:] == pytest.approx(
        (0.0, 8.0 / 3, -16.0 / 9),
        rel=RTOL,
        abs=ATOL,
    )


@pytest.mark.parametrize(
    "calculator",
    (calculate_sma, calculate_ema),
)
def test_numerical_overflow(calculator):
    """Sinisiguro na controlled exception ang numerical overflow."""

    with pytest.raises(NumericalCalculationError):
        calculator(
            (1e308, 1e308),
            period=2,
        )
