"""Tests for the read-only historical ingestion status endpoint."""

from fastapi.testclient import TestClient

from app.api.historical_operation_routes import get_progress_repository
from app.main import app
from app.market_data.historical_ingestion_contracts import (
    HistoricalOperationProgress,
    HistoricalOperationStatus,
    HistoricalProcessingStatistics,
)
from app.repositories.historical_ingestion_progress_repository import (
    HistoricalOperationSnapshot,
)


class StubProgressRepository:
    """Return a predetermined operation snapshot without database access."""

    def __init__(
        self,
        snapshot: HistoricalOperationSnapshot | None,
    ) -> None:
        """Store the outcome that this test repository should return."""
        self.snapshot = snapshot

    def get_snapshot(
        self,
        operation_id: int,
    ) -> HistoricalOperationSnapshot | None:
        """Return the snapshot only for its matching operation ID."""
        if self.snapshot is None:
            return None

        if self.snapshot.operation_id != operation_id:
            return None

        return self.snapshot


def test_existing_operation_returns_persisted_progress() -> None:
    """Expose operation progress without returning raw diagnostic messages."""
    snapshot = HistoricalOperationSnapshot(
        operation_id=42,
        series_id=7,
        status=HistoricalOperationStatus.RUNNING,
        progress=HistoricalOperationProgress(
            total_windows=2,
            completed_windows=1,
            running_windows=1,
        ),
        statistics=HistoricalProcessingStatistics(
            received_count=100,
            inserted_count=95,
            duplicate_count=5,
        ),
    )

    app.dependency_overrides[get_progress_repository] = lambda: StubProgressRepository(
        snapshot
    )

    try:
        with TestClient(app) as client:
            response = client.get("/api/v1/market-data/ingestion-operations/42")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()

    assert payload["operation_id"] == 42
    assert payload["series_id"] == 7
    assert payload["status"] == "running"
    assert payload["progress"]["total"] == 2
    assert payload["progress"]["completed"] == 1
    assert payload["progress"]["progress_percentage"] == 50.0
    assert payload["statistics"]["inserted"] == 95
    assert payload["statistics"]["duplicate"] == 5
    assert payload["has_diagnostic"] is False
    assert "error_message" not in payload


def test_unknown_operation_returns_404() -> None:
    """Reject unknown operation IDs without creating new operations."""
    app.dependency_overrides[get_progress_repository] = lambda: StubProgressRepository(
        None
    )

    try:
        with TestClient(app) as client:
            response = client.get("/api/v1/market-data/ingestion-operations/999999")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 404


def test_invalid_operation_id_returns_422() -> None:
    """Reject nonpositive operation identifiers during request validation."""
    with TestClient(app) as client:
        response = client.get("/api/v1/market-data/ingestion-operations/0")

    assert response.status_code == 422
