"""Workspace operations for human trial-publication review."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .models import (
    LinkDecision,
    Publication,
    PublicationRelationship,
    ReviewPriority,
    TrialPublicationReview,
    TrialRegistration,
    make_storage_key,
)


@dataclass(frozen=True)
class ReviewContext:
    review: TrialPublicationReview
    registration: TrialRegistration
    publication: Publication


def review_file(workspace: Path, review_key: str) -> Path:
    if not re.fullmatch(
        r"[a-z0-9]+(?:-[a-z0-9]+)*__[a-z0-9]+(?:-[a-z0-9]+)*",
        review_key,
    ):
        raise ValueError(f"invalid review key: {review_key}")
    return workspace.resolve() / "reviews" / review_key / "review.json"


def load_review(path: Path) -> TrialPublicationReview:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"could not read review: {path}") from exc

    try:
        return TrialPublicationReview.model_validate_json(raw)
    except ValueError as exc:
        raise ValueError(f"invalid review: {path}") from exc


def list_reviews(workspace: Path) -> tuple[TrialPublicationReview, ...]:
    reviews_root = workspace.resolve() / "reviews"
    if not reviews_root.exists():
        return ()

    priority_rank = {
        ReviewPriority.HIGH: 0,
        ReviewPriority.FALLBACK: 1,
        ReviewPriority.LOW: 2,
    }
    return tuple(
        sorted(
            (load_review(path) for path in reviews_root.glob("*/review.json")),
            key=lambda review: (
                priority_rank[review.review_priority],
                review.review_key,
            ),
        )
    )


def load_review_context(workspace: Path, review_key: str) -> ReviewContext:
    resolved_workspace = workspace.resolve()
    review = load_review(review_file(resolved_workspace, review_key))

    registration_path = (
        resolved_workspace
        / "trials"
        / make_storage_key(review.trial_id)
        / "registration.json"
    )
    publication_path = (
        resolved_workspace
        / "publications"
        / make_storage_key(review.publication_id)
        / "publication.json"
    )

    try:
        registration = TrialRegistration.model_validate_json(
            registration_path.read_text(encoding="utf-8")
        )
    except OSError as exc:
        raise ValueError(f"could not read registration: {registration_path}") from exc
    except ValueError as exc:
        raise ValueError(f"invalid registration: {registration_path}") from exc

    try:
        publication = Publication.model_validate_json(
            publication_path.read_text(encoding="utf-8")
        )
    except OSError as exc:
        raise ValueError(f"could not read publication: {publication_path}") from exc
    except ValueError as exc:
        raise ValueError(f"invalid publication: {publication_path}") from exc

    if registration.trial_id.casefold() != review.trial_id.casefold():
        raise ValueError("review trial_id does not match registration")
    if publication.publication_id.casefold() != review.publication_id.casefold():
        raise ValueError("review publication_id does not match publication")

    return ReviewContext(
        review=review,
        registration=registration,
        publication=publication,
    )


def save_review(path: Path, review: TrialPublicationReview) -> None:
    payload = review.model_dump(
        mode="json",
        exclude_computed_fields=True,
    )
    content = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(".json.tmp")
    temporary_path.write_text(content, encoding="utf-8")
    temporary_path.replace(path)


def record_review_decision(
    workspace: Path,
    review_key: str,
    *,
    decision: LinkDecision,
    relationship: PublicationRelationship,
    reviewer: str,
    reviewed_at: datetime,
    evidence_summary: str,
    notes: str | None = None,
) -> TrialPublicationReview:
    existing = load_review(review_file(workspace, review_key))
    completed = TrialPublicationReview(
        trial_id=existing.trial_id,
        publication_id=existing.publication_id,
        discovery_methods=existing.discovery_methods,
        result_detection_status=existing.result_detection_status,
        result_detection_reason=existing.result_detection_reason,
        result_detection_error=existing.result_detection_error,
        decision=decision,
        relationship=relationship,
        reviewer=reviewer,
        reviewed_at=reviewed_at,
        evidence_summary=evidence_summary,
        notes=notes,
    )
    save_review(review_file(workspace, review_key), completed)
    return completed
