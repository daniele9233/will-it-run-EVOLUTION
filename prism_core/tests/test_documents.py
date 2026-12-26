"""PDF and Word documents: whole tables, any length, the name the person asked for, and never half a file passed off as finished."""

from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import pytest
from test_agent_tools_and_reasoning import _answer, _call, _orchestrator, _scripted, ws  # noqa: F401

from prism_core import documents, docx_export, pdf_export
from prism_core.agent import AgentOrchestrator
from prism_core.tools import ApprovalManager, classify_tool, execute_workspace_tool, get_openai_tool_schemas

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
LONG = "\n\n".join(f"## Sezione {i}\n\nTesto della sezione {i}, scritto per intero." for i in range(1, 9))


def _pdf_texts(path: Path) -> list[tuple[int, float, float, str]]:
    """(page, x, y, text) of every piece of text: Prism's PDF pages are not compressed."""
    raw = path.read_bytes().decode("latin-1")
    found = []
    for page, stream in enumerate(re.findall(r"stream\n(.*?)endstream", raw, re.S)):
        for x, y, text in re.findall(r"1 0 0 1 ([\d.-]+) ([\d.-]+) Tm \(((?:\\.|[^\\)])*)\) Tj", stream):
            found.append((page, float(x), float(y), re.sub(r"\\(.)", r"\1", text)))
    return found


def _word(path: Path) -> ElementTree.Element:
    with zipfile.ZipFile(path) as z:
        assert z.testzip() is None
        for name in z.namelist():
            if name.endswith((".xml", ".rels")):
                ElementTree.fromstring(z.read(name))
        return ElementTree.fromstring(z.read("word/document.xml"))


def _cells(table: ElementTree.Element) -> list[list[str]]:
    return [["".join(t.text or "" for t in cell.iter(f"{W}t")) for cell in row.iter(f"{W}tc")] for row in table.iter(f"{W}tr")]


def _do(ws: Path, tool: str, **args: Any) -> Any:
    return execute_workspace_tool(tool, args, workspace=ws, session_id="s", approvals=ApprovalManager())


def _ask(orch: Any, ws: Path, request: str) -> Any:
    return orch.start_turn(
        session_id="s", project_key="p", messages=[{"role": "user", "content": request}], workspace=str(ws),
        model_spec={"endpoint": "http://127.0.0.1:1"},
    )


# --- Tables ---

TABLE = r"""# Documento

| Parametro | Tipo | Significato |
|---|---|---|
| `db_path` | `str \| Path` | dove sta la memoria |
| `mode` | `"a" | "b"` | modo di lavoro |
| `x` | a \| b | c | d |
| corta |
"""


def test_a_pipe_inside_a_cell_does_not_split_it(ws: Path) -> None:
    assert _do(ws, "export_pdf", path="t.pdf", content=TABLE).ok
    assert _do(ws, "export_docx", path="t.docx", content=TABLE).ok
    rows = _cells(next(_word(ws / "t.docx").iter(f"{W}tbl")))
    assert rows == [
        ["Parametro", "Tipo", "Significato"], ["db_path", "str | Path", "dove sta la memoria"],
        ["mode", '"a" | "b"', "modo di lavoro"], ["x", "a | b", "c | d"], ["corta", "", ""],
    ]
    texts = [t for *_, t in _pdf_texts(ws / "t.pdf")]
    assert "str | Path" in texts and '"a" | "b"' in texts and "c | d" in texts


def test_names_with_underscores_survive_in_code(ws: Path) -> None:
    text = "# D\n\nApri `__init__.py` e `a**b**c`, poi **importante** e *corsivo* e [sito](https://e.it).\n"
    assert pdf_export.strip_markdown_inline(text.splitlines()[2]) == "Apri __init__.py e a**b**c, poi importante e corsivo e sito (https://e.it)."
    assert _do(ws, "export_docx", path="d.docx", content=text).ok
    words = "".join(t.text or "" for t in _word(ws / "d.docx").iter(f"{W}t"))
    assert "Apri __init__.py e a**b**c, poi importante e corsivo e sito." in words


