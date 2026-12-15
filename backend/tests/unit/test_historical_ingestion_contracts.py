from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.market_data.contracts import (
    MarketDataRequest,
    QuoteType,
    Timeframe,
)
from app.market_data.exceptions import CandleTimestampAlignmentError
from app.market_data.historical_ingestion_contracts import (
    HistoricalIngestionRequest,
    HistoricalOperationProgress,
    HistoricalOperationResult,
    HistoricalOperationStatus,
    HistoricalProcessingStatistics,
    HistoricalWindowPlan,
    HistoricalWindowStatus,
)
from app.market_data.ingestion_contracts import (
    ImportStatus,
    IngestionExecutionContext,
    IngestionFailureCode,
    IngestionRequest,
    IngestionResult,
)


@pytest.mark.parametrize(
    ("member", "expected"),
    [
        (HistoricalOperationStatus.PENDING, "pending"),
        (HistoricalOperationStatus.RUNNING, "running"),
        (HistoricalOperationStatus.PAUSED, "paused"),
        (HistoricalOperationStatus.COMPLETED, "completed"),
        (HistoricalOperationStatus.PARTIAL, "partial"),
        (HistoricalOperationStatus.FAILED, "failed"),
    ],
)
def test_historical_operation_status_values(
    member: HistoricalOperationStatus,
    expected: str,
) -> None:
    """Verify stable operation status values and enum conversion."""

    assert member.value == expected
    assert HistoricalOperationStatus(expected) is member


@pytest.mark.parametrize(
    ("member", "expected"),
    [
        (HistoricalWindowStatus.PENDING, "pending"),
        (HistoricalWindowStatus.RUNNING, "running"),
        (HistoricalWindowStatus.RETRY_WAIT, "retry_wait"),
        (HistoricalWindowStatus.COMPLETED, "completed"),
        (HistoricalWindowStatus.PARTIAL, "partial"),
        (HistoricalWindowStatus.FAILED, "failed"),
    ],
)
def test_historical_window_status_values(
    member: HistoricalWindowStatus,
    expected: str,
) -> None:
    """Verify stable window status values and enum conversion."""

    assert member.value == expected
    assert HistoricalWindowStatus(expected) is member


@pytest.mark.parametrize(
    ("member", "expected"),
    [
        (IngestionFailureCode.PROVIDER_TIMEOUT, "provider_timeout"),
        (IngestionFailureCode.PROVIDER_CONNECTION, "provider_connection"),
        (IngestionFailureCode.PROVIDER_UNAVAILABLE, "provider_unavailable"),
        (IngestionFailureCode.PROVIDER_RATE_LIMITED, "provider_rate_limited"),
        (IngestionFailureCode.UNSUPPORTED_REQUEST, "unsupported_request"),
        (
            IngestionFailureCode.INVALID_PROVIDER_RESPONSE,
            "invalid_provider_response",
        ),
        (IngestionFailureCode.PROVIDER_ERROR, "provider_error"),
        (IngestionFailureCode.NORMALIZATION_FAILED, "normalization_failed"),
        (IngestionFailureCode.CORRECTION_REQUIRED, "correction_required"),
        (IngestionFailureCode.PERSISTENCE_FAILED, "persistence_failed"),
        (IngestionFailureCode.EXECUTION_ABANDONED, "execution_abandoned"),
    ],
)
def test_ingestion_failure_code_values(
    member: IngestionFailureCode,
    expected: str,
) -> None:
    """Verify stable failure classifications and enum conversion."""

    assert member.value == expected
    assert IngestionFailureCode(expected) is member


@pytest.mark.parametrize(
    "value",
    ["", "unknown", "PENDING", "retry_wait"],
)
def test_historical_operation_status_rejects_invalid_values(
    value: str,
) -> None:
    """Reject values outside the supported operation lifecycle."""

    with pytest.raises(ValueError):
        HistoricalOperationStatus(value)


@pytest.mark.parametrize(
    "value",
    ["", "unknown", "RUNNING", "paused"],
)
def test_historical_window_status_rejects_invalid_values(
    value: str,
) -> None:
    """Reject values outside the supported window lifecycle."""

    with pytest.raises(ValueError):
        HistoricalWindowStatus(value)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "unknown",
        "PROVIDER_TIMEOUT",
        "commit_uncertain",
        "ownership_lost",
        "empty_response",
    ],
)
def test_ingestion_failure_code_rejects_invalid_values(
    value: str,
) -> None:
    """Reject unsupported or unconfirmed failure classifications."""

    with pytest.raises(ValueError):
        IngestionFailureCode(value)


@pytest.fixture
def historical_market_request() -> MarketDataRequest:
    """Create a valid ten-year historical market data request."""

    return MarketDataRequest(
        instrument="XAU/USD",
        feed_code="default",
        timeframe=Timeframe.M1,
        quote_type=QuoteType.BID,
        start_time=datetime(2016, 11, 17, tzinfo=timezone.utc),
        end_time=datetime(2026, 11, 17, tzinfo=timezone.utc),
    )


def test_historical_request_default_configuration(
    historical_market_request: MarketDataRequest,
) -> None:
    """Verify the default historical execution configuration."""

    request = HistoricalIngestionRequest(
        market_request=historical_market_request,
    )

    assert request.market_request is historical_market_request
    assert request.window_days == 7
    assert request.accept_correction is False
    assert request.max_attempts_per_window == 3
    assert request.retry_base_delay_seconds == 5
    assert request.request_delay_seconds == 2
    assert request.retry_policy_version == 1


def test_historical_request_accepts_custom_configuration(
    historical_market_request: MarketDataRequest,
) -> None:
    """Accept valid explicitly configured execution settings."""

    request = HistoricalIngestionRequest(
        market_request=historical_market_request,
        window_days=3,
        accept_correction=True,
        max_attempts_per_window=5,
        retry_base_delay_seconds=10,
        request_delay_seconds=15,
        retry_policy_version=1,
    )

    assert request.window_days == 3
    assert request.accept_correction is True
    assert request.max_attempts_per_window == 5
    assert request.retry_base_delay_seconds == 10
    assert request.request_delay_seconds == 15
    assert request.retry_policy_version == 1


def test_historical_request_accepts_short_range(
    historical_market_request: MarketDataRequest,
) -> None:
    """Allow configurable ranges shorter than ten years."""

    market_request = replace(
        historical_market_request,
        end_time=historical_market_request.start_time + timedelta(days=1),
    )

    request = HistoricalIngestionRequest(
        market_request=market_request,
    )

    assert request.market_request.end_time - market_request.start_time == (
        timedelta(days=1)
    )


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("window_days", 1),
        ("window_days", 7),
        ("max_attempts_per_window", 1),
        ("max_attempts_per_window", 5),
        ("retry_base_delay_seconds", 1),
        ("retry_base_delay_seconds", 60),
        ("request_delay_seconds", 0),
        ("request_delay_seconds", 300),
        ("retry_policy_version", 1),
    ],
)
def test_historical_request_accepts_configuration_boundaries(
    historical_market_request: MarketDataRequest,
    field_name: str,
    value: int,
) -> None:
    """Accept inclusive minimum and maximum configuration values."""

    request = HistoricalIngestionRequest(
        market_request=historical_market_request,
        **{field_name: value},
    )

    assert getattr(request, field_name) == value


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("window_days", 0),
        ("window_days", 8),
        ("window_days", -1),
        ("max_attempts_per_window", 0),
        ("max_attempts_per_window", 6),
        ("max_attempts_per_window", -1),
        ("retry_base_delay_seconds", 0),
        ("retry_base_delay_seconds", 61),
        ("request_delay_seconds", -1),
        ("request_delay_seconds", 301),
        ("retry_policy_version", 0),
        ("retry_policy_version", 2),
        ("retry_policy_version", -1),
    ],
)
def test_historical_request_rejects_out_of_range_configuration(
    historical_market_request: MarketDataRequest,
    field_name: str,
    value: int,
) -> None:
    """Reject configuration values outside their supported ranges."""

    with pytest.raises(ValueError):
        HistoricalIngestionRequest(
            market_request=historical_market_request,
            **{field_name: value},
        )


