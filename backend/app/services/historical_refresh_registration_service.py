"""Safely register local Dukascopy historical refresh operations."""

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.market_data.adapters.dukascopy import DukascopyProvider
from app.schemas.historical_refresh_registration import (
    HistoricalRefreshRegisteredResponse,
    HistoricalRefreshRequest,
)
from app.services.historical_ingestion_service import (
    HistoricalIngestionService,
)
from app.services.market_data_query_service import (
    MarketDataQueryService,
)


class RefreshConfigurationError(RuntimeError):
    """Indicate that registration is not safe for this local database."""


class RefreshSeriesUnsupportedError(ValueError):
    """Indicate an unsupported or mismatched financial series."""


class HistoricalRefreshRegistrationService:
    """Validate local registration and reuse the Phase 4 ingestion service."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        """Retain the existing application session factory."""
        self._session_factory = session_factory

    def _verify_local_database(self) -> None:
        """Reject any target other than the local marketlens database."""

        settings = get_settings()

        if (
            settings.postgres_host not in {"localhost", "127.0.0.1", "::1"}
            or settings.postgres_db != "marketlens"
        ):
            raise RefreshConfigurationError(
                "Historical refresh requires the local marketlens database"
            )

        # Verify the connected database, not just the environment variables.
        with self._session_factory() as session:
            actual_database = session.scalar(text("SELECT current_database()"))

        if actual_database != "marketlens":
            raise RefreshConfigurationError(
                "Connected database is not the marketlens database"
            )

    def register(
        self,
        request: HistoricalRefreshRequest,
    ) -> HistoricalRefreshRegisteredResponse:
        """Register a pending operation without starting provider downloads."""

        self._verify_local_database()

        # Require that the requested series is active and supported.
        with self._session_factory() as session:
            metadata = MarketDataQueryService(session).get_series_metadata(
                series_id=request.series_id
            )

        if (
            metadata.instrument != "XAU/USD"
            or metadata.source != "dukascopy"
            or metadata.feed != "default"
            or metadata.quote_type != "bid"
        ):
            raise RefreshSeriesUnsupportedError(
                "Only the registered Dukascopy XAU/USD BID/default series is supported"
            )

        # Reuse the existing transactional registration implementation.
        ingestion_service = HistoricalIngestionService(
            session_factory=self._session_factory,
            provider=DukascopyProvider(get_settings()),
        )

        operation_id = ingestion_service.register_operation(
            request.to_ingestion_request(),
            prevent_active_overlap=True,
        )

        return HistoricalRefreshRegisteredResponse(
            operation_id=operation_id,
            series_id=request.series_id,
            timeframe=request.timeframe,
            status="pending",
            execution_started=False,
        )
