from app.market_data.contracts import Timeframe
from app.technical_analysis.contracts import (
    QualityWarning,
    QualityWarningCode,
)
from app.technical_analysis.validation import get_timeframe_duration
from app.technical_analysis.warmup import CalculationWindow


def build_window_warnings(
    window: CalculationWindow,
    timeframe: Timeframe,
    indicator_id: str,
) -> tuple[QualityWarning, ...]:
    """Tinutukoy ang warm-up limitations at gaps sa calculation window."""

    warnings: list[QualityWarning] = []

    # Walang calculation window kapag walang output candles.
    if not window.candles:
        return ()

    if not window.warmup_satisfied:
        warnings.append(
            QualityWarning(
                code=QualityWarningCode.LIMITED_WARMUP,
                message=(
                    f"{indicator_id}: requested "
                    f"{window.warmup_requested} warm-up candles, "
                    f"but only {window.warmup_used} were available."
                ),
            )
        )

    duration = get_timeframe_duration(timeframe)

    gap_count = 0
    first_gap_start = None
    last_gap_end = None

    # Sinusuri ang pagitan ng magkakasunod na candle timestamps.
    for previous, current in zip(
        window.candles[:-1],
        window.candles[1:],
        strict=True,
    ):
        expected_open_time = previous.open_time + duration

        if current.open_time > expected_open_time:
            gap_count += 1

            if first_gap_start is None:
                first_gap_start = expected_open_time

            last_gap_end = current.open_time

    # Hindi ipinapalagay na missing data agad ang lahat ng gaps.
    if gap_count > 0:
        warnings.append(
            QualityWarning(
                code=QualityWarningCode.UNKNOWN_GAP,
                message=(
                    f"{gap_count} candle timestamp gap(s) detected. "
                    "The cause of these gaps has not been verified."
                ),
                affected_start=first_gap_start,
                affected_end=last_gap_end,
            )
        )

    return tuple(warnings)
