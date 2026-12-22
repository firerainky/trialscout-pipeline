"""Import user-supplied PDFs into a deduplicated, auditable corpus."""

from __future__ import annotations

import csv
import hashlib
import json
import re
import shutil
import unicodedata
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from pydantic import Field, field_validator, model_validator

from .fulltext import extract_pdf
from .models import FrozenModel, PublicationFullText

_REGISTRY_PATTERNS = (
    re.compile(r"\bNCT\s*[-:]?\s*\d{8}\b", re.IGNORECASE),
    re.compile(r"\bISRCTN\s*[-:]?\s*\d{8}\b", re.IGNORECASE),
    re.compile(r"\bDRKS\s*[-:]?\s*\d{8}\b", re.IGNORECASE),
    re.compile(r"\bKCT\s*[-:]?\s*\d{7}\b", re.IGNORECASE),
    re.compile(r"\bIRCT[0-9A-Z-]+\b", re.IGNORECASE),
    re.compile(
        r"\bCTRI\s*[-/]?\s*\d{4}\s*[-/]\s*\d{2}\s*[-/]\s*\d{6}\b", re.IGNORECASE
    ),
    re.compile(r"\bChiCTR\s*[-:]?\s*[A-Z]{0,5}[- ]?\d{8,14}\b", re.IGNORECASE),
)


@dataclass(frozen=True)
class CorpusPaperResult:
    paper_key: str
    sha256: str
    title: str
    source_paths: tuple[Path, ...]
    paper_path: Path
    fulltext_path: Path
    fulltext_status: str
    page_count: int
    registry_ids: tuple[str, ...]

    @property
    def duplicate_count(self) -> int:
        return len(self.source_paths)


@dataclass(frozen=True)
class CorpusImportResult:
    input_root: Path
    output_root: Path
    manifest_path: Path
    catalog_path: Path
    source_pdf_count: int
    papers: tuple[CorpusPaperResult, ...]

    @property
    def unique_paper_count(self) -> int:
        return len(self.papers)

    @property
    def duplicate_pdf_count(self) -> int:
        return self.source_pdf_count - self.unique_paper_count


