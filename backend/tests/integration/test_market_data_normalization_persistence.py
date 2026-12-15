from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.market_data.contracts import ProviderCandle, Timeframe
from app.market_data.exceptions import CandlePrecisionLossError
from app.market_data.normalization import normalize_candle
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
def persistence_case(
    db_session: Session,
) -> tuple[ProviderCandle, int, int]:
    """Create isolated parent records for normalization persistence tests."""

    suffix = uuid4().hex[:10]

    open_time = datetime(2026, 11, 16, tzinfo=timezone.utc)

    # Create a unique instrument and provider for this test.
    instrument = Instrument(
        symbol=f"T/{suffix}",
        base_currency="XAU",
        quote_currency="USD",
        display_name="Normalization Test Gold",
    )

    source = MarketDataSource(
        code=f"normalization_{suffix}",
        name="Normalization Test Provider",
    )

    db_session.add_all([instrument, source])
    db_session.flush()

    # Create the database identity for the market data series.
    series = MarketDataSeries(
        instrument_id=instrument.id,
        source_id=source.id,
        feed_code="default",
        quote_type="bid",
        price_unit="USD",
    )

    db_session.add(series)
    db_session.flush()

    # Create the associated historical import record.
    import_record = MarketDataImport(
        series_id=series.id,
        timeframe="H1",
        requested_start=open_time,
        requested_end=open_time + timedelta(hours=1),
    )

    db_session.add(import_record)
    db_session.flush()

    # Use a known representative historical candle.
    provider_candle = ProviderCandle(
        open_time=open_time,
        open=Decimal("3899.992"),
        high=Decimal("3900.252"),
        low=Decimal("3882.325"),
        close=Decimal("3888.943"),
        volume=Decimal("3.68862"),
        is_complete=True,
    )

    return (
        provider_candle,
        series.id,
        import_record.id,
    )


def _load_stored_candle(
    db_session: Session,
    candle: CandleInput,
) -> MarketCandle:
    """Reload the canonical candle from PostgreSQL."""

    # Flush pending operations and expire cached ORM values.
    db_session.flush()
    db_session.expire_all()

    return db_session.scalars(
        select(MarketCandle).where(
            MarketCandle.series_id == candle.series_id,
            MarketCandle.timeframe == candle.timeframe,
            MarketCandle.open_time == candle.open_time,
        )
    ).one()


def _load_revisions(
    db_session: Session,
    candle_id: int,
) -> list[MarketCandleRevision]:
    """Retrieve persisted revisions in chronological version order."""

    db_session.flush()
    db_session.expire_all()

    return list(
        db_session.scalars(
            select(MarketCandleRevision)
            .where(MarketCandleRevision.candle_id == candle_id)
            .order_by(MarketCandleRevision.revision_number)
        ).all()
    )


def _assert_financial_values(
    actual: MarketCandle | MarketCandleRevision,
    expected: CandleInput,
) -> None:
    """Verify exact financial values and storage precision."""

    for field_name in ("open", "high", "low", "close", "volume"):
        actual_value = getattr(actual, field_name)
        expected_value = getattr(expected, field_name)

        assert actual_value == expected_value

        if expected_value is None:
            assert actual_value is None
        else:
            assert isinstance(actual_value, Decimal)
            assert actual_value.as_tuple().exponent == -8

    assert actual.is_complete is expected.is_complete


# ============================================================
# Exact financial round-trip compatibility
# ============================================================


def test_normalized_candle_persists_exactly(
    db_session: Session,
    persistence_case: tuple[ProviderCandle, int, int],
) -> None:
    """Verify exact values in canonical and initial revision records."""

    provider_candle, series_id, import_id = persistence_case

    normalized = normalize_candle(
        provider_candle,
        series_id=series_id,
        timeframe=Timeframe.H1,
    )

    service = MarketCandleWriteService(db_session)

    assert (
        service.save(
            candle=normalized,
            import_id=import_id,
        )
        == "inserted"
    )

    stored = _load_stored_candle(
        db_session,
        normalized,
    )

    _assert_financial_values(
        stored,
        normalized,
    )

    assert stored.series_id == series_id
    assert stored.timeframe == "H1"
    assert stored.open_time == normalized.open_time
    assert stored.current_revision_number == 1

    revisions = _load_revisions(
        db_session,
        stored.id,
    )

    assert len(revisions) == 1
    assert revisions[0].revision_number == 1
    assert revisions[0].import_id == import_id

    _assert_financial_values(
        revisions[0],
        normalized,
    )


