"""Recovery and finalization of economic refresh operations."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.economic_context.exceptions import (
    EconomicDataConflictError,
    InvalidEconomicContractError,
)
from app.models.economic_context import (
    EconomicEventVersion,
    EconomicNewsArticle,
    EconomicObservationVersion,
)
from app.models.economic_refresh import (
    EconomicImportAttempt,
    EconomicRefreshOperation,
    EconomicRefreshUnit,
)
from app.repositories.economic_refresh_operation_repository import (
    EconomicRefreshOperationRepository,
)


class EconomicRefreshLifecycleRepository:
    """Namamahala sa recovery at final state ng refresh operation."""

    def __init__(self, session: Session) -> None:
        """Tanggapin ang database session at operation repository."""

        self.session = session
        self.operations = EconomicRefreshOperationRepository(session)

    def _database_now(self) -> datetime:
        """Kunin ang aktuwal na oras mula sa PostgreSQL."""

        current_time = self.session.scalar(select(func.clock_timestamp()))

        if not isinstance(current_time, datetime):
            raise RuntimeError("Database clock could not be retrieved.")

        return current_time.astimezone(UTC)

    def _lock_units(
        self,
        operation_id: int,
    ) -> list[EconomicRefreshUnit]:
        """I-lock ang lahat ng units ng isang operation."""

        statement = (
            select(EconomicRefreshUnit)
            .where(EconomicRefreshUnit.operation_id == operation_id)
            .order_by(EconomicRefreshUnit.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        units = list(self.session.scalars(statement).all())

        if not units:
            raise EconomicDataConflictError("Refresh operation has no work units.")

        return units

    def _lock_running_attempts(
        self,
        units: list[EconomicRefreshUnit],
    ) -> list[EconomicImportAttempt]:
        """I-lock ang lahat ng unfinished import attempts."""

        statement = (
            select(EconomicImportAttempt)
            .where(
                EconomicImportAttempt.unit_id.in_([unit.id for unit in units]),
                EconomicImportAttempt.status == "running",
            )
            .order_by(
                EconomicImportAttempt.unit_id,
                EconomicImportAttempt.id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        return list(self.session.scalars(statement).all())

    def _release_ownership(
        self,
        operation: EconomicRefreshOperation,
    ) -> None:
        """Alisin ang worker ownership sa operation."""

        operation.worker_id = None
        operation.lease_token = None
        operation.lease_expires_at = None

    def _settle_operation(
        self,
        operation: EconomicRefreshOperation,
        units: list[EconomicRefreshUnit],
        *,
        now: datetime,
        force_release: bool = False,
    ) -> EconomicRefreshOperation:
        """Tukuyin ang next state gamit ang lahat ng unit results."""

        if any(unit.status == "running" for unit in units):
            raise EconomicDataConflictError(
                "Cannot settle an operation with running units."
            )

        unfinished = [
            unit
            for unit in units
            if unit.status
            in {
                "pending",
                "retry_wait",
            }
        ]

        if unfinished:
            ready = any(
                unit.status == "pending"
                or (
                    unit.status == "retry_wait"
                    and unit.next_retry_at is not None
                    and unit.next_retry_at <= now
                )
                for unit in unfinished
            )

            # Panatilihin ang worker kung may ready work pa.
            if ready and not force_release:
                return operation

            # I-release ang worker habang naghihintay ng retry.
            operation.status = "retry_wait"
            operation.completed_at = None

            self._release_ownership(operation)

            return operation

        statuses = {unit.status for unit in units}

        if not statuses.issubset({"completed", "partial", "failed"}):
            raise EconomicDataConflictError("Unknown terminal refresh unit status.")

        # Tukuyin ang overall terminal result.
        if statuses == {"completed"}:
            operation.status = "completed"

        elif statuses == {"failed"}:
            operation.status = "failed"

        else:
            operation.status = "partial"

        operation.completed_at = now

        self._release_ownership(operation)

        return operation

    def settle_owned(
        self,
        *,
        operation_id: int,
        worker_id: str,
        lease_token: UUID,
    ) -> EconomicRefreshOperation:
        """I-finalize o i-release ang kasalukuyang owned operation."""

        operation = self.operations.require_owned(
            operation_id=operation_id,
            worker_id=worker_id,
            lease_token=lease_token,
        )

        units = self._lock_units(operation_id)

        attempts = self._lock_running_attempts(units)

        if attempts:
            raise EconomicDataConflictError(
                "Cannot settle an operation with running attempts."
            )

        # I-check muli ang ownership bago baguhin ang operation.
        self.operations.require_owned(
            operation_id=operation_id,
            worker_id=worker_id,
            lease_token=lease_token,
        )

        operation = self._settle_operation(
            operation,
            units,
            now=self._database_now(),
        )

        self.session.flush()

        return operation

    def _assert_abandoned_attempt_is_clean(
        self,
        attempt: EconomicImportAttempt,
    ) -> None:
        """Pigilan ang recovery kung may inconsistent committed data."""

        counters = (
            attempt.received_count,
            attempt.inserted_count,
            attempt.duplicate_count,
            attempt.revision_count,
            attempt.rejected_count,
            attempt.conflict_count,
        )

        if any(counters):
            raise EconomicDataConflictError(
                "Running attempt contains unexpected finalized counters."
            )

        # Dapat walang committed evidence mula sa unfinished attempt.
        models = (
            EconomicEventVersion,
            EconomicObservationVersion,
            EconomicNewsArticle,
        )

        for model in models:
            existing_id = self.session.scalar(
                select(model.id).where(model.import_attempt_id == attempt.id).limit(1)
            )

            if existing_id is not None:
                raise EconomicDataConflictError(
                    "Abandoned attempt contains committed evidence. "
                    "Manual investigation is required."
                )

    def recover_expired(
        self,
        *,
        retry_delay_seconds: int = 30,
    ) -> EconomicRefreshOperation | None:
        """I-recover ang operation na expired na ang worker lease."""

        if type(retry_delay_seconds) is not int or not 1 <= retry_delay_seconds <= 3600:
            raise InvalidEconomicContractError(
                "Recovery retry delay must be between 1 and 3600 seconds."
            )

        operation = self.operations.lock_expired()

        if operation is None:
            return None

        units = self._lock_units(operation.id)

        attempts = self._lock_running_attempts(units)

        attempts_by_unit = {attempt.unit_id: attempt for attempt in attempts}

        running_unit_ids = {unit.id for unit in units if unit.status == "running"}

        # Dapat magkatugma ang running units at running attempts.
        if (
            len(attempts_by_unit) != len(attempts)
            or set(attempts_by_unit) != running_unit_ids
        ):
            raise EconomicDataConflictError(
                "Inconsistent running units and import attempts."
            )

        # I-validate muna ang lahat bago magbago ng state.
        for attempt in attempts:
            self._assert_abandoned_attempt_is_clean(attempt)

        now = self._database_now()

        for unit in units:
            if unit.status != "running":
                continue

            attempt = attempts_by_unit[unit.id]

            # Panatilihin ang abandoned execution bilang failed.
            attempt.status = "failed"
            attempt.failure_code = "worker_lease_expired"
            attempt.error_message = (
                "Worker lease expired before the import attempt could be finalized."
            )
            attempt.completed_at = now

            # Mag-retry lamang kung may remaining attempts pa.
            if attempt.attempt_number < unit.max_attempts:
                unit.status = "retry_wait"
                unit.next_retry_at = now + timedelta(seconds=retry_delay_seconds)

            else:
                unit.status = "failed"
                unit.next_retry_at = None

        # Palaging i-release ang expired worker ownership.
        operation = self._settle_operation(
            operation,
            units,
            now=now,
            force_release=True,
        )

        self.session.flush()

        return operation
