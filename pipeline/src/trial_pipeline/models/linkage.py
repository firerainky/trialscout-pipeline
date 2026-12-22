"""Human review contracts for trial-publication linkage."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import Field, computed_field, field_validator, model_validator

from .common import FrozenModel, make_storage_key


def _required_text(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("value cannot be blank")
    return value


def _optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


class LinkDecision(StrEnum):
    PENDING_REVIEW = "PENDING_REVIEW"
    CONFIRMED = "CONFIRMED"
    REJECTED = "REJECTED"
    UNCERTAIN = "UNCERTAIN"


class ResultDetectionStatus(StrEnum):
    LIKELY_RESULTS = "LIKELY_RESULTS"
    NOT_RESULTS = "NOT_RESULTS"
    NOT_EVALUATED = "NOT_EVALUATED"
    EVALUATION_FAILED = "EVALUATION_FAILED"


class ReviewPriority(StrEnum):
    HIGH = "HIGH"
    FALLBACK = "FALLBACK"
    LOW = "LOW"


class PublicationRelationship(StrEnum):
    UNKNOWN = "UNKNOWN"
    PRIMARY_RESULTS = "PRIMARY_RESULTS"
    SECONDARY_RESULTS = "SECONDARY_RESULTS"
    FOLLOW_UP_RESULTS = "FOLLOW_UP_RESULTS"
    PROTOCOL = "PROTOCOL"
    STATISTICAL_ANALYSIS_PLAN = "STATISTICAL_ANALYSIS_PLAN"
    OTHER = "OTHER"


RESULTS_RELATIONSHIPS = frozenset(
    {
        PublicationRelationship.PRIMARY_RESULTS,
        PublicationRelationship.SECONDARY_RESULTS,
        PublicationRelationship.FOLLOW_UP_RESULTS,
    }
)


class TrialPublicationReview(FrozenModel):
    """One discovered trial-publication candidate and its human decision."""

    schema_version: Literal["1.0"] = "1.0"
    trial_id: str = Field(min_length=1)
    publication_id: str = Field(min_length=1)
    discovery_methods: tuple[str, ...] = ()
    result_detection_status: ResultDetectionStatus = ResultDetectionStatus.NOT_EVALUATED
    result_detection_reason: str | None = None
    result_detection_error: str | None = None

    decision: LinkDecision = LinkDecision.PENDING_REVIEW
    relationship: PublicationRelationship = PublicationRelationship.UNKNOWN
    reviewer: str | None = None
    reviewed_at: datetime | None = None
    evidence_summary: str | None = None
    notes: str | None = None

    @field_validator("trial_id", "publication_id")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        return _required_text(value)

    @field_validator(
        "result_detection_reason",
        "result_detection_error",
        "reviewer",
        "evidence_summary",
        "notes",
    )
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        return _optional_text(value)

    @field_validator("discovery_methods")
    @classmethod
    def normalize_discovery_methods(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        normalized: list[str] = []
        seen: set[str] = set()
        for value in values:
            value = value.strip()
            if not value or value.casefold() in seen:
                continue
            normalized.append(value)
            seen.add(value.casefold())
        return tuple(normalized)

    @field_validator("reviewed_at")
    @classmethod
    def require_review_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("reviewed_at must include a timezone")
        return value

    @model_validator(mode="after")
    def validate_review_state(self) -> TrialPublicationReview:
        if self.result_detection_status is ResultDetectionStatus.NOT_EVALUATED:
            if self.result_detection_reason or self.result_detection_error:
                raise ValueError(
                    "not-evaluated candidate cannot contain a detection result"
                )
        elif self.result_detection_status is ResultDetectionStatus.EVALUATION_FAILED:
            if not self.result_detection_error:
                raise ValueError("failed result detection requires an error")
        elif self.result_detection_error:
            raise ValueError("successful result detection cannot contain an error")

        review_fields = (self.reviewer, self.reviewed_at, self.evidence_summary)

        if self.decision is LinkDecision.PENDING_REVIEW:
            if any(value is not None for value in review_fields):
                raise ValueError("pending review cannot contain a completed review")
            if self.relationship is not PublicationRelationship.UNKNOWN:
                raise ValueError("pending review relationship must be UNKNOWN")
            return self

        if any(value is None for value in review_fields):
            raise ValueError(
                "completed review requires reviewer, reviewed_at, and evidence_summary"
            )

        if self.decision is LinkDecision.CONFIRMED:
            if self.relationship is PublicationRelationship.UNKNOWN:
                raise ValueError("confirmed link requires a publication relationship")
        elif self.relationship is not PublicationRelationship.UNKNOWN:
            raise ValueError("unconfirmed link relationship must be UNKNOWN")

        return self

    @computed_field
    @property
    def review_key(self) -> str:
        return f"{make_storage_key(self.trial_id)}__{make_storage_key(self.publication_id)}"

    @computed_field
    @property
    def comparison_eligible(self) -> bool:
        return (
            self.decision is LinkDecision.CONFIRMED
            and self.relationship in RESULTS_RELATIONSHIPS
        )

    @computed_field
    @property
    def review_priority(self) -> ReviewPriority:
        if self.result_detection_status is ResultDetectionStatus.LIKELY_RESULTS:
            return ReviewPriority.HIGH
        if self.result_detection_status in {
            ResultDetectionStatus.NOT_EVALUATED,
            ResultDetectionStatus.EVALUATION_FAILED,
        }:
            return ReviewPriority.FALLBACK
        return ReviewPriority.LOW
