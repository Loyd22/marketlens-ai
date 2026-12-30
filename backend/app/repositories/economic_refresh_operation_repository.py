"""Persistence repository for economic refresh operations."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.economic_context.exceptions import (
    ActiveEconomicRefreshConflictError,
    EconomicRefreshOwnershipError,
    InvalidEconomicContractError,
)
from app.models.economic_refresh import (
    EconomicRefreshOperation,
    EconomicRefreshUnit,
)

ACTIVE_STATUSES = (
    "pending",
    "running",
    "retry_wait",
)


class EconomicRefreshOperationRepository:
    """Namamahala sa refresh operations at worker ownership."""

    def __init__(self, session: Session) -> None:
        """Tanggapin ang kasalukuyang database session."""

        self.session = session

    def _database_now(self) -> datetime:
        """Kunin ang aktuwal na oras mula sa PostgreSQL."""

        current_time = self.session.scalar(select(func.clock_timestamp()))

        if not isinstance(current_time, datetime):
            raise RuntimeError("Database clock could not be retrieved.")

        return current_time.astimezone(UTC)

    def _validate_requested_range(
        self,
        requested_start: datetime,
        requested_end: datetime,
    ) -> tuple[datetime, datetime]:
        """Tiyaking valid at timezone-aware ang date range."""

        if requested_start.utcoffset() is None or requested_end.utcoffset() is None:
            raise InvalidEconomicContractError(
                "Refresh timestamps must be timezone-aware."
            )

        start = requested_start.astimezone(UTC)
        end = requested_end.astimezone(UTC)

        if start >= end:
            raise InvalidEconomicContractError(
                "Refresh start must be before refresh end."
            )

        return start, end

    def _validate_lease_seconds(
        self,
        lease_seconds: int,
    ) -> None:
        """Limitahan ang pinapayagang lease duration."""

        if (
            isinstance(lease_seconds, bool)
            or not isinstance(lease_seconds, int)
            or not 1 <= lease_seconds <= 3600
        ):
            raise InvalidEconomicContractError(
                "Lease duration must be between 1 and 3600 seconds."
            )

    def get_by_id(
        self,
        operation_id: int,
    ) -> EconomicRefreshOperation | None:
        """Kunin ang refresh operation gamit ang database ID."""

        return self.session.get(
            EconomicRefreshOperation,
            operation_id,
            populate_existing=True,
        )

    def get_active(
        self,
    ) -> EconomicRefreshOperation | None:
        """Kunin ang kasalukuyang active refresh operation."""

        statement = (
            select(EconomicRefreshOperation)
            .where(EconomicRefreshOperation.status.in_(ACTIVE_STATUSES))
            .execution_options(populate_existing=True)
        )

        return self.session.scalar(statement)

    def get_latest(
        self,
    ) -> EconomicRefreshOperation | None:
        """Kunin ang pinakabagong registered economic refresh."""

        statement = (
            select(EconomicRefreshOperation)
            .order_by(EconomicRefreshOperation.id.desc())
            .limit(1)
            .execution_options(populate_existing=True)
        )

        return self.session.scalar(statement)

    def enqueue(
        self,
        *,
        requested_start: datetime,
        requested_end: datetime,
    ) -> tuple[EconomicRefreshOperation, bool]:
        """Gumawa ng pending operation nang walang duplicate."""

        start, end = self._validate_requested_range(
            requested_start,
            requested_end,
        )

        # Ang unique index ang pumipigil sa multiple active jobs.
        statement = (
            insert(EconomicRefreshOperation)
            .values(
                status="pending",
                requested_start=start,
                requested_end=end,
            )
            .on_conflict_do_nothing()
            .returning(EconomicRefreshOperation.id)
        )

        inserted_id = self.session.scalar(statement)

        if inserted_id is not None:
            operation = self.get_by_id(inserted_id)

            if operation is None:
                raise RuntimeError(
                    "Inserted economic refresh operation could not be loaded."
                )

            return operation, True

        existing = self.get_active()

        if existing is None:
            raise ActiveEconomicRefreshConflictError(
                "Active operation changed during enqueue. Retry the request."
            )

        # Huwag pagsamahin ang magkaibang requested date ranges.
        if existing.requested_start != start or existing.requested_end != end:
            raise ActiveEconomicRefreshConflictError(
                "An economic refresh operation is already "
                "active for a different date range."
            )

        return existing, False

    def claim_next(
        self,
        *,
        worker_id: str,
        lease_seconds: int,
    ) -> EconomicRefreshOperation | None:
        """Atomically kunin ang eligible operation para sa worker."""

        self._validate_lease_seconds(lease_seconds)

        if not isinstance(worker_id, str):
            raise InvalidEconomicContractError("Worker ID must be a string.")

        worker_id = worker_id.strip()

        if not worker_id or len(worker_id) > 100:
            raise InvalidEconomicContractError(
                "Worker ID must contain 1 to 100 characters."
            )

        # Dapat may unit na handa nang i-process.
        ready_unit = exists(
            select(EconomicRefreshUnit.id).where(
                EconomicRefreshUnit.operation_id == EconomicRefreshOperation.id,
                or_(
                    EconomicRefreshUnit.status == "pending",
                    and_(
                        EconomicRefreshUnit.status == "retry_wait",
                        EconomicRefreshUnit.next_retry_at <= func.clock_timestamp(),
                    ),
                ),
            )
        )

        # I-lock ang operation para isang worker lamang ang makakuha.
        statement = (
            select(EconomicRefreshOperation)
            .where(
                EconomicRefreshOperation.status.in_(("pending", "retry_wait")),
                ready_unit,
            )
            .order_by(
                EconomicRefreshOperation.created_at,
                EconomicRefreshOperation.id,
            )
            .limit(1)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )

        operation = self.session.scalar(statement)

        if operation is None:
            return None

        # Kunin ang database time pagkatapos makuha ang lock.
        now = self._database_now()

        operation.status = "running"
        operation.worker_id = worker_id
        operation.lease_token = uuid4()
        operation.lease_expires_at = now + timedelta(seconds=lease_seconds)

        # Panatilihin ang original start time sa subsequent claims.
        if operation.started_at is None:
            operation.started_at = now

        self.session.flush()

        return operation

    def _lock_owned_operation(
        self,
        *,
        operation_id: int,
        worker_id: str,
        lease_token: UUID,
    ) -> tuple[EconomicRefreshOperation, datetime]:
        """I-lock at i-validate ang kasalukuyang worker ownership."""

        statement = (
            select(EconomicRefreshOperation)
            .where(EconomicRefreshOperation.id == operation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        operation = self.session.scalar(statement)

        if operation is None:
            raise EconomicRefreshOwnershipError(
                "Economic refresh operation does not exist."
            )

        now = self._database_now()

        if (
            operation.status != "running"
            or operation.worker_id != worker_id
            or operation.lease_token != lease_token
            or operation.lease_expires_at is None
            or operation.lease_expires_at <= now
        ):
            raise EconomicRefreshOwnershipError(
                "Economic refresh worker no longer owns the operation."
            )

        return operation, now

    def require_owned(
        self,
        *,
        operation_id: int,
        worker_id: str,
        lease_token: UUID,
    ) -> EconomicRefreshOperation:
        """Tiyaking may valid lease ang worker bago magsulat."""

        operation, _ = self._lock_owned_operation(
            operation_id=operation_id,
            worker_id=worker_id,
            lease_token=lease_token,
        )

        return operation

    def renew_lease(
        self,
        *,
        operation_id: int,
        worker_id: str,
        lease_token: UUID,
        lease_seconds: int,
    ) -> EconomicRefreshOperation:
        """Palawigin ang lease ng kasalukuyang valid worker."""

        self._validate_lease_seconds(lease_seconds)

        operation, now = self._lock_owned_operation(
            operation_id=operation_id,
            worker_id=worker_id,
            lease_token=lease_token,
        )

        new_expiry = now + timedelta(seconds=lease_seconds)

        # Huwag paikliin ang existing valid lease.
        if (
            operation.lease_expires_at is None
            or new_expiry > operation.lease_expires_at
        ):
            operation.lease_expires_at = new_expiry

        self.session.flush()

        return operation

    def lock_expired(
        self,
    ) -> EconomicRefreshOperation | None:
        """Hanapin at i-lock ang expired operation para sa recovery."""

        statement = (
            select(EconomicRefreshOperation)
            .where(
                EconomicRefreshOperation.status == "running",
                EconomicRefreshOperation.lease_expires_at <= func.clock_timestamp(),
            )
            .order_by(
                EconomicRefreshOperation.lease_expires_at,
                EconomicRefreshOperation.id,
            )
            .limit(1)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )

        operation = self.session.scalar(statement)

        if operation is None:
            return None

        now = self._database_now()

        if operation.lease_expires_at is None or operation.lease_expires_at > now:
            return None

        return operation
