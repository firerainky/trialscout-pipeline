"""Clinical trial registration data contracts."""

from __future__ import annotations

import re
from datetime import date, datetime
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


def _text_tuple(values: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(value.strip() for value in values if value.strip())


def _partial_iso_date(value: str | None) -> str | None:
    value = _optional_text(value)
    if value is None:
        return None

    if not re.fullmatch(r"\d{4}(?:-\d{2})?(?:-\d{2})?", value):
        raise ValueError("date must use YYYY, YYYY-MM, or YYYY-MM-DD")

    try:
        if len(value) == 4:
            date.fromisoformat(f"{value}-01-01")
        elif len(value) == 7:
            date.fromisoformat(f"{value}-01")
        else:
            date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("date must be a valid calendar date") from exc

    return value


class RegistrationSourceType(StrEnum):
    REGISTRY_API = "REGISTRY_API"
    REGISTRY_EXPORT = "REGISTRY_EXPORT"
    CSV_ROW = "CSV_ROW"


class OutcomeRole(StrEnum):
    PRIMARY = "PRIMARY"
    SECONDARY = "SECONDARY"
    OTHER = "OTHER"
    SAFETY = "SAFETY"


class EnrollmentType(StrEnum):
    ANTICIPATED = "ANTICIPATED"
    ACTUAL = "ACTUAL"
    UNKNOWN = "UNKNOWN"


class ArmRole(StrEnum):
    EXPERIMENTAL = "EXPERIMENTAL"
    ACTIVE_COMPARATOR = "ACTIVE_COMPARATOR"
    PLACEBO_COMPARATOR = "PLACEBO_COMPARATOR"
    NO_INTERVENTION = "NO_INTERVENTION"
    OTHER = "OTHER"


class OrganizationRole(StrEnum):
    SPONSOR = "SPONSOR"
    COLLABORATOR = "COLLABORATOR"
    FUNDER = "FUNDER"
    OTHER = "OTHER"


class RegistryIdentifier(FrozenModel):
    id: str = Field(min_length=1)
    registry: str = Field(min_length=1)
    is_primary: bool = False

    @field_validator("id", "registry")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return _required_text(value)


class RegistrationSource(FrozenModel):
    source_type: RegistrationSourceType
    source_file: str = Field(min_length=1)
    retrieved_at: datetime

    @field_validator("source_file")
    @classmethod
    def strip_source_file(cls, value: str) -> str:
        return _required_text(value)

    @field_validator("retrieved_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("retrieved_at must include a timezone")
        return value


class TrialSummary(FrozenModel):
    brief: str | None = None
    detailed: str | None = None

    @field_validator("brief", "detailed")
    @classmethod
    def normalize_text(cls, value: str | None) -> str | None:
        return _optional_text(value)


class TrialDesign(FrozenModel):
    study_type: str | None = None
    phases: tuple[str, ...] = ()
    allocation: str | None = None
    intervention_model: str | None = None
    masking: str | None = None
    primary_purpose: str | None = None
    description: str | None = None
    is_randomized: bool | None = None
    number_of_arms: int | None = Field(default=None, ge=0)

    @field_validator(
        "study_type",
        "allocation",
        "intervention_model",
        "masking",
        "primary_purpose",
        "description",
    )
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        return _optional_text(value)

    @field_validator("phases")
    @classmethod
    def normalize_phases(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return _text_tuple(values)


class TrialEnrollment(FrozenModel):
    count: int = Field(ge=0)
    enrollment_type: EnrollmentType = EnrollmentType.UNKNOWN


class TrialDates(FrozenModel):
    registration: str | None = None
    start: str | None = None
    primary_completion: str | None = None
    completion: str | None = None
    last_update: str | None = None

    @field_validator(
        "registration",
        "start",
        "primary_completion",
        "completion",
        "last_update",
    )
    @classmethod
    def validate_dates(cls, value: str | None) -> str | None:
        return _partial_iso_date(value)


class TrialIntervention(FrozenModel):
    name: str = Field(min_length=1)
    intervention_type: str | None = None
    description: str | None = None
    arm_labels: tuple[str, ...] = ()

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        return _required_text(value)

    @field_validator("intervention_type", "description")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        return _optional_text(value)

    @field_validator("arm_labels")
    @classmethod
    def normalize_arm_labels(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return _text_tuple(values)


class StudyArm(FrozenModel):
    label: str = Field(min_length=1)
    role: ArmRole = ArmRole.OTHER
    description: str | None = None
    intervention_names: tuple[str, ...] = ()

    @field_validator("label")
    @classmethod
    def normalize_label(cls, value: str) -> str:
        return _required_text(value)

    @field_validator("description")
    @classmethod
    def normalize_description(cls, value: str | None) -> str | None:
        return _optional_text(value)

    @field_validator("intervention_names")
    @classmethod
    def normalize_intervention_names(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return _text_tuple(values)


class TrialPopulation(FrozenModel):
    sex: str | None = None
    minimum_age: str | None = None
    maximum_age: str | None = None
    healthy_volunteers: bool | None = None
    eligibility_criteria: str | None = None

    @field_validator("sex", "minimum_age", "maximum_age", "eligibility_criteria")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        return _optional_text(value)


class TrialOrganization(FrozenModel):
    name: str = Field(min_length=1)
    role: OrganizationRole
    country: str | None = None

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        return _required_text(value)

    @field_validator("country")
    @classmethod
    def normalize_country(cls, value: str | None) -> str | None:
        return _optional_text(value)


class TrialInvestigator(FrozenModel):
    name: str = Field(min_length=1)
    role: str | None = None
    affiliation: str | None = None

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        return _required_text(value)

    @field_validator("role", "affiliation")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        return _optional_text(value)


class RegisteredOutcome(FrozenModel):
    role: OutcomeRole
    measure: str = Field(min_length=1)
    description: str | None = None
    timeframe: str | None = None
    measurement_method: str | None = None
    instrument: str | None = None

    @field_validator("measure")
    @classmethod
    def normalize_measure(cls, value: str) -> str:
        return _required_text(value)

    @field_validator("description", "timeframe", "measurement_method", "instrument")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        return _optional_text(value)


class TrialRegistration(FrozenModel):
    schema_version: Literal["1.0"] = "1.0"

    trial_id: str = Field(min_length=1)
    registry: str = Field(min_length=1)
    registry_ids: tuple[RegistryIdentifier, ...]

    brief_title: str = Field(min_length=1)
    official_title: str | None = None
    acronym: str | None = None
    summary: TrialSummary = Field(default_factory=TrialSummary)

    conditions: tuple[str, ...] = ()
    countries: tuple[str, ...] = ()
    design: TrialDesign = Field(default_factory=TrialDesign)
    enrollment: TrialEnrollment | None = None
    dates: TrialDates = Field(default_factory=TrialDates)
    status: str | None = None
    interventions: tuple[TrialIntervention, ...] = ()
    arms: tuple[StudyArm, ...] = ()
    population: TrialPopulation = Field(default_factory=TrialPopulation)
    organizations: tuple[TrialOrganization, ...] = ()
    investigators: tuple[TrialInvestigator, ...] = ()
    outcomes: tuple[RegisteredOutcome, ...] = ()

    source: RegistrationSource

    @field_validator("trial_id", "registry", "brief_title")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        return _required_text(value)

    @field_validator("official_title", "acronym", "status")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        return _optional_text(value)

    @field_validator("conditions", "countries")
    @classmethod
    def normalize_text_lists(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return _text_tuple(values)

    @model_validator(mode="after")
    def validate_registry_identifiers(self) -> TrialRegistration:
        if not self.registry_ids:
            raise ValueError("registry_ids must contain at least one identifier")

        normalized_ids = [item.id.casefold() for item in self.registry_ids]
        if len(normalized_ids) != len(set(normalized_ids)):
            raise ValueError("registry_ids contains duplicate identifiers")

        primary_ids = [item for item in self.registry_ids if item.is_primary]
        if len(primary_ids) != 1:
            raise ValueError("registry_ids must contain exactly one primary identifier")

        primary = primary_ids[0]
        if primary.id.casefold() != self.trial_id.casefold():
            raise ValueError("primary registry identifier must match trial_id")

        if primary.registry.casefold() != self.registry.casefold():
            raise ValueError("primary registry name must match registry")

        return self

    @computed_field
    @property
    def trial_key(self) -> str:
        return make_storage_key(self.trial_id)
