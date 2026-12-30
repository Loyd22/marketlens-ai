"""Unit tests para sa economic context HTTP endpoints."""

from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.api.economic_context_routes import (
    get_economic_provider_registry,
    get_economic_query_service,
    get_economic_refresh_progress_service,
    get_economic_refresh_registration_service,
)
from app.core.config import get_settings
from app.economic_context.exceptions import (
    ActiveEconomicRefreshConflictError,
    EconomicDataConflictError,
    EconomicRefreshUnavailableError,
    InvalidEconomicContractError,
)
from app.economic_context.http_transport import EconomicHttpTransport
from app.main import app
from app.schemas.economic_context_query import (
    EconomicEventDetailResponse,
    EconomicEventsResponse,
    EconomicEventVersionsResponse,
    EconomicNewsResponse,
    EconomicObservationVersionsResponse,
    EconomicPaginationResponse,
    EconomicSourcesResponse,
)
from app.schemas.economic_refresh import (
    EconomicImportCountsResponse,
    EconomicRefreshProgressResponse,
    EconomicRefreshRegisteredResponse,
    EconomicRefreshStatusResponse,
    EconomicRefreshUnitResponse,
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

BASE_URL = "/api/v1/economic-context"

NOW = datetime(2026, 12, 30, tzinfo=UTC)

START = datetime(2026, 12, 1, tzinfo=UTC)

END = datetime(2026, 12, 29, tzinfo=UTC)

DATE_FILTERS = {
    "start_date": "2026-12-01",
    "end_date": "2026-12-29",
}

REFRESH_PAYLOAD = {
    "requested_start": "2026-12-01T00:00:00Z",
    "requested_end": "2026-12-29T00:00:00Z",
}


def make_pagination() -> EconomicPaginationResponse:
    """Gumawa ng valid pagination response."""

    return EconomicPaginationResponse(
        limit=50,
        offset=0,
        has_more=False,
    )


def make_pending_status() -> EconomicRefreshStatusResponse:
    """Gumawa ng synthetic pending refresh para sa API tests."""

    return EconomicRefreshStatusResponse(
        operation_id=1,
        snapshot_at=NOW,
        status="pending",
        requested_start=START,
        requested_end=END,
        created_at=NOW,
        started_at=None,
        completed_at=None,
        progress=EconomicRefreshProgressResponse(
            total=1,
            pending=1,
            running=0,
            retry_wait=0,
            completed=0,
            partial=0,
            failed=0,
        ),
        counts=EconomicImportCountsResponse(
            received_count=0,
            inserted_count=0,
            duplicate_count=0,
            revision_count=0,
            rejected_count=0,
            conflict_count=0,
        ),
        units=[
            EconomicRefreshUnitResponse(
                unit_id=10,
                provider_code="federal_reserve",
                capability="calendar",
                requested_start=START,
                requested_end=END,
                status="pending",
                max_attempts=3,
                next_retry_at=None,
                attempts=[],
            )
        ],
    )


# ============================================================
# Test fixtures
# ============================================================


@pytest.fixture
def query_service() -> Mock:
    """Gumawa ng mock query service na walang database access."""

    service = Mock(spec=EconomicContextQueryService)

    service.list_sources.return_value = EconomicSourcesResponse(
        snapshot_at=NOW,
        sources=[],
    )

    service.list_events.return_value = EconomicEventsResponse(
        snapshot_at=NOW,
        pagination=make_pagination(),
        items=[],
    )

    service.get_event_detail.return_value = EconomicEventDetailResponse(
        event_id=1,
        event_key="synthetic-fed-event",
        event_type="fed_rate_decision",
        country="US",
        reference_period=None,
        snapshot_at=NOW,
        versions=[],
        observations=[],
    )

    service.list_event_versions.return_value = EconomicEventVersionsResponse(
        snapshot_at=NOW,
        pagination=make_pagination(),
        items=[],
    )

    service.list_observation_versions.return_value = (
        EconomicObservationVersionsResponse(
            snapshot_at=NOW,
            pagination=make_pagination(),
            items=[],
        )
    )

    service.list_news.return_value = EconomicNewsResponse(
        snapshot_at=NOW,
        pagination=make_pagination(),
        items=[],
    )

    return service


@pytest.fixture
def registration_service() -> Mock:
    """Gumawa ng mock refresh registration service."""

    service = Mock(spec=EconomicRefreshRegistrationService)

    service.register.return_value = EconomicRefreshRegisteredResponse(
        operation_id=1,
        created=True,
        status="pending",
        unit_ids=[10],
    )

    return service


@pytest.fixture
def progress_service() -> Mock:
    """Gumawa ng mock progress service."""

    service = Mock(spec=EconomicRefreshProgressService)

    service.get_status.return_value = make_pending_status()

    service.get_active.return_value = None

    service.get_latest.return_value = None

    return service


@pytest.fixture
def client(
    monkeypatch,
    query_service,
    registration_service,
    progress_service,
) -> Iterator[TestClient]:
    """Palitan ang real services habang tumatakbo ang API tests."""

    monkeypatch.setitem(
        app.dependency_overrides,
        get_economic_query_service,
        lambda: query_service,
    )

    monkeypatch.setitem(
        app.dependency_overrides,
        get_economic_refresh_registration_service,
        lambda: registration_service,
    )

    monkeypatch.setitem(
        app.dependency_overrides,
        get_economic_refresh_progress_service,
        lambda: progress_service,
    )

    with TestClient(app) as test_client:
        yield test_client


# ============================================================
# Successful query requests
# ============================================================


def test_list_sources(client, query_service):
    """Tiyaking available ang economic sources endpoint."""

    response = client.get(f"{BASE_URL}/sources")

    assert response.status_code == 200

    assert response.json()["sources"] == []

    query_service.list_sources.assert_called_once_with()


def test_list_events(client, query_service):
    """Tiyaking naipapasa ang event filters sa query service."""

    response = client.get(
        f"{BASE_URL}/events",
        params={
            **DATE_FILTERS,
            "provider_code": "federal_reserve",
            "event_type": "fed_rate_decision",
            "status": "released",
            "limit": 20,
            "offset": 5,
        },
    )

    assert response.status_code == 200

    query = query_service.list_events.call_args.args[0]

    assert query.provider_code == "federal_reserve"

    assert query.event_type == "fed_rate_decision"

    assert query.status == "released"

    assert query.limit == 20

    assert query.offset == 5


def test_get_event_detail(client, query_service):
    """Tiyaking naipapasa ang event ID at provider filter."""

    response = client.get(
        f"{BASE_URL}/events/1",
        params={
            "provider_code": "federal_reserve",
        },
    )

    assert response.status_code == 200

    assert response.json()["event_id"] == 1

    query_service.get_event_detail.assert_called_once_with(
        1,
        provider_code="federal_reserve",
    )


def test_list_event_versions(client, query_service):
    """Tiyaking gumagana ang event version history endpoint."""

    response = client.get(
        f"{BASE_URL}/events/1/versions",
        params={
            "limit": 10,
            "offset": 2,
        },
    )

    assert response.status_code == 200

    event_id, query = query_service.list_event_versions.call_args.args

    assert event_id == 1

    assert query.limit == 10

    assert query.offset == 2


def test_list_observation_versions(client, query_service):
    """Tiyaking gumagana ang observation revision endpoint."""

    response = client.get(
        f"{BASE_URL}/observations/5/versions",
    )

    assert response.status_code == 200

    observation_id, query = query_service.list_observation_versions.call_args.args

    assert observation_id == 5

    assert query.offset == 0


def test_list_news(client, query_service):
    """Tiyaking naipapasa ang economic news filters."""

    response = client.get(
        f"{BASE_URL}/news",
        params={
            **DATE_FILTERS,
            "category": "monetary_policy",
        },
    )

    assert response.status_code == 200

    query = query_service.list_news.call_args.args[0]

    assert query.category == "monetary_policy"


# ============================================================
# Refresh registration
# ============================================================


@pytest.mark.parametrize(
    "created, expected_status",
    [
        (True, 201),
        (False, 200),
    ],
)
def test_register_refresh(
    client,
    registration_service,
    created,
    expected_status,
):
    """I-test ang HTTP status ng bago at reused na operation."""

    registration_service.register.return_value = EconomicRefreshRegisteredResponse(
        operation_id=1,
        created=created,
        status="pending",
        unit_ids=[10],
    )

    response = client.post(
        f"{BASE_URL}/refresh-operations",
        json=REFRESH_PAYLOAD,
    )

    assert response.status_code == expected_status

    assert response.json()["operation_id"] == 1

    assert response.json()["created"] is created

    registration_service.register.assert_called_once()

    request = registration_service.register.call_args.args[0]

    assert request.requested_start == START

    assert request.requested_end == END


# ============================================================
# Refresh progress
# ============================================================


@pytest.mark.parametrize(
    "endpoint, method_name",
    [
        ("active", "get_active"),
        ("latest", "get_latest"),
    ],
)
def test_missing_refresh_returns_null(
    client,
    progress_service,
    endpoint,
    method_name,
):
    """Normal ang null kapag walang matching refresh operation."""

    response = client.get(
        f"{BASE_URL}/refresh-operations/{endpoint}",
    )

    assert response.status_code == 200

    assert response.json() is None

    getattr(
        progress_service,
        method_name,
    ).assert_called_once_with()

    progress_service.get_status.assert_not_called()


@pytest.mark.parametrize(
    "endpoint, method_name",
    [
        ("active", "get_active"),
        ("latest", "get_latest"),
    ],
)
def test_existing_refresh_returns_status(
    client,
    progress_service,
    endpoint,
    method_name,
):
    """Ibalik ang persisted refresh kapag mayroon nito."""

    getattr(
        progress_service,
        method_name,
    ).return_value = make_pending_status()

    response = client.get(
        f"{BASE_URL}/refresh-operations/{endpoint}",
    )

    assert response.status_code == 200

    assert response.json()["operation_id"] == 1


def test_get_refresh_status(client, progress_service):
    """Tiyaking tama ang operation progress response."""

    response = client.get(
        f"{BASE_URL}/refresh-operations/1",
    )

    assert response.status_code == 200

    payload = response.json()

    assert payload["operation_id"] == 1

    assert payload["status"] == "pending"

    assert payload["progress"]["total"] == 1

    assert payload["progress"]["pending"] == 1

    assert payload["units"][0]["unit_id"] == 10

    # Hindi dapat kasama ang internal worker ownership information.
    assert "lease_token" not in response.text

    assert "execution_token" not in response.text

    progress_service.get_status.assert_called_once_with(1)


# ============================================================
# Request validation
# ============================================================


@pytest.mark.parametrize(
    "filters",
    [
        {"start_date": "invalid-date"},
        {"start_date": "2026-12-31"},
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"event_type": "unsupported_event"},
        {"unknown_filter": "unexpected"},
    ],
)
def test_invalid_event_filters(
    client,
    query_service,
    filters,
):
    """Tanggihan ang invalid filters bago tawagin ang service."""

    response = client.get(
        f"{BASE_URL}/events",
        params={
            **DATE_FILTERS,
            **filters,
        },
    )

    assert response.status_code == 422

    query_service.list_events.assert_not_called()