def test_a_bold_header_over_short_values_stays_on_one_line(ws: Path) -> None:
    long = "parametri lunghi " * 12
    body = f"# D\n\n| Metodo | Endpoint | Body / Query | Ritorno |\n|---|---|---|---|\n| GET | /v1/memory/hot_swap | {long} | {long} |\n"
    assert _do(ws, "export_pdf", path="m.pdf", content=body).ok
    assert "Metodo" in [text for *_, text in _pdf_texts(ws / "m.pdf")]


def test_a_table_header_is_never_left_alone_at_the_bottom(ws: Path) -> None:
    for filler in range(20, 60):
        body = "# D\n\n" + "riga\n\n" * filler + "| Testata | B |\n|---|---|\n" + f"| prima cella {'lunga ' * 60} | x |\n| seconda | y |\n"
        assert _do(ws, "export_pdf", path=f"p{filler}.pdf", content=body).ok
        texts = _pdf_texts(ws / f"p{filler}.pdf")
        pages = {t: p for p, _x, _y, t in reversed(texts)}
        first_row = next(p for p, _x, _y, t in texts if t.startswith("prima"))
        assert pages["Testata"] == first_row or [p for p, _x, _y, t in texts if t == "Testata"][-1] == first_row and len([1 for *_, t in texts if t == "Testata"]) == 1


def test_columns_get_the_room_their_text_needs(ws: Path) -> None:
    body = "# D\n\n| N | Descrizione | Funzione |\n|---|---|---|\n| 1 | " + "testo di spiegazione " * 12 + "| `memory_engine.storage.open` |\n"
    assert _do(ws, "export_pdf", path="c.pdf", content=body).ok
    texts = _pdf_texts(ws / "c.pdf")
    assert any(t == "memory_engine.storage.open" for *_, t in texts), "un nome che ci sta non va spezzato"
    x = {t: x for _p, x, _y, t in texts}
    assert x["Descrizione"] - x["N"] < 80 < x["Funzione"] - x["Descrizione"]


SHOUT = "MASCHERAMENTO <UNTRUSTED_UI_OBSERVATION> WWW MMMM PERCHÉ È COSÌ → ✓ «sì» — fine"


def test_no_text_leaves_its_cell_or_the_page(ws: Path) -> None:
    fitz = pytest.importorskip("fitz")  # measures the letters as a PDF reader does
    body = f"# {SHOUT}\n\n{SHOUT * 5}\n\n## {SHOUT * 2}\n\n- {SHOUT * 4}\n\n> {SHOUT * 4}\n\n| A | {SHOUT} |\n|---|---|\n| {SHOUT * 3} | {SHOUT * 6} |\n| x/{'percorso_molto_lungo.' * 9} | y |\n"
    assert _do(ws, "export_pdf", path="w.pdf", content=body).ok
    page = fitz.open(ws / "w.pdf")[0]
    right = pdf_export.PAGE_W - pdf_export.MARGIN_R
    words = page.get_text("words")
    assert words and max(w[2] for w in words) <= right + 0.5
    lines = [d["items"][0] for d in page.get_drawings() if d["items"][0][0] == "l"]
    columns = {round(line[1].x, 1) for line in lines if abs(line[1].x - line[2].x) < 0.1}
    assert len(columns) == 1
    top = next(w[1] for w in words if w[4] == "A")
    inside = [w for w in words if w[1] >= top - 1 and w[1] < 780]
    between = columns.pop()
    assert all(w[2] <= between + 0.5 or w[0] >= between for w in inside), "il testo attraversa la riga tra le colonne"


def test_lines_use_the_width_of_the_page(ws: Path) -> None:
    fitz = pytest.importorskip("fitz")
    assert _do(ws, "export_pdf", path="w.pdf", content="# D\n\n" + "il testo di un paragrafo normale scorre fino in fondo alla riga " * 12).ok
    words = fitz.open(ws / "w.pdf")[0].get_text("words")
    assert max(w[2] for w in words) > pdf_export.PAGE_W - pdf_export.MARGIN_R - 40


