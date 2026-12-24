"""Word documents (.docx) written natively from Markdown: cover, clickable index, page numbers, real lists and tables.

A .docx is a zip of XML files, so nothing has to be installed.
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import datetime, timezone
from typing import Iterable
from xml.sax.saxutils import escape, quoteattr

from .markdown_blocks import Block, blocks, column_widths, plain, spans

NAVY, TEAL, MUTED, RULE = "0F2A44", "0E7C7B", "667482", "D1DAE3"
CODE_FILL, NOTE_FILL, ROW_FILL = "F1F5F9", "EEF7F7", "F7F9FC"
TEXT_WIDTH = 9638  # A4 minus 2 cm margins, in twentieths of a point
INDEX_FROM = 4  # headings: a shorter document needs neither cover nor index

_NS = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
)
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_NOT_XML_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_INDEX_TITLE_RE = re.compile(r"(?:\d+[.)]?\s*)?(?:indice|sommario|contenuti|table of contents|contents|index)", re.IGNORECASE)


def _t(text: str) -> str:
    return escape(_NOT_XML_RE.sub("", text))


def _run(text: str, props: str = "") -> str:
    body = "<w:br/>".join(f'<w:t xml:space="preserve">{_t(part)}</w:t>' for part in text.split("\n"))
    return f"<w:r>{f'<w:rPr>{props}</w:rPr>' if props else ''}{body}</w:r>"


def _paragraph(runs: str, style: str = "", props: str = "") -> str:
    head = (f'<w:pStyle w:val="{style}"/>' if style else "") + props
    return f"<w:p>{f'<w:pPr>{head}</w:pPr>' if head else ''}{runs}</w:p>"


def _field(code: str) -> str:
    return (
        f'<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> {code} </w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>1</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>'
    )


_PAGE_BREAK = '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'


class _Writer:
    def __init__(self) -> None:
        self.links: list[str] = []
        self.lists: list[int] = []  # the first number of each numbered list

    def inline(self, text: str, props: str = "") -> str:
        out = ""
        for s in spans(text):
            look = props + ("<w:b/>" if s.bold else "") + ("<w:i/>" if s.italic else "")
            if s.code:
                look = f'<w:rStyle w:val="CodeText"/>{look}'
            if re.match(r"(?:https?|mailto):", s.href):
                if s.href not in self.links:
                    self.links.append(s.href)
                link = f'<w:color w:val="{TEAL}"/><w:u w:val="single"/>'
                out += f'<w:hyperlink r:id="link{self.links.index(s.href)}">{_run(s.text, look + link)}</w:hyperlink>'
            else:
                out += _run(s.text, look)
        return out

    def item(self, block: Block, first: bool) -> str:
        text = block.text
        box = re.match(r"\[([ xX])\]\s+", text)
        if box:
            text = ("\u2610 " if box[1] == " " else "\u2611 ") + text[box.end():]
        level = min(block.level, 3)
        if block.marker == "\u2022":
            number = 1
        else:
            if first:
                self.lists.append(int(block.marker.rstrip(".")))
            number = 1 + len(self.lists)
        mark = "" if box else f'<w:numPr><w:ilvl w:val="{level}"/><w:numId w:val="{number}"/></w:numPr>'
        indent = f'<w:ind w:left="{360 * (level + 1)}"/>' if box else ""
        return _paragraph(self.inline(text), "ListParagraph", mark + indent)

    def table(self, rows: list[list[str]]) -> str:
        widths = [int(w) for w in column_widths([[plain(cell) for cell in row] for row in rows], TEXT_WIDTH, 105, 220)]
        out = (
            '<w:tbl><w:tblPr><w:tblStyle w:val="PrismTable"/>' f'<w:tblW w:w="{sum(widths)}" w:type="dxa"/><w:tblLayout w:type="fixed"/></w:tblPr>'
            f'<w:tblGrid>{"".join(f"""<w:gridCol w:w="{w}"/>""" for w in widths)}</w:tblGrid>'
        )
        for index, row in enumerate(rows):
            fill = NAVY if index == 0 else ROW_FILL if index % 2 == 0 else ""
            out += f'<w:tr><w:trPr><w:cantSplit/>{"<w:tblHeader/>" if index == 0 else ""}</w:trPr>'
            for width, cell in zip(widths, row):
                shade = f'<w:shd w:val="clear" w:color="auto" w:fill="{fill}"/>' if fill else ""
                look = '<w:b/><w:color w:val="FFFFFF"/>' if index == 0 else ""
                out += f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/>{shade}</w:tcPr>{_paragraph(self.inline(cell, look), "TableText")}</w:tc>'
            out += "</w:tr>"
        return out + "</w:tbl>" + _paragraph("", "TableText")


def _without_written_index(content: list[Block]) -> list[Block]:
    """Drop an index typed by the model (a heading followed only by a list): the real one replaces it."""
    kept: list[Block] = []
    i = 0
    while i < len(content):
        block = content[i]
        end = next((k for k in range(i + 1, len(content)) if content[k].kind == "heading"), len(content))
        inside = [b.kind for b in content[i + 1 : end] if b.kind not in ("space", "rule")]
        if block.kind == "heading" and _INDEX_TITLE_RE.fullmatch(plain(block.text).strip(" :")) and inside and set(inside) == {"item"}:
            i = end
            continue
        kept.append(block)
        i += 1
    return kept


def _index(headings: list[Block]) -> str:
    """Links to the headings. Not Word's own index field: other programs show that one empty until it is updated."""
    top = min(h.level for h in headings)
    return _paragraph(_run("Indice"), "IndexTitle") + "".join(
        _paragraph(f'<w:hyperlink w:anchor="_Toc{n}">{_run(plain(h.text))}</w:hyperlink>', f"TOC{h.level - top + 1}")
        for n, h in enumerate(headings) if h.level - top < 3
    )


