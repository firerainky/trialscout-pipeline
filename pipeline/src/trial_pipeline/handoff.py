"""Build a portable result package with its referenced local-paper corpus."""

from __future__ import annotations

import csv
import json
import shutil
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class HandoffPackageResult:
    output_root: Path
    summary_csv: Path
    trial_publications_csv: Path
    local_papers_csv: Path
    local_corpus: Path


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.resolve().open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None:
            raise ValueError(f"CSV has no header: {path}")
        return list(reader.fieldnames), list(reader)


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _portable_manifest(corpus: Path) -> None:
    manifest_path = corpus / "manifest.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    for paper in payload.get("papers", []):
        paper_key = str(paper["paper_key"])
        paper_relative = f"papers/{paper_key}/paper.pdf"
        fulltext_relative = f"papers/{paper_key}/fulltext.json"
        paper["paper_path"] = paper_relative
        paper["paper_relative_path"] = paper_relative
        paper["fulltext_path"] = fulltext_relative
        paper["fulltext_relative_path"] = fulltext_relative
    payload["output_root"] = "."
    manifest_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def create_handoff_package(
    *,
    summary_csv: Path,
    trial_publications_csv: Path,
    corpus_root: Path,
    output_root: Path,
) -> HandoffPackageResult:
    """Copy results and corpus into a self-contained directory with relative paths."""

    for source in (summary_csv, trial_publications_csv):
        if not source.resolve().is_file():
            raise ValueError(f"required result CSV does not exist: {source}")
    resolved_corpus = corpus_root.resolve()
    if not (resolved_corpus / "manifest.json").is_file():
        raise ValueError(f"corpus manifest does not exist: {resolved_corpus}")
    if not (resolved_corpus / "local_papers.csv").is_file():
        raise ValueError(f"corpus catalog does not exist: {resolved_corpus}")

    resolved_output = output_root.resolve()
    if resolved_output.exists() and any(resolved_output.iterdir()):
        raise FileExistsError(f"handoff output is not empty: {resolved_output}")
    resolved_output.mkdir(parents=True, exist_ok=True)

    packaged_summary = resolved_output / "results.csv"
    shutil.copyfile(summary_csv.resolve(), packaged_summary)

    publication_fields, publication_rows = _read_csv(trial_publications_csv)
    if (
        "publication_id" not in publication_fields
        or "local_pdf_path" not in publication_fields
    ):
        raise ValueError(
            "trial publications CSV requires publication_id and local_pdf_path columns"
        )
    for row in publication_rows:
        if row.get("local_pdf_path"):
            row["local_pdf_path"] = f"local_corpus/{row['local_pdf_path']}"
    packaged_publications = resolved_output / "trial_publications.csv"
    _write_csv(packaged_publications, publication_fields, publication_rows)

    packaged_corpus = resolved_output / "local_corpus"
    shutil.copytree(resolved_corpus, packaged_corpus, dirs_exist_ok=True)
    _portable_manifest(packaged_corpus)

    catalog_fields, catalog_rows = _read_csv(resolved_corpus / "local_papers.csv")
    for row in catalog_rows:
        row["pdf_path"] = f"local_corpus/{row['pdf_path']}"
        row["fulltext_path"] = f"local_corpus/{row['fulltext_path']}"
    packaged_catalog = resolved_output / "local_papers.csv"
    _write_csv(packaged_catalog, catalog_fields, catalog_rows)

    (resolved_output / "README.md").write_text(
        """# TrialScout result package

Start with `trial_publications.csv`. Each row is one trial-publication candidate.
For a local paper, `source_type` is `user_corpus` and `local_pdf_path` points to
the PDF inside this package. `publication_id` is the stable join key shared with
`local_papers.csv`. The compact trial-level summary is `results.csv`.

The `local_corpus/` directory contains the original PDF (`paper.pdf`), extracted
text (`fulltext.json`), a portable `manifest.json`, and its own catalog.
""",
        encoding="utf-8",
    )

    return HandoffPackageResult(
        output_root=resolved_output,
        summary_csv=packaged_summary,
        trial_publications_csv=packaged_publications,
        local_papers_csv=packaged_catalog,
        local_corpus=packaged_corpus,
    )