@pytest.mark.parametrize(
    "event_id",
    [
        "0",
        "-1",
        "invalid",
        "9223372036854775808",
    ],
)
def test_invalid_event_id(client, query_service, event_id):
    """Tanggihan ang invalid o overflowing database IDs."""

    response = client.get(
        f"{BASE_URL}/events/{event_id}",
    )

    assert response.status_code == 422

    query_service.get_event_detail.assert_not_called()


@pytest.mark.parametrize(
    "changes",
    [
        {"requested_start": "2026-12-01T00:00:00"},
        {"requested_start": "2026-12-31T00:00:00Z"},
        {"requested_end": "2028-12-31T00:00:00Z"},
        {"unexpected_field": True},
    ],
)
def test_invalid_refresh_request(
    client,
    registration_service,
    changes,
):
    """Tanggihan ang invalid refresh body bago mag-register."""

    response = client.post(
        f"{BASE_URL}/refresh-operations",
        json={
            **REFRESH_PAYLOAD,
            **changes,
        },
    )

    assert response.status_code == 422

    registration_service.register.assert_not_called()


# ============================================================
# Error mapping
# ============================================================


@pytest.mark.parametrize(
    "error, expected_status",
    [
        (
            ActiveEconomicRefreshConflictError(
                "Private conflict details",
            ),
            409,
        ),
        (
            EconomicRefreshUnavailableError(
                "Private provider details",
            ),
            503,
        ),
        (
            InvalidEconomicContractError(
                "Private contract details",
            ),
            422,
        ),
        (
            SQLAlchemyError(
                "Private database details",
            ),
            503,
        ),
        (
            EconomicDataConflictError(
                "Private internal conflict",
            ),
            500,
        ),
    ],
)
def test_refresh_registration_errors(
    client,
    registration_service,
    error,
    expected_status,
):
    """Tiyaking tama ang HTTP mapping at sanitized ang errors."""

    registration_service.register.side_effect = error

    response = client.post(
        f"{BASE_URL}/refresh-operations",
        json=REFRESH_PAYLOAD,
    )

    assert response.status_code == expected_status

    assert str(error) not in response.text


