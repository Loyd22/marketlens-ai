from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from app.market_data.contracts import (
    MarketDataRequest,
    QuoteType,
    Timeframe,
)
from app.market_data.ingestion_contracts import (
    ImportStatus,
    IngestionExecutionContext,
    IngestionFailureCode,
    IngestionRequest,
    IngestionResult,
)

# ============================================================
# Phase 4.6.8.1 — Ingestion request contract testing
# ============================================================


@pytest.fixture
def market_request() -> MarketDataRequest:
    """Create a valid historical XAU/USD market data request."""

    start = datetime(
        2026,
        11,
        16,
        tzinfo=timezone.utc,
    )

    return MarketDataRequest(
        instrument="XAU/USD",
        feed_code="default",
        timeframe=Timeframe.H1,
        quote_type=QuoteType.BID,
        start_time=start,
        end_time=start + timedelta(days=1),
    )


def test_ingestion_request_accepts_valid_market_request(
    market_request: MarketDataRequest,
) -> None:
    """Accept and preserve a valid market data request."""

    request = IngestionRequest(
        market_request=market_request,
    )

    assert request.market_request is market_request


def test_ingestion_request_defaults_to_no_correction(
    market_request: MarketDataRequest,
) -> None:
    """Disable historical corrections unless explicitly authorized."""

    request = IngestionRequest(
        market_request=market_request,
    )

    assert request.accept_correction is False


@pytest.mark.parametrize(
    "accept_correction",
    [True, False],
)
def test_ingestion_request_preserves_correction_permission(
    market_request: MarketDataRequest,
    accept_correction: bool,
) -> None:
    """Preserve explicitly supplied Boolean correction permission."""

    request = IngestionRequest(
        market_request=market_request,
        accept_correction=accept_correction,
    )

    assert request.accept_correction is accept_correction


@pytest.mark.parametrize(
    "invalid_request",
    [
        None,
        "XAU/USD",
        {},
        [],
        100,
        True,
        object(),
    ],
)
def test_ingestion_request_rejects_invalid_market_request(
    invalid_request: object,
) -> None:
    """Reject values that are not MarketDataRequest instances."""

    with pytest.raises((TypeError, ValueError)):
        IngestionRequest(
            market_request=invalid_request,
        )


@pytest.mark.parametrize(
    "invalid_permission",
    [
        None,
        0,
        1,
        "True",
        "False",
        "true",
        "false",
        "",
        [],
        {},
        1.0,
        object(),
    ],
)
def test_ingestion_request_rejects_invalid_correction_permission(
    market_request: MarketDataRequest,
    invalid_permission: object,
) -> None:
    """Reject correction permissions that are not actual Boolean values."""

    with pytest.raises((TypeError, ValueError)):
        IngestionRequest(
            market_request=market_request,
            accept_correction=invalid_permission,
        )


@pytest.mark.parametrize(
    "field_name",
    [
        "market_request",
        "accept_correction",
    ],
)
def test_ingestion_request_is_immutable(
    market_request: MarketDataRequest,
    field_name: str,
) -> None:
    """Prevent modification of an existing ingestion request."""

    request = IngestionRequest(
        market_request=market_request,
    )

    replacement_values = {
        "market_request": replace(
            market_request,
            timeframe=Timeframe.M15,
        ),
        "accept_correction": True,
    }

    with pytest.raises(FrozenInstanceError):
        setattr(
            request,
            field_name,
            replacement_values[field_name],
        )


def test_ingestion_request_supports_safe_replacement(
    market_request: MarketDataRequest,
) -> None:
    """Create a modified request without changing the original."""

    original = IngestionRequest(
        market_request=market_request,
    )

    updated = replace(
        original,
        accept_correction=True,
    )

    assert updated is not original

    assert original.accept_correction is False
    assert updated.accept_correction is True

    assert updated.market_request is original.market_request


def test_ingestion_request_replacement_revalidates_permission(
    market_request: MarketDataRequest,
) -> None:
    """Apply contract validation when constructing a replacement."""

    original = IngestionRequest(
        market_request=market_request,
    )

    with pytest.raises((TypeError, ValueError)):
        replace(
            original,
            accept_correction="False",
        )

    assert original.accept_correction is False