@pytest.mark.parametrize(
    "field_name",
    [
        "window_days",
        "max_attempts_per_window",
        "retry_base_delay_seconds",
        "request_delay_seconds",
        "retry_policy_version",
    ],
)
@pytest.mark.parametrize("value", [True, False, 1.5, "3", None])
def test_historical_request_rejects_non_integer_configuration(
    historical_market_request: MarketDataRequest,
    field_name: str,
    value: object,
) -> None:
    """Reject implicit conversions and Boolean integer values."""

    with pytest.raises(TypeError):
        HistoricalIngestionRequest(
            market_request=historical_market_request,
            **{field_name: value},
        )


@pytest.mark.parametrize("value", [None, {}, "XAU/USD", 123])
def test_historical_request_rejects_invalid_market_request(
    value: object,
) -> None:
    """Require a validated MarketDataRequest instance."""

    with pytest.raises(TypeError):
        HistoricalIngestionRequest(market_request=value)


@pytest.mark.parametrize("value", [0, 1, "true", None])
def test_historical_request_rejects_non_boolean_correction(
    historical_market_request: MarketDataRequest,
    value: object,
) -> None:
    """Require strict Boolean correction authorization."""

    with pytest.raises(TypeError):
        HistoricalIngestionRequest(
            market_request=historical_market_request,
            accept_correction=value,
        )


@pytest.mark.parametrize("timeframe", list(Timeframe))
def test_historical_request_accepts_aligned_boundaries(
    historical_market_request: MarketDataRequest,
    timeframe: Timeframe,
) -> None:
    """Accept aligned historical boundaries for every timeframe."""

    market_request = replace(
        historical_market_request,
        timeframe=timeframe,
    )

    request = HistoricalIngestionRequest(
        market_request=market_request,
    )

    assert request.market_request.timeframe is timeframe


@pytest.mark.parametrize(
    ("timeframe", "offset"),
    [
        (Timeframe.M1, timedelta(seconds=1)),
        (Timeframe.M5, timedelta(minutes=1)),
        (Timeframe.M15, timedelta(minutes=5)),
        (Timeframe.H1, timedelta(minutes=30)),
        (Timeframe.H4, timedelta(hours=1)),
        (Timeframe.D1, timedelta(hours=12)),
    ],
)
@pytest.mark.parametrize("boundary", ["start_time", "end_time"])
def test_historical_request_rejects_misaligned_boundaries(
    historical_market_request: MarketDataRequest,
    timeframe: Timeframe,
    offset: timedelta,
    boundary: str,
) -> None:
    """Reject misaligned start and end boundaries for every timeframe."""

    market_request = replace(
        historical_market_request,
        timeframe=timeframe,
        **{
            boundary: getattr(historical_market_request, boundary) + offset,
        },
    )

    with pytest.raises(CandleTimestampAlignmentError):
        HistoricalIngestionRequest(
            market_request=market_request,
        )


def test_historical_request_preserves_utc_boundaries() -> None:
    """Validate timeframe alignment after UTC conversion."""

    local_timezone = timezone(timedelta(hours=8))

    market_request = MarketDataRequest(
        instrument="XAU/USD",
        feed_code="default",
        timeframe=Timeframe.D1,
        quote_type=QuoteType.BID,
        start_time=datetime(2016, 11, 17, 8, tzinfo=local_timezone),
        end_time=datetime(2026, 11, 17, 8, tzinfo=local_timezone),
    )

    request = HistoricalIngestionRequest(
        market_request=market_request,
    )

    assert request.market_request.start_time == datetime(
        2016, 11, 17, tzinfo=timezone.utc
    )
    assert request.market_request.end_time == datetime(
        2026, 11, 17, tzinfo=timezone.utc
    )
    assert request.market_request.start_time.tzinfo is timezone.utc
    assert request.market_request.end_time.tzinfo is timezone.utc


def test_historical_request_is_immutable(
    historical_market_request: MarketDataRequest,
) -> None:
    """Prevent modification of validated execution configuration."""

    request = HistoricalIngestionRequest(
        market_request=historical_market_request,
    )

    with pytest.raises(FrozenInstanceError):
        request.window_days = 3


def test_historical_request_replace_revalidates_configuration(
    historical_market_request: MarketDataRequest,
) -> None:
    """Ensure dataclass replacement cannot bypass validation."""

    request = HistoricalIngestionRequest(
        market_request=historical_market_request,
    )

    with pytest.raises(ValueError):
        replace(request, window_days=8)


@pytest.fixture
def window_market_request(
    historical_market_request: MarketDataRequest,
) -> MarketDataRequest:
    """Create a valid seven-day historical window request."""

    return replace(
        historical_market_request,
        end_time=(historical_market_request.start_time + timedelta(days=7)),
    )


def test_historical_window_plan_accepts_valid_request(
    window_market_request: MarketDataRequest,
) -> None:
    """Accept a valid bounded historical window."""

    window = HistoricalWindowPlan(
        window_number=1,
        market_request=window_market_request,
    )

    assert window.window_number == 1
    assert window.market_request is window_market_request
    assert window.duration == timedelta(days=7)


@pytest.mark.parametrize("days", [1, 3, 5, 7])
def test_historical_window_plan_accepts_valid_durations(
    window_market_request: MarketDataRequest,
    days: int,
) -> None:
    """Accept historical windows within the hard duration limit."""

    request = replace(
        window_market_request,
        end_time=window_market_request.start_time + timedelta(days=days),
    )

    window = HistoricalWindowPlan(
        window_number=1,
        market_request=request,
    )

    assert window.duration == timedelta(days=days)


@pytest.mark.parametrize(
    ("timeframe", "duration"),
    [
        (Timeframe.M1, timedelta(minutes=1)),
        (Timeframe.M5, timedelta(minutes=5)),
        (Timeframe.M15, timedelta(minutes=15)),
        (Timeframe.H1, timedelta(hours=1)),
        (Timeframe.H4, timedelta(hours=4)),
        (Timeframe.D1, timedelta(days=1)),
    ],
)
def test_historical_window_plan_accepts_single_candle_interval(
    window_market_request: MarketDataRequest,
    timeframe: Timeframe,
    duration: timedelta,
) -> None:
    """Allow final windows containing only one timeframe interval."""

    request = replace(
        window_market_request,
        timeframe=timeframe,
        end_time=window_market_request.start_time + duration,
    )

    window = HistoricalWindowPlan(
        window_number=522,
        market_request=request,
    )

    assert window.duration == duration


@pytest.mark.parametrize("number", [1, 522, 2_147_483_647])
def test_historical_window_plan_accepts_valid_numbers(
    window_market_request: MarketDataRequest,
    number: int,
) -> None:
    """Accept positive window numbers within INTEGER capacity."""

    window = HistoricalWindowPlan(
        window_number=number,
        market_request=window_market_request,
    )

    assert window.window_number == number


@pytest.mark.parametrize("number", [0, -1, -100, 2_147_483_648])
def test_historical_window_plan_rejects_out_of_range_numbers(
    window_market_request: MarketDataRequest,
    number: int,
) -> None:
    """Reject nonpositive and oversized window numbers."""

    with pytest.raises(ValueError, match="positive INTEGER range"):
        HistoricalWindowPlan(
            window_number=number,
            market_request=window_market_request,
        )


