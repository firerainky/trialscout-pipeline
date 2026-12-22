import csv
import json
from datetime import UTC, datetime
from pathlib import Path

from reportlab.pdfgen.canvas import Canvas

from trial_pipeline.cli import main
from trial_pipeline.corpus import import_user_corpus, match_user_corpus


def make_pdf(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    document = Canvas(str(path))
    for index, line in enumerate(text.splitlines()):
        document.drawString(72, 720 - 14 * index, line)
    document.showPage()
    document.save()
    return path


def test_import_user_corpus_deduplicates_and_preserves_provenance(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    first = make_pdf(source / "VIP" / "Paper A.pdf", "Trial NCT12345678 results")
    duplicate = source / "CBM" / "Paper A duplicate.pdf"
    duplicate.parent.mkdir(parents=True)
    duplicate.write_bytes(first.read_bytes())
    make_pdf(source / "cnki" / "Paper B.pdf", "Other results")

    result = import_user_corpus(
        source,
        tmp_path / "corpus",
        imported_at=datetime(2026, 11, 3, tzinfo=UTC),
    )

    assert result.source_pdf_count == 3
    assert result.unique_paper_count == 2
    assert result.duplicate_pdf_count == 1
    duplicated = next(paper for paper in result.papers if paper.duplicate_count == 2)
    assert duplicated.registry_ids == ("NCT12345678",)
    assert duplicated.paper_path.read_bytes() == first.read_bytes()
    assert duplicated.fulltext_status == "OK"
    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest["source_pdf_count"] == 3
    assert manifest["unique_paper_count"] == 2
    assert len(manifest["papers"][0]["source_paths"]) in {1, 2}
    assert manifest["papers"][0]["paper_relative_path"].startswith("papers/")
    with result.catalog_path.open(encoding="utf-8-sig", newline="") as stream:
        catalog = list(csv.DictReader(stream))
    assert len(catalog) == 2
    assert catalog[0]["publication_id"].startswith("local:")
    assert (result.output_root / catalog[0]["pdf_path"]).is_file()


def test_corpus_import_cli_reports_summary(
    tmp_path: Path,
    capsys,
) -> None:
    source = tmp_path / "source"
    make_pdf(source / "paper.pdf", "Readable paper")
    output = tmp_path / "corpus"

    exit_code = main(
        [
            "corpus",
            "import",
            "--input",
            str(source),
            "--output",
            str(output),
        ]
    )

    assert exit_code == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["source_pdfs"] == 1
    assert summary["unique_papers"] == 1
    assert summary["fulltext_statuses"] == {"OK": 1}
    assert Path(summary["manifest"]).is_file()
    assert Path(summary["catalog"]).is_file()


class FakeMatchProvider:
    identity = "fake:matcher"

    def __init__(self) -> None:
        self.calls = 0

    def complete_json(self, *, prompt, response_schema):
        self.calls += 1
        assert "T-PRP" in prompt
        assert "trial_id" in response_schema["properties"]
        return (
            {
                "trial_id": "T-PRP",
                "match_level": "较可能",
                "confidence": 0.82,
                "supporting_evidence": ["Intervention: Platelet rich plasma"],
                "conflicts": ["样本量未报告"],
                "rationale": "干预措施一致。",
            },
            {"prompt_tokens": 100, "completion_tokens": 20},
        )


def test_match_user_corpus_uses_direct_ids_then_model_candidates(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    make_pdf(source / "direct.pdf", "Registered as 12345678")
    make_pdf(source / "semantic.pdf", "Treatment used platelet rich plasma")
    corpus = tmp_path / "corpus"
    import_user_corpus(
        source,
        corpus,
        imported_at=datetime(2026, 11, 3, tzinfo=UTC),
    )
    trials = tmp_path / "trials.csv"
    with trials.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=[
                "Trial ID",
                "Registry ID(s)",
                "Title",
                "Primary modality",
                "Intervention",
                "Co-intervention",
                "Comparator",
                "Registered primary outcome(s)",
                "Planned sample size, n",
            ],
        )
        writer.writeheader()
        writer.writerows(
            [
                {
                    "Trial ID": "T-DIRECT",
                    "Registry ID(s)": "NCT12345678",
                    "Title": "Direct trial",
                    "Primary modality": "Other",
                    "Intervention": "Other",
                },
                {
                    "Trial ID": "T-PRP",
                    "Registry ID(s)": "NCT87654321",
                    "Title": "PRP trial",
                    "Primary modality": "PRP / PRF",
                    "Intervention": "Platelet rich plasma",
                },
            ]
        )
    provider = FakeMatchProvider()

    result = match_user_corpus(
        corpus,
        trials,
        tmp_path / "matches",
        provider=provider,
        matched_at=datetime(2026, 11, 3, tzinfo=UTC),
    )

    assert result.paper_count == 2
    assert result.failed_count == 0
    assert provider.calls == 1
    rows = json.loads(result.results_json.read_text(encoding="utf-8"))
    by_title = {row["title"]: row for row in rows}
    assert by_title["direct"]["trial_id"] == "T-DIRECT"
    assert by_title["direct"]["match_level"] == "明确"
    assert by_title["semantic"]["trial_id"] == "T-PRP"
    assert by_title["semantic"]["candidate_trial_ids"][0] == "T-PRP"
