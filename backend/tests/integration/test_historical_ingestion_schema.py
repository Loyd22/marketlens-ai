from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

START = datetime(2026, 11, 16, tzinfo=timezone.utc)
END = START + timedelta(days=7)


@pytest.fixture
def historical_schema_case(db_session: Session) -> dict:
    """Create isolated financial identity and historical operation records."""

    suffix = uuid4().hex[:10]

    instrument_id = db_session.execute(
        text("""
            INSERT INTO instruments (
                symbol, base_currency, quote_currency, display_name
            )
            VALUES (:symbol, 'XAU', 'USD', 'Schema Test Instrument')
            RETURNING id
        """),
        {"symbol": f"T/{suffix}"},
    ).scalar_one()

    source_id = db_session.execute(
        text("""
            INSERT INTO market_data_sources (code, name)
            VALUES (:code, 'Schema Test Source')
            RETURNING id
        """),
        {"code": f"schema_{suffix}"},
    ).scalar_one()

    series_id = db_session.execute(
        text("""
            INSERT INTO market_data_series (
                instrument_id, source_id, feed_code,
                quote_type, price_unit
            )
            VALUES (
                :instrument_id, :source_id, 'default',
                'bid', 'USD'
            )
            RETURNING id
        """),
        {
            "instrument_id": instrument_id,
            "source_id": source_id,
        },
    ).scalar_one()

    operation_id = db_session.execute(
        text("""
            INSERT INTO historical_ingestion_operations (
                series_id, timeframe, requested_start, requested_end
            )
            VALUES (:series_id, 'H1', :start, :end)
            RETURNING id
        """),
        {
            "series_id": series_id,
            "start": START,
            "end": END,
        },
    ).scalar_one()

    window_id = db_session.execute(
        text("""
            INSERT INTO historical_ingestion_windows (
                operation_id, window_number,
                requested_start, requested_end
            )
            VALUES (:operation_id, 1, :start, :end)
            RETURNING id
        """),
        {
            "operation_id": operation_id,
            "start": START,
            "end": END,
        },
    ).scalar_one()

    return {
        "series_id": series_id,
        "operation_id": operation_id,
        "window_id": window_id,
    }


def _insert_import(
    session: Session,
    case: dict,
    **overrides,
) -> int:
    """Insert an import directly to exercise database constraints."""

    values = {
        "series_id": case["series_id"],
        "timeframe": "H1",
        "requested_start": START,
        "requested_end": END,
        "status": "pending",
        "window_id": case["window_id"],
        "attempt_number": 1,
        "execution_token": uuid4(),
        "failure_code": None,
    }

    values.update(overrides)

    return session.execute(
        text("""
            INSERT INTO market_data_imports (
                series_id, timeframe, requested_start,
                requested_end, status, window_id,
                attempt_number, execution_token, failure_code
            )
            VALUES (
                :series_id, :timeframe, :requested_start,
                :requested_end, :status, :window_id,
                :attempt_number, :execution_token, :failure_code
            )
            RETURNING id
        """),
        values,
    ).scalar_one()


def _assert_constraint_violation(
    error: IntegrityError,
    expected_constraint: str | tuple[str, ...],
) -> None:
    """Verify that PostgreSQL rejected an expected database constraint."""

    # Normalize a single expected constraint into a tuple.
    expected_constraints = (
        (expected_constraint,)
        if isinstance(expected_constraint, str)
        else expected_constraint
    )

    # Retrieve the constraint reported by PostgreSQL.
    actual_constraint = error.orig.diag.constraint_name

    assert actual_constraint in expected_constraints, (
        f"Expected one of {expected_constraints}, received {actual_constraint}"
    )


def test_historical_schema_contains_import_checks(
    db_session: Session,
) -> None:
    """Verify manually added import constraints exist in PostgreSQL."""

    inspector = inspect(db_session.connection())

    constraints = {
        constraint["name"]
        for constraint in inspector.get_check_constraints("market_data_imports")
    }

    expected = {
        "ck_market_data_imports_valid_execution_context",
        "ck_market_data_imports_positive_attempt_number",
        "ck_market_data_imports_non_nil_token",
        "ck_market_data_imports_valid_failure_code",
        "ck_market_data_imports_failure_code_requires_failed_status",
    }

    assert expected <= constraints


