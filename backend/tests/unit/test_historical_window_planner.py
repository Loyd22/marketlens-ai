from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from app.market_data.contracts import (
    MarketDataRequest,
    QuoteType,
    Timeframe,
)
from app.market_data.historical_ingestion_contracts import (
    HistoricalIngestionRequest,
    HistoricalWindowPlan,
)
from app.market_data.historical_window_planner import (
    HistoricalWindowPlanner,
)

START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def make_request(
    *,
    duration_days: int = 20,
    window_days: int = 7,
    timeframe: Timeframe = Timeframe.H1,
    quote_type: QuoteType = QuoteType.BID,
) -> HistoricalIngestionRequest:
    """Create a validated historical request for planner tests."""

    return HistoricalIngestionRequest(
        market_request=MarketDataRequest(
            instrument="XAU/USD",
            feed_code="default",
            timeframe=timeframe,
            quote_type=quote_type,
            start_time=START,
            end_time=START + timedelta(days=duration_days),
        ),
        window_days=window_days,
    )


@pytest.mark.parametrize(
    ("duration_days", "window_days", "expected_durations"),
    [
        (1, 7, [1]),
        (7, 7, [7]),
        (8, 7, [7, 1]),
        (14, 7, [7, 7]),
        (15, 7, [7, 7, 1]),
        (20, 7, [7, 7, 6]),
        (10, 3, [3, 3, 3, 1]),
        (5, 1, [1, 1, 1, 1, 1]),
        (12, 4, [4, 4, 4]),
    ],
)
def test_planner_generates_expected_window_durations(
    duration_days: int,
    window_days: int,
    expected_durations: list[int],
) -> None:
    """Verify exact and shortened historical window durations."""

    request = make_request(
        duration_days=duration_days,
        window_days=window_days,
    )

    plans = HistoricalWindowPlanner.plan(request)

    assert [plan.duration.days for plan in plans] == expected_durations


@pytest.mark.parametrize("timeframe", list(Timeframe))
def test_planner_supports_all_timeframes(
    timeframe: Timeframe,
) -> None:
    """Preserve every supported market data timeframe."""

    request = make_request(timeframe=timeframe)

    plans = HistoricalWindowPlanner.plan(request)

    assert all(plan.market_request.timeframe == timeframe for plan in plans)

    assert len(plans) == 3


@pytest.mark.parametrize("quote_type", list(QuoteType))
def test_planner_preserves_quote_type(
    quote_type: QuoteType,
) -> None:
    """Preserve the requested financial quote identity."""

    request = make_request(quote_type=quote_type)

    plans = HistoricalWindowPlanner.plan(request)

    assert all(plan.market_request.quote_type == quote_type for plan in plans)


@pytest.mark.parametrize("window_days", range(1, 8))
def test_planner_respects_configured_window_duration(
    window_days: int,
) -> None:
    """Prevent generated windows from exceeding configured limits."""

    request = make_request(
        duration_days=30,
        window_days=window_days,
    )

    plans = HistoricalWindowPlanner.plan(request)

    assert all(
        timedelta(0) < plan.duration <= timedelta(days=window_days) for plan in plans
    )


def test_planner_preserves_requested_boundaries() -> None:
    """Cover the exact requested interval without extending it."""

    request = make_request()

    plans = HistoricalWindowPlanner.plan(request)

    assert plans[0].market_request.start_time == request.market_request.start_time

    assert plans[-1].market_request.end_time == request.market_request.end_time


def test_planner_generates_contiguous_windows() -> None:
    """Prevent gaps and overlaps between neighboring windows."""

    request = make_request(duration_days=50)

    plans = HistoricalWindowPlanner.plan(request)

    for previous, current in zip(plans, plans[1:]):
        assert previous.market_request.end_time == current.market_request.start_time


def test_planner_assigns_sequential_window_numbers() -> None:
    """Assign contiguous window identifiers starting at one."""

    request = make_request(duration_days=50)

    plans = HistoricalWindowPlanner.plan(request)

    assert [plan.window_number for plan in plans] == list(range(1, len(plans) + 1))


