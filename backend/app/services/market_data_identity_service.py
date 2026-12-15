from sqlalchemy.orm import Session

from app.market_data.contracts import MarketDataRequest
from app.market_data.exceptions import (
    InactiveMarketDataIdentityError,
    InstrumentNotFoundError,
    MarketDataSeriesNotFoundError,
    MarketDataSourceNotFoundError,
)
from app.repositories.instrument_repository import (
    InstrumentRepository,
)
from app.repositories.market_data_series_repository import (
    MarketDataSeriesRepository,
)
from app.repositories.market_data_source_repository import (
    MarketDataSourceRepository,
)


class MarketDataIdentityService:
    """Resolve registered financial identities for market data operations."""

    def __init__(self, session: Session) -> None:
        """Initialize identity repositories using the caller's session."""

        self._instrument_repository = InstrumentRepository(session)
        self._source_repository = MarketDataSourceRepository(session)
        self._series_repository = MarketDataSeriesRepository(session)

    def resolve_series_id(
        self,
        *,
        request: MarketDataRequest,
        provider_code: str,
    ) -> int:
        """Resolve an active and registered market data series."""

        # Resolve the requested financial instrument.
        instrument = self._instrument_repository.get_by_symbol(request.instrument)

        if instrument is None:
            raise InstrumentNotFoundError(
                f"Instrument is not registered: {request.instrument}"
            )

        if not instrument.is_active:
            raise InactiveMarketDataIdentityError(
                f"Instrument is inactive: {request.instrument}"
            )

        # Resolve the market data provider identity.
        source = self._source_repository.get_by_code(provider_code)

        if source is None:
            raise MarketDataSourceNotFoundError(
                f"Market data source is not registered: {provider_code}"
            )

        if not source.is_active:
            raise InactiveMarketDataIdentityError(
                f"Market data source is inactive: {provider_code}"
            )

        # Resolve the complete financial series identity.
        series = self._series_repository.get_by_identity(
            instrument_id=instrument.id,
            source_id=source.id,
            feed_code=request.feed_code,
            quote_type=request.quote_type.value,
        )

        if series is None:
            raise MarketDataSeriesNotFoundError(
                "Market data series is not registered: "
                f"instrument={request.instrument}, "
                f"provider={provider_code}, "
                f"feed={request.feed_code}, "
                f"quote_type={request.quote_type.value}"
            )

        return series.id
