"""Integration tests para sa economic refresh planning service."""

from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.economic_context.exceptions import (
    EconomicDataConflictError,
    InvalidEconomicContractError,
)
from app.economic_context.http_transport import (
    EconomicHttpTransport,
)
from app.economic_context.provider_contracts import (
    EconomicProviderCapability,
)
from app.economic_context.provider_factory import (
    create_economic_provider_registry,
)
from app.models.economic_refresh import EconomicRefreshUnit
from app.repositories.economic_refresh_operation_repository import (
    EconomicRefreshOperationRepository,
)
from app.repositories.economic_refresh_unit_repository import (
    EconomicRefreshUnitRepository,
)
from app.services.economic_refresh_planning_service import (
    EconomicRefreshPlanningService,
)
from app.services.economic_source_initialization_service import (
    EconomicSourceInitializationService,
)

AS_OF = datetime(2026, 3, 15, tzinfo=UTC)

START = datetime(2026, 3, 1, tzinfo=UTC)

END = datetime(2026, 3, 10, tzinfo=UTC)


@pytest.fixture
def services(db_session: Session):
    """Ihanda ang services gamit ang isolated test database."""

    settings = Settings(
        postgres_db="marketlens_test",
        postgres_user="test",
        postgres_password="test",
        economic_bls_enabled=False,
        economic_federal_reserve_enabled=True,
    )

    transport = Mock(spec=EconomicHttpTransport)

    registry = create_economic_provider_registry(
        settings,
        transport,
    )

    initializer = EconomicSourceInitializationService(
        db_session,
        registry,
    )

    initializer.initialize()

    initializer.set_source_active(
        "bls",
        is_active=False,
    )

    initializer.set_source_active(
        "federal_reserve",
        is_active=True,
    )

    planner = EconomicRefreshPlanningService(
        db_session,
        registry,
    )

    return planner, initializer, transport


def test_plan_contains_only_enabled_provider(
    services,
) -> None:
    """Federal Reserve lamang ang dapat kasama sa initial plan."""

    planner, _, transport = services

    plans = planner.build_plan(
        requested_start=START,
        requested_end=END,
        as_of=AS_OF,
    )

    assert len(plans) == 3

    assert {plan.provider_code for plan in plans} == {"federal_reserve"}

    assert tuple(plan.capability for plan in plans) == (
        EconomicProviderCapability.CALENDAR,
        EconomicProviderCapability.OBSERVATIONS,
        EconomicProviderCapability.NEWS,
    )

    transport.get.assert_not_called()


def test_plan_limits_historical_tasks_to_as_of(
    services,
) -> None:
    """Huwag isama ang future period sa observations at news."""

    planner, _, _ = services

    future_end = AS_OF + timedelta(days=10)

    plans = planner.build_plan(
        requested_start=START,
        requested_end=future_end,
        as_of=AS_OF,
    )

    by_capability = {plan.capability: plan for plan in plans}

    assert (
        by_capability[EconomicProviderCapability.CALENDAR].requested_end == future_end
    )

    assert by_capability[EconomicProviderCapability.OBSERVATIONS].requested_end == AS_OF

    assert by_capability[EconomicProviderCapability.NEWS].requested_end == AS_OF


def test_future_only_plan_contains_calendar(
    services,
) -> None:
    """Calendar lamang ang dapat gamitin sa future-only range."""

    planner, _, _ = services

    plans = planner.build_plan(
        requested_start=AS_OF + timedelta(days=1),
        requested_end=AS_OF + timedelta(days=10),
        as_of=AS_OF,
    )

    assert len(plans) == 1

    assert plans[0].capability == (EconomicProviderCapability.CALENDAR)


