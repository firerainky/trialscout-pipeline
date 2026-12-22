"""Page-aware publication full-text contracts."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field, computed_field, field_validator, model_validator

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


class FullTextStatus(StrEnum):
    OK = "OK"
    PARTIAL = "PARTIAL"
    OCR_REQUIRED = "OCR_REQUIRED"
    FAILED = "FAILED"


class PageTextStatus(StrEnum):
    OK = "OK"
    OCR_REQUIRED = "OCR_REQUIRED"
    FAILED = "FAILED"


class PublicationPageText(FrozenModel):
    page_number: int = Field(ge=1)
    text: str = ""
    status: PageTextStatus
    error: str | None = None

    @field_validator("error")
    @classmethod
    def normalize_error(cls, value: str | None) -> str | None:
        return _optional_text(value)

    @model_validator(mode="after")
    def validate_page_state(self) -> PublicationPageText:
        if self.status is PageTextStatus.OK and not self.text.strip():
            raise ValueError("OK page must contain text")
        if self.status is PageTextStatus.FAILED and self.error is None:
            raise ValueError("failed page must include an error")
        return self


class PublicationFullText(FrozenModel):
    schema_version: Literal["1.0"] = "1.0"
    publication_id: str = Field(min_length=1)
    source_file: str = Field(min_length=1)
    parser: str = Field(min_length=1)
    parser_version: str = Field(min_length=1)
    status: FullTextStatus
    pages: tuple[PublicationPageText, ...] = ()
    errors: tuple[str, ...] = ()

    @field_validator("publication_id", "source_file", "parser", "parser_version")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        return _required_text(value)

    @field_validator("errors")
    @classmethod
    def normalize_errors(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(value.strip() for value in values if value.strip())

    @model_validator(mode="after")
    def validate_document_state(self) -> PublicationFullText:
        page_numbers = tuple(page.page_number for page in self.pages)
        expected_numbers = tuple(range(1, len(self.pages) + 1))
        if page_numbers != expected_numbers:
            raise ValueError("pages must be numbered consecutively from 1")

        has_text = any(page.text.strip() for page in self.pages)
        if self.status is FullTextStatus.OK:
            if not self.pages or any(
                page.status is not PageTextStatus.OK for page in self.pages
            ):
                raise ValueError("OK document requires every page to be OK")
        elif self.status is FullTextStatus.PARTIAL and not has_text:
            raise ValueError("partial document must contain some extracted text")
        elif self.status is FullTextStatus.OCR_REQUIRED and has_text:
            raise ValueError("OCR_REQUIRED document cannot contain extracted text")
        return self

    @computed_field
    @property
    def page_count(self) -> int:
        return len(self.pages)

    @computed_field
    @property
    def text(self) -> str:
        return "\n\n".join(page.text for page in self.pages if page.text.strip())
