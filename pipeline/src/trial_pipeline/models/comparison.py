"""Six-dimension trial-publication comparison contracts."""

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


class ComparisonDimension(StrEnum):
    PRIMARY_OUTCOMES = "PRIMARY_OUTCOMES"
    SECONDARY_OUTCOMES = "SECONDARY_OUTCOMES"
    OUTCOME_DEFINITION = "OUTCOME_DEFINITION"
    MEASUREMENT_METHOD = "MEASUREMENT_METHOD"
    TIMEFRAME = "TIMEFRAME"
    HARMS_SAFETY = "HARMS_SAFETY"


COMPARISON_DIMENSIONS = tuple(ComparisonDimension)


class ComparisonVerdict(StrEnum):
    CONSISTENT = "CONSISTENT"
    DISCREPANCY = "DISCREPANCY"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class ComparisonMethod(StrEnum):
    HUMAN = "HUMAN"
    AI_ASSISTED = "AI_ASSISTED"
    AUTOMATED = "AUTOMATED"


class EvidenceExcerpt(FrozenModel):
    quote: str = Field(min_length=1)
    location: str | None = None

    @field_validator("quote")
    @classmethod
    def normalize_quote(cls, value: str) -> str:
        return _required_text(value)

    @field_validator("location")
    @classmethod
    def normalize_location(cls, value: str | None) -> str | None:
        return _optional_text(value)


class DimensionComparison(FrozenModel):
    dimension: ComparisonDimension
    verdict: ComparisonVerdict
    rationale: str = Field(min_length=1)
    registration_evidence: tuple[EvidenceExcerpt, ...] = ()
    publication_evidence: tuple[EvidenceExcerpt, ...] = ()
    confidence: float | None = Field(default=None, ge=0, le=1)

    @field_validator("rationale")
    @classmethod
    def normalize_rationale(cls, value: str) -> str:
        return _required_text(value)

    @model_validator(mode="after")
    def require_supporting_evidence(self) -> DimensionComparison:
        if not self.registration_evidence and not self.publication_evidence:
            raise ValueError("dimension comparison requires supporting evidence")

        if self.verdict is not ComparisonVerdict.INSUFFICIENT_EVIDENCE and (
            not self.registration_evidence or not self.publication_evidence
        ):
            raise ValueError(
                "consistent or discrepant comparison requires evidence from both sources"
            )
        return self


class ComparisonResponse(FrozenModel):
    """Provider-independent six-dimension judgment response."""

    dimensions: tuple[DimensionComparison, ...] = Field(
        min_length=len(COMPARISON_DIMENSIONS),
        max_length=len(COMPARISON_DIMENSIONS),
    )

    @model_validator(mode="after")
    def validate_dimensions(self) -> ComparisonResponse:
        dimensions = tuple(item.dimension for item in self.dimensions)
        if dimensions != COMPARISON_DIMENSIONS:
            expected = ", ".join(item.value for item in COMPARISON_DIMENSIONS)
            raise ValueError(f"dimensions must use the fixed order: {expected}")
        return self


class TrialPublicationComparison(FrozenModel):
    schema_version: Literal["1.0"] = "1.0"
    trial_id: str = Field(min_length=1)
    publication_id: str = Field(min_length=1)
    review_key: str = Field(min_length=1)
    method: ComparisonMethod
    assessor: str = Field(min_length=1)
    assessed_at: datetime
    dimensions: tuple[DimensionComparison, ...] = Field(
        min_length=len(COMPARISON_DIMENSIONS),
        max_length=len(COMPARISON_DIMENSIONS),
    )

    @field_validator("trial_id", "publication_id", "review_key", "assessor")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        return _required_text(value)

    @field_validator("assessed_at")
    @classmethod
    def require_assessment_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("assessed_at must include a timezone")
        return value

    @model_validator(mode="after")
    def validate_identity_and_dimensions(self) -> TrialPublicationComparison:
        expected_key = (
            f"{make_storage_key(self.trial_id)}__"
            f"{make_storage_key(self.publication_id)}"
        )
        if self.review_key != expected_key:
            raise ValueError("review_key does not match trial_id and publication_id")

        ComparisonResponse(dimensions=self.dimensions)
        return self

    @computed_field
    @property
    def comparison_key(self) -> str:
        return self.review_key
