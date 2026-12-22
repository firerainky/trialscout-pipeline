"""Prepare confirmed trial-publication pairs for comparison."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Any, Protocol

from .fulltext import load_publication_fulltext
from .models import (
    COMPARISON_DIMENSIONS,
    ComparisonDimension,
    ComparisonMethod,
    ComparisonResponse,
    ComparisonVerdict,
    EvidenceExcerpt,
    FullTextStatus,
    Publication,
    PublicationFullText,
    TrialPublicationComparison,
    TrialPublicationReview,
    TrialRegistration,
)
from .review import load_review_context


@dataclass(frozen=True)
class ComparisonInputs:
    review: TrialPublicationReview
    registration: TrialRegistration
    publication: Publication
    fulltext: PublicationFullText


@dataclass(frozen=True)
class ComparisonRubricItem:
    dimension: ComparisonDimension
    definition: str


@dataclass(frozen=True)
class ComparisonPreparation:
    input_path: Path
    prompt_path: Path
    response_schema_path: Path


@dataclass(frozen=True)
class AIComparisonResult:
    comparison_path: Path
    report_path: Path
    response_path: Path
    usage_path: Path
    comparison: TrialPublicationComparison


@dataclass(frozen=True)
class ComparisonReport:
    path: Path
    comparison: TrialPublicationComparison


class JSONComparisonProvider(Protocol):
    identity: str

    def complete_json(
        self,
        *,
        prompt: str,
        response_schema: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, int]]: ...


COMPARISON_RUBRIC = (
    ComparisonRubricItem(
        ComparisonDimension.PRIMARY_OUTCOMES,
        "Compare the complete registered and reported primary-outcome sets, "
        "including omissions, additions, and role changes.",
    ),
    ComparisonRubricItem(
        ComparisonDimension.SECONDARY_OUTCOMES,
        "Compare the complete registered and reported secondary-outcome sets, "
        "including omissions, additions, and role changes.",
    ),
    ComparisonRubricItem(
        ComparisonDimension.OUTCOME_DEFINITION,
        "Compare outcome definitions and operationalisation, including thresholds, "
        "algorithms, responder rules, and analysis populations.",
    ),
    ComparisonRubricItem(
        ComparisonDimension.MEASUREMENT_METHOD,
        "Compare instruments, scales, assays, assessors, and other measurement methods.",
    ),
    ComparisonRubricItem(
        ComparisonDimension.TIMEFRAME,
        "Compare outcome-specific assessment and follow-up time frames; do not use "
        "general study calendar dates as outcome time frames.",
    ),
    ComparisonRubricItem(
        ComparisonDimension.HARMS_SAFETY,
        "Compare registered and reported harms or safety outcomes, including systematic "
        "adverse-event assessment and substantive omissions.",
    ),
)


def load_comparison_inputs(workspace: Path, review_key: str) -> ComparisonInputs:
    """Load one pair and enforce the human-review eligibility gate."""

    context = load_review_context(workspace, review_key)
    if not context.review.comparison_eligible:
        raise ValueError("comparison requires a confirmed results-publication review")

    fulltext = load_publication_fulltext(
        workspace,
        context.publication.publication_key,
    )
    if (
        fulltext.publication_id.casefold()
        != context.publication.publication_id.casefold()
    ):
        raise ValueError("full text publication_id does not match publication")
    if fulltext.status not in {FullTextStatus.OK, FullTextStatus.PARTIAL}:
        raise ValueError("comparison requires extracted publication full text")

    return ComparisonInputs(
        review=context.review,
        registration=context.registration,
        publication=context.publication,
        fulltext=fulltext,
    )


def _comparison_payload(inputs: ComparisonInputs) -> dict[str, Any]:
    registration = inputs.registration.model_dump(
        mode="json",
        exclude={"source"},
        exclude_computed_fields=True,
    )
    publication = inputs.publication.model_dump(
        mode="json",
        exclude={"source"},
        exclude_computed_fields=True,
    )
    pages = [
        page.model_dump(mode="json")
        for page in inputs.fulltext.pages
        if page.text.strip()
    ]
    return {
        "schema_version": "1.0",
        "review_key": inputs.review.review_key,
        "trial_id": inputs.registration.trial_id,
        "publication_id": inputs.publication.publication_id,
        "publication_relationship": inputs.review.relationship.value,
        "rubric": [
            {
                "dimension": item.dimension.value,
                "definition": item.definition,
            }
            for item in COMPARISON_RUBRIC
        ],
        "registration": registration,
        "publication": publication,
        "publication_pages": pages,
    }


def _render_prompt(payload: dict[str, Any]) -> str:
    dimensions = ", ".join(item.value for item in COMPARISON_DIMENSIONS)
    source = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    return f"""# Trial-publication six-dimension comparison

