from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.market_data.historical_ingestion_contracts import (
    HistoricalWindowPlan,
    HistoricalWindowStatus,
)
from app.models.historical_ingestion_operation import (
    HistoricalIngestionOperation,
)
from app.models.historical_ingestion_window import (
    HistoricalIngestionWindow,
)
from app.models.market_data_import import MarketDataImport
from app.repositories.historical_ingestion_operation_repository import (
    HistoricalIngestionOperationRepository,
)


class HistoricalIngestionWindowRepository:
    """Manage historical interval registration and lifecycle transitions."""

    def __init__(self, session: Session) -> None:
        """Initialize window persistence with the caller's session."""

        self.session = session

        self.operation_repository = HistoricalIngestionOperationRepository(session)

    def register_plan(
        self,
        *,
        operation: HistoricalIngestionOperation,
        plans: Sequence[HistoricalWindowPlan],
    ) -> list[HistoricalIngestionWindow]:
        """Register a complete, contiguous historical window plan."""

        plans = tuple(plans)

        self.session.refresh(
            operation,
            with_for_update=True,
        )

        if operation.status != "pending":
            raise ValueError("Only pending operations can register windows")

        existing = self.session.scalar(
            select(HistoricalIngestionWindow.id)
            .where(HistoricalIngestionWindow.operation_id == operation.id)
            .limit(1)
        )

        if existing is not None:
            raise ValueError("Historical window plan already exists")

        self._validate_plan(operation, plans)

        windows = [
            HistoricalIngestionWindow(
                operation_id=operation.id,
                window_number=plan.window_number,
                requested_start=plan.market_request.start_time,
                requested_end=plan.market_request.end_time,
                status=HistoricalWindowStatus.PENDING.value,
            )
            for plan in plans
        ]

        # Persist all validated windows in the caller's transaction.
        self.session.add_all(windows)
        self.session.flush()

        return windows

    def _validate_plan(
        self,
        operation: HistoricalIngestionOperation,
        plans: Sequence[HistoricalWindowPlan],
    ) -> None:
        """Validate complete coverage of the requested planning interval."""

        if not plans:
            raise ValueError("Historical window plan cannot be empty")

        expected_start = operation.requested_start
        maximum_duration = timedelta(
            days=operation.window_days,
        )

        series = operation.series

        for number, plan in enumerate(plans, start=1):
            if not isinstance(plan, HistoricalWindowPlan):
                raise TypeError("Invalid historical window plan")

            request = plan.market_request

            if plan.window_number != number:
                raise ValueError("Window numbers must be contiguous")

            if request.start_time != expected_start:
                raise ValueError("Historical windows must be contiguous and ordered")

            if request.end_time > operation.requested_end:
                raise ValueError("Window exceeds operation range")

            if plan.duration > maximum_duration:
                raise ValueError("Window exceeds configured operation duration")

            # Preserve the registered financial identity.
            if (
                request.timeframe.value != operation.timeframe
                or request.instrument != series.instrument.symbol
                or request.feed_code != series.feed_code
                or request.quote_type.value != series.quote_type
            ):
                raise ValueError("Window financial identity does not match operation")

            expected_start = request.end_time

        if expected_start != operation.requested_end:
            raise ValueError("Window plan does not reach the operation end")

    def get_by_id(
        self,
        window_id: int,
    ) -> HistoricalIngestionWindow | None:
        """Retrieve a historical window by identifier."""

        return self.session.get(
            HistoricalIngestionWindow,
            window_id,
        )

    def get_by_id_for_update(
        self,
        window_id: int,
    ) -> HistoricalIngestionWindow | None:
        """Retrieve and lock a historical window."""

        statement = (
            select(HistoricalIngestionWindow)
            .where(
                HistoricalIngestionWindow.id == window_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        return self.session.scalar(statement)

    def list_for_operation(
        self,
        operation_id: int,
    ) -> list[HistoricalIngestionWindow]:
        """Retrieve all planned windows in deterministic sequence order."""

        statement = (
            select(HistoricalIngestionWindow)
            .where(HistoricalIngestionWindow.operation_id == operation_id)
            .order_by(HistoricalIngestionWindow.window_number)
            .execution_options(populate_existing=True)
        )

        return list(self.session.scalars(statement))

    def _require_owned_window(
        self,
        *,
        operation_id: int,
        window_id: int,
        execution_token: UUID,
    ) -> HistoricalIngestionWindow:
        """Validate parent ownership before locking a historical window."""

        self.operation_repository.require_owned_operation(
            operation_id=operation_id,
            execution_token=execution_token,
        )

        window = self.get_by_id_for_update(window_id)

        if window is None:
            raise ValueError("Historical window does not exist")

        if window.operation_id != operation_id:
            raise ValueError("Historical window does not belong to operation")

        return window

    def mark_running(
        self,
        *,
        operation_id: int,
        window_id: int,
        execution_token: UUID,
    ) -> HistoricalIngestionWindow:
        """Start the next eligible pending or retry-wait window."""

        window = self._require_owned_window(
            operation_id=operation_id,
            window_id=window_id,
            execution_token=execution_token,
        )

        if window.status not in ("pending", "retry_wait"):
            raise ValueError("Historical window is not eligible to start")

        now = self.session.scalar(select(func.clock_timestamp()))

        if window.status == "retry_wait" and window.next_retry_at > now:
            raise ValueError("Historical retry is not yet eligible")

        # Resolve earlier unfinished windows before starting later windows.
        next_window_id = self.session.scalar(
            select(HistoricalIngestionWindow.id)
            .where(
                HistoricalIngestionWindow.operation_id == operation_id,
                HistoricalIngestionWindow.status.in_(
                    ("pending", "running", "retry_wait")
                ),
            )
            .order_by(HistoricalIngestionWindow.window_number)
            .limit(1)
        )

        if next_window_id != window.id:
            raise ValueError("Historical windows must execute in sequence")

        # Protect the sequential active-window policy.
        other_active = self.session.scalar(
            select(HistoricalIngestionWindow.id)
            .where(
                HistoricalIngestionWindow.operation_id == operation_id,
                HistoricalIngestionWindow.id != window.id,
                HistoricalIngestionWindow.status.in_(("running", "retry_wait")),
            )
            .limit(1)
        )

        if other_active is not None:
            raise ValueError("Another historical window is active")

        window.status = HistoricalWindowStatus.RUNNING.value
        window.next_retry_at = None
        window.error_message = None
        window.updated_at = now

        if window.started_at is None:
            window.started_at = now

        self.session.flush()

        return window

    def finalize(
        self,
        *,
        operation_id: int,
        window_id: int,
        execution_token: UUID,
        status: HistoricalWindowStatus,
        reason: str | None = None,
        next_retry_at: datetime | None = None,
    ) -> HistoricalIngestionWindow:
        """Resolve a running window using its latest durable import attempt."""

        status = HistoricalWindowStatus(status)

        allowed = {
            HistoricalWindowStatus.COMPLETED,
            HistoricalWindowStatus.PARTIAL,
            HistoricalWindowStatus.FAILED,
            HistoricalWindowStatus.RETRY_WAIT,
        }

        if status not in allowed:
            raise ValueError("Invalid historical window outcome")

        window = self._require_owned_window(
            operation_id=operation_id,
            window_id=window_id,
            execution_token=execution_token,
        )

        if window.status != HistoricalWindowStatus.RUNNING:
            raise ValueError("Only running windows can be finalized")

        # Lock the latest durable attempt after the operation and window.
        attempt = self.session.scalar(
            select(MarketDataImport)
            .where(
                MarketDataImport.window_id == window.id,
            )
            .order_by(MarketDataImport.attempt_number.desc())
            .limit(1)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        if attempt is None:
            raise ValueError("Historical window has no import attempt")

        expected_attempt_status = (
            "failed" if status == HistoricalWindowStatus.RETRY_WAIT else status.value
        )

        if attempt.status != expected_attempt_status:
            raise ValueError("Window outcome does not match durable import outcome")

        if status == HistoricalWindowStatus.COMPLETED:
            if reason is not None:
                raise ValueError("Completed window cannot contain a reason")
        elif not isinstance(reason, str) or not reason.strip():
            raise ValueError("Window outcome reason is required")

        now = self.session.scalar(select(func.clock_timestamp()))

        if status == HistoricalWindowStatus.RETRY_WAIT:
            if next_retry_at is None:
                raise ValueError("Retry schedule is required")

            if next_retry_at.tzinfo is None or next_retry_at.utcoffset() is None:
                raise ValueError("Retry schedule must be timezone-aware")

            next_retry_at = next_retry_at.astimezone(timezone.utc)

            if next_retry_at <= now:
                raise ValueError("Retry schedule must be in the future")

            if attempt.attempt_number >= window.operation.max_attempts_per_window:
                raise ValueError("Historical retry budget is exhausted")

        elif next_retry_at is not None:
            raise ValueError("Terminal window cannot retain a retry schedule")

        window.status = status.value
        window.error_message = reason.strip() if reason is not None else None
        window.next_retry_at = next_retry_at
        window.updated_at = now

        window.finished_at = (
            None if status == HistoricalWindowStatus.RETRY_WAIT else now
        )

        self.session.flush()

        return window
