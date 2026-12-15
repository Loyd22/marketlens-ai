import argparse

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_session_factory


def _verify_database(session: Session) -> None:
    """Ensure the audit is connected to the local application database."""

    settings = get_settings()

    if settings.postgres_host not in {
        "localhost",
        "127.0.0.1",
        "::1",
    }:
        raise RuntimeError("Only local PostgreSQL is supported")

    if settings.postgres_db != "marketlens":
        raise RuntimeError("Unexpected configured database")

    actual_database = session.scalar(text("SELECT current_database()"))

    if actual_database != "marketlens":
        raise RuntimeError("Unexpected connected database")


def _get_operation(
    session: Session,
    operation_id: int,
):
    """Retrieve and validate the completed historical operation."""

    operation = (
        session.execute(
            text("""
            SELECT
                id,
                series_id,
                timeframe,
                requested_start,
                requested_end,
                status,
                execution_token,
                lease_expires_at,
                finished_at,
                accept_correction
            FROM historical_ingestion_operations
            WHERE id = :operation_id
        """),
            {"operation_id": operation_id},
        )
        .mappings()
        .one_or_none()
    )

    if operation is None:
        raise RuntimeError("Historical operation does not exist")

    if operation["status"] != "completed":
        raise RuntimeError("Operation is not completed")

    if operation["execution_token"] is not None:
        raise RuntimeError("Unexpected active execution token")

    if operation["lease_expires_at"] is not None:
        raise RuntimeError("Unexpected active execution lease")

    if operation["finished_at"] is None:
        raise RuntimeError("Operation has no completion timestamp")

    return operation


def _verify_windows_and_imports(
    session: Session,
    operation,
) -> dict[str, int]:
    """Verify window boundaries, attempt identities and import counters."""

    windows = (
        session.execute(
            text("""
            SELECT *
            FROM historical_ingestion_windows
            WHERE operation_id = :operation_id
            ORDER BY window_number
        """),
            {"operation_id": operation["id"]},
        )
        .mappings()
        .all()
    )

    if not windows:
        raise RuntimeError("Operation contains no windows")

    expected_start = operation["requested_start"]

    totals = {
        "received": 0,
        "inserted": 0,
        "duplicate": 0,
        "corrected": 0,
        "invalid": 0,
        "attempts": 0,
    }

    print("\nWindow and import verification")
    print("-" * 65)

    for number, window in enumerate(windows, start=1):
        # Verify the registered window plan.
        if window["window_number"] != number:
            raise RuntimeError("Noncontiguous window numbering")

        if window["requested_start"] != expected_start:
            raise RuntimeError("Noncontiguous window boundaries")

        if window["status"] != "completed":
            raise RuntimeError("Unexpected incomplete window")

        expected_start = window["requested_end"]

        attempts = (
            session.execute(
                text("""
                SELECT *
                FROM market_data_imports
                WHERE window_id = :window_id
                ORDER BY attempt_number
            """),
                {"window_id": window["id"]},
            )
            .mappings()
            .all()
        )

        if not attempts:
            raise RuntimeError("Window has no import attempts")

        if attempts[-1]["status"] != "completed":
            raise RuntimeError("Window has no completed final attempt")

        for attempt_number, record in enumerate(
            attempts,
            start=1,
        ):
            # Verify every attempt belongs to its registered window.
            if record["attempt_number"] != attempt_number:
                raise RuntimeError("Invalid attempt numbering")

            if record["series_id"] != operation["series_id"]:
                raise RuntimeError("Import series mismatch")

            if record["timeframe"] != operation["timeframe"]:
                raise RuntimeError("Import timeframe mismatch")

            if record["requested_start"] != window["requested_start"]:
                raise RuntimeError("Import start boundary mismatch")

            if record["requested_end"] != window["requested_end"]:
                raise RuntimeError("Import end boundary mismatch")

            # Earlier attempts must have failed before another attempt.
            if attempt_number < len(attempts):
                if record["status"] != "failed":
                    raise RuntimeError("Unexpected earlier attempt status")

            processed = (
                record["inserted_count"]
                + record["duplicate_count"]
                + record["correction_count"]
            )

            if processed + record["invalid_count"] > record["received_count"]:
                raise RuntimeError("Inconsistent import counters")

            if record["status"] == "completed":
                if (
                    processed != record["received_count"]
                    or record["invalid_count"] != 0
                    or processed == 0
                ):
                    raise RuntimeError("Invalid completed import counters")

            if record["status"] == "failed" and processed != 0:
                raise RuntimeError("Failed import contains committed progress")

            checkpoint = record["last_committed_open_time"]

            if processed > 0:
                if checkpoint is None or not (
                    record["requested_start"] <= checkpoint < record["requested_end"]
                ):
                    raise RuntimeError("Invalid import checkpoint")
            elif checkpoint is not None:
                raise RuntimeError("Unexpected import checkpoint")

            # Verify that financial writes have matching revision records.
            revision_count = session.scalar(
                text("""
                    SELECT COUNT(*)
                    FROM market_candle_revisions
                    WHERE import_id = :import_id
                """),
                {"import_id": record["id"]},
            )

            expected_revisions = record["inserted_count"] + record["correction_count"]

            if revision_count != expected_revisions:
                raise RuntimeError("Import revision count mismatch")

            totals["received"] += record["received_count"]
            totals["inserted"] += record["inserted_count"]
            totals["duplicate"] += record["duplicate_count"]
            totals["corrected"] += record["correction_count"]
            totals["invalid"] += record["invalid_count"]
            totals["attempts"] += 1

        print(f"Window {number}: {len(attempts)} attempt(s) — PASS")

    if expected_start != operation["requested_end"]:
        raise RuntimeError("Incomplete historical window plan")

    totals["windows"] = len(windows)

    return totals


