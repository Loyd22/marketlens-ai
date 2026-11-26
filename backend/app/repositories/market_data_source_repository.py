from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.market_data_source import MarketDataSource


class MarketDataSourceRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_by_id(self, source_id: int) -> MarketDataSource | None:
        return self.session.get(MarketDataSource, source_id)

    def get_by_code(self, code: str) -> MarketDataSource | None:
        statement = select(MarketDataSource).where(MarketDataSource.code == code)

        return self.session.scalar(statement)

    def add(
        self,
        *,
        code: str,
        name: str,
        description: str | None = None,
    ) -> MarketDataSource:
        source = MarketDataSource(
            code=code,
            name=name,
            description=description,
        )

        self.session.add(source)
        self.session.flush()

        return source
