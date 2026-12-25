"""Pure-Python Enterprise A4 Markdown-to-PDF renderer (zero external dependencies).

Generates valid multi-page PDF 1.4 documents using Standard 14 Type1 fonts
(Helvetica, Helvetica-Bold, Courier, Courier-Bold, Helvetica-Oblique) so PDF
export works identically on Windows, macOS Apple Silicon, and Linux without
requiring third-party packages or OS-specific font paths.
"""

from __future__ import annotations

import datetime
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .markdown_blocks import Block, blocks, column_widths, plain

# A4 geometry in PostScript points (1 pt = 1/72 in)
PAGE_W = 595.28
PAGE_H = 841.89
MARGIN_L = 48.0
MARGIN_R = 48.0
CONTENT_W = PAGE_W - MARGIN_L - MARGIN_R  # 499.28 pt
TOP_Y = PAGE_H - 58.0
BOTTOM_Y = 56.0
CELL_X, CELL_Y, CELL_LINE = 5.0, 4.5, 12.2

# Enterprise color palette (RGB 0..1)
COL_NAVY = (0.059, 0.165, 0.267)      # #0F2A44
COL_TEAL = (0.055, 0.486, 0.482)      # #0E7C7B
COL_SLATE = (0.145, 0.180, 0.220)     # #252E38
COL_MUTED = (0.400, 0.455, 0.510)     # #667482
COL_RULE = (0.820, 0.855, 0.890)      # #D1DAE3
COL_CODE_BG = (0.945, 0.961, 0.976)   # #F1F5F9
COL_CALLOUT_BG = (0.933, 0.969, 0.969)  # #EEF7F7
COL_ROW_ALT = (0.969, 0.976, 0.988)   # #F7F9FC
COL_WHITE = (1.0, 1.0, 1.0)

# Prompt intent detection (Italian + English)
_PDF_WORD_RE = re.compile(r"\bpdf\b|\.pdf\b", re.IGNORECASE)
_PDF_VERB_RE = re.compile(
    r"\b(?:(?:scrivi|crea|genera|realizza|produci|prepara|redigi|stendi|compila|esporta|salva|converti|trasforma|metti)(?:mi|ci|lo|la|li|le|mel[oaie])?|"
    r"scrivere|creare|generare|realizzare|produrre|preparare|redigere|stendere|compilare|esportare|"
    r"salvare|convertire|trasformare|mettere|fai|fare|fammi|fammel[oaie]|facci|documento|guida|manuale|"
    r"report|relazione|whitepaper|playbook|runbook|write|create|generate|export|save|make|"
    r"build|produce|prepare|convert|document|guide|manual)\b",
    re.IGNORECASE,
)
_SAVE_PDF_RE = re.compile(r"<!--\s*SAVE_PDF:\s*([^\r\n>]+?)\s*-->", re.IGNORECASE)
_HEADING_RE = re.compile(r"^[ \t]*#[ \t]+(.+)$", re.MULTILINE)
_REFUSAL_RE = re.compile(
    r"\b(?:non posso|non sono in grado|non ho accesso|impossibile creare|impossibile generare|"
    r"cannot create|can't create|cannot generate|can't generate|as an ai|come modello linguistico)\b",
    re.IGNORECASE,
)

# Unicode -> WinAnsi safe transliteration for common technical/diagram symbols
_UNICODE_MAP = {
    "\u2018": "\x91",
    "\u2019": "\x92",
    "\u201C": "\x93",
    "\u201D": "\x94",
    "\u2022": "\x95",
    "\u2013": "\x96",
    "\u2014": "\x97",
    "\u2026": "\x85",
    "\u20AC": "\x80",
    "\u2192": "->",
    "\u2190": "<-",
    "\u2194": "<->",
    "\u21D2": "=>",
    "\u21D0": "<=",
    "\u2264": "<=",
    "\u2265": ">=",
    "\u2260": "!=",
    "\u2248": "~=",
    "\u00D7": "x",
    "\u2713": "[OK]",
    "\u2714": "[OK]",
    "\u2705": "[OK]",
    "\u2717": "[X]",
    "\u2718": "[X]",
    "\u274C": "[X]",
    "\u26A0": "[!]",
    "\u2500": "-",
    "\u2501": "-",
    "\u2502": "|",
    "\u2503": "|",
    "\u250C": "+",
    "\u2510": "+",
    "\u2514": "+",
    "\u2518": "+",
    "\u251C": "+",
    "\u2524": "+",
    "\u252C": "+",
    "\u2534": "+",
    "\u253C": "+",
    "\u2550": "=",
    "\u2551": "|",
    "\u00A0": " ",
    "\t": "    ",
}


