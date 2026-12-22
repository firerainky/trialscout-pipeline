from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from trial_pipeline.models import (
    LinkDecision,
    PublicationRelationship,
    ResultDetectionStatus,
    ReviewPriority,
    TrialPublicationReview,
)


def review_time() -> datetime:
    return datetime(2026, 10, 3, 10, 30, tzinfo=UTC)


def test_candidate_defaults_to_pending_human_review() -> None:
    review = TrialPublicationReview(
        trial_id="ChiCTR-ONC-99000001",
        publication_id="PMID:99000001",
        discovery_methods=("registry reference", "PubMed search"),
    )

    assert review.decision is LinkDecision.PENDING_REVIEW
    assert review.relationship is PublicationRelationship.UNKNOWN
    assert review.result_detection_status is ResultDetectionStatus.NOT_EVALUATED
    assert review.review_priority is ReviewPriority.FALLBACK
    assert review.review_key == "chictr-onc-99000001__pmid-99000001"
    assert review.comparison_eligible is False


def test_result_detection_status_sets_review_priority() -> None:
    likely = TrialPublicationReview(
        trial_id="NCT99000004",
        publication_id="PMID:12345678",
        result_detection_status=ResultDetectionStatus.LIKELY_RESULTS,
        result_detection_reason="Reports outcomes from the trial.",
    )
    negative = TrialPublicationReview(
        trial_id="NCT99000004",
        publication_id="PMID:12345679",
        result_detection_status=ResultDetectionStatus.NOT_RESULTS,
        result_detection_reason="Editorial without trial results.",
    )
    failed = TrialPublicationReview(
        trial_id="NCT99000004",
        publication_id="PMID:12345680",
        result_detection_status=ResultDetectionStatus.EVALUATION_FAILED,
        result_detection_error="Provider timed out",
    )

    assert likely.review_priority is ReviewPriority.HIGH
    assert negative.review_priority is ReviewPriority.LOW
    assert failed.review_priority is ReviewPriority.FALLBACK


def test_result_detection_state_rejects_inconsistent_metadata() -> None:
    with pytest.raises(ValidationError, match="failed result detection requires"):
        TrialPublicationReview(
            trial_id="NCT99000004",
            publication_id="PMID:12345678",
            result_detection_status=ResultDetectionStatus.EVALUATION_FAILED,
        )

    with pytest.raises(ValidationError, match="cannot contain a detection result"):
        TrialPublicationReview(
            trial_id="NCT99000004",
            publication_id="PMID:12345678",
            result_detection_reason="Unexpected reason",
        )


def test_confirmed_results_publication_is_comparison_eligible() -> None:
    review = TrialPublicationReview(
        trial_id="ChiCTR-ONC-99000001",
        publication_id="PMID:99000001",
        discovery_methods=(" PubMed search ", "pubmed SEARCH", "registry reference"),
        decision=LinkDecision.CONFIRMED,
        relationship=PublicationRelationship.PRIMARY_RESULTS,
        reviewer=" Reviewer A ",
        reviewed_at=review_time(),
        evidence_summary=" Registry ID, intervention, sample size, and authors agree. ",
    )

    assert review.discovery_methods == ("PubMed search", "registry reference")
    assert review.reviewer == "Reviewer A"
    assert review.comparison_eligible is True


@pytest.mark.parametrize(
    "relationship",
    [
        PublicationRelationship.PRIMARY_RESULTS,
        PublicationRelationship.SECONDARY_RESULTS,
        PublicationRelationship.FOLLOW_UP_RESULTS,
    ],
)
def test_all_results_relationships_are_comparison_eligible(
    relationship: PublicationRelationship,
) -> None:
    review = TrialPublicationReview(
        trial_id="NCT99000004",
        publication_id="DOI:10.1000/example",
        decision=LinkDecision.CONFIRMED,
        relationship=relationship,
        reviewer="Reviewer A",
        reviewed_at=review_time(),
        evidence_summary="Trial identity confirmed.",
    )

    assert review.comparison_eligible is True


def test_confirmed_protocol_is_not_comparison_eligible() -> None:
    review = TrialPublicationReview(
        trial_id="NCT99000004",
        publication_id="PMID:12345678",
        decision=LinkDecision.CONFIRMED,
        relationship=PublicationRelationship.PROTOCOL,
        reviewer="Reviewer A",
        reviewed_at=review_time(),
        evidence_summary="The paper explicitly describes this trial protocol.",
    )

    assert review.comparison_eligible is False


@pytest.mark.parametrize("decision", [LinkDecision.REJECTED, LinkDecision.UNCERTAIN])
def test_unconfirmed_review_is_not_comparison_eligible(decision: LinkDecision) -> None:
    review = TrialPublicationReview(
        trial_id="NCT99000004",
        publication_id="PMID:12345678",
        decision=decision,
        reviewer="Reviewer A",
        reviewed_at=review_time(),
        evidence_summary="The available study details do not establish identity.",
    )

    assert review.relationship is PublicationRelationship.UNKNOWN
    assert review.comparison_eligible is False


def test_completed_review_requires_human_review_metadata() -> None:
    with pytest.raises(
        ValidationError,
        match="completed review requires reviewer, reviewed_at, and evidence_summary",
    ):
        TrialPublicationReview(
            trial_id="NCT99000004",
            publication_id="PMID:12345678",
            decision=LinkDecision.REJECTED,
        )


def test_pending_review_rejects_completed_review_metadata() -> None:
    with pytest.raises(
        ValidationError,
        match="pending review cannot contain a completed review",
    ):
        TrialPublicationReview(
            trial_id="NCT99000004",
            publication_id="PMID:12345678",
            reviewer="Reviewer A",
        )


def test_confirmed_link_requires_relationship() -> None:
    with pytest.raises(
        ValidationError,
        match="confirmed link requires a publication relationship",
    ):
        TrialPublicationReview(
            trial_id="NCT99000004",
            publication_id="PMID:12345678",
            decision=LinkDecision.CONFIRMED,
            reviewer="Reviewer A",
            reviewed_at=review_time(),
            evidence_summary="The publication reports this trial.",
        )


def test_rejected_link_cannot_have_publication_relationship() -> None:
    with pytest.raises(
        ValidationError,
        match="unconfirmed link relationship must be UNKNOWN",
    ):
        TrialPublicationReview(
            trial_id="NCT99000004",
            publication_id="PMID:12345678",
            decision=LinkDecision.REJECTED,
            relationship=PublicationRelationship.PRIMARY_RESULTS,
            reviewer="Reviewer A",
            reviewed_at=review_time(),
            evidence_summary="The population and intervention conflict.",
        )


def test_reviewed_at_requires_timezone() -> None:
    with pytest.raises(
        ValidationError,
        match="reviewed_at must include a timezone",
    ):
        TrialPublicationReview(
            trial_id="NCT99000004",
            publication_id="PMID:12345678",
            decision=LinkDecision.UNCERTAIN,
            reviewer="Reviewer A",
            reviewed_at=datetime(2026, 10, 3, 10, 30),  # noqa: DTZ001
            evidence_summary="More information is required.",
        )
