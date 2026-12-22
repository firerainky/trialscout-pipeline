import json
from datetime import UTC, datetime
from pathlib import Path

from reportlab.pdfgen.canvas import Canvas

from trial_pipeline import primary_fidelity
from trial_pipeline.models import (
    FullTextStatus,
    LinkDecision,
    Publication,
    TrialPublicationReview,
    TrialRegistration,
)
from trial_pipeline.workflow import WorkflowStage, inspect_workspace


def _write_pdf(path: Path, doi: str) -> None:
    document = Canvas(str(path))
    for text in (f"A primary trial results paper\nDOI: {doi}",):
        for index, line in enumerate(text.splitlines()):
            document.drawString(72, 720 - 14 * index, line)
        document.showPage()
    document.save()


def test_import_primary_fidelity_creates_comparison_ready_workspace(
    tmp_path: Path,
    monkeypatch,
) -> None:
    trial_id = "NCT00000001"
    doi = "10.1234/example.1"
    pair = tmp_path / "source" / "T00001__NCT00000001__P00001"
    registry = pair / "01_registry"
    publication_source = pair / "02_primary_publication"
    metadata_directory = pair / "03_metadata"
    registry.mkdir(parents=True)
    publication_source.mkdir()
    metadata_directory.mkdir()

    (registry / "NCT00000001_current.json").write_text(
        json.dumps(
            {
                "protocolSection": {
                    "identificationModule": {
                        "nctId": trial_id,
                        "briefTitle": "A registered trial",
                    },
                    "designModule": {
                        "studyType": "INTERVENTIONAL",
                        "enrollmentInfo": {"count": 12, "type": "ACTUAL"},
                    },
                    "outcomesModule": {
                        "primaryOutcomes": [
                            {
                                "measure": "Primary outcome",
                                "timeFrame": "Three months",
                            }
                        ]
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    pdf = publication_source / "P00001.pdf"
    _write_pdf(pdf, doi)
    (metadata_directory / "metadata.json").write_text(
        json.dumps(
            {
                "registry_id": trial_id,
                "publication_doi": doi,
                "selected_primary_publication_id": "P00001",
            }
        ),
        encoding="utf-8",
    )

    retrieved_at = datetime(2026, 10, 6, tzinfo=UTC)
    monkeypatch.setattr(
        primary_fidelity,
        "_crossref_work",
        lambda _root, _doi: (
            {
                "title": ["A primary trial results paper"],
                "author": [{"given": "A", "family": "Author"}],
                "container-title": ["Trials"],
                "published": {"date-parts": [[2026, 1, 2]]},
            },
            retrieved_at,
        ),
    )

    workspace_root = tmp_path / "workspace"
    result = primary_fidelity.import_primary_fidelity_corpus(
        tmp_path / "source",
        workspace_root,
    )

    assert len(result.pairs) == 1
    imported = result.pairs[0]
    assert imported.fulltext_status == FullTextStatus.OK.value

    registration = TrialRegistration.model_validate_json(
        next(imported.workspace.glob("trials/*/registration.json")).read_text()
    )
    publication = Publication.model_validate_json(
        next(imported.workspace.glob("publications/*/publication.json")).read_text()
    )
    review = TrialPublicationReview.model_validate_json(
        next(imported.workspace.glob("reviews/*/review.json")).read_text()
    )
    assert registration.outcomes[0].measure == "Primary outcome"
    assert publication.publication_id == f"DOI:{doi}"
    assert review.decision is LinkDecision.CONFIRMED

    status = inspect_workspace(imported.workspace, include_low_priority=True)
    assert status.candidates[0].stage is WorkflowStage.READY_FOR_COMPARISON

    repeated = primary_fidelity.import_primary_fidelity_corpus(
        tmp_path / "source",
        workspace_root,
    )
    assert repeated == result