@pytest.mark.parametrize(
    "method_name, endpoint, error",
    [
        (
            "get_event_detail",
            "/events/99",
            EconomicEventNotFoundError("Private event details"),
        ),
        (
            "list_event_versions",
            "/events/99/versions",
            EconomicEventNotFoundError("Private event details"),
        ),
        (
            "list_observation_versions",
            "/observations/99/versions",
            EconomicObservationNotFoundError(
                "Private observation details",
            ),
        ),
    ],
)
def test_missing_economic_record(
    client,
    query_service,
    method_name,
    endpoint,
    error,
):
    """Ibalik ang 404 para sa missing economic records."""

    getattr(query_service, method_name).side_effect = error

    response = client.get(f"{BASE_URL}{endpoint}")

    assert response.status_code == 404

    assert str(error) not in response.text


def test_missing_refresh_operation(client, progress_service):
    """Ibalik ang 404 para sa missing refresh operation."""

    progress_service.get_status.side_effect = EconomicRefreshOperationNotFoundError(
        "Private operation details",
    )

    response = client.get(
        f"{BASE_URL}/refresh-operations/99",
    )

    assert response.status_code == 404

    assert "Private operation details" not in response.text


@pytest.mark.parametrize(
    "error, expected_status",
    [
        (
            SQLAlchemyError("Private database information"),
            503,
        ),
        (
            InvalidStoredEconomicDataError(
                "Private stored economic data",
            ),
            500,
        ),
        (
            InvalidEconomicContractError(
                "Private internal contract error",
            ),
            500,
        ),
    ],
)
def test_query_errors(
    client,
    query_service,
    error,
    expected_status,
):
    """Tiyaking hindi lumalabas ang sensitive query errors."""

    query_service.list_sources.side_effect = error

    response = client.get(f"{BASE_URL}/sources")

    assert response.status_code == expected_status

    assert str(error) not in response.text