@pytest.mark.parametrize("number", [True, False, 1.5, "1", None])
def test_historical_window_plan_rejects_non_integer_numbers(
    window_market_request: MarketDataRequest,
    number: object,
) -> None:
    """Reject Boolean and non-integer window identities."""

    with pytest.raises(TypeError, match="Window number must be an integer"):
        HistoricalWindowPlan(
            window_number=number,
            market_request=window_market_request,
        )


@pytest.mark.parametrize("value", [None, {}, "XAU/USD", 123])
def test_historical_window_plan_rejects_invalid_market_request(
    value: object,
) -> None:
    """Require a validated MarketDataRequest instance."""

    with pytest.raises(TypeError, match="MarketDataRequest"):
        HistoricalWindowPlan(
            window_number=1,
            market_request=value,
        )


@pytest.mark.parametrize(
    "duration",
    [
        timedelta(days=7, minutes=1),
        timedelta(days=8),
        timedelta(days=30),
        timedelta(days=3652),
    ],
)
def test_historical_window_plan_rejects_oversized_duration(
    window_market_request: MarketDataRequest,
    duration: timedelta,
) -> None:
    """Reject windows exceeding the seven-day hard limit."""

    request = replace(
        window_market_request,
        end_time=window_market_request.start_time + duration,
    )

    with pytest.raises(ValueError, match="cannot exceed seven days"):
        HistoricalWindowPlan(
            window_number=1,
            market_request=request,
        )


@pytest.mark.parametrize("timeframe", list(Timeframe))
def test_historical_window_plan_accepts_aligned_boundaries(
    window_market_request: MarketDataRequest,
    timeframe: Timeframe,
) -> None:
    """Accept aligned window boundaries for every supported timeframe."""

    request = replace(
        window_market_request,
        timeframe=timeframe,
    )

    window = HistoricalWindowPlan(
        window_number=1,
        market_request=request,
    )

    assert window.market_request.timeframe is timeframe


@pytest.mark.parametrize(
    ("timeframe", "offset"),
    [
        (Timeframe.M1, timedelta(seconds=1)),
        (Timeframe.M5, timedelta(minutes=1)),
        (Timeframe.M15, timedelta(minutes=5)),
        (Timeframe.H1, timedelta(minutes=30)),
        (Timeframe.H4, timedelta(hours=1)),
        (Timeframe.D1, timedelta(hours=12)),
    ],
)
@pytest.mark.parametrize("boundary", ["start_time", "end_time"])
def test_historical_window_plan_rejects_misaligned_boundaries(
    window_market_request: MarketDataRequest,
    timeframe: Timeframe,
    offset: timedelta,
    boundary: str,
) -> None:
    """Reject misaligned start and end boundaries for every timeframe."""

    # Use a shorter window so alignment tests do not violate duration limits.
    base_request = replace(
        window_market_request,
        timeframe=timeframe,
        end_time=window_market_request.start_time + timedelta(days=2),
    )

    request = replace(
        base_request,
        **{
            boundary: getattr(base_request, boundary) + offset,
        },
    )

    with pytest.raises(CandleTimestampAlignmentError):
        HistoricalWindowPlan(
            window_number=1,
            market_request=request,
        )


def test_historical_window_plan_preserves_utc_boundaries() -> None:
    """Validate aligned historical windows after timezone conversion."""

    local_timezone = timezone(timedelta(hours=8))

    request = MarketDataRequest(
        instrument="XAU/USD",
        feed_code="default",
        timeframe=Timeframe.D1,
        quote_type=QuoteType.BID,
        start_time=datetime(2026, 11, 17, 8, tzinfo=local_timezone),
        end_time=datetime(2026, 11, 24, 8, tzinfo=local_timezone),
    )

    window = HistoricalWindowPlan(
        window_number=1,
        market_request=request,
    )

    assert window.market_request.start_time == datetime(
        2026, 11, 17, tzinfo=timezone.utc
    )
    assert window.market_request.end_time == datetime(2026, 11, 24, tzinfo=timezone.utc)
    assert window.market_request.start_time.tzinfo is timezone.utc
    assert window.market_request.end_time.tzinfo is timezone.utc
    assert window.duration == timedelta(days=7)


def test_historical_window_plan_is_immutable(
    window_market_request: MarketDataRequest,
) -> None:
    """Prevent modification of a validated historical window."""

    window = HistoricalWindowPlan(
        window_number=1,
        market_request=window_market_request,
    )

    with pytest.raises(FrozenInstanceError):
        window.window_number = 2


def test_historical_window_plan_replace_revalidates_number(
    window_market_request: MarketDataRequest,
) -> None:
    """Ensure dataclass replacement cannot bypass number validation."""

    window = HistoricalWindowPlan(
        window_number=1,
        market_request=window_market_request,
    )

    with pytest.raises(ValueError):
        replace(window, window_number=0)


def test_historical_window_plan_replace_revalidates_duration(
    window_market_request: MarketDataRequest,
) -> None:
    """Ensure replacement requests must satisfy the duration limit."""

    window = HistoricalWindowPlan(
        window_number=1,
        market_request=window_market_request,
    )

    oversized_request = replace(
        window_market_request,
        end_time=(window_market_request.start_time + timedelta(days=8)),
    )

    with pytest.raises(ValueError, match="cannot exceed seven days"):
        replace(window, market_request=oversized_request)


def test_historical_progress_accepts_initial_operation() -> None:
    """Represent an operation whose windows are all pending."""

    progress = HistoricalOperationProgress(
        total_windows=522,
        pending_windows=522,
    )

    assert progress.terminal_windows == 0
    assert progress.remaining_windows == 522
    assert progress.unresolved_terminal_windows == 0
    assert progress.progress_percentage == 0.0
    assert progress.success_percentage == 0.0
    assert progress.is_finished is False
    assert progress.is_successful is False


def test_historical_progress_calculates_mixed_outcomes() -> None:
    """Calculate execution progress separately from successful completion."""

    progress = HistoricalOperationProgress(
        total_windows=522,
        pending_windows=166,
        running_windows=1,
        completed_windows=350,
        partial_windows=3,
        failed_windows=2,
    )

    assert progress.terminal_windows == 355
    assert progress.remaining_windows == 167
    assert progress.unresolved_terminal_windows == 5
    assert progress.progress_percentage == pytest.approx(355 / 522 * 100)
    assert progress.success_percentage == pytest.approx(350 / 522 * 100)
    assert progress.is_finished is False
    assert progress.is_successful is False


def test_historical_progress_accepts_retry_wait() -> None:
    """Represent a sequential operation waiting for an eligible retry."""

    progress = HistoricalOperationProgress(
        total_windows=10,
        pending_windows=4,
        retry_wait_windows=1,
        completed_windows=5,
    )

    assert progress.remaining_windows == 5
    assert progress.terminal_windows == 5
    assert progress.progress_percentage == 50.0
    assert progress.is_finished is False


def test_historical_progress_accepts_successful_completion() -> None:
    """Represent an operation with every window completed successfully."""

    progress = HistoricalOperationProgress(
        total_windows=522,
        completed_windows=522,
    )

    assert progress.terminal_windows == 522
    assert progress.remaining_windows == 0
    assert progress.unresolved_terminal_windows == 0
    assert progress.progress_percentage == 100.0
    assert progress.success_percentage == 100.0
    assert progress.is_finished is True
    assert progress.is_successful is True


def test_historical_progress_distinguishes_completion_from_success() -> None:
    """Allow finished execution containing unsuccessful terminal windows."""

    progress = HistoricalOperationProgress(
        total_windows=10,
        completed_windows=7,
        partial_windows=2,
        failed_windows=1,
    )

    assert progress.progress_percentage == 100.0
    assert progress.success_percentage == 70.0
    assert progress.remaining_windows == 0
    assert progress.unresolved_terminal_windows == 3
    assert progress.is_finished is True
    assert progress.is_successful is False


