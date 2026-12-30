"""Domain-specific exceptions para sa economic context."""


class EconomicContextError(Exception):
    """Base exception para sa economic context module."""


class InvalidEconomicContractError(EconomicContextError):
    """Error kapag invalid ang economic data contract."""


class EconomicProviderError(EconomicContextError):
    """Base exception para sa external economic providers."""

    def __init__(
        self,
        message: str,
        *,
        retry_after_seconds: int | None = None,
    ) -> None:
        """I-preserve ang error at optional provider cooldown."""

        super().__init__(message)

        self.retry_after_seconds = retry_after_seconds


class RetryableEconomicProviderError(EconomicProviderError):
    """Temporary provider error na maaaring i-retry."""


class NonRetryableEconomicProviderError(EconomicProviderError):
    """Provider error na hindi dapat awtomatikong i-retry."""


class EconomicProviderTimeoutError(RetryableEconomicProviderError):
    """Error kapag lumampas sa provider request timeout."""


class EconomicProviderConnectionError(RetryableEconomicProviderError):
    """Error kapag hindi makakonekta sa provider."""


class EconomicProviderUnavailableError(RetryableEconomicProviderError):
    """Error kapag pansamantalang unavailable ang provider."""


class EconomicProviderRateLimitedError(EconomicProviderError):
    """Error na nangangailangan ng provider cooldown policy."""


class EconomicProviderAuthenticationError(NonRetryableEconomicProviderError):
    """Error kapag invalid o missing ang provider credentials."""


class InvalidEconomicProviderResponseError(NonRetryableEconomicProviderError):
    """Error kapag invalid ang response mula sa provider."""


class UnsupportedEconomicProviderRequestError(NonRetryableEconomicProviderError):
    """Error kapag unsupported ng provider ang request."""


class EconomicDataConflictError(EconomicContextError):
    """Error kapag may conflicting economic information."""


class EconomicIngestionError(EconomicContextError):
    """Base exception para sa economic ingestion failures."""


class EconomicRefreshOwnershipError(EconomicIngestionError):
    """Error kapag wala nang valid execution ownership ang worker."""


class ActiveEconomicRefreshConflictError(EconomicDataConflictError):
    """Error kapag may conflicting active economic refresh."""


class EconomicRefreshUnavailableError(InvalidEconomicContractError):
    """Error kapag walang available economic refresh provider."""
