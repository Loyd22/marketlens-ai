from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.technical_analysis.quality import build_window_warnings

from app.market_data.contracts import Timeframe
from app.technical_analysis.contracts import (
    AnalysisCandle,
    QualityWarningCode,
)
from app.technical_analysis.warmup import CalculationWindow

BASE_TIME = datetime(2026, 12, 1, tzinfo=UTC)


def make_candle(offset: int) -> AnalysisCandle:
    """Gumagawa ng sample candle para sa quality tests."""

    return AnalysisCandle(
        series_id=1,
        timeframe=Timeframe.M1,
        open_time=BASE_TIME + timedelta(minutes=offset),
        open=Decimal("2000"),
        high=Decimal("2001"),
        low=Decimal("1999"),
        close=Decimal("2000"),
        is_complete=True,
    )


def test_complete_continuous_window_has_no_warnings():
    """Sinisiguro na walang warnings sa sapat at continuous na window."""

    window = CalculationWindow(
        candles=tuple(make_candle(i) for i in range(5)),
        warmup_requested=2,
        warmup_used=2,
    )

    warnings = build_window_warnings(
        window,
        Timeframe.M1,
        "sma_3",
    )

    assert warnings == ()


def test_limited_warmup_warning():
    """Sinisuri ang warning kapag kulang ang warm-up candles."""

    window = CalculationWindow(
        candles=tuple(make_candle(i) for i in range(5)),
        warmup_requested=10,
        warmup_used=2,
    )

    warnings = build_window_warnings(
        window,
        Timeframe.M1,
        "ema_2",
    )

    assert len(warnings) == 1

    assert warnings[0].code == QualityWarningCode.LIMITED_WARMUP


def test_unknown_gap_warning():
    """Sinisuri ang warning kapag may timestamp gap sa candles."""

    window = CalculationWindow(
        candles=(
            make_candle(0),
            make_candle(1),
            make_candle(3),
            make_candle(4),
        ),
        warmup_requested=1,
        warmup_used=1,
    )

    warnings = build_window_warnings(
        window,
        Timeframe.M1,
        "sma_2",
    )

    assert len(warnings) == 1

    warning = warnings[0]

    assert warning.code == QualityWarningCode.UNKNOWN_GAP

    assert warning.affected_start == (BASE_TIME + timedelta(minutes=2))

    assert warning.affected_end == (BASE_TIME + timedelta(minutes=3))


def test_multiple_gaps_are_aggregated():
    """Sinisiguro na hindi gumagawa ng warning para sa bawat gap."""

    window = CalculationWindow(
        candles=(
            make_candle(0),
            make_candle(2),
            make_candle(5),
            make_candle(6),
        ),
        warmup_requested=1,
        warmup_used=1,
    )

    warnings = build_window_warnings(
        window,
        Timeframe.M1,
        "sma_2",
    )

    assert len(warnings) == 1

    assert warnings[0].code == QualityWarningCode.UNKNOWN_GAP

    assert "2 candle timestamp gap(s)" in warnings[0].message


def test_limited_warmup_and_unknown_gap():
    """Sinisiguro na parehong warnings ay maaaring lumabas."""

    window = CalculationWindow(
        candles=(
            make_candle(0),
            make_candle(3),
            make_candle(4),
        ),
        warmup_requested=10,
        warmup_used=1,
    )

    warnings = build_window_warnings(
        window,
        Timeframe.M1,
        "ema_2",
    )

    assert {warning.code for warning in warnings} == {
        QualityWarningCode.LIMITED_WARMUP,
        QualityWarningCode.UNKNOWN_GAP,
    }


def test_empty_window_has_no_window_warnings():
    """Sinisiguro na walang misleading warm-up warning sa empty window."""

    window = CalculationWindow(
        candles=(),
        warmup_requested=10,
        warmup_used=0,
    )

    warnings = build_window_warnings(
        window,
        Timeframe.M1,
        "ema_2",
    )

    assert warnings == ()