def _body(title: str, subtitle: str, content: list[Block], writer: _Writer) -> str:
    headings = [b for b in content if b.kind == "heading"]
    long = len(headings) >= INDEX_FROM
    top = min((h.level for h in headings), default=1)
    out = _paragraph(_run(title), "Title") + (_paragraph(_run(subtitle), "Subtitle") if subtitle else "")
    if long:
        out += _PAGE_BREAK + _index(headings) + _PAGE_BREAK
    number, numbering = 0, False
    for block in content:
        if block.kind == "space":
            continue
        first = not numbering
        numbering = block.kind == "item" and (block.marker != "\u2022" or numbering)
        if block.kind == "heading":
            mark = f'<w:bookmarkStart w:id="{number}" w:name="_Toc{number}"/>{writer.inline(block.text)}<w:bookmarkEnd w:id="{number}"/>'
            out += _paragraph(mark, f"Heading{min(block.level - top + 1, 4)}")
            number += 1
        elif block.kind == "item":
            out += writer.item(block, first)
        elif block.kind == "table":
            out += writer.table(block.rows)
        elif block.kind == "code":
            out += _paragraph(_run("\n".join(line.replace("\t", "    ").rstrip() for line in block.lines)), "CodeBlock")
        elif block.kind == "quote":
            out += "".join(_paragraph(writer.inline(line), "Note") for line in block.lines if line)
        elif block.kind == "rule":
            out += _paragraph("", props=f'<w:pBdr><w:bottom w:val="single" w:sz="6" w:space="1" w:color="{RULE}"/></w:pBdr>')
        else:
            out += _paragraph(writer.inline(block.text))
    return out


def _style(name: str, label: str, para: str = "", run: str = "", based: str = "Normal", following: str = "") -> str:
    return (
        f'<w:style w:type="paragraph" w:styleId="{name}"><w:name w:val="{label}"/><w:basedOn w:val="{based}"/>'
        f'{f"""<w:next w:val="{following}"/>""" if following else ""}<w:qFormat/><w:pPr>{para}</w:pPr><w:rPr>{run}</w:rPr></w:style>'
    )


