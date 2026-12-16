"""Test historical refresh registration without accessing Dukascopy."""

from fastapi.testclient import TestClient

from app.api.historical_operation_routes import (
    get_refresh_registration_service,
)
from app.main import app
from app.schemas.historical_refresh_registration import (
    HistoricalRefreshRegisteredResponse,
    HistoricalRefreshRequest,
)

API_URL = "/api/v1/market-data/ingestion-operations"


class StubRegistrationService:
    """Replace database registration with a predictable test double."""

    def register(
        self,
        request: HistoricalRefreshRequest,
    ) -> HistoricalRefreshRegisteredResponse:
        """Return a pending operation without performing any network I/O."""
        return HistoricalRefreshRegisteredResponse(
            operation_id=42,
            series_id=request.series_id,
            timeframe=request.timeframe,
        )


def test_register_refresh_returns_pending_operation() -> None:
    """Registration must not claim that ingestion has started."""

    app.dependency_overrides[get_refresh_registration_service] = lambda: (
        StubRegistrationService()
    )

    try:
        with TestClient(app) as client:
            response = client.post(
                API_URL,
                json={
                    "series_id": 1,
                    "timeframe": "H1",
                    "start": "2026-12-01",
                    "end": "2026-12-03",
                },
            )
    finally:
        app.dependency_overrides.pop(get_refresh_registration_service, None)

    assert response.status_code == 201
    assert response.json() == {
        "operation_id": 42,
        "series_id": 1,
        "timeframe": "H1",
        "status": "pending",
        "execution_started": False,
    }


def test_reject_oversized_historical_interval() -> None:
    """Reject intervals larger than the seven-day safety limit."""

    with TestClient(app) as client:
        response = client.post(
            API_URL,
            json={
                "series_id": 1,
                "timeframe": "H1",
                "start": "2026-12-01",
                "end": "2026-12-12",
            },
        )

    assert response.status_code == 422


def test_reject_invalid_date_order() -> None:
    """Prevent reversed historical ingestion windows."""

    with TestClient(app) as client:
        response = client.post(
            API_URL,
            json={
                "series_id": 1,
                "timeframe": "M15",
                "start": "2026-12-10",
                "end": "2026-12-09",
            },
        )

    assert response.status_code == 422