def test_invalid_stored_refresh(client, progress_service):
    """Tiyaking 500 ang inconsistent stored refresh data."""

    progress_service.get_status.side_effect = InvalidStoredEconomicRefreshError(
        "Private stored refresh data",
    )

    response = client.get(
        f"{BASE_URL}/refresh-operations/1",
    )

    assert response.status_code == 500

    assert "Private stored refresh data" not in response.text


# ============================================================
# Provider initialization
# ============================================================


def test_registry_initialization_does_not_fetch(monkeypatch):
    """Tiyaking walang provider request sa registry initialization."""

    http_get = Mock(
        side_effect=AssertionError("Unexpected HTTP GET"),
    )

    http_post = Mock(
        side_effect=AssertionError("Unexpected HTTP POST"),
    )

    monkeypatch.setattr(
        EconomicHttpTransport,
        "get",
        http_get,
    )

    monkeypatch.setattr(
        EconomicHttpTransport,
        "post_json",
        http_post,
    )

    settings = get_settings()

    dependency = get_economic_provider_registry(settings)

    try:
        registry = next(dependency)

        assert frozenset(registry.registered_codes()) == (
            settings.enabled_economic_provider_codes()
        )

        http_get.assert_not_called()

        http_post.assert_not_called()

    finally:
        dependency.close()


# ============================================================
# API registration
# ============================================================


@pytest.mark.parametrize(
    "method, endpoint",
    [
        ("get", "/sources"),
        ("get", "/events"),
        ("get", "/events/{event_id}"),
        ("get", "/events/{event_id}/versions"),
        ("get", "/observations/{observation_id}/versions"),
        ("get", "/news"),
        ("post", "/refresh-operations"),
        ("get", "/refresh-operations/active"),
        ("get", "/refresh-operations/latest"),
        ("get", "/refresh-operations/{operation_id}"),
    ],
)
def test_economic_routes_registered(
    client,
    method,
    endpoint,
):
    """Tiyaking registered ang lahat ng economic context routes."""

    response = client.get("/openapi.json")

    assert response.status_code == 200

    paths = response.json()["paths"]

    assert f"{BASE_URL}{endpoint}" in paths

    assert method in paths[f"{BASE_URL}{endpoint}"]
