"""Application service for economic refresh registration."""

from sqlalchemy.orm import Session, sessionmaker

from app.economic_context.provider_registry import (
    EconomicProviderRegistry,
)
from app.schemas.economic_refresh import (
    EconomicRefreshRegisteredResponse,
    EconomicRefreshRequest,
)
from app.services.economic_refresh_planning_service import (
    EconomicRefreshPlanningService,
)


class EconomicRefreshRegistrationService:
    """Namamahala sa registration ng economic refresh requests."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        registry: EconomicProviderRegistry,
    ) -> None:
        """Ihanda ang database at configured providers."""

        self._session_factory = session_factory

        self._registry = registry

    def register(
        self,
        request: EconomicRefreshRequest,
    ) -> EconomicRefreshRegisteredResponse:
        """Mag-register ng durable refresh operation."""

        if not isinstance(
            request,
            EconomicRefreshRequest,
        ):
            raise TypeError("Expected an EconomicRefreshRequest.")

        with self._session_factory.begin() as session:
            planning = EconomicRefreshPlanningService(
                session,
                self._registry,
            )

            # Atomic na ginagawa ang operation at refresh units.
            result = planning.enqueue(
                requested_start=request.requested_start,
                requested_end=request.requested_end,
            )

            response = EconomicRefreshRegisteredResponse(
                operation_id=result.operation_id,
                created=result.created,
                status=result.status,
                unit_ids=list(result.unit_ids),
            )

        # Ibalik lamang ang response pagkatapos ng successful commit.
        return response