def test_a_heading_is_never_left_alone_at_the_bottom(ws: Path) -> None:
    for after in ("| Colonna | B |\n|---|---|\n" + f"| Colonna {'lunga ' * 60} | x |\n", "```python\nColonna = 1\nb = 2\nc = 3\nd = 4\ne = 5\n```\n", "### Colonna\n\ntesto\n"):
        for filler in range(20, 42):
            assert _do(ws, "export_pdf", path=f"h{filler}.pdf", content="# D\n\n" + "riga\n\n" * filler + f"## Titolino\n\n{after}").ok
            pages = {t.split(" ")[0]: p for p, _x, _y, t in reversed(_pdf_texts(ws / f"h{filler}.pdf"))}
            assert pages["Titolino"] == pages["Colonna"], (filler, after[:20])


def test_a_cell_longer_than_a_page_loses_nothing(ws: Path) -> None:
    words = [f"parola{i}" for i in range(4000)]
    assert _do(ws, "export_pdf", path="l.pdf", content=f"# D\n\n| A | B |\n|---|---|\n| x | {' '.join(words)} |\n").ok
    texts = _pdf_texts(ws / "l.pdf")
    assert set(words) <= set(" ".join(t for *_, t in texts).split())
    assert all(y > 20 for _p, _x, y, _t in texts), "niente testo sotto il bordo della pagina"


# --- Word ---


def test_word_document_has_cover_index_page_numbers_lists_and_code(ws: Path) -> None:
    body = (
        "# Manuale\n\nIntro con **grassetto** e `codice`.\n\n## Indice\n\n1. [Uno](#uno)\n2. [Due](#due)\n\n## 1. Uno\n\n- primo\n  - dentro\n- secondo\n\n"
        "1. alfa\n2. beta\n\n### Dettagli\n\n```python\ndef f(x):\n    return x < 1 & 2\n```\n\n> Nota: attenzione\n\n---\n\n## 2. Due\n\n1. ricomincia\n\n- [ ] da fare\n- [x] fatto\n\n## 3. Tre\n\nFine \x0b& <ok>.\n"
    )
    res = _do(ws, "export_docx", path="manuale.docx", content=body, subtitle="Versione 1")
    assert res.ok and res.saved_file == "manuale.docx", res.output
    root = _word(ws / "manuale.docx")
    styles = [p.find(f"{W}pPr/{W}pStyle") for p in root.iter(f"{W}p")]
    names = [s.get(f"{W}val") for s in styles if s is not None]
    assert names.count("Heading1") + names.count("Heading2") == 3 + 1, "tre capitoli e un paragrafo di dettaglio"
    text = ["".join(t.text or "" for t in p.iter(f"{W}t")) for p in root.iter(f"{W}p")]
    assert "    return x < 1 & 2" in text or "def f(x):    return x < 1 & 2" in "".join(text)
    assert text.count("1. Uno") == 2 and sum("Uno" == t for t in text) == 0, "un solo indice, quello vero"
    assert any("Fine & <ok>." in t for t in text)
    assert "☐ da fare" in text and "☑ fatto" in text
    with zipfile.ZipFile(ws / "manuale.docx") as z:
        parts = {n: z.read(n).decode("utf-8") for n in z.namelist() if n.endswith(".xml")}
    assert "NUMPAGES" in "".join(v for n, v in parts.items() if "footer" in n)
    links = re.findall(r'w:anchor="(\w+)"', parts["word/document.xml"])
    assert len(links) == 4 and set(links) == set(re.findall(r'bookmarkStart w:id="\d+" w:name="(\w+)"', parts["word/document.xml"]))
    starts = [n for n in re.findall(r'<w:numId w:val="(\d+)"/>', parts["word/document.xml"])]
    assert len(set(starts)) >= 3, "un nuovo elenco numerato riparte da 1"


