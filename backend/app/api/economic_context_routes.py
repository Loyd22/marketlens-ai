"""HTTP endpoints para sa economic context at refresh operations."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Path,
    Query,
    Response,
    status,
)
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.database import get_session_factory
from app.economic_context.exceptions import (
    ActiveEconomicRefreshConflictError,
    EconomicContextError,
    EconomicRefreshUnavailableError,
    InvalidEconomicContractError,
)
from app.economic_context.http_transport import EconomicHttpTransport
from app.economic_context.provider_factory import (
    create_economic_provider_registry,
)
from app.economic_context.provider_registry import (
    EconomicProviderRegistry,
)
from app.schemas.economic_context_query import (
    MAX_DATABASE_ID,
    EconomicEventDetailResponse,
    EconomicEventsQuery,
    EconomicEventsResponse,
    EconomicEventVersionsQuery,
    EconomicEventVersionsResponse,
    EconomicNewsQuery,
    EconomicNewsResponse,
    EconomicObservationVersionsResponse,
    EconomicPaginationQuery,
    EconomicProviderQuery,
    EconomicSourcesResponse,
)
from app.schemas.economic_refresh import (
    EconomicRefreshRegisteredResponse,
    EconomicRefreshRequest,
    EconomicRefreshStatusResponse,
)
from app.services.economic_context_query_service import (
    EconomicContextQueryService,
    EconomicEventNotFoundError,
    EconomicObservationNotFoundError,
    InvalidStoredEconomicDataError,
)
from app.services.economic_refresh_progress_service import (
    EconomicRefreshOperationNotFoundError,
    EconomicRefreshProgressService,
    InvalidStoredEconomicRefreshError,
)
from app.services.economic_refresh_registration_service import (
    EconomicRefreshRegistrationService,
)

logger = logging.getLogger(__name__)


router = APIRouter(
    prefix="/api/v1/economic-context",
    tags=["Economic Context"],
    responses={
        500: {"description": "Economic context request failed"},
        503: {"description": "Economic context unavailable"},
    },
)


# ============================================================
# Dependency injection
# ============================================================


def get_economic_provider_registry(
    settings: Annotated[Settings, Depends(get_settings)],
) -> Iterator[EconomicProviderRegistry]:
    """Ihanda ang configured providers nang walang network request."""

    with EconomicHttpTransport(settings) as transport:
        try:
            registry = create_economic_provider_registry(
                settings=settings,
                transport=transport,
            )

        except EconomicContextError as exc:
            logger.error(
                "Economic provider initialization failed: %s",
                type(exc).__name__,
            )

            raise HTTPException(
                status_code=503,
                detail="Economic provider configuration unavailable",
            ) from exc

        # Isasara ang transport pagkatapos gamitin ng request.
        yield registry


def get_economic_query_service(
    session_factory: Annotated[
        sessionmaker[Session],
        Depends(get_session_factory),
    ],
    registry: Annotated[
        EconomicProviderRegistry,
        Depends(get_economic_provider_registry),
    ],
) -> EconomicContextQueryService:
    """Gumawa ng service para sa economic data retrieval."""

    return EconomicContextQueryService(
        session_factory=session_factory,
        registry=registry,
    )


def get_economic_refresh_registration_service(
    session_factory: Annotated[
        sessionmaker[Session],
        Depends(get_session_factory),
    ],
    registry: Annotated[
        EconomicProviderRegistry,
        Depends(get_economic_provider_registry),
    ],
) -> EconomicRefreshRegistrationService:
    """Gumawa ng service para sa refresh registration."""

    return EconomicRefreshRegistrationService(
        session_factory=session_factory,
        registry=registry,
    )


def get_economic_refresh_progress_service(
    session_factory: Annotated[
        sessionmaker[Session],
        Depends(get_session_factory),
    ],
) -> EconomicRefreshProgressService:
    """Gumawa ng service para sa persisted refresh progress."""

    return EconomicRefreshProgressService(
        session_factory=session_factory,
    )


# Reusable dependencies para hindi paulit-ulit ang declarations.

QueryService = Annotated[
    EconomicContextQueryService,
    Depends(get_economic_query_service),
]

RegistrationService = Annotated[
    EconomicRefreshRegistrationService,
    Depends(get_economic_refresh_registration_service),
]

ProgressService = Annotated[
    EconomicRefreshProgressService,
    Depends(get_economic_refresh_progress_service),
]

DatabaseId = Annotated[
    int,
    Path(ge=1, le=MAX_DATABASE_ID),
]


# ============================================================
# API error handling
# ============================================================


@contextmanager
def _economic_api_errors(
    *,
    registration: bool = False,
) -> Iterator[None]:
    """I-convert ang domain at database errors sa ligtas na HTTP responses."""

    try:
        yield

    except EconomicEventNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail="Economic event not found",
        ) from exc

    except EconomicObservationNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail="Economic observation not found",
        ) from exc

    except EconomicRefreshOperationNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail="Economic refresh operation not found",
        ) from exc

    except ActiveEconomicRefreshConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail="A conflicting economic refresh is already active",
        ) from exc

    except EconomicRefreshUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail="Economic refresh is unavailable",
        ) from exc

    except InvalidEconomicContractError as exc:
        # Invalid registration request ay client error.
        if registration:
            raise HTTPException(
                status_code=422,
                detail="Invalid economic refresh request",
            ) from exc

        # Invalid internal contract habang nagbabasa ay server error.
        logger.error(
            "Economic query contract failure: %s",
            type(exc).__name__,
        )

        raise HTTPException(
            status_code=500,
            detail="Economic context request failed",
        ) from exc

    except SQLAlchemyError as exc:
        # Huwag ilabas ang internal SQL o database credentials.
        logger.error(
            "Economic context database failure: %s",
            type(exc).__name__,
        )

        raise HTTPException(
            status_code=503,
            detail="Economic context database unavailable",
        ) from exc

    except (
        InvalidStoredEconomicDataError,
        InvalidStoredEconomicRefreshError,
        ValidationError,
        EconomicContextError,
    ) as exc:
        # Huwag ilabas ang internal data at diagnostic details.
        logger.error(
            "Economic context internal failure: %s",
            type(exc).__name__,
        )

        raise HTTPException(
            status_code=500,
            detail="Economic context request failed",
        ) from exc


# ============================================================
# Economic sources
# ============================================================


@router.get(
    "/sources",
    response_model=EconomicSourcesResponse,
)
def list_economic_sources(
    service: QueryService,
) -> EconomicSourcesResponse:
    """Ibalik ang provider availability at retrieval history."""

    with _economic_api_errors():
        return service.list_sources()


# ============================================================
# Economic events
# ============================================================


@router.get(
    "/events",
    response_model=EconomicEventsResponse,
)
def list_economic_events(
    query: Annotated[EconomicEventsQuery, Query()],
    service: QueryService,
) -> EconomicEventsResponse:
    """Ibalik ang economic calendar gamit ang validated filters."""

    with _economic_api_errors():
        return service.list_events(query)


@router.get(
    "/events/{event_id}",
    response_model=EconomicEventDetailResponse,
    responses={
        404: {"description": "Economic event not found"},
    },
)
def get_economic_event(
    event_id: DatabaseId,
    query: Annotated[EconomicProviderQuery, Query()],
    service: QueryService,
) -> EconomicEventDetailResponse:
    """Ibalik ang event details at related economic observations."""

    with _economic_api_errors():
        return service.get_event_detail(
            event_id,
            provider_code=query.provider_code,
        )


@router.get(
    "/events/{event_id}/versions",
    response_model=EconomicEventVersionsResponse,
    responses={
        404: {"description": "Economic event not found"},
    },
)
def list_economic_event_versions(
    event_id: DatabaseId,
    query: Annotated[EconomicEventVersionsQuery, Query()],
    service: QueryService,
) -> EconomicEventVersionsResponse:
    """Ibalik ang historical versions ng economic event."""

    with _economic_api_errors():
        return service.list_event_versions(
            event_id,
            query,
        )


# ============================================================
# Economic observations
# ============================================================


@router.get(
    "/observations/{observation_id}/versions",
    response_model=EconomicObservationVersionsResponse,
    responses={
        404: {"description": "Economic observation not found"},
    },
)
def list_economic_observation_versions(
    observation_id: DatabaseId,
    query: Annotated[EconomicPaginationQuery, Query()],
    service: QueryService,
) -> EconomicObservationVersionsResponse:
    """Ibalik ang historical economic observation revisions."""

    with _economic_api_errors():
        return service.list_observation_versions(
            observation_id,
            query,
        )


# ============================================================
# Economic news
# ============================================================


@router.get(
    "/news",
    response_model=EconomicNewsResponse,
)
def list_economic_news(
    query: Annotated[EconomicNewsQuery, Query()],
    service: QueryService,
) -> EconomicNewsResponse:
    """Ibalik ang economic news gamit ang date at category filters."""

    with _economic_api_errors():
        return service.list_news(query)


# ============================================================
# Economic refresh registration
# ============================================================


@router.post(
    "/refresh-operations",
    response_model=EconomicRefreshRegisteredResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {
            "model": EconomicRefreshRegisteredResponse,
            "description": "Existing refresh operation reused",
        },
        409: {
            "description": "Conflicting active refresh operation",
        },
    },
)
def register_economic_refresh(
    request: EconomicRefreshRequest,
    response: Response,
    service: RegistrationService,
) -> EconomicRefreshRegisteredResponse:
    """Mag-register ng refresh nang hindi direktang nag-i-ingest."""

    with _economic_api_errors(registration=True):
        result = service.register(request)

        # 201 para sa bagong operation; 200 kapag reused.
        response.status_code = (
            status.HTTP_201_CREATED if result.created else status.HTTP_200_OK
        )

        return result


# ============================================================
# Economic refresh progress
# ============================================================


# Unahin ang static routes bago ang dynamic operation ID route.


@router.get(
    "/refresh-operations/active",
    response_model=EconomicRefreshStatusResponse | None,
)
def get_active_economic_refresh(
    service: ProgressService,
) -> EconomicRefreshStatusResponse | None:
    """Hanapin ang kasalukuyang active refresh operation."""

    with _economic_api_errors():
        return service.get_active()


@router.get(
    "/refresh-operations/latest",
    response_model=EconomicRefreshStatusResponse | None,
)
def get_latest_economic_refresh(
    service: ProgressService,
) -> EconomicRefreshStatusResponse | None:
    """Kunin ang pinakahuling registered refresh operation."""

    with _economic_api_errors():
        return service.get_latest()


@router.get(
    "/refresh-operations/{operation_id}",
    response_model=EconomicRefreshStatusResponse,
    responses={
        404: {"description": "Economic refresh operation not found"},
    },
)
def get_economic_refresh_status(
    operation_id: DatabaseId,
    service: ProgressService,
) -> EconomicRefreshStatusResponse:
    """Ibalik ang persisted progress ng isang refresh operation."""

    with _economic_api_errors():
        return service.get_status(operation_id)