def test_enqueue_creates_operation_and_units(
    services,
    db_session: Session,
) -> None:
    """Dapat magkasamang ma-create ang operation at units."""

    planner, _, transport = services

    result = planner.enqueue(
        requested_start=START,
        requested_end=END,
    )

    operations = EconomicRefreshOperationRepository(db_session)

    units = EconomicRefreshUnitRepository(db_session)

    operation = operations.get_by_id(result.operation_id)

    assert operation is not None
    assert operation.status == "pending"
    assert result.created is True

    stored_units = units.list_units(operation.id)

    assert len(stored_units) == 3

    assert all(unit.status == "pending" for unit in stored_units)

    assert all(unit.max_attempts == 3 for unit in stored_units)

    assert tuple(unit.id for unit in stored_units) == result.unit_ids

    transport.get.assert_not_called()


def test_duplicate_enqueue_preserves_existing_units(
    services,
) -> None:
    """Hindi dapat gumawa ng duplicate refresh operations."""

    planner, _, _ = services

    first = planner.enqueue(
        requested_start=START,
        requested_end=END,
    )

    second = planner.enqueue(
        requested_start=START,
        requested_end=END,
    )

    assert first.created is True
    assert second.created is False

    assert first.operation_id == second.operation_id
    assert first.unit_ids == second.unit_ids


def test_conflicting_active_refresh_is_rejected(
    services,
) -> None:
    """Hindi dapat pagsamahin ang magkaibang requested ranges."""

    planner, _, _ = services

    planner.enqueue(
        requested_start=START,
        requested_end=END,
    )

    with pytest.raises(EconomicDataConflictError):
        planner.enqueue(
            requested_start=START,
            requested_end=END + timedelta(days=1),
        )


def test_reject_enqueue_without_available_sources(
    services,
    db_session: Session,
) -> None:
    """Walang orphan operation kapag walang available provider."""

    planner, initializer, _ = services

    initializer.set_source_active(
        "federal_reserve",
        is_active=False,
    )

    with pytest.raises(InvalidEconomicContractError):
        planner.enqueue(
            requested_start=START,
            requested_end=END,
        )

    operations = EconomicRefreshOperationRepository(db_session)

    assert operations.get_active() is None


def test_existing_plan_is_not_changed_by_source_suspension(
    services,
) -> None:
    """Panatilihin ang original plan kahit magbago ang availability."""

    planner, initializer, _ = services

    first = planner.enqueue(
        requested_start=START,
        requested_end=END,
    )

    initializer.set_source_active(
        "federal_reserve",
        is_active=False,
    )

    second = planner.enqueue(
        requested_start=START,
        requested_end=END,
    )

    assert second.created is False
    assert second.operation_id == first.operation_id
    assert second.unit_ids == first.unit_ids


def test_unit_creation_failure_rolls_back_operation(
    services,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """I-rollback ang operation at units kapag pumalya ang planning."""

    planner, _, _ = services

    original = EconomicRefreshUnitRepository.add_unit

    calls = 0

    before_count = db_session.scalar(select(func.count(EconomicRefreshUnit.id)))

    def failing_add_unit(
        repository,
        **kwargs,
    ):
        """Gumawa ng synthetic failure sa ikalawang unit."""

        nonlocal calls

        calls += 1

        if calls == 2:
            raise RuntimeError("Synthetic unit creation failure.")

        return original(repository, **kwargs)

    monkeypatch.setattr(
        EconomicRefreshUnitRepository,
        "add_unit",
        failing_add_unit,
    )

    with pytest.raises(RuntimeError):
        planner.enqueue(
            requested_start=START,
            requested_end=END,
        )

    operations = EconomicRefreshOperationRepository(db_session)

    assert operations.get_active() is None

    after_count = db_session.scalar(select(func.count(EconomicRefreshUnit.id)))

    assert before_count == after_count


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (END, START),
        (START, START),
        (
            datetime(2026, 3, 1),
            END,
        ),
        (
            START,
            START + timedelta(days=367),
        ),
    ],
)
def test_reject_invalid_refresh_range(
    services,
    start: datetime,
    end: datetime,
) -> None:
    """Tanggihan ang invalid o sobrang laking refresh range."""

    planner, _, _ = services

    with pytest.raises(InvalidEconomicContractError):
        planner.enqueue(
            requested_start=start,
            requested_end=end,
        )
