"""Excel workbooks written from Markdown: every table is a sheet, with real numbers and dates, working formulas and charts."""

from __future__ import annotations

import datetime
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from .markdown_blocks import Block, blocks, plain
from .sheet_formulas import Fault, cell_name, english, evaluate, references

NAVY, RULE, BAND = "#0F2A44", "#D1DAE3", "#F7F9FC"
MAX_ROWS = 1_048_576

_MONEY_RE = re.compile(r"(?P<before>[€$£])?\s*(?P<number>[-+]?[\d.,]*\d)\s*(?P<after>[€$£]|EUR|USD|GBP)?", re.IGNORECASE)
_SIGNS = {"EUR": "€", "USD": "$", "GBP": "£"}
_CHART_RE = re.compile(r"\*{0,2}(?:grafico|chart)\s+(?:a\s+)?(colonne|barre|linee|torta|column|bar|line|pie)\w*\*{0,2}\s*:\s*(.+)", re.IGNORECASE)
_CHARTS = {"colonne": "column", "barre": "bar", "linee": "line", "torta": "pie"}
_ROW_RE = re.compile(r"\{\s*r(?:ow|iga)?\s*(?:([+-])\s*(\d+))?\s*\}")
_TOTAL_RE = re.compile(r"(?:sub)?total[ei]?\b|somma\b|media\b", re.IGNORECASE)


@dataclass
class _Sheet:
    name: str
    header: list[str]
    rows: list[list[str]]
    charts: list[tuple[str, list[str]]] = field(default_factory=list)
    values: dict[tuple[int, int], Any] = field(default_factory=dict)
    formats: dict[tuple[int, int], str] = field(default_factory=dict)


def _amount(text: str, italian: bool | None, money: bool) -> float | int | None:
    """The number a text stands for, or None. `italian` says how the rest of the column writes its decimals."""
    if not re.fullmatch(r"[-+]?\d[\d.,]*", text):
        return None
    digits = text.lstrip("+-")
    if re.fullmatch(r"\d{1,3}(\.\d{3})+,\d+|\d{1,3}(\.\d{3}){2,}", digits):
        digits = digits.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(,\d{3})+\.\d+|\d{1,3}(,\d{3}){2,}", digits):
        digits = digits.replace(",", "")
    elif re.fullmatch(r"\d{1,3}\.\d{3}", digits) and (italian or (money and italian is None)):
        digits = digits.replace(".", "")
    elif re.fullmatch(r"\d{1,3},\d{3}", digits) and italian is False:
        digits = digits.replace(",", "")
    elif re.fullmatch(r"\d+,\d+", digits):
        digits = digits.replace(",", ".")
    elif not re.fullmatch(r"\d+(\.\d+)?", digits):
        return None
    if re.match(r"0\d", digits) or len(digits.replace(".", "")) > 15 or (text.startswith("+") and not money):
        return None  # a code or a phone number, not a quantity
    value = float(digits) if "." in digits else int(digits)
    return -value if text.startswith("-") else value


def _day(text: str) -> datetime.date | datetime.datetime | datetime.time | None:
    for shape, kind in (("%Y-%m-%d", "date"), ("%d/%m/%Y", "date"), ("%d-%m-%Y", "date"), ("%d.%m.%Y", "date"), ("%Y-%m-%d %H:%M", ""), ("%d/%m/%Y %H:%M", ""), ("%H:%M", "time")):
        try:
            found = datetime.datetime.strptime(text, shape)
        except ValueError:
            continue
        if kind == "time":
            return found.time() if re.match(r"\d\d:", text) else None
        return found.date() if kind == "date" else found
    return None


def _value(raw: str, italian: bool | None) -> tuple[Any, str]:
    """What a cell holds and its number format."""
    text = plain(raw).replace("\u00a0", " ").strip()
    if not text:
        return None, ""
    if day := _day(text):
        return day, "hh:mm" if isinstance(day, datetime.time) else "dd/mm/yyyy hh:mm" if isinstance(day, datetime.datetime) else "dd/mm/yyyy"
    if text.endswith("%") and (part := _amount(text[:-1].strip(), italian, False)) is not None:
        return round(part / 100, 12), "0%" if isinstance(part, int) else "0.0%" if round(part, 1) == part else "0.00%"
    money = _MONEY_RE.fullmatch(text)
    if money and (money["before"] or money["after"]):
        sign = _SIGNS.get((money["before"] or money["after"]).upper(), money["before"] or money["after"])
        amount = _amount(money["number"], italian, True)
        if amount is not None:
            return amount, f'#,##0.00 "{sign}"'
    number = _amount(text, italian, False)
    if number is None:
        return text, ""
    grouped = re.search(r"\d[.,]\d{3}(?!\d)", text) and abs(number) >= 1000
    if isinstance(number, int):
        return number, "#,##0" if grouped else "0"
    return number, "#,##0.00" if grouped or re.search(r"[.,]\d\d$", text) else "General"


