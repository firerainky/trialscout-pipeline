"""Manual publication-search planning and audit contracts."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .common import FrozenModel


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


def _unique_text(values: tuple[str, ...]) -> tuple[str, ...]:
    output: list[str] = []
    seen: set[str] = set()
    for value in values:
        value = value.strip()
        key = value.casefold()
        if value and key not in seen:
            output.append(value)
            seen.add(key)
    return tuple(output)


class SearchDatabase(StrEnum):
    PUBMED = "PUBMED"
    GOOGLE_SCHOLAR = "GOOGLE_SCHOLAR"
    EMBASE = "EMBASE"
    WEB_OF_SCIENCE = "WEB_OF_SCIENCE"
    CNKI = "CNKI"
    WANFANG = "WANFANG"


class QueryFamily(StrEnum):
    TRIAL_IDENTIFIER = "TRIAL_IDENTIFIER"
    TITLE = "TITLE"
    ACRONYM = "ACRONYM"
    INVESTIGATOR_INTERVENTION = "INVESTIGATOR_INTERVENTION"
    CONDITION_INTERVENTION = "CONDITION_INTERVENTION"
    ORGANIZATION_INTERVENTION = "ORGANIZATION_INTERVENTION"


class ExpectedPrecision(StrEnum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class SearchExecutionStatus(StrEnum):
    EXECUTED = "EXECUTED"
    SKIPPED = "SKIPPED"


class SearchConcepts(FrozenModel):
    trial_ids: tuple[str, ...] = ()
    titles: tuple[str, ...] = ()
    acronyms: tuple[str, ...] = ()
    conditions: tuple[str, ...] = ()
    interventions: tuple[str, ...] = ()
    investigators: tuple[str, ...] = ()
    organizations: tuple[str, ...] = ()

    @field_validator("*")
    @classmethod
    def normalize_values(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return _unique_text(values)


class SearchSuggestion(FrozenModel):
    suggestion_id: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    database: SearchDatabase
    query: str = Field(min_length=1)
    query_family: QueryFamily
    rationale: str = Field(min_length=1)
    expected_precision: ExpectedPrecision
    concepts_used: tuple[str, ...] = ()
    instructions: str | None = None

    @field_validator("query", "rationale")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        return _required_text(value)

    @field_validator("instructions")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        return _optional_text(value)

    @field_validator("concepts_used")
    @classmethod
    def normalize_concepts(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return _unique_text(values)


class SearchPlan(FrozenModel):
    schema_version: Literal["1.0"] = "1.0"
    trial_id: str = Field(min_length=1)
    generated_at: datetime
    generator: str = Field(min_length=1)
    concepts: SearchConcepts
    suggestions: tuple[SearchSuggestion, ...]

    @field_validator("trial_id", "generator")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        return _required_text(value)

    @field_validator("generated_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("generated_at must include a timezone")
        return value

    @model_validator(mode="after")
    def validate_suggestions(self) -> SearchPlan:
        if not self.suggestions:
            raise ValueError("search plan requires at least one suggestion")
        suggestion_ids = [item.suggestion_id for item in self.suggestions]
        if len(suggestion_ids) != len(set(suggestion_ids)):
            raise ValueError("search plan contains duplicate suggestion IDs")
        return self


class SearchExecution(FrozenModel):
    schema_version: Literal["1.0"] = "1.0"
    execution_id: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    suggestion_id: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    database: SearchDatabase
    status: SearchExecutionStatus
    executed_query: str = Field(min_length=1)
    searched_at: datetime
    searched_by: str = Field(min_length=1)
    result_count: int | None = Field(default=None, ge=0)
    database_url: str | None = None
    notes: str | None = None
    skip_reason: str | None = None

    @field_validator("executed_query", "searched_by")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        return _required_text(value)

    @field_validator("database_url", "notes", "skip_reason")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        return _optional_text(value)

    @field_validator("searched_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("searched_at must include a timezone")
        return value

    @model_validator(mode="after")
    def validate_outcome(self) -> SearchExecution:
        if self.status is SearchExecutionStatus.EXECUTED:
            if self.result_count is None:
                raise ValueError("executed search requires result_count")
            if self.skip_reason is not None:
                raise ValueError("executed search cannot contain skip_reason")
        else:
            if self.skip_reason is None:
                raise ValueError("skipped search requires skip_reason")
            if self.result_count is not None:
                raise ValueError("skipped search cannot contain result_count")
        return self


class ManualSearchCandidate(FrozenModel):
    schema_version: Literal["1.0"] = "1.0"
    suggestion_id: str
    database: SearchDatabase
    trial_id: str
    publication_id: str
    added_at: datetime
    added_by: str
    source_url: str | None = None

    @field_validator("suggestion_id", "trial_id", "publication_id", "added_by")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        return _required_text(value)

    @field_validator("source_url")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        return _optional_text(value)

    @field_validator("added_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("added_at must include a timezone")
        return value
