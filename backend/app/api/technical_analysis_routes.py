"""HTTP endpoints for deterministic technical analysis."""

import logging
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import get_session_factory
from app.schemas.technical_analysis import (
    TechnicalAnalysisRequest,
    TechnicalAnalysisResponse,
    build_technical_analysis_response,
)
from app.services.market_data_query_service import (
    SeriesNotFoundError,
    SeriesUnavailableError,
)
from app.services.technical_analysis_service import (
    InvalidStoredMarketDataError,
    TechnicalAnalysisService,
)
from app.technical_analysis.exceptions import (
    AnalysisLimitExceededError,
    InvalidAnalysisSpecError,
    InvalidIndicatorConfigError,
    TechnicalAnalysisError,
)

logger = logging.getLogger(__name__)


router = APIRouter(
    prefix="/api/v1/technical-analysis",
    tags=["Technical Analysis"],
)


def get_technical_analysis_service() -> TechnicalAnalysisService:
    """Gumagawa ng technical analysis service gamit ang session factory."""

    try:
        session_factory = get_session_factory()

        return TechnicalAnalysisService(
            session_factory=session_factory,
        )

    except SQLAlchemyError as exc:
        logger.exception("Technical analysis service initialization failed")

        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        ) from exc


@router.post(
    "/calculate",
    response_model=TechnicalAnalysisResponse,
    status_code=status.HTTP_200_OK,
    responses={
        404: {"description": "Market data series not found"},
        500: {"description": "Technical analysis failed"},
        503: {"description": "Database unavailable"},
    },
)
def calculate_technical_analysis(
    request: TechnicalAnalysisRequest,
    service: Annotated[
        TechnicalAnalysisService,
        Depends(get_technical_analysis_service),
    ],
) -> TechnicalAnalysisResponse:
    """Kumakalkula ng indicators at optional market structure."""

    try:
        # Gumawa ng analysis specification gamit ang server-derived cutoff.
        spec = request.to_spec(
            now=datetime.now(UTC),
        )

        # I-execute ang historical retrieval at calculation workflow.
        result = service.calculate(
            series_id=request.series_id,
            timeframe=request.timeframe,
            spec=spec,
        )

    except (
        SeriesNotFoundError,
        SeriesUnavailableError,
    ) as exc:
        # Parehong 404 para sa missing at inactive financial series.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Market data series not found",
        ) from exc

    except (
        InvalidAnalysisSpecError,
        InvalidIndicatorConfigError,
        AnalysisLimitExceededError,
    ) as exc:
        # Invalid client request o lumampas sa calculation limits.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    except SQLAlchemyError as exc:
        # Huwag ilabas ang SQL o database connection details sa client.
        logger.exception(
            "Technical analysis database failure for series=%s, timeframe=%s",
            request.series_id,
            request.timeframe.value,
        )

        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        ) from exc

    except (
        InvalidStoredMarketDataError,
        TechnicalAnalysisError,
        ValidationError,
    ) as exc:
        # Invalid stored data o internal calculation failure.
        logger.exception(
            "Technical analysis failed for series=%s, timeframe=%s",
            request.series_id,
            request.timeframe.value,
        )

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Technical analysis failed",
        ) from exc

    try:
        # I-convert ang internal result sa public API response.
        return build_technical_analysis_response(result)

    except ValueError as exc:
        # Internal response mapping o schema validation failure.
        logger.exception(
            "Technical analysis response mapping failed for series=%s",
            request.series_id,
        )

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Technical analysis failed",
        ) from exc
