"""Integration tests para sa economic identity repositories."""

from dataclasses import replace
from datetime import date, datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.economic_context.contracts import (
    EconomicCountry,
    EconomicEvent,
    EconomicEventStatus,
    EconomicEventType,
    EconomicProvenance,
)
from app.economic_context.exceptions import (
    EconomicDataConflictError,
    InvalidEconomicContractError,
)
from app.repositories.economic_event_repository import (
    EconomicEventRepository,
)
from app.repositories.economic_source_repository import (
    EconomicSourceRepository,
)


@pytest.fixture
def source_code() -> str:
    """Gumagawa ng unique test provider code."""

    return f"test_{uuid4().hex}"


@pytest.fixture
def monthly_event() -> EconomicEvent:
    """Gumagawa ng sample CPI event contract."""

    return EconomicEvent(
        event_key=f"test-cpi-{uuid4().hex}",
        event_type=EconomicEventType.CPI_RELEASE,
        country=EconomicCountry.US,
        title="Test CPI Release",
        status=EconomicEventStatus.SCHEDULED,
        reference_period=date(2099, 2, 1),
        provenance=EconomicProvenance(
            provider_code="bls",
            publisher="Test Publisher",
            retrieved_at=datetime.now(timezone.utc),
        ),
    )


def test_register_economic_source(
    db_session: Session,
    source_code: str,
) -> None:
    """Tinitiyak na nareregister ang bagong provider."""

    repository = EconomicSourceRepository(db_session)

    source, created = repository.register(
        code=source_code,
        name="Test Provider",
    )

    assert created is True
    assert source.id > 0
    assert source.is_active is False

    assert repository.get_by_code(source_code) == source
    assert repository.get_by_id(source.id) == source


def test_source_registration_is_idempotent(
    db_session: Session,
    source_code: str,
) -> None:
    """Tinitiyak na walang duplicate provider registration."""

    repository = EconomicSourceRepository(db_session)

    first, first_created = repository.register(
        code=source_code,
        name="Test Provider",
    )

    second, second_created = repository.register(
        code=source_code,
        name="Test Provider",
    )

    assert first_created is True
    assert second_created is False
    assert first.id == second.id


def test_conflicting_source_registration(
    db_session: Session,
    source_code: str,
) -> None:
    """Tinitiyak na rejected ang conflicting provider metadata."""

    repository = EconomicSourceRepository(db_session)

    repository.register(
        code=source_code,
        name="Original Provider",
    )

    with pytest.raises(EconomicDataConflictError):
        repository.register(
            code=source_code,
            name="Conflicting Provider",
        )

    existing = repository.get_by_code(source_code)

    assert existing is not None
    assert existing.name == "Original Provider"


@pytest.mark.parametrize(
    "code",
    ["", "BLS", "invalid code", "invalid-code"],
)
def test_invalid_source_code(
    db_session: Session,
    code: str,
) -> None:
    """Tinitiyak na rejected ang invalid provider codes."""

    repository = EconomicSourceRepository(db_session)

    with pytest.raises(InvalidEconomicContractError):
        repository.register(
            code=code,
            name="Test Provider",
        )


def test_source_activation(
    db_session: Session,
    source_code: str,
) -> None:
    """Tinitiyak na explicit ang provider activation."""

    repository = EconomicSourceRepository(db_session)

    source, _ = repository.register(
        code=source_code,
        name="Test Provider",
    )

    active_source = repository.set_active(
        source_id=source.id,
        is_active=True,
    )

    assert active_source.is_active is True

    inactive_source = repository.set_active(
        source_id=source.id,
        is_active=False,
    )

    assert inactive_source.is_active is False


def test_list_active_sources(
    db_session: Session,
    source_code: str,
) -> None:
    """Tinitiyak na active providers lamang ang ibinabalik."""

    repository = EconomicSourceRepository(db_session)

    source, _ = repository.register(
        code=source_code,
        name="Test Provider",
    )

    repository.set_active(
        source_id=source.id,
        is_active=True,
    )

    sources = repository.list_active()

    assert source.id in {item.id for item in sources}
    assert all(item.is_active for item in sources)


def test_create_economic_event(
    db_session: Session,
    monthly_event: EconomicEvent,
) -> None:
    """Tinitiyak na napepersist ang stable event identity."""

    repository = EconomicEventRepository(db_session)

    event, created = repository.get_or_create(
        monthly_event,
    )

    assert created is True
    assert event.id > 0
    assert event.event_key == monthly_event.event_key

    assert repository.get_by_id(event.id) == event

    assert repository.get_by_key(monthly_event.event_key) == event


def test_event_creation_is_idempotent(
    db_session: Session,
    monthly_event: EconomicEvent,
) -> None:
    """Tinitiyak na walang duplicate event identity."""

    repository = EconomicEventRepository(db_session)

    first, first_created = repository.get_or_create(monthly_event)

    second, second_created = repository.get_or_create(monthly_event)

    assert first_created is True
    assert second_created is False
    assert first.id == second.id


def test_get_monthly_event(
    db_session: Session,
    monthly_event: EconomicEvent,
) -> None:
    """Tinitiyak na mahahanap ang monthly release identity."""

    repository = EconomicEventRepository(db_session)

    event, _ = repository.get_or_create(monthly_event)

    result = repository.get_monthly_event(
        country=EconomicCountry.US,
        event_type=EconomicEventType.CPI_RELEASE,
        reference_period=date(2099, 2, 1),
    )

    assert result is not None
    assert result.id == event.id


def test_conflicting_event_key(
    db_session: Session,
    monthly_event: EconomicEvent,
) -> None:
    """Tinitiyak na hindi naa-overwrite ang event identity."""

    repository = EconomicEventRepository(db_session)

    original, _ = repository.get_or_create(monthly_event)

    conflicting_event = replace(
        monthly_event,
        reference_period=date(2099, 3, 1),
    )

    with pytest.raises(EconomicDataConflictError):
        repository.get_or_create(conflicting_event)

    assert original.reference_period == date(2099, 2, 1)


def test_duplicate_monthly_identity_with_different_key(
    db_session: Session,
    monthly_event: EconomicEvent,
) -> None:
    """Tinitiyak na hindi nadodoble ang parehong release."""

    repository = EconomicEventRepository(db_session)

    repository.get_or_create(monthly_event)

    conflicting_event = replace(
        monthly_event,
        event_key=f"different-key-{uuid4().hex}",
    )

    with pytest.raises(EconomicDataConflictError):
        repository.get_or_create(conflicting_event)


def test_source_registration_respects_caller_rollback(
    db_session: Session,
    source_code: str,
) -> None:
    """Tinitiyak na hindi nagco-commit ang repository."""

    repository = EconomicSourceRepository(db_session)

    transaction = db_session.begin_nested()

    repository.register(
        code=source_code,
        name="Rollback Provider",
    )

    transaction.rollback()

    assert repository.get_by_code(source_code) is None