def test_historical_operation_database_defaults(
    db_session: Session,
    historical_schema_case: dict,
) -> None:
    """Verify database defaults match historical request contracts."""

    record = (
        db_session.execute(
            text("""
            SELECT *
            FROM historical_ingestion_operations
            WHERE id = :id
        """),
            {"id": historical_schema_case["operation_id"]},
        )
        .mappings()
        .one()
    )

    assert record["status"] == "pending"
    assert record["window_days"] == 7
    assert record["accept_correction"] is False
    assert record["max_attempts_per_window"] == 3
    assert record["retry_base_delay_seconds"] == 5
    assert record["request_delay_seconds"] == 2
    assert record["retry_policy_version"] == 1

    assert record["execution_token"] is None
    assert record["lease_expires_at"] is None
    assert record["started_at"] is None
    assert record["finished_at"] is None


@pytest.mark.parametrize(
    ("assignment", "constraint"),
    [
        (
            "window_days = 8",
            "valid_window_days",
        ),
        (
            "max_attempts_per_window = 0",
            "valid_max_attempts",
        ),
        (
            "retry_base_delay_seconds = 0",
            "valid_retry_delay",
        ),
        (
            "request_delay_seconds = -1",
            "valid_request_delay",
        ),
        (
            "retry_policy_version = 2",
            "valid_retry_policy",
        ),
        (
            "status = 'unknown'",
            "valid_status",
        ),
        (
            "status = 'running', started_at = now()",
            "valid_ownership",
        ),
        (
            "requested_end = requested_start",
            "valid_requested_range",
        ),
        (
            "started_at = now()",
            "valid_started_at",
        ),
        (
            "finished_at = now()",
            "valid_finished_at",
        ),
        (
            "error_message = 'unexpected'",
            "valid_diagnostic",
        ),
    ],
)
def test_historical_operation_rejects_invalid_records(
    db_session: Session,
    historical_schema_case: dict,
    assignment: str,
    constraint: str,
) -> None:
    """Reject invalid operation configuration and lifecycle states."""

    # Define the expected constraint before executing invalid SQL.
    expected_constraint = f"ck_historical_ingestion_operations_{constraint}"

    with pytest.raises(IntegrityError) as error:
        with db_session.begin_nested():
            db_session.execute(
                text(f"""
                    UPDATE historical_ingestion_operations
                    SET {assignment}
                    WHERE id = :id
                """),
                {"id": historical_schema_case["operation_id"]},
            )

    # Allow overlapping constraint violations for unknown statuses.
    if constraint == "valid_status":
        _assert_constraint_violation(
            error.value,
            (
                expected_constraint,
                "ck_historical_ingestion_operations_valid_diagnostic",
                "ck_historical_ingestion_operations_valid_finished_at",
                "ck_historical_ingestion_operations_valid_started_at",
            ),
        )
    else:
        _assert_constraint_violation(
            error.value,
            expected_constraint,
        )


@pytest.mark.parametrize(
    ("assignment", "constraint"),
    [
        (
            "window_number = 0",
            "positive_window_number",
        ),
        (
            "requested_end = requested_start",
            "valid_requested_range",
        ),
        (
            "requested_end = requested_start + INTERVAL '169 hours'",
            "valid_window_duration",
        ),
        (
            "status = 'unknown', started_at = now()",
            "valid_status",
        ),
        (
            "next_retry_at = now()",
            "valid_retry_schedule",
        ),
        (
            "started_at = now()",
            "valid_started_at",
        ),
        (
            "finished_at = now()",
            "valid_finished_at",
        ),
        (
            "error_message = 'unexpected'",
            "valid_diagnostic",
        ),
    ],
)
def test_historical_window_rejects_invalid_records(
    db_session: Session,
    historical_schema_case: dict,
    assignment: str,
    constraint: str,
) -> None:
    """Reject invalid historical window records."""

    # Define the expected constraint before executing invalid SQL.
    expected_constraint = f"ck_historical_ingestion_windows_{constraint}"

    with pytest.raises(IntegrityError) as error:
        with db_session.begin_nested():
            db_session.execute(
                text(f"""
                    UPDATE historical_ingestion_windows
                    SET {assignment}
                    WHERE id = :id
                """),
                {"id": historical_schema_case["window_id"]},
            )

    # Allow overlapping constraint violations for unknown statuses.
    if constraint == "valid_status":
        _assert_constraint_violation(
            error.value,
            (
                expected_constraint,
                "ck_historical_ingestion_windows_valid_diagnostic",
                "ck_historical_ingestion_windows_valid_finished_at",
            ),
        )
    else:
        _assert_constraint_violation(
            error.value,
            expected_constraint,
        )


