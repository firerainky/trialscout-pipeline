"""Small text-only documents for the fictional demo and its test fixtures."""

from pathlib import Path

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject


def write_example_pdf(
    path: Path, pages: tuple[str, ...], *, heading: bool = False
) -> None:
    writer = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
            NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
        }
    )
    for text in pages:
        page = writer.add_blank_page(width=612, height=792)
        page[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
            }
        )
        commands = []
        for index, line in enumerate(text.splitlines()):
            size = 21 if heading and index == 1 else 11
            color = "0.03 0.4 0.42" if heading and index == 0 else "0.10 0.17 0.28"
            y = 738 - index * (34 if heading else 14)
            encoded = line.encode("cp1252").hex()
            commands.append(f"BT /F1 {size} Tf {color} rg 54 {y} Td <{encoded}> Tj ET")
        stream = DecodedStreamObject()
        stream.set_data("\n".join(commands).encode("ascii"))
        page.replace_contents(stream)
    writer.write(path)
