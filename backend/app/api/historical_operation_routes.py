"""API endpoints for historical ingestion operations."""

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.database import get_db_session, get_session_factory
from app.market_data.contracts import Timeframe
from app.market_data.exceptions import (
    ActiveHistoricalOperationConflictError,
)
from app.repositories.historical_ingestion_operation_repository import (
    HistoricalIngestionOperationRepository,
)
from app.repositories.historical_ingestion_progress_repository import (
    HistoricalIngestionProgressRepository,
)
from app.schemas.historical_operation_query import (
    HistoricalOperationStatusResponse,
)
from app.schemas.historical_refresh_registration import (
    HistoricalRefreshRegisteredResponse,
    HistoricalRefreshRequest,
)
from app.services.historical_refresh_registration_service import (
    HistoricalRefreshRegistrationService,
    RefreshConfigurationError,
    RefreshSeriesUnsupportedError,
)
from app.services.market_data_query_service import (
    SeriesNotFoundError,
    SeriesUnavailableError,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/market-data/ingestion-operations",
    tags=["Historical Ingestion"],
)


class ActiveHistoricalOperationResponse(BaseModel):
    """Represent an existing active historical ingestion operation."""

    operation_id: int = Field(gt=0)
    series_id: int = Field(gt=0)
    timeframe: Timeframe
    status: Literal["pending", "running", "paused"]


def get_progress_repository(
    session: Annotated[Session, Depends(get_db_session)],
) -> HistoricalIngestionProgressRepository:
    """Create the repository used to read operation progress."""

    return HistoricalIngestionProgressRepository(session)


def get_refresh_registration_service(
    session_factory: Annotated[
        sessionmaker[Session],
        Depends(get_session_factory),
    ],
) -> HistoricalRefreshRegistrationService:
    """Create the service used to register historical refresh requests."""

    return HistoricalRefreshRegistrationService(session_factory)


# IMPORTANT:
# Unahin ang static route na /active bago ang dynamic na /{operation_id}.
# Kung baliktad, ituturing ng FastAPI ang "active" bilang operation_id.
@router.get(
    "/active",
    response_model=ActiveHistoricalOperationResponse | None,
)
def get_active_historical_operation(
    session: Annotated[Session, Depends(get_db_session)],
    series_id: Annotated[int, Query(gt=0)],
    timeframe: Timeframe,
) -> ActiveHistoricalOperationResponse | None:
    """Find the latest active operation for a series and timeframe."""

    try:
        # Hanapin ang pending, running, o paused operation sa database.
        repository = HistoricalIngestionOperationRepository(session)

        operation = repository.find_latest_active_operation(
            series_id=series_id,
            timeframe=timeframe.value,
        )

        # Normal ang None kapag walang active historical download.
        if operation is None:
            return None

        # Ibalik ang minimum information para ma-restore ng frontend ang job.
        return ActiveHistoricalOperationResponse(
            operation_id=operation.id,
            series_id=operation.series_id,
            timeframe=Timeframe(operation.timeframe),
            status=operation.status,
        )

    except SQLAlchemyError as exc:
        # Huwag ilabas ang internal SQL at database details sa API.
        logger.exception(
            "Active historical operation lookup failed for series=%s, timeframe=%s",
            series_id,
            timeframe.value,
        )

        raise HTTPException(
            status_code=503,
            detail="Historical operation database unavailable",
        ) from exc


# Dynamic route pagkatapos ng static route.
@router.get(
    "/{operation_id}",
    response_model=HistoricalOperationStatusResponse,
)
def get_historical_operation_status(
    operation_id: Annotated[int, Path(ge=1)],
    repository: Annotated[
        HistoricalIngestionProgressRepository,
        Depends(get_progress_repository),
    ],
) -> HistoricalOperationStatusResponse:
    """Retrieve persisted operation progress without starting a download."""

    try:
        # Basahin ang latest persisted status at processing statistics.
        snapshot = repository.get_snapshot(operation_id)

    except SQLAlchemyError as exc:
        # Huwag ilabas ang database connection details sa frontend.
        logger.exception(
            "Historical operation status lookup failed for operation %s",
            operation_id,
        )

        raise HTTPException(
            status_code=503,
            detail="Historical ingestion status is unavailable",
        ) from exc

    # HTTP 404 kapag hindi existing ang requested operation ID.
    if snapshot is None:
        raise HTTPException(
            status_code=404,
            detail="Historical ingestion operation not found",
        )

    return HistoricalOperationStatusResponse.from_snapshot(snapshot)


@router.post(
    "",
    response_model=HistoricalRefreshRegisteredResponse,
    status_code=status.HTTP_201_CREATED,
)
def register_historical_refresh(
    request: HistoricalRefreshRequest,
    service: Annotated[
        HistoricalRefreshRegistrationService,
        Depends(get_refresh_registration_service),
    ],
) -> HistoricalRefreshRegisteredResponse:
    """Register a bounded historical refresh without executing it."""

    try:
        # Gumawa ng durable operation na ipoproseso ng separate worker.
        return service.register(request)

    except (SeriesNotFoundError, SeriesUnavailableError) as exc:
        # Hindi available ang selected market-data series.
        raise HTTPException(
            status_code=404,
            detail="Market data series not found",
        ) from exc

    except RefreshSeriesUnsupportedError as exc:
        # Hindi supported ang requested series o historical refresh.
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc

    except RefreshConfigurationError as exc:
        # May configuration problem; huwag ilabas ang sensitive details.
        logger.error(
            "Historical refresh configuration rejected: %s",
            exc,
        )

        raise HTTPException(
            status_code=503,
            detail="Historical refresh is unavailable",
        ) from exc

    except SQLAlchemyError as exc:
        # Database failure habang nagre-register ng operation.
        logger.exception("Historical refresh registration failed")

        raise HTTPException(
            status_code=503,
            detail="Historical refresh database is unavailable",
        ) from exc

    except ActiveHistoricalOperationConflictError as exc:
        # May overlapping active refresh na; huwag gumawa ng duplicate job.
        raise HTTPException(
            status_code=409,
            detail="An overlapping refresh is already pending, running, or paused",
        ) from exc