def test_planner_preserves_financial_identity() -> None:
    """Preserve instrument, feed, timeframe, and quote type."""

    request = make_request()
    original = request.market_request

    plans = HistoricalWindowPlanner.plan(request)

    for plan in plans:
        planned = plan.market_request

        assert planned.instrument == original.instrument
        assert planned.feed_code == original.feed_code
        assert planned.timeframe == original.timeframe
        assert planned.quote_type == original.quote_type


def test_planner_returns_validated_window_contracts() -> None:
    """Return existing historical window plan contract instances."""

    request = make_request()

    plans = HistoricalWindowPlanner.plan(request)

    assert all(isinstance(plan, HistoricalWindowPlan) for plan in plans)


def test_planner_is_deterministic() -> None:
    """Generate identical plans for identical input requests."""

    request = make_request()

    first = HistoricalWindowPlanner.plan(request)
    second = HistoricalWindowPlanner.plan(request)

    assert first == second
    assert first is not second


def test_planner_does_not_modify_original_request() -> None:
    """Preserve the original historical request configuration."""

    request = make_request()
    original = replace(request)

    HistoricalWindowPlanner.plan(request)

    assert request == original


def test_planner_preserves_total_interval_duration() -> None:
    """Ensure planned durations equal the complete requested duration."""

    request = make_request(duration_days=50)

    plans = HistoricalWindowPlanner.plan(request)

    total_duration = sum(
        (plan.duration for plan in plans),
        timedelta(0),
    )

    assert total_duration == (
        request.market_request.end_time - request.market_request.start_time
    )


def test_planner_supports_ten_year_historical_request() -> None:
    """Plan a ten-year interval without missing any requested time."""

    start = datetime(2016, 11, 16, tzinfo=timezone.utc)
    end = datetime(2026, 11, 16, tzinfo=timezone.utc)

    request = HistoricalIngestionRequest(
        market_request=MarketDataRequest(
            instrument="XAU/USD",
            feed_code="default",
            timeframe=Timeframe.M1,
            quote_type=QuoteType.BID,
            start_time=start,
            end_time=end,
        ),
        window_days=7,
    )

    plans = HistoricalWindowPlanner.plan(request)

    assert len(plans) == 522

    assert plans[0].market_request.start_time == start
    assert plans[-1].market_request.end_time == end

    assert (
        sum(
            (plan.duration for plan in plans),
            timedelta(0),
        )
        == end - start
    )

    for previous, current in zip(plans, plans[1:]):
        assert previous.market_request.end_time == current.market_request.start_time


def test_planner_supports_subday_historical_interval() -> None:
    """Support requests shorter than one calendar day."""

    request = make_request()

    request = replace(
        request,
        market_request=replace(
            request.market_request,
            end_time=START + timedelta(hours=5),
        ),
    )

    plans = HistoricalWindowPlanner.plan(request)

    assert len(plans) == 1
    assert plans[0].duration == timedelta(hours=5)


def test_planner_supports_non_midnight_boundaries() -> None:
    """Preserve aligned intraday boundaries across multiple windows."""

    request = make_request()

    start = START + timedelta(hours=6)
    end = start + timedelta(days=8, hours=3)

    request = replace(
        request,
        market_request=replace(
            request.market_request,
            start_time=start,
            end_time=end,
        ),
    )

    plans = HistoricalWindowPlanner.plan(request)

    assert len(plans) == 2
    assert plans[0].duration == timedelta(days=7)

    assert plans[1].duration == timedelta(
        days=1,
        hours=3,
    )

    assert plans[-1].market_request.end_time == end


@pytest.mark.parametrize("invalid_request", [None, {}, "request", 123])
def test_planner_rejects_invalid_request_type(
    invalid_request: object,
) -> None:
    """Reject inputs outside the supported request contract."""

    with pytest.raises(
        TypeError,
        match="Historical ingestion request is required",
    ):
        HistoricalWindowPlanner.plan(invalid_request)
