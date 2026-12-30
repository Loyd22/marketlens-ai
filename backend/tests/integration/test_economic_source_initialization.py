"""Integration tests para sa economic source initialization."""

from unittest.mock import Mock

import pytest
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.economic_context.exceptions import (
    UnsupportedEconomicProviderRequestError,
)
from app.economic_context.http_transport import (
    EconomicHttpTransport,
)
from app.economic_context.provider_factory import (
    create_economic_provider_registry,
)
from app.repositories.economic_source_repository import (
    EconomicSourceRepository,
)
from app.services.economic_source_initialization_service import (
    EconomicSourceInitializationService,
)


@pytest.fixture
def initializer(
    db_session: Session,
) -> EconomicSourceInitializationService:
    """Ihanda ang initialization service gamit ang isolated test DB."""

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

    service = EconomicSourceInitializationService(
        db_session,
        registry,
    )

    for source in service.initialize():
        service.set_source_active(
            source.code,
            is_active=False,
        )

    return service


def test_initialize_official_sources(
    initializer: EconomicSourceInitializationService,
) -> None:
    """Tiyaking registered ang official economic sources."""

    sources = initializer.initialize()

    assert {source.code for source in sources} == {
        "bls",
        "federal_reserve",
    }

    assert all(not source.is_active for source in sources)


def test_initialization_is_idempotent(
    initializer: EconomicSourceInitializationService,
) -> None:
    """Hindi dapat gumawa ng duplicate source identities."""

    first = initializer.initialize()
    second = initializer.initialize()

    assert [source.id for source in first] == [source.id for source in second]


def test_explicit_source_activation(
    initializer: EconomicSourceInitializationService,
) -> None:
    """Tiyaking puwedeng i-activate ang configured provider."""

    source = initializer.set_source_active(
        "federal_reserve",
        is_active=True,
    )

    assert source.is_active is True

    available = initializer.list_available_sources()

    assert tuple(item.code for item in available) == ("federal_reserve",)


def test_disabled_provider_cannot_be_activated(
    initializer: EconomicSourceInitializationService,
) -> None:
    """Pigilan ang activation ng disabled BLS provider."""

    with pytest.raises(UnsupportedEconomicProviderRequestError):
        initializer.set_source_active(
            "bls",
            is_active=True,
        )


def test_inactive_provider_is_unavailable(
    initializer: EconomicSourceInitializationService,
) -> None:
    """Hindi eligible ang configured ngunit inactive provider."""

    with pytest.raises(UnsupportedEconomicProviderRequestError):
        initializer.require_available_source("federal_reserve")


def test_configured_active_source_is_available(
    initializer: EconomicSourceInitializationService,
) -> None:
    """Available lamang kapag parehong pumasa ang controls."""

    initializer.set_source_active(
        "federal_reserve",
        is_active=True,
    )

    source = initializer.require_available_source("federal_reserve")

    assert source.code == "federal_reserve"
    assert source.is_active is True


def test_database_activation_cannot_override_configuration(
    initializer: EconomicSourceInitializationService,
    db_session: Session,
) -> None:
    """Hindi maaaring ma-bypass ang disabled provider configuration."""

    repository = EconomicSourceRepository(db_session)

    source = repository.get_by_code("bls")

    assert source is not None

    repository.set_active(
        source_id=source.id,
        is_active=True,
    )

    with pytest.raises(UnsupportedEconomicProviderRequestError):
        initializer.require_available_source("bls")

    available = initializer.list_available_sources()

    assert "bls" not in {item.code for item in available}


def test_initialization_preserves_active_source(
    initializer: EconomicSourceInitializationService,
) -> None:
    """Hindi dapat i-deactivate ang existing active source."""

    initializer.set_source_active(
        "federal_reserve",
        is_active=True,
    )

    initializer.initialize()

    source = initializer.require_available_source("federal_reserve")

    assert source.is_active is True


def test_initialization_preserves_source_suspension(
    initializer: EconomicSourceInitializationService,
) -> None:
    """Hindi dapat i-reactivate ang suspended economic source."""

    initializer.set_source_active(
        "federal_reserve",
        is_active=True,
    )

    initializer.set_source_active(
        "federal_reserve",
        is_active=False,
    )

    initializer.initialize()

    assert initializer.list_available_sources() == ()