def _verify_financial_records(
    session: Session,
    operation,
) -> dict[str, int]:
    """Verify canonical financial values and their revision provenance."""

    parameters = {
        "series_id": operation["series_id"],
        "timeframe": operation["timeframe"],
        "start_time": operation["requested_start"],
        "end_time": operation["requested_end"],
    }

    result = (
        session.execute(
            text("""
            SELECT
                COUNT(*) AS candle_count,
                COUNT(*) FILTER (
                    WHERE NOT c.is_complete
                ) AS incomplete_count,
                COUNT(*) FILTER (
                    WHERE r.id IS NULL
                ) AS missing_revision_count,
                COUNT(*) FILTER (
                    WHERE r.id IS NOT NULL
                    AND (
                        c.open IS DISTINCT FROM r.open
                        OR c.high IS DISTINCT FROM r.high
                        OR c.low IS DISTINCT FROM r.low
                        OR c.close IS DISTINCT FROM r.close
                        OR c.volume IS DISTINCT FROM r.volume
                        OR c.is_complete IS DISTINCT FROM r.is_complete
                    )
                ) AS revision_mismatch_count,
                COUNT(*) FILTER (
                    WHERE r.id IS NOT NULL
                    AND (
                        i.id IS NULL
                        OR i.series_id IS DISTINCT FROM c.series_id
                        OR i.timeframe IS DISTINCT FROM c.timeframe
                        OR c.open_time < i.requested_start
                        OR c.open_time >= i.requested_end
                    )
                ) AS provenance_mismatch_count
            FROM market_candles AS c
            LEFT JOIN market_candle_revisions AS r
                ON r.candle_id = c.id
                AND r.revision_number = c.current_revision_number
            LEFT JOIN market_data_imports AS i
                ON i.id = r.import_id
            WHERE c.series_id = :series_id
                AND c.timeframe = :timeframe
                AND c.open_time >= :start_time
                AND c.open_time < :end_time
        """),
            parameters,
        )
        .mappings()
        .one()
    )

    for field in (
        "missing_revision_count",
        "revision_mismatch_count",
        "provenance_mismatch_count",
    ):
        if result[field] != 0:
            raise RuntimeError(f"Financial integrity failure: {field}")

    if result["candle_count"] == 0:
        raise RuntimeError("No persisted candles in the historical interval")

    revision_count = session.scalar(
        text("""
            SELECT COUNT(*)
            FROM market_candle_revisions AS r
            JOIN market_candles AS c
                ON c.id = r.candle_id
            WHERE c.series_id = :series_id
                AND c.timeframe = :timeframe
                AND c.open_time >= :start_time
                AND c.open_time < :end_time
        """),
        parameters,
    )

    return {
        **dict(result),
        "total_revision_count": revision_count,
    }


def main() -> int:
    """Run a read-only historical financial integrity audit."""

    parser = argparse.ArgumentParser(
        description="Verify a completed historical ingestion operation",
        allow_abbrev=False,
    )

    parser.add_argument(
        "--operation-id",
        type=int,
        required=True,
    )

    args = parser.parse_args()

    if not 1 <= args.operation_id <= 9_223_372_036_854_775_807:
        parser.error("Operation ID must be a positive BIGINT")

    factory = get_session_factory()

    with factory() as session:
        # Enforce a consistent read-only PostgreSQL transaction.
        session.execute(
            text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        )

        _verify_database(session)

        operation = _get_operation(
            session,
            args.operation_id,
        )

        print("Database: marketlens")
        print(f"Operation ID: {operation['id']}")
        print(f"Series ID: {operation['series_id']}")
        print(f"Timeframe: {operation['timeframe']}")
        print(f"Status: {operation['status']}")

        totals = _verify_windows_and_imports(
            session,
            operation,
        )

        financial = _verify_financial_records(
            session,
            operation,
        )

        print("\nImport statistics")
        print("-" * 65)

        for name, value in totals.items():
            print(f"{name:<25}: {value:,}")

        print("\nFinancial integrity")
        print("-" * 65)

        for name, value in financial.items():
            print(f"{name:<30}: {value:,}")

    print("\nHistorical operation integrity audit: PASSED")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
