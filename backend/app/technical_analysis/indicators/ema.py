from collections.abc import Sequence
from math import fsum

from app.technical_analysis.contracts import EMAConfig
from app.technical_analysis.exceptions import NumericalCalculationError
from app.technical_analysis.indicators._common import (
    validate_numeric_inputs,
)
from app.technical_analysis.validation import (
    validate_finite_values,
    validate_indicator_config,
)


def calculate_ema(
    values: Sequence[float],
    period: int,
) -> tuple[float | None, ...]:
    """Kinakalkula ang Exponential Moving Average gamit ang SMA seed."""

    validate_indicator_config(EMAConfig(period=period))

    inputs = validate_numeric_inputs(values)

    results: list[float | None] = [None] * len(inputs)

    # Walang EMA kapag kulang ang historical values.
    if len(inputs) < period:
        return tuple(results)

    multiplier = 2.0 / (period + 1)

    try:
        # Ginagamit ang unang SMA bilang initial EMA.
        previous_ema = fsum(inputs[:period]) / period

        results[period - 1] = previous_ema

        # Kinakalkula ang EMA gamit ang previous EMA at bagong value.
        for index in range(period, len(inputs)):
            previous_ema = fsum(
                (
                    inputs[index] * multiplier,
                    previous_ema * (1.0 - multiplier),
                )
            )

            results[index] = previous_ema

    except OverflowError as exc:
        raise NumericalCalculationError(
            "EMA calculation exceeded numerical limits."
        ) from exc

    validate_finite_values(results)

    return tuple(results)