def prompt_requests_pdf(prompt: str) -> bool:
    """Return True when the user prompt explicitly asks to write/create/export a PDF."""
    text = (prompt or "").strip()
    if not text:
        return False
    return bool(_PDF_WORD_RE.search(text) and _PDF_VERB_RE.search(text))


def looks_like_pdf_refusal(text: str) -> bool:
    """Return True if a short assistant message appears to refuse PDF creation."""
    stripped = (text or "").strip()
    return len(stripped) < 420 and bool(_REFUSAL_RE.search(stripped))


def extract_save_pdf_directive(text: str) -> tuple[str | None, str]:
    """Extract `<!-- SAVE_PDF: filename.pdf -->` from text and return (filename, clean_text)."""
    m = _SAVE_PDF_RE.search(text or "")
    if not m:
        return None, (text or "").strip()
    raw_name = m.group(1).strip().strip("\"'`")
    clean = _SAVE_PDF_RE.sub("", text or "").strip()
    if raw_name and not raw_name.lower().endswith((".pdf", ".docx")):
        raw_name += ".pdf"
    return (raw_name or None), clean


def extract_markdown_title(markdown_text: str, fallback: str = "Documento Tecnico Enterprise") -> str:
    """Extract the first H1 heading from Markdown, stripping inline formatting."""
    m = _HEADING_RE.search(markdown_text or "")
    if not m:
        return fallback
    title = strip_markdown_inline(m.group(1)).strip()
    return title or fallback


def slug_pdf_filename(markdown_text: str, prompt: str = "") -> str:
    """Build a clean filesystem-safe `.pdf` filename from Markdown title or prompt."""
    candidate = extract_markdown_title(markdown_text, fallback="")
    if not candidate:
        candidate = re.sub(
            r"\b(?:scrivi|crea|genera|produci|prepara|redigi|esporta|salva|un|una|il|la|lo|in|di|da|su|come|documento|enterprise|pdf|write|create|generate|a|an|the|about|how|to)\b",
            " ",
            prompt or "",
            flags=re.IGNORECASE,
        )
    norm = unicodedata.normalize("NFKD", candidate).encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", norm).strip("-")[:56].rstrip("-")
    return f"{slug or 'documento-enterprise'}.pdf"


def strip_markdown_inline(text: str) -> str:
    """Remove Markdown inline markers while keeping readable text; `code` is kept exactly as written."""
    return plain(text)


def asks_to_write(text: str) -> bool:
    return bool(_PDF_VERB_RE.search(text))


def _pdf_escape_winansi(text: str) -> bytes:
    """Encode Unicode text into PDF literal-string WinAnsi bytes safely."""
    out = bytearray()
    for ch in text:
        mapped = _UNICODE_MAP.get(ch)
        if mapped is not None:
            for mch in mapped:
                b = ord(mch)
                if b in (0x5C, 0x28, 0x29):
                    out.append(0x5C)
                out.append(b)
            continue
        code = ord(ch)
        if 0x20 <= code <= 0x7E or 0xA0 <= code <= 0xFF:
            b = code
        else:
            # Transliterate remaining Latin diacritics (e.g., č -> c) or drop emojis cleanly
            decomposed = unicodedata.normalize("NFKD", ch).encode("ascii", "ignore")
            for db in decomposed:
                if 0x20 <= db <= 0x7E:
                    if db in (0x5C, 0x28, 0x29):
                        out.append(0x5C)
                    out.append(db)
            continue
        if b in (0x5C, 0x28, 0x29):
            out.append(0x5C)
        out.append(b)
    return bytes(out)