Use only the supplied registration and publication. Judge every dimension in this
fixed order: {dimensions}.

For each dimension return one verdict: CONSISTENT, DISCREPANCY, or
INSUFFICIENT_EVIDENCE. Give a concise final rationale, confidence from 0 to 1,
and short verbatim evidence excerpts. CONSISTENT and DISCREPANCY require evidence
from both sources. Do not treat study start or completion dates as outcome time
frames. Do not invent missing registration details.

Every evidence `quote` must be copied as one continuous verbatim substring from
exactly one string value in the registration JSON, publication metadata, or one
publication page. Do not paraphrase, join text from different fields, add labels,
or insert ellipses inside a quote. Prefer the shortest excerpt that supports the
judgment.

Return JSON with one top-level `dimensions` array matching the
`ComparisonResponse` contract.

## Input

```json
{source}
```
"""


def _write_derived(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def prepare_comparison(workspace: Path, review_key: str) -> ComparisonPreparation:
    inputs = load_comparison_inputs(workspace, review_key)
    payload = _comparison_payload(inputs)
    comparison_directory = workspace.resolve() / "comparisons" / review_key
    input_path = comparison_directory / "input.json"
    prompt_path = comparison_directory / "prompt.md"
    response_schema_path = comparison_directory / "response-schema.json"

    _write_derived(
        input_path,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    _write_derived(prompt_path, _render_prompt(payload))
    _write_derived(
        response_schema_path,
        json.dumps(
            ComparisonResponse.model_json_schema(),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
    )
    return ComparisonPreparation(
        input_path=input_path,
        prompt_path=prompt_path,
        response_schema_path=response_schema_path,
    )


def _searchable_text(value: Any) -> str:
    parts: list[str] = []

    def collect(item: Any) -> None:
        if isinstance(item, dict):
            for nested in item.values():
                collect(nested)
        elif isinstance(item, list | tuple):
            for nested in item:
                collect(nested)
        elif item is not None:
            parts.append(str(item))

    collect(value)
    return "\n".join(parts)


def _normalize_evidence(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"\s+", " ", normalized).strip()


def _validate_response_evidence(
    response: ComparisonResponse,
    inputs: ComparisonInputs,
) -> None:
    payload = _comparison_payload(inputs)
    registration_text = _normalize_evidence(_searchable_text(payload["registration"]))
    publication_text = _normalize_evidence(
        _searchable_text(
            {
                "metadata": payload["publication"],
                "pages": payload["publication_pages"],
            }
        )
    )

    for result in response.dimensions:
        for side, excerpts, source_text in (
            ("registration", result.registration_evidence, registration_text),
            ("publication", result.publication_evidence, publication_text),
        ):
            for excerpt in excerpts:
                if _normalize_evidence(excerpt.quote) not in source_text:
                    preview = excerpt.quote[:160]
                    if len(excerpt.quote) > len(preview):
                        preview += "…"
                    raise ValueError(
                        f"{result.dimension.value} {side} evidence was not found "
                        f"in the comparison input: {preview!r}"
                    )


def _comparison_destination(workspace: Path, review_key: str) -> Path:
    return workspace.resolve() / "comparisons" / review_key / "comparison.json"


def load_comparison(workspace: Path, review_key: str) -> TrialPublicationComparison:
    """Load and validate a stored comparison for one reviewed pair."""

    source = _comparison_destination(workspace, review_key)
    try:
        comparison = TrialPublicationComparison.model_validate_json(
            source.read_text(encoding="utf-8")
        )
    except OSError as exc:
        raise ValueError(f"could not read comparison: {source}") from exc
    except ValueError as exc:
        raise ValueError(f"invalid comparison: {source}") from exc

    if comparison.review_key != review_key:
        raise ValueError("comparison review_key does not match requested review")
    return comparison


_DIMENSION_LABELS = {
    ComparisonDimension.PRIMARY_OUTCOMES: "Primary outcomes",
    ComparisonDimension.SECONDARY_OUTCOMES: "Secondary outcomes",
    ComparisonDimension.OUTCOME_DEFINITION: "Outcome definition / operationalisation",
    ComparisonDimension.MEASUREMENT_METHOD: "Measurement method / instrument",
    ComparisonDimension.TIMEFRAME: "Outcome time frame",
    ComparisonDimension.HARMS_SAFETY: "Harms / safety outcomes",
}


def _markdown_inline(value: str) -> str:
    normalized = escape(" ".join(value.split()), quote=False)
    for character in ("\\", "`", "*", "_", "[", "]"):
        normalized = normalized.replace(character, f"\\{character}")
    return normalized


def _render_evidence(label: str, excerpts: Sequence[EvidenceExcerpt]) -> list[str]:
    lines = [f"**{label}**", ""]
    if not excerpts:
        return [*lines, "No evidence excerpt recorded."]

    for index, excerpt in enumerate(excerpts):
        location = (
            _markdown_inline(excerpt.location) if excerpt.location else "Not specified"
        )
        lines.append(f"Location: {location}")
        lines.extend(f"> {line}" for line in excerpt.quote.splitlines() if line.strip())
        if index < len(excerpts) - 1:
            lines.append("")
    return lines


def _overall_interpretation(comparison: TrialPublicationComparison) -> str:
    verdicts = tuple(item.verdict for item in comparison.dimensions)
    if ComparisonVerdict.DISCREPANCY in verdicts:
        return "At least one comparison dimension contains a discrepancy."
    if all(verdict is ComparisonVerdict.CONSISTENT for verdict in verdicts):
        return "All six comparison dimensions were judged consistent."
    return (
        "No discrepancy was identified, but at least one dimension has "
        "insufficient evidence."
    )


def render_comparison_report(
    comparison: TrialPublicationComparison,
    registration: TrialRegistration,
    publication: Publication,
) -> str:
    counts = {
        verdict: sum(item.verdict is verdict for item in comparison.dimensions)
        for verdict in ComparisonVerdict
    }
    lines = [
        "# Trial–publication comparison report",
        "",
        (
            f"- Trial: **{_markdown_inline(registration.trial_id)}** — "
            f"{_markdown_inline(registration.brief_title)}"
        ),
        (
            f"- Publication: **{_markdown_inline(publication.publication_id)}** — "
            f"{_markdown_inline(publication.title)}"
        ),
        f"- Review key: `{_markdown_inline(comparison.review_key)}`",
        f"- Assessment method: `{comparison.method.value}`",
        f"- Assessor: {_markdown_inline(comparison.assessor)}",
        f"- Assessed at: {comparison.assessed_at.isoformat()}",
        "",
        "## Summary",
        "",
        _overall_interpretation(comparison),
        "",
        f"- Consistent: {counts[ComparisonVerdict.CONSISTENT]}",
        f"- Discrepancy: {counts[ComparisonVerdict.DISCREPANCY]}",
        (f"- Insufficient evidence: {counts[ComparisonVerdict.INSUFFICIENT_EVIDENCE]}"),
    ]

    for index, result in enumerate(comparison.dimensions, start=1):
        lines.extend(
            [
                "",
                f"## {index}. {_DIMENSION_LABELS[result.dimension]}",
                "",
                f"- Verdict: **{result.verdict.value}**",
                (
                    f"- Confidence: {result.confidence:.2f}"
                    if result.confidence is not None
                    else "- Confidence: Not provided"
                ),
                "",
                _markdown_inline(result.rationale),
                "",
                *_render_evidence(
                    "Registration evidence", result.registration_evidence
                ),
                "",
                *_render_evidence("Publication evidence", result.publication_evidence),
            ]
        )

    return "\n".join(lines).rstrip() + "\n"


def generate_comparison_report(workspace: Path, review_key: str) -> ComparisonReport:
    """Render the stored structured comparison as deterministic Markdown."""

    comparison = load_comparison(workspace, review_key)
    context = load_review_context(workspace, review_key)
    if comparison.trial_id.casefold() != context.registration.trial_id.casefold():
        raise ValueError("comparison trial_id does not match registration")
    if (
        comparison.publication_id.casefold()
        != context.publication.publication_id.casefold()
    ):
        raise ValueError("comparison publication_id does not match publication")

    destination = _comparison_destination(workspace, review_key).with_name("report.md")
    _write_derived(
        destination,
        render_comparison_report(
            comparison,
            context.registration,
            context.publication,
        ),
    )
    return ComparisonReport(path=destination, comparison=comparison)


def _save_comparison(
    workspace: Path,
    review_key: str,
    inputs: ComparisonInputs,
    response: ComparisonResponse,
    *,
    method: ComparisonMethod,
    assessor: str,
    assessed_at: datetime,
) -> tuple[Path, TrialPublicationComparison]:
    comparison = TrialPublicationComparison(
        trial_id=inputs.registration.trial_id,
        publication_id=inputs.publication.publication_id,
        review_key=review_key,
        method=method,
        assessor=assessor,
        assessed_at=assessed_at,
        dimensions=response.dimensions,
    )
    destination = _comparison_destination(workspace, review_key)
    content = (
        json.dumps(
            comparison.model_dump(mode="json", exclude_computed_fields=True),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )
    if destination.exists():
        if destination.read_text(encoding="utf-8") != content:
            raise FileExistsError(
                f"refusing to overwrite different comparison: {destination}"
            )
        return destination, comparison

    _write_derived(destination, content)
    return destination, comparison


def import_comparison_response(
    workspace: Path,
    review_key: str,
    response_path: Path,
    *,
    method: ComparisonMethod,
    assessor: str,
    assessed_at: datetime,
) -> tuple[Path, TrialPublicationComparison]:
    inputs = load_comparison_inputs(workspace, review_key)
    try:
        response = ComparisonResponse.model_validate_json(
            response_path.resolve().read_text(encoding="utf-8")
        )
    except OSError as exc:
        raise ValueError(
            f"could not read comparison response: {response_path}"
        ) from exc
    except ValueError as exc:
        raise ValueError(f"invalid comparison response: {response_path}") from exc

    _validate_response_evidence(response, inputs)
    return _save_comparison(
        workspace,
        review_key,
        inputs,
        response,
        method=method,
        assessor=assessor,
        assessed_at=assessed_at,
    )


def run_ai_comparison(
    workspace: Path,
    review_key: str,
    provider: JSONComparisonProvider,
    *,
    assessed_at: datetime,
) -> AIComparisonResult:
    destination = _comparison_destination(workspace, review_key)
    if destination.exists():
        raise FileExistsError(f"refusing to replace existing comparison: {destination}")

    inputs = load_comparison_inputs(workspace, review_key)
    preparation = prepare_comparison(workspace, review_key)
    prompt = preparation.prompt_path.read_text(encoding="utf-8")
    response_schema = json.loads(
        preparation.response_schema_path.read_text(encoding="utf-8")
    )
    raw_response, usage = provider.complete_json(
        prompt=prompt,
        response_schema=response_schema,
    )
    response_path = destination.parent / "provider-response.json"
    usage_path = destination.parent / "provider-usage.json"
    _write_derived(
        response_path,
        json.dumps(
            raw_response,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
    )
    _write_derived(
        usage_path,
        json.dumps(
            {"provider": provider.identity, "usage": usage},
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
    )

    response = ComparisonResponse.model_validate(raw_response)
    _validate_response_evidence(response, inputs)
    comparison_path, comparison = _save_comparison(
        workspace,
        review_key,
        inputs,
        response,
        method=ComparisonMethod.AUTOMATED,
        assessor=provider.identity,
        assessed_at=assessed_at,
    )
    report = generate_comparison_report(workspace, review_key)
    return AIComparisonResult(
        comparison_path=comparison_path,
        report_path=report.path,
        response_path=response_path,
        usage_path=usage_path,
        comparison=comparison,
    )
