import json
from pathlib import Path

from reportlab.pdfgen.canvas import Canvas
import pytest
from pydantic import ValidationError

from trial_pipeline.cli import main
from trial_pipeline.export import export_trialscout_payload
from trial_pipeline.fulltext import (
    extract_pdf,
    import_publication_pdf,
    load_publication_fulltext,
)
from trial_pipeline.models import (
    FullTextStatus,
    PageTextStatus,
    PublicationFullText,
    PublicationPageText,
)

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "trialscout_live_payload.json"
PUBLICATION_KEY = "pmid-99000001"


def make_pdf(path: Path, page_texts: tuple[str, ...]) -> Path:
    document = Canvas(str(path))
    for text in page_texts:
        for index, line in enumerate(text.splitlines()):
            document.drawString(72, 720 - 14 * index, line)
        document.showPage()
    document.save()
    return path


def test_extract_pdf_preserves_pages_and_text(tmp_path: Path) -> None:
    pdf_path = make_pdf(
        tmp_path / "paper.pdf",
        ("Methods and primary outcome", "Results and adverse events"),
    )

    fulltext = extract_pdf("PMID:99000001", pdf_path)

    assert fulltext.status is FullTextStatus.OK
    assert fulltext.page_count == 2
    assert fulltext.pages[0].page_number == 1
    assert "primary outcome" in fulltext.text
    assert "adverse events" in fulltext.text


def test_extract_pdf_marks_partially_extractable_document(tmp_path: Path) -> None:
    pdf_path = make_pdf(tmp_path / "partial.pdf", ("Readable page", ""))

    fulltext = extract_pdf("PMID:99000001", pdf_path)

    assert fulltext.status is FullTextStatus.PARTIAL
    assert fulltext.pages[1].status is PageTextStatus.OCR_REQUIRED


def test_extract_pdf_marks_image_only_document_for_ocr(tmp_path: Path) -> None:
    pdf_path = make_pdf(tmp_path / "scanned.pdf", ("", ""))

    fulltext = extract_pdf("PMID:99000001", pdf_path)

    assert fulltext.status is FullTextStatus.OCR_REQUIRED
    assert fulltext.text == ""


def test_fulltext_requires_consecutive_page_numbers() -> None:
    with pytest.raises(
        ValidationError,
        match="pages must be numbered consecutively from 1",
    ):
        PublicationFullText(
            publication_id="PMID:99000001",
            source_file="fulltext.pdf",
            parser="test",
            parser_version="1",
            status=FullTextStatus.OK,
            pages=(
                PublicationPageText(
                    page_number=2,
                    text="Page text",
                    status=PageTextStatus.OK,
                ),
            ),
        )


def test_import_pdf_writes_portable_fulltext_artifacts(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    export_trialscout_payload(FIXTURE_PATH, workspace)
    source_pdf = make_pdf(tmp_path / "source.pdf", ("Full article text",))

    pdf_path, json_path, imported = import_publication_pdf(
        workspace,
        PUBLICATION_KEY,
        source_pdf,
    )

    assert pdf_path.read_bytes() == source_pdf.read_bytes()
    assert json_path.is_file()
    assert imported.source_file == "fulltext.pdf"
    assert str(tmp_path) not in json_path.read_text(encoding="utf-8")
    assert load_publication_fulltext(workspace, PUBLICATION_KEY) == imported


def test_import_pdf_is_idempotent_but_refuses_different_pdf(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    export_trialscout_payload(FIXTURE_PATH, workspace)
    first_pdf = make_pdf(tmp_path / "first.pdf", ("First article",))
    second_pdf = make_pdf(tmp_path / "second.pdf", ("Different article",))

    first = import_publication_pdf(workspace, PUBLICATION_KEY, first_pdf)
    repeated = import_publication_pdf(workspace, PUBLICATION_KEY, first_pdf)
    assert repeated[2] == first[2]

    with pytest.raises(
        FileExistsError,
        match="refusing to overwrite different publication PDF",
    ):
        import_publication_pdf(workspace, PUBLICATION_KEY, second_pdf)


def test_import_pdf_explicitly_replaces_existing_pdf(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    export_trialscout_payload(FIXTURE_PATH, workspace)
    first_pdf = make_pdf(tmp_path / "first.pdf", ("First article",))
    corrected_pdf = make_pdf(tmp_path / "corrected.pdf", ("OCR corrected article",))
    import_publication_pdf(workspace, PUBLICATION_KEY, first_pdf)

    pdf_path, _, imported = import_publication_pdf(
        workspace,
        PUBLICATION_KEY,
        corrected_pdf,
        replace=True,
    )

    assert pdf_path.read_bytes() == corrected_pdf.read_bytes()
    assert "OCR corrected article" in imported.text
    assert load_publication_fulltext(workspace, PUBLICATION_KEY) == imported


def test_replace_validates_new_pdf_before_changing_existing_files(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    export_trialscout_payload(FIXTURE_PATH, workspace)
    first_pdf = make_pdf(tmp_path / "first.pdf", ("First article",))
    pdf_path, json_path, _ = import_publication_pdf(
        workspace,
        PUBLICATION_KEY,
        first_pdf,
    )
    original_pdf = pdf_path.read_bytes()
    original_json = json_path.read_text(encoding="utf-8")
    invalid_pdf = tmp_path / "invalid.pdf"
    invalid_pdf.write_bytes(b"not a PDF")

    with pytest.raises(ValueError, match="could not extract PDF"):
        import_publication_pdf(
            workspace,
            PUBLICATION_KEY,
            invalid_pdf,
            replace=True,
        )

    assert pdf_path.read_bytes() == original_pdf
    assert json_path.read_text(encoding="utf-8") == original_json


def test_import_pdf_command_reports_extraction_status(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = tmp_path / "workspace"
    export_trialscout_payload(FIXTURE_PATH, workspace)
    source_pdf = make_pdf(tmp_path / "source.pdf", ("Full article text",))

    exit_code = main(
        [
            "publication",
            "import-pdf",
            PUBLICATION_KEY,
            "--pdf",
            str(source_pdf),
            "--workspace",
            str(workspace),
        ]
    )

    assert exit_code == 0
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "OK"
    assert output["page_count"] == 1


def test_import_pdf_command_can_replace_existing_pdf(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = tmp_path / "workspace"
    export_trialscout_payload(FIXTURE_PATH, workspace)
    first_pdf = make_pdf(tmp_path / "first.pdf", ("First article",))
    corrected_pdf = make_pdf(tmp_path / "corrected.pdf", ("OCR corrected article",))
    import_publication_pdf(workspace, PUBLICATION_KEY, first_pdf)

    exit_code = main(
        [
            "publication",
            "import-pdf",
            PUBLICATION_KEY,
            "--pdf",
            str(corrected_pdf),
            "--workspace",
            str(workspace),
            "--replace",
        ]
    )

    assert exit_code == 0
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "OK"
    assert (
        "OCR corrected article"
        in load_publication_fulltext(workspace, PUBLICATION_KEY).text
    )