# Widths of the characters from space to ~ in thousandths of the font size (Adobe metrics of the standard fonts).
_HELVETICA = (
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
    1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
    333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584,
)
_HELVETICA_BOLD = (
    278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611,
    975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556,
    333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611, 611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584,
)
_WIDE = {"\u2014": 1000, "\u2026": 1000}


def _text_width(text: str, font: str, size: float) -> float:
    """How wide a text is once printed, in points."""
    if font in ("F3", "F4"):
        return len(text) * size * 0.6
    table = _HELVETICA_BOLD if font == "F2" else _HELVETICA
    total = 0
    for char in text:
        if char in _WIDE:
            total += _WIDE[char]
            continue
        shown = _UNICODE_MAP.get(char, char)
        for one in shown if shown.isascii() else unicodedata.normalize("NFD", char)[0]:
            total += table[ord(one) - 32] if " " <= one <= "~" else 611
    return total * size / 1000


def _wrap_text(text: str, max_width_pt: float, font: str, size: float) -> list[str]:
    """Word-wrap proportional or monospace text to fit inside `max_width_pt`."""
    lines: list[str] = []
    current = ""
    for word in text.split():
        joined = f"{current} {word}" if current else word
        if _text_width(joined, font, size) <= max_width_pt:
            current = joined
            continue
        if current:
            lines.append(current)
        # Very long paths and names: broken after a separator when there is one
        while len(word) > 1 and _text_width(word, font, size) > max_width_pt:
            fit = next(n for n in range(len(word) - 1, 0, -1) if n == 1 or _text_width(word[:n], font, size) <= max_width_pt)
            cut = max((word.rfind(mark, 0, fit) + 1 for mark in "/\\_.-:=&?,"), default=0)
            cut = cut if cut > fit // 2 else fit
            lines.append(word[:cut])
            word = word[cut:]
        current = word
    if current:
        lines.append(current)
    return lines or [""]


def _wrap_code_line(line: str, max_width_pt: float, size: float) -> list[str]:
    """Wrap a code line while preserving leading indentation."""
    expanded = line.replace("\t", "    ").rstrip("\r\n")
    max_chars = max(24, int(max_width_pt / max(1.0, size * 0.60)))
    if len(expanded) <= max_chars:
        return [expanded]
    indent_len = len(expanded) - len(expanded.lstrip(" "))
    cont_indent = " " * min(indent_len + 2, 8)
    out: list[str] = []
    remaining = expanded
    first = True
    while len(remaining) > max_chars:
        cut = remaining.rfind(" ", 0, max_chars)
        if cut <= (indent_len if first else len(cont_indent)) + 8:
            cut = max_chars
        out.append(remaining[:cut].rstrip())
        remaining = cont_indent + remaining[cut:].lstrip()
        first = False
    if remaining:
        out.append(remaining)
    return out


def _rgb_fill(col: tuple[float, float, float]) -> str:
    return f"{col[0]:.3f} {col[1]:.3f} {col[2]:.3f} rg"


def _rgb_stroke(col: tuple[float, float, float]) -> str:
    return f"{col[0]:.3f} {col[1]:.3f} {col[2]:.3f} RG"