def test_word_file_opens_in_a_real_reader(ws: Path) -> None:
    docx = pytest.importorskip("docx")
    assert _do(ws, "export_docx", path="r.docx", content=TABLE + "\n" + LONG).ok
    doc = docx.Document(str(ws / "r.docx"))
    assert [p.text for p in doc.paragraphs if p.style.name == "heading 1" or p.style.name == "Heading 1"] == [f"Sezione {i}" for i in range(1, 9)]
    assert doc.tables[0].cell(1, 1).text == "str | Path"


def test_a_short_word_document_has_no_empty_cover(ws: Path) -> None:
    assert _do(ws, "export_docx", path="breve.docx", content="# Lettera\n\nGentile cliente,\n\ngrazie.\n").ok
    xml = zipfile.ZipFile(ws / "breve.docx").read("word/document.xml").decode("utf-8")
    assert "w:anchor" not in xml and 'w:type="page"' not in xml


def test_word_follows_the_same_safety_rules_as_pdf(ws: Path) -> None:
    outside = classify_tool("export_docx", {"path": "../x.docx", "content": "a"}, workspace=ws)
    assert outside.requires_approval and not classify_tool("export_docx", {"path": "x.docx", "content": "a"}, workspace=ws).requires_approval
    assert not _do(ws, "export_docx", path="../x.docx", content="# A\n\ntesto").ok
    assert not (ws.parent / "x.docx").exists()
    assert "export_docx" in [t["function"]["name"] for t in get_openai_tool_schemas()]
    (ws / "x.docx").write_bytes(b"mio")
    assert _do(ws, "export_docx", path="x.docx", content="# A\n\ntesto").ok
    assert _do(ws, "restore_file", path="x.docx").ok and (ws / "x.docx").read_bytes() == b"mio"


def test_markdown_written_to_a_docx_name_becomes_a_real_document(ws: Path) -> None:
    res = _do(ws, "write_file", path="a.docx", content="# A\n\nciao")
    assert res.ok and _word(ws / "a.docx") is not None


# --- Any length, in parts ---


@pytest.mark.parametrize("kind", ["pdf", "docx"])
def test_a_document_can_be_written_in_parts(ws: Path, kind: str) -> None:
    tool, name = f"export_{kind}", f"d.{kind}"
    assert _do(ws, tool, path=name, content="# Guida\n\n## Uno\n\nprimo testo\n", title="Guida grande").ok
    assert _do(ws, tool, path=name, content="## Due\n\nsecondo testo\n", append=True).ok
    assert _do(ws, tool, path=name, content="## Tre\n\nterzo testo\n", append=True).ok
    text = " ".join(t for *_, t in _pdf_texts(ws / name)) if kind == "pdf" else " ".join(t.text or "" for t in _word(ws / name).iter(f"{W}t"))
    assert text.index("primo testo") < text.index("secondo testo") < text.index("terzo testo")
    assert "guida grande" in text.lower()


def test_adding_to_a_document_prism_did_not_write_is_refused(ws: Path) -> None:
    (ws / "d.pdf").write_bytes(b"%PDF-1.4 di un altro")
    res = _do(ws, "export_pdf", path="d.pdf", content="## Due\n\ntesto", append=True)
    assert not res.ok and (ws / "d.pdf").read_bytes() == b"%PDF-1.4 di un altro"
    assert _do(ws, "export_pdf", path="e.pdf", content="# A\n\nuno").ok
    (ws / "e.pdf").write_bytes(b"%PDF-1.4 cambiato a mano")
    assert not _do(ws, "export_pdf", path="e.pdf", content="due", append=True).ok


def _cut_call(tool: str, path: str, content: str, **more: Any) -> dict[str, Any]:
    raw = json.dumps({"path": path, **more, "content": content}, ensure_ascii=False)
    return {**_call(tool, raw[:-6]), "finish_reason": "length"}


