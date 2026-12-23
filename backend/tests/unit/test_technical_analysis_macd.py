import pytest

from app.technical_analysis.exceptions import (
    InvalidAnalysisInputError,
    InvalidIndicatorConfigError,
    NumericalCalculationError,
)
from app.technical_analysis.indicators.macd import calculate_macd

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


def test_macd_reference_values():
    """Sinusuri ang MACD laban sa manually calculated results."""

    results = calculate_macd(
        REFERENCE_VALUES,
        fast_period=2,
        slow_period=3,
        signal_period=2,
    )

    assert results[:2] == (
        (None, None, None),
        (None, None, None),
    )

    assert results[2][0] == pytest.approx(
        1.0,
        rel=RTOL,
        abs=ATOL,
    )

    assert results[2][1:] == (None, None)

    expected = (
        (5.0 / 3, 4.0 / 3, 1.0 / 3),
        (8.0 / 9, 28.0 / 27, -4.0 / 27),
        (7.0 / 54, 35.0 / 81, -49.0 / 162),
    )

    for actual, expected_point in zip(
        results[3:],
        expected,
        strict=True,
    ):
        assert actual == pytest.approx(
            expected_point,
            rel=RTOL,
            abs=ATOL,
        )


def test_empty_inputs():
    """Sinusuri ang behavior kapag walang historical values."""

    assert calculate_macd((), 12, 26, 9) == ()


@pytest.mark.parametrize("count", (1, 12, 25))
def test_insufficient_slow_ema_history(count):
    """Sinisiguro na unavailable ang MACD kapag kulang ang history."""

    values = (100.0,) * count

    results = calculate_macd(values, 12, 26, 9)

    assert results == ((None, None, None),) * count


def test_macd_available_before_signal_line():
    """Sinisiguro na hindi hinihintay ng MACD ang signal line."""

    values = (100.0,) * 26

    results = calculate_macd(values, 12, 26, 9)

    assert results[:25] == ((None, None, None),) * 25

    assert results[25][0] == pytest.approx(
        0.0,
        abs=ATOL,
    )

    assert results[25][1:] == (None, None)


def test_default_period_alignment():
    """Sinusuri ang tamang first available MACD at signal indices."""

    values = tuple(2000.0 + index for index in range(40))

    results = calculate_macd(values, 12, 26, 9)

    assert len(results) == 40

    assert results[:25] == ((None, None, None),) * 25

    for macd_value, signal, histogram in results[25:33]:
        assert macd_value is not None
        assert signal is None
        assert histogram is None

    for point in results[33:]:
        assert all(value is not None for value in point)


@pytest.mark.parametrize(
    ("fast_period", "slow_period", "signal_period"),
    (
        (2, 3, 2),
        (12, 26, 9),
        (499, 500, 200),
    ),
)
def test_constant_prices(
    fast_period,
    slow_period,
    signal_period,
):
    """Sinisiguro na zero ang MACD outputs sa constant prices."""

    minimum = slow_period + signal_period - 1

    values = (100.0,) * (minimum + 10)

    results = calculate_macd(
        values,
        fast_period,
        slow_period,
        signal_period,
    )

    assert len(results) == len(values)

    for point in results[minimum - 1 :]:
        assert point == pytest.approx(
            (0.0, 0.0, 0.0),
            rel=RTOL,
            abs=ATOL,
        )


@pytest.mark.parametrize(
    ("fast_period", "slow_period", "signal_period"),
    (
        (1, 26, 9),
        (12, 501, 9),
        (12, 12, 9),
        (26, 12, 9),
        (12, 26, 1),
        (12, 26, 201),
        (True, 26, 9),
        (12, True, 9),
        (12, 26, True),
        (12.5, 26, 9),
        (12, "26", 9),
        (12, 26, 9.5),
    ),
)
def test_invalid_configuration(
    fast_period,
    slow_period,
    signal_period,
):
    """Sinisiguro na nire-reject ang invalid MACD configuration."""

    with pytest.raises(InvalidIndicatorConfigError):
        calculate_macd(
            REFERENCE_VALUES,
            fast_period,
            slow_period,
            signal_period,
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
def test_invalid_numeric_input(invalid_value):
    """Sinisiguro na nire-reject ang invalid numerical values."""

    values = (
        100.0,
        invalid_value,
        102.0,
        103.0,
    )

    with pytest.raises(InvalidAnalysisInputError):
        calculate_macd(values, 2, 3, 2)


def test_increasing_prices_produce_positive_macd():
    """Sinusuri ang positive MACD sa tuloy-tuloy na pagtaas."""

    values = tuple(100.0 + index for index in range(100))

    results = calculate_macd(values, 12, 26, 9)

    for macd_value, signal, _ in results[33:]:
        assert macd_value is not None
        assert signal is not None

        assert macd_value > 0.0
        assert signal > 0.0


def test_decreasing_prices_produce_negative_macd():
    """Sinusuri ang negative MACD at signal sa pagbaba ng presyo."""

    values = tuple(2000.0 - index for index in range(100))

    results = calculate_macd(values, 12, 26, 9)

    for macd_value, signal, _ in results[33:]:
        assert macd_value is not None
        assert signal is not None

        assert macd_value < 0.0
        assert signal < 0.0


def test_histogram_matches_macd_minus_signal():
    """Sinisiguro na tama ang histogram relationship."""

    values = tuple(2000.0 + ((index * 17) % 41) / 100 for index in range(7000))

    results = calculate_macd(values, 12, 26, 9)

    assert len(results) == len(values)

    for macd_value, signal, histogram in results[33:]:
        assert macd_value is not None
        assert signal is not None
        assert histogram is not None

        assert histogram == pytest.approx(
            macd_value - signal,
            rel=RTOL,
            abs=ATOL,
        )


def test_prefix_invariance():
    """Sinisiguro na hindi binabago ng future data ang past MACD."""

    original = calculate_macd(
        REFERENCE_VALUES,
        2,
        3,
        2,
    )

    extended = calculate_macd(
        REFERENCE_VALUES + (500.0, 200.0, 800.0),
        2,
        3,
        2,
    )

    assert extended[: len(REFERENCE_VALUES)] == original


def test_input_is_not_modified():
    """Sinisiguro na hindi mino-modify ang original input."""

    values = list(REFERENCE_VALUES)
    original = values.copy()

    calculate_macd(values, 2, 3, 2)

    assert values == original


def test_numerical_overflow():
    """Sinisiguro na controlled exception ang numerical overflow."""

    values = (1e308, 1e308, 1e308)

    with pytest.raises(NumericalCalculationError):
        calculate_macd(values, 2, 3, 2)
