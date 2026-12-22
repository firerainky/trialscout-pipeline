"""Write normalized pipeline models to the workspace."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

from .adapters import load_trialscout_live_payload
from .models import TrialPublicationReview
from .review import load_review


@dataclass(frozen=True)
class ExportResult:
    registration_path: Path
    publication_paths: tuple[Path, ...]
    review_paths: tuple[Path, ...]


def _render_model(model: BaseModel) -> str:
    payload = model.model_dump(
        mode="json",
        exclude_computed_fields=True,
    )
    return (
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )


def _add_artifact(
    artifacts: dict[Path, str],
    path: Path,
    content: str,
) -> None:
    existing = artifacts.get(path)
    if existing is not None and existing != content:
        raise ValueError(f"conflicting generated artifact: {path}")
    artifacts[path] = content


def _write_artifacts(
    artifacts: dict[Path, str],
    *,
    replaceable_paths: frozenset[Path] = frozenset(),
) -> None:
    # Check every destination before writing anything. This prevents a
    # partially written export when one existing file conflicts.
    for path, content in artifacts.items():
        if (
            path.exists()
            and path not in replaceable_paths
            and path.read_text(encoding="utf-8") != content
        ):
            raise FileExistsError(f"refusing to overwrite different content: {path}")

    for path, content in artifacts.items():
        if path.exists() and path.read_text(encoding="utf-8") == content:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(path)


def _add_pending_review(
    artifacts: dict[Path, str],
    replaceable_paths: set[Path],
    path: Path,
    review: TrialPublicationReview,
) -> None:
    if not path.exists():
        _add_artifact(artifacts, path, _render_model(review))
        return

    existing = load_review(path)
    if existing.trial_id.casefold() != review.trial_id.casefold():
        raise ValueError(f"existing review has a different trial_id: {path}")
    if existing.publication_id.casefold() != review.publication_id.casefold():
        raise ValueError(f"existing review has a different publication_id: {path}")

    merged = TrialPublicationReview(
        trial_id=existing.trial_id,
        publication_id=existing.publication_id,
        discovery_methods=review.discovery_methods,
        result_detection_status=review.result_detection_status,
        result_detection_reason=review.result_detection_reason,
        result_detection_error=review.result_detection_error,
        decision=existing.decision,
        relationship=existing.relationship,
        reviewer=existing.reviewer,
        reviewed_at=existing.reviewed_at,
        evidence_summary=existing.evidence_summary,
        notes=existing.notes,
    )
    _add_artifact(artifacts, path, _render_model(merged))
    replaceable_paths.add(path)


def export_trialscout_payload(
    source_path: Path,
    output_root: Path,
) -> ExportResult:
    """Normalize one TrialScout live payload into workspace artifacts."""

    registration, candidates = load_trialscout_live_payload(source_path)
    resolved_output = output_root.resolve()

    registration_path = (
        resolved_output / "trials" / registration.trial_key / "registration.json"
    )

    publication_paths = tuple(
        resolved_output
        / "publications"
        / candidate.publication.publication_key
        / "publication.json"
        for candidate in candidates
    )
    pending_reviews = tuple(
        TrialPublicationReview(
            trial_id=registration.trial_id,
            publication_id=candidate.publication.publication_id,
            discovery_methods=candidate.discovery_methods,
            result_detection_status=candidate.result_detection_status,
            result_detection_reason=candidate.result_detection_reason,
            result_detection_error=candidate.result_detection_error,
        )
        for candidate in candidates
    )
    review_paths = tuple(
        resolved_output / "reviews" / review.review_key / "review.json"
        for review in pending_reviews
    )

    artifacts: dict[Path, str] = {}
    replaceable_paths: set[Path] = set()
    _add_artifact(
        artifacts,
        registration_path,
        _render_model(registration),
    )

    for candidate, publication_path in zip(
        candidates,
        publication_paths,
        strict=True,
    ):
        _add_artifact(
            artifacts,
            publication_path,
            _render_model(candidate.publication),
        )

    for review, review_path in zip(pending_reviews, review_paths, strict=True):
        _add_pending_review(artifacts, replaceable_paths, review_path, review)

    _write_artifacts(artifacts, replaceable_paths=frozenset(replaceable_paths))

    return ExportResult(
        registration_path=registration_path,
        publication_paths=publication_paths,
        review_paths=review_paths,
    )
