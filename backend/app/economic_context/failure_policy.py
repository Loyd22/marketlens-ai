"""Deterministic retry at failure policy para sa economic providers."""

from dataclasses import dataclass
from typing import Literal

from app.economic_context.exceptions import (
    EconomicDataConflictError,
    EconomicProviderAuthenticationError,
    EconomicProviderConnectionError,
    EconomicProviderError,
    EconomicProviderRateLimitedError,
    EconomicProviderTimeoutError,
    EconomicProviderUnavailableError,
    EconomicRefreshOwnershipError,
    InvalidEconomicContractError,
    InvalidEconomicProviderResponseError,
    RetryableEconomicProviderError,
    UnsupportedEconomicProviderRequestError,
)

FailureAction = Literal[
    "retry",
    "fail",
    "suspend",
]

RETRY_DELAYS = {
    1: 30,
    2: 120,
}


@dataclass(frozen=True, slots=True)
class EconomicFailureDecision:
    """Naglalaman ng deterministic action para sa failed attempt."""

    action: FailureAction
    failure_code: str
    error_message: str
    retry_delay_seconds: int | None = None


class EconomicFailurePolicy:
    """Nagka-classify ng economic ingestion failures."""

    @staticmethod
    def _validate_attempts(
        attempt_number: int,
        max_attempts: int,
    ) -> None:
        """Tiyaking valid at bounded ang execution attempts."""

        if (
            type(attempt_number) is not int
            or type(max_attempts) is not int
            or not 1 <= attempt_number <= max_attempts <= 3
        ):
            raise InvalidEconomicContractError(
                "Invalid economic retry attempt configuration."
            )

    @staticmethod
    def _temporary_failure(
        *,
        failure_code: str,
        error_message: str,
        attempt_number: int,
        max_attempts: int,
    ) -> EconomicFailureDecision:
        """Mag-schedule ng retry kung may remaining attempts."""

        if attempt_number >= max_attempts:
            return EconomicFailureDecision(
                action="fail",
                failure_code=failure_code,
                error_message=(f"{error_message} Maximum attempts exhausted."),
            )

        return EconomicFailureDecision(
            action="retry",
            failure_code=failure_code,
            error_message=error_message,
            retry_delay_seconds=RETRY_DELAYS[attempt_number],
        )

    @staticmethod
    def _cooldown_message(
        error: EconomicProviderError,
    ) -> str:
        """Ilarawan ang provider cooldown nang walang raw error details."""

        retry_after = error.retry_after_seconds

        if type(retry_after) is int and retry_after >= 0:
            return (
                f"Provider reported Retry-After: "
                f"{retry_after} seconds. "
                "Source suspended pending explicit review."
            )

        return (
            "Provider cooldown duration is unavailable. "
            "Source suspended pending explicit review."
        )

    def classify(
        self,
        error: Exception,
        *,
        attempt_number: int,
        max_attempts: int,
    ) -> EconomicFailureDecision:
        """Tukuyin kung retry, failure o suspension ang kailangan."""

        # Huwag baguhin ang state kapag wala nang ownership.
        if isinstance(error, EconomicRefreshOwnershipError):
            raise error

        self._validate_attempts(
            attempt_number,
            max_attempts,
        )

        # ========================================
        # Provider access restrictions
        # ========================================

        if isinstance(
            error,
            EconomicProviderAuthenticationError,
        ):
            return EconomicFailureDecision(
                action="suspend",
                failure_code="provider_access_denied",
                error_message=(
                    "Economic provider denied access. "
                    "Source suspended pending explicit review."
                ),
            )

        if isinstance(
            error,
            EconomicProviderRateLimitedError,
        ):
            return EconomicFailureDecision(
                action="suspend",
                failure_code="provider_rate_limited",
                error_message=self._cooldown_message(error),
            )

        # ========================================
        # Temporary provider failures
        # ========================================

        if isinstance(
            error,
            RetryableEconomicProviderError,
        ):
            retry_after = error.retry_after_seconds

            # Provider-wide cooldown ay hindi per-unit retry.
            if retry_after is not None and (
                type(retry_after) is not int or retry_after != 0
            ):
                return EconomicFailureDecision(
                    action="suspend",
                    failure_code="provider_cooldown_required",
                    error_message=self._cooldown_message(error),
                )

            if isinstance(
                error,
                EconomicProviderTimeoutError,
            ):
                failure_code = "provider_timeout"
                message = "Economic provider request timed out."

            elif isinstance(
                error,
                EconomicProviderConnectionError,
            ):
                failure_code = "provider_connection_error"
                message = "Economic provider connection failed."

            elif isinstance(
                error,
                EconomicProviderUnavailableError,
            ):
                failure_code = "provider_unavailable"
                message = "Economic provider is temporarily unavailable."

            else:
                failure_code = "provider_temporary_failure"
                message = "Temporary economic provider failure."

            return self._temporary_failure(
                failure_code=failure_code,
                error_message=message,
                attempt_number=attempt_number,
                max_attempts=max_attempts,
            )

        # ========================================
        # Non-retryable failures
        # ========================================

        if isinstance(
            error,
            InvalidEconomicProviderResponseError,
        ):
            return EconomicFailureDecision(
                action="fail",
                failure_code="invalid_provider_response",
                error_message=("Economic provider returned an invalid response."),
            )

        if isinstance(
            error,
            UnsupportedEconomicProviderRequestError,
        ):
            return EconomicFailureDecision(
                action="fail",
                failure_code="unsupported_provider_request",
                error_message=(
                    "Economic provider request is unavailable or unsupported."
                ),
            )

        if isinstance(
            error,
            EconomicDataConflictError,
        ):
            return EconomicFailureDecision(
                action="fail",
                failure_code="economic_data_conflict",
                error_message=("Conflicting economic data was detected."),
            )

        if isinstance(
            error,
            InvalidEconomicContractError,
        ):
            return EconomicFailureDecision(
                action="fail",
                failure_code="invalid_economic_contract",
                error_message=("Economic data failed contract validation."),
            )

        if isinstance(
            error,
            EconomicProviderError,
        ):
            return EconomicFailureDecision(
                action="fail",
                failure_code="provider_non_retryable_error",
                error_message=("Economic provider request failed."),
            )

        # Hindi awtomatikong nire-retry ang unknown internal errors.
        return EconomicFailureDecision(
            action="fail",
            failure_code="internal_ingestion_error",
            error_message=("Unexpected economic ingestion failure."),
        )
