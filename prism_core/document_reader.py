"""The text of the documents people keep in a project: PDF, Word, Excel, PowerPoint, OpenDocument, EPUB and RTF."""

from __future__ import annotations

import base64
import datetime
import html
import io
import re
import threading
import zipfile
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Iterator
from xml.etree import ElementTree as ET

MAX_UNPACKED_BYTES = 300 * 1024 * 1024
MAX_SHEET_ROWS = 20_000
MAX_SHEET_COLUMNS = 200
PAGE_IMAGES = 3  # pages of a scan shown together
PAGE_EDGE = 1600
MAX_KEPT = 60


class UnreadableDocument(ValueError):
    """The document is damaged, locked or of a kind Prism cannot open."""


class ScannedDocument(UnreadableDocument):
    """A PDF made of pictures: it has no text to read."""


def _local(tag: Any) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _attr(node: ET.Element, name: str) -> str:
    return next((value for key, value in node.attrib.items() if _local(key) == name), "")


class _Package:
    """A document that is a zip of XML files."""

    def __init__(self, path: Path) -> None:
        self.zip = zipfile.ZipFile(path)
        if sum(info.file_size for info in self.zip.infolist()) > MAX_UNPACKED_BYTES:
            raise UnreadableDocument("una volta aperto occupa troppo spazio")
        self.names = self.zip.namelist()

    def xml(self, name: str) -> ET.Element:
        return ET.fromstring(self.zip.read(name))


def _row(cells: list[str]) -> str:
    return "| " + " | ".join(" ".join(cell.split()) for cell in cells) + " |"


# --- Word ---


def _word_text(node: ET.Element) -> str:
    kind = _local(node.tag)
    if kind == "t":
        return node.text or ""
    if kind in ("br", "cr"):
        return "\n"
    if kind == "tab":
        return "\t"
    if kind in ("Fallback", "del", "pPr", "rPr"):  # a second copy for old programs, removed text, formatting
        return ""
    return "".join(_word_text(child) for child in node)


def _word_blocks(node: ET.Element, styles: dict[str, str]) -> Iterator[str]:
    for child in node:
        kind = _local(child.tag)
        if kind == "p":
            text = _word_text(child).strip()
            if not text:
                continue
            props = {_local(p.tag): p for part in child if _local(part.tag) == "pPr" for p in part}
            style = styles.get(_attr(props["pStyle"], "val"), "") if "pStyle" in props else ""
            level = re.fullmatch(r"(?:heading|titolo) (\d)", style)
            if style == "title" or level:
                yield f"{'#' * (int(level[1]) if level else 1)} {text}"
            else:
                yield f"- {text}" if "numPr" in props or style.startswith("list ") else text
        elif kind == "tbl":
            rows = [r for r in child.iter() if _local(r.tag) == "tr"]
            yield "\n".join(_row([_word_text_of_cell(c) for c in row if _local(c.tag) == "tc"]) for row in rows)
        elif kind in ("sdt", "sdtContent", "ins", "customXml", "smartTag"):
            yield from _word_blocks(child, styles)


def _word_text_of_cell(cell: ET.Element) -> str:
    return " ".join(filter(None, (_word_text(p).strip() for p in cell.iter() if _local(p.tag) == "p")))


def _word(path: Path) -> str:
    pack = _Package(path)
    styles: dict[str, str] = {}
    if "word/styles.xml" in pack.names:
        for style in pack.xml("word/styles.xml"):
            name = next((_attr(n, "val") for n in style if _local(n.tag) == "name"), "")
            styles[_attr(style, "styleId")] = name.lower()
    body = next(iter(pack.xml("word/document.xml")))
    parts = list(_word_blocks(body, styles))
    for notes in ("word/footnotes.xml", "word/endnotes.xml"):
        if notes in pack.names:
            found = [_word_text(note).strip() for note in pack.xml(notes) if not _attr(note, "type")]
            parts += [f"[Nota] {text}" for text in found if text]
    return "\n\n".join(parts)