@pytest.mark.parametrize(
    "field_name",
    ["partial_windows", "failed_windows"],
)
def test_historical_progress_accepts_all_unsuccessful_windows(
    field_name: str,
) -> None:
    """Represent fully processed operations without successful windows."""

    progress = HistoricalOperationProgress(
        total_windows=10,
        **{field_name: 10},
    )

    assert progress.progress_percentage == 100.0
    assert progress.success_percentage == 0.0
    assert progress.unresolved_terminal_windows == 10
    assert progress.is_finished is True
    assert progress.is_successful is False


@pytest.mark.parametrize(
    "total_windows",
    [0, -1, 2_147_483_648],
)
def test_historical_progress_rejects_invalid_total(
    total_windows: int,
) -> None:
    """Reject invalid planned window totals."""

    with pytest.raises(ValueError, match="total_windows"):
        HistoricalOperationProgress(
            total_windows=total_windows,
        )


@pytest.mark.parametrize(
    "field_name",
    [
        "pending_windows",
        "running_windows",
        "retry_wait_windows",
        "completed_windows",
        "partial_windows",
        "failed_windows",
    ],
)
@pytest.mark.parametrize("value", [-1, 2_147_483_648])
def test_historical_progress_rejects_out_of_range_status_counts(
    field_name: str,
    value: int,
) -> None:
    """Reject negative and oversized lifecycle counts."""

    with pytest.raises(ValueError, match=field_name):
        HistoricalOperationProgress(
            total_windows=10,
            **{field_name: value},
        )


@pytest.mark.parametrize(
    "field_name",
    [
        "total_windows",
        "pending_windows",
        "running_windows",
        "retry_wait_windows",
        "completed_windows",
        "partial_windows",
        "failed_windows",
    ],
)
@pytest.mark.parametrize("value", [True, False, 1.5, "10", None])
def test_historical_progress_rejects_non_integer_counts(
    field_name: str,
    value: object,
) -> None:
    """Reject Boolean values and implicit integer conversions."""

    configuration = {
        "total_windows": 10,
        "pending_windows": 10,
    }

    configuration[field_name] = value

    with pytest.raises(TypeError, match=field_name):
        HistoricalOperationProgress(**configuration)


def test_historical_progress_accepts_maximum_integer_count() -> None:
    """Accept counts within the positive PostgreSQL INTEGER boundary."""

    progress = HistoricalOperationProgress(
        total_windows=2_147_483_647,
        completed_windows=2_147_483_647,
    )

    assert progress.is_successful is True
    assert progress.progress_percentage == 100.0


@pytest.mark.parametrize(
    "pending_windows",
    [0, 9, 11],
)
def test_historical_progress_rejects_inconsistent_status_counts(
    pending_windows: int,
) -> None:
    """Require status counts to account for every planned window."""

    with pytest.raises(
        ValueError,
        match="Window status counts must equal total windows",
    ):
        HistoricalOperationProgress(
            total_windows=10,
            pending_windows=pending_windows,
        )


@pytest.mark.parametrize(
    ("running_windows", "retry_wait_windows"),
    [
        (2, 0),
        (0, 2),
        (1, 1),
        (2, 2),
    ],
)
def test_historical_progress_rejects_multiple_active_windows(
    running_windows: int,
    retry_wait_windows: int,
) -> None:
    """Enforce the selected sequential window execution policy."""

    with pytest.raises(
        ValueError,
        match="at most one active window",
    ):
        HistoricalOperationProgress(
            total_windows=10,
            pending_windows=(10 - running_windows - retry_wait_windows),
            running_windows=running_windows,
            retry_wait_windows=retry_wait_windows,
        )


def test_historical_progress_accepts_single_running_window() -> None:
    """Allow exactly one actively executing historical window."""

    progress = HistoricalOperationProgress(
        total_windows=1,
        running_windows=1,
    )

    assert progress.remaining_windows == 1
    assert progress.progress_percentage == 0.0
    assert progress.is_finished is False


def test_historical_progress_is_immutable() -> None:
    """Prevent mutation of a validated progress snapshot."""

    progress = HistoricalOperationProgress(
        total_windows=10,
        pending_windows=10,
    )

    with pytest.raises(FrozenInstanceError):
        progress.pending_windows = 9


def test_historical_progress_replace_revalidates_counts() -> None:
    """Prevent replacement from creating inconsistent status counts."""

    progress = HistoricalOperationProgress(
        total_windows=10,
        pending_windows=10,
    )

    with pytest.raises(
        ValueError,
        match="Window status counts must equal total windows",
    ):
        replace(progress, completed_windows=1)


def test_historical_progress_replace_accepts_consistent_snapshot() -> None:
    """Allow a new independently validated progress snapshot."""

    original = HistoricalOperationProgress(
        total_windows=10,
        pending_windows=10,
    )

    updated = replace(
        original,
        pending_windows=9,
        completed_windows=1,
    )

    assert original.progress_percentage == 0.0
    assert updated.progress_percentage == 10.0
    assert updated.remaining_windows == 9
    assert updated.completed_windows == 1


def test_historical_statistics_defaults_to_zero() -> None:
    """Represent an operation without recorded processing activity."""

    statistics = HistoricalProcessingStatistics()

    assert statistics.received_count == 0
    assert statistics.inserted_count == 0
    assert statistics.duplicate_count == 0
    assert statistics.invalid_count == 0
    assert statistics.correction_count == 0
    assert statistics.processed_count == 0
    assert statistics.classified_count == 0
    assert statistics.unprocessed_count == 0


def test_historical_statistics_calculates_mixed_outcomes() -> None:
    """Calculate aggregate outcomes across multiple import attempts."""

    statistics = HistoricalProcessingStatistics(
        received_count=1000,
        inserted_count=600,
        duplicate_count=200,
        invalid_count=20,
        correction_count=50,
    )

    assert statistics.processed_count == 850
    assert statistics.classified_count == 870
    assert statistics.unprocessed_count == 130


def test_historical_statistics_accepts_successful_imports() -> None:
    """Represent entirely successful candle processing."""

    statistics = HistoricalProcessingStatistics(
        received_count=1000,
        inserted_count=1000,
    )

    assert statistics.processed_count == 1000
    assert statistics.classified_count == 1000
    assert statistics.unprocessed_count == 0


def test_historical_statistics_accepts_duplicate_reimport() -> None:
    """Count unchanged candles as committed processing outcomes."""

    statistics = HistoricalProcessingStatistics(
        received_count=1000,
        duplicate_count=1000,
    )

    assert statistics.inserted_count == 0
    assert statistics.processed_count == 1000
    assert statistics.unprocessed_count == 0


def test_historical_statistics_accepts_corrected_candles() -> None:
    """Count accepted corrections as committed processing outcomes."""

    statistics = HistoricalProcessingStatistics(
        received_count=100,
        correction_count=100,
    )

    assert statistics.processed_count == 100
    assert statistics.classified_count == 100
    assert statistics.unprocessed_count == 0


def test_historical_statistics_accepts_failed_normalization() -> None:
    """Represent fail-fast normalization without committed processing."""

    statistics = HistoricalProcessingStatistics(
        received_count=1000,
        invalid_count=1,
    )

    assert statistics.processed_count == 0
    assert statistics.classified_count == 1
    assert statistics.unprocessed_count == 999


