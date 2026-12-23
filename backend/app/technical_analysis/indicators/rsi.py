from collections.abc import Sequence
from math import fsum, isfinite

from app.technical_analysis.contracts import RSIConfig
from app.technical_analysis.exceptions import NumericalCalculationError
from app.technical_analysis.indicators._common import (
    validate_numeric_inputs,
)
from app.technical_analysis.validation import (
    validate_finite_values,
    validate_indicator_config,
)


def _calculate_gain_and_loss(
    previous_price: float,
    current_price: float,
) -> tuple[float, float]:
    """Kinukuha ang gain at loss mula sa pagbabago ng presyo."""

    change = current_price - previous_price

    if not isfinite(change):
        raise NumericalCalculationError("RSI price change produced a non-finite value.")

    gain = max(change, 0.0)
    loss = max(-change, 0.0)

    return gain, loss


def _calculate_rsi_value(
    average_gain: float,
    average_loss: float,
) -> float:
    """Kinokonvert ang average gain at loss sa RSI value."""

    # Walang movement kapag parehong zero ang gain at loss.
    if average_gain == 0.0 and average_loss == 0.0:
        return 50.0

    # Walang downward movement.
    if average_loss == 0.0:
        return 100.0

    # Walang upward movement.
    if average_gain == 0.0:
        return 0.0

    # Gumagamit ng stable ratio para maiwasan ang overflow.
    if average_gain >= average_loss:
        return 100.0 / (1.0 + average_loss / average_gain)

    ratio = average_gain / average_loss

    return 100.0 * ratio / (1.0 + ratio)


def calculate_rsi(
    values: Sequence[float],
    period: int,
) -> tuple[float | None, ...]:
    """Kinakalkula ang RSI gamit ang Wilder's smoothing method."""

    validate_indicator_config(RSIConfig(period=period))

    inputs = validate_numeric_inputs(values)

    results: list[float | None] = [None] * len(inputs)

    # Kailangan ng period + 1 candles para makabuo ng price changes.
    if len(inputs) <= period:
        return tuple(results)

    initial_gains: list[float] = []
    initial_losses: list[float] = []

    # Kinukuha ang unang gains at losses para sa initial averages.
    for index in range(1, period + 1):
        gain, loss = _calculate_gain_and_loss(
            inputs[index - 1],
            inputs[index],
        )

        initial_gains.append(gain)
        initial_losses.append(loss)

    try:
        average_gain = fsum(initial_gains) / period
        average_loss = fsum(initial_losses) / period

    except OverflowError as exc:
        raise NumericalCalculationError(
            "RSI initialization exceeded numerical limits."
        ) from exc

    # Unang available RSI value.
    results[period] = _calculate_rsi_value(
        average_gain,
        average_loss,
    )

    for index in range(period + 1, len(inputs)):
        gain, loss = _calculate_gain_and_loss(
            inputs[index - 1],
            inputs[index],
        )

        # Wilder's smoothing gamit ang equivalent stable formula.
        average_gain += (gain - average_gain) / period
        average_loss += (loss - average_loss) / period

        if not isfinite(average_gain) or not isfinite(average_loss):
            raise NumericalCalculationError(
                "RSI smoothing produced a non-finite value."
            )

        results[index] = _calculate_rsi_value(
            average_gain,
            average_loss,
        )

    validate_finite_values(results)

    return tuple(results)
