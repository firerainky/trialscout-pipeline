from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from trial_pipeline.models import (
    Publication,
    PublicationIdentifier,
    PublicationIdentifierType,
    PublicationSource,
    PublicationSourceType,
)


def make_publication_source() -> PublicationSource:
    return PublicationSource(
        source_type=PublicationSourceType.PUBMED,
        retrieved_at=datetime(2026, 10, 2, tzinfo=UTC),
    )


def test_publication_uses_primary_identifier_as_publication_id() -> None:
    publication = Publication(
        identifiers=(
            PublicationIdentifier(
                identifier_type=PublicationIdentifierType.PMID,
                value="99000001",
                is_primary=True,
            ),
            PublicationIdentifier(
                identifier_type=PublicationIdentifierType.DOI,
                value="10.1000/demo-one",
            ),
        ),
        title="  A simulated reminder study  ",
        abstract="  Example abstract.  ",
        authors=("  Alex Example  ", "", "Sam Sample"),
        journal="  Journal of Minimally Invasive Gynecology  ",
        publication_year=2017,
        publication_date=date(2017, 8, 3),
        source=make_publication_source(),
    )

    assert publication.publication_id == "PMID:99000001"
    assert publication.publication_key == "pmid-99000001"
    assert publication.title == "A simulated reminder study"
    assert publication.abstract == "Example abstract."
    assert publication.authors == ("Alex Example", "Sam Sample")


def test_publication_can_use_doi_as_primary_identifier() -> None:
    publication = Publication(
        identifiers=(
            PublicationIdentifier(
                identifier_type=PublicationIdentifierType.DOI,
                value="10.1000/DEMO-THREE",
                is_primary=True,
            ),
        ),
        title="Example publication",
        publication_year=2018,
        source=make_publication_source(),
    )

    assert publication.publication_id == "DOI:10.1000/demo-three"
    assert publication.publication_key == "doi-10-1000-demo-three"


def test_publication_identifier_rejects_invalid_pmid() -> None:
    with pytest.raises(ValidationError, match="PMID must contain digits only"):
        PublicationIdentifier(
            identifier_type=PublicationIdentifierType.PMID,
            value="PMID99000001",
            is_primary=True,
        )


def test_publication_requires_exactly_one_primary_identifier() -> None:
    with pytest.raises(
        ValidationError,
        match="exactly one primary identifier",
    ):
        Publication(
            identifiers=(
                PublicationIdentifier(
                    identifier_type=PublicationIdentifierType.PMID,
                    value="99000001",
                ),
            ),
            title="Example publication",
            publication_year=2017,
            source=make_publication_source(),
        )


def test_publication_rejects_duplicate_identifiers() -> None:
    with pytest.raises(
        ValidationError,
        match="identifiers contains duplicate identifiers",
    ):
        Publication(
            identifiers=(
                PublicationIdentifier(
                    identifier_type=PublicationIdentifierType.DOI,
                    value="10.1000/DEMO-THREE",
                    is_primary=True,
                ),
                PublicationIdentifier(
                    identifier_type=PublicationIdentifierType.DOI,
                    value="10.1000/demo-three",
                ),
            ),
            title="Example publication",
            publication_year=2018,
            source=make_publication_source(),
        )


def test_publication_rejects_date_year_mismatch() -> None:
    with pytest.raises(
        ValidationError,
        match="publication_date year must match publication_year",
    ):
        Publication(
            identifiers=(
                PublicationIdentifier(
                    identifier_type=PublicationIdentifierType.PMID,
                    value="99000001",
                    is_primary=True,
                ),
            ),
            title="Example publication",
            publication_year=2018,
            publication_date=date(2017, 8, 3),
            source=make_publication_source(),
        )
