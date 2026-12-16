"""PostgreSQL integration tests for financial series discovery."""

from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.instrument import Instrument
from app.models.market_data_series import MarketDataSeries
from app.models.market_data_source import MarketDataSource
from app.repositories.market_data_series_repository import (
    MarketDataSeriesRepository,
)
from app.services.market_data_query_service import (
    MarketDataQueryService,
    SeriesUnavailableError,
)


@pytest.fixture
def registered_series(
    db_session: Session,
) -> tuple[Instrument, MarketDataSource, MarketDataSeries]:
    """Create unique financial identities in the isolated test transaction."""

    suffix = uuid4().hex[:10]

    instrument = Instrument(
        symbol=f"T/{suffix}",
        base_currency="XAU",
        quote_currency="USD",
        display_name="Test Gold",
    )

    source = MarketDataSource(
        code=f"test_{suffix}",
        name="Test Market Data Source",
    )

    db_session.add_all([instrument, source])
    db_session.flush()

    series = MarketDataSeries(
        instrument_id=instrument.id,
        source_id=source.id,
        feed_code="default",
        quote_type="bid",
        price_unit="USD",
    )

    db_session.add(series)
    db_session.flush()

    return instrument, source, series


def test_resolves_registered_series(
    db_session: Session,
    registered_series: tuple[Instrument, MarketDataSource, MarketDataSeries],
) -> None:
    """Resolve actual PostgreSQL relationships into API metadata."""

    instrument, source, series = registered_series
    service = MarketDataQueryService(db_session)

    result = service.get_series_metadata(series_id=series.id)

    assert result.id == series.id
    assert result.instrument == instrument.symbol
    assert result.source == source.code
    assert result.feed == "default"
    assert result.quote_type.value == "bid"
    assert result.price_unit == "USD"


def test_discovery_returns_active_series_in_order(
    db_session: Session,
) -> None:
    """Verify that series discovery returns bounded, ordered records."""

    repository = MarketDataSeriesRepository(db_session)

    results = repository.list_active(limit=100)

    # This assertion is independent of unrelated test records.
    assert len(results) <= 100

    ids = [series.id for series in results]
    assert ids == sorted(ids)

    assert all(
        series.instrument.is_active and series.source.is_active for series in results
    )


def test_inactive_provider_is_excluded(
    db_session: Session,
    registered_series: tuple[Instrument, MarketDataSource, MarketDataSeries],
) -> None:
    """Reject direct lookup and exclude discovery for disabled sources."""

    _, source, series = registered_series

    source.is_active = False
    db_session.flush()

    repository = MarketDataSeriesRepository(db_session)
    service = MarketDataQueryService(db_session)

    discovered = repository.list_active(limit=100)

    assert all(item.id != series.id for item in discovered)

    with pytest.raises(SeriesUnavailableError):
        service.get_series_metadata(series_id=series.id)


def test_inactive_instrument_is_excluded(
    db_session: Session,
    registered_series: tuple[Instrument, MarketDataSource, MarketDataSeries],
) -> None:
    """Reject direct lookup and exclude discovery for disabled instruments."""

    instrument, _, series = registered_series

    instrument.is_active = False
    db_session.flush()

    repository = MarketDataSeriesRepository(db_session)
    service = MarketDataQueryService(db_session)

    discovered = repository.list_active(limit=100)

    assert all(item.id != series.id for item in discovered)

    with pytest.raises(SeriesUnavailableError):
        service.get_series_metadata(series_id=series.id)


@pytest.mark.parametrize("limit", [0, -1, 101])
def test_discovery_rejects_invalid_limits(
    db_session: Session,
    limit: int,
) -> None:
    """Enforce discovery limits before issuing SQL."""

    repository = MarketDataSeriesRepository(db_session)

    with pytest.raises(ValueError):
        repository.list_active(limit=limit)


def test_direct_lookup_does_not_modify_series(
    db_session: Session,
    registered_series: tuple[Instrument, MarketDataSource, MarketDataSeries],
) -> None:
    """Ensure a metadata lookup preserves the registered financial identity."""

    _, _, series = registered_series

    original_identity = (
        series.instrument_id,
        series.source_id,
        series.feed_code,
        series.quote_type,
        series.price_unit,
    )

    service = MarketDataQueryService(db_session)

    service.get_series_metadata(series_id=series.id)

    db_session.refresh(series)

    actual_identity = (
        series.instrument_id,
        series.source_id,
        series.feed_code,
        series.quote_type,
        series.price_unit,
    )

    assert actual_identity == original_identity
