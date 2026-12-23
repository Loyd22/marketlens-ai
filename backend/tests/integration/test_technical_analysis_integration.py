"""PostgreSQL integration tests for technical analysis."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.api.technical_analysis_routes import (
    get_technical_analysis_service,
)
from app.main import app
from app.market_data.contracts import Timeframe
from app.models import (
    Instrument,
    MarketCandle,
    MarketCandleRevision,
    MarketDataImport,
    MarketDataSeries,
    MarketDataSource,
)
from app.repositories.market_candle_repository import (
    MarketCandleRepository,
)
from app.services.technical_analysis_service import (
    TechnicalAnalysisDataLoader,
    TechnicalAnalysisService,
)
from app.technical_analysis.contracts import (
    AnalysisAvailability,
    AnalysisSpec,
    SMAConfig,
)
from app.technical_analysis.engine import TechnicalAnalysisEngine
from app.technical_analysis.validation import (
    MAX_OUTPUT_CANDLES,
    MAX_SERIES_ID,
    get_timeframe_duration,
)

BASE_TIME = datetime(2026, 1, 5, tzinfo=UTC)

ENDPOINT = "/api/v1/technical-analysis/calculate"

TEST_DATABASE = "marketlens_test"


# ============================================================
# Test data contracts and database safety
# ============================================================


@dataclass(frozen=True, slots=True)
class SeededSeries:
    """Nagtatago ng IDs ng test records para sa ligtas na cleanup."""

    instrument_id: int
    source_id: int
    series_id: int
    other_series_id: int


def assert_test_database(session: Session) -> None:
    """Pinipigilan ang test na gumamit ng normal application database."""

    database_name = session.scalar(text("SELECT current_database()"))

    if database_name != TEST_DATABASE:
        raise RuntimeError(
            "Technical analysis integration tests must use marketlens_test."
        )


@pytest.fixture
def analysis_session_factory(
    test_engine: Engine,
) -> sessionmaker[Session]:
    """Gumagawa ng independent sessions gamit ang test database engine."""

    factory = sessionmaker(
        bind=test_engine,
        autoflush=False,
        expire_on_commit=False,
    )

    with factory() as session:
        assert_test_database(session)

    return factory


# ============================================================
# Synthetic historical data creation
# ============================================================


def add_candle_batch(
    session: Session,
    *,
    series_id: int,
    timeframe: Timeframe,
    origin: datetime,
    rows: tuple[tuple[int, int, bool], ...],
) -> None:
    """Nag-iinsert ng sample candles kasama ang initial revision records."""

    first_open_time = origin + timedelta(minutes=rows[0][0])

    last_open_time = origin + timedelta(minutes=rows[-1][0])

    duration = get_timeframe_duration(timeframe)

    # Gumawa ng import record para sa historical candle batch.
    import_record = MarketDataImport(
        series_id=series_id,
        timeframe=timeframe.value,
        requested_start=first_open_time,
        requested_end=last_open_time + duration,
        status="completed",
        received_count=len(rows),
        inserted_count=len(rows),
    )

    session.add(import_record)
    session.flush()

    # Gumawa ng canonical historical candles.
    candles = [
        MarketCandle(
            series_id=series_id,
            timeframe=timeframe.value,
            open_time=(origin + timedelta(minutes=minute)),
            open=Decimal("2000"),
            high=Decimal("2100"),
            low=Decimal("1900"),
            close=Decimal(close),
            volume=None,
            is_complete=is_complete,
            current_revision_number=1,
        )
        for minute, close, is_complete in rows
    ]

    session.add_all(candles)
    session.flush()

    # Gumawa ng initial revision para sa bawat canonical candle.
    revisions = [
        MarketCandleRevision(
            candle_id=candle.id,
            revision_number=1,
            open=candle.open,
            high=candle.high,
            low=candle.low,
            close=candle.close,
            volume=candle.volume,
            is_complete=candle.is_complete,
            import_id=import_record.id,
            reason="initial_insert",
        )
        for candle in candles
    ]

    session.add_all(revisions)
    session.flush()


@pytest.fixture
def seeded_series(
    analysis_session_factory,
) -> Iterator[SeededSeries]:
    """Gumagawa ng committed test data na may automatic targeted cleanup."""

    token = uuid4().hex[:16]

    # Gumamit ng committed transaction para makita ng ibang sessions.
    with analysis_session_factory.begin() as session:
        assert_test_database(session)

        instrument = Instrument(
            symbol=f"TA{token}",
            base_currency="XAU",
            quote_currency="USD",
            display_name="Technical Analysis Test Instrument",
            is_active=True,
        )

        source = MarketDataSource(
            code=f"ta_test_{token}",
            name="Technical Analysis Test Source",
            is_active=True,
        )

        session.add_all([instrument, source])
        session.flush()

        # Primary financial series para sa analysis tests.
        series = MarketDataSeries(
            instrument_id=instrument.id,
            source_id=source.id,
            feed_code="XAUUSD",
            quote_type="bid",
            price_unit="USD",
        )

        # Ibang financial series para sa isolation tests.
        other_series = MarketDataSeries(
            instrument_id=instrument.id,
            source_id=source.id,
            feed_code="XAUUSD",
            quote_type="ask",
            price_unit="USD",
        )

        session.add_all([series, other_series])
        session.flush()

        seeded = SeededSeries(
            instrument_id=instrument.id,
            source_id=source.id,
            series_id=series.id,
            other_series_id=other_series.id,
        )

        # Primary M5 historical candles.
        add_candle_batch(
            session,
            series_id=seeded.series_id,
            timeframe=Timeframe.M5,
            origin=BASE_TIME,
            rows=(
                (0, 2000, True),
                (5, 2002, True),
                (10, 2004, True),
                (15, 2090, False),
                (20, 2008, True),
                (25, 2010, True),
            ),
        )

        # Ibang timeframe sa parehong financial series.
        add_candle_batch(
            session,
            series_id=seeded.series_id,
            timeframe=Timeframe.M1,
            origin=BASE_TIME,
            rows=((5, 2099, True),),
        )

        # Parehong timeframe pero ibang financial series.
        add_candle_batch(
            session,
            series_id=seeded.other_series_id,
            timeframe=Timeframe.M5,
            origin=BASE_TIME,
            rows=((5, 2099, True),),
        )

    try:
        yield seeded

    finally:
        # Burahin lamang ang records na ginawa ng fixture na ito.
        with analysis_session_factory.begin() as session:
            assert_test_database(session)

            series_ids = (
                seeded.series_id,
                seeded.other_series_id,
            )

            candle_ids = select(MarketCandle.id).where(
                MarketCandle.series_id.in_(series_ids)
            )

            # Unahin ang child records para sa foreign key integrity.
            session.execute(
                delete(MarketCandleRevision).where(
                    MarketCandleRevision.candle_id.in_(candle_ids)
                )
            )

            session.execute(
                delete(MarketDataImport).where(
                    MarketDataImport.series_id.in_(series_ids)
                )
            )

            session.execute(
                delete(MarketCandle).where(MarketCandle.series_id.in_(series_ids))
            )

            session.execute(
                delete(MarketDataSeries).where(MarketDataSeries.id.in_(series_ids))
            )

            session.execute(
                delete(Instrument).where(Instrument.id == seeded.instrument_id)
            )

            session.execute(
                delete(MarketDataSource).where(MarketDataSource.id == seeded.source_id)
            )


# ============================================================
# Shared analysis helpers
# ============================================================


def make_analysis_spec(
    *,
    end_minute: int = 15,
    as_of_minute: int = 15,
) -> AnalysisSpec:
    """Gumagawa ng standard SMA 2 analysis specification."""

    return AnalysisSpec(
        start=BASE_TIME + timedelta(minutes=5),
        end=BASE_TIME + timedelta(minutes=end_minute),
        as_of=BASE_TIME + timedelta(minutes=as_of_minute),
        indicators=(SMAConfig(period=2),),
        market_structure=False,
    )


@pytest.fixture
def request_payload(seeded_series) -> dict:
    """Gumagawa ng API request gamit ang actual committed series ID."""

    return {
        "series_id": seeded_series.series_id,
        "timeframe": "M5",
        "start": "2026-01-05T00:05:00Z",
        "end": "2026-01-05T00:15:00Z",
        "indicators": [
            {
                "type": "sma",
                "period": 2,
            }
        ],
        "market_structure": False,
    }


@pytest.fixture
def client(
    monkeypatch,
    analysis_session_factory,
) -> Iterator[TestClient]:
    """Gumagawa ng API client na gumagamit ng actual test database."""

    service = TechnicalAnalysisService(
        session_factory=analysis_session_factory,
    )

    # Actual service ang ginagamit, hindi mock calculation result.
    monkeypatch.setitem(
        app.dependency_overrides,
        get_technical_analysis_service,
        lambda: service,
    )

    with TestClient(app) as test_client:
        yield test_client


# ============================================================
# Service and historical retrieval integration
# ============================================================


def test_service_calculates_from_postgresql(
    seeded_series,
    analysis_session_factory,
):
    """Tinitiyak ang actual database retrieval at mathematical calculation."""

    service = TechnicalAnalysisService(
        session_factory=analysis_session_factory,
    )

    spec = make_analysis_spec()

    result = service.calculate(
        series_id=seeded_series.series_id,
        timeframe=Timeframe.M5,
        spec=spec,
    )

    assert result.series.id == seeded_series.series_id

    assert result.analysis.availability == AnalysisAvailability.AVAILABLE

    indicator = result.analysis.indicators[0]

    assert indicator.indicator_id == "sma_2"

    assert len(indicator.points) == 2

    assert indicator.points[0].value == pytest.approx(2001.0)

    assert indicator.points[1].value == pytest.approx(2003.0)

    assert result.provenance.input_candle_count == 3
    assert result.provenance.warmup_candle_count == 1
    assert result.provenance.output_candle_count == 2

    # Parehong dataset dapat ay may parehong fingerprints.
    repeated_result = service.calculate(
        series_id=seeded_series.series_id,
        timeframe=Timeframe.M5,
        spec=spec,
    )

    assert (
        result.provenance.input_fingerprint
        == repeated_result.provenance.input_fingerprint
    )

    assert (
        result.provenance.output_fingerprint
        == repeated_result.provenance.output_fingerprint
    )


@pytest.mark.parametrize(
    "as_of_minute,expected_minutes,expected_closes",
    [
        (
            25,
            (0, 5, 10, 20),
            (2000, 2002, 2004, 2008),
        ),
        (
            22,
            (0, 5, 10),
            (2000, 2002, 2004),
        ),
    ],
)
def test_loader_filters_actual_database_candles(
    seeded_series,
    analysis_session_factory,
    as_of_minute,
    expected_minutes,
    expected_closes,
):
    """Tinitiyak ang identity, timeframe, completeness, at cutoff filtering."""

    loader = TechnicalAnalysisDataLoader(
        session_factory=analysis_session_factory,
    )

    spec = make_analysis_spec(
        end_minute=25,
        as_of_minute=as_of_minute,
    )

    snapshot = loader.load(
        series_id=seeded_series.series_id,
        timeframe=Timeframe.M5,
        spec=spec,
    )

    candles = snapshot.dataset.candles

    assert tuple(candle.open_time for candle in candles) == tuple(
        BASE_TIME + timedelta(minutes=minute) for minute in expected_minutes
    )

    assert tuple(candle.close for candle in candles) == tuple(
        Decimal(value) for value in expected_closes
    )

    assert all(candle.series_id == seeded_series.series_id for candle in candles)

    assert all(candle.timeframe == Timeframe.M5 for candle in candles)

    assert all(candle.is_complete for candle in candles)

    assert all(candle.revision_number == 1 for candle in candles)


def test_read_transaction_is_released_before_calculation(
    seeded_series,
    analysis_session_factory,
    monkeypatch,
):
    """Tinitiyak na released na ang DB connection bago ang engine calculation."""

    engine = analysis_session_factory.kw["bind"]

    # PostgreSQL engine uses SQLAlchemy's connection pool.
    initial_checked_out = engine.pool.checkedout()

    original_calculate = TechnicalAnalysisEngine.calculate

    verified = False

    def calculate_after_release(
        self,
        dataset,
        spec,
    ):
        """Sinusuri ang connection release bago tumakbo ang calculation."""

        nonlocal verified

        assert engine.pool.checkedout() == initial_checked_out

        verified = True

        return original_calculate(
            self,
            dataset,
            spec,
        )

    monkeypatch.setattr(
        TechnicalAnalysisEngine,
        "calculate",
        calculate_after_release,
    )

    service = TechnicalAnalysisService(
        session_factory=analysis_session_factory,
    )

    service.calculate(
        series_id=seeded_series.series_id,
        timeframe=Timeframe.M5,
        spec=make_analysis_spec(),
    )

    assert verified is True


# ============================================================
# Concurrent correction and snapshot consistency
# ============================================================


def correct_historical_candles(
    session_factory: sessionmaker[Session],
    *,
    series_id: int,
) -> None:
    """Nagko-commit ng candle corrections gamit ang independent transaction."""

    with session_factory.begin() as session:
        assert_test_database(session)

        # Bound ang paghihintay kung may unexpected database lock.
        session.execute(text("SET LOCAL lock_timeout = '3s'"))

        candles = list(
            session.scalars(
                select(MarketCandle)
                .where(
                    MarketCandle.series_id == series_id,
                    MarketCandle.timeframe == Timeframe.M5.value,
                    MarketCandle.open_time.in_(
                        (
                            BASE_TIME,
                            BASE_TIME + timedelta(minutes=5),
                        )
                    ),
                )
                .order_by(MarketCandle.open_time)
                .with_for_update()
            ).all()
        )

        assert len(candles) == 2

        import_record = MarketDataImport(
            series_id=series_id,
            timeframe=Timeframe.M5.value,
            requested_start=BASE_TIME,
            requested_end=(BASE_TIME + timedelta(minutes=10)),
            status="completed",
            received_count=2,
            correction_count=2,
        )

        session.add(import_record)
        session.flush()

        # Baguhin ang isang warm-up candle at isang output candle.
        corrected_values = (
            Decimal("2010"),
            Decimal("2012"),
        )

        for candle, corrected_close in zip(
            candles,
            corrected_values,
            strict=True,
        ):
            candle.close = corrected_close

            candle.current_revision_number += 1

            candle.updated_at = datetime.now(UTC)

            # Panatilihin ang revision history ng corrected candle.
            session.add(
                MarketCandleRevision(
                    candle_id=candle.id,
                    revision_number=(candle.current_revision_number),
                    open=candle.open,
                    high=candle.high,
                    low=candle.low,
                    close=candle.close,
                    volume=candle.volume,
                    is_complete=candle.is_complete,
                    import_id=import_record.id,
                    reason="integration_test_correction",
                )
            )


def test_concurrent_correction_preserves_snapshot(
    seeded_series,
    analysis_session_factory,
    monkeypatch,
):
    """Tinitiyak na hindi naghahalo ang lumang at bagong candle revisions."""

    service = TechnicalAnalysisService(
        session_factory=analysis_session_factory,
    )

    spec = make_analysis_spec()

    # Baseline bago magkaroon ng correction.
    baseline = service.calculate(
        series_id=seeded_series.series_id,
        timeframe=Timeframe.M5,
        spec=spec,
    )

    original_list_complete_page = MarketCandleRepository.list_complete_page

    correction_committed = False

    def list_page_with_concurrent_correction(
        self,
        **kwargs,
    ):
        """Nagti-trigger ng real DB correction pagkatapos ng warm-up query."""

        nonlocal correction_committed

        page = original_list_complete_page(
            self,
            **kwargs,
        )

        # May before cursor ang warm-up retrieval.
        is_warmup_query = kwargs.get("before") is not None

        if is_warmup_query and not correction_committed:
            # Independent writer transaction habang bukas ang reader.
            correct_historical_candles(
                analysis_session_factory,
                series_id=seeded_series.series_id,
            )

            correction_committed = True

        return page

    monkeypatch.setattr(
        MarketCandleRepository,
        "list_complete_page",
        list_page_with_concurrent_correction,
    )

    # Dapat makita pa rin ng active snapshot ang old candle versions.
    overlapping_result = service.calculate(
        series_id=seeded_series.series_id,
        timeframe=Timeframe.M5,
        spec=spec,
    )

    assert correction_committed is True

    assert (
        overlapping_result.provenance.input_fingerprint
        == baseline.provenance.input_fingerprint
    )

    assert (
        overlapping_result.provenance.output_fingerprint
        == baseline.provenance.output_fingerprint
    )

    old_points = overlapping_result.analysis.indicators[0].points

    assert old_points[0].value == pytest.approx(2001.0)
    assert old_points[1].value == pytest.approx(2003.0)

    # Ang bagong snapshot dapat ay makita na ang corrected revisions.
    fresh_result = service.calculate(
        series_id=seeded_series.series_id,
        timeframe=Timeframe.M5,
        spec=spec,
    )

    new_points = fresh_result.analysis.indicators[0].points

    assert new_points[0].value == pytest.approx(2011.0)
    assert new_points[1].value == pytest.approx(2008.0)

    assert (
        fresh_result.provenance.input_fingerprint
        != baseline.provenance.input_fingerprint
    )

    assert (
        fresh_result.provenance.output_fingerprint
        != baseline.provenance.output_fingerprint
    )

    # Confirm na durable sa PostgreSQL ang corrected revision numbers.
    with analysis_session_factory() as session:
        candles = list(
            session.scalars(
                select(MarketCandle)
                .where(
                    MarketCandle.series_id == seeded_series.series_id,
                    MarketCandle.timeframe == "M5",
                    MarketCandle.open_time.in_(
                        (
                            BASE_TIME,
                            BASE_TIME + timedelta(minutes=5),
                        )
                    ),
                )
                .order_by(MarketCandle.open_time)
            ).all()
        )

        assert [candle.current_revision_number for candle in candles] == [2, 2]


# ============================================================
# Full PostgreSQL-backed HTTP API tests
# ============================================================


def test_api_calculates_from_postgresql(
    client,
    request_payload,
):
    """Tinitiyak ang buong HTTP-to-database-to-calculation workflow."""

    response = client.post(
        ENDPOINT,
        json=request_payload,
    )

    assert response.status_code == 200

    payload = response.json()

    assert payload["series_id"] == request_payload["series_id"]

    assert payload["series"]["quote_type"] == "bid"

    assert payload["timeframe"] == "M5"

    assert payload["data_quality"]["availability"] == ("available")

    points = payload["indicators"][0]["points"]

    assert len(points) == 2

    assert points[0]["open_time"] == ("2026-01-05T00:05:00Z")

    assert points[0]["available_at"] == ("2026-01-05T00:10:00Z")

    assert points[0]["value"] == pytest.approx(2001.0)
    assert points[1]["value"] == pytest.approx(2003.0)

    assert payload["provenance"]["input_candle_count"] == 3

    assert payload["provenance"]["warmup_candle_count"] == 1

    assert payload["provenance"]["output_candle_count"] == 2

    assert len(payload["provenance"]["input_fingerprint"]) == 64


def test_api_returns_no_data_for_empty_timeframe(
    client,
    request_payload,
):
    """Tinitiyak na HTTP 200 ang timeframe na walang stored candles."""

    request_payload["timeframe"] = "M15"

    request_payload["start"] = "2026-01-05T00:00:00Z"

    request_payload["end"] = "2026-01-05T00:15:00Z"

    response = client.post(
        ENDPOINT,
        json=request_payload,
    )

    assert response.status_code == 200

    payload = response.json()

    assert payload["data_quality"]["availability"] == "no_data"

    assert payload["indicators"][0]["points"] == []

    assert payload["provenance"]["input_candle_count"] == 0


def test_api_market_structure_only(
    client,
    request_payload,
):
    """Tinitiyak ang actual market structure calculation at serialization."""

    request_payload["indicators"] = []

    request_payload["market_structure"] = True

    request_payload["end"] = "2026-01-05T00:30:00Z"

    response = client.post(
        ENDPOINT,
        json=request_payload,
    )

    assert response.status_code == 200

    payload = response.json()

    assert payload["indicators"] == []

    assert payload["market_structure"] is not None

    assert payload["market_structure"]["state"]["trend"] == ("undetermined")

    assert payload["provenance"]["input_candle_count"] == 5


def test_api_missing_series_returns_404(
    client,
    request_payload,
    analysis_session_factory,
):
    """Tinitiyak ang 404 response para sa non-existing database series."""

    with analysis_session_factory() as session:
        assert (
            session.get(
                MarketDataSeries,
                MAX_SERIES_ID,
            )
            is None
        )

    request_payload["series_id"] = MAX_SERIES_ID

    response = client.post(
        ENDPOINT,
        json=request_payload,
    )

    assert response.status_code == 404

    assert response.json()["detail"] == ("Market data series not found")


def test_api_inactive_series_returns_404(
    client,
    request_payload,
    seeded_series,
    analysis_session_factory,
):
    """Tinitiyak na hindi maaaring gamitin ang inactive data source."""

    with analysis_session_factory.begin() as session:
        assert_test_database(session)

        source = session.get(
            MarketDataSource,
            seeded_series.source_id,
        )

        assert source is not None

        source.is_active = False

    response = client.post(
        ENDPOINT,
        json=request_payload,
    )

    assert response.status_code == 404

    assert response.json()["detail"] == ("Market data series not found")


def test_api_rejects_output_candle_limit(
    client,
    seeded_series,
    request_payload,
    analysis_session_factory,
):
    """Tinitiyak ang actual 2,000 output candle workload restriction."""

    origin = BASE_TIME + timedelta(days=7)

    candle_count = MAX_OUTPUT_CANDLES + 1

    with analysis_session_factory.begin() as session:
        assert_test_database(session)

        # Gumawa ng 2,001 complete M1 candles sa isolated test series.
        add_candle_batch(
            session,
            series_id=seeded_series.other_series_id,
            timeframe=Timeframe.M1,
            origin=origin,
            rows=tuple((minute, 2000, True) for minute in range(candle_count)),
        )

    request_payload["series_id"] = seeded_series.other_series_id

    request_payload["timeframe"] = "M1"

    request_payload["start"] = origin.isoformat()

    request_payload["end"] = (origin + timedelta(minutes=candle_count)).isoformat()

    response = client.post(
        ENDPOINT,
        json=request_payload,
    )

    assert response.status_code == 422