def _decimals(column: list[str]) -> bool | None:
    """True when the numbers of a column use `,` for decimals, False for `.`, None when nothing tells."""
    marks = Counter(m[1] for cell in column if (m := re.search(r"\d([.,])\d{1,2}(?!\d)\D*$", plain(cell).strip())) and not _day(plain(cell).strip()))
    return None if not marks else marks[","] >= marks["."]


def _sheet_name(text: str, taken: set[str]) -> str:
    base = re.sub(r"\s+", " ", re.sub(r"[/\\]", "-", re.sub(r"[\[\]:*?]", "", plain(text)))).strip(" '")[:31] or "Foglio"
    name, number = base, 2
    while name.lower() in taken or name.lower() == "history":
        name = f"{base[: 31 - len(str(number)) - 1]} {number}"
        number += 1
    taken.add(name.lower())
    return name


def _read(text: str, title: str) -> list[_Sheet]:
    sheets: list[_Sheet] = []
    taken: set[str] = set()
    heading = title
    for block in blocks(text):
        if block.kind == "heading":
            heading = block.text
        elif block.kind == "table":
            sheets.append(_Sheet(_sheet_name(heading or "Foglio 1", taken), [plain(c) for c in block.rows[0]], block.rows[1:]))
        elif sheets and block.kind in ("paragraph", "item") and (chart := _CHART_RE.match(block.text)):
            kind = chart[1].lower()
            sheets[-1].charts.append((_CHARTS.get(kind, kind), [plain(name).strip(" .") for name in chart[2].split(",")]))
    return sheets


def _formula(raw: str, row: int) -> str:
    text = raw.strip().strip("`").strip()
    if not text.startswith("=") or len(text) < 2:
        return ""
    return english(_ROW_RE.sub(lambda m: str(row + int(f"{m[1] or '+'}{m[2] or 0}")), text))


def _fill(sheet: _Sheet) -> None:
    decimals = [_decimals([row[c] for row in sheet.rows]) for c in range(len(sheet.header))]
    for r, row in enumerate(sheet.rows, 2):
        for c, raw in enumerate(row, 1):
            formula = _formula(raw, r)
            value, shape = (formula, "") if formula else _value(raw, decimals[c - 1])
            if value is not None:
                sheet.values[r, c] = value
            if shape:
                sheet.formats[r, c] = shape
    sheet.values.update({(1, c): name for c, name in enumerate(sheet.header, 1) if name})


def _formula_format(sheets: dict[str, _Sheet], name: str, row: int, column: int, depth: int = 0) -> str:
    """A result looks like the numbers of its own column, or like the cells it comes from."""
    sheet = sheets[name]
    if known := sheet.formats.get((row, column)):
        return known
    formula = sheet.values.get((row, column))
    if not (isinstance(formula, str) and formula.startswith("=")) or depth > 6:
        return ""
    if re.match(r"=(?:COUNT\w*|LEN|DAYS|YEAR|MONTH|DAY)\(", formula):
        return "General"
    if "%" in (sheet.header[column - 1] if column <= len(sheet.header) else ""):
        return "0.0%"
    if re.match(r"=(?:TODAY|DATE|EDATE|EOMONTH)\(", formula):
        return "dd/mm/yyyy"
    column_formats = Counter(shape for (r, c), shape in sheet.formats.items() if c == column and not isinstance(sheet.values.get((r, c)), str))
    if column_formats:
        return column_formats.most_common(1)[0][0]
    names = {n.lower(): n for n in sheets}
    refs = [(names.get(other.lower(), ""), r, c) if other else (name, r, c) for other, r, c in references(formula)]
    shapes = [_formula_format(sheets, n, r, c, depth + 1) for n, r, c in refs if n and (n, r, c) != (name, row, column)]
    money = next((s for s in shapes if '"' in s), "")
    if money:
        ratio = "/" in formula and sum('"' in s for s in shapes) > 1
        return "General" if ratio else money
    dates = [s for s in shapes if s.startswith("dd/mm")]
    return dates[0] if len(dates) == 1 and len(shapes) == 1 else ""


def _shown(value: Any) -> str:
    return f"{value:.10g}" if isinstance(value, float) else str(value)