def test_ingestion_request_preserves_market_request_fields(
    market_request: MarketDataRequest,
) -> None:
    """Preserve the complete underlying market data request."""

    request = IngestionRequest(
        market_request=market_request,
        accept_correction=True,
    )

    assert request.market_request.instrument == "XAU/USD"
    assert request.market_request.feed_code == "default"

    assert request.market_request.timeframe == Timeframe.H1
    assert request.market_request.quote_type == QuoteType.BID

    assert request.market_request.start_time == market_request.start_time

    assert request.market_request.end_time == market_request.end_time


# ============================================================
# Phase 4.6.8.2 — Ingestion result contract testing
# ============================================================


@pytest.fixture
def completed_result() -> IngestionResult:
    """Create a valid completed ingestion result."""

    checkpoint = datetime(
        2026,
        11,
        16,
        23,
        tzinfo=timezone.utc,
    )

    return IngestionResult(
        import_id=50,
        series_id=30,
        status=ImportStatus.COMPLETED,
        received_count=100,
        inserted_count=70,
        duplicate_count=20,
        correction_count=10,
        invalid_count=0,
        last_committed_open_time=checkpoint,
    )


def test_ingestion_result_accepts_completed_import(
    completed_result: IngestionResult,
) -> None:
    """Accept a fully processed successful import."""

    assert completed_result.status == ImportStatus.COMPLETED
    assert completed_result.received_count == 100
    assert completed_result.processed_count == 100
    assert completed_result.unprocessed_count == 0
    assert completed_result.is_successful is True
    assert completed_result.error_message is None


def test_ingestion_result_accepts_empty_partial_import() -> None:
    """Accept an empty import with unconfirmed historical coverage."""

    result = IngestionResult(
        import_id=50,
        series_id=30,
        status=ImportStatus.PARTIAL,
        error_message="Historical coverage unconfirmed",
    )

    assert result.received_count == 0
    assert result.processed_count == 0
    assert result.unprocessed_count == 0
    assert result.is_successful is False
    assert result.last_committed_open_time is None


def test_ingestion_result_accepts_partial_progress(
    completed_result: IngestionResult,
) -> None:
    """Represent committed partial progress consistently."""

    result = replace(
        completed_result,
        status=ImportStatus.PARTIAL,
        received_count=120,
        invalid_count=1,
        error_message="Partial historical import",
    )

    assert result.processed_count == 100
    assert result.unprocessed_count == 19
    assert result.is_successful is False


def test_ingestion_result_accepts_failed_import() -> None:
    """Accept a failed import without committed candle processing."""

    result = IngestionResult(
        import_id=50,
        series_id=30,
        status=ImportStatus.FAILED,
        received_count=100,
        invalid_count=1,
        error_message="Normalization failed",
    )

    assert result.processed_count == 0
    assert result.unprocessed_count == 99
    assert result.is_successful is False
    assert result.last_committed_open_time is None


def test_ingestion_result_normalizes_string_status(
    completed_result: IngestionResult,
) -> None:
    """Convert a valid string status into its enum representation."""

    result = replace(
        completed_result,
        status="completed",
    )

    assert result.status is ImportStatus.COMPLETED


@pytest.mark.parametrize(
    "status",
    ["pending", "running", "unknown", None, True],
)
def test_ingestion_result_rejects_invalid_status(
    completed_result: IngestionResult,
    status: object,
) -> None:
    """Reject nonterminal and unsupported import statuses."""

    with pytest.raises((TypeError, ValueError)):
        replace(completed_result, status=status)


@pytest.mark.parametrize(
    "field_name",
    ["import_id", "series_id"],
)
@pytest.mark.parametrize(
    "invalid_value",
    [
        0,
        -1,
        True,
        1.5,
        "50",
        None,
        9_223_372_036_854_775_808,
    ],
)
def test_ingestion_result_rejects_invalid_identity(
    completed_result: IngestionResult,
    field_name: str,
    invalid_value: object,
) -> None:
    """Reject invalid database identifiers."""

    with pytest.raises((TypeError, ValueError)):
        replace(
            completed_result,
            **{field_name: invalid_value},
        )