def _styles() -> str:
    def look(size: int, color: str = "", bold: bool = False) -> str:
        return ("<w:b/>" if bold else "") + (f'<w:color w:val="{color}"/>' if color else "") + f'<w:sz w:val="{size}"/>'

    def box(fill: str, line: str) -> str:
        return f'<w:pBdr><w:left w:val="single" w:sz="18" w:space="8" w:color="{line}"/></w:pBdr><w:shd w:val="clear" w:color="auto" w:fill="{fill}"/>'

    heads = "".join(
        _style(f"Heading{n}", f"heading {n}", f'<w:keepNext/><w:keepLines/><w:spacing w:before="{before}" w:after="100"/><w:outlineLvl w:val="{n - 1}"/>',
               look(size, color, True), following="Normal")
        for n, size, before, color in ((1, 32, 360, NAVY), (2, 26, 280, TEAL), (3, 23, 220, NAVY), (4, 21, 180, MUTED))
    )
    index = "".join(_style(f"TOC{n}", f"toc {n}", f'<w:spacing w:after="60"/><w:ind w:left="{(n - 1) * 300}"/>') for n in (1, 2, 3))
    edges = "".join(f'<w:{e} w:val="single" w:sz="4" w:space="0" w:color="{RULE}"/>' for e in ("top", "left", "bottom", "right", "insideH", "insideV"))
    return (
        f"{_XML}<w:styles {_NS}><w:docDefaults><w:rPrDefault><w:rPr>"
        '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Calibri" w:cs="Calibri"/><w:sz w:val="22"/><w:lang w:val="it-IT"/>'
        '</w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="269" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>'
        '<w:style w:type="table" w:default="1" w:styleId="TableNormal"><w:name w:val="Normal Table"/><w:tblPr><w:tblInd w:w="0" w:type="dxa"/></w:tblPr></w:style>'
        '<w:style w:type="table" w:styleId="PrismTable"><w:name w:val="Prism Table"/><w:basedOn w:val="TableNormal"/>'
        f'<w:tblPr><w:tblBorders>{edges}</w:tblBorders><w:tblCellMar><w:top w:w="50" w:type="dxa"/><w:left w:w="100" w:type="dxa"/>'
        '<w:bottom w:w="50" w:type="dxa"/><w:right w:w="100" w:type="dxa"/></w:tblCellMar></w:tblPr></w:style>'
        + _style("Title", "Title", '<w:spacing w:before="240" w:after="160"/>', look(52, NAVY, True), following="Normal")
        + _style("Subtitle", "Subtitle", '<w:spacing w:after="240"/>', look(26, MUTED), following="Normal")
        + heads + index
        + _style("IndexTitle", "Index Title", '<w:spacing w:after="160"/>', look(32, NAVY, True))
        + _style("ListParagraph", "List Paragraph", '<w:spacing w:after="60"/>')
        + _style("TableText", "Table Text", '<w:spacing w:after="0" w:line="240" w:lineRule="auto"/>', look(19))
        + _style("Note", "Note", box(NOTE_FILL, TEAL) + '<w:ind w:left="200"/>', "<w:i/>" + look(21, NAVY))
        + _style("CodeBlock", "Code Block", box(CODE_FILL, TEAL) + '<w:spacing w:line="240" w:lineRule="auto"/><w:ind w:left="200"/>',
                 '<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/><w:noProof/>' + look(18))
        + _style("Header", "header", '<w:spacing w:after="0"/>', look(17, MUTED)) + _style("Footer", "footer", '<w:spacing w:after="0"/><w:jc w:val="right"/>', look(17, MUTED))
        + '<w:style w:type="character" w:styleId="CodeText"><w:name w:val="Code Text"/><w:rPr>'
        '<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/><w:noProof/></w:rPr></w:style></w:styles>'
    )