# --- PowerPoint ---


def _slide_text(node: ET.Element) -> Iterator[str]:
    kind = _local(node.tag)
    if kind == "tbl":
        for row in (r for r in node if _local(r.tag) == "tr"):
            yield _row([" ".join(_slide_text(cell)) for cell in row if _local(cell.tag) == "tc"])
    elif kind == "p":
        text = "".join(t.text or "" if _local(t.tag) == "t" else "\n" if _local(t.tag) == "br" else "" for t in node.iter()).strip()
        if text:
            yield text
    elif kind != "Fallback":
        for child in node:
            yield from _slide_text(child)


def _links(pack: _Package, part: str) -> dict[str, tuple[str, str]]:
    folder, name = part.rsplit("/", 1)
    rels = f"{folder}/_rels/{name}.rels"
    if rels not in pack.names:
        return {}
    found = {}
    for link in pack.xml(rels):
        target = link.get("Target", "")
        steps = [] if target.startswith("/") else folder.split("/")
        for step in target.strip("/").split("/"):
            if step == "..":
                steps = steps[:-1]
            else:
                steps.append(step)
        found[link.get("Id", "")] = ("/".join(steps), link.get("Type", ""))
    return found


def _slides(path: Path) -> str:
    pack = _Package(path)
    links = _links(pack, "ppt/presentation.xml")
    order = [links.get(next((v for k, v in node.attrib.items() if k.startswith("{")), ""), ("", ""))[0]
             for node in pack.xml("ppt/presentation.xml").iter() if _local(node.tag) == "sldId"]
    out = []
    for number, slide in enumerate((name for name in order if name in pack.names), 1):
        lines = list(_slide_text(pack.xml(slide)))
        notes = next((target for target, kind in _links(pack, slide).values() if kind.endswith("/notesSlide")), "")
        if notes in pack.names:
            said = [text for text in _slide_text(pack.xml(notes)) if text != str(number) and not text.isdigit()]
            lines += [f"[Note del relatore] {' '.join(said)}"] if said else []
        out.append("\n".join([f"[Diapositiva {number}]", *lines]))
    return "\n\n".join(out)


# --- Excel ---


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime.datetime):
        return value.date().isoformat() if value.time() == datetime.time() else value.isoformat(" ", "minutes")
    if isinstance(value, bool):
        return "VERO" if value else "FALSO"
    if isinstance(value, float):
        return f"{value:.10g}"
    return " ".join(str(getattr(value, "text", value)).split())


def _sheet(path: Path) -> str:
    try:
        import openpyxl
        from openpyxl.utils import get_column_letter
    except ImportError:
        raise UnreadableDocument("manca la libreria openpyxl") from None
    with zipfile.ZipFile(path) as pack:
        if sum(info.file_size for info in pack.infolist()) > MAX_UNPACKED_BYTES:
            raise UnreadableDocument("una volta aperto occupa troppo spazio")
    values = openpyxl.load_workbook(path, data_only=True, read_only=True)
    formulas = openpyxl.load_workbook(path, read_only=True)
    out = []
    try:
        for sheet in values.worksheets:
            for page in (sheet, formulas[sheet.title]):
                page.reset_dimensions()  # some programs write a wrong size: read until the data ends
            rows, width, total = [], 0, 0
            both = zip(sheet.iter_rows(max_col=MAX_SHEET_COLUMNS, values_only=True), formulas[sheet.title].iter_rows(max_col=MAX_SHEET_COLUMNS, values_only=True))
            for number, (seen, written) in enumerate(both, 1):
                cells = []
                for value, source in zip(seen, written):
                    formula = getattr(source, "text", source)
                    if isinstance(formula, str) and formula.startswith("="):
                        cells.append(f"{formula} → {_cell(value)}" if value is not None else formula)
                    else:
                        cells.append(_cell(value))
                while cells and not cells[-1]:
                    cells.pop()
                if not cells:
                    continue
                total = number
                if len(rows) < MAX_SHEET_ROWS:
                    rows.append((number, cells))
                    width = max(width, len(cells))
            head = f"Foglio «{sheet.title}»" + (f" (A1:{get_column_letter(width)}{total})" if rows else " (vuoto)")
            hidden = " [nascosto]" if sheet.sheet_state != "visible" else ""
            lines = [f"## {head}{hidden}"]
            if rows:
                lines.append(" | ".join(["riga", *(get_column_letter(i + 1) for i in range(width))]))
            lines += [" | ".join([str(number), *cells]) for number, cells in rows]
            if total > MAX_SHEET_ROWS:
                lines.append(f"[... altre righe fino alla {total}: per dati così grandi usa run_python con openpyxl]")
            out.append("\n".join(lines))
    finally:
        values.close()
        formulas.close()
    return "\n\n".join(out)


