"""Worker para sa mga pending historical market-data downloads."""

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.market_data.historical_ingestion_contracts import (
    HistoricalOperationStatus,
)
from app.models.historical_ingestion_operation import (
    HistoricalIngestionOperation,
)
from app.services.historical_execution_coordinator import (
    HistoricalExecutionCoordinator,
)
from app.services.historical_ingestion_service import (
    HistoricalIngestionService,
)


class HistoricalRefreshWorker:
    """Kumukuha at nagpapatakbo ng pending ingestion operations."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        ingestion_service: HistoricalIngestionService,
        coordinator: HistoricalExecutionCoordinator,
    ) -> None:
        """Itinatago ang dependencies na kailangan ng worker."""

        self._session_factory = session_factory
        self._ingestion_service = ingestion_service
        self._coordinator = coordinator

    def get_next_pending_operation_id(self) -> int | None:
        """Hinahanap ang pinakalumang pending operation sa database."""

        with self._session_factory() as session:
            # Pending lang: hindi basta nireresume ang paused/running jobs.
            statement = (
                select(HistoricalIngestionOperation.id)
                .where(
                    HistoricalIngestionOperation.status
                    == HistoricalOperationStatus.PENDING.value
                )
                .order_by(HistoricalIngestionOperation.id.asc())
                .limit(1)
            )

            return session.scalar(statement)

    def run_once(self) -> int | None:
        """Pinapatakbo ang isang pending operation kung mayroon."""

        operation_id = self.get_next_pending_operation_id()

        if operation_id is None:
            return None

        # Phase 4 ang bahala sa lock, lease, retry, at pag-save.
        self._ingestion_service.execute_operation(
            operation_id=operation_id,
            coordinator=self._coordinator,
        )

        return operation_id
