from dataclasses import dataclass

from sqlalchemy import func, select, true
from sqlalchemy.orm import Session

from app.market_data.historical_ingestion_contracts import (
    HistoricalOperationProgress,
    HistoricalOperationResult,
    HistoricalOperationStatus,
    HistoricalProcessingStatistics,
    HistoricalWindowStatus,
)
from app.models.historical_ingestion_operation import (
    HistoricalIngestionOperation,
)
from app.models.historical_ingestion_window import (
    HistoricalIngestionWindow,
)
from app.models.market_data_import import MarketDataImport


@dataclass(frozen=True)
class HistoricalOperationSnapshot:
    """Represent persisted progress at any operation lifecycle stage."""

    operation_id: int
    series_id: int
    status: HistoricalOperationStatus
    progress: HistoricalOperationProgress
    statistics: HistoricalProcessingStatistics
    error_message: str | None = None


class HistoricalIngestionProgressRepository:
    """Read consistent historical ingestion progress from PostgreSQL."""

    def __init__(self, session: Session) -> None:
        """Initialize the repository with a caller-managed session."""

        self.session = session

    def get_snapshot(
        self,
        operation_id: int,
    ) -> HistoricalOperationSnapshot | None:
        """Retrieve operation progress using one consistent SQL snapshot."""

        operation = HistoricalIngestionOperation
        window = HistoricalIngestionWindow
        attempt = MarketDataImport

        # Aggregate logical windows independently from import attempts.
        window_counts = (
            select(
                func.count(window.id).label("total_windows"),
                *[
                    func.count(window.id)
                    .filter(window.status == status.value)
                    .label(f"{status.value}_windows")
                    for status in HistoricalWindowStatus
                ],
            )
            .where(window.operation_id == operation_id)
            .cte("window_counts")
        )

        # Aggregate persisted counters across every associated attempt.
        attempt_statistics = (
            select(
                func.coalesce(func.sum(attempt.received_count), 0).label(
                    "received_count"
                ),
                func.coalesce(func.sum(attempt.inserted_count), 0).label(
                    "inserted_count"
                ),
                func.coalesce(func.sum(attempt.duplicate_count), 0).label(
                    "duplicate_count"
                ),
                func.coalesce(func.sum(attempt.invalid_count), 0).label(
                    "invalid_count"
                ),
                func.coalesce(func.sum(attempt.correction_count), 0).label(
                    "correction_count"
                ),
            )
            .select_from(attempt)
            .join(
                window,
                attempt.window_id == window.id,
            )
            .where(window.operation_id == operation_id)
            .cte("attempt_statistics")
        )

        # Read operation metadata and both aggregates in one statement.
        statement = (
            select(
                operation.id.label("operation_id"),
                operation.series_id,
                operation.status,
                operation.error_message,
                window_counts.c.total_windows,
                window_counts.c.pending_windows,
                window_counts.c.running_windows,
                window_counts.c.retry_wait_windows,
                window_counts.c.completed_windows,
                window_counts.c.partial_windows,
                window_counts.c.failed_windows,
                attempt_statistics.c.received_count,
                attempt_statistics.c.inserted_count,
                attempt_statistics.c.duplicate_count,
                attempt_statistics.c.invalid_count,
                attempt_statistics.c.correction_count,
            )
            .select_from(operation)
            # Combine both single-row aggregates using SQL expressions.
            .join(window_counts, true())
            .join(attempt_statistics, true())
            .where(operation.id == operation_id)
        )

        row = self.session.execute(statement).mappings().one_or_none()

        if row is None:
            return None

        # Reuse existing contracts to validate persisted aggregate values.
        progress = HistoricalOperationProgress(
            total_windows=row["total_windows"],
            pending_windows=row["pending_windows"],
            running_windows=row["running_windows"],
            retry_wait_windows=row["retry_wait_windows"],
            completed_windows=row["completed_windows"],
            partial_windows=row["partial_windows"],
            failed_windows=row["failed_windows"],
        )

        statistics = HistoricalProcessingStatistics(
            received_count=row["received_count"],
            inserted_count=row["inserted_count"],
            duplicate_count=row["duplicate_count"],
            invalid_count=row["invalid_count"],
            correction_count=row["correction_count"],
        )

        return HistoricalOperationSnapshot(
            operation_id=row["operation_id"],
            series_id=row["series_id"],
            status=HistoricalOperationStatus(row["status"]),
            progress=progress,
            statistics=statistics,
            error_message=row["error_message"],
        )

    def get_result(
        self,
        operation_id: int,
    ) -> HistoricalOperationResult | None:
        """Retrieve a validated result for a stopped historical operation."""

        snapshot = self.get_snapshot(operation_id)

        if snapshot is None:
            return None

        # The existing result contract rejects active operations
        # and inconsistent terminal outcomes.
        return HistoricalOperationResult(
            operation_id=snapshot.operation_id,
            series_id=snapshot.series_id,
            status=snapshot.status,
            progress=snapshot.progress,
            statistics=snapshot.statistics,
            error_message=snapshot.error_message,
        )