# --- OpenDocument, EPUB, RTF ---


def _open_text(node: ET.Element) -> str:
    text = node.text or ""
    for child in node:
        kind = _local(child.tag)
        text += {"s": " " * int(_attr(child, "c") or 1), "tab": "\t", "line-break": "\n"}.get(kind) or _open_text(child)
        text += child.tail or ""
    return text


def _open_blocks(node: ET.Element) -> Iterator[str]:
    for child in node:
        kind = _local(child.tag)
        if kind in ("p", "h"):
            text = _open_text(child).strip()
            if text:
                yield f"{'#' * int(_attr(child, 'outline-level') or 1)} {text}" if kind == "h" else text
        elif kind == "table":
            rows = []
            for row in (r for r in child.iter() if _local(r.tag) == "table-row"):
                cells: list[str] = []
                for cell in (c for c in row if _local(c.tag) in ("table-cell", "covered-table-cell")):
                    text = " ".join(filter(None, (_open_text(p).strip() for p in cell if _local(p.tag) in ("p", "h"))))
                    formula = _attr(cell, "formula").removeprefix("of:")
                    text = f"{formula} → {text}" if formula else text
                    cells += [text] * min(int(_attr(cell, "number-columns-repeated") or 1), 50 if text else MAX_SHEET_COLUMNS)
                while cells and not cells[-1]:
                    cells.pop()
                if cells:
                    rows.append(_row(cells))
            name = _attr(child, "name")
            if rows:
                yield "\n".join([f"## Tabella «{name}»", *rows] if name else rows)
        else:
            yield from _open_blocks(child)


def _open_document(path: Path) -> str:
    return "\n\n".join(_open_blocks(_Package(path).xml("content.xml")))


def _book(path: Path) -> str:
    pack = _Package(path)
    out = []
    for name in (n for n in pack.names if n.lower().endswith((".xhtml", ".html", ".htm"))):
        page = pack.zip.read(name).decode("utf-8", "replace")
        page = re.sub(r"(?is)<(head|style|script)\b.*?</\1>", " ", page)
        page = re.sub(r"(?i)</(?:p|div|h\d|li|tr)>|<br\s*/?>", "\n", page)
        lines = (" ".join(line.split()) for line in html.unescape(re.sub(r"<[^>]+>", " ", page)).splitlines())
        out.append("\n".join(filter(None, lines)))
    return "\n\n".join(filter(None, out))


_RTF_RE = re.compile(rb"\\([a-z]{1,32})(-?\d{1,10})? ?|\\'([0-9a-fA-F]{2})|\\([^a-zA-Z])|([{}])|[\r\n]+|([^\\{}\r\n]+)")
_RTF_HIDDEN = {b"fonttbl", b"colortbl", b"stylesheet", b"info", b"pict", b"object", b"themedata", b"datastore", b"listtable", b"listoverridetable", b"generator"}


