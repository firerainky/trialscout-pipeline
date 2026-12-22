from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from trial_pipeline.models import (
    COMPARISON_DIMENSIONS,
    ComparisonDimension,
    ComparisonMethod,
    ComparisonVerdict,
    DimensionComparison,
    EvidenceExcerpt,
    TrialPublicationComparison,
)


def evidence(quote: str, location: str) -> EvidenceExcerpt:
    return EvidenceExcerpt(quote=quote, location=location)


def dimension_result(
    dimension: ComparisonDimension,
    *,
    verdict: ComparisonVerdict = ComparisonVerdict.CONSISTENT,
) -> DimensionComparison:
    return DimensionComparison(
        dimension=dimension,
        verdict=verdict,
        rationale=f"Assessment for {dimension.value}.",
        registration_evidence=(
            evidence("Registered outcome text", "registration.outcomes[0]"),
        ),
        publication_evidence=(evidence("Reported outcome text", "abstract"),),
        confidence=0.9,
    )


def complete_dimensions() -> tuple[DimensionComparison, ...]:
    return tuple(dimension_result(dimension) for dimension in COMPARISON_DIMENSIONS)


def test_complete_six_dimension_comparison() -> None:
    comparison = TrialPublicationComparison(
        trial_id="ChiCTR-ONC-99000001",
        publication_id="PMID:99000001",
        review_key="chictr-onc-99000001__pmid-99000001",
        method=ComparisonMethod.AI_ASSISTED,
        assessor="comparison-agent-v1",
        assessed_at=datetime(2026, 10, 3, 12, 0, tzinfo=UTC),
        dimensions=complete_dimensions(),
    )

    assert comparison.comparison_key == comparison.review_key
    assert len(comparison.dimensions) == 6
    assert comparison.dimensions[0].dimension is ComparisonDimension.PRIMARY_OUTCOMES
    assert comparison.dimensions[-1].dimension is ComparisonDimension.HARMS_SAFETY


def test_insufficient_evidence_can_have_only_one_source() -> None:
    result = DimensionComparison(
        dimension=ComparisonDimension.HARMS_SAFETY,
        verdict=ComparisonVerdict.INSUFFICIENT_EVIDENCE,
        rationale="The registration does not specify a safety outcome.",
        registration_evidence=(
            evidence("No safety outcome was specified.", "registration.outcomes"),
        ),
        confidence=0.7,
    )

    assert result.publication_evidence == ()


def test_dimension_requires_at_least_one_evidence_excerpt() -> None:
    with pytest.raises(
        ValidationError,
        match="dimension comparison requires supporting evidence",
    ):
        DimensionComparison(
            dimension=ComparisonDimension.TIMEFRAME,
            verdict=ComparisonVerdict.INSUFFICIENT_EVIDENCE,
            rationale="No reliable time frame was available.",
            confidence=0.4,
        )


@pytest.mark.parametrize(
    "verdict",
    [ComparisonVerdict.CONSISTENT, ComparisonVerdict.DISCREPANCY],
)
def test_substantive_verdict_requires_evidence_from_both_sources(
    verdict: ComparisonVerdict,
) -> None:
    with pytest.raises(
        ValidationError,
        match="requires evidence from both sources",
    ):
        DimensionComparison(
            dimension=ComparisonDimension.TIMEFRAME,
            verdict=verdict,
            rationale="A substantive judgment needs both sides.",
            registration_evidence=(
                evidence("At three months", "registration.outcomes[0].timeframe"),
            ),
            confidence=0.8,
        )


def test_comparison_requires_all_dimensions_in_fixed_order() -> None:
    reversed_dimensions = tuple(reversed(complete_dimensions()))

    with pytest.raises(
        ValidationError,
        match="dimensions must use the fixed order",
    ):
        TrialPublicationComparison(
            trial_id="ChiCTR-ONC-99000001",
            publication_id="PMID:99000001",
            review_key="chictr-onc-99000001__pmid-99000001",
            method=ComparisonMethod.HUMAN,
            assessor="Reviewer A",
            assessed_at=datetime(2026, 10, 3, 12, 0, tzinfo=UTC),
            dimensions=reversed_dimensions,
        )


def test_comparison_rejects_review_key_mismatch() -> None:
    with pytest.raises(
        ValidationError,
        match="review_key does not match trial_id and publication_id",
    ):
        TrialPublicationComparison(
            trial_id="ChiCTR-ONC-99000001",
            publication_id="PMID:99000001",
            review_key="different-trial__pmid-99000001",
            method=ComparisonMethod.HUMAN,
            assessor="Reviewer A",
            assessed_at=datetime(2026, 10, 3, 12, 0, tzinfo=UTC),
            dimensions=complete_dimensions(),
        )


def test_assessed_at_requires_timezone() -> None:
    with pytest.raises(
        ValidationError,
        match="assessed_at must include a timezone",
    ):
        TrialPublicationComparison(
            trial_id="ChiCTR-ONC-99000001",
            publication_id="PMID:99000001",
            review_key="chictr-onc-99000001__pmid-99000001",
            method=ComparisonMethod.HUMAN,
            assessor="Reviewer A",
            assessed_at=datetime(2026, 10, 3, 12, 0),  # noqa: DTZ001
            dimensions=complete_dimensions(),
        )