def test_historical_statistics_accepts_retry_processing_activity() -> None:
    """Preserve received counts across failed and successful attempts."""

    statistics = HistoricalProcessingStatistics(
        received_count=2000,
        inserted_count=1000,
        invalid_count=1,
    )

    assert statistics.processed_count == 1000
    assert statistics.classified_count == 1001
    assert statistics.unprocessed_count == 999


def test_historical_statistics_accepts_unclassified_records() -> None:
    """Allow received records without confirmed processing outcomes."""

    statistics = HistoricalProcessingStatistics(
        received_count=1000,
    )

    assert statistics.processed_count == 0
    assert statistics.classified_count == 0
    assert statistics.unprocessed_count == 1000


@pytest.mark.parametrize(
    "field_name",
    [
        "received_count",
        "inserted_count",
        "duplicate_count",
        "invalid_count",
        "correction_count",
    ],
)
@pytest.mark.parametrize(
    "value",
    [-1, 9_223_372_036_854_775_808],
)
def test_historical_statistics_rejects_out_of_range_counters(
    field_name: str,
    value: int,
) -> None:
    """Reject negative counters and values exceeding BIGINT capacity."""

    with pytest.raises(ValueError, match=field_name):
        HistoricalProcessingStatistics(
            **{field_name: value},
        )


@pytest.mark.parametrize(
    "field_name",
    [
        "received_count",
        "inserted_count",
        "duplicate_count",
        "invalid_count",
        "correction_count",
    ],
)
@pytest.mark.parametrize(
    "value",
    [True, False, 1.5, "100", None, {}],
)
def test_historical_statistics_rejects_non_integer_counters(
    field_name: str,
    value: object,
) -> None:
    """Reject Boolean values and implicit counter conversions."""

    with pytest.raises(TypeError, match=field_name):
        HistoricalProcessingStatistics(
            **{field_name: value},
        )


@pytest.mark.parametrize(
    "count",
    [
        2_147_483_647,
        2_147_483_648,
        9_223_372_036_854_775_807,
    ],
)
def test_historical_statistics_accepts_bigint_aggregate_counts(
    count: int,
) -> None:
    """Support aggregate counts beyond individual INTEGER capacity."""

    statistics = HistoricalProcessingStatistics(
        received_count=count,
        inserted_count=count,
    )

    assert statistics.processed_count == count
    assert statistics.classified_count == count
    assert statistics.unprocessed_count == 0


@pytest.mark.parametrize(
    "field_name",
    [
        "inserted_count",
        "duplicate_count",
        "invalid_count",
        "correction_count",
    ],
)
def test_historical_statistics_rejects_classified_without_received(
    field_name: str,
) -> None:
    """Reject classified outcomes without corresponding received records."""

    with pytest.raises(
        ValueError,
        match="Classified candle count exceeds received count",
    ):
        HistoricalProcessingStatistics(
            received_count=0,
            **{field_name: 1},
        )


def test_historical_statistics_rejects_excess_processed_count() -> None:
    """Prevent aggregate processed outcomes exceeding received records."""

    with pytest.raises(
        ValueError,
        match="Classified candle count exceeds received count",
    ):
        HistoricalProcessingStatistics(
            received_count=100,
            inserted_count=80,
            duplicate_count=30,
        )


def test_historical_statistics_rejects_excess_classified_count() -> None:
    """Include invalid records in aggregate consistency validation."""

    with pytest.raises(
        ValueError,
        match="Classified candle count exceeds received count",
    ):
        HistoricalProcessingStatistics(
            received_count=100,
            inserted_count=90,
            invalid_count=11,
        )


def test_historical_statistics_rejects_combined_bigint_overflow() -> None:
    """Reject inconsistent totals despite individually valid counters."""

    maximum = 9_223_372_036_854_775_807

    with pytest.raises(
        ValueError,
        match="Classified candle count exceeds received count",
    ):
        HistoricalProcessingStatistics(
            received_count=maximum,
            inserted_count=maximum,
            duplicate_count=1,
        )


def test_historical_statistics_is_immutable() -> None:
    """Prevent mutation of validated aggregate processing statistics."""

    statistics = HistoricalProcessingStatistics(
        received_count=100,
        inserted_count=100,
    )

    with pytest.raises(FrozenInstanceError):
        statistics.inserted_count = 50


def test_historical_statistics_replace_revalidates_counters() -> None:
    """Prevent replacement from introducing inconsistent statistics."""

    statistics = HistoricalProcessingStatistics(
        received_count=100,
        inserted_count=100,
    )

    with pytest.raises(
        ValueError,
        match="Classified candle count exceeds received count",
    ):
        replace(statistics, duplicate_count=1)


def test_historical_statistics_replace_accepts_valid_snapshot() -> None:
    """Allow creation of a new independently validated snapshot."""

    original = HistoricalProcessingStatistics(
        received_count=100,
        inserted_count=100,
    )

    updated = replace(
        original,
        received_count=200,
        duplicate_count=100,
    )

    assert original.processed_count == 100
    assert original.duplicate_count == 0

    assert updated.received_count == 200
    assert updated.processed_count == 200
    assert updated.unprocessed_count == 0


def test_historical_operation_result_accepts_completed_operation() -> None:
    """Represent successful completion of every historical window."""

    result = HistoricalOperationResult(
        operation_id=1,
        series_id=1,
        status=HistoricalOperationStatus.COMPLETED,
        progress=HistoricalOperationProgress(
            total_windows=10,
            completed_windows=10,
        ),
        statistics=HistoricalProcessingStatistics(
            received_count=69000,
            inserted_count=69000,
        ),
    )

    assert result.is_terminal is True
    assert result.is_successful is True
    assert result.can_resume is False
    assert result.error_message is None


def test_historical_operation_result_accepts_partial_operation() -> None:
    """Represent resolved execution with unsuccessful windows."""

    result = HistoricalOperationResult(
        operation_id=1,
        series_id=1,
        status=HistoricalOperationStatus.PARTIAL,
        progress=HistoricalOperationProgress(
            total_windows=10,
            completed_windows=8,
            partial_windows=1,
            failed_windows=1,
        ),
        statistics=HistoricalProcessingStatistics(
            received_count=55200,
            inserted_count=55200,
        ),
        error_message="Some windows did not complete",
    )

    assert result.is_terminal is True
    assert result.is_successful is False
    assert result.can_resume is False
    assert result.progress.is_finished is True


def test_historical_operation_result_accepts_all_partial_windows() -> None:
    """Allow terminal partial outcomes without completed windows."""

    result = HistoricalOperationResult(
        operation_id=1,
        series_id=1,
        status=HistoricalOperationStatus.PARTIAL,
        progress=HistoricalOperationProgress(
            total_windows=10,
            partial_windows=10,
        ),
        statistics=HistoricalProcessingStatistics(),
        error_message="Historical coverage is unconfirmed",
    )

    assert result.is_terminal is True
    assert result.is_successful is False


def test_historical_operation_result_accepts_fatal_failure() -> None:
    """Allow fatal failure while retaining earlier committed progress."""

    result = HistoricalOperationResult(
        operation_id=1,
        series_id=1,
        status=HistoricalOperationStatus.FAILED,
        progress=HistoricalOperationProgress(
            total_windows=10,
            completed_windows=4,
            failed_windows=1,
            pending_windows=5,
        ),
        statistics=HistoricalProcessingStatistics(
            received_count=34500,
            inserted_count=27600,
        ),
        error_message="Historical correction requires authorization",
    )

    assert result.is_terminal is True
    assert result.is_successful is False
    assert result.can_resume is False
    assert result.progress.is_finished is False
    assert result.statistics.processed_count == 27600