def _rtf(path: Path) -> str:
    out: list[str] = []
    hidden, stack, skip = False, [], 0
    for match in _RTF_RE.finditer(path.read_bytes()):
        word, number, code, symbol, brace, text = match.groups()
        if brace == b"{":
            stack.append(hidden)
        elif brace == b"}":
            hidden = stack.pop() if stack else False
        elif symbol == b"*" or word in _RTF_HIDDEN:
            hidden = True
        elif hidden:
            continue
        elif word == b"u" and number:
            out.append(chr(int(number) % 65536))
            skip = 1
        elif word in (b"par", b"line", b"row"):
            out.append("\n")
        elif word in (b"tab", b"cell"):
            out.append("\t")
        elif code or text or symbol:
            piece = bytes([int(code, 16)]).decode("cp1252", "replace") if code else (text or symbol).decode("cp1252", "replace")
            out.append(piece[skip:].replace("~", " ") if symbol else piece[skip:])
            skip = 0
    return re.sub(r"\n{3,}", "\n\n", "".join(out)).strip()


# --- PDF ---


def _open_pdf(path: Path) -> Any:
    try:
        import pypdf
    except ImportError:
        raise UnreadableDocument("manca la libreria pypdf") from None
    pdf = pypdf.PdfReader(path)
    if pdf.is_encrypted and not pdf.decrypt(""):
        raise UnreadableDocument("è protetto da password")
    return pdf


def _pdf(path: Path) -> str:
    pages = []
    for number, page in enumerate(_open_pdf(path).pages, 1):
        text = "\n".join(line.rstrip() for line in (page.extract_text() or "").splitlines()).strip()
        if text:
            pages.append(f"[Pagina {number}]\n{text}")
    if not pages:
        raise ScannedDocument("è una scansione: contiene solo immagini, senza testo")
    return "\n\n".join(pages)


def page_images(path: Path, first: int = 1) -> tuple[list[tuple[int, str]], int]:
    """The pictures of some pages of a scan, and how many pages it has."""
    pdf = _open_pdf(path)
    total = len(pdf.pages)
    shown = []
    for number in range(max(1, first), min(total, max(1, first) + PAGE_IMAGES - 1) + 1):
        pictures = [picture.image for picture in pdf.pages[number - 1].images if picture.image is not None]
        if not pictures:
            continue
        page = max(pictures, key=lambda image: image.width * image.height).convert("RGB")
        page.thumbnail((PAGE_EDGE, PAGE_EDGE))
        data = io.BytesIO()
        page.save(data, "JPEG", quality=85)
        shown.append((number, f"data:image/jpeg;base64,{base64.b64encode(data.getvalue()).decode('ascii')}"))
    return shown, total


_READERS: dict[str, Callable[[Path], str]] = {
    ".pdf": _pdf, ".docx": _word, ".docm": _word, ".xlsx": _sheet, ".xlsm": _sheet, ".pptx": _slides, ".pptm": _slides,
    ".odt": _open_document, ".ods": _open_document, ".odp": _open_document, ".epub": _book, ".rtf": _rtf,
}
_kept: OrderedDict[tuple[str, int, int], str | UnreadableDocument] = OrderedDict()
_lock = threading.Lock()


def is_document(path: Path) -> bool:
    return path.suffix.lower() in _READERS


def text_of(path: Path) -> str:
    """The whole text. It is kept until the file changes, because long documents are read in several parts."""
    info = path.stat()
    key = (str(path), info.st_mtime_ns, info.st_size)
    with _lock:
        found = _kept.get(key)
    if found is None:
        try:
            found = _READERS[path.suffix.lower()](path)
        except UnreadableDocument as exc:
            found = exc
        except Exception as exc:  # every library has its own errors for a damaged file
            found = UnreadableDocument(f"è danneggiato o non è un vero file {path.suffix.lower()} ({type(exc).__name__})")
        with _lock:
            _kept[key] = found
            while len(_kept) > MAX_KEPT:
                _kept.popitem(last=False)
    if isinstance(found, UnreadableDocument):
        raise type(found)(f"Non riesco a leggere '{path.name}': {found}.")
    return found
