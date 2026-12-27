"""Fenced persistence of economic import results."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy.orm import Session

from app.economic_context.contracts import (
    EconomicEvent as EconomicEventContract,
)
from app.economic_context.contracts import (
    EconomicNewsArticle as EconomicNewsArticleContract,
)
from app.economic_context.contracts import (
    EconomicObservation as EconomicObservationContract,
)
from app.economic_context.exceptions import (
    EconomicRefreshOwnershipError,
    InvalidEconomicContractError,
)
from app.models.economic_context import (
    EconomicEventVersion,
    EconomicNewsArticle,
    EconomicObservationVersion,
)
from app.models.economic_refresh import (
    EconomicImportAttempt,
    EconomicRefreshUnit,
)
from app.repositories.economic_event_repository import (
    EconomicEventRepository,
)
from app.repositories.economic_event_version_repository import (
    EconomicEventVersionRepository,
)
from app.repositories.economic_news_repository import (
    EconomicNewsRepository,
)
from app.repositories.economic_observation_repository import (
    EconomicObservationRepository,
)
from app.repositories.economic_refresh_unit_repository import (
    EconomicRefreshUnitRepository,
    ImportOutcomeCounts,
)


@dataclass(frozen=True, slots=True)
class EconomicExecutionContext:
    """Naglalaman ng ownership identifiers ng economic import."""

    operation_id: int
    unit_id: int
    attempt_id: int
    worker_id: str
    lease_token: UUID
    execution_token: UUID


class FencedEconomicWriter:
    """Limitadong writer para sa ownership-validated import."""

    def __init__(
        self,
        session: Session,
        *,
        source_id: int,
        attempt_id: int,
    ) -> None:
        """Ihanda ang repositories para sa kasalukuyang attempt."""

        self._session = session
        self._source_id = source_id
        self._attempt_id = attempt_id
        self._active = True

        self._events = EconomicEventRepository(session)

        self._event_versions = EconomicEventVersionRepository(session)

        self._observations = EconomicObservationRepository(session)

        self._news = EconomicNewsRepository(session)

    def _require_active(self) -> None:
        """Tiyaking nasa protected write scope pa ang writer."""

        if not self._active:
            raise EconomicRefreshOwnershipError(
                "Economic persistence writer is no longer active."
            )

    def close(self) -> None:
        """Pigilan ang paggamit ng writer pagkatapos ng transaction."""

        self._active = False

    def append_event(
        self,
        event: EconomicEventContract,
        *,
        version_key: str,
    ) -> tuple[EconomicEventVersion, bool]:
        """I-save ang event identity at version nang magkasama."""

        self._require_active()

        # Savepoint para walang maiwang orphan identity sa failure.
        with self._session.begin_nested():
            identity, _ = self._events.get_or_create(event)

            return self._event_versions.append_version(
                event_id=identity.id,
                source_id=self._source_id,
                import_attempt_id=self._attempt_id,
                version_key=version_key,
                event=event,
            )

    def append_observation(
        self,
        observation: EconomicObservationContract,
        *,
        version_key: str,
    ) -> tuple[EconomicObservationVersion, bool]:
        """I-save ang observation sa tamang economic event."""

        self._require_active()

        with self._session.begin_nested():
            event = self._events.get_by_key(observation.event_key)

            if event is None:
                raise InvalidEconomicContractError(
                    "Economic observation requires an existing event identity."
                )

            return self._observations.append_version(
                event_id=event.id,
                source_id=self._source_id,
                import_attempt_id=self._attempt_id,
                version_key=version_key,
                observation=observation,
            )

    def append_news(
        self,
        article: EconomicNewsArticleContract,
        *,
        article_key: str,
    ) -> tuple[EconomicNewsArticle, bool]:
        """I-save ang news article sa kasalukuyang attempt."""

        self._require_active()

        with self._session.begin_nested():
            return self._news.append_article(
                source_id=self._source_id,
                import_attempt_id=self._attempt_id,
                article_key=article_key,
                article=article,
            )


class EconomicImportPersistenceService:
    """Pinagsasama ang ownership at transactional data persistence."""

    def __init__(self, session: Session) -> None:
        """Tanggapin ang session ng application transaction."""

        self.session = session
        self.units = EconomicRefreshUnitRepository(session)

    def persist_and_finish(
        self,
        *,
        context: EconomicExecutionContext,
        write_records: Callable[
            [FencedEconomicWriter],
            ImportOutcomeCounts,
        ],
        status: Literal[
            "completed",
            "partial",
        ] = "completed",
        failure_code: str | None = None,
        error_message: str | None = None,
    ) -> tuple[
        EconomicRefreshUnit,
        EconomicImportAttempt,
    ]:
        """I-save at tapusin ang attempt sa iisang protected scope."""

        if status not in {
            "completed",
            "partial",
        }:
            raise InvalidEconomicContractError(
                "Persistence requires a completed or partial outcome."
            )

        # Ang caller ang may hawak ng outer database transaction.
        with self.session.begin_nested():
            unit, _ = self.units.require_running_attempt(
                operation_id=context.operation_id,
                unit_id=context.unit_id,
                attempt_id=context.attempt_id,
                worker_id=context.worker_id,
                lease_token=context.lease_token,
                execution_token=context.execution_token,
            )

            writer = FencedEconomicWriter(
                self.session,
                source_id=unit.source_id,
                attempt_id=context.attempt_id,
            )

            try:
                # Local validated records lamang, walang network call.
                counts = write_records(writer)

            finally:
                # Hindi na maaaring gamitin ang writer sa labas.
                writer.close()

            if not isinstance(
                counts,
                ImportOutcomeCounts,
            ):
                raise InvalidEconomicContractError(
                    "Persistence callback must return valid import outcome counters."
                )

            # I-validate muli ang ownership sa finalization.
            result = self.units.finish_attempt(
                operation_id=context.operation_id,
                unit_id=context.unit_id,
                attempt_id=context.attempt_id,
                worker_id=context.worker_id,
                lease_token=context.lease_token,
                execution_token=context.execution_token,
                status=status,
                counts=counts,
                failure_code=failure_code,
                error_message=error_message,
            )

            return result