def test_ingestion_result_accepts_maximum_identity(
    completed_result: IngestionResult,
) -> None:
    """Accept identifiers at the PostgreSQL BIGINT upper boundary."""

    maximum = 9_223_372_036_854_775_807

    result = replace(
        completed_result,
        import_id=maximum,
        series_id=maximum,
    )

    assert result.import_id == maximum
    assert result.series_id == maximum


@pytest.mark.parametrize(
    "field_name",
    [
        "received_count",
        "inserted_count",
        "duplicate_count",
        "correction_count",
        "invalid_count",
    ],
)
@pytest.mark.parametrize(
    "invalid_value",
    [-1, True, 1.5, "10", None, 2_147_483_648],
)
def test_ingestion_result_rejects_invalid_counter(
    completed_result: IngestionResult,
    field_name: str,
    invalid_value: object,
) -> None:
    """Reject invalid processing counter values."""

    with pytest.raises((TypeError, ValueError)):
        replace(
            completed_result,
            **{field_name: invalid_value},
        )


def test_ingestion_result_accepts_maximum_counter(
    completed_result: IngestionResult,
) -> None:
    """Accept processing counts at the INTEGER upper boundary."""

    maximum = 2_147_483_647

    result = replace(
        completed_result,
        received_count=maximum,
        inserted_count=maximum,
        duplicate_count=0,
        correction_count=0,
    )

    assert result.processed_count == maximum
    assert result.unprocessed_count == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"received_count": 99},
        {"inserted_count": 71},
        {"duplicate_count": 21},
        {"correction_count": 11},
        {"invalid_count": 1},
    ],
)
def test_ingestion_result_rejects_excess_processing(
    completed_result: IngestionResult,
    changes: dict[str, int],
) -> None:
    """Reject processing totals that exceed received candles."""

    with pytest.raises(ValueError):
        replace(
            completed_result,
            **changes,
        )


def test_ingestion_result_rejects_incomplete_completed_import(
    completed_result: IngestionResult,
) -> None:
    """Require every received candle to be processed when completed."""

    with pytest.raises(ValueError):
        replace(
            completed_result,
            received_count=101,
        )


def test_ingestion_result_rejects_empty_completed_import() -> None:
    """Prevent empty responses from being classified as completed."""

    with pytest.raises(ValueError):
        IngestionResult(
            import_id=50,
            series_id=30,
            status=ImportStatus.COMPLETED,
        )


def test_ingestion_result_rejects_completed_import_with_invalid_candle(
    completed_result: IngestionResult,
) -> None:
    """Reject a completed import containing an invalid candle."""

    with pytest.raises(ValueError):
        replace(
            completed_result,
            inserted_count=69,
            invalid_count=1,
        )


def test_ingestion_result_rejects_failed_import_with_progress(
    completed_result: IngestionResult,
) -> None:
    """Prevent failed imports from claiming committed processing."""

    with pytest.raises(ValueError):
        replace(
            completed_result,
            status=ImportStatus.FAILED,
            error_message="Import failed",
        )


def test_ingestion_result_rejects_partial_counter_overflow(
    completed_result: IngestionResult,
) -> None:
    """Apply counter consistency rules to partial imports."""

    with pytest.raises(ValueError):
        replace(
            completed_result,
            status=ImportStatus.PARTIAL,
            invalid_count=1,
            error_message="Partial import",
        )


def test_ingestion_result_rejects_excess_invalid_count() -> None:
    """Prevent invalid candles from exceeding the received count."""

    with pytest.raises(ValueError):
        IngestionResult(
            import_id=50,
            series_id=30,
            status=ImportStatus.FAILED,
            received_count=10,
            invalid_count=11,
            error_message="Normalization failed",
        )


def test_ingestion_result_requires_checkpoint_for_progress(
    completed_result: IngestionResult,
) -> None:
    """Require a checkpoint when committed processing exists."""

    with pytest.raises(ValueError):
        replace(
            completed_result,
            last_committed_open_time=None,
        )


def test_ingestion_result_rejects_checkpoint_without_progress(
    completed_result: IngestionResult,
) -> None:
    """Prevent an unprocessed import from claiming a checkpoint."""

    with pytest.raises(ValueError):
        IngestionResult(
            import_id=50,
            series_id=30,
            status=ImportStatus.FAILED,
            last_committed_open_time=(completed_result.last_committed_open_time),
            error_message="Provider failed",
        )


