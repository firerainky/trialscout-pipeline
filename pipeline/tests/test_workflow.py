import json
from datetime import UTC, datetime
from pathlib import Path

from reportlab.pdfgen.canvas import Canvas
import pytest

from trial_pipeline.cli import main
from trial_pipeline.export import export_trialscout_payload
from trial_pipeline.fulltext import import_publication_pdf
from trial_pipeline.models import (
    COMPARISON_DIMENSIONS,
    ComparisonMethod,
    ComparisonVerdict,
    DimensionComparison,
    EvidenceExcerpt,
    LinkDecision,
    PublicationRelationship,
    TrialPublicationComparison,
)
from trial_pipeline.review import record_review_decision
from trial_pipeline.workflow import (
    NextAction,
    WorkflowStage,
    inspect_workspace,
    suggested_commands,
)

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "trialscout_live_payload.json"
REVIEW_KEY = "chictr-onc-99000001__pmid-99000001"


def make_workspace(path: Path) -> Path:
    export_trialscout_payload(FIXTURE_PATH, path)
    return path


def confirm_results(workspace: Path) -> None:
    record_review_decision(
        workspace,
        REVIEW_KEY,
        decision=LinkDecision.CONFIRMED,
        relationship=PublicationRelationship.PRIMARY_RESULTS,
        reviewer="Reviewer A",
        reviewed_at=datetime(2026, 10, 4, 10, 0, tzinfo=UTC),
        evidence_summary="Registry ID and trial characteristics agree.",
    )


def make_pdf(path: Path) -> Path:
    document = Canvas(str(path))
    for text in ("Trial outcomes and adverse events",):
        for index, line in enumerate(text.splitlines()):
            document.drawString(72, 720 - 14 * index, line)
        document.showPage()
    document.save()
    return path


def write_comparison(workspace: Path) -> Path:
    evidence = (EvidenceExcerpt(quote="supporting evidence"),)
    comparison = TrialPublicationComparison(
        trial_id="ChiCTR-ONC-99000001",
        publication_id="PMID:99000001",
        review_key=REVIEW_KEY,
        method=ComparisonMethod.HUMAN,
        assessor="Reviewer A",
        assessed_at=datetime(2026, 10, 4, 11, 0, tzinfo=UTC),
        dimensions=tuple(
            DimensionComparison(
                dimension=dimension,
                verdict=ComparisonVerdict.CONSISTENT,
                rationale="The sources agree.",
                registration_evidence=evidence,
                publication_evidence=evidence,
                confidence=0.9,
            )
            for dimension in COMPARISON_DIMENSIONS
        ),
    )
    destination = workspace / "comparisons" / REVIEW_KEY / "comparison.json"
    destination.parent.mkdir(parents=True)
    destination.write_text(
        json.dumps(
            comparison.model_dump(mode="json", exclude_computed_fields=True),
            indent=2,
        ),
        encoding="utf-8",
    )
    return destination


def test_workspace_status_tracks_candidate_through_pipeline(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)

    pending = inspect_workspace(workspace).candidates[0]
    assert pending.stage is WorkflowStage.AWAITING_LINK_REVIEW
    assert pending.next_action is NextAction.REVIEW_CANDIDATE
    assert "review show" in suggested_commands(workspace, pending)[0]
    assert "review decide" in suggested_commands(workspace, pending)[1]

    confirm_results(workspace)
    missing_pdf = inspect_workspace(workspace).candidates[0]
    assert missing_pdf.stage is WorkflowStage.FULLTEXT_REQUIRED
    assert missing_pdf.next_action is NextAction.IMPORT_PDF
    assert (
        "--pdf /absolute/path/to/paper.pdf"
        in suggested_commands(workspace, missing_pdf)[0]
    )

    import_publication_pdf(
        workspace,
        "pmid-99000001",
        make_pdf(tmp_path / "paper.pdf"),
    )
    ready = inspect_workspace(workspace).candidates[0]
    assert ready.stage is WorkflowStage.READY_FOR_COMPARISON
    assert ready.next_action is NextAction.RUN_COMPARISON
    assert "comparison run-ai" in suggested_commands(workspace, ready)[0]

    comparison_path = write_comparison(workspace)
    report_required = inspect_workspace(workspace).candidates[0]
    assert report_required.stage is WorkflowStage.REPORT_REQUIRED
    assert report_required.next_action is NextAction.GENERATE_REPORT
    assert "comparison report" in suggested_commands(workspace, report_required)[0]

    comparison_path.with_name("report.md").write_text("# Report\n", encoding="utf-8")
    complete = inspect_workspace(workspace).candidates[0]
    assert complete.stage is WorkflowStage.COMPLETE
    assert complete.next_action is NextAction.NONE
    assert suggested_commands(workspace, complete) == ()


def test_confirmed_protocol_needs_no_results_comparison(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)
    record_review_decision(
        workspace,
        REVIEW_KEY,
        decision=LinkDecision.CONFIRMED,
        relationship=PublicationRelationship.PROTOCOL,
        reviewer="Reviewer A",
        reviewed_at=datetime(2026, 10, 4, 10, 0, tzinfo=UTC),
        evidence_summary="This publication is the trial protocol.",
    )

    candidate = inspect_workspace(workspace).candidates[0]

    assert candidate.stage is WorkflowStage.LINKED_NON_RESULTS
    assert candidate.next_action is NextAction.NONE


def test_unusable_fulltext_suggests_explicit_replacement(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)
    confirm_results(workspace)
    scanned_pdf = tmp_path / "scanned.pdf"
    document = Canvas(str(scanned_pdf))
    for text in ("",):
        for index, line in enumerate(text.splitlines()):
            document.drawString(72, 720 - 14 * index, line)
        document.showPage()
    document.save()
    import_publication_pdf(workspace, "pmid-99000001", scanned_pdf)

    candidate = inspect_workspace(workspace).candidates[0]
    command = suggested_commands(workspace, candidate)[0]

    assert candidate.stage is WorkflowStage.FULLTEXT_UNUSABLE
    assert candidate.next_action is NextAction.REPLACE_OR_OCR_PDF
    assert "ocr-corrected-paper.pdf" in command
    assert command.endswith("--replace")


def test_status_command_outputs_summary_and_next_action(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = make_workspace(tmp_path)

    exit_code = main(["status", "--workspace", str(workspace)])

    assert exit_code == 0
    output = json.loads(capsys.readouterr().out)
    assert output["summary"]["total_candidates"] == 1
    assert output["summary"]["priority_counts"] == {"FALLBACK": 1}
    assert output["summary"]["manual_search"]["stage"] == "MANUAL_SEARCH_REQUIRED"
    assert (
        "search prepare" in output["summary"]["manual_search"]["suggested_commands"][0]
    )
    assert output["candidates"][0]["stage"] == "AWAITING_LINK_REVIEW"
    assert output["candidates"][0]["next_action"] == "REVIEW_CANDIDATE"
    assert len(output["candidates"][0]["suggested_commands"]) == 2
    assert "review show" in output["candidates"][0]["suggested_commands"][0]
