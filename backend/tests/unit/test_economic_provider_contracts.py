"""Unit tests for economic provider contracts."""

from dataclasses import replace
from datetime import (
    UTC,
    datetime,
    timedelta,
    timezone,
)

import pytest

from app.economic_context.contracts import (
    EconomicNewsArticle,
    EconomicNewsCategory,
    EconomicProvenance,
)
from app.economic_context.exceptions import (
    InvalidEconomicContractError,
)
from app.economic_context.provider_contracts import (
    EconomicProviderBatch,
    EconomicProviderCapability,
    EconomicProviderRequest,
    ProviderCoverage,
    ProviderNewsRecord,
    validate_provider_code,
)

START = datetime(2026, 2, 1, tzinfo=UTC)
END = datetime(2026, 2, 11, tzinfo=UTC)


def make_request(
    capability=EconomicProviderCapability.NEWS,
):
    """Gumawa ng valid synthetic provider request."""

    return EconomicProviderRequest(
        capability=capability,
        requested_start=START,
        requested_end=END,
    )


def make_news_record():
    """Gumawa ng synthetic provider news record."""

    return ProviderNewsRecord(
        article_key="article-001",
        data=EconomicNewsArticle(
            headline="Synthetic economic announcement",
            category=EconomicNewsCategory.MONETARY_POLICY,
            provenance=EconomicProvenance(
                provider_code="federal_reserve",
                publisher="Test Publisher",
                retrieved_at=END,
                source_url="https://example.com/news",
            ),
        ),
    )


def test_normalize_request_to_utc():
    """Dapat ma-normalize sa UTC ang provider request."""

    philippines = timezone(timedelta(hours=8))

    request = EconomicProviderRequest(
        capability=EconomicProviderCapability.CALENDAR,
        requested_start=datetime(
            2026,
            2,
            1,
            8,
            tzinfo=philippines,
        ),
        requested_end=datetime(
            2026,
            2,
            11,
            8,
            tzinfo=philippines,
        ),
    )

    assert request.requested_start == START
    assert request.requested_end == END
    assert request.requested_start.tzinfo == UTC


def test_reject_naive_request_timestamp():
    """Dapat timezone-aware ang request timestamps."""

    with pytest.raises(InvalidEconomicContractError):
        EconomicProviderRequest(
            capability=EconomicProviderCapability.NEWS,
            requested_start=datetime(2026, 2, 1),
            requested_end=END,
        )


def test_reject_invalid_request_range():
    """Dapat mas maaga ang start kaysa end."""

    with pytest.raises(InvalidEconomicContractError):
        EconomicProviderRequest(
            capability=EconomicProviderCapability.NEWS,
            requested_start=END,
            requested_end=START,
        )


@pytest.mark.parametrize(
    "code",
    [
        "",
        "BLS",
        "invalid-code",
        "1provider",
        "a" * 51,
    ],
)
def test_reject_invalid_provider_code(code):
    """Dapat valid ang provider identity format."""

    with pytest.raises(InvalidEconomicContractError):
        validate_provider_code(code)


def test_valid_news_batch():
    """Dapat tanggapin ang valid news provider response."""

    batch = EconomicProviderBatch(
        provider_code="federal_reserve",
        request=make_request(),
        coverage=ProviderCoverage.COMPLETE,
        articles=(make_news_record(),),
    )

    assert batch.record_count == 1
    assert batch.candidate_count == 1


def test_partial_provider_batch():
    """Dapat mapanatili ang partial coverage at warnings."""

    batch = EconomicProviderBatch(
        provider_code="federal_reserve",
        request=make_request(),
        coverage=ProviderCoverage.PARTIAL,
        articles=(make_news_record(),),
        rejected_count=2,
        warnings=("Two article records were invalid.",),
    )

    assert batch.record_count == 1
    assert batch.candidate_count == 3


def test_reject_mismatched_provenance():
    """Dapat tugma ang source ng bawat provider record."""

    with pytest.raises(InvalidEconomicContractError):
        EconomicProviderBatch(
            provider_code="bls",
            request=make_request(),
            coverage=ProviderCoverage.COMPLETE,
            articles=(make_news_record(),),
        )


def test_reject_news_in_calendar_batch():
    """Hindi dapat news articles ang calendar response."""

    with pytest.raises(InvalidEconomicContractError):
        EconomicProviderBatch(
            provider_code="federal_reserve",
            request=make_request(EconomicProviderCapability.CALENDAR),
            coverage=ProviderCoverage.COMPLETE,
            articles=(make_news_record(),),
        )


def test_reject_partial_without_warning():
    """Dapat may explanation ang partial coverage."""

    with pytest.raises(InvalidEconomicContractError):
        EconomicProviderBatch(
            provider_code="federal_reserve",
            request=make_request(),
            coverage=ProviderCoverage.PARTIAL,
        )


def test_reject_complete_with_rejections():
    """Hindi complete ang response na may rejected records."""

    with pytest.raises(InvalidEconomicContractError):
        EconomicProviderBatch(
            provider_code="federal_reserve",
            request=make_request(),
            coverage=ProviderCoverage.COMPLETE,
            rejected_count=1,
        )


@pytest.mark.parametrize(
    "key",
    ["", "   ", "a" * 129],
)
def test_reject_invalid_article_key(key):
    """Dapat valid ang stable article identity."""

    with pytest.raises(InvalidEconomicContractError):
        replace(
            make_news_record(),
            article_key=key,
        )


def test_valid_empty_batch():
    """Maaaring walang records sa isang valid covered range."""

    batch = EconomicProviderBatch(
        provider_code="federal_reserve",
        request=make_request(),
        coverage=ProviderCoverage.COMPLETE,
    )

    assert batch.record_count == 0
    assert batch.candidate_count == 0
