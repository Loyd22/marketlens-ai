"""Unit tests para sa historical refresh worker."""

from unittest.mock import MagicMock

from app.services.historical_refresh_worker import (
    HistoricalRefreshWorker,
)


def make_worker(
    operation_id: int | None,
) -> tuple[HistoricalRefreshWorker, MagicMock]:
    """Gumagawa ng test worker nang walang totoong database o provider."""

    session_factory = MagicMock()
    session = session_factory.return_value.__enter__.return_value
    session.scalar.return_value = operation_id

    ingestion_service = MagicMock()
    coordinator = MagicMock()

    worker = HistoricalRefreshWorker(
        session_factory=session_factory,
        ingestion_service=ingestion_service,
        coordinator=coordinator,
    )

    return worker, ingestion_service


def test_pending_operation_is_executed_once() -> None:
    """Tinitiyak na isang pending operation ang ipinapasa sa executor."""

    worker, ingestion_service = make_worker(42)

    result = worker.run_once()

    assert result == 42
    ingestion_service.execute_operation.assert_called_once()


def test_no_pending_operation_does_not_execute() -> None:
    """Hindi dapat tumawag ng executor kapag walang pending job."""

    worker, ingestion_service = make_worker(None)

    result = worker.run_once()

    assert result is None
    ingestion_service.execute_operation.assert_not_called()
