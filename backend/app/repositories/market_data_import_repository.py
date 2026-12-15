from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.market_data.ingestion_contracts import IngestionFailureCode
from app.models.historical_ingestion_window import (
    HistoricalIngestionWindow,
)
from app.models.market_candle_revision import MarketCandleRevision
from app.models.market_data_import import MarketDataImport
from app.repositories.historical_ingestion_operation_repository import (
    HistoricalIngestionOperationRepository,
)


class MarketDataImportRepository:
    """Manage market data import records and lifecycle transitions."""

    def __init__(self, session: Session) -> None:
        """Initialize the repository with the caller's database session."""
        self.session = session

    def get_by_id(
        self,
        import_id: int,
    ) -> MarketDataImport | None:
        """Retrieve an import record by its database identifier."""
        return self.session.get(
            MarketDataImport,
            import_id,
        )

    def get_by_id_for_update(
        self,
        import_id: int,
    ) -> MarketDataImport | None:
        """Retrieve and lock an import record for transactional updates."""

        statement = (
            select(MarketDataImport)
            .where(MarketDataImport.id == import_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        return self.session.scalar(statement)

    def create(
        self,
        *,
        series_id: int,
        timeframe: str,
        requested_start: datetime,
        requested_end: datetime,
    ) -> MarketDataImport:
        """Create a pending import record within the caller's transaction."""

        # Require timezone-aware historical request boundaries.
        for value in (requested_start, requested_end):
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError("Import timestamps must be timezone-aware")

        # Normalize both boundaries before comparing them.
        requested_start = requested_start.astimezone(timezone.utc)
        requested_end = requested_end.astimezone(timezone.utc)

        if requested_start >= requested_end:
            raise ValueError("requested_start must be earlier than requested_end")

        record = MarketDataImport(
            series_id=series_id,
            timeframe=timeframe,
            requested_start=requested_start,
            requested_end=requested_end,
            status="pending",
            updated_at=datetime.now(timezone.utc),
        )

        self.session.add(record)
        self.session.flush()

        return record

    def _lock_and_refresh(
        self,
        record: MarketDataImport,
    ) -> None:
        """Lock an import row and reload its current database state."""

        self.session.refresh(
            record,
            with_for_update=True,
        )

    @staticmethod
    def _touch_activity(
        record: MarketDataImport,
        now: datetime,
    ) -> None:
        """Update the latest recorded import activity timestamps."""

        record.heartbeat_at = now
        record.updated_at = now

    def mark_running(
        self,
        record: MarketDataImport,
    ) -> None:
        """Transition a pending import to running."""

        # Validate the latest state while holding the row lock.
        self._lock_and_refresh(record)

        if record.status != "pending":
            raise ValueError("Only pending imports can be started")

        now = datetime.now(timezone.utc)

        record.status = "running"
        record.started_at = now
        record.finished_at = None
        record.error_message = None

        self._touch_activity(record, now)

        self.session.flush()

    def mark_completed(
        self,
        record: MarketDataImport,
    ) -> None:
        """Finalize a running import as completed."""

        self._lock_and_refresh(record)

        if record.status != "running":
            raise ValueError("Only running imports can be completed")

        now = datetime.now(timezone.utc)

        record.status = "completed"
        record.finished_at = now
        record.error_message = None

        self._touch_activity(record, now)

        self.session.flush()

    def mark_failed(
        self,
        record: MarketDataImport,
        *,
        error_message: str,
        failure_code: IngestionFailureCode | None = None,
    ) -> None:
        """Finalize an active import with optional failure classification."""

        # Validate the diagnostic message before acquiring a row lock.
        if not isinstance(error_message, str) or not error_message.strip():
            raise ValueError("Failure reason is required")

        if failure_code is not None:
            if not isinstance(failure_code, IngestionFailureCode):
                raise TypeError("Failure code must be an IngestionFailureCode")

        self._lock_and_refresh(record)

        if record.status not in ("pending", "running"):
            raise ValueError("Only active imports can be marked as failed")

        now = datetime.now(timezone.utc)

        record.status = "failed"
        record.error_message = error_message.strip()
        record.failure_code = failure_code.value if failure_code is not None else None
        record.finished_at = now

        self._touch_activity(record, now)

        self.session.flush()

    def mark_abandoned_for_recovery(
        self,
        *,
        operation_id: int,
        window_id: int,
        import_id: int,
        execution_token: UUID,
    ) -> MarketDataImport:
        """Mark an interrupted import abandoned under recovery ownership."""

        operation_repository = HistoricalIngestionOperationRepository(self.session)

        # Validate current ownership and lock the parent operation.
        operation = operation_repository.require_owned_operation(
            operation_id=operation_id,
            execution_token=execution_token,
        )

        # Lock the historical window before locking its import.
        window = self.session.scalar(
            select(HistoricalIngestionWindow)
            .where(HistoricalIngestionWindow.id == window_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        if (
            window is None
            or window.operation_id != operation.id
            or window.status != "running"
        ):
            raise ValueError("Historical window is not eligible for abandonment")

        # Verify that only the latest attempt is being reconciled.
        attempts = self.list_for_window(window_id)

        if not attempts or attempts[-1].id != import_id:
            raise ValueError("Recovery requires the latest historical attempt")

        record = self.get_by_id_for_update(import_id)

        if record is None:
            raise ValueError("Historical import does not exist")

        # Validate the persisted financial identity.
        if (
            record.window_id != window.id
            or record.series_id != operation.series_id
            or record.timeframe != operation.timeframe
            or record.requested_start != window.requested_start
            or record.requested_end != window.requested_end
        ):
            raise ValueError("Historical import identity mismatch")

        # Recovery must concern an earlier execution generation.
        if record.execution_token is None or record.execution_token == execution_token:
            raise ValueError("Abandonment requires a previous execution token")

        if record.status != "running":
            raise ValueError("Only interrupted running imports can be abandoned")

        # Reject unexpected progress instead of overwriting evidence.
        if (
            record.received_count != 0
            or record.inserted_count != 0
            or record.duplicate_count != 0
            or record.invalid_count != 0
            or record.correction_count != 0
            or record.last_committed_open_time is not None
        ):
            raise ValueError("Interrupted import contains unexpected progress")

        # Confirm that no associated financial writes survived.
        if self.has_committed_revisions(record.id):
            raise ValueError("Interrupted import contains committed candle revisions")

        # Preserve the original attempt and its execution token.
        self.mark_failed(
            record,
            error_message=("Previous historical executor was abandoned"),
            failure_code=IngestionFailureCode.EXECUTION_ABANDONED,
        )

        return record

    def record_checkpoint(
        self,
        record: MarketDataImport,
        *,
        last_committed_open_time: datetime,
    ) -> None:
        """Advance the import checkpoint without allowing regressions."""

        if (
            last_committed_open_time.tzinfo is None
            or last_committed_open_time.utcoffset() is None
        ):
            raise ValueError("Checkpoint timestamp must be timezone-aware")

        # Normalize the checkpoint to UTC before comparisons.
        checkpoint = last_committed_open_time.astimezone(timezone.utc)

        self._lock_and_refresh(record)

        if record.status != "running":
            raise ValueError("Only running imports can record checkpoints")

        if not (record.requested_start <= checkpoint < record.requested_end):
            raise ValueError("Checkpoint falls outside the requested range")

        previous = record.last_committed_open_time

        if previous is not None and checkpoint < previous:
            raise ValueError("Import checkpoint cannot move backward")

        record.last_committed_open_time = checkpoint

        self._touch_activity(
            record,
            datetime.now(timezone.utc),
        )

        self.session.flush()

    def mark_partial(
        self,
        record: MarketDataImport,
        *,
        reason: str,
    ) -> None:
        """Finalize a running import with an incomplete execution result."""

        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("Partial import reason is required")

        self._lock_and_refresh(record)

        if record.status != "running":
            raise ValueError("Only running imports can become partial")

        now = datetime.now(timezone.utc)

        record.status = "partial"
        record.error_message = reason.strip()
        record.finished_at = now

        self._touch_activity(record, now)

        self.session.flush()

    def list_for_window(
        self,
        window_id: int,
    ) -> list[MarketDataImport]:
        """Retrieve durable attempt history in execution order."""

        statement = (
            select(MarketDataImport)
            .where(MarketDataImport.window_id == window_id)
            .order_by(MarketDataImport.attempt_number)
            .execution_options(populate_existing=True)
        )

        return list(self.session.scalars(statement))

    def create_for_window(
        self,
        *,
        operation_id: int,
        window_id: int,
        execution_token: UUID,
    ) -> MarketDataImport:
        """Register the next authorized import attempt for a running window."""

        operation_repository = HistoricalIngestionOperationRepository(self.session)

        # Lock and validate the parent operation before its children.
        operation = operation_repository.require_owned_operation(
            operation_id=operation_id,
            execution_token=execution_token,
        )

        window = self.session.scalar(
            select(HistoricalIngestionWindow)
            .where(HistoricalIngestionWindow.id == window_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        if window is None:
            raise ValueError("Historical window does not exist")

        if window.operation_id != operation.id:
            raise ValueError("Window does not belong to operation")

        if window.status != "running":
            raise ValueError("Import attempts require a running historical window")

        attempts = self.list_for_window(window_id)

        # Never create an additional attempt while another is unfinished.
        if any(attempt.status in ("pending", "running") for attempt in attempts):
            raise ValueError("Historical window already has an active attempt")

        # Only a failed previous attempt is eligible for another attempt.
        if attempts and attempts[-1].status != "failed":
            raise ValueError("Previous attempt must be failed before retrying")

        # Attempt numbering is serialized by the parent and window locks.
        attempt_number = len(attempts) + 1

        if any(
            attempt.attempt_number != number
            for number, attempt in enumerate(attempts, start=1)
        ):
            raise ValueError("Historical attempt sequence is inconsistent")

        if attempt_number > operation.max_attempts_per_window:
            raise ValueError("Historical attempt budget is exhausted")

        # Derive financial identity from persisted operation and window data.
        record = MarketDataImport(
            series_id=operation.series_id,
            timeframe=operation.timeframe,
            requested_start=window.requested_start,
            requested_end=window.requested_end,
            status="pending",
            window_id=window.id,
            attempt_number=attempt_number,
            execution_token=execution_token,
            updated_at=datetime.now(timezone.utc),
        )

        self.session.add(record)
        self.session.flush()

        return record

    def has_committed_revisions(
        self,
        import_id: int,
    ) -> bool:
        """Check whether an import has associated candle revisions."""

        # Check for financial write evidence without loading revisions.
        statement = (
            select(MarketCandleRevision.id)
            .where(MarketCandleRevision.import_id == import_id)
            .limit(1)
        )

        return self.session.scalar(statement) is not None

    def count_committed_revisions(
        self,
        import_id: int,
    ) -> int:
        """Count candle revisions associated with an import attempt."""

        statement = select(func.count(MarketCandleRevision.id)).where(
            MarketCandleRevision.import_id == import_id
        )

        count = self.session.scalar(statement)

        return int(count or 0)