def test_historical_operation_result_accepts_all_failed_windows() -> None:
    """Represent an operation with no successful window outcomes."""

    result = HistoricalOperationResult(
        operation_id=1,
        series_id=1,
        status=HistoricalOperationStatus.FAILED,
        progress=HistoricalOperationProgress(
            total_windows=10,
            failed_windows=10,
        ),
        statistics=HistoricalProcessingStatistics(),
        error_message="All windows failed",
    )

    assert result.is_terminal is True
    assert result.progress.is_finished is True


def test_historical_operation_result_accepts_paused_operation() -> None:
    """Represent an execution session that may safely resume."""

    result = HistoricalOperationResult(
        operation_id=1,
        series_id=1,
        status=HistoricalOperationStatus.PAUSED,
        progress=HistoricalOperationProgress(
            total_windows=10,
            completed_windows=4,
            failed_windows=1,
            pending_windows=5,
        ),
        statistics=HistoricalProcessingStatistics(
            received_count=27600,
            inserted_count=27600,
        ),
        error_message="Maximum attempts reached",
    )

    assert result.is_terminal is False
    assert result.is_successful is False
    assert result.can_resume is True


def test_historical_operation_result_accepts_paused_retry_wait() -> None:
    """Preserve a scheduled retry when execution pauses safely."""

    result = HistoricalOperationResult(
        operation_id=1,
        series_id=1,
        status=HistoricalOperationStatus.PAUSED,
        progress=HistoricalOperationProgress(
            total_windows=10,
            completed_windows=4,
            retry_wait_windows=1,
            pending_windows=5,
        ),
        statistics=HistoricalProcessingStatistics(
            received_count=27600,
            inserted_count=27600,
        ),
        error_message="Execution paused before retry",
    )

    assert result.can_resume is True
    assert result.progress.retry_wait_windows == 1


def test_completed_operation_accepts_previous_failed_attempts() -> None:
    """Allow successful windows after earlier unsuccessful attempts."""

    result = HistoricalOperationResult(
        operation_id=1,
        series_id=1,
        status=HistoricalOperationStatus.COMPLETED,
        progress=HistoricalOperationProgress(
            total_windows=1,
            completed_windows=1,
        ),
        statistics=HistoricalProcessingStatistics(
            received_count=2000,
            inserted_count=1000,
        ),
    )

    assert result.is_successful is True
    assert result.statistics.unprocessed_count == 1000


@pytest.fixture
def completed_historical_result() -> HistoricalOperationResult:
    """Create a valid completed historical operation result."""

    return HistoricalOperationResult(
        operation_id=101,
        series_id=1,
        status=HistoricalOperationStatus.COMPLETED,
        progress=HistoricalOperationProgress(
            total_windows=10,
            completed_windows=10,
        ),
        statistics=HistoricalProcessingStatistics(
            received_count=1000,
            inserted_count=1000,
        ),
    )


@pytest.mark.parametrize(
    "field_name",
    ["operation_id", "series_id"],
)
@pytest.mark.parametrize(
    "value",
    [0, -1, 9_223_372_036_854_775_808],
)
def test_historical_result_rejects_invalid_identifiers(
    completed_historical_result: HistoricalOperationResult,
    field_name: str,
    value: int,
) -> None:
    """Reject nonpositive and oversized persisted identifiers."""

    with pytest.raises(ValueError, match=field_name):
        replace(
            completed_historical_result,
            **{field_name: value},
        )


@pytest.mark.parametrize(
    "field_name",
    ["operation_id", "series_id"],
)
@pytest.mark.parametrize(
    "value",
    [True, False, 1.5, "1", None],
)
def test_historical_result_rejects_non_integer_identifiers(
    completed_historical_result: HistoricalOperationResult,
    field_name: str,
    value: object,
) -> None:
    """Reject Boolean and non-integer persisted identifiers."""

    with pytest.raises(TypeError, match=field_name):
        replace(
            completed_historical_result,
            **{field_name: value},
        )


@pytest.mark.parametrize(
    "identifier",
    [1, 9_223_372_036_854_775_807],
)
def test_historical_result_accepts_bigint_boundaries(
    completed_historical_result: HistoricalOperationResult,
    identifier: int,
) -> None:
    """Accept identifiers within positive BIGINT capacity."""

    result = replace(
        completed_historical_result,
        operation_id=identifier,
        series_id=identifier,
    )

    assert result.operation_id == identifier
    assert result.series_id == identifier


@pytest.mark.parametrize("value", [None, {}, [], "progress"])
def test_historical_result_rejects_invalid_progress(
    completed_historical_result: HistoricalOperationResult,
    value: object,
) -> None:
    """Require a validated historical progress contract."""

    with pytest.raises(TypeError, match="HistoricalOperationProgress"):
        replace(
            completed_historical_result,
            progress=value,
        )


@pytest.mark.parametrize("value", [None, {}, [], "statistics"])
def test_historical_result_rejects_invalid_statistics(
    completed_historical_result: HistoricalOperationResult,
    value: object,
) -> None:
    """Require a validated historical processing statistics contract."""

    with pytest.raises(TypeError, match="HistoricalProcessingStatistics"):
        replace(
            completed_historical_result,
            statistics=value,
        )


@pytest.mark.parametrize(
    "status",
    [
        HistoricalOperationStatus.PENDING,
        HistoricalOperationStatus.RUNNING,
    ],
)
def test_historical_result_rejects_active_operation_status(
    completed_historical_result: HistoricalOperationResult,
    status: HistoricalOperationStatus,
) -> None:
    """Reject outcomes that do not represent stopped execution."""

    with pytest.raises(ValueError, match="stopped execution"):
        replace(
            completed_historical_result,
            status=status,
        )


@pytest.mark.parametrize(
    "status",
    ["", "unknown", "COMPLETED", "retry_wait", None],
)
def test_historical_result_rejects_unknown_status(
    completed_historical_result: HistoricalOperationResult,
    status: object,
) -> None:
    """Reject unsupported historical operation statuses."""

    with pytest.raises(ValueError):
        replace(
            completed_historical_result,
            status=status,
        )


def test_historical_result_normalizes_status_string(
    completed_historical_result: HistoricalOperationResult,
) -> None:
    """Normalize a supported persisted lifecycle value."""

    result = replace(
        completed_historical_result,
        status="completed",
    )

    assert result.status is HistoricalOperationStatus.COMPLETED
    assert result == completed_historical_result


@pytest.mark.parametrize(
    "status",
    [
        HistoricalOperationStatus.COMPLETED,
        HistoricalOperationStatus.PARTIAL,
        HistoricalOperationStatus.FAILED,
        HistoricalOperationStatus.PAUSED,
    ],
)
def test_historical_result_rejects_running_windows(
    completed_historical_result: HistoricalOperationResult,
    status: HistoricalOperationStatus,
) -> None:
    """Prevent stopped execution from retaining a running window."""

    with pytest.raises(ValueError, match="cannot contain running windows"):
        replace(
            completed_historical_result,
            status=status,
            progress=HistoricalOperationProgress(
                total_windows=10,
                completed_windows=9,
                running_windows=1,
            ),
            error_message="Execution stopped",
        )


@pytest.mark.parametrize(
    "status",
    [
        HistoricalOperationStatus.COMPLETED,
        HistoricalOperationStatus.PARTIAL,
        HistoricalOperationStatus.FAILED,
    ],
)
def test_terminal_historical_result_rejects_retry_wait(
    completed_historical_result: HistoricalOperationResult,
    status: HistoricalOperationStatus,
) -> None:
    """Prevent terminal operations from retaining scheduled retries."""

    with pytest.raises(ValueError, match="cannot contain retry-wait"):
        replace(
            completed_historical_result,
            status=status,
            progress=HistoricalOperationProgress(
                total_windows=10,
                completed_windows=9,
                retry_wait_windows=1,
            ),
        )


