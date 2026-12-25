"""Prism reads the documents people keep in a project, not only its text files."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import docx
import openpyxl
import pptx
import pytest
from PIL import Image, ImageDraw

from prism_core import document_reader, documents
from prism_core.tools import MAX_OUTPUT, execute_workspace_tool


def _read(ws: Path, path: str, **args):
    return execute_workspace_tool("read_file", {"path": path, **args}, workspace=ws, sees_images=args.pop("sees_images", False))


def _contract(path: Path) -> None:
    doc = docx.Document()
    doc.add_heading("Contratto di locazione", 1)
    doc.add_paragraph("Il contratto scade il 31/03/2027.")
    table = doc.add_table(rows=2, cols=2)
    for cell, text in zip((c for row in table.rows for c in row.cells), ("Voce", "Importo", "Canone", "850 €")):
        cell.text = text
    doc.add_paragraph("Firmato dalle parti.")
    doc.save(path)


def test_a_word_file_is_read_in_order_with_its_tables(tmp_path: Path) -> None:
    _contract(tmp_path / "contratto.docx")
    res = _read(tmp_path, "contratto.docx")
    assert res.ok, res.output
    lines = [line for line in res.output.splitlines() if line.strip()]
    assert lines == ["# Contratto di locazione", "Il contratto scade il 31/03/2027.", "| Voce | Importo |", "| Canone | 850 € |", "Firmato dalle parti."]


def test_a_pdf_is_read_page_by_page(tmp_path: Path) -> None:
    documents.export(tmp_path, "polizza.pdf", "# Polizza casa\n\nLa polizza scade il 15 maggio 2027.\n", suffix=".pdf")
    res = _read(tmp_path, "polizza.pdf")
    assert res.ok, res.output
    assert "[Pagina 1]" in res.output and "scade il 15 maggio 2027" in res.output


def test_an_excel_file_shows_cells_formulas_and_dates(tmp_path: Path) -> None:
    import datetime

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Scadenze"
    for row in (["Contratto", "Scade", "Importo"], ["Luce", datetime.date(2027, 3, 1), 120.5], ["Gas", datetime.date(2027, 4, 15), 80], [None, None, "=SUM(C2:C3)"]):
        sheet.append(row)
    book.create_sheet("Note")["B2"] = "chiamare il fornitore"
    book.save(tmp_path / "costi.xlsx")
    out = _read(tmp_path, "costi.xlsx").output
    assert "Foglio «Scadenze»" in out and "Foglio «Note»" in out
    assert "2 | Luce | 2027-03-01 | 120.5" in out
    assert "=SUM(C2:C3)" in out
    assert "chiamare il fornitore" in out


def test_a_presentation_is_read_slide_by_slide_with_its_notes(tmp_path: Path) -> None:
    deck = pptx.Presentation()
    for title, body in (("Obiettivi", "Ridurre i costi"), ("Tempi", "Entro giugno")):
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text, slide.placeholders[1].text = title, body
    deck.slides[1].notes_slide.notes_text_frame.text = "Dire anche del budget"
    # Moved to the front: the order people see is not the order of the file names.
    ids = deck.slides._sldIdLst
    ids.insert(0, ids[1])
    deck.save(tmp_path / "piano.pptx")
    out = _read(tmp_path, "piano.pptx").output
    assert out.index("Tempi") < out.index("Obiettivi")
    assert "Ridurre i costi" in out and "Dire anche del budget" in out


def test_opendocument_epub_and_rtf_are_read_too(tmp_path: Path) -> None:
    office = 'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"'
    with zipfile.ZipFile(tmp_path / "lettera.odt", "w") as z:
        z.writestr("content.xml", f'<office:document-content {office}><text:h text:outline-level="1">Oggetto</text:h><text:p>Gentile <text:span>cliente</text:span></text:p></office:document-content>')
    with zipfile.ZipFile(tmp_path / "libro.epub", "w") as z:
        z.writestr("OPS/uno.xhtml", "<html><head><style>p{}</style></head><body><h1>Capitolo uno</h1><p>C&#39;era una volta</p></body></html>")
    (tmp_path / "nota.rtf").write_bytes(rb"{\rtf1\ansi\deff0{\fonttbl{\f0 Arial;}}\f0 Perch\'e9 no\par Seconda riga}")
    assert _read(tmp_path, "lettera.odt").output.split("\n\n") == ["# Oggetto", "Gentile cliente"]
    assert "Capitolo uno" in (book := _read(tmp_path, "libro.epub").output) and "C'era una volta" in book and "p{}" not in book
    assert _read(tmp_path, "nota.rtf").output.split() == ["Perché", "no", "Seconda", "riga"]


def test_a_long_document_is_read_in_parts_without_losing_text(tmp_path: Path) -> None:
    doc = docx.Document()
    for i in range(1500):
        doc.add_paragraph(f"Clausola numero {i:04d}")
    doc.save(tmp_path / "lungo.docx")
    text, offset = "", 0
    for _ in range(20):
        out = _read(tmp_path, "lungo.docx", offset=offset).output
        chunk, _, rest = out.partition("\n... [altri ")
        text += chunk
        if not rest:
            break
        offset = int(rest.split("offset=")[1].rstrip("]"))
        assert len(chunk) == MAX_OUTPUT
    assert text.count("Clausola numero") == 1500


def _scan(path: Path, pages: int = 5) -> None:
    images = []
    for i in range(pages):
        page = Image.new("RGB", (600, 800), "white")
        ImageDraw.Draw(page).text((80, 80), f"Pagina {i + 1}", fill="black")
        images.append(page)
    images[0].save(path, save_all=True, append_images=images[1:])


def test_a_scanned_pdf_is_shown_to_a_model_that_sees(tmp_path: Path) -> None:
    _scan(tmp_path / "scansione.pdf")
    res = execute_workspace_tool("read_file", {"path": "scansione.pdf"}, workspace=tmp_path, sees_images=True)
    assert res.ok, res.output
    assert [name for name, _ in res.images] == ["scansione.pdf, pagina 1", "scansione.pdf, pagina 2", "scansione.pdf, pagina 3"]
    assert all(url.startswith("data:image/jpeg;base64,") for _, url in res.images)
    assert "page=4" in res.output
    rest = execute_workspace_tool("read_file", {"path": "scansione.pdf", "page": 4}, workspace=tmp_path, sees_images=True)
    assert [name for name, _ in rest.images] == ["scansione.pdf, pagina 4", "scansione.pdf, pagina 5"]


def test_a_scanned_pdf_says_so_to_a_model_that_cannot_see(tmp_path: Path) -> None:
    _scan(tmp_path / "scansione.pdf", 1)
    res = _read(tmp_path, "scansione.pdf")
    assert not res.ok and "scansione" in res.output and "immagini" in res.output


def test_a_damaged_or_locked_document_explains_itself(tmp_path: Path) -> None:
    from pypdf import PdfReader, PdfWriter

    (tmp_path / "rotto.docx").write_bytes(b"PK\x03\x04 non e uno zip")
    documents.export(tmp_path, "a.pdf", "# Uno\n\ntesto\n", suffix=".pdf")
    writer = PdfWriter(clone_from=PdfReader(tmp_path / "a.pdf"))
    writer.encrypt("segreta")
    writer.write(tmp_path / "chiuso.pdf")
    broken, locked = _read(tmp_path, "rotto.docx"), _read(tmp_path, "chiuso.pdf")
    assert not broken.ok and "rotto.docx" in broken.output
    assert not locked.ok and "password" in locked.output


def test_a_changed_document_is_read_again(tmp_path: Path) -> None:
    for word in ("primo", "secondo testo"):
        doc = docx.Document()
        doc.add_paragraph(word)
        doc.save(tmp_path / "a.docx")
        assert _read(tmp_path, "a.docx").output == word


def test_grep_finds_words_inside_documents(tmp_path: Path) -> None:
    _contract(tmp_path / "contratto.docx")
    (tmp_path / "nota.txt").write_text("il contratto scade presto\n", encoding="utf-8")
    out = execute_workspace_tool("grep", {"pattern": "scade"}, workspace=tmp_path).output
    assert "nota.txt:1:" in out and "contratto.docx:" in out and "31/03/2027" in out
    only = execute_workspace_tool("grep", {"pattern": "scade", "glob": "*.docx"}, workspace=tmp_path).output
    assert "nota.txt" not in only and "contratto.docx" in only


def test_other_binary_files_are_still_refused(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("a.txt", "x")
    (tmp_path / "archivio.zip").write_bytes(buffer.getvalue())
    res = _read(tmp_path, "archivio.zip")
    assert not res.ok and "binario" in res.output


def test_a_document_too_big_to_unpack_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(document_reader, "MAX_UNPACKED_BYTES", 1000)
    with zipfile.ZipFile(tmp_path / "bomba.docx", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", "<a>" + " " * 50_000 + "</a>")
    assert not _read(tmp_path, "bomba.docx").ok