class CorpusMatchResponse(FrozenModel):
    trial_id: str | None = None
    match_level: str
    confidence: float = Field(ge=0, le=1)
    supporting_evidence: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()
    rationale: str = Field(min_length=1)

    @field_validator("match_level")
    @classmethod
    def validate_match_level(cls, value: str) -> str:
        allowed = {"明确", "较可能", "可能", "无法匹配"}
        if value not in allowed:
            raise ValueError(f"match_level must be one of: {sorted(allowed)}")
        return value

    @field_validator("supporting_evidence", "conflicts")
    @classmethod
    def normalize_evidence(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(value.strip() for value in values if value.strip())

    @model_validator(mode="after")
    def validate_trial_selection(self) -> CorpusMatchResponse:
        if self.match_level == "无法匹配" and self.trial_id is not None:
            raise ValueError("无法匹配 must not select a trial_id")
        if self.match_level != "无法匹配" and self.trial_id is None:
            raise ValueError("a possible match must select a trial_id")
        return self


class JSONMatchProvider(Protocol):
    identity: str

    def complete_json(
        self, *, prompt: str, response_schema: dict[str, Any]
    ) -> tuple[dict[str, Any], dict[str, int]]: ...


@dataclass(frozen=True)
class TrialCandidate:
    trial_id: str
    registry_id: str
    score: float
    signals: tuple[str, ...]
    row: dict[str, str]


@dataclass(frozen=True)
class CorpusMatchRunResult:
    output_root: Path
    results_json: Path
    results_csv: Path
    paper_count: int
    completed_count: int
    failed_count: int


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_text_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def _write_csv_atomic(
    path: Path, rows: Sequence[dict[str, Any]], fieldnames: Sequence[str]
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)


def _copy_atomic(source: Path, destination: Path, expected_sha256: str) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if _sha256(destination) != expected_sha256:
            raise FileExistsError(
                f"refusing to overwrite different corpus PDF: {destination}"
            )
        return
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    shutil.copyfile(source, temporary)
    temporary.replace(destination)


def _display_title(paths: tuple[Path, ...]) -> str:
    return min(
        (path.stem.strip() for path in paths), key=lambda value: (len(value), value)
    )


def _registry_ids(text: str) -> tuple[str, ...]:
    identifiers: set[str] = set()
    for pattern in _REGISTRY_PATTERNS:
        for match in pattern.findall(text):
            value = re.sub(r"\s+", "", match).replace(":", "")
            value = re.sub(
                r"^(NCT|ISRCTN|DRKS|KCT)-", r"\1", value, flags=re.IGNORECASE
            )
            identifiers.add(value)
    return tuple(sorted(identifiers, key=str.casefold))


_CONCEPT_ALIASES = {
    "amnion": ("羊膜", "amnion", "amniotic"),
    "balloon": ("球囊", "balloon", "foley"),
    "bfgf": ("成纤维细胞生长因子", "bfgf", "fibroblastgrowthfactor"),
    "bone-marrow": ("骨髓", "bonemarrow", "abmnc"),
    "collagen": ("胶原", "collagen"),
    "exosome": ("外泌体", "exosome"),
    "g-csf": ("粒细胞集落刺激因子", "gcsf", "granulocytecolony"),
    "growth-hormone": ("生长激素", "growthhormone"),
    "hyaluronate": ("透明质酸", "玻璃酸", "hyaluron"),
    "menstrual-stem-cell": ("月经血", "mensc", "menstrualblood"),
    "prf": ("富血小板纤维蛋白", "prf", "plateletrichfibrin"),
    "prp": ("富血小板血浆", "prp", "plateletrichplasma"),
    "scaffold": ("支架", "scaffold"),
    "stem-cell": ("干细胞", "stemcell", "stromalcell"),
    "umbilical": ("脐带", "umbilical", "ucmsc"),
}


def _normalize_search_text(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", value)


def _trial_identifier(value: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", value.casefold())


def _trial_candidates(
    paper_title: str,
    paper_text: str,
    trial_rows: Sequence[dict[str, str]],
    *,
    top_k: int,
) -> tuple[tuple[TrialCandidate, ...], tuple[TrialCandidate, ...]]:
    paper_normalized = _normalize_search_text(paper_text)
    retrieval_text = f"{paper_title}\n{paper_text[:18000]}"
    retrieval_normalized = _normalize_search_text(retrieval_text)
    title_normalized = _normalize_search_text(paper_title)
    paper_concepts = {
        concept
        for concept, aliases in _CONCEPT_ALIASES.items()
        if any(
            _normalize_search_text(alias) in retrieval_normalized for alias in aliases
        )
    }
    title_concepts = {
        concept
        for concept, aliases in _CONCEPT_ALIASES.items()
        if any(_normalize_search_text(alias) in title_normalized for alias in aliases)
    }
    paper_numbers = set(re.findall(r"(?<!\d)(\d{2,4})(?:\s*例)?(?!\d)", retrieval_text))
    specific_concepts = {
        "amnion",
        "bfgf",
        "bone-marrow",
        "exosome",
        "g-csf",
        "growth-hormone",
        "hyaluronate",
        "menstrual-stem-cell",
        "prf",
        "prp",
    }
    direct: list[TrialCandidate] = []
    scored: list[TrialCandidate] = []
    for row in trial_rows:
        trial_id = row.get("Trial ID", "").strip()
        registry_id = row.get("Registry ID(s)", "").strip()
        if not trial_id or not registry_id:
            continue
        trial_blob = " ".join(
            row.get(column, "")
            for column in (
                "Title",
                "Primary modality",
                "Intervention",
                "Co-intervention",
                "Comparator",
                "Registered primary outcome(s)",
            )
        )
        trial_normalized = _normalize_search_text(trial_blob)
        concepts = {
            concept
            for concept, aliases in _CONCEPT_ALIASES.items()
            if any(
                _normalize_search_text(alias) in trial_normalized for alias in aliases
            )
        }
        shared = sorted(paper_concepts & concepts)
        signals = [f"shared concept:{concept}" for concept in shared]
        score = float(
            sum(6 if concept in specific_concepts else 2 for concept in shared)
            + sum(4 for concept in title_concepts & concepts)
        )

        planned_size = row.get("Planned sample size, n", "").strip()
        if planned_size.isdigit() and planned_size in paper_numbers:
            score += 2
            signals.append(f"sample size:{planned_size}")

        registry_token = _trial_identifier(registry_id)
        registry_variants = {registry_token}
        registry_variants.update(re.findall(r"\d{8,14}", registry_token))
        if any(
            len(variant) >= 8 and variant in paper_normalized
            for variant in registry_variants
        ):
            candidate = TrialCandidate(
                trial_id=trial_id,
                registry_id=registry_id,
                score=1000 + score,
                signals=(f"explicit registry id:{registry_id}", *signals),
                row=row,
            )
            direct.append(candidate)
            scored.append(candidate)
            continue

        scored.append(
            TrialCandidate(
                trial_id=trial_id,
                registry_id=registry_id,
                score=score,
                signals=tuple(signals),
                row=row,
            )
        )

    order = lambda candidate: (-candidate.score, candidate.trial_id)
    return tuple(sorted(direct, key=order)), tuple(sorted(scored, key=order)[:top_k])


def _paper_excerpt(text: str, *, limit: int = 24000) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return text[:half] + "\n\n[... middle omitted ...]\n\n" + text[-half:]


def _match_prompt(
    *, paper_key: str, title: str, paper_text: str, candidates: Sequence[TrialCandidate]
) -> tuple[str, str]:
    candidate_payload = [
        {
            "trial_id": candidate.trial_id,
            "registry_id": candidate.registry_id,
            "retrieval_score": candidate.score,
            "retrieval_signals": candidate.signals,
            "registration": candidate.row,
        }
        for candidate in candidates
    ]
    excerpt = _paper_excerpt(paper_text)
    source = json.dumps(
        {
            "paper_key": paper_key,
            "title": title,
            "paper_text": excerpt,
            "candidate_trials": candidate_payload,
        },
        ensure_ascii=False,
        indent=2,
    )
    prompt = f"""# Match one publication to a registered trial

Decide whether the supplied paper reports the same underlying study as one of
the candidate trials. Compare intervention and co-intervention, comparator,
population, sample size, study design, institution/investigators, and dates.
Do not infer a match from the disease alone. A conflict in institution, study
design, or calendar can outweigh a similar intervention.

Choose exactly one candidate `trial_id`, or use null with `无法匹配`. Use:
- `明确`: direct registry identifier or uniquely identifying study details.
- `较可能`: strong convergence with only minor or explainable discrepancies.
- `可能`: plausible but material evidence is missing.
- `无法匹配`: no candidate has sufficient evidence or conflicts predominate.

Every supporting evidence item must be a short continuous verbatim excerpt from
the supplied paper text or candidate registration fields. Report material
conflicts explicitly. Return only the requested JSON object.

## Input

{source}
"""
    evidence_source = "\n".join(
        [
            title,
            paper_text,
            json.dumps(candidate_payload, ensure_ascii=False),
            *(
                rendered
                for candidate in candidates
                for key, value in candidate.row.items()
                if value
                for rendered in (
                    value,
                    f"{key}: {value}",
                    f"{candidate.trial_id}: {value}",
                )
            ),
        ]
    )
    return prompt, evidence_source


def _load_trial_rows(path: Path) -> tuple[dict[str, str], ...]:
    try:
        with path.resolve().open(encoding="utf-8-sig", newline="") as stream:
            rows = tuple(dict(row) for row in csv.DictReader(stream))
    except OSError as exc:
        raise ValueError(f"could not read trial CSV: {path}") from exc
    if not rows or "Trial ID" not in rows[0] or "Registry ID(s)" not in rows[0]:
        raise ValueError("trial CSV requires Trial ID and Registry ID(s) columns")
    return rows


def _load_corpus_manifest(corpus_root: Path) -> dict[str, Any]:
    path = corpus_root.resolve() / "manifest.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"could not read corpus manifest: {path}") from exc
    if not isinstance(payload.get("papers"), list):
        raise TypeError("corpus manifest requires a papers array")
    return payload


def _corpus_entry_path(corpus_root: Path, paper: dict[str, Any], field: str) -> Path:
    relative_field = field.replace("_path", "_relative_path")
    value = paper.get(relative_field) or paper.get(field)
    if not value:
        raise ValueError(f"corpus paper is missing {field}")
    path = Path(str(value))
    return path if path.is_absolute() else corpus_root.resolve() / path


def write_corpus_catalog(corpus_root: Path) -> Path:
    """Write a portable CSV index that maps local IDs to corpus-relative files."""

    resolved_root = corpus_root.resolve()
    manifest = _load_corpus_manifest(resolved_root)
    rows = []
    for paper in manifest["papers"]:
        paper_key = str(paper["paper_key"])
        pdf_relative_path = str(
            paper.get("paper_relative_path") or f"papers/{paper_key}/paper.pdf"
        )
        fulltext_relative_path = str(
            paper.get("fulltext_relative_path") or f"papers/{paper_key}/fulltext.json"
        )
        if not (resolved_root / pdf_relative_path).is_file():
            raise ValueError(f"corpus PDF is missing: {pdf_relative_path}")
        if not (resolved_root / fulltext_relative_path).is_file():
            raise ValueError(f"corpus full text is missing: {fulltext_relative_path}")
        rows.append(
            {
                "publication_id": f"local:{paper_key}",
                "local_paper_key": paper_key,
                "title": str(paper.get("title") or ""),
                "pdf_path": pdf_relative_path,
                "fulltext_path": fulltext_relative_path,
                "sha256": str(paper.get("sha256") or ""),
                "page_count": paper.get("page_count") or "",
                "registry_ids": ";".join(paper.get("registry_ids") or []),
                "duplicate_file_count": paper.get("duplicate_count") or 1,
            }
        )
    catalog_path = resolved_root / "local_papers.csv"
    fieldnames = (
        tuple(rows[0])
        if rows
        else (
            "publication_id",
            "local_paper_key",
            "title",
            "pdf_path",
            "fulltext_path",
            "sha256",
            "page_count",
            "registry_ids",
            "duplicate_file_count",
        )
    )
    _write_csv_atomic(catalog_path, rows, fieldnames)
    return catalog_path


def match_user_corpus(
    corpus_root: Path,
    trials_csv: Path,
    output_root: Path,
    *,
    provider: JSONMatchProvider,
    matched_at: datetime,
    top_k: int = 5,
) -> CorpusMatchRunResult:
    if top_k < 1:
        raise ValueError("top_k must be at least 1")
    manifest = _load_corpus_manifest(corpus_root)
    trial_rows = _load_trial_rows(trials_csv)
    resolved_output = output_root.resolve()
    result_directory = resolved_output / "results"
    result_directory.mkdir(parents=True, exist_ok=True)

    records: list[dict[str, Any]] = []
    failed_count = 0
    for paper in manifest["papers"]:
        paper_key = str(paper["paper_key"])
        result_path = result_directory / f"{paper_key}.json"
        if result_path.exists():
            try:
                existing = json.loads(result_path.read_text(encoding="utf-8"))
                if existing.get("model_status") != "failed":
                    records.append(existing)
                    continue
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"invalid existing match result: {result_path}"
                ) from exc

        fulltext = PublicationFullText.model_validate_json(
            _corpus_entry_path(corpus_root, paper, "fulltext_path").read_text(
                encoding="utf-8"
            )
        )
        direct, candidates = _trial_candidates(
            str(paper["title"]), fulltext.text, trial_rows, top_k=top_k
        )
        usage: dict[str, int] = {}
        model_status = "not_required"
        error = None
        if direct:
            selected = direct[0]
            response = CorpusMatchResponse(
                trial_id=selected.trial_id,
                match_level="明确",
                confidence=1,
                supporting_evidence=(f"全文包含注册号 {selected.registry_id}",),
                conflicts=(),
                rationale="论文全文包含与候选试验完全一致的注册号。",
            )
        else:
            prompt, source = _match_prompt(
                paper_key=paper_key,
                title=str(paper["title"]),
                paper_text=fulltext.text,
                candidates=candidates,
            )
            try:
                raw, usage = provider.complete_json(
                    prompt=prompt,
                    response_schema=CorpusMatchResponse.model_json_schema(),
                )
                response_fields = set(CorpusMatchResponse.model_fields)
                response = CorpusMatchResponse.model_validate(
                    {key: value for key, value in raw.items() if key in response_fields}
                )
                candidate_ids = {candidate.trial_id for candidate in candidates}
                if (
                    response.trial_id is not None
                    and response.trial_id not in candidate_ids
                ):
                    raise ValueError(
                        "provider selected a trial outside the candidate set"
                    )
                normalized_source = _normalize_search_text(source)
                for quote in response.supporting_evidence:
                    if _normalize_search_text(quote) not in normalized_source:
                        raise ValueError(
                            f"supporting evidence was not found in input: {quote[:120]!r}"
                        )
                model_status = "completed"
            except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
                failed_count += 1
                model_status = "failed"
                error = str(exc)
                response = CorpusMatchResponse(
                    trial_id=None,
                    match_level="无法匹配",
                    confidence=0,
                    rationale="模型核验失败，需人工复核。",
                )

        record = {
            "paper_key": paper_key,
            "title": paper["title"],
            "source_paths": paper["source_paths"],
            "candidate_trial_ids": [candidate.trial_id for candidate in candidates],
            "candidates": [
                {
                    "trial_id": candidate.trial_id,
                    "registry_id": candidate.registry_id,
                    "score": candidate.score,
                    "signals": list(candidate.signals),
                }
                for candidate in candidates
            ],
            **response.model_dump(mode="json"),
            "model_status": model_status,
            "model_error": error,
            "provider": provider.identity if model_status != "not_required" else None,
            "usage": usage,
            "matched_at": matched_at.isoformat(),
        }
        _write_text_atomic(
            result_path,
            json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        )
        records.append(record)

    records.sort(key=lambda row: str(row["paper_key"]))
    results_json = resolved_output / "paper_trial_matches.json"
    _write_text_atomic(
        results_json,
        json.dumps(records, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    results_csv = resolved_output / "paper_trial_matches.csv"
    rows = [
        {
            "paper_key": row["paper_key"],
            "title": row["title"],
            "trial_id": row["trial_id"] or "",
            "match_level": row["match_level"],
            "confidence": row["confidence"],
            "candidate_trial_ids": ";".join(row["candidate_trial_ids"]),
            "supporting_evidence": " | ".join(row["supporting_evidence"]),
            "conflicts": " | ".join(row["conflicts"]),
            "rationale": row["rationale"],
            "model_status": row["model_status"],
            "model_error": row["model_error"] or "",
        }
        for row in records
    ]
    fieldnames = list(rows[0]) if rows else []
    results_csv.parent.mkdir(parents=True, exist_ok=True)
    temporary_csv = results_csv.with_suffix(".csv.tmp")
    with temporary_csv.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    temporary_csv.replace(results_csv)
    return CorpusMatchRunResult(
        output_root=resolved_output,
        results_json=results_json,
        results_csv=results_csv,
        paper_count=len(records),
        completed_count=len(records) - failed_count,
        failed_count=failed_count,
    )


def import_user_corpus(
    input_root: Path,
    output_root: Path,
    *,
    imported_at: datetime,
) -> CorpusImportResult:
    """Deduplicate PDFs by exact content and create a page-aware corpus.

    Source files are never modified. Every original path is retained in the
    manifest, including paths that point to byte-identical duplicates.
    """

    resolved_input = input_root.resolve()
    resolved_output = output_root.resolve()
    if not resolved_input.is_dir():
        raise ValueError(f"corpus input directory does not exist: {resolved_input}")
    if resolved_output == resolved_input or resolved_input in resolved_output.parents:
        raise ValueError("corpus output must be outside the input directory")

    source_pdfs = tuple(
        sorted(
            (
                path
                for path in resolved_input.rglob("*")
                if path.is_file() and path.suffix.casefold() == ".pdf"
            ),
            key=lambda path: str(path).casefold(),
        )
    )
    if not source_pdfs:
        raise ValueError(f"corpus input contains no PDF files: {resolved_input}")

    grouped: dict[str, list[Path]] = defaultdict(list)
    for path in source_pdfs:
        grouped[_sha256(path)].append(path)

    papers: list[CorpusPaperResult] = []
    for digest, grouped_paths in sorted(grouped.items()):
        sources = tuple(sorted(grouped_paths, key=lambda path: str(path).casefold()))
        paper_key = digest[:16]
        paper_directory = resolved_output / "papers" / paper_key
        paper_path = paper_directory / "paper.pdf"
        fulltext_path = paper_directory / "fulltext.json"

        _copy_atomic(sources[0], paper_path, digest)
        fulltext = extract_pdf(
            f"USER:{digest}",
            paper_path,
            source_file="paper.pdf",
        )
        fulltext_payload = fulltext.model_dump(
            mode="json", exclude_computed_fields=True
        )
        _write_text_atomic(
            fulltext_path,
            json.dumps(fulltext_payload, ensure_ascii=False, indent=2, sort_keys=True)
            + "\n",
        )
        papers.append(
            CorpusPaperResult(
                paper_key=paper_key,
                sha256=digest,
                title=_display_title(sources),
                source_paths=sources,
                paper_path=paper_path,
                fulltext_path=fulltext_path,
                fulltext_status=fulltext.status.value,
                page_count=fulltext.page_count,
                registry_ids=_registry_ids(fulltext.text),
            )
        )

    manifest_path = resolved_output / "manifest.json"
    manifest = {
        "schema_version": "1.0",
        "imported_at": imported_at.isoformat(),
        "input_root": str(resolved_input),
        "output_root": str(resolved_output),
        "source_pdf_count": len(source_pdfs),
        "unique_paper_count": len(papers),
        "duplicate_pdf_count": len(source_pdfs) - len(papers),
        "papers": [
            {
                "paper_key": paper.paper_key,
                "sha256": paper.sha256,
                "title": paper.title,
                "source_paths": [str(path) for path in paper.source_paths],
                "duplicate_count": paper.duplicate_count,
                "paper_path": str(paper.paper_path),
                "paper_relative_path": paper.paper_path.relative_to(
                    resolved_output
                ).as_posix(),
                "fulltext_path": str(paper.fulltext_path),
                "fulltext_relative_path": paper.fulltext_path.relative_to(
                    resolved_output
                ).as_posix(),
                "fulltext_status": paper.fulltext_status,
                "page_count": paper.page_count,
                "registry_ids": list(paper.registry_ids),
            }
            for paper in papers
        ],
    }
    _write_text_atomic(
        manifest_path,
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    catalog_path = write_corpus_catalog(resolved_output)
    return CorpusImportResult(
        input_root=resolved_input,
        output_root=resolved_output,
        manifest_path=manifest_path,
        catalog_path=catalog_path,
        source_pdf_count=len(source_pdfs),
        papers=tuple(papers),
    )