def render_xlsx(text: str, title: str = "") -> tuple[bytes, str]:
    """The workbook, and what the model should know about it: sheets, results of the formulas and mistakes to correct."""
    try:
        import xlsxwriter
    except ImportError:
        raise ValueError("Manca la libreria xlsxwriter: impossibile creare file Excel.") from None
    found = _read(text, title)
    if not found:
        raise ValueError(
            "Nessuna tabella nel contenuto. Un file Excel si scrive in Markdown: per ogni foglio un titolo «## Nome» e una tabella "
            "| Colonna | Colonna | con la riga |---|---|. Le formule vanno nelle celle, ad esempio =B{r}*C{r}."
        )
    if any(len(sheet.rows) >= MAX_ROWS for sheet in found):
        raise ValueError("Un foglio Excel contiene al massimo 1.048.576 righe.")
    for sheet in found:
        _fill(sheet)
    sheets = {sheet.name: sheet for sheet in found}
    results = evaluate({sheet.name: sheet.values for sheet in found})
    data = io.BytesIO()
    book = xlsxwriter.Workbook(data, {"in_memory": True, "strings_to_urls": False, "strings_to_formulas": False, "use_future_functions": True})
    book.set_properties({"title": title or found[0].name, "comments": "Creato con Kikkoderiso Prism"})
    styles: dict[tuple[Any, ...], Any] = {}

    def style(**look: Any) -> Any:
        key = tuple(sorted(look.items()))
        if key not in styles:
            styles[key] = book.add_format({"font_name": "Calibri", "font_size": 11, "valign": "top", **look})
        return styles[key]

    problems: list[str] = []
    worked: list[str] = []
    for sheet in found:
        page = book.add_worksheet(sheet.name)
        page.freeze_panes(1, 0)
        widths = [min(48, max(9, len(name) + 4)) for name in sheet.header]
        for c, name in enumerate(sheet.header):
            page.write_string(0, c, name, style(bold=True, font_color="#FFFFFF", bg_color=NAVY, text_wrap=True, valign="vcenter"))
        total = next((r for r, row in enumerate(sheet.rows, 2) if r == len(sheet.rows) + 1 and _TOTAL_RE.match(plain(next(filter(None, row), "")))), 0)
        for r, row in enumerate(sheet.rows, 2):
            look: dict[str, Any] = {"bold": True, "top": 1, "top_color": NAVY} if r == total else {"bg_color": BAND} if r % 2 else {}
            for c in range(1, len(sheet.header) + 1):
                value = sheet.values.get((r, c))
                shape = _formula_format(sheets, sheet.name, r, c)
                cell = {**look, "bottom": 1, "bottom_color": RULE, **({"num_format": shape} if shape else {})}
                if value is None:
                    page.write_blank(r - 1, c - 1, None, style(**cell))
                    continue
                if isinstance(value, str) and value.startswith("="):
                    result = results.get((sheet.name, r, c))
                    where = f"«{sheet.name}» {cell_name(r, c)}: {value}"
                    if isinstance(result, (Fault, SyntaxError)):
                        problems.append(f"{where} → {result.msg if isinstance(result, SyntaxError) else result}")
                    if isinstance(result, SyntaxError):  # Excel refuses to open a file with a broken formula
                        page.write_string(r - 1, c - 1, value, style(**cell, font_color="#B42318"))
                        continue
                    known = not isinstance(result, Exception)
                    if known:
                        worked.append(f"{where} → {_shown(result)}")
                    page.write_formula(r - 1, c - 1, value, style(**cell), result if known else str(result) if isinstance(result, Fault) and str(result).startswith("#") else "")
                    text_width = len(f"{result:,.2f}") + 3 if known and isinstance(result, (int, float)) else 10
                elif isinstance(value, (datetime.date, datetime.time)):
                    page.write_datetime(r - 1, c - 1, value, style(**cell, align="left"))
                    text_width = 12 if not isinstance(value, datetime.datetime) else 17
                elif isinstance(value, (int, float)):
                    page.write_number(r - 1, c - 1, value, style(**cell))
                    text_width = len(f"{value:,.2f}") + 3
                else:
                    page.write_string(r - 1, c - 1, value, style(**cell, text_wrap=len(value) > 48 or "\n" in value))
                    text_width = len(value) + 2
                widths[c - 1] = min(48, max(widths[c - 1], text_width))
        for c, width in enumerate(widths):
            page.set_column(c, c, width)
        last = (total or len(sheet.rows) + 2) - 2
        if last >= 1:
            page.autofilter(0, 0, last, len(sheet.header) - 1)
        for number, (kind, names) in enumerate(sheet.charts):
            columns = [next((i for i, head in enumerate(sheet.header) if head.lower() == name.lower()), -1) for name in names]
            if len(columns) < 2 or -1 in columns or last < 1:
                problems.append(f"«{sheet.name}», grafico: le colonne devono essere tra {', '.join(sheet.header)}, la prima con le etichette")
                continue
            chart = book.add_chart({"type": kind})
            for column in columns[1:2] if kind == "pie" else columns[1:]:
                chart.add_series({"name": [sheet.name, 0, column], "categories": [sheet.name, 1, columns[0], last, columns[0]], "values": [sheet.name, 1, column, last, column],
                                  **({"data_labels": {"percentage": True}} if kind == "pie" else {})})
            chart.set_title({"name": sheet.name if len(columns) > 2 else sheet.header[columns[1]]})
            chart.set_size({"width": 620, "height": 340})
            page.insert_chart(1 + number * 18, len(sheet.header) + 1, chart)
    book.close()
    summary = f"{len(found)} {'foglio' if len(found) == 1 else 'fogli'}: " + ", ".join(f"«{s.name}» {len(s.rows)} righe" for s in found)
    if worked:
        summary += "\nRisultati: " + "; ".join(worked[-12:])
    if problems:
        summary += "\nDA CORREGGERE (poi esporta di nuovo tutto il file):\n" + "\n".join(problems[:20])
    return data.getvalue(), summary
