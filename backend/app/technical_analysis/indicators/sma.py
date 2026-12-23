from collections.abc import Sequence
from math import isfinite

from app.technical_analysis.contracts import SMAConfig
from app.technical_analysis.exceptions import NumericalCalculationError
from app.technical_analysis.indicators._common import (
    validate_numeric_inputs,
)
from app.technical_analysis.validation import (
    validate_finite_values,
    validate_indicator_config,
)


def _update_rolling_sum(
    total: float,
    correction: float,
    value: float,
) -> tuple[float, float]:
    """Ina-update ang rolling sum habang binabawasan ang precision errors."""

    updated_total = total + value

    if abs(total) >= abs(value):
        correction += (total - updated_total) + value
    else:
        correction += (value - updated_total) + total

    if not isfinite(updated_total) or not isfinite(correction):
        raise NumericalCalculationError("SMA rolling sum produced a non-finite value.")

    return updated_total, correction


def calculate_sma(
    values: Sequence[float],
    period: int,
) -> tuple[float | None, ...]:
    """Kinakalkula ang Simple Moving Average gamit ang rolling sum."""

    validate_indicator_config(SMAConfig(period=period))

    inputs = validate_numeric_inputs(values)

    results: list[float | None] = [None] * len(inputs)

    total = 0.0
    correction = 0.0

    for index, value in enumerate(inputs):
        # Tinatanggal ang lumang value sa moving window.
        if index >= period:
            total, correction = _update_rolling_sum(
                total,
                correction,
                -inputs[index - period],
            )

        # Idinadagdag ang pinakabagong value.
        total, correction = _update_rolling_sum(
            total,
            correction,
            value,
        )

        # Naglalabas lamang ng SMA kapag sapat na ang candles.
        if index >= period - 1:
            results[index] = (total + correction) / period

    validate_finite_values(results)

    return tuple(results)
