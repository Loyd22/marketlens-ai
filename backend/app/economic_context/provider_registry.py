"""Registry of available economic data providers."""

from collections.abc import Iterable

from app.economic_context.exceptions import (
    EconomicDataConflictError,
    InvalidEconomicContractError,
    UnsupportedEconomicProviderRequestError,
)
from app.economic_context.ports import EconomicProvider
from app.economic_context.provider_contracts import (
    EconomicProviderCapability,
    validate_provider_code,
)


class EconomicProviderRegistry:
    """Namamahala sa registered economic provider adapters."""

    def __init__(
        self,
        providers: Iterable[EconomicProvider] = (),
    ) -> None:
        """Ihanda ang registry at optional initial providers."""

        self._providers: dict[str, EconomicProvider] = {}

        for provider in providers:
            self.register(provider)

    def register(
        self,
        provider: EconomicProvider,
    ) -> None:
        """Mag-register ng provider na may valid unique identity."""

        code = validate_provider_code(provider.code)

        capabilities = provider.capabilities

        if (
            not isinstance(
                capabilities,
                frozenset,
            )
            or not capabilities
            or any(
                not isinstance(
                    capability,
                    EconomicProviderCapability,
                )
                for capability in capabilities
            )
        ):
            raise InvalidEconomicContractError(
                "Provider must declare valid capabilities."
            )

        if not callable(getattr(provider, "fetch", None)):
            raise InvalidEconomicContractError("Provider must implement fetch().")

        if code in self._providers:
            raise EconomicDataConflictError(
                f"Economic provider is already registered: {code}."
            )

        self._providers[code] = provider

    def get(
        self,
        provider_code: str,
    ) -> EconomicProvider:
        """Kunin ang registered provider gamit ang code nito."""

        provider_code = validate_provider_code(provider_code)

        provider = self._providers.get(provider_code)

        if provider is None:
            raise UnsupportedEconomicProviderRequestError(
                f"Economic provider is not registered: {provider_code}."
            )

        return provider

    def resolve(
        self,
        provider_code: str,
        capability: EconomicProviderCapability,
    ) -> EconomicProvider:
        """Kunin ang provider na may required capability."""

        if not isinstance(
            capability,
            EconomicProviderCapability,
        ):
            raise InvalidEconomicContractError("Invalid requested provider capability.")

        provider = self.get(provider_code)

        if capability not in provider.capabilities:
            raise UnsupportedEconomicProviderRequestError(
                f"Provider '{provider_code}' does not support "
                f"capability '{capability.value}'."
            )

        return provider

    def registered_codes(
        self,
    ) -> tuple[str, ...]:
        """Ibalik ang deterministic list ng registered codes."""

        return tuple(sorted(self._providers))

    def supports(
        self,
        provider_code: str,
        capability: EconomicProviderCapability,
    ) -> bool:
        """Alamin kung supported ang provider capability."""

        try:
            self.resolve(
                provider_code,
                capability,
            )

        except UnsupportedEconomicProviderRequestError:
            return False

        return True


def build_provider_registry(
    providers: Iterable[EconomicProvider],
    *,
    enabled_codes: frozenset[str],
) -> EconomicProviderRegistry:
    """Buuin ang registry gamit lamang ang enabled adapters."""

    for code in enabled_codes:
        validate_provider_code(code)

    registry = EconomicProviderRegistry()

    for provider in providers:
        if provider.code in enabled_codes:
            registry.register(provider)

    missing = enabled_codes - frozenset(registry.registered_codes())

    if missing:
        raise InvalidEconomicContractError(
            "Enabled economic providers have no registered adapter: "
            + ", ".join(sorted(missing))
        )

    return registry
