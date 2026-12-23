from collections.abc import Sequence

from app.technical_analysis.contracts import MACDConfig
from app.technical_analysis.indicators._common import (
    validate_numeric_inputs,
)
from app.technical_analysis.indicators.ema import calculate_ema
from app.technical_analysis.validation import (
    validate_finite_values,
    validate_indicator_config,
)

# Tatlong output values para sa bawat candle:
# MACD line, signal line, at histogram.
type MACDValues = tuple[
    float | None,
    float | None,
    float | None,
]


def calculate_macd(
    values: Sequence[float],
    fast_period: int,
    slow_period: int,
    signal_period: int,
) -> tuple[MACDValues, ...]:
    """Kinakalkula ang MACD line, signal line, at histogram."""

    config = MACDConfig(
        fast_period=fast_period,
        slow_period=slow_period,
        signal_period=signal_period,
    )

    validate_indicator_config(config)

    inputs = validate_numeric_inputs(values)

    # Walang available MACD kapag kulang ang slow EMA history.
    if len(inputs) < slow_period:
        return ((None, None, None),) * len(inputs)

    # Reuse ng existing EMA calculator.
    fast_ema = calculate_ema(
        inputs,
        period=fast_period,
    )

    slow_ema = calculate_ema(
        inputs,
        period=slow_period,
    )

    macd_line: list[float | None] = []

    # Kinukuha ang difference ng fast at slow EMA.
    for fast_value, slow_value in zip(
        fast_ema,
        slow_ema,
        strict=True,
    ):
        if fast_value is None or slow_value is None:
            macd_line.append(None)
        else:
            macd_line.append(fast_value - slow_value)

    validate_finite_values(macd_line)

    # Valid MACD values lamang ang ginagamit sa signal EMA.
    valid_macd_values = tuple(value for value in macd_line if value is not None)

    valid_signal_line = calculate_ema(
        valid_macd_values,
        period=signal_period,
    )

    # Ibinabalik ang alignment sa original candle positions.
    signal_line = (None,) * (slow_period - 1) + valid_signal_line

    results: list[MACDValues] = []
    histogram_values: list[float | None] = []

    for macd_value, signal_value in zip(
        macd_line,
        signal_line,
        strict=True,
    ):
        # Available lamang kapag valid ang MACD at signal.
        if macd_value is None or signal_value is None:
            histogram = None
        else:
            histogram = macd_value - signal_value

        histogram_values.append(histogram)

        results.append(
            (
                macd_value,
                signal_value,
                histogram,
            )
        )

    validate_finite_values(signal_line)
    validate_finite_values(histogram_values)

    return tuple(results)
