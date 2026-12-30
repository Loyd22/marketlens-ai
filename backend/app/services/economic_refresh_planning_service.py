"""Planning at enqueue ng economic refresh operations."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.economic_context.exceptions import (
    EconomicDataConflictError,
    EconomicRefreshUnavailableError,
    InvalidEconomicContractError,
)
from app.economic_context.provider_contracts import (
    EconomicProviderCapability,
)
from app.economic_context.provider_registry import (
    EconomicProviderRegistry,
)
from app.repositories.economic_refresh_operation_repository import (
    EconomicRefreshOperationRepository,
)
from app.repositories.economic_refresh_unit_repository import (
    EconomicRefreshUnitRepository,
)
from app.services.economic_source_initialization_service import (
    EconomicSourceInitializationService,
)

MAX_REFRESH_WINDOW = timedelta(days=366)

DEFAULT_MAX_ATTEMPTS = 3

CAPABILITY_ORDER = (
    EconomicProviderCapability.CALENDAR,
    EconomicProviderCapability.OBSERVATIONS,
    EconomicProviderCapability.NEWS,
)


@dataclass(frozen=True, slots=True)
class EconomicRefreshUnitPlan:
    """Naglalaman ng planned provider retrieval task."""

    source_id: int
    provider_code: str
    capability: EconomicProviderCapability
    requested_start: datetime
    requested_end: datetime
    max_attempts: int = DEFAULT_MAX_ATTEMPTS


@dataclass(frozen=True, slots=True)
class EconomicRefreshEnqueueResult:
    """Naglalaman ng resulta ng refresh enqueue request."""

    operation_id: int
    created: bool
    status: str
    unit_ids: tuple[int, ...]


class EconomicRefreshPlanningService:
    """Namamahala sa planning at creation ng economic refresh jobs."""

    def __init__(
        self,
        session: Session,
        registry: EconomicProviderRegistry,
    ) -> None:
        """Ihanda ang repositories at provider availability service."""

        self._session = session
        self._registry = registry

        self._operations = EconomicRefreshOperationRepository(session)

        self._units = EconomicRefreshUnitRepository(session)

        self._sources = EconomicSourceInitializationService(
            session,
            registry,
        )

    @staticmethod
    def _validate_range(
        requested_start: datetime,
        requested_end: datetime,
    ) -> tuple[datetime, datetime]:
        """I-validate at i-normalize ang requested refresh period."""

        for value in (requested_start, requested_end):
            if not isinstance(value, datetime) or value.utcoffset() is None:
                raise InvalidEconomicContractError(
                    "Economic refresh requires timezone-aware timestamps."
                )

        start = requested_start.astimezone(UTC)
        end = requested_end.astimezone(UTC)

        if start >= end:
            raise InvalidEconomicContractError(
                "Refresh start must be before refresh end."
            )

        if end - start > MAX_REFRESH_WINDOW:
            raise InvalidEconomicContractError(
                "Economic refresh cannot exceed 366 days."
            )

        return start, end

    def build_plan(
        self,
        *,
        requested_start: datetime,
        requested_end: datetime,
        as_of: datetime,
    ) -> tuple[EconomicRefreshUnitPlan, ...]:
        """Gumawa ng deterministic plan mula sa available providers."""

        start, end = self._validate_range(
            requested_start,
            requested_end,
        )

        if not isinstance(as_of, datetime) or as_of.utcoffset() is None:
            raise InvalidEconomicContractError(
                "Planning reference time must be timezone-aware."
            )

        as_of = as_of.astimezone(UTC)

        sources = self._sources.list_available_sources()

        if not sources:
            raise EconomicRefreshUnavailableError(
                "No economic providers are currently available."
            )

        plans: list[EconomicRefreshUnitPlan] = []

        # Deterministic ang provider at capability ordering.
        for source in sources:
            provider = self._registry.get(source.code)

            for capability in CAPABILITY_ORDER:
                if capability not in provider.capabilities:
                    continue

                unit_end = end

                # Calendar lamang ang puwedeng sumaklaw sa future.
                if capability != EconomicProviderCapability.CALENDAR:
                    unit_end = min(end, as_of)

                # Huwag gumawa ng empty o future-only historical task.
                if start >= unit_end:
                    continue

                plans.append(
                    EconomicRefreshUnitPlan(
                        source_id=source.id,
                        provider_code=source.code,
                        capability=capability,
                        requested_start=start,
                        requested_end=unit_end,
                    )
                )

        if not plans:
            raise InvalidEconomicContractError(
                "No eligible economic refresh units could be planned."
            )

        return tuple(plans)

    def enqueue(
        self,
        *,
        requested_start: datetime,
        requested_end: datetime,
    ) -> EconomicRefreshEnqueueResult:
        """Gumawa ng operation at units sa atomic transaction scope."""

        start, end = self._validate_range(
            requested_start,
            requested_end,
        )

        # Savepoint para walang maiiwang operation na walang units.
        with self._session.begin_nested():
            operation, created = self._operations.enqueue(
                requested_start=start,
                requested_end=end,
            )

            if not created:
                # Panatilihin ang original plan ng existing operation.
                existing_units = self._units.list_units(operation.id)

                if not existing_units:
                    raise EconomicDataConflictError(
                        "Existing refresh operation has no work units."
                    )

                return EconomicRefreshEnqueueResult(
                    operation_id=operation.id,
                    created=False,
                    status=operation.status,
                    unit_ids=tuple(unit.id for unit in existing_units),
                )

            # Gamitin ang database-generated creation timestamp.
            plans = self.build_plan(
                requested_start=start,
                requested_end=end,
                as_of=operation.created_at,
            )

            unit_ids: list[int] = []

            for plan in plans:
                unit, _ = self._units.add_unit(
                    operation_id=operation.id,
                    source_id=plan.source_id,
                    capability=plan.capability.value,
                    requested_start=plan.requested_start,
                    requested_end=plan.requested_end,
                    max_attempts=plan.max_attempts,
                )

                unit_ids.append(unit.id)

            return EconomicRefreshEnqueueResult(
                operation_id=operation.id,
                created=True,
                status=operation.status,
                unit_ids=tuple(unit_ids),
            )
