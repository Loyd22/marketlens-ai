from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, insert, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.models import Base

TEST_DATABASE = "marketlens_test"


@pytest.fixture
def db_connection():
    """Use only the isolated PostgreSQL test database."""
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

                yield connection
            finally:
                transaction.rollback()

    finally:
        engine.dispose()


def create_series(connection):
    """Create the parent records needed by a candle."""
    instruments = Base.metadata.tables["instruments"]
    sources = Base.metadata.tables["market_data_sources"]
    series = Base.metadata.tables["market_data_series"]

    instrument_id = connection.execute(
        insert(instruments)
        .values(
            symbol="XAU/USD",
            base_currency="XAU",
            quote_currency="USD",
            display_name="Gold",
        )
        .returning(instruments.c.id)
    ).scalar_one()

    source_id = connection.execute(
        insert(sources)
        .values(
            code="test_provider",
            name="Test Provider",
        )
        .returning(sources.c.id)
    ).scalar_one()

    return connection.execute(
        insert(series)
        .values(
            instrument_id=instrument_id,
            source_id=source_id,
            feed_code="default",
            quote_type="bid",
            price_unit="USD",
        )
        .returning(series.c.id)
    ).scalar_one()


def candle_values(series_id):
    return {
        "series_id": series_id,
        "timeframe": "H1",
        "open_time": "2026-11-10T09:00:00+00:00",
        "open": Decimal("3950.50"),
        "high": Decimal("3962.00"),
        "low": Decimal("3945.20"),
        "close": Decimal("3957.80"),
        "volume": None,
    }


def test_valid_candle_with_missing_volume(db_connection):
    series_id = create_series(db_connection)
    candles = Base.metadata.tables["market_candles"]

    result = db_connection.execute(
        insert(candles).values(**candle_values(series_id)).returning(candles.c.id)
    )

    assert result.scalar_one() > 0


def test_duplicate_candle_is_rejected(db_connection):
    series_id = create_series(db_connection)
    candles = Base.metadata.tables["market_candles"]
    values = candle_values(series_id)

    db_connection.execute(insert(candles).values(**values))

    with pytest.raises(IntegrityError):
        db_connection.execute(insert(candles).values(**values))


def test_invalid_ohlc_is_rejected(db_connection):
    series_id = create_series(db_connection)
    candles = Base.metadata.tables["market_candles"]

    values = candle_values(series_id)
    values["high"] = Decimal("3940.00")

    with pytest.raises(IntegrityError):
        db_connection.execute(insert(candles).values(**values))


def test_unknown_series_is_rejected(db_connection):
    candles = Base.metadata.tables["market_candles"]

    values = candle_values(-1)

    with pytest.raises(IntegrityError):
        db_connection.execute(insert(candles).values(**values))


def test_duplicate_instrument_is_rejected(db_connection):
    instruments = Base.metadata.tables["instruments"]

    values = {
        "symbol": "XAU/USD",
        "base_currency": "XAU",
        "quote_currency": "USD",
        "display_name": "Gold",
    }

    db_connection.execute(insert(instruments).values(**values))

    with pytest.raises(IntegrityError):
        db_connection.execute(insert(instruments).values(**values))


def test_transaction_rollback(db_connection):
    instruments = Base.metadata.tables["instruments"]

    with db_connection.begin_nested() as savepoint:
        db_connection.execute(
            insert(instruments).values(
                symbol="XAG/USD",
                base_currency="XAG",
                quote_currency="USD",
                display_name="Silver",
            )
        )
        savepoint.rollback()

    count = db_connection.scalar(
        text("SELECT COUNT(*) FROM instruments WHERE symbol = 'XAG/USD'")
    )

    assert count == 0


def test_duplicate_candle_revision_is_rejected(db_connection):
    series_id = create_series(db_connection)

    candles = Base.metadata.tables["market_candles"]
    imports = Base.metadata.tables["market_data_imports"]
    revisions = Base.metadata.tables["market_candle_revisions"]

    candle_id = db_connection.execute(
        insert(candles).values(**candle_values(series_id)).returning(candles.c.id)
    ).scalar_one()

    import_id = db_connection.execute(
        insert(imports)
        .values(
            series_id=series_id,
            timeframe="H1",
            requested_start="2026-11-10T09:00:00+00:00",
            requested_end="2026-11-10T10:00:00+00:00",
        )
        .returning(imports.c.id)
    ).scalar_one()

    revision_values = {
        "candle_id": candle_id,
        "revision_number": 1,
        "open": Decimal("3950.50"),
        "high": Decimal("3962.00"),
        "low": Decimal("3945.20"),
        "close": Decimal("3957.80"),
        "volume": None,
        "is_complete": True,
        "import_id": import_id,
        "reason": "initial_import",
    }

    db_connection.execute(insert(revisions).values(**revision_values))

    with pytest.raises(IntegrityError):
        db_connection.execute(insert(revisions).values(**revision_values))


def test_invalid_research_job_status_is_rejected(db_connection):
    instruments = Base.metadata.tables["instruments"]
    jobs = Base.metadata.tables["research_jobs"]

    instrument_id = db_connection.execute(
        insert(instruments)
        .values(
            symbol="XAU/USD",
            base_currency="XAU",
            quote_currency="USD",
            display_name="Gold",
        )
        .returning(instruments.c.id)
    ).scalar_one()

    with pytest.raises(IntegrityError):
        db_connection.execute(
            insert(jobs).values(
                id=uuid4(),
                instrument_id=instrument_id,
                status="unknown_status",
                request_payload={"timeframe": "H1"},
            )
        )


def test_running_job_requires_lease(db_connection):
    instruments = Base.metadata.tables["instruments"]
    jobs = Base.metadata.tables["research_jobs"]

    instrument_id = db_connection.execute(
        insert(instruments)
        .values(
            symbol="XAU/USD",
            base_currency="XAU",
            quote_currency="USD",
            display_name="Gold",
        )
        .returning(instruments.c.id)
    ).scalar_one()

    with pytest.raises(IntegrityError):
        db_connection.execute(
            insert(jobs).values(
                id=uuid4(),
                instrument_id=instrument_id,
                status="running",
                request_payload={"timeframe": "H1"},
            )
        )


def test_duplicate_research_report_is_rejected(db_connection):
    instruments = Base.metadata.tables["instruments"]
    jobs = Base.metadata.tables["research_jobs"]
    reports = Base.metadata.tables["research_reports"]

    instrument_id = db_connection.execute(
        insert(instruments)
        .values(
            symbol="XAU/USD",
            base_currency="XAU",
            quote_currency="USD",
            display_name="Gold",
        )
        .returning(instruments.c.id)
    ).scalar_one()

    job_id = uuid4()

    db_connection.execute(
        insert(jobs).values(
            id=job_id,
            instrument_id=instrument_id,
            request_payload={"timeframe": "H1"},
        )
    )

    report_values = {
        "job_id": job_id,
        "report_content": {"summary": "Test report"},
        "evidence_manifest": {"sources": []},
        "model_info": {"model": "test_model"},
        "quality_status": "complete",
    }

    db_connection.execute(
        insert(reports).values(
            id=uuid4(),
            **report_values,
        )
    )

    with pytest.raises(IntegrityError):
        db_connection.execute(
            insert(reports).values(
                id=uuid4(),
                **report_values,
            )
        )
