from collections.abc import Sequence
from math import fsum, isfinite

from app.technical_analysis.contracts import ATRConfig
from app.technical_analysis.exceptions import (
    InvalidAnalysisInputError,
    NumericalCalculationError,
)
from app.technical_analysis.indicators._common import (
    validate_numeric_inputs,
)
from app.technical_analysis.validation import (
    validate_finite_values,
    validate_indicator_config,
)


def _calculate_true_range(
    high: float,
    low: float,
    previous_close: float | None,
) -> float:
    """Kinukuha ang pinakamalaking price range ng candle."""

    if previous_close is None:
        true_range = high - low
    else:
        true_range = max(
            high - low,
            abs(high - previous_close),
            abs(low - previous_close),
        )

    if not isfinite(true_range):
        raise NumericalCalculationError("ATR true range produced a non-finite value.")

    return true_range


def calculate_atr(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    period: int,
) -> tuple[float | None, ...]:
    """Kinakalkula ang ATR gamit ang Wilder's smoothing method."""

    validate_indicator_config(ATRConfig(period=period))

    high_values = validate_numeric_inputs(highs)
    low_values = validate_numeric_inputs(lows)
    close_values = validate_numeric_inputs(closes)

    # Dapat pare-pareho ang bilang ng high, low, at close values.
    if not (len(high_values) == len(low_values) == len(close_values)):
        raise InvalidAnalysisInputError(
            "ATR high, low, and close inputs must have equal lengths."
        )

    # Sinisiguro na valid ang price range ng bawat candle.
    for high, low, close in zip(
        high_values,
        low_values,
        close_values,
        strict=True,
    ):
        if not low <= close <= high:
            raise InvalidAnalysisInputError(
                "ATR candle must satisfy low <= close <= high."
            )

    results: list[float | None] = [None] * len(close_values)

    # Walang available ATR kapag kulang ang history.
    if len(close_values) < period:
        return tuple(results)

    initial_true_ranges: list[float] = []

    # Kinukuha ang unang True Ranges para sa initial ATR.
    for index in range(period):
        previous_close = None if index == 0 else close_values[index - 1]

        true_range = _calculate_true_range(
            high_values[index],
            low_values[index],
            previous_close,
        )

        initial_true_ranges.append(true_range)

    try:
        previous_atr = fsum(initial_true_ranges) / period

    except OverflowError as exc:
        raise NumericalCalculationError(
            "ATR initialization exceeded numerical limits."
        ) from exc

    # Unang available ATR value.
    results[period - 1] = previous_atr

    for index in range(period, len(close_values)):
        true_range = _calculate_true_range(
            high_values[index],
            low_values[index],
            close_values[index - 1],
        )

        # Ina-update ang ATR gamit ang stable Wilder formula.
        previous_atr += (true_range - previous_atr) / period

        if not isfinite(previous_atr):
            raise NumericalCalculationError(
                "ATR smoothing produced a non-finite value."
            )

        results[index] = previous_atr

    validate_finite_values(results)

    return tuple(results)