@dataclass
class _PdfCanvas:
    title: str
    subtitle: str
    pages: list[bytearray]
    y: float

    def __init__(self, title: str, subtitle: str) -> None:
        self.title = title
        self.subtitle = subtitle
        self.pages = [bytearray()]
        self.y = PAGE_H - 42.0
        self._draw_cover_banner()

    @property
    def stream(self) -> bytearray:
        return self.pages[-1]

    def _emit_text(
        self,
        text: str,
        x: float,
        y: float,
        *,
        font: str = "F1",
        size: float = 10.2,
        color: tuple[float, float, float] = COL_SLATE,
    ) -> None:
        if not text:
            return
        cmd = f"BT /{font} {size:.1f} Tf {_rgb_fill(color)} 1 0 0 1 {x:.2f} {y:.2f} Tm (".encode("ascii")
        self.stream.extend(cmd)
        self.stream.extend(_pdf_escape_winansi(text))
        self.stream.extend(b") Tj ET\n")

    def _emit_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        *,
        fill: tuple[float, float, float] | None = None,
        stroke: tuple[float, float, float] | None = None,
        line_w: float = 0.5,
    ) -> None:
        parts: list[str] = ["q"]
        if fill is not None:
            parts.append(_rgb_fill(fill))
        if stroke is not None:
            parts.append(_rgb_stroke(stroke))
            parts.append(f"{line_w:.2f} w")
        op = "B" if (fill is not None and stroke is not None) else ("f" if fill is not None else "S")
        parts.append(f"{x:.2f} {y:.2f} {w:.2f} {h:.2f} re {op} Q\n")
        self.stream.extend(" ".join(parts).encode("ascii"))

    def _emit_line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        *,
        color: tuple[float, float, float] = COL_RULE,
        line_w: float = 0.6,
    ) -> None:
        cmd = f"q {_rgb_stroke(color)} {line_w:.2f} w {x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S Q\n".encode("ascii")
        self.stream.extend(cmd)

    def _draw_cover_banner(self) -> None:
        title_lines = _wrap_text(self.title or "Documento Tecnico Enterprise", CONTENT_W - 28.0, "F2", 18.0)[:3]
        banner_h = 34.0 + len(title_lines) * 23.0 + (18.0 if self.subtitle else 12.0)
        banner_y = PAGE_H - 36.0 - banner_h
        # Deep navy banner + teal left stripe
        self._emit_rect(MARGIN_L, banner_y, CONTENT_W, banner_h, fill=COL_NAVY)
        self._emit_rect(MARGIN_L, banner_y, 6.0, banner_h, fill=COL_TEAL)
        # Eyebrow badge
        today = datetime.date.today().isoformat()
        self._emit_text(
            f"ENTERPRISE TECHNICAL DOCUMENTATION  |  {today}",
            MARGIN_L + 18.0,
            banner_y + banner_h - 19.0,
            font="F2",
            size=7.6,
            color=(0.56, 0.85, 0.85),
        )
        ty = banner_y + banner_h - 42.0
        for line in title_lines:
            self._emit_text(line, MARGIN_L + 18.0, ty, font="F2", size=17.5, color=COL_WHITE)
            ty -= 23.0
        if self.subtitle:
            sub = _wrap_text(self.subtitle, CONTENT_W - 28.0, "F1", 9.5)[0]
            self._emit_text(sub, MARGIN_L + 18.0, banner_y + 11.0, font="F1", size=9.4, color=(0.82, 0.88, 0.93))
        self.y = banner_y - 18.0

    def new_page(self) -> None:
        self.pages.append(bytearray())
        self.y = TOP_Y

    def ensure_space(self, height: float) -> None:
        if self.y - height < BOTTOM_Y and len(self.stream) > 0:
            self.new_page()

    def draw_h1(self, text: str, follow: float = 24.0) -> None:
        clean = strip_markdown_inline(text)
        lines = _wrap_text(clean, CONTENT_W - 14.0, "F2", 14.2)
        block_h = 12.0 + len(lines) * 19.0 + 6.0
        self.ensure_space(block_h + follow)
        self.y -= 10.0
        bar_top = self.y + 2.0
        bar_h = len(lines) * 19.0
        self._emit_rect(MARGIN_L, bar_top - bar_h, 3.5, bar_h, fill=COL_TEAL)
        for line in lines:
            self.y -= 14.5
            self._emit_text(line, MARGIN_L + 11.0, self.y, font="F2", size=14.2, color=COL_NAVY)
            self.y -= 4.5
        self.y -= 2.0
        self._emit_line(MARGIN_L, self.y, MARGIN_L + CONTENT_W, self.y, color=COL_RULE, line_w=0.7)
        self.y -= 8.0

    def draw_h2(self, text: str, follow: float = 24.0) -> None:
        clean = strip_markdown_inline(text)
        lines = _wrap_text(clean, CONTENT_W, "F2", 12.0)
        block_h = 10.0 + len(lines) * 16.5 + 4.0
        self.ensure_space(block_h + follow)
        self.y -= 9.0
        for line in lines:
            self.y -= 12.5
            self._emit_text(line, MARGIN_L, self.y, font="F2", size=12.0, color=COL_NAVY)
            self.y -= 4.0
        self.y -= 3.0

    def draw_h3(self, text: str, follow: float = 24.0) -> None:
        clean = strip_markdown_inline(text)
        lines = _wrap_text(clean, CONTENT_W, "F2", 10.8)
        block_h = 7.0 + len(lines) * 15.0
        self.ensure_space(block_h + follow)
        self.y -= 6.0
        for line in lines:
            self.y -= 11.2
            self._emit_text(line, MARGIN_L, self.y, font="F2", size=10.8, color=COL_TEAL)
            self.y -= 3.8
        self.y -= 2.0

    def draw_paragraph(self, text: str, *, indent: float = 0.0, bold: bool = False) -> None:
        clean = strip_markdown_inline(text)
        font = "F2" if bold else "F1"
        lines = _wrap_text(clean, CONTENT_W - indent, font, 10.0)
        for line in lines:
            self.ensure_space(14.8)
            self.y -= 10.5
            self._emit_text(line, MARGIN_L + indent, self.y, font=font, size=10.0, color=COL_SLATE)
            self.y -= 4.3
        self.y -= 2.5

    def draw_list_item(self, marker: str, body: str, *, level: int = 0) -> None:
        indent = 10.0 + min(level, 3) * 14.0
        marker_w = max(12.0, len(marker) * 6.0 + 4.0)
        clean = strip_markdown_inline(body)
        lines = _wrap_text(clean, CONTENT_W - indent - marker_w, "F1", 10.0)
        for idx, line in enumerate(lines):
            self.ensure_space(14.5)
            self.y -= 10.4
            if idx == 0:
                self._emit_text(marker, MARGIN_L + indent, self.y, font="F2", size=10.0, color=COL_TEAL)
            self._emit_text(line, MARGIN_L + indent + marker_w, self.y, font="F1", size=10.0, color=COL_SLATE)
            self.y -= 4.1
        self.y -= 1.5

    def draw_callout(self, lines_raw: list[str]) -> None:
        wrapped: list[str] = []
        for raw in lines_raw:
            clean = strip_markdown_inline(raw.strip())
            if clean:
                wrapped.extend(_wrap_text(clean, CONTENT_W - 24.0, "F1", 9.6))
        if not wrapped:
            return
        pad_v = 7.0
        line_h = 13.8
        box_h = pad_v * 2 + len(wrapped) * line_h
        self.ensure_space(min(box_h, 90.0))
        # Render chunk-by-chunk across page breaks if very tall
        i = 0
        while i < len(wrapped):
            avail = self.y - BOTTOM_Y - pad_v * 2
            fit = max(1, int(avail // line_h))
            chunk = wrapped[i : i + fit]
            ch_h = pad_v * 2 + len(chunk) * line_h
            box_y = self.y - ch_h
            self._emit_rect(MARGIN_L, box_y, CONTENT_W, ch_h, fill=COL_CALLOUT_BG)
            self._emit_rect(MARGIN_L, box_y, 3.0, ch_h, fill=COL_TEAL)
            ty = self.y - pad_v
            for line in chunk:
                ty -= 10.0
                self._emit_text(line, MARGIN_L + 12.0, ty, font="F5", size=9.6, color=COL_NAVY)
                ty -= line_h - 10.0
            self.y = box_y - 6.0
            i += len(chunk)
            if i < len(wrapped):
                self.new_page()

    def draw_code_block(self, code_lines: list[str], lang: str = "") -> None:
        size = 8.4
        line_h = 11.4
        pad_v = 7.0
        wrapped: list[str] = []
        for raw in code_lines:
            wrapped.extend(_wrap_code_line(raw, CONTENT_W - 22.0, size))
        if not wrapped:
            return
        header_h = 13.0 if lang else 0.0
        self.ensure_space(min(pad_v * 2 + header_h + line_h * min(len(wrapped), 4), 110.0))
        i = 0
        first_chunk = True
        while i < len(wrapped):
            cur_hdr = header_h if (first_chunk and lang) else 0.0
            avail = self.y - BOTTOM_Y - pad_v * 2 - cur_hdr
            fit = max(1, int(avail // line_h))
            chunk = wrapped[i : i + fit]
            ch_h = pad_v * 2 + cur_hdr + len(chunk) * line_h
            box_y = self.y - ch_h
            self._emit_rect(MARGIN_L, box_y, CONTENT_W, ch_h, fill=COL_CODE_BG, stroke=COL_RULE, line_w=0.45)
            self._emit_rect(MARGIN_L, box_y, 3.0, ch_h, fill=COL_TEAL)
            ty = self.y - pad_v
            if cur_hdr:
                ty -= 8.5
                self._emit_text(lang.upper()[:24], MARGIN_L + 10.0, ty, font="F4", size=7.4, color=COL_TEAL)
                ty -= cur_hdr - 8.5
            for line in chunk:
                ty -= 8.6
                self._emit_text(line, MARGIN_L + 10.0, ty, font="F3", size=size, color=COL_SLATE)
                ty -= line_h - 8.6
            self.y = box_y - 7.0
            i += len(chunk)
            first_chunk = False
            if i < len(wrapped):
                self.new_page()

    @staticmethod
    def _table_layout(header: list[str], rows: list[list[str]]) -> tuple[list[float], list[list[str]], list[list[list[str]]]]:
        widths = column_widths([header, *rows], CONTENT_W, 4.8, CELL_X * 2 + 1.0)

        def wrapped(cells: list[str], font: str, size: float) -> list[list[str]]:
            return [_wrap_text(cell, w - CELL_X * 2, font, size) for cell, w in zip(cells, widths)]

        return widths, wrapped(header, "F2", 8.8), [wrapped(row, "F1", 8.6) for row in rows]

    @staticmethod
    def _row_height(lines: int) -> float:
        return CELL_Y * 2 + lines * CELL_LINE

    def start_height(self, block: Block | None) -> float:
        """How much room the beginning of a block needs, so that a heading is not left alone above it."""
        if block is None:
            return 0.0
        if block.kind == "table":
            _, head, body = self._table_layout(*_table_cells(block))
            need = self._row_height(max(map(len, head))) + (self._row_height(max(map(len, body[0]))) if body else 0.0)
            return need if need < (TOP_Y - BOTTOM_Y) * 0.6 else 120.0
        if block.kind == "code":
            return 14.0 + (13.0 if block.text else 0.0) + 11.4 * min(len(block.lines), 4)
        return {"heading": 64.0, "quote": 45.0}.get(block.kind, 24.0)

    def draw_table(self, header: list[str], rows: list[list[str]]) -> None:
        widths, head, body = self._table_layout(header, rows)
        lefts = [MARGIN_L + sum(widths[:i]) for i in range(len(widths))]
        height, pad_x, pad_y, line_h = self._row_height, CELL_X, CELL_Y, CELL_LINE

        def draw(cells: list[list[str]], lines: int, fill: tuple[float, float, float], font: str, size: float, color: tuple[float, float, float]) -> None:
            top, h = self.y, height(lines)
            self._emit_rect(MARGIN_L, top - h, CONTENT_W, h, fill=fill, stroke=COL_RULE, line_w=0.45)
            for i, (cell, left) in enumerate(zip(cells, lefts)):
                if i:
                    self._emit_line(left, top - h, left, top, color=COL_RULE, line_w=0.4)
                for n, line in enumerate(cell[:lines]):
                    self._emit_text(line, left + pad_x, top - pad_y - 9.0 - n * line_h, font=font, size=size, color=color)
            self.y = top - h

        head_lines = max(map(len, head))

        def draw_header() -> None:
            draw(head, head_lines, COL_NAVY, "F2", 8.8, COL_WHITE)

        page = TOP_Y - BOTTOM_Y - height(head_lines)
        first = height(max(map(len, body[0]))) if body else 0.0
        self.ensure_space(height(head_lines) + (first if first <= page else height(3)))
        draw_header()
        for index, cells in enumerate(body):
            left = max(map(len, cells))
            if height(left) <= page and self.y - height(left) < BOTTOM_Y:
                self.new_page()
                draw_header()
            while left:  # a row taller than a page goes on in the next one
                fit = max(1, int((self.y - BOTTOM_Y - pad_y * 2) // line_h))
                lines = min(left, fit)
                draw(cells, lines, COL_ROW_ALT if index % 2 else COL_WHITE, "F1", 8.6, COL_SLATE)
                cells, left = [cell[lines:] for cell in cells], left - lines
                if left:
                    self.new_page()
                    draw_header()
        self.y -= 8.0

    def draw_rule(self) -> None:
        self.ensure_space(14.0)
        self.y -= 5.0
        self._emit_line(MARGIN_L, self.y, MARGIN_L + CONTENT_W, self.y, color=COL_RULE, line_w=0.7)
        self.y -= 7.0

    def finalize(self) -> tuple[bytes, int]:
        total = len(self.pages)
        short_title = (self.title or "Enterprise Documentation")[:72]
        for idx, stream in enumerate(self.pages):
            page_num = idx + 1
            # Running header on pages 2+
            if page_num > 1:
                hdr_cmd = (
                    f"BT /F2 8.0 Tf {_rgb_fill(COL_TEAL)} 1 0 0 1 {MARGIN_L:.2f} {PAGE_H - 34.0:.2f} Tm ("
                ).encode("ascii")
                stream.extend(hdr_cmd)
                stream.extend(_pdf_escape_winansi(short_title.upper()))
                stream.extend(b") Tj ET\n")
                stream.extend(
                    f"q {_rgb_stroke(COL_TEAL)} 0.55 w {MARGIN_L:.2f} {PAGE_H - 40.0:.2f} m "
                    f"{MARGIN_L + CONTENT_W:.2f} {PAGE_H - 40.0:.2f} l S Q\n".encode("ascii")
                )
            # Running footer on every page
            stream.extend(
                f"q {_rgb_stroke(COL_RULE)} 0.50 w {MARGIN_L:.2f} 40.00 m "
                f"{MARGIN_L + CONTENT_W:.2f} 40.00 l S Q\n".encode("ascii")
            )
            stream.extend(
                f"BT /F1 8.0 Tf {_rgb_fill(COL_MUTED)} 1 0 0 1 {MARGIN_L:.2f} 27.00 Tm (".encode("ascii")
            )
            stream.extend(_pdf_escape_winansi(short_title))
            stream.extend(b") Tj ET\n")
            pg_label = f"Pagina {page_num} / {total}"
            pg_x = MARGIN_L + CONTENT_W - len(pg_label) * 4.5
            stream.extend(
                f"BT /F2 8.0 Tf {_rgb_fill(COL_MUTED)} 1 0 0 1 {pg_x:.2f} 27.00 Tm (".encode("ascii")
            )
            stream.extend(_pdf_escape_winansi(pg_label))
            stream.extend(b") Tj ET\n")

        # Assemble valid PDF 1.4 object table
        # 1: Catalog, 2: Pages, 3..7: Standard 14 Fonts (F1..F5), then Page+Content pairs starting at 8
        pdf = bytearray(b"%PDF-1.4\n%\xE2\xE3\xCF\xD3\n")
        offsets: list[int] = [0]

        def push_obj(obj_id: int, body: bytes) -> None:
            offsets.append(len(pdf))
            pdf.extend(f"{obj_id} 0 obj\n".encode("ascii"))
            pdf.extend(body)
            pdf.extend(b"\nendobj\n")

        first_page_obj = 8
        kids = " ".join(f"{first_page_obj + i * 2} 0 R" for i in range(total))
        push_obj(1, b"<< /Type /Catalog /Pages 2 0 R >>")
        push_obj(2, f"<< /Type /Pages /Kids [{kids}] /Count {total} >>".encode("ascii"))
        push_obj(3, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
        push_obj(4, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
        push_obj(5, b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>")
        push_obj(6, b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier-Bold /Encoding /WinAnsiEncoding >>")
        push_obj(7, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Oblique /Encoding /WinAnsiEncoding >>")

        for i, stream in enumerate(self.pages):
            page_id = first_page_obj + i * 2
            content_id = page_id + 1
            page_dict = (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W:.2f} {PAGE_H:.2f}] "
                f"/Resources << /Font << /F1 3 0 R /F2 4 0 R /F3 5 0 R /F4 6 0 R /F5 7 0 R >> >> "
                f"/Contents {content_id} 0 R >>"
            ).encode("ascii")
            push_obj(page_id, page_dict)
            content_obj = (
                f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + bytes(stream) + b"endstream"
            )
            push_obj(content_id, content_obj)

        xref_pos = len(pdf)
        pdf.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
        for off in offsets[1:]:
            pdf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
        pdf.extend(
            f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
        )
        return bytes(pdf), total


def _table_cells(block: Block) -> tuple[list[str], list[list[str]]]:
    rows = [[strip_markdown_inline(cell) for cell in row] for row in block.rows]
    return rows[0], rows[1:]


def render_enterprise_markdown_pdf(
    title: str,
    content: str,
    *,
    subtitle: str = "",
) -> tuple[bytes, int]:
    """Render Markdown text into a styled multi-page A4 Enterprise PDF (returns `(pdf_bytes, pages)`)."""
    _, clean_body = extract_save_pdf_directive(content or "")
    resolved_title = strip_markdown_inline((title or "").strip()) or extract_markdown_title(clean_body)
    canvas = _PdfCanvas(resolved_title, strip_markdown_inline(subtitle or ""))

    skipped_first_h1 = False

    content_blocks = list(blocks(clean_body))
    for index, block in enumerate(content_blocks):
        if block.kind == "space":
            canvas.y -= 4.0
        elif block.kind == "code":
            canvas.draw_code_block(block.lines, lang=block.text)
        elif block.kind == "table":
            canvas.draw_table(*_table_cells(block))
        elif block.kind == "quote":
            canvas.draw_callout(block.lines)
        elif block.kind == "rule":
            canvas.draw_rule()
        elif block.kind == "item":
            canvas.draw_list_item(block.marker, block.text, level=block.level)
        elif block.kind == "paragraph":
            canvas.draw_paragraph(block.text)
        else:
            follow = 8.0 + canvas.start_height(next((b for b in content_blocks[index + 1 :] if b.kind != "space"), None))
            # The cover already shows the title: not again right below it
            repeated = block.level == 1 and not skipped_first_h1 and strip_markdown_inline(block.text).lower() == resolved_title.lower()
            skipped_first_h1 = skipped_first_h1 or block.level == 1
            if repeated:
                continue
            (canvas.draw_h1 if block.level == 1 else canvas.draw_h2 if block.level == 2 else canvas.draw_h3)(block.text, follow)

    return canvas.finalize()


def document_target(workspace: Path, path: str, suffix: str, body: str) -> Path:
    """The file to write inside `workspace`, always with the right extension."""
    root = workspace.resolve()
    rel_raw = (path or "").strip().replace("\\", "/").lstrip("/") or slug_pdf_filename(body)[:-4]
    if not rel_raw.lower().endswith(suffix):
        rel_raw = f"{rel_raw}{suffix}"
    target = (root / rel_raw).resolve()
    if root not in target.parents:
        raise ValueError(f"Percorso '{path}' fuori dal workspace autorizzato ({root}).")
    return target


def document_title(title: str, body: str, target: Path) -> str:
    return strip_markdown_inline((title or "").strip()) or extract_markdown_title(body, fallback=target.stem.replace("-", " ").title())


def export_markdown_pdf(
    workspace: Path,
    path: str,
    content: str,
    *,
    title: str = "",
    subtitle: str = "",
) -> dict[str, Any]:
    """Confine `path` to `workspace`, render an Enterprise A4 PDF, write it to disk, and return metadata."""
    raw_body = (content or "").strip()
    if not raw_body:
        raise ValueError("Contenuto Markdown vuoto: impossibile generare il PDF.")
    target = document_target(workspace, path, ".pdf", raw_body)
    resolved_title = document_title(title, raw_body, target)
    pdf_bytes, pages = render_enterprise_markdown_pdf(resolved_title, raw_body, subtitle=subtitle)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(pdf_bytes)
    rel_posix = target.relative_to(workspace.resolve()).as_posix()
    return {
        "path": rel_posix,
        "full_path": str(target),
        "title": resolved_title,
        "pages": pages,
        "size_bytes": len(pdf_bytes),
    }
