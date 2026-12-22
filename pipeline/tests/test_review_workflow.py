import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from trial_pipeline.cli import main
from trial_pipeline.export import export_trialscout_payload
from trial_pipeline.models import LinkDecision, PublicationRelationship
from trial_pipeline.review import (
    list_reviews,
    load_review_context,
    record_review_decision,
    review_file,
)

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "trialscout_live_payload.json"
REVIEW_KEY = "chictr-onc-99000001__pmid-99000001"


def make_workspace(path: Path) -> Path:
    export_trialscout_payload(FIXTURE_PATH, path)
    return path


def make_detection_workspace(path: Path) -> Path:
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    base_publication = payload["publications"][0]
    payload["publications"] = [
        base_publication,
        {
            **base_publication,
            "pmid": "99000002",
            "title": "A related publication without trial results.",
        },
    ]
    payload["detectionResults"] = [
        {
            "pmid": pmid,
            "success": True,
            "hasResults": has_results,
            "result": {
                "hasResults": has_results,
                "reason": reason,
            },
        }
        for pmid, has_results, reason in (
            ("99000001", True, "Reports trial results."),
            ("99000002", False, "Does not report trial results."),
        )
    ]
    source = path / "trialscout.json"
    source.write_text(json.dumps(payload), encoding="utf-8")
    workspace = path / "workspace"
    export_trialscout_payload(source, workspace)
    return workspace


def test_exported_candidate_can_be_listed_and_opened(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)

    reviews = list_reviews(workspace)
    assert len(reviews) == 1
    assert reviews[0].review_key == REVIEW_KEY

    context = load_review_context(workspace, REVIEW_KEY)
    assert context.registration.trial_id == "ChiCTR-ONC-99000001"
    assert context.publication.publication_id == "PMID:99000001"
    assert context.review.decision is LinkDecision.PENDING_REVIEW


def test_completed_review_survives_reexport(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)
    reviewed_at = datetime(2026, 10, 3, 11, 30, tzinfo=UTC)

    completed = record_review_decision(
        workspace,
        REVIEW_KEY,
        decision=LinkDecision.CONFIRMED,
        relationship=PublicationRelationship.PRIMARY_RESULTS,
        reviewer="Reviewer A",
        reviewed_at=reviewed_at,
        evidence_summary="Registry ID and study characteristics agree.",
    )
    export_trialscout_payload(FIXTURE_PATH, workspace)

    preserved = load_review_context(workspace, REVIEW_KEY).review
    assert preserved == completed
    assert preserved.comparison_eligible is True


def test_review_file_rejects_path_traversal(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="invalid review key"):
        review_file(tmp_path, "../../outside")


def test_review_list_command_outputs_candidate_json(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = make_workspace(tmp_path)

    exit_code = main(["review", "list", "--workspace", str(workspace)])

    assert exit_code == 0
    output = json.loads(capsys.readouterr().out)
    assert output[0]["review_key"] == REVIEW_KEY
    assert output[0]["priority"] == "FALLBACK"
    assert output[0]["result_detection_status"] == "NOT_EVALUATED"
    assert output[0]["decision"] == "PENDING_REVIEW"


def test_review_list_defaults_to_actionable_candidates(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = make_detection_workspace(tmp_path)

    assert main(["review", "list", "--workspace", str(workspace)]) == 0
    actionable = json.loads(capsys.readouterr().out)
    assert [item["publication_id"] for item in actionable] == ["PMID:99000001"]
    assert actionable[0]["priority"] == "HIGH"

    assert (
        main(
            [
                "review",
                "list",
                "--workspace",
                str(workspace),
                "--queue",
                "all",
            ]
        )
        == 0
    )
    all_candidates = json.loads(capsys.readouterr().out)
    assert [item["priority"] for item in all_candidates] == ["HIGH", "LOW"]

    assert (
        main(
            [
                "review",
                "list",
                "--workspace",
                str(workspace),
                "--queue",
                "low",
            ]
        )
        == 0
    )
    low_priority = json.loads(capsys.readouterr().out)
    assert [item["publication_id"] for item in low_priority] == ["PMID:99000002"]

    record_review_decision(
        workspace,
        "chictr-onc-99000001__pmid-99000002",
        decision=LinkDecision.REJECTED,
        relationship=PublicationRelationship.UNKNOWN,
        reviewer="Reviewer A",
        reviewed_at=datetime(2026, 10, 4, 10, 0, tzinfo=UTC),
        evidence_summary="The article does not report this trial's results.",
    )
    assert main(["review", "list", "--workspace", str(workspace)]) == 0
    actionable_with_completed = json.loads(capsys.readouterr().out)
    assert [item["publication_id"] for item in actionable_with_completed] == [
        "PMID:99000001",
        "PMID:99000002",
    ]


def test_review_show_command_displays_trial_and_publication(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = make_workspace(tmp_path)

    exit_code = main(["review", "show", REVIEW_KEY, "--workspace", str(workspace)])

    assert exit_code == 0
    output = capsys.readouterr().out
    assert "TRIAL" in output
    assert "ChiCTR-ONC-99000001" in output
    assert "PUBLICATION" in output
    assert "PMID:99000001" in output
    assert "DOI:10.1000/demo-one" in output
    assert "https://pubmed.ncbi.nlm.nih.gov/99000001/" in output
    assert "https://doi.org/10.1000/demo-one" in output
    assert "Candidate priority: FALLBACK" in output
    assert "Result detection: NOT_EVALUATED" in output


def test_review_decide_command_records_confirmation(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = make_workspace(tmp_path)

    exit_code = main(
        [
            "review",
            "decide",
            REVIEW_KEY,
            "--workspace",
            str(workspace),
            "--decision",
            "confirmed",
            "--relationship",
            "primary-results",
            "--reviewer",
            "Reviewer A",
            "--evidence",
            "Registry ID and intervention agree.",
        ]
    )

    assert exit_code == 0
    output = json.loads(capsys.readouterr().out)
    assert output["decision"] == "CONFIRMED"
    assert output["relationship"] == "PRIMARY_RESULTS"
    assert output["comparison_eligible"] is True

    review = load_review_context(workspace, REVIEW_KEY).review
    assert review.reviewer == "Reviewer A"
    assert review.comparison_eligible is True


def test_review_decide_command_prompts_for_human_input(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = make_workspace(tmp_path)
    answers = iter(
        [
            "confirmed",
            "primary_results",
            "Reviewer B",
            "Registry ID and authors agree.",
            "Checked against the abstract.",
        ]
    )
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))

    exit_code = main(["review", "decide", REVIEW_KEY, "--workspace", str(workspace)])

    assert exit_code == 0
    capsys.readouterr()
    review = load_review_context(workspace, REVIEW_KEY).review
    assert review.decision is LinkDecision.CONFIRMED
    assert review.relationship is PublicationRelationship.PRIMARY_RESULTS
    assert review.reviewer == "Reviewer B"
    assert review.notes == "Checked against the abstract."


def test_rejected_command_refuses_results_relationship(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)

    with pytest.raises(
        ValueError,
        match="relationship can only be assigned to a confirmed link",
    ):
        main(
            [
                "review",
                "decide",
                REVIEW_KEY,
                "--workspace",
                str(workspace),
                "--decision",
                "rejected",
                "--relationship",
                "primary-results",
                "--reviewer",
                "Reviewer A",
                "--evidence",
                "The interventions conflict.",
            ]
        )
