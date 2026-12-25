"""Excel files written from Markdown tables: real numbers and dates, working formulas, one sheet for each table."""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any

import openpyxl
import pytest

from prism_core import documents
from prism_core.sheet_formulas import english, evaluate
from prism_core.tools import classify_tool, execute_workspace_tool, get_openai_tool_schemas


def _export(ws: Path, content: str, path: str = "conti.xlsx", **args: Any):
    res = execute_workspace_tool("export_xlsx", {"path": path, "content": content, **args}, workspace=ws)
    assert res.ok, res.output
    return res, openpyxl.load_workbook(ws / path), openpyxl.load_workbook(ws / path, data_only=True)


SPESE = """## Spese

| Voce | Data | Quantità | Prezzo | Totale |
|---|---|---|---|---|
| Carta | 2027-01-15 | 3 | 4,50 € | =C{r}*D{r} |
| Toner | 20/02/2027 | 2 | 1.250,00 € | =C{r}*D{r} |
| Totale | | | | =SOMMA(E2:E{r-1}) |
"""


def test_a_table_becomes_a_sheet_with_real_values_and_formulas(tmp_path: Path) -> None:
    res, book, seen = _export(tmp_path, SPESE)
    sheet, values = book["Spese"], seen["Spese"]
    assert [c.value for c in sheet[1]] == ["Voce", "Data", "Quantità", "Prezzo", "Totale"]
    assert sheet["B2"].value == datetime.datetime(2027, 1, 15) and sheet["B3"].value == datetime.datetime(2027, 2, 20)
    assert (sheet["C2"].value, sheet["D2"].value, sheet["D3"].value) == (3, 4.5, 1250)
    assert sheet["E2"].value == "=C2*D2" and sheet["E4"].value == "=SUM(E2:E3)"
    assert values["E4"].value == pytest.approx(2513.5)
    assert "€" in sheet["D2"].number_format and "€" in sheet["E4"].number_format
    assert sheet.freeze_panes == "A2" and sheet["A1"].font.bold and sheet["A4"].font.bold
    assert res.saved_file == "conti.xlsx" and "2513.5" in res.output


def test_prism_reads_back_the_file_it_wrote(tmp_path: Path) -> None:
    _export(tmp_path, SPESE)
    out = execute_workspace_tool("read_file", {"path": "conti.xlsx"}, workspace=tmp_path).output
    assert "=SUM(E2:E3) → 2513.5" in out


@pytest.mark.parametrize(("text", "value"), [
    ("1200.50", 1200.5), ("1200,5", 1200.5), ("-3", -3), ("12%", 0.12), ("7,5 %", 0.075), ("€ 1.200", 1200), ("$1,200.50", 1200.5), ("1.234.567", 1234567),
    ("00123", "00123"), ("+39 02 1234567", "+39 02 1234567"), ("12345678901234567890", "12345678901234567890"), ("IT60X0542811101", "IT60X0542811101"),
    ("**grassetto**", "grassetto"), ("3 su 5", "3 su 5"), ("31/02/2027", "31/02/2027"), ("1.2.3", "1.2.3"), ("09:30", datetime.time(9, 30)),
])
def test_cells_keep_their_meaning(tmp_path: Path, text: str, value: Any) -> None:
    _, book, _ = _export(tmp_path, f"| A | B |\n|---|---|\n| {text} | x |\n")
    got = book.active["A2"].value
    assert got == (pytest.approx(value) if isinstance(value, float) else value) and type(got) is not bool


def test_the_other_cells_tell_thousands_from_decimals(tmp_path: Path) -> None:
    _, book, _ = _export(tmp_path, "| Italiano | Inglese | Solo |\n|---|---|---|\n| 1.200 | 1,200 | 1.250 |\n| 3,50 | 3.50 | 2 |\n")
    assert [c.value for c in book.active[2]] == [1200, 1200, 1.25]


def test_every_table_has_its_own_sheet_and_formulas_can_cross_them(tmp_path: Path) -> None:
    text = "# Bilancio\n\n## Entrate / 2027\n\n| Mese | Euro |\n|---|---|\n| Gen | 100 |\n| Feb | 50 |\n\n## Riepilogo\n\n| Voce | Valore |\n|---|---|\n| Entrate | =SUM('Entrate - 2027'!B2:B3) |\n\n| X | Y |\n|---|---|\n| a | b |\n"
    _, book, seen = _export(tmp_path, text)
    assert book.sheetnames == ["Entrate - 2027", "Riepilogo", "Riepilogo 2"]
    assert seen["Riepilogo"]["B2"].value == 150


def test_wrong_formulas_are_reported_to_the_model(tmp_path: Path) -> None:
    text = "| A | B |\n|---|---|\n| 1 | =A1*2 |\n| 2 | =INVENTATA(A2) |\n| 3 | =Manca!A1 |\n| 4 | =A5/0 |\n| 5 | =B6 |\n| 6 | =SUM(A2:A3 |\n"
    res, _, _ = _export(tmp_path, text)
    for cell in ("B2", "B3", "B4", "B5", "B6", "B7"):
        assert f"{cell}:" in res.output, (cell, res.output)
    assert "INVENTATA" in res.output and "circolare" in res.output


def test_a_long_table_can_arrive_in_parts(tmp_path: Path) -> None:
    _export(tmp_path, "## Ore\n\n| Giorno | Ore |\n|---|---|\n| 1 | 8 |\n| 2 | 7 |\n")
    _, book, seen = _export(tmp_path, "| 3 | 6 |\n| Totale | =SUM(B2:B{r-1}) |\n", append=True)
    assert book.sheetnames == ["Ore"] and seen["Ore"]["B5"].value == 21