def test_completed_result_requires_successful_windows(
    completed_historical_result: HistoricalOperationResult,
) -> None:
    """Reject completed operations with unsuccessful windows."""

    with pytest.raises(
        ValueError,
        match="requires all windows to complete",
    ):
        replace(
            completed_historical_result,
            progress=HistoricalOperationProgress(
                total_windows=10,
                completed_windows=9,
                failed_windows=1,
            ),
        )


def test_partial_result_requires_terminal_windows(
    completed_historical_result: HistoricalOperationResult,
) -> None:
    """Reject partial outcomes while pending windows remain."""

    with pytest.raises(
        ValueError,
        match="requires all windows to be terminal",
    ):
        replace(
            completed_historical_result,
            status=HistoricalOperationStatus.PARTIAL,
            progress=HistoricalOperationProgress(
                total_windows=10,
                completed_windows=9,
                pending_windows=1,
            ),
            error_message="Partial execution",
        )


@pytest.mark.parametrize(
    "status",
    [
        HistoricalOperationStatus.PARTIAL,
        HistoricalOperationStatus.FAILED,
        HistoricalOperationStatus.PAUSED,
    ],
)
def test_unsuccessful_result_rejects_all_completed_windows(
    completed_historical_result: HistoricalOperationResult,
    status: HistoricalOperationStatus,
) -> None:
    """Reject unsuccessful statuses when every window succeeded."""

    with pytest.raises(ValueError):
        replace(
            completed_historical_result,
            status=status,
            error_message="Unexpected outcome",
        )


def test_partial_result_rejects_no_completed_windows_with_failures(
    completed_historical_result: HistoricalOperationResult,
) -> None:
    """Classify resolved failures without successful windows as failed."""

    with pytest.raises(
        ValueError,
        match="must be classified as failed",
    ):
        replace(
            completed_historical_result,
            status=HistoricalOperationStatus.PARTIAL,
            progress=HistoricalOperationProgress(
                total_windows=10,
                partial_windows=9,
                failed_windows=1,
            ),
            error_message="Partial execution",
        )


@pytest.mark.parametrize(
    "progress",
    [
        HistoricalOperationProgress(
            total_windows=10,
            completed_windows=9,
            failed_windows=1,
        ),
        HistoricalOperationProgress(
            total_windows=10,
            partial_windows=10,
        ),
    ],
)
def test_failed_result_rejects_resolved_partial_outcomes(
    completed_historical_result: HistoricalOperationResult,
    progress: HistoricalOperationProgress,
) -> None:
    """Require partial status when resolved outcomes satisfy its rules."""

    with pytest.raises(
        ValueError,
        match="must be classified as partial",
    ):
        replace(
            completed_historical_result,
            status=HistoricalOperationStatus.FAILED,
            progress=progress,
            error_message="Failed operation",
        )


def test_paused_result_requires_remaining_windows(
    completed_historical_result: HistoricalOperationResult,
) -> None:
    """Prevent resumption when all planned windows are terminal."""

    with pytest.raises(
        ValueError,
        match="requires remaining windows",
    ):
        replace(
            completed_historical_result,
            status=HistoricalOperationStatus.PAUSED,
            progress=HistoricalOperationProgress(
                total_windows=10,
                completed_windows=9,
                failed_windows=1,
            ),
            error_message="Execution paused",
        )


def test_completed_result_rejects_error_message(
    completed_historical_result: HistoricalOperationResult,
) -> None:
    """Prevent successful operation results from containing errors."""

    with pytest.raises(
        ValueError,
        match="cannot contain an error message",
    ):
        replace(
            completed_historical_result,
            error_message="Unexpected error",
        )


@pytest.mark.parametrize(
    "status",
    [
        HistoricalOperationStatus.PARTIAL,
        HistoricalOperationStatus.FAILED,
        HistoricalOperationStatus.PAUSED,
    ],
)
def test_non_completed_result_requires_diagnostic(
    completed_historical_result: HistoricalOperationResult,
    status: HistoricalOperationStatus,
) -> None:
    """Require diagnostic information for non-completed outcomes."""

    with pytest.raises(ValueError, match="requires an error message"):
        replace(
            completed_historical_result,
            status=status,
        )


@pytest.mark.parametrize("message", ["", " ", "\n\t"])
def test_historical_result_rejects_blank_diagnostic(
    completed_historical_result: HistoricalOperationResult,
    message: str,
) -> None:
    """Reject diagnostics without meaningful content."""

    with pytest.raises(ValueError, match="must not be empty"):
        replace(
            completed_historical_result,
            error_message=message,
        )


@pytest.mark.parametrize("message", [True, 123, {}, []])
def test_historical_result_rejects_invalid_diagnostic_type(
    completed_historical_result: HistoricalOperationResult,
    message: object,
) -> None:
    """Require diagnostics to be strings or None."""

    with pytest.raises(TypeError, match="Error message must be"):
        replace(
            completed_historical_result,
            error_message=message,
        )


def test_historical_result_normalizes_diagnostic() -> None:
    """Remove surrounding whitespace from diagnostic information."""

    result = HistoricalOperationResult(
        operation_id=1,
        series_id=1,
        status=HistoricalOperationStatus.PAUSED,
        progress=HistoricalOperationProgress(
            total_windows=10,
            pending_windows=10,
        ),
        statistics=HistoricalProcessingStatistics(),
        error_message="  Execution paused safely  ",
    )

    assert result.error_message == "Execution paused safely"


def test_historical_result_requires_processed_candles_for_completed_windows(
    completed_historical_result: HistoricalOperationResult,
) -> None:
    """Require at least one processed candle per completed window."""

    with pytest.raises(
        ValueError,
        match="cannot be less than completed windows",
    ):
        replace(
            completed_historical_result,
            statistics=HistoricalProcessingStatistics(
                received_count=9,
                inserted_count=9,
            ),
        )


def test_historical_result_accepts_minimum_processed_count(
    completed_historical_result: HistoricalOperationResult,
) -> None:
    """Accept one committed candle outcome per completed window."""

    result = replace(
        completed_historical_result,
        statistics=HistoricalProcessingStatistics(
            received_count=10,
            duplicate_count=10,
        ),
    )

    assert result.is_successful is True
    assert result.statistics.processed_count == 10


def test_historical_result_is_immutable(
    completed_historical_result: HistoricalOperationResult,
) -> None:
    """Prevent mutation of a validated operation result."""

    with pytest.raises(FrozenInstanceError):
        completed_historical_result.status = HistoricalOperationStatus.FAILED


def test_historical_result_replace_preserves_original(
    completed_historical_result: HistoricalOperationResult,
) -> None:
    """Create a new validated result without mutating the original."""

    updated = replace(
        completed_historical_result,
        operation_id=102,
    )

    assert completed_historical_result.operation_id == 101
    assert updated.operation_id == 102
    assert updated.progress == completed_historical_result.progress
    assert updated.statistics == completed_historical_result.statistics


