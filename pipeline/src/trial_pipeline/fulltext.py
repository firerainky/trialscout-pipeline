"""Import and extract page-aware publication PDFs."""

from __future__ import annotations

import filecmp
import json
import re
import shutil
import unicodedata
from pathlib import Path

import pypdf
from pypdf.errors import PyPdfError

from .models import (
    FullTextStatus,
    PageTextStatus,
    Publication,
    PublicationFullText,
    PublicationPageText,
)


def normalize_pdf_text(text: str) -> str:
    text = (
        text.replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\ufeff", "")
        .replace("\u200b", "")
        .replace("\xa0", " ")
    )
    text = re.sub(r"(?<=[A-Za-z])[-‐]\n(?=[a-z])", "", text)
    return unicodedata.normalize("NFC", text)


def extract_pdf(
    publication_id: str,
    pdf_path: Path,
    *,
    source_file: str = "fulltext.pdf",
) -> PublicationFullText:
    pages: list[PublicationPageText] = []
    errors: list[str] = []

    try:
        document = pypdf.PdfReader(pdf_path)
        page_count = len(document.pages)
    except (OSError, RuntimeError, ValueError, PyPdfError) as exc:
        return PublicationFullText(
            publication_id=publication_id,
            source_file=source_file,
            parser="pypdf",
            parser_version=pypdf.__version__,
            status=FullTextStatus.FAILED,
            errors=(str(exc),),
        )

    try:
        for index in range(page_count):
            try:
                raw_text = document.pages[index].extract_text()
                text = normalize_pdf_text(raw_text)
                status = (
                    PageTextStatus.OK if text.strip() else PageTextStatus.OCR_REQUIRED
                )
                pages.append(
                    PublicationPageText(
                        page_number=index + 1,
                        text=text,
                        status=status,
                    )
                )
            except (OSError, RuntimeError, ValueError, PyPdfError) as exc:
                message = f"page {index + 1}: {exc}"
                errors.append(message)
                pages.append(
                    PublicationPageText(
                        page_number=index + 1,
                        status=PageTextStatus.FAILED,
                        error=message,
                    )
                )
    finally:
        document.close()

    if not pages:
        status = FullTextStatus.FAILED
        errors.append("PDF contains no pages")
    elif all(not page.text.strip() for page in pages):
        status = FullTextStatus.OCR_REQUIRED
    elif errors or any(page.status is not PageTextStatus.OK for page in pages):
        status = FullTextStatus.PARTIAL
    else:
        status = FullTextStatus.OK

    return PublicationFullText(
        publication_id=publication_id,
        source_file=source_file,
        parser="pypdf",
        parser_version=pypdf.__version__,
        status=status,
        pages=tuple(pages),
        errors=tuple(errors),
    )


def _publication_directory(workspace: Path, publication_key: str) -> Path:
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", publication_key):
        raise ValueError(f"invalid publication key: {publication_key}")
    return workspace.resolve() / "publications" / publication_key


def _render_fulltext(fulltext: PublicationFullText) -> str:
    payload = fulltext.model_dump(mode="json", exclude_computed_fields=True)
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def import_publication_pdf(
    workspace: Path,
    publication_key: str,
    source_pdf: Path,
    *,
    replace: bool = False,
) -> tuple[Path, Path, PublicationFullText]:
    publication_directory = _publication_directory(workspace, publication_key)
    publication_path = publication_directory / "publication.json"

    try:
        publication = Publication.model_validate_json(
            publication_path.read_text(encoding="utf-8")
        )
    except OSError as exc:
        raise ValueError(f"could not read publication: {publication_path}") from exc
    except ValueError as exc:
        raise ValueError(f"invalid publication: {publication_path}") from exc

    if publication.publication_key != publication_key:
        raise ValueError("publication key does not match publication.json")

    resolved_source = source_pdf.resolve()
    if not resolved_source.is_file():
        raise ValueError(f"PDF file does not exist: {resolved_source}")

    fulltext = extract_pdf(publication.publication_id, resolved_source)
    if fulltext.status is FullTextStatus.FAILED:
        detail = "; ".join(fulltext.errors) or "unknown PDF error"
        raise ValueError(f"could not extract PDF: {detail}")

    pdf_destination = publication_directory / "fulltext.pdf"
    json_destination = publication_directory / "fulltext.json"

    different_existing_pdf = pdf_destination.exists() and not filecmp.cmp(
        resolved_source, pdf_destination, shallow=False
    )
    if different_existing_pdf and not replace:
        raise FileExistsError(
            f"refusing to overwrite different publication PDF: {pdf_destination}"
        )

    publication_directory.mkdir(parents=True, exist_ok=True)
    if not pdf_destination.exists() or different_existing_pdf:
        temporary_pdf = publication_directory / "fulltext.pdf.tmp"
        shutil.copyfile(resolved_source, temporary_pdf)
        temporary_pdf.replace(pdf_destination)

    temporary_json = publication_directory / "fulltext.json.tmp"
    temporary_json.write_text(_render_fulltext(fulltext), encoding="utf-8")
    temporary_json.replace(json_destination)

    return pdf_destination, json_destination, fulltext


def load_publication_fulltext(
    workspace: Path, publication_key: str
) -> PublicationFullText:
    path = _publication_directory(workspace, publication_key) / "fulltext.json"
    try:
        return PublicationFullText.model_validate_json(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"could not read publication full text: {path}") from exc
    except ValueError as exc:
        raise ValueError(f"invalid publication full text: {path}") from exc
