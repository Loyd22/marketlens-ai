"""Persistence at outcome accounting ng economic provider batches."""

from collections import Counter

from sqlalchemy.orm import Session

from app.economic_context.exceptions import (
    EconomicDataConflictError,
    InvalidEconomicContractError,
)
from app.economic_context.provider_contracts import (
    EconomicProviderBatch,
    ProviderCoverage,
)
from app.models.economic_refresh import (
    EconomicImportAttempt,
    EconomicRefreshUnit,
)
from app.repositories.economic_refresh_unit_repository import (
    ImportOutcomeCounts,
)
from app.services.economic_batch_normalization_service import (
    EconomicBatchNormalizationService,
)
from app.services.economic_import_persistence_service import (
    EconomicExecutionContext,
    EconomicImportOutcome,
    EconomicImportPersistenceService,
    FencedEconomicWriter,
)


class EconomicBatchPersistenceService:
    """Nagpe-persist at nagbibilang ng economic batch outcomes."""

    def __init__(
        self,
        session: Session,
    ) -> None:
        """Ihanda ang normalizer at fenced persistence service."""

        self._normalizer = EconomicBatchNormalizationService()

        self._persistence = EconomicImportPersistenceService(session)

    @staticmethod
    def _validate_batch_identity(
        batch: EconomicProviderBatch,
        unit: EconomicRefreshUnit,
        source_code: str,
    ) -> None:
        """Tiyaking tugma ang batch sa claimed refresh unit."""

        if batch.provider_code != source_code:
            raise InvalidEconomicContractError(
                "Provider batch does not match refresh source."
            )

        if batch.request.capability.value != unit.capability:
            raise InvalidEconomicContractError(
                "Provider batch does not match refresh capability."
            )

        if (
            batch.request.requested_start != unit.requested_start
            or batch.request.requested_end != unit.requested_end
        ):
            raise InvalidEconomicContractError(
                "Provider batch does not match refresh date range."
            )

    @staticmethod
    def _build_outcome(
        batch: EconomicProviderBatch,
        counters: Counter[str],
    ) -> EconomicImportOutcome:
        """Buuin ang final import status mula sa classified records."""

        counts = ImportOutcomeCounts(
            received_count=batch.candidate_count,
            inserted_count=counters["inserted"],
            duplicate_count=counters["duplicate"],
            revision_count=counters["revision"],
            rejected_count=counters["rejected"],
            conflict_count=counters["conflict"],
        )

        incomplete = (
            batch.coverage == ProviderCoverage.PARTIAL
            or counts.rejected_count > 0
            or counts.conflict_count > 0
        )

        if not incomplete:
            return EconomicImportOutcome(
                counts=counts,
                status="completed",
            )

        # Bounded summary lamang ang ise-save sa error message.
        message = (
            f"Provider coverage: {batch.coverage.value}. "
            f"Rejected: {counts.rejected_count}. "
            f"Conflicts: {counts.conflict_count}."
        )

        if batch.warnings:
            warning_summary = " | ".join(batch.warnings[:3])

            message += f" Warnings: {warning_summary}"

        message = message.replace("\x00", "")[:2000]

        # Hindi valid ang partial outcome na walang accepted records.
        if counts.accepted_count == 0:
            return EconomicImportOutcome(
                counts=counts,
                status="failed",
                failure_code="no_accepted_records",
                error_message=message,
            )

        if counts.conflict_count > 0:
            failure_code = "record_conflicts"

        elif counts.rejected_count > 0:
            failure_code = "record_rejections"

        else:
            failure_code = "partial_coverage"

        return EconomicImportOutcome(
            counts=counts,
            status="partial",
            failure_code=failure_code,
            error_message=message,
        )

    def _write_batch(
        self,
        writer: FencedEconomicWriter,
        batch: EconomicProviderBatch,
    ) -> EconomicImportOutcome:
        """I-save ang batch records at i-classify ang bawat resulta."""

        counters: Counter[str] = Counter()

        # Isama ang rejected candidates mula sa provider adapter.
        counters["rejected"] = batch.rejected_count

        blocked_event_keys: set[str] = set()

        # ====================================================
        # Events muna bago ang dependent observations.
        # ====================================================

        for record in batch.events:
            event = record.data

            try:
                result = writer.append_event_classified(
                    event,
                    version_key=record.version_key,
                )

                counters[result] += 1

            except EconomicDataConflictError:
                counters["conflict"] += 1
                blocked_event_keys.add(event.event_key)

            except InvalidEconomicContractError:
                counters["rejected"] += 1
                blocked_event_keys.add(event.event_key)

        # ====================================================
        # Economic observations
        # ====================================================

        for record in batch.observations:
            observation = record.data

            # Huwag i-save ang observations ng conflicting event.
            if observation.event_key in blocked_event_keys:
                counters["rejected"] += 1
                continue

            try:
                result = writer.append_observation_classified(
                    observation,
                    version_key=record.version_key,
                )

                counters[result] += 1

            except EconomicDataConflictError:
                counters["conflict"] += 1

            except InvalidEconomicContractError:
                counters["rejected"] += 1

        # ====================================================
        # Economic news
        # ====================================================

        for record in batch.articles:
            try:
                result = writer.append_news_classified(
                    record.data,
                    article_key=record.article_key,
                )

                counters[result] += 1

            except EconomicDataConflictError:
                counters["conflict"] += 1

            except InvalidEconomicContractError:
                counters["rejected"] += 1

        return self._build_outcome(
            batch,
            counters,
        )

    def persist(
        self,
        *,
        context: EconomicExecutionContext,
        batch: EconomicProviderBatch,
    ) -> tuple[
        EconomicRefreshUnit,
        EconomicImportAttempt,
    ]:
        """I-validate, i-save at i-finalize ang economic provider batch."""

        normalized = self._normalizer.normalize(batch)

        def write_records(
            writer: FencedEconomicWriter,
            unit: EconomicRefreshUnit,
            source_code: str,
        ) -> EconomicImportOutcome:
            """I-validate ang execution identity bago magsulat."""

            self._validate_batch_identity(
                normalized,
                unit,
                source_code,
            )

            return self._write_batch(
                writer,
                normalized,
            )

        return self._persistence.persist_outcome_and_finish(
            context=context,
            write_records=write_records,
        )
