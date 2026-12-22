"""Run an isolated synthetic example using the same pipeline as a manual review."""

from datetime import UTC, datetime
from pathlib import Path
from tempfile import mkdtemp

from reportlab.pdfgen.canvas import Canvas
from trial_pipeline.comparison import (
    generate_comparison_report,
    import_comparison_response,
)
from trial_pipeline.export import export_trialscout_payload
from trial_pipeline.fulltext import import_publication_pdf
from trial_pipeline.models import (
    ComparisonMethod,
    LinkDecision,
    PublicationRelationship,
)
from trial_pipeline.review import record_review_decision
from trial_pipeline.workflow import WorkflowStage, inspect_workspace

ROOT = Path(__file__).resolve().parents[1]
KEY = "chictr-onc-99000001__pmid-99000001"
DATE = datetime(2026, 10, 4, 12, tzinfo=UTC)


def article(path: Path) -> None:
    pdf = Canvas(str(path), invariant=True)
    pdf.setTitle("TrialScout | Fictional reminder study")
    pdf.setAuthor("TrialScout demo")
    pdf.setFont("Helvetica-Bold", 11)
    pdf.setFillColorRGB(0.03, 0.40, 0.42)
    pdf.drawString(54, 770, "TRIALSCOUT    /    FICTIONAL EXAMPLE")
    pdf.setFillColorRGB(0.10, 0.17, 0.28)
    pdf.setFont("Helvetica-Bold", 22)
    pdf.drawString(54, 710, "Reminder cards and task completion")
    pdf.setFont("Helvetica", 12)
    for i, line in enumerate(
        [
            "Simulated trial ChiCTR-ONC-99000001 | 40 participants",
            "Participants received a printed reminder card or no reminder.",
            "The only primary outcome was task completion.",
            "Task completion meant finishing all five tasks.",
            "Observers used a checklist on day 7.",
            "Sixteen of 20 participants with cards finished, compared with 12 of 20 controls.",
            "Secondary outcomes and adverse events were not described.",
        ]
    ):
        pdf.drawString(54, 660 - 26 * i, line)
    pdf.save()


def run(base: Path) -> Path:
    base.mkdir(parents=True, exist_ok=True)
    workspace = Path(mkdtemp(prefix="run-", dir=base))
    print(f"Synthetic example | No external services | {workspace}")
    export_trialscout_payload(ROOT / "examples/trial.json", workspace)
    print("1/4  Imported one registration and one candidate.")
    record_review_decision(
        workspace,
        KEY,
        decision=LinkDecision.CONFIRMED,
        relationship=PublicationRelationship.PRIMARY_RESULTS,
        reviewer="Demo (scripted)",
        reviewed_at=DATE,
        evidence_summary="Fictional trial ID and reminder intervention match.",
    )
    print("2/4  Recorded the example linkage decision.")
    paper = workspace / "article.pdf"
    article(paper)
    import_publication_pdf(workspace, "pmid-99000001", paper)
    print("3/4  Created a fictional PDF and extracted its text.")
    _, comparison = import_comparison_response(
        workspace,
        KEY,
        ROOT / "examples/assessment.json",
        method=ComparisonMethod.HUMAN,
        assessor="TrialScout demo (preset judgments)",
        assessed_at=DATE,
    )
    report = generate_comparison_report(workspace, KEY).path
    if inspect_workspace(workspace).candidates[0].stage != WorkflowStage.COMPLETE:
        raise RuntimeError("Demo workspace did not reach COMPLETE")
    print("4/4  COMPLETE | Validated excerpts and rendered the preset assessment.")
    for item in comparison.dimensions:
        print(f"     {item.dimension.value:22} {item.verdict.value}")
    print("Four primary outcomes were registered. The paper names only one.")
    print(f"Report: {report}")
    return report


if __name__ == "__main__":
    run(ROOT / "workspace/demo")
