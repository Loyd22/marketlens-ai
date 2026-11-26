from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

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
    MarketCandleWriteService,
)


@pytest.fixture
def concurrent_candle_case(
    test_engine: Engine,
) -> Iterator[tuple[CandleInput, int]]:
    """Create committed test data visible to separate connections."""
    suffix = uuid4().hex[:10]
    open_time = datetime(2026, 11, 10, 9, tzinfo=timezone.utc)

    with Session(test_engine) as session:
        with session.begin():
            instrument = Instrument(
                symbol=f"T/{suffix}",
                base_currency="XAU",
                quote_currency="USD",
                display_name="Concurrency Test Gold",
            )
            source = MarketDataSource(
                code=f"concurrent_{suffix}",
                name="Concurrency Test Provider",
            )

            session.add_all([instrument, source])
            session.flush()

            series = MarketDataSeries(
                instrument_id=instrument.id,
                source_id=source.id,
                feed_code="default",
                quote_type="bid",
                price_unit="USD",
            )
            session.add(series)
            session.flush()

            import_record = MarketDataImport(
                series_id=series.id,
                timeframe="H1",
                requested_start=open_time,
                requested_end=open_time + timedelta(hours=1),
            )
            session.add(import_record)
            session.flush()

            instrument_id = instrument.id
            source_id = source.id
            series_id = series.id
            import_id = import_record.id

    candle = CandleInput(
        series_id=series_id,
        timeframe="H1",
        open_time=open_time,
        open=Decimal("3950.50"),
        high=Decimal("3962.00"),
        low=Decimal("3945.20"),
        close=Decimal("3957.80"),
        volume=None,
    )

    try:
        yield candle, import_id
    finally:
        # Only delete records belonging to this test.
        with Session(test_engine) as session:
            with session.begin():
                candle_ids = select(MarketCandle.id).where(
                    MarketCandle.series_id == series_id
                )

                session.execute(
                    delete(MarketCandleRevision).where(
                        MarketCandleRevision.candle_id.in_(candle_ids)
                    )
                )
                session.execute(
                    delete(MarketCandle).where(MarketCandle.series_id == series_id)
                )
                session.execute(
                    delete(MarketDataImport).where(
                        MarketDataImport.series_id == series_id
                    )
                )
                session.execute(
                    delete(MarketDataSeries).where(MarketDataSeries.id == series_id)
                )
                session.execute(
                    delete(MarketDataSource).where(MarketDataSource.id == source_id)
                )
                session.execute(
                    delete(Instrument).where(Instrument.id == instrument_id)
                )


def run_concurrent_save(
    engine: Engine,
    barrier: Barrier,
    candle: CandleInput,
    import_id: int,
    *,
    accept_correction: bool = False,
) -> str:
    """Use an independent session for each worker."""
    with Session(engine) as session:
        barrier.wait(timeout=10)

        with session.begin():
            service = MarketCandleWriteService(session)

            return service.save(
                candle=candle,
                import_id=import_id,
                accept_correction=accept_correction,
            )


def test_concurrent_identical_inserts(
    test_engine: Engine,
    concurrent_candle_case: tuple[CandleInput, int],
) -> None:
    candle, import_id = concurrent_candle_case
    barrier = Barrier(2)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(
                run_concurrent_save,
                test_engine,
                barrier,
                candle,
                import_id,
            )
            for _ in range(2)
        ]
        outcomes = [future.result() for future in futures]

    assert sorted(outcomes) == ["inserted", "unchanged"]

    with Session(test_engine) as session:
        candles = session.scalars(
            select(MarketCandle).where(MarketCandle.series_id == candle.series_id)
        ).all()

        assert len(candles) == 1
        assert candles[0].current_revision_number == 1

        revisions = session.scalars(
            select(MarketCandleRevision).where(
                MarketCandleRevision.candle_id == candles[0].id
            )
        ).all()

        assert len(revisions) == 1
        assert revisions[0].revision_number == 1


def test_concurrent_identical_corrections(
    test_engine: Engine,
    concurrent_candle_case: tuple[CandleInput, int],
) -> None:
    candle, import_id = concurrent_candle_case

    # Establish the initial accepted candle and revision.
    with Session(test_engine) as session:
        with session.begin():
            service = MarketCandleWriteService(session)
            assert (
                service.save(
                    candle=candle,
                    import_id=import_id,
                )
                == "inserted"
            )

    corrected = replace(
        candle,
        close=Decimal("3958.00"),
    )
    barrier = Barrier(2)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(
                run_concurrent_save,
                test_engine,
                barrier,
                corrected,
                import_id,
                accept_correction=True,
            )
            for _ in range(2)
        ]
        outcomes = [future.result() for future in futures]

    assert sorted(outcomes) == ["corrected", "unchanged"]

    with Session(test_engine) as session:
        stored = session.scalar(
            select(MarketCandle).where(MarketCandle.series_id == candle.series_id)
        )

        assert stored is not None
        assert stored.close == corrected.close
        assert stored.current_revision_number == 2

        revisions = session.scalars(
            select(MarketCandleRevision)
            .where(MarketCandleRevision.candle_id == stored.id)
            .order_by(MarketCandleRevision.revision_number)
        ).all()

        assert [r.revision_number for r in revisions] == [1, 2]
        assert revisions[0].close == candle.close
        assert revisions[1].close == corrected.close
