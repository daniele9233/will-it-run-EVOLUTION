"""An answer about a file that no tool opened is not accepted: the model is sent back to read it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from test_agent_tools_and_reasoning import _answer, _call, _orchestrator, _scripted, ws  # noqa: F401

from prism_core.agent import AgentOrchestrator, AgentRunResponse

INVENTED = "Ho letto `src/storage.py` per intero. Crea le tabelle `nodes` ed `edges`."
ASK = "Leggi per intero src/storage.py, dall'inizio alla fine, e dimmi quali tabelle crea."
READ = ("read_file", {"path": "src/storage.py"})


@pytest.fixture
def project(ws: Path) -> Path:  # noqa: F811
    (ws / "src").mkdir()
    (ws / "src" / "storage.py").write_text("SCHEMA = 'CREATE TABLE memory_items (id INTEGER)'  # l'unica tabella\n", encoding="utf-8")
    (ws / "src" / "altro.py").write_text("print('un altro file del progetto di prova')\n", encoding="utf-8")
    return ws


def _play(
    tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch, request: str, replies: list[Any], *,
    orch: AgentOrchestrator | None = None, history: list[dict[str, str]] | None = None, **options: Any,
) -> tuple[AgentRunResponse, list[list[dict[str, Any]]]]:
    """Give the scripted replies one after the other; returns the result and what the model was sent each time."""
    sent: list[list[dict[str, Any]]] = []

    def reply(n: int, messages: list[dict[str, Any]]) -> dict[str, Any]:
        sent.append([dict(m) for m in messages])
        item = replies[min(n, len(replies)) - 1]
        return _answer(item) if isinstance(item, str) else _call(*item)

    _scripted(monkeypatch, reply)
    result = (orch or _orchestrator(tmp_path)).start_turn(
        session_id="s", project_key="p", messages=[*(history or []), {"role": "user", "content": request}], workspace=str(project),
        model_spec={"endpoint": "http://127.0.0.1:1"}, **options,
    )
    return result, sent


def test_a_file_never_opened_is_read_before_the_answer_is_accepted(tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result, sent = _play(tmp_path, project, monkeypatch, ASK, [INVENTED, READ, "Crea la tabella memory_items."])
    assert result.answer == "Crea la tabella memory_items." and [s.tool for s in result.steps] == ["read_file"]
    assert sent[1][-1]["role"] == "user" and "src/storage.py" in sent[1][-1]["content"] and "read_file" in sent[1][-1]["content"]


def test_a_claim_is_checked_even_if_reading_was_not_asked(tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, sent = _play(tmp_path, project, monkeypatch, "quali tabelle ci sono?", [INVENTED, READ, "memory_items"])
    assert len(sent) == 3


def test_a_document_prism_just_wrote_is_not_a_file_never_opened(tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    done = "Ho letto `src/storage.py` e ho scritto tutto in `guida.pdf`."
    write = ("export_pdf", {"path": "guida.pdf", "content": "# Guida\n\nLa tabella memory_items.\n"})
    result, sent = _play(tmp_path, project, monkeypatch, "Leggi src/storage.py e crea guida.pdf con la documentazione.", [READ, write, done])
    assert (project / "guida.pdf").is_file() and len(sent) == 3 and result.answer == done


def test_an_answer_that_insists_carries_a_warning(tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result, sent = _play(tmp_path, project, monkeypatch, ASK, [INVENTED])
    assert len(sent) == 2 and result.answer.startswith(INVENTED)
    assert "Attenzione" in result.answer and "src/storage.py" in result.answer.split("Attenzione")[1]


@pytest.mark.parametrize(("request_text", "replies"), [
    (ASK, [READ, INVENTED]),
    (ASK, [("grep", {"pattern": "CREATE TABLE"}), INVENTED]),
    (ASK, [("run_python", {"code": "print(len(open('src/storage.py').read()))"}), INVENTED]),
    ("non leggere src/storage.py, rispondi a memoria", ["Va bene, non l'ho aperto."]),
    ("cosa contiene?", ["Non ho letto src/storage.py: dimmi se vuoi che lo apra."]),
    ("cosa contiene?", ["Ho letto la tua domanda. Le tabelle stanno in src/storage.py."]),
    ("Leggi src/manca.py e riassumilo", ["src/manca.py non esiste nel progetto."]),
    ("ricorda: src/storage.py non va toccato. Rispondi solo ok.", ["ok"]),
])
def test_honest_answers_are_left_alone(
    tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch, request_text: str, replies: list[Any],
) -> None:
    result, sent = _play(tmp_path, project, monkeypatch, request_text, replies, trust_session=True)
    assert len(sent) == len(replies) and result.answer == replies[-1]


def test_a_file_whose_text_is_in_the_message_counts_as_read(tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = f"Leggi src/storage.py:\n{(project / 'src' / 'storage.py').read_text(encoding='utf-8')}"
    assert len(_play(tmp_path, project, monkeypatch, request, [INVENTED])[1]) == 1


def test_a_file_read_earlier_in_the_chat_may_be_mentioned(tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    orch = _orchestrator(tmp_path)
    _play(tmp_path, project, monkeypatch, ASK, [READ, INVENTED], orch=orch)
    recap = "In questa chat ho letto src/storage.py e nient'altro."
    assert _play(tmp_path, project, monkeypatch, "quali file hai letto?", [recap], orch=orch)[0].answer == recap
    # asked to read it again, it has to: the earlier text is no longer in front of the model
    assert len(_play(tmp_path, project, monkeypatch, ASK, [INVENTED, READ, INVENTED], orch=orch)[1]) == 3


GUESSED = "Le tabelle le crea `make_tables()` in `src/storage.py`, chiamata da `src/altro.py`."


def test_functions_guessed_from_the_file_names_are_looked_up_first(tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    inventory = "[FILE]\nsrc/storage.py\nsrc/altro.py\n\n[USER_QUERY]\nchi crea le tabelle?"
    result, sent = _play(tmp_path, project, monkeypatch, inventory, [GUESSED, READ, "Le crea lo SCHEMA di src/storage.py."])
    assert result.answer == "Le crea lo SCHEMA di src/storage.py." and len(sent) == 3
    assert "src/storage.py, src/altro.py" in sent[1][-1]["content"] and "find_code" in sent[1][-1]["content"]


MEMORY = """[HYBRID_BC_MEMORY]
- [EPI T1 s=0.80] [T1 assistant] Le tabelle:

- le crea `make_tables()` in `src/storage.py`
- [EPI T2 s=0.71] [T2 user] in src/storage.py c'è `drop_tables()`, non toccarla
- funzione principale (Concept): MANAGES -> questo processo è `make_tables (T1)
[/HYBRID_BC_MEMORY]

[USER_QUERY]
"""


def test_an_old_answer_found_in_the_memory_proves_nothing(tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert len(_play(tmp_path, project, monkeypatch, MEMORY + "chi crea le tabelle?", [GUESSED, READ, "SCHEMA"])[1]) == 3


def test_what_the_person_said_is_not_a_guess(tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    known = "`drop_tables()` in src/storage.py, me l'hai detto tu."
    assert len(_play(tmp_path, project, monkeypatch, MEMORY + "cosa non devo toccare?", [known])[1]) == 1


def test_a_function_with_an_ordinary_name_is_a_guess_too(tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    guess = "Ecco i file e le funzioni:\n- `run`: il ciclo principale\n- `src/storage.py`"
    assert len(_play(tmp_path, project, monkeypatch, "chi crea le tabelle?", [guess, READ, "SCHEMA"])[1]) == 3


def test_prism_shows_what_the_guessed_files_really_contain(tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (project / "src" / "altro.py").write_text("API_KEY = 'sk-abcdefghijklmnopqrstuvwxyz123456'\n\ndef build_schema(path):\n    pass\n", encoding="utf-8")
    result, sent = _play(tmp_path, project, monkeypatch, "[memoria]\n\n[USER_QUERY]\nchi crea le tabelle?", [GUESSED, "`build_schema()` in `src/altro.py`."])
    told = sent[1][-1]["content"]
    assert "src/altro.py\n" in told and "\n  3: def build_schema(path):" in told and told.endswith("chi crea le tabelle?") and "[memoria]" not in told
    assert "sk-abcdef" not in told
    assert result.answer == "`build_schema()` in `src/altro.py`." and len(sent) == 2  # no tool needed, no warning


def test_the_warning_names_every_file_nobody_opened(tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (project / "src" / "storage.py").write_text("def make_schema():\n    pass\n", encoding="utf-8")
    first = "Le crea `make_tables()` in `src/storage.py`."
    result, _ = _play(tmp_path, project, monkeypatch, "chi crea le tabelle?", [first, "`make_schema()` in `src/storage.py`, avviata da `run_all()` in `src/altro.py`."])
    warning = result.answer.split("Attenzione")[1]
    assert "src/altro.py" in warning and "src/storage.py" in warning and "senza averne letto il codice" in warning


def test_an_answer_that_keeps_guessing_says_so(tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result, sent = _play(tmp_path, project, monkeypatch, "chi crea le tabelle?", [GUESSED])
    assert len(sent) == 2 and "Attenzione" in result.answer


@pytest.mark.parametrize(("request_text", "replies"), [
    ("chi crea le tabelle?", [("find_code", {"query": "create table schema"}), GUESSED]),
    ("chi crea le tabelle?", [READ, GUESSED]),
    ("`make_tables()` è in src/storage.py?", ["Sì, `make_tables()` di src/storage.py, come dici tu."]),
    ("quali file ci sono?", ["Ci sono `src/storage.py` e `src/altro.py`."]),
    ("come lo avvio?", ["Esegui `python src/altro.py`."]),
    ("scrivimi un esempio", ["Per esempio:\n```python\n# src/altro.py\ndef new_helper():\n    pass\n```"]),
    ("crea un modulo", ["Metterei `new_helper()` in `src/nuovo.py`, che ancora non esiste."]),
    ("chi crea le tabelle? rispondi senza aprire i file", [GUESSED]),
])
def test_answers_that_guess_nothing_about_a_file_are_left_alone(
    tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch, request_text: str, replies: list[Any],
) -> None:
    result, sent = _play(tmp_path, project, monkeypatch, request_text, replies)
    assert len(sent) == len(replies) and result.answer == replies[-1]


def test_code_shown_by_the_map_counts_as_read(tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (project / "src" / "storage.py").write_text(
        "def make_tables():\n    return 'CREATE TABLE memory_items'\n" + "\n" * 90 + "LONGEST_LINE_OF_THE_FILE = 'far away from the function, so the map does not show it'\n", encoding="utf-8")
    replies = [("find_code", {"query": "make_tables"}), "Ho letto src/storage.py: `make_tables()` crea memory_items."]
    assert len(_play(tmp_path, project, monkeypatch, "chi crea le tabelle?", replies)[1]) == 2


def test_words_of_the_app_around_the_request_do_not_count(tmp_path: Path, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = "[memoria] Leggi src/storage.py\n\n[USER_QUERY]\nciao"
    assert len(_play(tmp_path, project, monkeypatch, request, ["Ciao!"])[1]) == 1