@pytest.mark.parametrize("kind", ["pdf", "docx"])
def test_a_document_cut_by_the_length_limit_is_completed(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    (ws / "dati.txt").write_text("x", encoding="utf-8")
    tool, name = f"export_{kind}", f"guida.{kind}"
    seen: list[str] = []
    steps = [
        _cut_call(tool, name, "# Guida\n\n## Uno\n\nprimo testo\n\n| A | B |\n|---|---|\n| cella uno | due |\n| cella tr"),
        _call(tool, {"path": name, "content": "| cella tre | quattro |\n\n## Due\n\nultimo testo\n", "append": True}),
        _answer("Documento pronto."),
    ]

    def reply(n: int, messages: list[dict[str, Any]]) -> dict[str, Any]:
        if n == 2:
            assert not (ws / name).exists(), "mezzo documento non è un documento"
            seen.append(messages[-1]["content"])
        return steps[n - 1]

    _scripted(monkeypatch, reply)
    done = _ask(_orchestrator(tmp_path), ws, f"Crea {name} con la guida del programma")
    assert "append=true" in seen[0] and "cella uno" in seen[0]
    text = " ".join(t for *_, t in _pdf_texts(ws / name)) if kind == "pdf" else " ".join(t.text or "" for t in _word(ws / name).iter(f"{W}t"))
    assert "primo testo" in text and "cella tre" in text and "ultimo testo" in text and "cella tr " not in text
    assert "incomplet" not in done.answer
    assert [s.saved_file for s in done.steps if s.saved_file] == [name]


def test_a_document_left_unfinished_is_saved_with_a_warning(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (ws / "dati.txt").write_text("x", encoding="utf-8")
    steps = [_cut_call("export_pdf", "g.pdf", "# Guida\n\nprimo testo\n\nsecondo te"), _answer("Ecco.")]
    _scripted(monkeypatch, lambda n, _m: steps[n - 1])
    done = _ask(_orchestrator(tmp_path), ws, "Crea un pdf")
    assert "primo testo" in " ".join(t for *_, t in _pdf_texts(ws / "g.pdf"))
    assert "g.pdf" in done.answer and "incomplet" in done.answer


def test_a_long_pdf_written_in_the_answer_is_whole(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (ws / "dati.txt").write_text("x", encoding="utf-8")
    parts = [f"## Parte {i}\n\nTesto della parte {i}.\n\n" for i in range(1, 7)]
    cut = {"finish_reason": "length"}
    steps = [{**_answer("# Manuale\n\n" + "".join(parts[:3]) + "## Par"), **cut}, {**_answer(parts[3] + parts[4] + "## P"), **cut}, _answer(parts[5])]
    _scripted(monkeypatch, lambda n, _m: steps[n - 1])
    done = _ask(_orchestrator(tmp_path), ws, "Scrivi un manuale in pdf")
    texts = [t for *_, t in _pdf_texts(ws / "manuale.pdf")]
    assert [t for t in texts if t.startswith("Parte ")] == [f"Parte {i}" for i in range(1, 7)]
    assert "incomplet" not in done.answer


# --- The name asked for ---


@pytest.mark.parametrize(("request_text", "directive", "saved"), [
    ("Crea documentazione.pdf con la documentazione del progetto", "documento.pdf", "documentazione.pdf"),
    ("Scrivi la guida in pdf nel file docs/Guida-Utente.pdf", None, "docs/Guida-Utente.pdf"),
    ('Prepara un report pdf chiamato "Report di marzo.pdf"', "x.pdf", "Report di marzo.pdf"),
    ("Leggi vecchio.pdf e scrivi un report in pdf", "report.pdf", "report.pdf"),  # a file that is already there is a source
    ("Scrivi una guida in pdf", "guida-breve.pdf", "guida-breve.pdf"),
    ("[contesto] note su altro.pdf\n\n[USER_QUERY]\nScrivi una guida in pdf", "guida-breve.pdf", "guida-breve.pdf"),
    ("Unisci a.pdf e b.pdf e fai un pdf di sintesi", "sintesi.pdf", "sintesi.pdf"),
])
def test_the_file_gets_the_name_the_person_asked_for(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, request_text: str, directive: str | None, saved: str) -> None:
    (ws / "vecchio.pdf").write_bytes(b"%PDF-1.4 vecchio")
    head = f"<!-- SAVE_PDF: {directive} -->\n" if directive else ""
    _scripted(monkeypatch, lambda _n, _m: _answer(f"{head}# Titolo del documento\n\n{LONG}"))
    done = _ask(_orchestrator(tmp_path), ws, request_text)
    assert [s.saved_file for s in done.steps if s.saved_file] == [saved]
    assert (ws / saved).is_file() and (ws / "vecchio.pdf").read_bytes() == b"%PDF-1.4 vecchio"


@pytest.mark.parametrize("remembered", [
    "assistant: posso creare un documento PDF, una guida in Word o un foglio Excel",
    "user: scrivi una guida in pdf",
    "user: crea un file excel con le spese",
])
def test_what_prism_remembers_is_not_a_request(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, remembered: str) -> None:
    offered: list[set[str]] = []

    def fake(_self: Any, _spec: Any, _messages: Any, tools: list[dict[str, Any]] | None, *_a: Any, **_k: Any) -> dict[str, Any]:
        offered.append({t["function"]["name"] for t in tools or []})
        return _answer(f"# Le versioni\n\n## La più recente\n\n{LONG}\n\n| Versione | Data |\n| --- | --- |\n| 3.15 | ottobre |")

    monkeypatch.setattr(AgentOrchestrator, "_call_llm", fake)
    done = _ask(_orchestrator(tmp_path), ws, f"[HYBRID BC MEMORY]\n[T1] {remembered}\n\n[USER_QUERY]\nQual è l'ultima versione di Python?")
    assert [p.name for p in ws.iterdir()] == [] and not done.steps
    assert "write_file" in offered[0], "gli strumenti sono quelli di sempre"


@pytest.mark.parametrize(("tool", "kind", "ext"), [("export_pdf", "PDF", "pdf"), ("export_docx", "documento Word", "docx"), ("write_file", "documento Word", "docx")])
def test_a_name_the_model_misspells_goes_back_to_the_one_asked_for(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, tool: str, kind: str, ext: str) -> None:
    (ws / "dati.txt").write_text("x", encoding="utf-8")
    results: list[str] = []

    def reply(n: int, messages: list[dict[str, Any]]) -> dict[str, Any]:
        results.append(str(messages[-1]["content"]))
        parts = [{"content": "# Guida\n\nprimo testo\n"}, {"content": "## Due\n\nsecondo testo\n", "append": True}]
        return _call(tool, {"path": f"documentation.{ext}", **parts[n - 1]}, f"c{n}") if n <= 2 else _answer("Fatto.")

    _scripted(monkeypatch, reply)
    done = _ask(_orchestrator(tmp_path), ws, f"Leggi dati.txt e crea un {kind} con la guida. Salvalo come documentazione.{ext}.")
    assert sorted(p.name for p in ws.iterdir() if p.is_file()) == ["dati.txt", f"documentazione.{ext}"]
    assert [s.saved_file for s in done.steps] == [f"documentazione.{ext}"] * 2
    written = ws / f"documentazione.{ext}"
    texts = [t for *_, t in _pdf_texts(written)] if ext == "pdf" else [t.text for t in _word(written).iter(f"{W}t")]
    assert "primo testo" in texts and "secondo testo" in texts
    assert f"non documentation.{ext}" in results[1] and f"documentazione.{ext}" in results[1], "il modello deve sapere come si chiama davvero"


@pytest.mark.parametrize(("request_text", "chosen"), [
    ("Crea un PDF per ogni mese, il primo è report_01.pdf", "report_02.pdf"),
    ("Crea la guida in PDF: documentazione.pdf, più un riassunto a parte", "riassunto.pdf"),
    ("Crea documentazione.pdf e la versione inglese documentation.pdf", "documentation.pdf"),
    ("Salva il PDF nella cartella docs come guida.pdf", "docs/guida.pdf"),
])
def test_a_different_document_keeps_its_own_name(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, request_text: str, chosen: str) -> None:
    (ws / "dati.txt").write_text("x", encoding="utf-8")
    _scripted(monkeypatch, lambda n, _m: _call("export_pdf", {"path": chosen, "content": "# G\n\ntesto\n"}) if n == 1 else _answer("Fatto."))
    done = _ask(_orchestrator(tmp_path), ws, f"Leggi dati.txt. {request_text}")
    assert [s.saved_file for s in done.steps if s.saved_file][0] == chosen


def test_a_misspelled_name_never_replaces_a_document_already_written(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (ws / "dati.txt").write_text("x", encoding="utf-8")
    names = ["documentazione.pdf", "documentation.pdf"]
    _scripted(monkeypatch, lambda n, _m: _call("export_pdf", {"path": names[n - 1], "content": f"# G\n\ntesto {n}\n"}, f"c{n}") if n <= 2 else _answer("Fatto."))
    _ask(_orchestrator(tmp_path), ws, "Leggi dati.txt, crea un PDF con la guida e salvalo come documentazione.pdf")
    assert "testo 1" in [t for *_, t in _pdf_texts(ws / "documentazione.pdf")] and (ws / "documentation.pdf").is_file()


def test_a_project_made_only_of_folders_can_be_read_for_its_pdf(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (ws / "src" / "core").mkdir(parents=True)
    (ws / "src" / "core" / "storage.txt").write_text("tabella memory_items", encoding="utf-8")
    steps = [_call("read_file", {"path": "src/core/storage.txt"}), _call("export_pdf", {"path": "guida.pdf", "content": "# G\n\nmemory_items\n"}, "d")]
    _scripted(monkeypatch, lambda n, _m: steps[n - 1] if n <= 2 else _answer("Fatto."))
    done = _ask(_orchestrator(tmp_path), ws, "Crea un PDF con la documentazione di questo progetto")
    assert [(s.tool, s.status) for s in done.steps] == [("read_file", "executed"), ("export_pdf", "executed")]


@pytest.mark.parametrize(("path", "right"), [
    ("documentation", "documentazione.pdf"), ("/documentation.pdf", "documentazione.pdf"), ("docs\\documentation.pdf", "docs/documentazione.pdf"),
    ("/", None), (".", None), ("..", None), ("../documentation.pdf", None), ("output.pdf", None),
])
def test_odd_paths_are_understood_or_left_alone(ws: Path, path: str, right: str | None) -> None:
    request = "Salva la guida come documentazione.pdf"
    assert documents.meant_name(request, ws, ".pdf", path) == right
    (ws / "documentazione.pdf").write_bytes(b"%PDF-1.4 della persona")
    assert documents.meant_name(request, ws, ".pdf", path) is None


def test_a_word_document_written_in_the_answer_is_saved(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (ws / "dati.txt").write_text("x", encoding="utf-8")
    seen: list[str] = []
    _scripted(monkeypatch, lambda _n, m: seen.append(m[0]["content"]) or _answer(f"# Proposta commerciale\n\n{LONG}"))
    done = _ask(_orchestrator(tmp_path), ws, "Crea un documento Word con la proposta: proposta.docx")
    assert [s.saved_file for s in done.steps if s.saved_file] == ["proposta.docx"] and _word(ws / "proposta.docx") is not None
    assert "export_docx" in seen[0]


@pytest.mark.parametrize("request_text", ["Scrivi una funzione che conta ogni word in un testo", "write a parser that splits word by word", "Leggi contratto.docx e dimmi la data"])
def test_word_is_not_guessed_from_ordinary_requests(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, request_text: str) -> None:
    _scripted(monkeypatch, lambda _n, _m: _answer(f"# Risposta\n\n{LONG}"))
    assert not _ask(_orchestrator(tmp_path), ws, request_text).steps