@pytest.mark.parametrize(
    "volume",
    [
        None,
        Decimal("0"),
        Decimal("9999999999999999.99999999"),
    ],
)
def test_volume_round_trip(
    db_session: Session,
    persistence_case: tuple[ProviderCandle, int, int],
    volume: Decimal | None,
) -> None:
    """Preserve missing, zero and maximum supported volume."""

    provider_candle, series_id, import_id = persistence_case

    provider_candle = replace(
        provider_candle,
        volume=volume,
    )

    normalized = normalize_candle(
        provider_candle,
        series_id=series_id,
        timeframe=Timeframe.H1,
    )

    service = MarketCandleWriteService(db_session)

    assert (
        service.save(
            candle=normalized,
            import_id=import_id,
        )
        == "inserted"
    )

    stored = _load_stored_candle(
        db_session,
        normalized,
    )

    revisions = _load_revisions(
        db_session,
        stored.id,
    )

    assert len(revisions) == 1

    _assert_financial_values(stored, normalized)
    _assert_financial_values(revisions[0], normalized)


@pytest.mark.parametrize(
    "price",
    [
        Decimal("0.00000001"),
        Decimal("999999999999.99999999"),
    ],
)
def test_price_storage_boundaries(
    db_session: Session,
    persistence_case: tuple[ProviderCandle, int, int],
    price: Decimal,
) -> None:
    """Verify minimum and maximum supported database prices."""

    provider_candle, series_id, import_id = persistence_case

    # Use a flat candle to preserve valid OHLC relationships.
    provider_candle = replace(
        provider_candle,
        open=price,
        high=price,
        low=price,
        close=price,
    )

    normalized = normalize_candle(
        provider_candle,
        series_id=series_id,
        timeframe=Timeframe.H1,
    )

    service = MarketCandleWriteService(db_session)

    assert (
        service.save(
            candle=normalized,
            import_id=import_id,
        )
        == "inserted"
    )

    stored = _load_stored_candle(
        db_session,
        normalized,
    )

    revisions = _load_revisions(
        db_session,
        stored.id,
    )

    assert len(revisions) == 1

    _assert_financial_values(stored, normalized)
    _assert_financial_values(revisions[0], normalized)


def test_incomplete_candle_round_trip(
    db_session: Session,
    persistence_case: tuple[ProviderCandle, int, int],
) -> None:
    """Verify that an incomplete candle remains incomplete in storage."""

    provider_candle, series_id, import_id = persistence_case

    provider_candle = replace(
        provider_candle,
        is_complete=False,
    )

    normalized = normalize_candle(
        provider_candle,
        series_id=series_id,
        timeframe=Timeframe.H1,
    )

    service = MarketCandleWriteService(db_session)

    assert (
        service.save(
            candle=normalized,
            import_id=import_id,
        )
        == "inserted"
    )

    stored = _load_stored_candle(
        db_session,
        normalized,
    )

    revisions = _load_revisions(
        db_session,
        stored.id,
    )

    assert stored.is_complete is False
    assert len(revisions) == 1
    assert revisions[0].is_complete is False


# ============================================================
# Normalization and historical revision compatibility
# ============================================================


def test_equivalent_decimal_representations_are_unchanged(
    db_session: Session,
    persistence_case: tuple[ProviderCandle, int, int],
) -> None:
    """Prevent unnecessary revisions for equivalent financial values."""

    provider_candle, series_id, import_id = persistence_case

    first = normalize_candle(
        provider_candle,
        series_id=series_id,
        timeframe=Timeframe.H1,
    )

    equivalent_candle = replace(
        provider_candle,
        open=Decimal("3899.9920000000"),
        close=Decimal("3888.9430000000"),
        volume=Decimal("3.6886200000"),
    )

    second = normalize_candle(
        equivalent_candle,
        series_id=series_id,
        timeframe=Timeframe.H1,
    )

    assert first == second

    service = MarketCandleWriteService(db_session)

    assert (
        service.save(
            candle=first,
            import_id=import_id,
        )
        == "inserted"
    )

    assert (
        service.save(
            candle=second,
            import_id=import_id,
        )
        == "unchanged"
    )

    stored = _load_stored_candle(
        db_session,
        first,
    )

    revisions = _load_revisions(
        db_session,
        stored.id,
    )

    assert stored.current_revision_number == 1
    assert len(revisions) == 1

    _assert_financial_values(stored, first)


