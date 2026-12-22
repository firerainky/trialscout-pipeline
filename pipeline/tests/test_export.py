import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from trial_pipeline.export import export_trialscout_payload
from trial_pipeline.models import (
    LinkDecision,
    Publication,
    PublicationRelationship,
    ResultDetectionStatus,
    TrialPublicationReview,
    TrialRegistration,
)
from trial_pipeline.review import record_review_decision

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "trialscout_live_payload.json"


def test_export_writes_reloadable_normalized_models(
    tmp_path: Path,
) -> None:
    result = export_trialscout_payload(
        FIXTURE_PATH,
        tmp_path,
    )

    registration = TrialRegistration.model_validate_json(
        result.registration_path.read_text(encoding="utf-8")
    )

    assert registration.trial_id == "ChiCTR-ONC-99000001"
    assert registration.trial_key == "chictr-onc-99000001"

    assert len(result.publication_paths) == 1
    publication = Publication.model_validate_json(
        result.publication_paths[0].read_text(encoding="utf-8")
    )

    assert publication.publication_id == "PMID:99000001"
    assert publication.publication_key == "pmid-99000001"

    assert len(result.review_paths) == 1
    review = TrialPublicationReview.model_validate_json(
        result.review_paths[0].read_text(encoding="utf-8")
    )
    assert review.trial_id == registration.trial_id
    assert review.publication_id == publication.publication_id
    assert review.decision is LinkDecision.PENDING_REVIEW
    assert review.result_detection_status is ResultDetectionStatus.NOT_EVALUATED
    assert review.discovery_methods == ("pubmed_gpt_v2_live_cached",)


def test_export_carries_trialscout_detection_into_review(tmp_path: Path) -> None:
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    payload["detectionResults"] = [
        {
            "pmid": "99000001",
            "sources": ["linked_at_registration_cached"],
            "success": True,
            "hasResults": True,
            "result": {
                "hasResults": True,
                "reason": "Reports outcomes from the registered trial.",
            },
        }
    ]
    source = tmp_path / "trialscout.json"
    source.write_text(json.dumps(payload), encoding="utf-8")

    result = export_trialscout_payload(source, tmp_path / "workspace")

    review = TrialPublicationReview.model_validate_json(
        result.review_paths[0].read_text(encoding="utf-8")
    )
    assert review.result_detection_status is ResultDetectionStatus.LIKELY_RESULTS
    assert review.result_detection_reason == (
        "Reports outcomes from the registered trial."
    )
    assert review.discovery_methods == (
        "pubmed_gpt_v2_live_cached",
        "linked_at_registration_cached",
    )


def test_export_is_idempotent_for_identical_content(
    tmp_path: Path,
) -> None:
    first = export_trialscout_payload(
        FIXTURE_PATH,
        tmp_path,
    )
    second = export_trialscout_payload(
        FIXTURE_PATH,
        tmp_path,
    )

    assert first == second


def test_reexport_updates_detection_but_preserves_human_review(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    source = tmp_path / "trialscout.json"
    source.write_text(FIXTURE_PATH.read_text(encoding="utf-8"), encoding="utf-8")
    first = export_trialscout_payload(source, workspace)
    completed = record_review_decision(
        workspace,
        "chictr-onc-99000001__pmid-99000001",
        decision=LinkDecision.CONFIRMED,
        relationship=PublicationRelationship.PRIMARY_RESULTS,
        reviewer="Reviewer A",
        reviewed_at=datetime(2026, 10, 4, 10, 0, tzinfo=UTC),
        evidence_summary="Registry ID and trial characteristics agree.",
    )
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    payload["detectionResults"] = [
        {
            "pmid": "99000001",
            "success": True,
            "hasResults": True,
            "result": {
                "hasResults": True,
                "reason": "Reports trial results.",
            },
        }
    ]
    source.write_text(json.dumps(payload), encoding="utf-8")

    second = export_trialscout_payload(source, workspace)

    assert second.review_paths == first.review_paths
    updated = TrialPublicationReview.model_validate_json(
        second.review_paths[0].read_text(encoding="utf-8")
    )
    assert updated.decision is completed.decision
    assert updated.relationship is completed.relationship
    assert updated.reviewer == completed.reviewer
    assert updated.result_detection_status is ResultDetectionStatus.LIKELY_RESULTS
    assert updated.result_detection_reason == "Reports trial results."


def test_export_refuses_conflicting_existing_content(
    tmp_path: Path,
) -> None:
    conflicting_path = tmp_path / "publications" / "pmid-99000001" / "publication.json"
    conflicting_path.parent.mkdir(parents=True)
    conflicting_path.write_text("{}\n", encoding="utf-8")

    with pytest.raises(
        FileExistsError,
        match="refusing to overwrite different content",
    ):
        export_trialscout_payload(
            FIXTURE_PATH,
            tmp_path,
        )

    registration_path = (
        tmp_path / "trials" / "chictr-onc-99000001" / "registration.json"
    )
    assert not registration_path.exists()