@pytest.mark.parametrize(
    "invalid_checkpoint",
    [
        datetime(2026, 11, 16, 23),
        "2026-11-16T23:00:00Z",
        123,
        True,
    ],
)
def test_ingestion_result_rejects_invalid_checkpoint(
    completed_result: IngestionResult,
    invalid_checkpoint: object,
) -> None:
    """Reject naive timestamps and unsupported checkpoint types."""

    with pytest.raises((TypeError, ValueError)):
        replace(
            completed_result,
            last_committed_open_time=invalid_checkpoint,
        )


def test_ingestion_result_normalizes_checkpoint_to_utc(
    completed_result: IngestionResult,
) -> None:
    """Normalize a timezone-aware checkpoint to UTC."""

    checkpoint = completed_result.last_committed_open_time

    assert checkpoint is not None

    manila_time = checkpoint.astimezone(timezone(timedelta(hours=8)))

    result = replace(
        completed_result,
        last_committed_open_time=manila_time,
    )

    assert result.last_committed_open_time == checkpoint
    assert result.last_committed_open_time.utcoffset() == (timedelta(0))


@pytest.mark.parametrize(
    "status",
    [ImportStatus.PARTIAL, ImportStatus.FAILED],
)
@pytest.mark.parametrize(
    "error_message",
    [None, "", "   "],
)
def test_ingestion_result_requires_failure_reason(
    status: ImportStatus,
    error_message: str | None,
) -> None:
    """Require a diagnostic message for partial and failed imports."""

    with pytest.raises(ValueError):
        IngestionResult(
            import_id=50,
            series_id=30,
            status=status,
            error_message=error_message,
        )


def test_ingestion_result_rejects_completed_error_message(
    completed_result: IngestionResult,
) -> None:
    """Prevent a completed result from containing failure metadata."""

    with pytest.raises(ValueError):
        replace(
            completed_result,
            error_message="Unexpected failure",
        )


def test_ingestion_result_strips_error_message() -> None:
    """Normalize whitespace surrounding a failure reason."""

    result = IngestionResult(
        import_id=50,
        series_id=30,
        status=ImportStatus.FAILED,
        error_message="  Provider failed  ",
    )

    assert result.error_message == "Provider failed"


@pytest.mark.parametrize(
    "error_message",
    [123, True, [], {}],
)
def test_ingestion_result_rejects_nonstring_error_message(
    error_message: object,
) -> None:
    """Reject diagnostic messages with unsupported types."""

    with pytest.raises((TypeError, ValueError)):
        IngestionResult(
            import_id=50,
            series_id=30,
            status=ImportStatus.FAILED,
            error_message=error_message,
        )


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("status", ImportStatus.FAILED),
        ("received_count", 200),
        ("inserted_count", 200),
        ("error_message", "Modified error"),
    ],
)
def test_ingestion_result_is_immutable(
    completed_result: IngestionResult,
    field_name: str,
    value: object,
) -> None:
    """Prevent mutation of previously validated result metadata."""

    with pytest.raises(FrozenInstanceError):
        setattr(
            completed_result,
            field_name,
            value,
        )


def test_ingestion_result_replacement_revalidates_counters(
    completed_result: IngestionResult,
) -> None:
    """Reject invalid replacements without changing the original result."""

    with pytest.raises(ValueError):
        replace(
            completed_result,
            received_count=1,
        )

    assert completed_result.received_count == 100
    assert completed_result.processed_count == 100


@pytest.fixture
def execution_token() -> UUID:
    """Create a representative execution ownership token."""

    return uuid4()


def test_ingestion_execution_context_accepts_valid_values(
    execution_token: UUID,
) -> None:
    """Accept a valid historical window and ownership token."""

    context = IngestionExecutionContext(
        window_id=101,
        execution_token=execution_token,
    )

    assert context.window_id == 101
    assert context.execution_token == execution_token


@pytest.mark.parametrize(
    "window_id",
    [1, 101, 9_223_372_036_854_775_807],
)
def test_ingestion_execution_context_accepts_valid_window_ids(
    execution_token: UUID,
    window_id: int,
) -> None:
    """Accept positive window identifiers within BIGINT capacity."""

    context = IngestionExecutionContext(
        window_id=window_id,
        execution_token=execution_token,
    )

    assert context.window_id == window_id


