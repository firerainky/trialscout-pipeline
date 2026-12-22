"""Generate, record, and import manual publication searches."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from shlex import join as shell_join
from uuid import uuid4

from .models import (
    ExpectedPrecision,
    ManualSearchCandidate,
    Publication,
    PublicationIdentifier,
    PublicationIdentifierType,
    PublicationSource,
    PublicationSourceType,
    QueryFamily,
    ResultDetectionStatus,
    SearchConcepts,
    SearchDatabase,
    SearchExecution,
    SearchExecutionStatus,
    SearchPlan,
    SearchSuggestion,
    TrialPublicationReview,
    TrialRegistration,
)
from .review import load_review, save_review

GENERATOR_VERSION = "trial-pipeline-deterministic-search-v1"


@dataclass(frozen=True)
class SearchProgress:
    stage: str
    total_suggestions: int
    completed_suggestions: int
    pending_suggestions: int
    suggested_commands: tuple[str, ...]


@dataclass(frozen=True)
class ManualCandidateResult:
    publication_path: Path
    review_path: Path
    provenance_path: Path
    publication: Publication
    review: TrialPublicationReview


def search_plan_path(workspace: Path) -> Path:
    return workspace.resolve() / "searches" / "plan.json"


def search_plan_markdown_path(workspace: Path) -> Path:
    return workspace.resolve() / "searches" / "plan.md"


def search_executions_path(workspace: Path) -> Path:
    return workspace.resolve() / "searches" / "executions.jsonl"


def _model_json(model: object) -> str:
    payload = model.model_dump(mode="json", exclude_computed_fields=True)  # type: ignore[attr-defined]
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def _append_jsonl(path: Path, model: object) -> None:
    payload = model.model_dump(mode="json", exclude_computed_fields=True)  # type: ignore[attr-defined]
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    _atomic_write(
        path,
        existing + json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n",
    )


def _load_registration(workspace: Path) -> TrialRegistration:
    paths = sorted((workspace.resolve() / "trials").glob("*/registration.json"))
    if not paths:
        raise ValueError("workspace contains no trial registration")
    if len(paths) != 1:
        raise ValueError("manual search requires a single-trial workspace")
    try:
        return TrialRegistration.model_validate_json(
            paths[0].read_text(encoding="utf-8")
        )
    except OSError as exc:
        raise ValueError(f"could not read registration: {paths[0]}") from exc
    except ValueError as exc:
        raise ValueError(f"invalid registration: {paths[0]}") from exc


def _concepts(registration: TrialRegistration) -> SearchConcepts:
    titles = tuple(
        value
        for value in (registration.official_title, registration.brief_title)
        if value
    )
    organizations = tuple(item.name for item in registration.organizations)
    return SearchConcepts(
        trial_ids=tuple(item.id for item in registration.registry_ids),
        titles=titles,
        acronyms=(registration.acronym,) if registration.acronym else (),
        conditions=registration.conditions,
        interventions=tuple(item.name for item in registration.interventions),
        investigators=tuple(item.name for item in registration.investigators),
        organizations=organizations,
    )


def _quote(value: str) -> str:
    return '"' + re.sub(r"\s+", " ", value.replace('"', " ")).strip() + '"'


def _render_query(
    database: SearchDatabase,
    family: QueryFamily,
    terms: tuple[str, ...],
) -> tuple[str, str | None]:
    quoted = tuple(_quote(term) for term in terms)
    if database is SearchDatabase.PUBMED:
        if family is QueryFamily.TRIAL_IDENTIFIER:
            return " OR ".join(f"{term}[All Fields]" for term in quoted), None
        if family is QueryFamily.INVESTIGATOR_INTERVENTION:
            return f"{quoted[0]}[Author] AND {quoted[1]}[Title/Abstract]", None
        return " AND ".join(f"{term}[Title/Abstract]" for term in quoted), None

    if database is SearchDatabase.WEB_OF_SCIENCE:
        if family is QueryFamily.TITLE:
            return f"TI=({quoted[0]})", "Run in Web of Science Advanced Search."
        if family is QueryFamily.INVESTIGATOR_INTERVENTION:
            return (
                f"AU=({quoted[0]}) AND TS=({quoted[1]})",
                "Run in Web of Science Advanced Search.",
            )
        return (
            f"TS=({' AND '.join(quoted)})",
            "Run in Web of Science Advanced Search.",
        )

    if database is SearchDatabase.EMBASE:
        if family is QueryFamily.INVESTIGATOR_INTERVENTION:
            query = f"{quoted[0]}:au AND {quoted[1]}:ti,ab"
        else:
            query = " AND ".join(f"{term}:ti,ab" for term in quoted)
        return query, "Syntax targets Embase.com; adapt field tags when using Ovid."

    query = " AND ".join(quoted)
    if database is SearchDatabase.GOOGLE_SCHOLAR:
        return query, "Paste the short query directly into Google Scholar."
    if database in {SearchDatabase.CNKI, SearchDatabase.WANFANG}:
        return (
            query,
            "Search title/topic first, then retry as an unrestricted full-text query.",
        )
    return query, None


def _recipes(
    concepts: SearchConcepts,
) -> tuple[tuple[QueryFamily, tuple[str, ...], str, ExpectedPrecision], ...]:
    rows: list[tuple[QueryFamily, tuple[str, ...], str, ExpectedPrecision]] = []
    if concepts.trial_ids:
        rows.append(
            (
                QueryFamily.TRIAL_IDENTIFIER,
                concepts.trial_ids[:3],
                "Exact registry identifiers are the highest-precision publication signal.",
                ExpectedPrecision.HIGH,
            )
        )
    for title in concepts.titles[:2]:
        rows.append(
            (
                QueryFamily.TITLE,
                (title,),
                "A registered title can recover publications that omit the registry ID.",
                ExpectedPrecision.HIGH,
            )
        )
    if concepts.acronyms:
        terms = (concepts.acronyms[0],) + concepts.conditions[:1]
        rows.append(
            (
                QueryFamily.ACRONYM,
                terms,
                "Trial acronyms often survive when titles and registry IDs change.",
                ExpectedPrecision.HIGH,
            )
        )
    if concepts.investigators and concepts.interventions:
        rows.append(
            (
                QueryFamily.INVESTIGATOR_INTERVENTION,
                (concepts.investigators[0], concepts.interventions[0]),
                "Combining the investigator and intervention catches renamed trial reports.",
                ExpectedPrecision.MEDIUM,
            )
        )
    if concepts.conditions and concepts.interventions:
        rows.append(
            (
                QueryFamily.CONDITION_INTERVENTION,
                (concepts.conditions[0], concepts.interventions[0]),
                "A condition/intervention query provides broader recall.",
                ExpectedPrecision.LOW,
            )
        )
    if concepts.organizations and concepts.interventions:
        rows.append(
            (
                QueryFamily.ORGANIZATION_INTERVENTION,
                (concepts.organizations[0], concepts.interventions[0]),
                "Sponsor or institution names can identify reports without named investigators.",
                ExpectedPrecision.LOW,
            )
        )
    return tuple(rows)


def generate_search_plan(
    registration: TrialRegistration,
    *,
    generated_at: datetime,
    databases: tuple[SearchDatabase, ...] = tuple(SearchDatabase),
) -> SearchPlan:
    concepts = _concepts(registration)
    suggestions: list[SearchSuggestion] = []
    for database in databases:
        database_slug = database.value.casefold().replace("_", "-")
        for index, (family, terms, rationale, precision) in enumerate(
            _recipes(concepts), start=1
        ):
            query, instructions = _render_query(database, family, terms)
            suggestions.append(
                SearchSuggestion(
                    suggestion_id=(
                        f"{database_slug}-{index:02d}-"
                        f"{family.value.casefold().replace('_', '-')}"
                    ),
                    database=database,
                    query=query,
                    query_family=family,
                    rationale=rationale,
                    expected_precision=precision,
                    concepts_used=terms,
                    instructions=instructions,
                )
            )
    return SearchPlan(
        trial_id=registration.trial_id,
        generated_at=generated_at,
        generator=GENERATOR_VERSION,
        concepts=concepts,
        suggestions=tuple(suggestions),
    )


def _render_markdown(plan: SearchPlan) -> str:
    lines = [
        f"# Manual search plan — {plan.trial_id}",
        "",
        f"Generated: {plan.generated_at.isoformat()}",
        f"Generator: `{plan.generator}`",
        "",
        "Record the exact query actually executed; do not treat a suggestion as evidence that a database was searched.",
        "",
    ]
    for database in SearchDatabase:
        suggestions = [item for item in plan.suggestions if item.database is database]
        if not suggestions:
            continue
        lines.extend((f"## {database.value}", ""))
        for item in suggestions:
            lines.extend(
                (
                    f"### {item.suggestion_id}",
                    "",
                    f"- Family: `{item.query_family.value}`",
                    f"- Expected precision: `{item.expected_precision.value}`",
                    f"- Rationale: {item.rationale}",
                    f"- Instructions: {item.instructions or 'Run as written.'}",
                    "",
                    "```text",
                    item.query,
                    "```",
                    "",
                )
            )
    return "\n".join(lines).rstrip() + "\n"


def prepare_search_plan(
    workspace: Path,
    *,
    generated_at: datetime,
    databases: tuple[SearchDatabase, ...] = tuple(SearchDatabase),
) -> tuple[Path, Path, SearchPlan]:
    path = search_plan_path(workspace)
    markdown_path = search_plan_markdown_path(workspace)
    if path.exists():
        plan = load_search_plan(workspace)
        requested = set(databases)
        available = {item.database for item in plan.suggestions}
        if requested != available:
            raise ValueError(
                "existing search plan covers different databases; preserve it and use a new workspace to regenerate"
            )
        if not markdown_path.exists():
            _atomic_write(markdown_path, _render_markdown(plan))
        return path, markdown_path, plan

    registration = _load_registration(workspace)
    plan = generate_search_plan(
        registration,
        generated_at=generated_at,
        databases=databases,
    )
    _atomic_write(path, _model_json(plan))
    _atomic_write(markdown_path, _render_markdown(plan))
    return path, markdown_path, plan


def load_search_plan(workspace: Path) -> SearchPlan:
    path = search_plan_path(workspace)
    try:
        return SearchPlan.model_validate_json(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"could not read search plan: {path}") from exc
    except ValueError as exc:
        raise ValueError(f"invalid search plan: {path}") from exc


def load_search_executions(workspace: Path) -> tuple[SearchExecution, ...]:
    path = search_executions_path(workspace)
    if not path.exists():
        return ()
    executions: list[SearchExecution] = []
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not line.strip():
            continue
        try:
            executions.append(SearchExecution.model_validate_json(line))
        except ValueError as exc:
            raise ValueError(
                f"invalid search execution at {path}:{line_number}"
            ) from exc
    return tuple(executions)


def record_search_execution(
    workspace: Path,
    suggestion_id: str,
    *,
    status: SearchExecutionStatus,
    searched_at: datetime,
    searched_by: str,
    result_count: int | None = None,
    executed_query: str | None = None,
    database_url: str | None = None,
    notes: str | None = None,
    skip_reason: str | None = None,
) -> SearchExecution:
    plan = load_search_plan(workspace)
    suggestion = next(
        (item for item in plan.suggestions if item.suggestion_id == suggestion_id),
        None,
    )
    if suggestion is None:
        raise ValueError(f"unknown search suggestion: {suggestion_id}")
    execution = SearchExecution(
        execution_id=f"search-{uuid4().hex}",
        suggestion_id=suggestion.suggestion_id,
        database=suggestion.database,
        status=status,
        executed_query=executed_query or suggestion.query,
        searched_at=searched_at,
        searched_by=searched_by,
        result_count=result_count,
        database_url=database_url,
        notes=notes,
        skip_reason=skip_reason,
    )
    _append_jsonl(search_executions_path(workspace), execution)
    return execution


def inspect_search_progress(workspace: Path) -> SearchProgress:
    plan_path = search_plan_path(workspace)
    base = ("uv", "run", "trial-pipeline", "search")
    workspace_args = ("--workspace", str(workspace.resolve()))
    if not plan_path.exists():
        return SearchProgress(
            stage="MANUAL_SEARCH_REQUIRED",
            total_suggestions=0,
            completed_suggestions=0,
            pending_suggestions=0,
            suggested_commands=(shell_join((*base, "prepare", *workspace_args)),),
        )
    plan = load_search_plan(workspace)
    completed = {item.suggestion_id for item in load_search_executions(workspace)}
    pending = len(plan.suggestions) - len(completed)
    return SearchProgress(
        stage="SEARCH_COMPLETE" if pending == 0 else "SEARCH_IN_PROGRESS",
        total_suggestions=len(plan.suggestions),
        completed_suggestions=len(completed),
        pending_suggestions=pending,
        suggested_commands=(shell_join((*base, "show", "--pending", *workspace_args)),)
        if pending
        else (),
    )


def _manual_identifier(
    title: str, publication_year: int, source_url: str | None
) -> str:
    fingerprint = "\n".join(
        (title.casefold().strip(), str(publication_year), source_url or "")
    )
    return hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:20]


def _find_existing_publication(
    workspace: Path,
    identifiers: tuple[PublicationIdentifier, ...],
) -> tuple[Path, Publication] | None:
    canonical_ids = {item.canonical_id.casefold() for item in identifiers}
    matches: list[tuple[Path, Publication]] = []
    paths = sorted((workspace.resolve() / "publications").glob("*/publication.json"))
    for path in paths:
        try:
            publication = Publication.model_validate_json(
                path.read_text(encoding="utf-8")
            )
        except OSError as exc:
            raise ValueError(f"could not read publication: {path}") from exc
        except ValueError as exc:
            raise ValueError(f"invalid publication: {path}") from exc
        existing_ids = {
            item.canonical_id.casefold() for item in publication.identifiers
        }
        if canonical_ids & existing_ids:
            matches.append((path, publication))
    if len(matches) > 1:
        raise ValueError("manual candidate identifiers match multiple publications")
    return matches[0] if matches else None


def add_manual_publication_candidate(
    workspace: Path,
    suggestion_id: str,
    *,
    title: str,
    publication_year: int,
    added_at: datetime,
    added_by: str,
    pmid: str | None = None,
    doi: str | None = None,
    authors: tuple[str, ...] = (),
    journal: str | None = None,
    source_url: str | None = None,
) -> ManualCandidateResult:
    plan = load_search_plan(workspace)
    suggestion = next(
        (item for item in plan.suggestions if item.suggestion_id == suggestion_id),
        None,
    )
    if suggestion is None:
        raise ValueError(f"unknown search suggestion: {suggestion_id}")

    identifiers: list[PublicationIdentifier] = []
    if pmid:
        identifiers.append(
            PublicationIdentifier(
                identifier_type=PublicationIdentifierType.PMID,
                value=pmid,
                is_primary=True,
            )
        )
    if doi:
        identifiers.append(
            PublicationIdentifier(
                identifier_type=PublicationIdentifierType.DOI,
                value=doi,
                is_primary=not identifiers,
            )
        )
    if not identifiers:
        identifiers.append(
            PublicationIdentifier(
                identifier_type=PublicationIdentifierType.MANUAL,
                value=_manual_identifier(title, publication_year, source_url),
                is_primary=True,
            )
        )

    proposed_publication = Publication(
        identifiers=tuple(identifiers),
        title=title,
        authors=authors,
        journal=journal,
        publication_year=publication_year,
        source_url=source_url,
        source=PublicationSource(
            source_type=PublicationSourceType.MANUAL,
            retrieved_at=added_at,
        ),
    )
    existing_publication = _find_existing_publication(
        workspace, proposed_publication.identifiers
    )
    if existing_publication is None:
        publication = proposed_publication
        publication_path = (
            workspace.resolve()
            / "publications"
            / publication.publication_key
            / "publication.json"
        )
        publication_content = _model_json(publication)
    else:
        publication_path, publication = existing_publication
        publication_content = publication_path.read_text(encoding="utf-8")

    method = f"manual search:{suggestion.database.value}:{suggestion.suggestion_id}"
    pending_review = TrialPublicationReview(
        trial_id=plan.trial_id,
        publication_id=publication.publication_id,
        discovery_methods=(method,),
        result_detection_status=ResultDetectionStatus.NOT_EVALUATED,
    )
    review_path = (
        workspace.resolve() / "reviews" / pending_review.review_key / "review.json"
    )
    review = pending_review
    if review_path.exists():
        existing = load_review(review_path)
        if existing.trial_id.casefold() != plan.trial_id.casefold():
            raise ValueError(f"existing review has a different trial_id: {review_path}")
        if existing.publication_id.casefold() != publication.publication_id.casefold():
            raise ValueError(
                f"existing review has a different publication_id: {review_path}"
            )
        review = existing.model_copy(
            update={"discovery_methods": (*existing.discovery_methods, method)}
        )
        review = TrialPublicationReview.model_validate(
            review.model_dump(exclude_computed_fields=True)
        )

    if existing_publication is None:
        _atomic_write(publication_path, publication_content)
    save_review(review_path, review)

    provenance = ManualSearchCandidate(
        suggestion_id=suggestion.suggestion_id,
        database=suggestion.database,
        trial_id=plan.trial_id,
        publication_id=publication.publication_id,
        added_at=added_at,
        added_by=added_by,
        source_url=source_url,
    )
    provenance_path = workspace.resolve() / "searches" / "manual-candidates.jsonl"
    _append_jsonl(provenance_path, provenance)
    return ManualCandidateResult(
        publication_path=publication_path,
        review_path=review_path,
        provenance_path=provenance_path,
        publication=publication,
        review=review,
    )
