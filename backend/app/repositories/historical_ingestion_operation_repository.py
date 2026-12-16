from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.market_data.historical_ingestion_contracts import (
    HistoricalIngestionRequest,
    HistoricalOperationStatus,
)
from app.models.historical_ingestion_operation import (
    HistoricalIngestionOperation,
)
from app.models.historical_ingestion_window import (
    HistoricalIngestionWindow,
)
from app.models.market_data_import import MarketDataImport


class HistoricalIngestionOperationRepository:
    """Manage persisted historical operations and lifecycle transitions."""

    def __init__(self, session: Session) -> None:
        """Initialize the repository with a caller-managed session."""
        self.session = session

    def create(
        self,
        *,
        series_id: int,
        request: HistoricalIngestionRequest,
    ) -> HistoricalIngestionOperation:
        """Register a pending historical ingestion operation."""

        if not isinstance(request, HistoricalIngestionRequest):
            raise TypeError("Historical ingestion request is required")

        market_request = request.market_request

        operation = HistoricalIngestionOperation(
            series_id=series_id,
            timeframe=market_request.timeframe.value,
            requested_start=market_request.start_time,
            requested_end=market_request.end_time,
            window_days=request.window_days,
            accept_correction=request.accept_correction,
            max_attempts_per_window=request.max_attempts_per_window,
            retry_base_delay_seconds=request.retry_base_delay_seconds,
            request_delay_seconds=request.request_delay_seconds,
            retry_policy_version=request.retry_policy_version,
            status=HistoricalOperationStatus.PENDING.value,
        )

        self.session.add(operation)
        self.session.flush()

        return operation

    def get_by_id(
        self,
        operation_id: int,
    ) -> HistoricalIngestionOperation | None:
        """Retrieve an operation by its database identifier."""

        return self.session.get(
            HistoricalIngestionOperation,
            operation_id,
        )

    def list_recent(
        self,
        *,
        limit: int = 20,
    ) -> list[HistoricalIngestionOperation]:
        """Retrieve recently registered historical operations."""

        # Prevent invalid or excessively large listing requests.
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 100
        ):
            raise ValueError("Operation listing limit must be between 1 and 100")

        # Return the most recently registered operations first.
        statement = (
            select(HistoricalIngestionOperation)
            .order_by(HistoricalIngestionOperation.id.desc())
            .limit(limit)
        )

        return list(self.session.scalars(statement))

    def get_by_id_for_update(
        self,
        operation_id: int,
    ) -> HistoricalIngestionOperation | None:
        """Retrieve and lock an operation for transactional changes."""

        statement = (
            select(HistoricalIngestionOperation)
            .where(
                HistoricalIngestionOperation.id == operation_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        return self.session.scalar(statement)

    def require_owned_operation(
        self,
        *,
        operation_id: int,
        execution_token: UUID,
    ) -> HistoricalIngestionOperation:
        """Lock an operation and validate its current execution ownership."""

        operation = self.get_by_id_for_update(operation_id)

        if operation is None:
            raise ValueError("Historical operation does not exist")

        # Read the actual database clock after acquiring the row lock.
        now = self.session.scalar(select(func.clock_timestamp()))

        if operation.status != HistoricalOperationStatus.RUNNING:
            raise ValueError("Historical operation is not running")

        if operation.execution_token != execution_token:
            raise ValueError("Historical execution ownership has changed")

        if operation.lease_expires_at is None or operation.lease_expires_at <= now:
            raise ValueError("Historical execution lease has expired")

        return operation

    def mark_running(
        self,
        operation: HistoricalIngestionOperation,
        *,
        execution_token: UUID,
        lease_seconds: int = 120,
    ) -> None:
        """Start a pending or paused operation with a new ownership token."""

        self._validate_ownership_parameters(
            execution_token,
            lease_seconds,
        )

        # Reload the current database state under an exclusive row lock.
        self.session.refresh(
            operation,
            with_for_update=True,
        )

        if operation.status not in (
            HistoricalOperationStatus.PENDING,
            HistoricalOperationStatus.PAUSED,
        ):
            raise ValueError("Only pending or paused operations can be started")
            # Require a registered plan before acquiring execution ownership.
        first_window_id = self.session.scalar(
            select(HistoricalIngestionWindow.id)
            .where(HistoricalIngestionWindow.operation_id == operation.id)
            .limit(1)
        )

        if first_window_id is None:
            raise ValueError("Historical operation has no registered plan")

        now = self.session.scalar(select(func.clock_timestamp()))

        operation.status = HistoricalOperationStatus.RUNNING.value
        operation.execution_token = execution_token
        operation.lease_expires_at = now + timedelta(
            seconds=lease_seconds,
        )
        operation.heartbeat_at = now
        operation.updated_at = now
        operation.error_message = None

        # Preserve the original execution start when resuming.
        if operation.started_at is None:
            operation.started_at = now

        self.session.flush()

    def recover_expired_operation(
        self,
        *,
        operation_id: int,
        execution_token: UUID,
        lease_seconds: int = 120,
    ) -> HistoricalIngestionOperation:
        """Replace expired historical execution ownership safely."""

        # Validate the replacement token and lease configuration.
        self._validate_ownership_parameters(
            execution_token,
            lease_seconds,
        )

        # Lock the operation before inspecting its ownership.
        operation = self.get_by_id_for_update(operation_id)

        if operation is None:
            raise ValueError("Historical operation does not exist")

        # Recovery applies only to interrupted running operations.
        if operation.status != HistoricalOperationStatus.RUNNING:
            raise ValueError("Only running historical operations can be recovered")

        # Reject inconsistent ownership metadata.
        if operation.execution_token is None or operation.lease_expires_at is None:
            raise ValueError("Running operation has incomplete ownership metadata")

        # Use the database clock after acquiring the operation lock.
        now = self.session.scalar(select(func.clock_timestamp()))

        # Never replace an executor that still has a valid lease.
        if operation.lease_expires_at > now:
            raise ValueError("Historical execution lease has not expired")

        # Recovery must establish a new execution generation.
        if operation.execution_token == execution_token:
            raise ValueError("Recovery requires a new execution token")

        # Replace only the operation's execution ownership.
        operation.execution_token = execution_token

        operation.lease_expires_at = now + timedelta(
            seconds=lease_seconds,
        )

        operation.heartbeat_at = now
        operation.updated_at = now

        # Preserve the original operation and historical attempt metadata.
        self.session.flush()

        return operation

    def renew_lease(
        self,
        *,
        operation_id: int,
        execution_token: UUID,
        lease_seconds: int = 120,
    ) -> None:
        """Extend the lease of a currently authorized executor."""

        self._validate_ownership_parameters(
            execution_token,
            lease_seconds,
        )

        operation = self.require_owned_operation(
            operation_id=operation_id,
            execution_token=execution_token,
        )

        now = self.session.scalar(select(func.clock_timestamp()))

        # Recheck expiration before extending the lease.
        if operation.lease_expires_at <= now:
            raise ValueError("Historical execution lease has expired")

        operation.heartbeat_at = now
        operation.lease_expires_at = max(
            operation.lease_expires_at,
            now + timedelta(seconds=lease_seconds),
        )
        operation.updated_at = now

        self.session.flush()

    def stop(
        self,
        *,
        operation_id: int,
        execution_token: UUID,
        status: HistoricalOperationStatus,
        reason: str | None = None,
    ) -> HistoricalIngestionOperation:
        """Stop an owned operation after validating its window outcomes."""

        status = HistoricalOperationStatus(status)

        allowed = {
            HistoricalOperationStatus.PAUSED,
            HistoricalOperationStatus.COMPLETED,
            HistoricalOperationStatus.PARTIAL,
            HistoricalOperationStatus.FAILED,
        }

        if status not in allowed:
            raise ValueError("Invalid stopped operation status")

        if status == HistoricalOperationStatus.COMPLETED:
            if reason is not None:
                raise ValueError("Completed operation cannot contain a reason")
        elif not isinstance(reason, str) or not reason.strip():
            raise ValueError("Operation stop reason is required")

        operation = self.require_owned_operation(
            operation_id=operation_id,
            execution_token=execution_token,
        )

        # Prevent stopping while any associated attempt remains unfinished.
        active_import_id = self.session.scalar(
            select(MarketDataImport.id)
            .join(
                HistoricalIngestionWindow,
                MarketDataImport.window_id == HistoricalIngestionWindow.id,
            )
            .where(
                HistoricalIngestionWindow.operation_id == operation.id,
                MarketDataImport.status.in_(("pending", "running")),
            )
            .limit(1)
        )

        if active_import_id is not None:
            raise ValueError("Operation contains an unresolved active import")

        # The operation lock must also protect all window mutations.
        statuses = list(
            self.session.scalars(
                select(HistoricalIngestionWindow.status).where(
                    HistoricalIngestionWindow.operation_id == operation.id
                )
            )
        )

        self._validate_stop_status(status, statuses)

        now = self.session.scalar(select(func.clock_timestamp()))

        operation.status = status.value
        operation.error_message = reason.strip() if reason is not None else None

        # Release operation ownership when execution stops.
        operation.execution_token = None
        operation.lease_expires_at = None
        operation.updated_at = now

        operation.finished_at = (
            None if status == HistoricalOperationStatus.PAUSED else now
        )

        self.session.flush()

        return operation

    @staticmethod
    def _validate_ownership_parameters(
        execution_token: UUID,
        lease_seconds: int,
    ) -> None:
        """Reject invalid ownership tokens and lease durations."""

        if not isinstance(execution_token, UUID) or execution_token.int == 0:
            raise ValueError("A non-nil execution UUID is required")

        if (
            isinstance(lease_seconds, bool)
            or not isinstance(lease_seconds, int)
            or not 1 <= lease_seconds <= 3600
        ):
            raise ValueError("Lease duration must be between 1 and 3600 seconds")

    @staticmethod
    def _validate_stop_status(
        status: HistoricalOperationStatus,
        statuses: list[str],
    ) -> None:
        """Ensure a stopped operation agrees with its logical window states."""

        if not statuses:
            raise ValueError("Operation has no registered windows")

        if "running" in statuses:
            raise ValueError("Operation contains unresolved running windows")

        pending = statuses.count("pending")
        retry_wait = statuses.count("retry_wait")
        completed = statuses.count("completed")
        failed = statuses.count("failed")

        remaining = pending + retry_wait

        # Paused operations must have remaining work.
        if status == HistoricalOperationStatus.PAUSED:
            if remaining == 0:
                raise ValueError("Paused operation requires remaining work")
            return

        if retry_wait:
            raise ValueError("Terminal operation cannot retain scheduled retries")

        if remaining:
            if status != HistoricalOperationStatus.FAILED:
                raise ValueError("Only a fatal failure may retain pending windows")
            return

        # Derive the required status when all windows are terminal.
        if completed == len(statuses):
            expected = HistoricalOperationStatus.COMPLETED
        elif completed == 0 and failed > 0:
            expected = HistoricalOperationStatus.FAILED
        else:
            expected = HistoricalOperationStatus.PARTIAL

        if status != expected:
            raise ValueError(
                f"Window outcomes require operation status {expected.value}"
            )

    def find_overlapping_active_operation(
        self,
        *,
        series_id: int,
        timeframe: str,
        requested_start: datetime,
        requested_end: datetime,
    ) -> HistoricalIngestionOperation | None:
        """Hinahanap ang active operation na nag-o-overlap sa request."""

        # Active ang pending, running, at paused operations.
        active_statuses = (
            HistoricalOperationStatus.PENDING.value,
            HistoricalOperationStatus.RUNNING.value,
            HistoricalOperationStatus.PAUSED.value,
        )

        # May overlap kapag nagtatagpo ang dalawang date interval.
        statement = (
            select(HistoricalIngestionOperation)
            .where(
                HistoricalIngestionOperation.series_id == series_id,
                HistoricalIngestionOperation.timeframe == timeframe,
                HistoricalIngestionOperation.status.in_(active_statuses),
                HistoricalIngestionOperation.requested_start < requested_end,
                HistoricalIngestionOperation.requested_end > requested_start,
            )
            .order_by(HistoricalIngestionOperation.id.asc())
            .limit(1)
        )

        # None ang resulta kapag walang conflict.
        return self.session.scalar(statement)

    def find_latest_active_operation(
        self,
        *,
        series_id: int,
        timeframe: str,
    ) -> HistoricalIngestionOperation | None:
        """Hinahanap ang pinakabagong active historical operation."""

        # Kasama ang paused para hindi mawala ang job na kailangan ng review.
        active_statuses = (
            HistoricalOperationStatus.PENDING.value,
            HistoricalOperationStatus.RUNNING.value,
            HistoricalOperationStatus.PAUSED.value,
        )

        # Pinipili lang ang operation para sa napiling series at timeframe.
        statement = (
            select(HistoricalIngestionOperation)
            .where(
                HistoricalIngestionOperation.series_id == series_id,
                HistoricalIngestionOperation.timeframe == timeframe,
                HistoricalIngestionOperation.status.in_(active_statuses),
            )
            .order_by(HistoricalIngestionOperation.id.desc())
            .limit(1)
        )

        # None kapag walang active operation na nakita.
        return self.session.scalar(statement)