@pytest.mark.parametrize(
    "window_id",
    [0, -1, -100, 9_223_372_036_854_775_808],
)
def test_ingestion_execution_context_rejects_out_of_range_window_ids(
    execution_token: UUID,
    window_id: int,
) -> None:
    """Reject nonpositive and oversized window identifiers."""

    with pytest.raises(ValueError, match="positive BIGINT range"):
        IngestionExecutionContext(
            window_id=window_id,
            execution_token=execution_token,
        )


@pytest.mark.parametrize(
    "window_id",
    [True, False, 1.5, "101", None, {}],
)
def test_ingestion_execution_context_rejects_non_integer_window_ids(
    execution_token: UUID,
    window_id: object,
) -> None:
    """Reject Boolean values and non-integer window identifiers."""

    with pytest.raises(TypeError, match="Window ID must be an integer"):
        IngestionExecutionContext(
            window_id=window_id,
            execution_token=execution_token,
        )


@pytest.mark.parametrize(
    "token",
    [
        None,
        True,
        123,
        "",
        "invalid-uuid",
        "550e8400-e29b-41d4-a716-446655440000",
        b"invalid-token",
        {},
    ],
)
def test_ingestion_execution_context_rejects_non_uuid_tokens(
    token: object,
) -> None:
    """Require an actual UUID instance for execution ownership."""

    with pytest.raises(TypeError, match="Execution token must be a UUID"):
        IngestionExecutionContext(
            window_id=101,
            execution_token=token,
        )


def test_ingestion_execution_context_rejects_nil_uuid() -> None:
    """Reject the reserved all-zero UUID ownership placeholder."""

    with pytest.raises(ValueError, match="must not be a nil UUID"):
        IngestionExecutionContext(
            window_id=101,
            execution_token=UUID(int=0),
        )


def test_ingestion_execution_context_preserves_execution_token(
    execution_token: UUID,
) -> None:
    """Preserve the supplied ownership generation without replacing it."""

    context = IngestionExecutionContext(
        window_id=101,
        execution_token=execution_token,
    )

    assert context.execution_token is execution_token


def test_ingestion_execution_context_window_id_is_immutable(
    execution_token: UUID,
) -> None:
    """Prevent mutation of a validated historical window identity."""

    context = IngestionExecutionContext(
        window_id=101,
        execution_token=execution_token,
    )

    with pytest.raises(FrozenInstanceError):
        context.window_id = 102


def test_ingestion_execution_context_token_is_immutable(
    execution_token: UUID,
) -> None:
    """Prevent mutation of the validated ownership generation."""

    context = IngestionExecutionContext(
        window_id=101,
        execution_token=execution_token,
    )

    with pytest.raises(FrozenInstanceError):
        context.execution_token = uuid4()


def test_ingestion_execution_context_replace_revalidates_window_id(
    execution_token: UUID,
) -> None:
    """Ensure replacement cannot bypass window identity validation."""

    context = IngestionExecutionContext(
        window_id=101,
        execution_token=execution_token,
    )

    with pytest.raises(ValueError, match="positive BIGINT range"):
        replace(context, window_id=0)


def test_ingestion_execution_context_replace_revalidates_token(
    execution_token: UUID,
) -> None:
    """Ensure replacement cannot introduce a nil ownership token."""

    context = IngestionExecutionContext(
        window_id=101,
        execution_token=execution_token,
    )

    with pytest.raises(ValueError, match="must not be a nil UUID"):
        replace(context, execution_token=UUID(int=0))


def test_ingestion_request_defaults_to_standalone(
    market_request: MarketDataRequest,
) -> None:
    """Preserve standalone ingestion as the default execution mode."""

    request = IngestionRequest(
        market_request=market_request,
    )

    assert request.execution_context is None
    assert request.is_orchestrated is False
    assert request.accept_correction is False


def test_ingestion_request_accepts_explicit_none_context(
    market_request: MarketDataRequest,
) -> None:
    """Allow an explicitly absent execution context."""

    request = IngestionRequest(
        market_request=market_request,
        execution_context=None,
    )

    assert request.execution_context is None
    assert request.is_orchestrated is False


