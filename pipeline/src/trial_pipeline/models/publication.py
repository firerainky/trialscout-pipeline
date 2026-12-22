"""Scientific publication data contracts."""

from __future__ import annotations

import re
from datetime import date, datetime
from enum import StrEnum
from typing import Literal

from pydantic import Field, computed_field, field_validator, model_validator

from .common import FrozenModel, make_storage_key


class PublicationIdentifierType(StrEnum):
    PMID = "PMID"
    PMCID = "PMCID"
    DOI = "DOI"
    MANUAL = "MANUAL"


class PublicationSourceType(StrEnum):
    PUBMED = "PUBMED"
    CROSSREF = "CROSSREF"
    MANUAL = "MANUAL"
    USER_UPLOAD = "USER_UPLOAD"


class PublicationIdentifier(FrozenModel):
    identifier_type: PublicationIdentifierType
    value: str = Field(min_length=1)
    is_primary: bool = False

    @field_validator("value")
    @classmethod
    def strip_value(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("publication identifier cannot be blank")
        return value

    @model_validator(mode="after")
    def validate_identifier_format(self) -> PublicationIdentifier:
        if (
            self.identifier_type == PublicationIdentifierType.PMID
            and not self.value.isdigit()
        ):
            raise ValueError("PMID must contain digits only")

        if self.identifier_type == PublicationIdentifierType.PMCID and not re.fullmatch(
            r"PMC\d+", self.value, flags=re.IGNORECASE
        ):
            raise ValueError("PMCID must use the PMC followed by digits format")

        if self.identifier_type == PublicationIdentifierType.DOI and not re.fullmatch(
            r"10\.\d{4,9}/\S+", self.value
        ):
            raise ValueError("DOI has an invalid format")

        return self

    @computed_field
    @property
    def canonical_id(self) -> str:
        if self.identifier_type == PublicationIdentifierType.PMID:
            value = self.value
        elif self.identifier_type == PublicationIdentifierType.PMCID:
            value = self.value.upper()
        elif self.identifier_type == PublicationIdentifierType.DOI:
            value = self.value.casefold()
        else:
            value = self.value.casefold()

        return f"{self.identifier_type.value}:{value}"


class PublicationSource(FrozenModel):
    source_type: PublicationSourceType
    retrieved_at: datetime

    @field_validator("retrieved_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("retrieved_at must include a timezone")
        return value


class Publication(FrozenModel):
    schema_version: Literal["1.0"] = "1.0"

    identifiers: tuple[PublicationIdentifier, ...]
    title: str = Field(min_length=1)
    abstract: str | None = None
    authors: tuple[str, ...] = ()
    journal: str | None = None
    publication_year: int = Field(ge=1600, le=2100)
    publication_date: date | None = None
    source_url: str | None = None
    source: PublicationSource

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("title cannot be blank")
        return value

    @field_validator("abstract", "journal", "source_url")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @field_validator("authors")
    @classmethod
    def normalize_authors(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(value.strip() for value in values if value.strip())

    @model_validator(mode="after")
    def validate_identifiers_and_date(self) -> Publication:
        if not self.identifiers:
            raise ValueError("identifiers must contain at least one identifier")

        canonical_ids = [item.canonical_id for item in self.identifiers]
        if len(canonical_ids) != len(set(canonical_ids)):
            raise ValueError("identifiers contains duplicate identifiers")

        primary_ids = [item for item in self.identifiers if item.is_primary]
        if len(primary_ids) != 1:
            raise ValueError("identifiers must contain exactly one primary identifier")

        if (
            self.publication_date is not None
            and self.publication_date.year != self.publication_year
        ):
            raise ValueError("publication_date year must match publication_year")

        return self

    @computed_field
    @property
    def publication_id(self) -> str:
        primary = next(item for item in self.identifiers if item.is_primary)
        return primary.canonical_id

    @computed_field
    @property
    def publication_key(self) -> str:
        return make_storage_key(self.publication_id)
