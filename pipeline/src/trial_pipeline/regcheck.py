"""Prepare, submit, and collect hosted RegCheck comparisons."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from .comparison import load_comparison_inputs, render_comparison_report
from .models import (
    COMPARISON_DIMENSIONS,
    ComparisonDimension,
    ComparisonMethod,
    ComparisonResponse,
    ComparisonVerdict,
    DimensionComparison,
    EvidenceExcerpt,
    OutcomeRole,
    TrialPublicationComparison,
    TrialRegistration,
)
from .providers.regcheck import RegCheckConfig, load_dimensions_csv

REGCHECK_DIMENSIONS = {
    "Primary outcomes": ComparisonDimension.PRIMARY_OUTCOMES,
    "Secondary outcomes": ComparisonDimension.SECONDARY_OUTCOMES,
    "Outcome definition / operationalisation": ComparisonDimension.OUTCOME_DEFINITION,
    "Outcome measurement instrument / method": ComparisonDimension.MEASUREMENT_METHOD,
    "Outcome time frame": ComparisonDimension.TIMEFRAME,
    "Harms / safety outcomes": ComparisonDimension.HARMS_SAFETY,
}
REGCHECK_VERDICTS = {
    "yes": ComparisonVerdict.DISCREPANCY,
    "no": ComparisonVerdict.CONSISTENT,
    "missing": ComparisonVerdict.INSUFFICIENT_EVIDENCE,
}
_QUOTE_BLOCK = re.compile(
    r"^\[(?P<location>(?:PREREG|PAPER)_[^\]]+)\]\s*(?P<quote>.*?)"
    r"(?=\n\n\[(?:PREREG|PAPER)_|\Z)",
    re.MULTILINE | re.DOTALL,
)


class RegCheckService(Protocol):
    config: RegCheckConfig

    def submit_comparison(
        self,
        *,
        preregistration: Path,
        paper: Path,
        dimensions: list[dict[str, str]],
        preregistration_filename: str | None = None,
        paper_filename: str | None = None,
    ) -> dict[str, Any]: ...

    def validate_submission(self, *, preregistration: Path, paper: Path) -> None: ...

    def get_status(self, task_id: str) -> dict[str, Any]: ...

    def get_report(self, task_id: str) -> dict[str, Any]: ...


@dataclass(frozen=True)
class RegCheckPreparation:
    directory: Path
    registration_path: Path
    paper_path: Path
    dimensions_path: Path
    manifest_path: Path


@dataclass(frozen=True)
class RegCheckSubmission:
    task_id: str
    submission_path: Path
    reused: bool


@dataclass(frozen=True)
class RegCheckCollection:
    task_id: str
    state: str
    status_path: Path
    provider_report_path: Path | None = None
    comparison_path: Path | None = None
    report_path: Path | None = None
    cost_total_usd: float | None = None


class ReconciliationState(StrEnum):
    SUBMITTED = "SUBMITTED"
    RECOVERED = "RECOVERED"
    SAFE_TO_RETRY = "SAFE_TO_RETRY"
    PREFLIGHT_FAILED = "PREFLIGHT_FAILED"
    NEEDS_MANUAL_MATCH = "NEEDS_MANUAL_MATCH"


@dataclass(frozen=True)
class RegCheckReconciliationItem:
    workspace: Path
    review_key: str
    state: ReconciliationState
    reason: str
    task_id: str | None = None
    reconciliation_path: Path | None = None


@dataclass(frozen=True)
class RegCheckReconciliation:
    snapshot_path: Path
    snapshot_sha256: str
    snapshot_at: datetime
    remote_count: int
    items: tuple[RegCheckReconciliationItem, ...]


def _write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def _write_json(path: Path, value: object) -> None:
    _write_text(
        path,
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"could not read RegCheck artifact: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid RegCheck JSON artifact: {path}") from exc


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _regcheck_directory(workspace: Path, review_key: str) -> Path:
    return workspace.resolve() / "comparisons" / review_key / "regcheck"


def _render_values(label: str, values: Iterable[str]) -> list[str]:
    cleaned = tuple(value.strip() for value in values if value.strip())
    if not cleaned:
        return [f"{label}: Not reported"]
    return [f"{label}:", *(f"- {value}" for value in cleaned)]


def render_regcheck_registration(registration: TrialRegistration) -> str:
    """Render only normalized registration facts, without publication information."""

    lines = [
        "# Trial registration",
        "",
        f"Trial ID: {registration.trial_id}",
        f"Registry: {registration.registry}",
        f"Brief title: {registration.brief_title}",
        f"Official title: {registration.official_title or 'Not reported'}",
        f"Registration date: {registration.dates.registration or 'Not reported'}",
        f"Study type: {registration.design.study_type or 'Not reported'}",
        f"Phases: {'; '.join(registration.design.phases) or 'Not reported'}",
        f"Allocation: {registration.design.allocation or 'Not reported'}",
        f"Intervention model: {registration.design.intervention_model or 'Not reported'}",
        f"Masking: {registration.design.masking or 'Not reported'}",
        f"Primary purpose: {registration.design.primary_purpose or 'Not reported'}",
        f"Recruitment status: {registration.status or 'Not reported'}",
        (
            "Enrollment: "
            + (
                f"{registration.enrollment.count} "
                f"({registration.enrollment.enrollment_type.value})"
                if registration.enrollment
                else "Not reported"
            )
        ),
        "",
        *_render_values("Conditions", registration.conditions),
        "",
        "## Study summary",
        registration.summary.brief or "Not reported",
        "",
        registration.summary.detailed or "Not reported",
        "",
        "## Population",
        f"Sex: {registration.population.sex or 'Not reported'}",
        f"Minimum age: {registration.population.minimum_age or 'Not reported'}",
        f"Maximum age: {registration.population.maximum_age or 'Not reported'}",
        "Eligibility criteria:",
        registration.population.eligibility_criteria or "Not reported",
        "",
        "## Interventions",
    ]
    if registration.interventions:
        for item in registration.interventions:
            lines.extend(
                [
                    f"- Name: {item.name}",
                    f"  Type: {item.intervention_type or 'Not reported'}",
                    f"  Description: {item.description or 'Not reported'}",
                ]
            )
    else:
        lines.append("Not reported")

    lines.extend(["", "## Study arms"])
    if registration.arms:
        for arm in registration.arms:
            lines.extend(
                [
                    f"- Label: {arm.label}",
                    f"  Role: {arm.role.value}",
                    f"  Description: {arm.description or 'Not reported'}",
                ]
            )
    else:
        lines.append("Not reported")

    for role, heading in (
        (OutcomeRole.PRIMARY, "Primary outcomes"),
        (OutcomeRole.SECONDARY, "Secondary outcomes"),
        (OutcomeRole.SAFETY, "Safety outcomes"),
        (OutcomeRole.OTHER, "Other outcomes"),
    ):
        outcomes = tuple(item for item in registration.outcomes if item.role is role)
        lines.extend(["", f"## {heading}"])
        if not outcomes:
            lines.append("Not reported")
            continue
        for index, outcome in enumerate(outcomes, start=1):
            lines.extend(
                [
                    f"{index}. Measure: {outcome.measure}",
                    f"   Description: {outcome.description or 'Not reported'}",
                    f"   Time frame: {outcome.timeframe or 'Not reported'}",
                    (
                        "   Measurement method: "
                        f"{outcome.measurement_method or 'Not reported'}"
                    ),
                    f"   Instrument: {outcome.instrument or 'Not reported'}",
                ]
            )

    lines.extend(
        [
            "",
            "## Provenance note",
            (
                "This document is a deterministic rendering of the normalized registry "
                "record used by trial-pipeline. Missing values are shown as Not "
                "reported; no missing registration details were inferred."
            ),
            f"Source type: {registration.source.source_type.value}",
            f"Source retrieved at: {registration.source.retrieved_at.isoformat()}",
        ]
    )
    return "\n".join(lines).rstrip() + "\n"


def _validate_dimensions(dimensions: list[dict[str, str]]) -> None:
    names = [item["dimension"] for item in dimensions]
    if Counter(names) != Counter(REGCHECK_DIMENSIONS.keys()):
        expected = ", ".join(REGCHECK_DIMENSIONS)
        raise ValueError(
            f"RegCheck rubric must contain these six dimensions: {expected}"
        )


def prepare_regcheck_comparison(
    workspace: Path,
    review_key: str,
    rubric_path: Path,
) -> RegCheckPreparation:
    inputs = load_comparison_inputs(workspace, review_key)
    dimensions = load_dimensions_csv(rubric_path)
    _validate_dimensions(dimensions)
    directory = _regcheck_directory(workspace, review_key)
    registration_path = directory / "registration.txt"
    dimensions_path = directory / "dimensions.csv"
    manifest_path = directory / "input-manifest.json"
    paper_path = (
        workspace.resolve()
        / "publications"
        / inputs.publication.publication_key
        / "fulltext.pdf"
    )
    if not paper_path.is_file():
        raise ValueError(f"publication PDF does not exist: {paper_path}")

    registration_text = render_regcheck_registration(inputs.registration)
    dimensions_text = rubric_path.resolve().read_text(encoding="utf-8-sig")
    prospective_hashes = {
        "registration_sha256": _sha256_text(registration_text),
        "paper_sha256": _sha256_file(paper_path),
        "rubric_sha256": _sha256_text(dimensions_text),
    }
    submission_exists = (directory / "submission.json").exists()
    submission_started = (
        submission_exists or (directory / "submission-intent.json").exists()
    )
    resolved_preflight_failure = False
    previous_hashes: dict[str, str] | None = None
    if submission_started and manifest_path.exists():
        existing = _read_json(manifest_path)
        changed = [
            key
            for key, value in prospective_hashes.items()
            if existing.get(key) != value
        ]
        if changed:
            reconciliation_path = directory / "reconciliation.json"
            reconciliation = (
                _read_json(reconciliation_path)
                if reconciliation_path.exists()
                else None
            )
            resolved_preflight_failure = (
                not submission_exists
                and isinstance(reconciliation, dict)
                and reconciliation.get("state") == ReconciliationState.PREFLIGHT_FAILED
            )
            if not resolved_preflight_failure:
                raise ValueError(
                    "refusing to replace prepared RegCheck inputs after submission: "
                    + ", ".join(changed)
                )
            previous_hashes = {
                key: str(existing[key]) for key in prospective_hashes if key in existing
            }

    _write_text(registration_path, registration_text)
    _write_text(dimensions_path, dimensions_text)
    manifest = {
        "schema_version": "regcheck-input-v1",
        "review_key": review_key,
        "trial_id": inputs.registration.trial_id,
        "publication_id": inputs.publication.publication_id,
        "registration": str(registration_path),
        "registration_sha256": prospective_hashes["registration_sha256"],
        "paper": str(paper_path),
        "paper_sha256": prospective_hashes["paper_sha256"],
        "rubric": str(dimensions_path),
        "rubric_sha256": prospective_hashes["rubric_sha256"],
        "dimensions": dimensions,
        "source_registration": inputs.registration.source.model_dump(mode="json"),
    }
    _write_json(manifest_path, manifest)
    if resolved_preflight_failure:
        _write_json(
            directory / "preflight-resolution.json",
            {
                "schema_version": "regcheck-preflight-resolution-v1",
                "review_key": review_key,
                "resolved_at": datetime.now().astimezone().isoformat(),
                "previous_manifest_hashes": previous_hashes,
                "replacement_manifest_hashes": _manifest_hashes(manifest),
                "reconciliation_sha256": _sha256_file(
                    directory / "reconciliation.json"
                ),
            },
        )
    return RegCheckPreparation(
        directory=directory,
        registration_path=registration_path,
        paper_path=paper_path,
        dimensions_path=dimensions_path,
        manifest_path=manifest_path,
    )


def _validated_manifest(directory: Path) -> dict[str, Any]:
    manifest = _read_json(directory / "input-manifest.json")
    if not isinstance(manifest, dict):
        raise TypeError("RegCheck input manifest must be an object")
    for path_key, hash_key in (
        ("registration", "registration_sha256"),
        ("paper", "paper_sha256"),
        ("rubric", "rubric_sha256"),
    ):
        path = Path(str(manifest.get(path_key, "")))
        if not path.is_file() or _sha256_file(path) != manifest.get(hash_key):
            raise ValueError(f"prepared RegCheck {path_key} changed; run prepare again")
    dimensions = manifest.get("dimensions")
    if not isinstance(dimensions, list):
        raise TypeError("RegCheck input manifest has invalid dimensions")
    _validate_dimensions(dimensions)
    return manifest


def _configuration_payload(config: RegCheckConfig) -> dict[str, Any]:
    return config.model_dump(mode="json")


def _submission_fingerprint(
    manifest: dict[str, Any], config: RegCheckConfig
) -> tuple[str, dict[str, Any]]:
    config_payload = _configuration_payload(config)
    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "registration": manifest["registration_sha256"],
                "paper": manifest["paper_sha256"],
                "rubric": manifest["rubric_sha256"],
                "configuration": config_payload,
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    return fingerprint, config_payload


def _semantic_configuration(config_payload: dict[str, Any]) -> dict[str, Any]:
    operational = {
        "api_key_env",
        "timeout_seconds",
        "max_upload_mib",
        "upload_transport",
    }
    return {
        key: value for key, value in config_payload.items() if key not in operational
    }


def _manifest_hashes(manifest: dict[str, Any]) -> dict[str, str]:
    return {
        key: str(manifest[key])
        for key in (
            "registration_sha256",
            "paper_sha256",
            "rubric_sha256",
        )
    }


def _load_attempts(directory: Path) -> list[dict[str, Any]]:
    path = directory / "submission-attempts.json"
    if not path.exists():
        return []
    attempts = _read_json(path)
    if not isinstance(attempts, list) or any(
        not isinstance(attempt, dict) for attempt in attempts
    ):
        raise TypeError("RegCheck submission attempts must be an array of objects")
    return attempts


def _write_attempts(directory: Path, attempts: list[dict[str, Any]]) -> None:
    _write_json(directory / "submission-attempts.json", attempts)


def _unresolved_attempt(
    directory: Path,
) -> tuple[int, dict[str, Any]] | None:
    attempts = _load_attempts(directory)
    if attempts:
        latest = attempts[-1]
        if latest.get("state") in {"INTENT", "SUBMISSION_UNCERTAIN"}:
            return int(latest["attempt_number"]), latest
    legacy_path = directory / "submission-uncertain.json"
    if legacy_path.exists():
        reconciliation_path = directory / "reconciliation.json"
        manifest_path = directory / "input-manifest.json"
        if reconciliation_path.exists() and manifest_path.exists():
            reconciliation = _read_json(reconciliation_path)
            manifest = _read_json(manifest_path)
            if (
                isinstance(reconciliation, dict)
                and isinstance(manifest, dict)
                and reconciliation.get("state") == ReconciliationState.PREFLIGHT_FAILED
                and reconciliation.get("manifest_hashes") != _manifest_hashes(manifest)
            ):
                return None
        legacy = _read_json(legacy_path)
        if not isinstance(legacy, dict):
            raise TypeError("RegCheck uncertain submission must be an object")
        return 1, legacy
    return None


def submit_regcheck_comparison(
    workspace: Path,
    review_key: str,
    client: RegCheckService,
    *,
    allow_reconciled_retry: bool = False,
) -> RegCheckSubmission:
    directory = _regcheck_directory(workspace, review_key)
    manifest = _validated_manifest(directory)
    submission_path = directory / "submission.json"
    fingerprint, config_payload = _submission_fingerprint(manifest, client.config)

    if submission_path.exists():
        existing = _read_json(submission_path)
        if existing.get("input_fingerprint") != fingerprint:
            raise ValueError(
                "existing RegCheck submission uses different inputs or configuration"
            )
        return RegCheckSubmission(
            task_id=str(existing["task_id"]),
            submission_path=submission_path,
            reused=True,
        )
    preregistration = Path(manifest["registration"])
    paper = Path(manifest["paper"])
    client.validate_submission(preregistration=preregistration, paper=paper)

    unresolved = _unresolved_attempt(directory)
    reconciliation: dict[str, Any] | None = None
    is_retry = unresolved is not None
    if unresolved is not None:
        attempt_number, _ = unresolved
        reconciliation_path = directory / "reconciliation.json"
        if not allow_reconciled_retry or not reconciliation_path.exists():
            raise ValueError(
                "previous RegCheck submission outcome is uncertain; run reconcile "
                "before an explicit reconciled retry"
            )
        reconciliation = _read_json(reconciliation_path)
        if (
            not isinstance(reconciliation, dict)
            or reconciliation.get("state") != ReconciliationState.SAFE_TO_RETRY
            or reconciliation.get("input_fingerprint")
            != unresolved[1].get("input_fingerprint")
            or reconciliation.get("attempt_number") != attempt_number
            or reconciliation.get("manifest_hashes") != _manifest_hashes(manifest)
            or reconciliation.get("semantic_configuration")
            != _semantic_configuration(config_payload)
        ):
            raise ValueError(
                "RegCheck reconciliation does not authorize retrying this attempt"
            )

    intent = {
        "schema_version": "regcheck-submission-intent-v1",
        "review_key": review_key,
        "recorded_at": datetime.now().astimezone().isoformat(),
        "input_fingerprint": fingerprint,
        "configuration": config_payload,
    }
    attempts = _load_attempts(directory)
    if is_retry:
        next_attempt_number = (
            max((int(item["attempt_number"]) for item in attempts), default=1) + 1
        )
        attempt_record = intent | {
            "attempt_number": next_attempt_number,
            "state": "INTENT",
            "authorized_by_reconciliation_sha256": _sha256_file(
                directory / "reconciliation.json"
            ),
        }
        attempts.append(attempt_record)
        _write_attempts(directory, attempts)
    else:
        _write_json(
            directory / "submission-intent.json",
            intent,
        )
    try:
        response = client.submit_comparison(
            preregistration=preregistration,
            paper=paper,
            dimensions=manifest["dimensions"],
            preregistration_filename=f"{review_key}.txt",
            paper_filename=f"{review_key}.pdf",
        )
    except Exception as exc:
        uncertain = {
            "schema_version": "regcheck-submission-uncertain-v1",
            "review_key": review_key,
            "recorded_at": datetime.now().astimezone().isoformat(),
            "input_fingerprint": fingerprint,
            "error_type": type(exc).__name__,
            "message": (
                "Submission did not return a confirmed task ID. Inspect the "
                "RegCheck account before taking any retry action."
            ),
        }
        if is_retry:
            attempts[-1] = (
                attempts[-1]
                | uncertain
                | {
                    "attempt_number": attempts[-1]["attempt_number"],
                    "state": "SUBMISSION_UNCERTAIN",
                }
            )
            _write_attempts(directory, attempts)
        else:
            _write_json(directory / "submission-uncertain.json", uncertain)
        raise

    if is_retry:
        attempts[-1] = attempts[-1] | {
            "state": "SUBMITTED",
            "completed_at": datetime.now().astimezone().isoformat(),
            "task_id": response["task_id"],
        }
        _write_attempts(directory, attempts)
    payload = {
        "schema_version": "regcheck-submission-v1",
        "review_key": review_key,
        "submitted_at": datetime.now().astimezone().isoformat(),
        "input_fingerprint": fingerprint,
        "task_id": response["task_id"],
        "response": response,
        "reconciled_retry": is_retry,
    }
    _write_json(submission_path, payload)
    return RegCheckSubmission(
        task_id=response["task_id"],
        submission_path=submission_path,
        reused=False,
    )


def _normalize_evidence(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"(?<=[a-z])[-‐]\s+(?=[a-z])", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _evidence_excerpts(
    raw: Any, source_text: str, side: str
) -> tuple[EvidenceExcerpt, ...]:
    if not isinstance(raw, str) or not raw.strip():
        return ()
    matches = tuple(_QUOTE_BLOCK.finditer(raw.strip()))
    candidates = (
        tuple((match.group("location"), match.group("quote")) for match in matches)
        if matches
        else ((f"RegCheck {side} excerpt", raw.strip()),)
    )
    normalized_source = _normalize_evidence(source_text)
    excerpts: list[EvidenceExcerpt] = []
    for location, quote in candidates:
        quote = quote.strip()
        if quote and _normalize_evidence(quote) in normalized_source:
            excerpts.append(EvidenceExcerpt(quote=quote, location=location))
    return tuple(excerpts)


def _comparison_from_report(
    report: dict[str, Any],
    manifest: dict[str, Any],
    *,
    assessor: str,
    assessed_at: datetime,
    registration_text: str,
    publication_text: str,
) -> TrialPublicationComparison:
    if str(report.get("state", "")).upper() != "SUCCESS":
        raise ValueError("cannot import a RegCheck report that is not successful")
    result = report.get("result")
    items = result.get("items") if isinstance(result, dict) else None
    if not isinstance(items, list):
        raise TypeError("RegCheck report result.items must be an array")
    names = [item.get("dimension") for item in items if isinstance(item, dict)]
    if Counter(names) != Counter(REGCHECK_DIMENSIONS.keys()):
        raise ValueError(
            "RegCheck report has missing, duplicate, or unknown dimensions"
        )
    indexed = {item["dimension"]: item for item in items}
    comparisons: list[DimensionComparison] = []
    for dimension in COMPARISON_DIMENSIONS:
        provider_name = next(
            name for name, mapped in REGCHECK_DIMENSIONS.items() if mapped is dimension
        )
        item = indexed[provider_name]
        judgement = str(item.get("deviation_judgement", "")).strip().lower()
        if judgement not in REGCHECK_VERDICTS:
            raise ValueError(f"unknown RegCheck judgement: {judgement or '<blank>'}")
        registration_evidence = _evidence_excerpts(
            item.get("registration_content_quotes"), registration_text, "registration"
        )
        publication_evidence = _evidence_excerpts(
            item.get("paper_content_quotes"), publication_text, "paper"
        )
        rationale = str(item.get("deviation_information", "")).strip()
        if not rationale:
            rationale = f"RegCheck returned the judgement {judgement}."
        try:
            comparisons.append(
                DimensionComparison(
                    dimension=dimension,
                    verdict=REGCHECK_VERDICTS[judgement],
                    rationale=rationale,
                    registration_evidence=registration_evidence,
                    publication_evidence=publication_evidence,
                    confidence=None,
                )
            )
        except ValueError as exc:
            raise ValueError(
                f"RegCheck evidence for {provider_name} could not be verified "
                "against the prepared local inputs"
            ) from exc
    response = ComparisonResponse(dimensions=tuple(comparisons))
    return TrialPublicationComparison(
        trial_id=manifest["trial_id"],
        publication_id=manifest["publication_id"],
        review_key=manifest["review_key"],
        method=ComparisonMethod.AUTOMATED,
        assessor=assessor,
        assessed_at=assessed_at,
        dimensions=response.dimensions,
    )


def collect_regcheck_comparison(
    workspace: Path,
    review_key: str,
    client: RegCheckService,
    *,
    task_id: str | None = None,
    assessed_at: datetime | None = None,
) -> RegCheckCollection:
    directory = _regcheck_directory(workspace, review_key)
    manifest = _validated_manifest(directory)
    submission_path = directory / "submission.json"
    if submission_path.exists():
        submission = _read_json(submission_path)
        saved_task_id = str(submission.get("task_id", ""))
        if task_id is not None and task_id != saved_task_id:
            raise ValueError("supplied task_id differs from the saved submission")
        task_id = saved_task_id
    elif task_id is None:
        raise ValueError(
            "no RegCheck submission exists; supply --task-id to recover one"
        )
    else:
        _write_json(
            submission_path,
            {
                "schema_version": "regcheck-recovered-submission-v1",
                "review_key": review_key,
                "recovered_at": datetime.now().astimezone().isoformat(),
                "task_id": task_id,
            },
        )
        _write_json(
            directory / "submission-recovery.json",
            {
                "schema_version": "regcheck-submission-recovery-v1",
                "review_key": review_key,
                "recovered_at": datetime.now().astimezone().isoformat(),
                "task_id": task_id,
            },
        )

    existing_comparison_path = directory / "comparison.json"
    existing_provider_report_path = directory / "provider-report.json"
    existing_report_path = directory / "report.md"
    if (
        existing_comparison_path.is_file()
        and existing_provider_report_path.is_file()
        and existing_report_path.is_file()
    ):
        existing_report = _read_json(existing_provider_report_path)
        if existing_report.get("task_id") not in {None, task_id}:
            raise ValueError("stored RegCheck report task_id does not match submission")
        try:
            existing_comparison = TrialPublicationComparison.model_validate_json(
                existing_comparison_path.read_text(encoding="utf-8")
            )
        except (OSError, ValueError) as exc:
            raise ValueError("stored RegCheck comparison is invalid") from exc
        if existing_comparison.review_key != review_key:
            raise ValueError("stored RegCheck comparison review_key does not match")
        provider_result = existing_report.get("result")
        cost = (
            provider_result.get("cost") if isinstance(provider_result, dict) else None
        )
        raw_total = cost.get("total_usd") if isinstance(cost, dict) else None
        return RegCheckCollection(
            task_id=task_id,
            state="SUCCESS",
            status_path=directory / "status.json",
            provider_report_path=existing_provider_report_path,
            comparison_path=existing_comparison_path,
            report_path=existing_report_path,
            cost_total_usd=(
                float(raw_total)
                if isinstance(raw_total, int | float)
                and not isinstance(raw_total, bool)
                else None
            ),
        )

    status = client.get_status(task_id)
    state = str(status.get("state", "UNKNOWN")).upper()
    status_path = directory / "status.json"
    _write_json(status_path, status)
    if state != "SUCCESS":
        return RegCheckCollection(task_id=task_id, state=state, status_path=status_path)

    provider_report = client.get_report(task_id)
    report_task_id = provider_report.get("task_id")
    if report_task_id is not None and report_task_id != task_id:
        raise ValueError("RegCheck report task_id does not match the submission")
    provider_report_path = directory / "provider-report.json"
    _write_json(provider_report_path, provider_report)
    provider_result = provider_report.get("result")
    cost = provider_result.get("cost") if isinstance(provider_result, dict) else None
    raw_total = cost.get("total_usd") if isinstance(cost, dict) else None
    cost_total_usd = (
        float(raw_total)
        if isinstance(raw_total, int | float) and not isinstance(raw_total, bool)
        else None
    )
    inputs = load_comparison_inputs(workspace, review_key)
    comparison = _comparison_from_report(
        provider_report,
        manifest,
        assessor=f"regcheck:{client.config.client}",
        assessed_at=assessed_at or datetime.now().astimezone(),
        registration_text=Path(manifest["registration"]).read_text(encoding="utf-8"),
        publication_text=inputs.fulltext.text,
    )
    comparison_path = directory / "comparison.json"
    report_path = directory / "report.md"
    _write_json(
        comparison_path,
        comparison.model_dump(mode="json", exclude_computed_fields=True),
    )
    _write_text(
        report_path,
        render_comparison_report(
            comparison,
            inputs.registration,
            inputs.publication,
        ),
    )
    return RegCheckCollection(
        task_id=task_id,
        state=state,
        status_path=status_path,
        provider_report_path=provider_report_path,
        comparison_path=comparison_path,
        report_path=report_path,
        cost_total_usd=cost_total_usd,
    )


def _account_reports(snapshot: Any) -> list[dict[str, Any]]:
    if isinstance(snapshot, list):
        records = snapshot
    elif isinstance(snapshot, dict):
        records = next(
            (
                value
                for key in ("reports", "tasks", "items", "data")
                if isinstance((value := snapshot.get(key)), list)
            ),
            None,
        )
        if records is None:
            raise ValueError("RegCheck account snapshot has an unknown shape")
    else:
        raise TypeError("RegCheck account snapshot must be an object or array")

    validated: list[dict[str, Any]] = []
    task_ids: list[str] = []
    for record in records:
        if not isinstance(record, dict):
            raise TypeError("RegCheck account snapshot contains a non-object")
        raw_task_id = record.get("task_id")
        if not isinstance(raw_task_id, str):
            raise TypeError("RegCheck account snapshot record has no task_id")
        try:
            task_id = str(UUID(raw_task_id))
        except ValueError as exc:
            raise ValueError(
                "RegCheck account snapshot contains an invalid task_id"
            ) from exc
        task_ids.append(task_id)
        validated.append(record | {"task_id": task_id})
    if len(task_ids) != len(set(task_ids)):
        raise ValueError("RegCheck account snapshot contains duplicate task IDs")
    return validated


def _preflight_failure_reason(
    directory: Path,
    manifest: dict[str, Any],
    uncertain: dict[str, Any],
) -> str | None:
    if uncertain.get("error_type") != "ValueError":
        return None
    configuration = uncertain.get("configuration")
    if not isinstance(configuration, dict):
        intent_path = directory / "submission-intent.json"
        if not intent_path.exists():
            return None
        intent = _read_json(intent_path)
        configuration = (
            intent.get("configuration") if isinstance(intent, dict) else None
        )
    if not isinstance(configuration, dict):
        return None
    max_upload_mib = configuration.get("max_upload_mib")
    if not isinstance(max_upload_mib, int | float):
        return None
    paper = Path(str(manifest["paper"]))
    size = paper.stat().st_size
    maximum = int(max_upload_mib * 1024 * 1024)
    if size > maximum:
        return (
            f"paper is {size / 1024 / 1024:.2f} MiB, above the configured "
            f"{max_upload_mib:g} MiB upload limit"
        )
    return None


def _remote_title_matches(record: dict[str, Any], review_key: str) -> bool:
    title = record.get("title")
    if not isinstance(title, str):
        return False
    title = title.strip()
    return title == review_key or Path(title).stem == review_key


def reconcile_regcheck_submissions(
    workspace_root: Path,
    snapshot_path: Path,
    *,
    snapshot_at: datetime | None = None,
    grace_seconds: float = 300,
    write: bool = True,
) -> RegCheckReconciliation:
    """Reconcile uncertain local submissions against a read-only account snapshot."""

    if grace_seconds < 0:
        raise ValueError("grace_seconds cannot be negative")
    resolved_snapshot = snapshot_path.resolve()
    snapshot = _read_json(resolved_snapshot)
    reports = _account_reports(snapshot)
    snapshot_sha256 = _sha256_file(resolved_snapshot)
    snapshot_at = snapshot_at or datetime.fromtimestamp(
        resolved_snapshot.stat().st_mtime, tz=UTC
    )
    if snapshot_at.tzinfo is None or snapshot_at.utcoffset() is None:
        raise ValueError("snapshot_at must include a timezone")

    pairs = discover_regcheck_pairs(workspace_root)
    local_submissions: dict[str, tuple[Path, str]] = {}
    pending: list[tuple[Path, str, Path, dict[str, Any], int, dict[str, Any]]] = []
    items: list[RegCheckReconciliationItem] = []
    for workspace, review_key in pairs:
        directory = _regcheck_directory(workspace, review_key)
        submission_path = directory / "submission.json"
        if submission_path.exists():
            submission = _read_json(submission_path)
            task_id = str(submission.get("task_id", ""))
            try:
                task_id = str(UUID(task_id))
            except ValueError as exc:
                raise ValueError(
                    f"invalid local RegCheck task_id: {review_key}"
                ) from exc
            if task_id in local_submissions:
                raise ValueError(f"duplicate local RegCheck task_id: {task_id}")
            local_submissions[task_id] = (workspace, review_key)
            items.append(
                RegCheckReconciliationItem(
                    workspace=workspace,
                    review_key=review_key,
                    state=ReconciliationState.SUBMITTED,
                    reason="Local submission has a confirmed task ID.",
                    task_id=task_id,
                )
            )
            continue
        unresolved = _unresolved_attempt(directory)
        if unresolved is None:
            continue
        attempt_number, uncertain = unresolved
        manifest = _validated_manifest(directory)
        pending.append(
            (
                workspace,
                review_key,
                directory,
                manifest,
                attempt_number,
                uncertain,
            )
        )

    remote_by_id = {str(record["task_id"]): record for record in reports}
    known_remote_ids = set(remote_by_id) & set(local_submissions)
    missing_confirmed_ids = set(local_submissions) - set(remote_by_id)
    unmatched_remote = {
        task_id: record
        for task_id, record in remote_by_id.items()
        if task_id not in known_remote_ids
    }

    recovered_review_keys: set[str] = set()
    for (
        workspace,
        review_key,
        directory,
        manifest,
        attempt_number,
        uncertain,
    ) in pending:
        matches = [
            (task_id, record)
            for task_id, record in unmatched_remote.items()
            if _remote_title_matches(record, review_key)
        ]
        if len(matches) != 1:
            continue
        task_id, record = matches[0]
        submission_path = directory / "submission.json"
        if write:
            _write_json(
                submission_path,
                {
                    "schema_version": "regcheck-recovered-submission-v1",
                    "review_key": review_key,
                    "recovered_at": datetime.now().astimezone().isoformat(),
                    "input_fingerprint": uncertain.get("input_fingerprint"),
                    "task_id": task_id,
                    "response": record,
                },
            )
        reconciliation_path = directory / "reconciliation.json"
        reconciliation = {
            "schema_version": "regcheck-reconciliation-v1",
            "review_key": review_key,
            "state": ReconciliationState.RECOVERED,
            "reason": "A unique remote report title matched the review key.",
            "attempt_number": attempt_number,
            "input_fingerprint": uncertain.get("input_fingerprint"),
            "manifest_hashes": _manifest_hashes(manifest),
            "task_id": task_id,
            "snapshot": str(resolved_snapshot),
            "snapshot_sha256": snapshot_sha256,
            "snapshot_at": snapshot_at.isoformat(),
            "reconciled_at": datetime.now().astimezone().isoformat(),
        }
        if write:
            _write_json(reconciliation_path, reconciliation)
        items.append(
            RegCheckReconciliationItem(
                workspace=workspace,
                review_key=review_key,
                state=ReconciliationState.RECOVERED,
                reason=reconciliation["reason"],
                task_id=task_id,
                reconciliation_path=reconciliation_path,
            )
        )
        recovered_review_keys.add(review_key)
        unmatched_remote.pop(task_id)

    account_is_complete = not missing_confirmed_ids and not unmatched_remote
    for (
        workspace,
        review_key,
        directory,
        manifest,
        attempt_number,
        uncertain,
    ) in pending:
        if review_key in recovered_review_keys:
            continue
        preflight_reason = _preflight_failure_reason(directory, manifest, uncertain)
        uncertain_at_raw = uncertain.get("recorded_at")
        try:
            uncertain_at = datetime.fromisoformat(str(uncertain_at_raw))
        except ValueError as exc:
            raise ValueError(
                f"invalid uncertain submission timestamp: {review_key}"
            ) from exc
        if uncertain_at.tzinfo is None or uncertain_at.utcoffset() is None:
            raise ValueError(
                f"uncertain submission timestamp has no timezone: {review_key}"
            )

        if preflight_reason:
            state = ReconciliationState.PREFLIGHT_FAILED
            reason = preflight_reason
        elif snapshot_at < uncertain_at + timedelta(seconds=grace_seconds):
            state = ReconciliationState.NEEDS_MANUAL_MATCH
            reason = (
                "Account snapshot is too close to or predates the uncertain attempt."
            )
        elif not account_is_complete:
            state = ReconciliationState.NEEDS_MANUAL_MATCH
            reason = (
                "Account snapshot has unknown remote tasks or omits a locally "
                "confirmed task."
            )
        else:
            state = ReconciliationState.SAFE_TO_RETRY
            reason = (
                "Every remote task matches a confirmed local submission and no "
                "unmatched remote task exists."
            )

        configuration = uncertain.get("configuration")
        if not isinstance(configuration, dict):
            intent = _read_json(directory / "submission-intent.json")
            configuration = (
                intent.get("configuration") if isinstance(intent, dict) else None
            )
        if not isinstance(configuration, dict):
            raise TypeError(
                f"submission intent has invalid configuration: {review_key}"
            )
        reconciliation_path = directory / "reconciliation.json"
        reconciliation = {
            "schema_version": "regcheck-reconciliation-v1",
            "review_key": review_key,
            "state": state,
            "reason": reason,
            "attempt_number": attempt_number,
            "input_fingerprint": uncertain.get("input_fingerprint"),
            "manifest_hashes": _manifest_hashes(manifest),
            "semantic_configuration": _semantic_configuration(configuration),
            "snapshot": str(resolved_snapshot),
            "snapshot_sha256": snapshot_sha256,
            "snapshot_at": snapshot_at.isoformat(),
            "remote_task_count": len(reports),
            "unmatched_remote_task_ids": sorted(unmatched_remote),
            "missing_confirmed_task_ids": sorted(missing_confirmed_ids),
            "reconciled_at": datetime.now().astimezone().isoformat(),
        }
        if write:
            _write_json(reconciliation_path, reconciliation)
        items.append(
            RegCheckReconciliationItem(
                workspace=workspace,
                review_key=review_key,
                state=state,
                reason=reason,
                reconciliation_path=reconciliation_path,
            )
        )

    order = {review_key: index for index, (_, review_key) in enumerate(pairs)}
    items.sort(key=lambda item: order[item.review_key])
    return RegCheckReconciliation(
        snapshot_path=resolved_snapshot,
        snapshot_sha256=snapshot_sha256,
        snapshot_at=snapshot_at,
        remote_count=len(reports),
        items=tuple(items),
    )


def load_reconciliation_state(
    workspace: Path, review_key: str
) -> ReconciliationState | None:
    path = _regcheck_directory(workspace, review_key) / "reconciliation.json"
    if not path.exists():
        return None
    value = _read_json(path)
    if not isinstance(value, dict):
        raise TypeError("RegCheck reconciliation must be an object")
    return ReconciliationState(value.get("state"))


def discover_regcheck_pairs(workspace_root: Path) -> tuple[tuple[Path, str], ...]:
    pairs = []
    for review_path in sorted(workspace_root.resolve().glob("*/reviews/*/review.json")):
        pairs.append((review_path.parents[2], review_path.parent.name))
    return tuple(pairs)