def test_ingestion_request_preserves_positional_compatibility(
    market_request: MarketDataRequest,
) -> None:
    """Preserve existing positional request construction."""

    request = IngestionRequest(market_request, True)

    assert request.market_request is market_request
    assert request.accept_correction is True
    assert request.execution_context is None
    assert request.is_orchestrated is False


@pytest.mark.parametrize("accept_correction", [True, False])
def test_ingestion_request_accepts_execution_context(
    market_request: MarketDataRequest,
    execution_token: UUID,
    accept_correction: bool,
) -> None:
    """Accept validated historical execution metadata."""

    context = IngestionExecutionContext(
        window_id=101,
        execution_token=execution_token,
    )

    request = IngestionRequest(
        market_request=market_request,
        accept_correction=accept_correction,
        execution_context=context,
    )

    assert request.execution_context is context
    assert request.is_orchestrated is True
    assert request.accept_correction is accept_correction
    assert request.market_request is market_request


@pytest.mark.parametrize(
    "context",
    [
        True,
        False,
        101,
        1.5,
        "invalid-context",
        {},
        [],
        object(),
    ],
)
def test_ingestion_request_rejects_invalid_execution_context(
    market_request: MarketDataRequest,
    context: object,
) -> None:
    """Reject execution metadata that bypasses the context contract."""

    with pytest.raises(
        TypeError,
        match="Execution context must be an IngestionExecutionContext",
    ):
        IngestionRequest(
            market_request=market_request,
            execution_context=context,
        )


def test_orchestrated_ingestion_request_rejects_invalid_correction(
    market_request: MarketDataRequest,
    execution_token: UUID,
) -> None:
    """Ensure orchestration cannot bypass correction authorization."""

    context = IngestionExecutionContext(
        window_id=101,
        execution_token=execution_token,
    )

    with pytest.raises(TypeError, match="Accept correction"):
        IngestionRequest(
            market_request=market_request,
            accept_correction=1,
            execution_context=context,
        )


def test_orchestrated_ingestion_request_rejects_invalid_market_request(
    execution_token: UUID,
) -> None:
    """Ensure orchestration cannot bypass financial request validation."""

    context = IngestionExecutionContext(
        window_id=101,
        execution_token=execution_token,
    )

    with pytest.raises(TypeError, match="Market request"):
        IngestionRequest(
            market_request=None,
            execution_context=context,
        )


def test_ingestion_request_execution_context_is_immutable(
    market_request: MarketDataRequest,
    execution_token: UUID,
) -> None:
    """Prevent mutation of execution ownership metadata."""

    request = IngestionRequest(
        market_request=market_request,
        execution_context=IngestionExecutionContext(
            window_id=101,
            execution_token=execution_token,
        ),
    )

    with pytest.raises(FrozenInstanceError):
        request.execution_context = None


def test_ingestion_request_replace_adds_execution_context(
    market_request: MarketDataRequest,
    execution_token: UUID,
) -> None:
    """Allow validated replacement with historical execution metadata."""

    original = IngestionRequest(
        market_request=market_request,
    )

    context = IngestionExecutionContext(
        window_id=101,
        execution_token=execution_token,
    )

    updated = replace(
        original,
        execution_context=context,
    )

    assert original.execution_context is None
    assert original.is_orchestrated is False
    assert updated.execution_context is context
    assert updated.is_orchestrated is True


def test_ingestion_request_replace_removes_execution_context(
    market_request: MarketDataRequest,
    execution_token: UUID,
) -> None:
    """Allow creation of a separate standalone request."""

    original = IngestionRequest(
        market_request=market_request,
        execution_context=IngestionExecutionContext(
            window_id=101,
            execution_token=execution_token,
        ),
    )

    updated = replace(
        original,
        execution_context=None,
    )

    assert original.is_orchestrated is True
    assert updated.is_orchestrated is False
    assert updated.execution_context is None


def test_ingestion_request_replace_revalidates_execution_context(
    market_request: MarketDataRequest,
) -> None:
    """Ensure dataclass replacement cannot bypass context validation."""

    request = IngestionRequest(
        market_request=market_request,
    )

    with pytest.raises(TypeError, match="Execution context"):
        replace(
            request,
            execution_context="invalid-context",
        )


