import json
from datetime import UTC, datetime
from pathlib import Path

from reportlab.pdfgen.canvas import Canvas

from trial_pipeline.comparison import (
    generate_comparison_report,
    run_ai_comparison,
)
from trial_pipeline.export import export_trialscout_payload
from trial_pipeline.fulltext import import_publication_pdf
from trial_pipeline.models import (
    COMPARISON_DIMENSIONS,
    LinkDecision,
    PublicationRelationship,
)
from trial_pipeline.review import record_review_decision
from trial_pipeline.workflow import NextAction, WorkflowStage, inspect_workspace

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "trialscout_live_payload.json"
REVIEW_KEY = "chictr-onc-99000001__pmid-99000001"


def _make_pdf(path: Path) -> Path:
    document = Canvas(str(path))
    for text in ("Methods, outcomes, results, and adverse events",):
        for index, line in enumerate(text.splitlines()):
            document.drawString(72, 720 - 14 * index, line)
        document.showPage()
    document.save()
    return path


def test_fresh_workspace_reaches_complete_without_external_services(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "fresh-workspace"
    exported = export_trialscout_payload(FIXTURE_PATH, workspace)
    assert exported.registration_path.is_file()
    assert inspect_workspace(workspace).candidates[0].stage is (
        WorkflowStage.AWAITING_LINK_REVIEW
    )

    record_review_decision(
        workspace,
        REVIEW_KEY,
        decision=LinkDecision.CONFIRMED,
        relationship=PublicationRelationship.PRIMARY_RESULTS,
        reviewer="Acceptance reviewer",
        reviewed_at=datetime(2026, 10, 4, 12, 0, tzinfo=UTC),
        evidence_summary="Registry ID, intervention, and outcomes agree.",
    )
    import_publication_pdf(
        workspace,
        "pmid-99000001",
        _make_pdf(tmp_path / "article.pdf"),
    )
    ready = inspect_workspace(workspace).candidates[0]
    assert ready.stage is WorkflowStage.READY_FOR_COMPARISON

    class FakeProvider:
        identity = "acceptance:fake-provider"

        def complete_json(self, *, prompt: str, response_schema: dict) -> tuple:
            assert "PRIMARY_OUTCOMES" in prompt
            assert "dimensions" in response_schema["properties"]
            return {
                "dimensions": [
                    {
                        "dimension": dimension.value,
                        "verdict": "CONSISTENT",
                        "rationale": f"The evidence supports {dimension.value}.",
                        "registration_evidence": [
                            {
                                "quote": "Task completion",
                                "location": "outcomes[0].measure",
                            }
                        ],
                        "publication_evidence": [
                            {
                                "quote": "outcomes, results, and adverse events",
                                "location": "page 1",
                            }
                        ],
                        "confidence": 0.8,
                    }
                    for dimension in COMPARISON_DIMENSIONS
                ]
            }, {"total_tokens": 42}

    result = run_ai_comparison(
        workspace,
        REVIEW_KEY,
        FakeProvider(),
        assessed_at=datetime(2026, 10, 4, 12, 30, tzinfo=UTC),
    )
    assert result.comparison_path.is_file()
    assert result.report_path.is_file()
    usage = json.loads(result.usage_path.read_text(encoding="utf-8"))
    assert usage["usage"]["total_tokens"] == 42

    completed = inspect_workspace(workspace).candidates[0]
    assert completed.stage is WorkflowStage.COMPLETE
    assert completed.next_action is NextAction.NONE
    regenerated = generate_comparison_report(workspace, REVIEW_KEY)
    assert regenerated.path.read_text(encoding="utf-8") == (
        result.report_path.read_text(encoding="utf-8")
    )
