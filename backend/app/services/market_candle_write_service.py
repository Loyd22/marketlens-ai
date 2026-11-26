from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal

from sqlalchemy.orm import Session

from app.models.market_candle_revision import MarketCandleRevision
from app.models.market_data_import import MarketDataImport
from app.repositories.market_candle_repository import (
    MarketCandleRepository,
)

WriteOutcome = Literal["inserted", "unchanged", "corrected"]


class HistoricalCorrectionRequiredError(ValueError):
    """An existing historical candle differs from the incoming data."""


class CandleRevisionIntegrityError(RuntimeError):
    """A candle's accepted revision history is inconsistent."""


@dataclass(frozen=True)
class CandleInput:
    series_id: int
    timeframe: str
    open_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal | None
    is_complete: bool = True


class MarketCandleWriteService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.repository = MarketCandleRepository(session)

    def save(
        self,
        *,
        candle: CandleInput,
        import_id: int,
        accept_correction: bool = False,
    ) -> WriteOutcome:
        """
        Persist one candle and its revision.

        The caller must provide an active transaction and commit
        only after all related operations succeed.
        """
        if candle.open_time.tzinfo is None or candle.open_time.utcoffset() is None:
            raise ValueError("Candle timestamp must be timezone-aware")

        import_record = self.session.get(MarketDataImport, import_id)

        if import_record is None:
            raise ValueError("Import record does not exist")

        if (
            import_record.series_id != candle.series_id
            or import_record.timeframe != candle.timeframe
        ):
            raise ValueError("Candle does not match import identity")

        if not (
            import_record.requested_start
            <= candle.open_time
            < import_record.requested_end
        ):
            raise ValueError("Candle falls outside import range")

        candle_id = self.repository.insert_if_absent(
            series_id=candle.series_id,
            timeframe=candle.timeframe,
            open_time=candle.open_time,
            open_price=candle.open,
            high=candle.high,
            low=candle.low,
            close=candle.close,
            volume=candle.volume,
            is_complete=candle.is_complete,
        )

        if candle_id is not None:
            self.session.add(
                MarketCandleRevision(
                    candle_id=candle_id,
                    revision_number=1,
                    open=candle.open,
                    high=candle.high,
                    low=candle.low,
                    close=candle.close,
                    volume=candle.volume,
                    is_complete=candle.is_complete,
                    import_id=import_id,
                    reason="initial_import",
                )
            )
            self.session.flush()
            return "inserted"

        current = self.repository.get_by_identity_for_update(
            series_id=candle.series_id,
            timeframe=candle.timeframe,
            open_time=candle.open_time,
        )

        if current is None:
            raise CandleRevisionIntegrityError(
                "Conflicting candle could not be retrieved"
            )

        revision = (
            self.session.query(MarketCandleRevision)
            .filter_by(
                candle_id=current.id,
                revision_number=current.current_revision_number,
            )
            .one_or_none()
        )

        if revision is None:
            raise CandleRevisionIntegrityError(
                "Current candle has no matching revision"
            )

        current_values = (
            current.open,
            current.high,
            current.low,
            current.close,
            current.volume,
            current.is_complete,
        )
        incoming_values = (
            candle.open,
            candle.high,
            candle.low,
            candle.close,
            candle.volume,
            candle.is_complete,
        )

        if current_values == incoming_values:
            return "unchanged"

        if not accept_correction:
            raise HistoricalCorrectionRequiredError(
                "Existing candle differs; explicit correction required"
            )

        next_revision = current.current_revision_number + 1

        self.session.add(
            MarketCandleRevision(
                candle_id=current.id,
                revision_number=next_revision,
                open=candle.open,
                high=candle.high,
                low=candle.low,
                close=candle.close,
                volume=candle.volume,
                is_complete=candle.is_complete,
                import_id=import_id,
                reason="accepted_correction",
            )
        )

        current.open = candle.open
        current.high = candle.high
        current.low = candle.low
        current.close = candle.close
        current.volume = candle.volume
        current.is_complete = candle.is_complete
        current.current_revision_number = next_revision
        current.updated_at = datetime.now(timezone.utc)

        self.session.flush()

        return "corrected"