@pytest.mark.parametrize(
    ("number", "start", "end", "constraint"),
    [
        (
            1,
            END,
            END + timedelta(days=7),
            "uq_hist_windows_operation_number",
        ),
        (
            2,
            START,
            END,
            "uq_hist_windows_operation_range",
        ),
    ],
)
def test_historical_window_rejects_duplicate_identity(
    db_session: Session,
    historical_schema_case: dict,
    number: int,
    start: datetime,
    end: datetime,
    constraint: str,
) -> None:
    """Prevent duplicate window numbers and exact intervals."""

    with pytest.raises(IntegrityError) as error:
        with db_session.begin_nested():
            db_session.execute(
                text("""
                    INSERT INTO historical_ingestion_windows (
                        operation_id, window_number,
                        requested_start, requested_end
                    )
                    VALUES (:operation_id, :number, :start, :end)
                """),
                {
                    "operation_id": historical_schema_case["operation_id"],
                    "number": number,
                    "start": start,
                    "end": end,
                },
            )

    _assert_constraint_violation(error.value, constraint)


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        (
            {"window_id": None},
            "valid_execution_context",
        ),
        (
            {"attempt_number": None},
            "valid_execution_context",
        ),
        (
            {"execution_token": None},
            "valid_execution_context",
        ),
        (
            {"attempt_number": 0},
            "positive_attempt_number",
        ),
        (
            {"execution_token": "00000000-0000-0000-0000-000000000000"},
            "non_nil_token",
        ),
        (
            {
                "status": "failed",
                "failure_code": "unknown_failure",
            },
            "valid_failure_code",
        ),
        (
            {
                "status": "completed",
                "failure_code": "provider_timeout",
            },
            "failure_code_requires_failed_status",
        ),
    ],
)
def test_historical_import_rejects_invalid_metadata(
    db_session: Session,
    historical_schema_case: dict,
    overrides: dict,
    constraint: str,
) -> None:
    """Verify the new import metadata constraints."""

    with pytest.raises(IntegrityError) as error:
        with db_session.begin_nested():
            _insert_import(
                db_session,
                historical_schema_case,
                **overrides,
            )

    _assert_constraint_violation(
        error.value,
        f"ck_market_data_imports_{constraint}",
    )


def test_historical_schema_preserves_standalone_imports(
    db_session: Session,
    historical_schema_case: dict,
) -> None:
    """Allow legacy imports without historical execution metadata."""

    import_id = _insert_import(
        db_session,
        historical_schema_case,
        window_id=None,
        attempt_number=None,
        execution_token=None,
    )

    assert import_id > 0


def test_historical_schema_accepts_classified_failed_import(
    db_session: Session,
    historical_schema_case: dict,
) -> None:
    """Allow supported failure classifications on failed imports."""

    import_id = _insert_import(
        db_session,
        historical_schema_case,
        status="failed",
        failure_code="provider_timeout",
    )

    assert import_id > 0


def test_historical_schema_rejects_duplicate_attempt_number(
    db_session: Session,
    historical_schema_case: dict,
) -> None:
    """Prevent reuse of an existing attempt number."""

    _insert_import(
        db_session,
        historical_schema_case,
        status="failed",
    )

    with pytest.raises(IntegrityError) as error:
        with db_session.begin_nested():
            _insert_import(
                db_session,
                historical_schema_case,
                status="failed",
            )

    _assert_constraint_violation(
        error.value,
        "uq_market_data_imports_window_attempt",
    )


def test_historical_schema_rejects_multiple_active_attempts(
    db_session: Session,
    historical_schema_case: dict,
) -> None:
    """Prevent a second unfinished import for the same window."""

    _insert_import(
        db_session,
        historical_schema_case,
        status="running",
    )

    with pytest.raises(IntegrityError) as error:
        with db_session.begin_nested():
            _insert_import(
                db_session,
                historical_schema_case,
                attempt_number=2,
            )

    _assert_constraint_violation(
        error.value,
        "uq_market_data_imports_active_window",
    )


def test_historical_schema_allows_retry_after_failed_attempt(
    db_session: Session,
    historical_schema_case: dict,
) -> None:
    """Allow a new attempt after the previous attempt becomes terminal."""

    first_id = _insert_import(
        db_session,
        historical_schema_case,
        status="failed",
    )

    second_id = _insert_import(
        db_session,
        historical_schema_case,
        attempt_number=2,
        status="running",
    )

    assert first_id != second_id


def test_historical_schema_contains_expected_columns(
    db_session: Session,
) -> None:
    """Verify the migrated PostgreSQL table definitions."""

    inspector = inspect(db_session.connection())

    expected = {
        "historical_ingestion_operations": 20,
        "historical_ingestion_windows": 12,
        "market_data_imports": 22,
    }

    # Verify that each affected table contains the expected columns.
    for table_name, column_count in expected.items():
        columns = inspector.get_columns(table_name)

        assert len(columns) == column_count