def test_a_chart_is_drawn_from_the_columns_it_names(tmp_path: Path) -> None:
    _, book, _ = _export(tmp_path, "## Vendite\n\n| Mese | Ricavi | Costi |\n|---|---|---|\n| Gen | 10 | 5 |\n| Feb | 12 | 6 |\n\nGrafico a colonne: Mese, Ricavi, Costi\n")
    assert len(book["Vendite"]._charts) == 1


def test_text_without_a_table_is_refused_with_advice(tmp_path: Path) -> None:
    res = execute_workspace_tool("export_xlsx", {"path": "a.xlsx", "content": "Solo parole."}, workspace=tmp_path)
    assert not res.ok and "tabella" in res.output and not (tmp_path / "a.xlsx").exists()


def test_write_file_with_an_excel_name_makes_a_real_excel_file(tmp_path: Path) -> None:
    res = execute_workspace_tool("write_file", {"path": "a.xlsx", "content": "| A | B |\n|---|---|\n| 1 | 2 |\n"}, workspace=tmp_path)
    assert res.ok and openpyxl.load_workbook(tmp_path / "a.xlsx").active["A2"].value == 1


def test_text_that_looks_like_a_link_or_a_macro_stays_text(tmp_path: Path) -> None:
    _, book, _ = _export(tmp_path, "| A | B |\n|---|---|\n| http://esempio.it | @comando |\n")
    assert [c.value for c in book.active[2]] == ["http://esempio.it", "@comando"]


def test_the_tool_is_offered_and_needs_no_confirmation(tmp_path: Path) -> None:
    assert "export_xlsx" in {t["function"]["name"] for t in get_openai_tool_schemas()}
    assert not classify_tool("export_xlsx", {"path": "nuovo"}, workspace=tmp_path).requires_approval


@pytest.mark.parametrize(("text", "asked"), [
    ("creami un file Excel con le spese", True), ("fammi una tabella in excel delle scadenze", True), ("genera un xlsx con i turni", True),
    ("prepara un foglio di calcolo per il budget", True), ("leggi il file excel e dimmi il totale", False), ("che cos'è Excel?", False),
    ("fammi un riassunto del file excel", False), ("crea un grafico dal foglio excel vendite", False), ("converti questa tabella in excel", True), ("mettimi le scadenze in un file excel", True),
])
def test_prism_knows_when_an_excel_file_is_asked_for(text: str, asked: bool) -> None:
    assert documents.requests_excel(text) is asked


@pytest.mark.parametrize(("formula", "wanted"), [
    ("=SE(A1>3;\"sì; certo\";MEDIA(B1:B2))", "=IF(A1>3,\"sì; certo\",AVERAGE(B1:B2))"),
    ("=CERCA.VERT(A1;Foglio!A:B;2;FALSO)", "=VLOOKUP(A1,Foglio!A:B,2,FALSE)"),
    ("=SOMMA.SE(A:A;\"x\";B:B)", "=SUMIF(A:A,\"x\",B:B)"),
    ("=SUM(A1, 0.5)", "=SUM(A1, 0.5)"),
    ("=A1*1,22", "=A1*1.22"),
])
def test_italian_formulas_become_the_ones_excel_stores(formula: str, wanted: str) -> None:
    assert english(formula) == wanted


@pytest.mark.parametrize(("formula", "value"), [
    ("=1+2*3^2", 19), ("=-2^2", 4), ("=10%*50", 5), ("=(1+2)*3", 9), ("=\"a\"&1", "a1"), ("=2>=2", True), ("=\"A\"=\"a\"", True),
    ("=SUM(A1:A3)", 6), ("=AVERAGE(A1:B3)", 2), ("=MAX(A:A)-MIN(A:A)", 2), ("=COUNT(A1:B3)", 3), ("=COUNTA(A1:B3)", 6),
    ("=IF(A1=1,\"uno\",1/0)", "uno"), ("=IFERROR(1/0,\"-\")", "-"), ("=ROUND(2.5,0)", 3), ("=ROUND(-2.5,0)", -3), ("=ROUND(1234,-2)", 1200),
    ("=SUMIF(B1:B3,\"x\",A1:A3)", 4), ("=COUNTIF(A1:A3,\">1\")", 2), ("=SUMIFS(A1:A3,B1:B3,\"x\",A1:A3,\">=2\")", 3), ("=SUMPRODUCT(A1:A3,A1:A3)", 14),
    ("=VLOOKUP(2,A1:B3,2,FALSE)", "y"), ("=INDEX(B1:B3,MATCH(3,A1:A3,0))", "x"), ("=AND(A1=1,NOT(A2=1))", True), ("=MOD(-1,3)", 2),
    ("=YEAR(DATE(2027,3,1)-1)", 2027), ("=DATE(2027,3,1)-DATE(2027,2,1)", 28), ("=$A$1+Altro!A1", 11), ("=SUM(Altro!A1,A1)", 11),
])
def test_formulas_are_worked_out(formula: str, value: Any) -> None:
    sheets = {"Foglio": {(1, 1): 1, (2, 1): 2, (3, 1): 3, (1, 2): "x", (2, 2): "y", (3, 2): "x", (9, 9): formula}, "Altro": {(1, 1): 10}}
    got = evaluate(sheets)[("Foglio", 9, 9)]
    assert got == (pytest.approx(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else value)


@pytest.mark.parametrize("text", ["scrivimi un documento Word sul progetto", "fammi un file word con la lettera", "preparami una lettera word"])
def test_polite_requests_for_word_are_understood_too(text: str) -> None:
    assert documents.requests_word(text)
