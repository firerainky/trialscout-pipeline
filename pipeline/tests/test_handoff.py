import csv
import json
from pathlib import Path

from trial_pipeline.handoff import create_handoff_package


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def test_handoff_package_uses_portable_local_pdf_paths(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus"
    paper = corpus / "papers" / "abc123"
    paper.mkdir(parents=True)
    (paper / "paper.pdf").write_bytes(b"%PDF-1.4\n%%EOF")
    (paper / "fulltext.json").write_text('{"pages": []}', encoding="utf-8")
    (corpus / "manifest.json").write_text(
        json.dumps(
            {
                "papers": [
                    {
                        "paper_key": "abc123",
                        "paper_path": str(paper / "paper.pdf"),
                        "fulltext_path": str(paper / "fulltext.json"),
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    (corpus / "local_papers.csv").write_text(
        "publication_id,local_paper_key,title,pdf_path,fulltext_path\n"
        "local:abc123,abc123,Example,papers/abc123/paper.pdf,"
        "papers/abc123/fulltext.json\n",
        encoding="utf-8",
    )
    summary = tmp_path / "results.csv"
    summary.write_text("trial_id,tool_results\nNCT1,TRUE\n", encoding="utf-8")
    publications = tmp_path / "trial_publications.csv"
    publications.write_text(
        "trial_id,publication_id,source_type,title,local_pdf_path\n"
        "NCT1,local:abc123,user_corpus,Example,papers/abc123/paper.pdf\n",
        encoding="utf-8",
    )

    result = create_handoff_package(
        summary_csv=summary,
        trial_publications_csv=publications,
        corpus_root=corpus,
        output_root=tmp_path / "handoff",
    )

    row = _rows(result.trial_publications_csv)[0]
    assert row["publication_id"] == "local:abc123"
    assert row["local_pdf_path"] == "local_corpus/papers/abc123/paper.pdf"
    assert (result.output_root / row["local_pdf_path"]).is_file()
    catalog_row = _rows(result.local_papers_csv)[0]
    assert (result.output_root / catalog_row["pdf_path"]).is_file()
    manifest = json.loads(
        (result.local_corpus / "manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["papers"][0]["paper_path"] == "papers/abc123/paper.pdf"
