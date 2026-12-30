"""Ownership-protected finalization ng failed economic imports."""

from sqlalchemy.orm import Session

from app.economic_context.exceptions import (
    EconomicRefreshOwnershipError,
)
from app.economic_context.failure_policy import (
    EconomicFailurePolicy,
)
from app.models.economic_refresh import (
    EconomicImportAttempt,
    EconomicRefreshUnit,
)
from app.repositories.economic_refresh_unit_repository import (
    EconomicRefreshUnitRepository,
    ImportOutcomeCounts,
)
from app.repositories.economic_source_repository import (
    EconomicSourceRepository,
)
from app.services.economic_import_persistence_service import (
    EconomicExecutionContext,
)


class EconomicImportFailureService:
    """Namamahala sa retry, failure at provider suspension."""

    def __init__(
        self,
        session: Session,
    ) -> None:
        """Ihanda ang failure policy at required repositories."""

        self._session = session

        self._policy = EconomicFailurePolicy()

        self._units = EconomicRefreshUnitRepository(session)

        self._sources = EconomicSourceRepository(session)

    def record_failure(
        self,
        *,
        context: EconomicExecutionContext,
        error: Exception,
    ) -> tuple[
        EconomicRefreshUnit,
        EconomicImportAttempt,
    ]:
        """I-record ang failure gamit ang valid execution ownership."""

        # Hindi na puwedeng magsulat ang stale worker.
        if isinstance(
            error,
            EconomicRefreshOwnershipError,
        ):
            raise error

        with self._session.begin_nested():
            unit, attempt = self._units.require_running_attempt(
                operation_id=context.operation_id,
                unit_id=context.unit_id,
                attempt_id=context.attempt_id,
                worker_id=context.worker_id,
                lease_token=context.lease_token,
                execution_token=context.execution_token,
            )

            decision = self._policy.classify(
                error,
                attempt_number=attempt.attempt_number,
                max_attempts=unit.max_attempts,
            )

            # Durable suspension para sa provider access restrictions.
            if decision.action == "suspend":
                self._sources.set_active(
                    source_id=unit.source_id,
                    is_active=False,
                )

            retry_delay = None

            if decision.action == "retry":
                retry_delay = decision.retry_delay_seconds

            # Walang committed classified records sa failed execution.
            return self._units.finish_attempt(
                operation_id=context.operation_id,
                unit_id=context.unit_id,
                attempt_id=context.attempt_id,
                worker_id=context.worker_id,
                lease_token=context.lease_token,
                execution_token=context.execution_token,
                status="failed",
                counts=ImportOutcomeCounts(),
                failure_code=decision.failure_code,
                error_message=decision.error_message,
                retry_delay_seconds=retry_delay,
            )
