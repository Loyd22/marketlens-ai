from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.instrument import Instrument


class InstrumentRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_by_id(self, instrument_id: int) -> Instrument | None:
        return self.session.get(Instrument, instrument_id)

    def get_by_symbol(self, symbol: str) -> Instrument | None:
        statement = select(Instrument).where(Instrument.symbol == symbol)

        return self.session.scalar(statement)

    def add(
        self,
        *,
        symbol: str,
        base_currency: str,
        quote_currency: str,
        display_name: str,
    ) -> Instrument:
        instrument = Instrument(
            symbol=symbol,
            base_currency=base_currency,
            quote_currency=quote_currency,
            display_name=display_name,
        )

        self.session.add(instrument)
        self.session.flush()

        return instrument
