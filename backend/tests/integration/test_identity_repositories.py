from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.market_candle import MarketCandle
from app.repositories.instrument_repository import InstrumentRepository
from app.repositories.market_candle_repository import (
    MarketCandleRepository,
)
from app.repositories.market_data_series_repository import (
    MarketDataSeriesRepository,
)
from app.repositories.market_data_source_repository import (
    MarketDataSourceRepository,
)

TEST_DATABASE = "marketlens_test"


@pytest.fixture
def db_session():
    settings = get_settings()

    url = URL.create(
        drivername="postgresql+psycopg",
        username=settings.postgres_user,
        password=settings.postgres_password,
        host=settings.postgres_host,
        port=settings.postgres_port,
        database=TEST_DATABASE,
    )

    engine = create_engine(url, pool_pre_ping=True)

    try:
        with engine.connect() as connection:
            transaction = connection.begin()

            try:
                actual_database = connection.scalar(text("SELECT current_database()"))

                if actual_database != TEST_DATABASE:
                    raise RuntimeError("Refusing to test against a non-test database")

                with Session(
                    bind=connection,
                    autoflush=False,
                    expire_on_commit=False,
                ) as session:
                    yield session
            finally:
                transaction.rollback()
    finally:
        engine.dispose()


def test_create_and_find_instrument(db_session):
    repository = InstrumentRepository(db_session)

    instrument = repository.add(
        symbol=f"TEST/{uuid4().hex[:8]}",
        base_currency="TEST",
        quote_currency="USD",
        display_name="Test Instrument",
    )

    found = repository.get_by_symbol(instrument.symbol)

    assert instrument.id is not None
    assert found is not None
    assert found.id == instrument.id


def test_create_and_find_source(db_session):
    repository = MarketDataSourceRepository(db_session)

    source = repository.add(
        code=f"test_{uuid4().hex[:8]}",
        name="Test Provider",
    )

    found = repository.get_by_code(source.code)

    assert found is not None
    assert found.id == source.id


def test_create_and_find_series(db_session):
    instrument_repository = InstrumentRepository(db_session)
    source_repository = MarketDataSourceRepository(db_session)
    series_repository = MarketDataSeriesRepository(db_session)

    instrument = instrument_repository.add(
        symbol=f"TEST/{uuid4().hex[:8]}",
        base_currency="TEST",
        quote_currency="USD",
        display_name="Test Instrument",
    )

    source = source_repository.add(
        code=f"test_{uuid4().hex[:8]}",
        name="Test Provider",
    )

    series = series_repository.add(
        instrument_id=instrument.id,
        source_id=source.id,
        feed_code="default",
        quote_type="bid",
        price_unit="USD",
    )

    found = series_repository.get_by_identity(
        instrument_id=instrument.id,
        source_id=source.id,
        feed_code="default",
        quote_type="bid",
    )

    assert found is not None
    assert found.id == series.id


def create_test_candles(db_session):
    """Create temporary candles for repository query tests."""
    instrument_repo = InstrumentRepository(db_session)
    source_repo = MarketDataSourceRepository(db_session)
    series_repo = MarketDataSeriesRepository(db_session)

    suffix = uuid4().hex[:8]

    instrument = instrument_repo.add(
        symbol=f"TST/{suffix}",
        base_currency="TST",
        quote_currency="USD",
        display_name="Test Instrument",
    )

    source = source_repo.add(
        code=f"test_{suffix}",
        name="Test Provider",
    )

    series = series_repo.add(
        instrument_id=instrument.id,
        source_id=source.id,
        feed_code="default",
        quote_type="bid",
        price_unit="USD",
    )

    start = datetime(2026, 11, 10, 9, tzinfo=timezone.utc)

    for hour in range(5):
        price = Decimal("3950.00") + Decimal(hour)

        db_session.add(
            MarketCandle(
                series_id=series.id,
                timeframe="H1",
                open_time=start + timedelta(hours=hour),
                open=price,
                high=price + Decimal("5.00"),
                low=price - Decimal("5.00"),
                close=price + Decimal("2.00"),
                volume=None,
                is_complete=True,
            )
        )

    db_session.flush()

    return series.id, start


def test_get_candle_by_identity(db_session):
    series_id, start = create_test_candles(db_session)
    repo = MarketCandleRepository(db_session)

    candle = repo.get_by_identity(
        series_id=series_id,
        timeframe="H1",
        open_time=start,
    )

    assert candle is not None
    assert candle.series_id == series_id
    assert candle.open_time == start


def test_get_candles_in_range(db_session):
    series_id, start = create_test_candles(db_session)
    repo = MarketCandleRepository(db_session)

    candles = repo.list_in_range(
        series_id=series_id,
        timeframe="H1",
        start_time=start,
        end_time=start + timedelta(hours=3),
    )

    assert len(candles) == 3
    assert candles[0].open_time == start
    assert candles[-1].open_time == start + timedelta(hours=2)


def test_get_latest_candles(db_session):
    series_id, start = create_test_candles(db_session)
    repo = MarketCandleRepository(db_session)

    candles = repo.get_latest(
        series_id=series_id,
        timeframe="H1",
        limit=2,
    )

    assert len(candles) == 2
    assert candles[0].open_time == start + timedelta(hours=3)
    assert candles[1].open_time == start + timedelta(hours=4)


def test_invalid_query_limit(db_session):
    repo = MarketCandleRepository(db_session)

    with pytest.raises(ValueError):
        repo.get_latest(
            series_id=1,
            timeframe="H1",
            limit=0,
        )


def test_naive_datetime_is_rejected(db_session):
    repo = MarketCandleRepository(db_session)

    with pytest.raises(ValueError):
        repo.get_by_identity(
            series_id=1,
            timeframe="H1",
            open_time=datetime(2026, 11, 10, 9),
        )
