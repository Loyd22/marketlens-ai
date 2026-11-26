from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.market_data_import import MarketDataImport


class MarketDataImportRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_by_id(
        self,
        import_id: int,
    ) -> MarketDataImport | None:
        return self.session.get(MarketDataImport, import_id)

    def create(
        self,
        *,
        series_id: int,
        timeframe: str,
        requested_start: datetime,
        requested_end: datetime,
    ) -> MarketDataImport:
        for value in (requested_start, requested_end):
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError("Import timestamps must be timezone-aware")

        if requested_start >= requested_end:
            raise ValueError("requested_start must be earlier than requested_end")

        record = MarketDataImport(
            series_id=series_id,
            timeframe=timeframe,
            requested_start=requested_start,
            requested_end=requested_end,
            status="pending",
        )

        self.session.add(record)
        self.session.flush()

        return record

    def mark_running(
        self,
        record: MarketDataImport,
    ) -> None:
        if record.status != "pending":
            raise ValueError("Only pending imports can be started")

        record.status = "running"
        record.heartbeat_at = datetime.now(timezone.utc)

        self.session.flush()

    def mark_completed(
        self,
        record: MarketDataImport,
    ) -> None:
        if record.status != "running":
            raise ValueError("Only running imports can be completed")

        record.status = "completed"
        self.session.flush()

    def mark_failed(
        self,
        record: MarketDataImport,
        *,
        error_message: str,
    ) -> None:
        if record.status not in ("pending", "running"):
            raise ValueError("Only active imports can be marked as failed")

        if not error_message.strip():
            raise ValueError("Failure reason is required")

        record.status = "failed"
        record.error_message = error_message

        self.session.flush()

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

        # Lock and refresh the row to protect against concurrent updates.
        self.session.refresh(record, with_for_update=True)

        if record.status != "running":
            raise ValueError("Only running imports can record checkpoints")

        if not (
            record.requested_start <= last_committed_open_time < record.requested_end
        ):
            raise ValueError("Checkpoint falls outside the requested range")

        previous = record.last_committed_open_time

        if previous is not None and last_committed_open_time < previous:
            raise ValueError("Import checkpoint cannot move backward")

        record.last_committed_open_time = last_committed_open_time
        record.heartbeat_at = datetime.now(timezone.utc)

        self.session.flush()

    def mark_partial(
        self,
        record: MarketDataImport,
        *,
        reason: str,
    ) -> None:
        """Record an import that stopped without full coverage."""
        if not reason.strip():
            raise ValueError("Partial import reason is required")

        self.session.refresh(record, with_for_update=True)

        if record.status != "running":
            raise ValueError("Only running imports can become partial")

        record.status = "partial"
        record.error_message = reason.strip()

        self.session.flush()