def test_exact_price_change_requires_authorized_correction(
    db_session: Session,
    persistence_case: tuple[ProviderCandle, int, int],
) -> None:
    """Distinguish a real price change from a representation change."""

    provider_candle, series_id, import_id = persistence_case

    original = normalize_candle(
        provider_candle,
        series_id=series_id,
        timeframe=Timeframe.H1,
    )

    corrected_provider_candle = replace(
        provider_candle,
        close=Decimal("3888.94300001"),
    )

    corrected = normalize_candle(
        corrected_provider_candle,
        series_id=series_id,
        timeframe=Timeframe.H1,
    )

    service = MarketCandleWriteService(db_session)

    assert (
        service.save(
            candle=original,
            import_id=import_id,
        )
        == "inserted"
    )

    with pytest.raises(HistoricalCorrectionRequiredError):
        service.save(
            candle=corrected,
            import_id=import_id,
        )

    stored = _load_stored_candle(
        db_session,
        original,
    )

    assert stored.close == original.close
    assert stored.current_revision_number == 1

    revisions = _load_revisions(
        db_session,
        stored.id,
    )

    assert len(revisions) == 1


def test_authorized_correction_preserves_exact_precision(
    db_session: Session,
    persistence_case: tuple[ProviderCandle, int, int],
) -> None:
    """Preserve both original and corrected exact financial values."""

    provider_candle, series_id, import_id = persistence_case

    original = normalize_candle(
        provider_candle,
        series_id=series_id,
        timeframe=Timeframe.H1,
    )

    corrected = normalize_candle(
        replace(
            provider_candle,
            close=Decimal("3888.94300001"),
        ),
        series_id=series_id,
        timeframe=Timeframe.H1,
    )

    service = MarketCandleWriteService(db_session)

    assert (
        service.save(
            candle=original,
            import_id=import_id,
        )
        == "inserted"
    )

    assert (
        service.save(
            candle=corrected,
            import_id=import_id,
            accept_correction=True,
        )
        == "corrected"
    )

    stored = _load_stored_candle(
        db_session,
        corrected,
    )

    assert stored.current_revision_number == 2

    _assert_financial_values(
        stored,
        corrected,
    )

    revisions = _load_revisions(
        db_session,
        stored.id,
    )

    assert [revision.revision_number for revision in revisions] == [1, 2]

    _assert_financial_values(
        revisions[0],
        original,
    )

    _assert_financial_values(
        revisions[1],
        corrected,
    )


# ============================================================
# Rejection before persistence
# ============================================================


def test_precision_loss_prevents_candle_persistence(
    db_session: Session,
    persistence_case: tuple[ProviderCandle, int, int],
) -> None:
    """Verify the normalize-then-save path rejects unsupported precision."""

    provider_candle, series_id, import_id = persistence_case

    invalid_candle = replace(
        provider_candle,
        close=Decimal("3888.943000001"),
    )

    service = MarketCandleWriteService(db_session)

    with pytest.raises(CandlePrecisionLossError):
        normalized = normalize_candle(
            invalid_candle,
            series_id=series_id,
            timeframe=Timeframe.H1,
        )

        service.save(
            candle=normalized,
            import_id=import_id,
        )

    db_session.flush()

    stored_candles = db_session.scalars(
        select(MarketCandle).where(MarketCandle.series_id == series_id)
    ).all()

    revisions = db_session.scalars(
        select(MarketCandleRevision).where(MarketCandleRevision.import_id == import_id)
    ).all()

    assert len(stored_candles) == 0
    assert len(revisions) == 0
