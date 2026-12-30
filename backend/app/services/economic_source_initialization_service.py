"""Registration at activation ng official economic sources."""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.economic_context.bls_calendar import (
    BLS_PROVIDER_CODE,
    BLS_PUBLISHER,
)
from app.economic_context.exceptions import (
    EconomicRefreshUnavailableError,
    InvalidEconomicContractError,
    UnsupportedEconomicProviderRequestError,
)
from app.economic_context.federal_reserve_calendar import (
    FED_PROVIDER_CODE,
    FED_PUBLISHER,
)
from app.economic_context.provider_registry import (
    EconomicProviderRegistry,
)
from app.models.economic_context import EconomicSource
from app.repositories.economic_source_repository import (
    EconomicSourceRepository,
)


@dataclass(frozen=True, slots=True)
class EconomicSourceDefinition:
    """Standard metadata ng isang official economic provider."""

    code: str
    name: str
    website_url: str


OFFICIAL_ECONOMIC_SOURCES = (
    EconomicSourceDefinition(
        code=BLS_PROVIDER_CODE,
        name=BLS_PUBLISHER,
        website_url="https://www.bls.gov/",
    ),
    EconomicSourceDefinition(
        code=FED_PROVIDER_CODE,
        name=FED_PUBLISHER,
        website_url="https://www.federalreserve.gov/",
    ),
)


class EconomicSourceInitializationService:
    """Namamahala sa registration at availability ng economic sources."""

    def __init__(
        self,
        session: Session,
        registry: EconomicProviderRegistry,
    ) -> None:
        """Ihanda ang source repository at configured provider registry."""

        self._repository = EconomicSourceRepository(session)
        self._registry = registry

    def initialize(self) -> tuple[EconomicSource, ...]:
        """I-register ang official sources nang walang automatic activation."""

        sources: list[EconomicSource] = []

        for definition in OFFICIAL_ECONOMIC_SOURCES:
            source, _ = self._repository.register(
                code=definition.code,
                name=definition.name,
                website_url=definition.website_url,
            )

            sources.append(source)

        return tuple(sources)

    def set_source_active(
        self,
        provider_code: str,
        *,
        is_active: bool,
    ) -> EconomicSource:
        """Explicit na i-activate o i-deactivate ang registered source."""

        if type(is_active) is not bool:
            raise InvalidEconomicContractError("Source activation must be a boolean.")

        source = self._repository.get_by_code(provider_code)

        if source is None:
            raise InvalidEconomicContractError(
                "Economic source has not been registered."
            )

        # Hindi maaaring i-activate ang disabled provider.
        if is_active:
            self._registry.get(provider_code)

        return self._repository.set_active(
            source_id=source.id,
            is_active=is_active,
        )

    def require_available_source(
        self,
        provider_code: str,
    ) -> EconomicSource:
        """Tiyaking configured at active ang requested economic source."""

        # Unang safety check: application configuration.
        self._registry.get(provider_code)

        source = self._repository.get_by_code(provider_code)

        if source is None:
            raise InvalidEconomicContractError(
                "Economic source has not been initialized."
            )

        # Ikalawang safety check: database activation.
        if not source.is_active:
            raise UnsupportedEconomicProviderRequestError(
                f"Economic source '{provider_code}' is inactive."
            )

        return source

    def list_available_sources(
        self,
    ) -> tuple[EconomicSource, ...]:
        """Kunin ang lahat ng configured at active economic sources."""

        available: list[EconomicSource] = []

        for provider_code in self._registry.registered_codes():
            source = self._repository.get_by_code(provider_code)

            if source is None:
                raise EconomicRefreshUnavailableError(
                    f"Economic source '{provider_code}' has not been initialized."
                )

            if source.is_active:
                available.append(source)

        return tuple(available)