def test_ingestion_result_defaults_to_unclassified_failure() -> None:
    """Preserve compatibility with existing failed import results."""

    result = IngestionResult(
        import_id=1,
        series_id=1,
        status=ImportStatus.FAILED,
        error_message="Provider request failed",
    )

    assert result.failure_code is None
    assert result.has_classified_failure is False


def test_ingestion_result_accepts_explicit_none_failure_code() -> None:
    """Allow an explicitly absent failure classification."""

    result = IngestionResult(
        import_id=1,
        series_id=1,
        status=ImportStatus.FAILED,
        error_message="Provider request failed",
        failure_code=None,
    )

    assert result.failure_code is None
    assert result.has_classified_failure is False


def test_completed_ingestion_result_has_no_classified_failure() -> None:
    """Preserve existing successful result behavior."""

    result = IngestionResult(
        import_id=1,
        series_id=1,
        status=ImportStatus.COMPLETED,
        received_count=1,
        inserted_count=1,
        last_committed_open_time=datetime(2026, 11, 16, tzinfo=timezone.utc),
    )

    assert result.failure_code is None
    assert result.has_classified_failure is False
    assert result.is_successful is True


def test_partial_ingestion_result_has_no_classified_failure() -> None:
    """Preserve partial outcomes without confirmed failure metadata."""

    result = IngestionResult(
        import_id=1,
        series_id=1,
        status=ImportStatus.PARTIAL,
        error_message="Historical coverage is unconfirmed",
    )

    assert result.failure_code is None
    assert result.has_classified_failure is False


@pytest.mark.parametrize(
    "failure_code",
    list(IngestionFailureCode),
)
def test_failed_ingestion_result_accepts_failure_enum(
    failure_code: IngestionFailureCode,
) -> None:
    """Accept every supported confirmed failure classification."""

    result = IngestionResult(
        import_id=1,
        series_id=1,
        status=ImportStatus.FAILED,
        error_message="Confirmed ingestion failure",
        failure_code=failure_code,
    )

    assert result.failure_code is failure_code
    assert result.has_classified_failure is True


@pytest.mark.parametrize(
    "failure_code",
    [member.value for member in IngestionFailureCode],
)
def test_failed_ingestion_result_normalizes_failure_code_string(
    failure_code: str,
) -> None:
    """Convert supported persisted strings into failure enums."""

    result = IngestionResult(
        import_id=1,
        series_id=1,
        status=ImportStatus.FAILED,
        error_message="Confirmed ingestion failure",
        failure_code=failure_code,
    )

    assert result.failure_code is IngestionFailureCode(failure_code)
    assert result.has_classified_failure is True


@pytest.mark.parametrize(
    "failure_code",
    [
        "",
        "unknown",
        "PROVIDER_TIMEOUT",
        "commit_uncertain",
        "ownership_lost",
        "empty_response",
    ],
)
def test_ingestion_result_rejects_unknown_failure_codes(
    failure_code: str,
) -> None:
    """Reject unsupported or unconfirmed failure classifications."""

    with pytest.raises(ValueError):
        IngestionResult(
            import_id=1,
            series_id=1,
            status=ImportStatus.FAILED,
            error_message="Confirmed ingestion failure",
            failure_code=failure_code,
        )


@pytest.mark.parametrize(
    "failure_code",
    [True, False, 1, 1.5, {}, [], object()],
)
def test_ingestion_result_rejects_invalid_failure_code_types(
    failure_code: object,
) -> None:
    """Reject non-string and non-enum failure classifications."""

    with pytest.raises(TypeError, match="Failure code must be"):
        IngestionResult(
            import_id=1,
            series_id=1,
            status=ImportStatus.FAILED,
            error_message="Confirmed ingestion failure",
            failure_code=failure_code,
        )


