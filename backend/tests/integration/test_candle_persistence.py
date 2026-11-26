from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import (
    Instrument,
    MarketCandle,
    MarketCandleRevision,
    MarketDataImport,
    MarketDataSeries,
    MarketDataSource,
)
from app.services.market_candle_write_service import (
    CandleInput,
    HistoricalCorrectionRequiredError,
    MarketCandleWriteService,
)


@pytest.fixture
def db_session():
    settings = get_settings()
    url = URL.create(
        drivername="postgresql+psycopg",
        username=settings.postgres_user,
        password=settings.postgres_password,
        host=settings.postgres_host,
        port=settings.postgres_port,
        database="marketlens_test",
    )

    engine = create_engine(url, pool_pre_ping=True)

    try:
        with engine.connect() as connection:
            transaction = connection.begin()

            try:
                actual_database = connection.scalar(text("SELECT current_database()"))
                if actual_database != "marketlens_test":
                    raise RuntimeError("Unsafe integration test database")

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


@pytest.fixture
def candle_setup(db_session):
    suffix = uuid4().hex[:10]

    instrument = Instrument(
        symbol=f"T/{suffix}",
        base_currency="XAU",
        quote_currency="USD",
        display_name="Test Gold",
    )
    source = MarketDataSource(
        code=f"provider_{suffix}",
        name="Test Provider",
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

    open_time = datetime(2026, 11, 10, 9, tzinfo=timezone.utc)

    import_record = MarketDataImport(
        series_id=series.id,
        timeframe="H1",
        requested_start=open_time,
        requested_end=open_time + timedelta(hours=1),
    )
    db_session.add(import_record)
    db_session.flush()

    candle = CandleInput(
        series_id=series.id,
        timeframe="H1",
        open_time=open_time,
        open=Decimal("3950.50"),
        high=Decimal("3962.00"),
        low=Decimal("3945.20"),
        close=Decimal("3957.80"),
        volume=None,
    )

    return candle, import_record.id


def test_new_candle_creates_initial_revision(db_session, candle_setup):
    candle, import_id = candle_setup
    service = MarketCandleWriteService(db_session)

    result = service.save(candle=candle, import_id=import_id)

    assert result == "inserted"
    assert db_session.scalar(select(func.count()).select_from(MarketCandle)) == 1
    assert (
        db_session.scalar(select(func.count()).select_from(MarketCandleRevision)) == 1
    )


def test_identical_import_does_not_create_revision(db_session, candle_setup):
    candle, import_id = candle_setup
    service = MarketCandleWriteService(db_session)

    assert service.save(candle=candle, import_id=import_id) == "inserted"
    assert service.save(candle=candle, import_id=import_id) == "unchanged"

    assert (
        db_session.scalar(select(func.count()).select_from(MarketCandleRevision)) == 1
    )


def test_changed_candle_requires_explicit_correction(db_session, candle_setup):
    candle, import_id = candle_setup
    service = MarketCandleWriteService(db_session)

    service.save(candle=candle, import_id=import_id)
    changed = replace(candle, close=Decimal("3958.00"))

    with pytest.raises(HistoricalCorrectionRequiredError):
        service.save(candle=changed, import_id=import_id)

    stored = db_session.scalar(select(MarketCandle))
    assert stored.close == candle.close
    assert stored.current_revision_number == 1


def test_accepted_correction_preserves_history(db_session, candle_setup):
    candle, import_id = candle_setup
    service = MarketCandleWriteService(db_session)

    service.save(candle=candle, import_id=import_id)
    changed = replace(candle, close=Decimal("3958.00"))

    outcome = service.save(
        candle=changed,
        import_id=import_id,
        accept_correction=True,
    )

    assert outcome == "corrected"

    stored = db_session.scalar(select(MarketCandle))
    assert stored.close == Decimal("3958.00")
    assert stored.current_revision_number == 2

    revisions = db_session.scalars(
        select(MarketCandleRevision).order_by(MarketCandleRevision.revision_number)
    ).all()

    assert [r.revision_number for r in revisions] == [1, 2]
    assert revisions[0].close == candle.close
    assert revisions[1].close == changed.close


def test_failed_transaction_rolls_back_candle_and_revision(db_session, candle_setup):
    candle, import_id = candle_setup
    service = MarketCandleWriteService(db_session)

    with pytest.raises(RuntimeError):
        with db_session.begin_nested():
            service.save(candle=candle, import_id=import_id)
            raise RuntimeError("Simulated failure")

    assert db_session.scalar(select(func.count()).select_from(MarketCandle)) == 0
    assert (
        db_session.scalar(select(func.count()).select_from(MarketCandleRevision)) == 0
    )