def _numbering(lists: list[int]) -> str:
    def levels(ordered: bool) -> str:
        return "".join(
            f'<w:lvl w:ilvl="{n}"><w:start w:val="1"/><w:numFmt w:val="{"decimal" if ordered else "bullet"}"/>'
            f'<w:lvlText w:val="{f"%{n + 1}." if ordered else ("•", "◦", "▪", "•")[n]}"/><w:lvlJc w:val="left"/>'
            f'<w:pPr><w:ind w:left="{360 * (n + 1)}" w:hanging="360"/></w:pPr></w:lvl>'
            for n in range(4)
        )

    numbered = "".join(
        f'<w:num w:numId="{n + 2}"><w:abstractNumId w:val="1"/><w:lvlOverride w:ilvl="0"><w:startOverride w:val="{first}"/></w:lvlOverride></w:num>'
        for n, first in enumerate(lists)
    )
    return (
        f'{_XML}<w:numbering {_NS}><w:abstractNum w:abstractNumId="0">{levels(False)}</w:abstractNum>'
        f'<w:abstractNum w:abstractNumId="1">{levels(True)}</w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>{numbered}</w:numbering>'
    )


def _relations(items: Iterable[tuple[str, str, str, str]]) -> str:
    rows = "".join(f'<Relationship Id="{i}" Type="{t}" Target={quoteattr(_NOT_XML_RE.sub("", target))}{mode}/>' for i, t, target, mode in items)
    return f'{_XML}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{rows}</Relationships>'


def render_docx(title: str, markdown: str, subtitle: str = "") -> bytes:
    """The bytes of a .docx file. `title` goes on the cover; the same text as first heading is not repeated."""
    content = list(blocks(markdown))
    first = next((b for b in content if b.kind == "heading"), None)
    if first and first.level == 1 and plain(first.text).strip().lower() == title.strip().lower():
        content.remove(first)
    trimmed = _without_written_index(content)
    if sum(b.kind == "heading" for b in trimmed) >= INDEX_FROM:
        content = trimmed
    writer = _Writer()
    body = _body(title, subtitle, content, writer)
    page = (
        '<w:sectPr><w:headerReference w:type="default" r:id="header"/><w:footerReference w:type="default" r:id="footer"/>'
        '<w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1300" w:right="1134" w:bottom="1134" w:left="1134" w:header="600" w:footer="500" w:gutter="0"/></w:sectPr>'
    )
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    kind = "application/vnd.openxmlformats-officedocument.wordprocessingml"
    parts = {
        "[Content_Types].xml": (
            f'{_XML}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/word/document.xml" ContentType="{kind}.document.main+xml"/>'
            + "".join(f'<Override PartName="/word/{n}.xml" ContentType="{kind}.{t}+xml"/>' for n, t in (("styles", "styles"), ("numbering", "numbering"), ("header1", "header"), ("footer1", "footer")))
            + '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>'
        ),
        "_rels/.rels": _relations((
            ("document", f"{_REL}/officeDocument", "word/document.xml", ""),
            ("core", "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties", "docProps/core.xml", ""),
        )),
        "docProps/core.xml": (
            f'{_XML}<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f'<dc:title>{_t(title)}</dc:title><dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created></cp:coreProperties>'
        ),
        "word/document.xml": f"{_XML}<w:document {_NS}><w:body>{body}{page}</w:body></w:document>",
        "word/styles.xml": _styles(),
        "word/numbering.xml": _numbering(writer.lists),
        "word/header1.xml": f"{_XML}<w:hdr {_NS}>{_paragraph(_run(title), 'Header')}</w:hdr>",
        "word/footer1.xml": f"{_XML}<w:ftr {_NS}>{_paragraph(_run('Pagina ') + _field('PAGE') + _run(' di ') + _field('NUMPAGES'), 'Footer')}</w:ftr>",
        "word/_rels/document.xml.rels": _relations((
            ("styles", f"{_REL}/styles", "styles.xml", ""), ("numbering", f"{_REL}/numbering", "numbering.xml", ""),
            ("header", f"{_REL}/header", "header1.xml", ""), ("footer", f"{_REL}/footer", "footer1.xml", ""),
            *((f"link{i}", f"{_REL}/hyperlink", url, ' TargetMode="External"') for i, url in enumerate(writer.links)),
        )),
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in parts.items():
            z.writestr(name, text.encode("utf-8"))
    return out.getvalue()
