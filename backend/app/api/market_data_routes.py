"""Read-only HTTP endpoints for registered market-data series and candles."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.database import get_db_session
from app.schemas.market_data_query import (
    CandlePageResponse,
    CandleQueryParams,
    SeriesMetadata,
)
from app.services.market_data_query_service import (
    MarketDataQueryService,
    SeriesNotFoundError,
    SeriesUnavailableError,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/market-data",
    tags=["Market Data"],
)


def get_query_service(
    session: Annotated[Session, Depends(get_db_session)],
) -> MarketDataQueryService:
    """Create a read-only query service using the request's DB session."""
    return MarketDataQueryService(session)


@router.get(
    "/series",
    response_model=list[SeriesMetadata],
)
def list_market_data_series(
    service: Annotated[
        MarketDataQueryService,
        Depends(get_query_service),
    ],
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
) -> list[SeriesMetadata]:
    """Discover registered series with active instruments and sources."""
    try:
        return service.list_series_metadata(limit=limit)

    except SQLAlchemyError as exc:
        # Keep SQL and connection details out of the public API response.
        logger.exception("Market-data series discovery failed")
        raise HTTPException(
            status_code=503,
            detail="Database unavailable",
        ) from exc


@router.get(
    "/candles",
    response_model=CandlePageResponse,
)
def get_market_data_candles(
    query: Annotated[CandleQueryParams, Query()],
    service: Annotated[
        MarketDataQueryService,
        Depends(get_query_service),
    ],
) -> CandlePageResponse:
    """Retrieve a validated historical candle page for the dashboard."""
    try:
        return service.get_candle_page(query=query)

    except (SeriesNotFoundError, SeriesUnavailableError) as exc:
        # Do not disclose whether a missing series is registered but inactive.
        raise HTTPException(
            status_code=404,
            detail="Market data series not found",
        ) from exc

    except SQLAlchemyError as exc:
        # Report database failure without exposing internal SQL details.
        logger.exception("Historical candle query failed")
        raise HTTPException(
            status_code=503,
            detail="Database unavailable",
        ) from exc