def test_historical_contracts_compose_execution_request(
    historical_market_request: MarketDataRequest,
) -> None:
    """Verify compatibility between planning and ingestion contracts."""

    # Define the complete historical operation.
    operation = HistoricalIngestionRequest(
        market_request=historical_market_request,
    )

    # Represent the first bounded historical window.
    window = HistoricalWindowPlan(
        window_number=1,
        market_request=replace(
            operation.market_request,
            end_time=(
                operation.market_request.start_time
                + timedelta(days=operation.window_days)
            ),
        ),
    )

    # Represent ownership acquired by a future executor.
    context = IngestionExecutionContext(
        window_id=101,
        execution_token=uuid4(),
    )

    # Compose the individual ingestion request.
    request = IngestionRequest(
        market_request=window.market_request,
        accept_correction=operation.accept_correction,
        execution_context=context,
    )

    assert request.is_orchestrated is True
    assert request.market_request is window.market_request
    assert request.execution_context is context
    assert request.accept_correction is False
    assert window.duration == timedelta(days=7)

    # Preserve financial identity across the planning boundary.
    assert request.market_request.instrument == (operation.market_request.instrument)
    assert request.market_request.feed_code == (operation.market_request.feed_code)
    assert request.market_request.timeframe is (operation.market_request.timeframe)
    assert request.market_request.quote_type is (operation.market_request.quote_type)

    def test_historical_contracts_compose_partial_operation_result() -> None:
        """Represent successful retries and partial historical outcomes."""

        checkpoint = datetime(2026, 11, 16, tzinfo=timezone.utc)

        # Window 1 completes successfully.
        first_import = IngestionResult(
            import_id=1,
            series_id=1,
            status=ImportStatus.COMPLETED,
            received_count=1000,
            inserted_count=1000,
            last_committed_open_time=checkpoint,
        )

        # Window 2 initially fails before returning candles.
        failed_attempt = IngestionResult(
            import_id=2,
            series_id=1,
            status=ImportStatus.FAILED,
            error_message="Provider request timed out",
            failure_code=IngestionFailureCode.PROVIDER_TIMEOUT,
        )

        # Window 2 succeeds during a later attempt.
        successful_retry = IngestionResult(
            import_id=3,
            series_id=1,
            status=ImportStatus.COMPLETED,
            received_count=1000,
            inserted_count=1000,
            last_committed_open_time=checkpoint + timedelta(days=7),
        )

        # Window 3 returns no candles.
        partial_import = IngestionResult(
            import_id=4,
            series_id=1,
            status=ImportStatus.PARTIAL,
            error_message="Historical coverage is unconfirmed",
        )

        attempts = (
            first_import,
            failed_attempt,
            successful_retry,
            partial_import,
        )

        # Simulate the future repository's aggregate output.
        statistics = HistoricalProcessingStatistics(
            received_count=sum(attempt.received_count for attempt in attempts),
            inserted_count=sum(attempt.inserted_count for attempt in attempts),
            duplicate_count=sum(attempt.duplicate_count for attempt in attempts),
            invalid_count=sum(attempt.invalid_count for attempt in attempts),
            correction_count=sum(attempt.correction_count for attempt in attempts),
        )

        # Logical windows are counted independently of import attempts.
        progress = HistoricalOperationProgress(
            total_windows=3,
            completed_windows=2,
            partial_windows=1,
        )

        result = HistoricalOperationResult(
            operation_id=1,
            series_id=1,
            status=HistoricalOperationStatus.PARTIAL,
            progress=progress,
            statistics=statistics,
            error_message="One window has unconfirmed coverage",
        )

        assert len(attempts) == 4
        assert result.progress.total_windows == 3
        assert result.progress.progress_percentage == 100.0
        assert result.progress.success_percentage == pytest.approx(2 / 3 * 100)

        assert result.statistics.received_count == 2000
        assert result.statistics.processed_count == 2000
        assert result.statistics.unprocessed_count == 0

        assert failed_attempt.has_classified_failure is True
        assert result.progress.failed_windows == 0

        assert result.is_terminal is True
        assert result.is_successful is False
        assert result.can_resume is False


def test_historical_contracts_preserve_progress_after_fatal_failure() -> None:
    """Preserve earlier committed outcomes when later execution fails."""

    # Represent an earlier successfully committed import.
    successful_import = IngestionResult(
        import_id=1,
        series_id=1,
        status=ImportStatus.COMPLETED,
        received_count=1000,
        inserted_count=1000,
        last_committed_open_time=datetime(2026, 11, 16, tzinfo=timezone.utc),
    )

    # Represent a later rejected historical correction.
    failed_import = IngestionResult(
        import_id=2,
        series_id=1,
        status=ImportStatus.FAILED,
        received_count=1000,
        error_message="Historical correction requires authorization",
        failure_code=IngestionFailureCode.CORRECTION_REQUIRED,
    )

    # Simulate the aggregate outcomes of both durable attempts.
    statistics = HistoricalProcessingStatistics(
        received_count=(
            successful_import.received_count + failed_import.received_count
        ),
        inserted_count=successful_import.inserted_count,
    )

    # The fatal failure prevents execution of the final window.
    progress = HistoricalOperationProgress(
        total_windows=3,
        completed_windows=1,
        failed_windows=1,
        pending_windows=1,
    )

    result = HistoricalOperationResult(
        operation_id=1,
        series_id=1,
        status=HistoricalOperationStatus.FAILED,
        progress=progress,
        statistics=statistics,
        error_message=failed_import.error_message,
    )

    assert result.is_terminal is True
    assert result.can_resume is False
    assert result.progress.is_finished is False

    assert result.statistics.received_count == 2000
    assert result.statistics.inserted_count == 1000
    assert result.statistics.processed_count == 1000
    assert result.statistics.unprocessed_count == 1000

    assert failed_import.processed_count == 0


def test_historical_contracts_compose_partial_operation_result() -> None:
    """Represent successful retries and partial historical outcomes."""

    checkpoint = datetime(2026, 11, 16, tzinfo=timezone.utc)

    # Window 1 completes successfully.
    first_import = IngestionResult(
        import_id=1,
        series_id=1,
        status=ImportStatus.COMPLETED,
        received_count=1000,
        inserted_count=1000,
        last_committed_open_time=checkpoint,
    )

    # Window 2 initially fails before returning candles.
    failed_attempt = IngestionResult(
        import_id=2,
        series_id=1,
        status=ImportStatus.FAILED,
        error_message="Provider request timed out",
        failure_code=IngestionFailureCode.PROVIDER_TIMEOUT,
    )

    # Window 2 succeeds during a later attempt.
    successful_retry = IngestionResult(
        import_id=3,
        series_id=1,
        status=ImportStatus.COMPLETED,
        received_count=1000,
        inserted_count=1000,
        last_committed_open_time=checkpoint + timedelta(days=7),
    )

    # Window 3 returns no candles.
    partial_import = IngestionResult(
        import_id=4,
        series_id=1,
        status=ImportStatus.PARTIAL,
        error_message="Historical coverage is unconfirmed",
    )

    attempts = (
        first_import,
        failed_attempt,
        successful_retry,
        partial_import,
    )

    # Simulate the future repository's aggregate output.
    statistics = HistoricalProcessingStatistics(
        received_count=sum(attempt.received_count for attempt in attempts),
        inserted_count=sum(attempt.inserted_count for attempt in attempts),
        duplicate_count=sum(attempt.duplicate_count for attempt in attempts),
        invalid_count=sum(attempt.invalid_count for attempt in attempts),
        correction_count=sum(attempt.correction_count for attempt in attempts),
    )

    # Count logical windows independently of import attempts.
    progress = HistoricalOperationProgress(
        total_windows=3,
        completed_windows=2,
        partial_windows=1,
    )

    result = HistoricalOperationResult(
        operation_id=1,
        series_id=1,
        status=HistoricalOperationStatus.PARTIAL,
        progress=progress,
        statistics=statistics,
        error_message="One window has unconfirmed coverage",
    )

    assert len(attempts) == 4
    assert result.progress.total_windows == 3
    assert result.progress.progress_percentage == 100.0
    assert result.progress.success_percentage == pytest.approx(2 / 3 * 100)

    assert result.statistics.received_count == 2000
    assert result.statistics.processed_count == 2000
    assert result.statistics.unprocessed_count == 0

    assert failed_attempt.has_classified_failure is True
    assert result.progress.failed_windows == 0

    assert result.is_terminal is True
    assert result.is_successful is False
    assert result.can_resume is False
