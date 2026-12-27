from app.models.base import Base
from app.models.economic_context import (
    EconomicEvent,
    EconomicEventVersion,
    EconomicNewsArticle,
    EconomicObservation,
    EconomicObservationVersion,
    EconomicSource,
)
from app.models.economic_refresh import (
    EconomicImportAttempt,
    EconomicRefreshOperation,
    EconomicRefreshUnit,
)
from app.models.historical_ingestion_operation import (
    HistoricalIngestionOperation,
)
from app.models.historical_ingestion_window import (
    HistoricalIngestionWindow,
)
from app.models.instrument import Instrument
from app.models.market_candle import MarketCandle
from app.models.market_candle_revision import MarketCandleRevision
from app.models.market_data_import import MarketDataImport
from app.models.market_data_series import MarketDataSeries
from app.models.market_data_source import MarketDataSource
from app.models.research_job import ResearchJob
from app.models.research_report import ResearchReport

# Nireregister ang lahat ng SQLAlchemy models para sa metadata.
__all__ = [
    "Base",
    "EconomicEvent",
    "EconomicEventVersion",
    "EconomicImportAttempt",
    "EconomicNewsArticle",
    "EconomicObservation",
    "EconomicObservationVersion",
    "EconomicRefreshOperation",
    "EconomicRefreshUnit",
    "EconomicSource",
    "HistoricalIngestionOperation",
    "HistoricalIngestionWindow",
    "Instrument",
    "MarketCandle",
    "MarketCandleRevision",
    "MarketDataImport",
    "MarketDataSeries",
    "MarketDataSource",
    "ResearchJob",
    "ResearchReport",
]