@pytest.mark.parametrize(
    "failure_code",
    list(IngestionFailureCode),
)
def test_completed_ingestion_result_rejects_failure_code(
    failure_code: IngestionFailureCode,
) -> None:
    """Prevent successful imports from containing failure metadata."""

    with pytest.raises(
        ValueError,
        match="Only failed imports can contain a failure code",
    ):
        IngestionResult(
            import_id=1,
            series_id=1,
            status=ImportStatus.COMPLETED,
            received_count=1,
            inserted_count=1,
            last_committed_open_time=datetime(2026, 11, 16, tzinfo=timezone.utc),
            failure_code=failure_code,
        )


@pytest.mark.parametrize(
    "failure_code",
    list(IngestionFailureCode),
)
def test_partial_ingestion_result_rejects_failure_code(
    failure_code: IngestionFailureCode,
) -> None:
    """Keep partial outcomes separate from confirmed failures."""

    with pytest.raises(
        ValueError,
        match="Only failed imports can contain a failure code",
    ):
        IngestionResult(
            import_id=1,
            series_id=1,
            status=ImportStatus.PARTIAL,
            error_message="Historical coverage is unconfirmed",
            failure_code=failure_code,
        )


def test_classified_failure_still_requires_error_message() -> None:
    """Ensure structured classification does not replace diagnostics."""

    with pytest.raises(
        ValueError,
        match="requires an error message",
    ):
        IngestionResult(
            import_id=1,
            series_id=1,
            status=ImportStatus.FAILED,
            failure_code=IngestionFailureCode.PROVIDER_TIMEOUT,
        )


def test_classified_failure_rejects_committed_progress() -> None:
    """Preserve existing financial integrity rules for failed imports."""

    with pytest.raises(
        ValueError,
        match="Failed import cannot contain committed processing outcomes",
    ):
        IngestionResult(
            import_id=1,
            series_id=1,
            status=ImportStatus.FAILED,
            received_count=1,
            inserted_count=1,
            last_committed_open_time=datetime(2026, 11, 16, tzinfo=timezone.utc),
            error_message="Confirmed failure",
            failure_code=IngestionFailureCode.PERSISTENCE_FAILED,
        )


def test_ingestion_result_failure_code_is_immutable() -> None:
    """Prevent mutation of a validated failure classification."""

    result = IngestionResult(
        import_id=1,
        series_id=1,
        status=ImportStatus.FAILED,
        error_message="Provider timeout",
        failure_code=IngestionFailureCode.PROVIDER_TIMEOUT,
    )

    with pytest.raises(FrozenInstanceError):
        result.failure_code = None


def test_ingestion_result_replace_adds_failure_code() -> None:
    """Allow validated creation of a separately classified result."""

    original = IngestionResult(
        import_id=1,
        series_id=1,
        status=ImportStatus.FAILED,
        error_message="Provider timeout",
    )

    updated = replace(
        original,
        failure_code=IngestionFailureCode.PROVIDER_TIMEOUT,
    )

    assert original.failure_code is None
    assert updated.failure_code is IngestionFailureCode.PROVIDER_TIMEOUT
    assert updated.has_classified_failure is True


def test_ingestion_result_replace_revalidates_failure_code() -> None:
    """Ensure replacement cannot introduce unsupported classifications."""

    result = IngestionResult(
        import_id=1,
        series_id=1,
        status=ImportStatus.FAILED,
        error_message="Provider timeout",
    )

    with pytest.raises(ValueError):
        replace(result, failure_code="unknown")


def test_ingestion_result_equality_includes_failure_code() -> None:
    """Ensure reconciliation comparisons include failure classification."""

    original = IngestionResult(
        import_id=1,
        series_id=1,
        status=ImportStatus.FAILED,
        error_message="Provider timeout",
        failure_code=IngestionFailureCode.PROVIDER_TIMEOUT,
    )

    equivalent = replace(
        original,
        failure_code="provider_timeout",
    )

    different = replace(
        original,
        failure_code=IngestionFailureCode.PROVIDER_CONNECTION,
    )

    assert original == equivalent
    assert original != different


def test_ingestion_result_preserves_legacy_positional_arguments() -> None:
    """Preserve construction using the original ten positional fields."""

    result = IngestionResult(
        1,
        1,
        ImportStatus.FAILED,
        0,
        0,
        0,
        0,
        0,
        None,
        "Provider timeout",
    )

    assert result.import_id == 1
    assert result.error_message == "Provider timeout"
    assert result.failure_code is None
