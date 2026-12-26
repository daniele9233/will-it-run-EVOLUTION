"""A new message finds the work of the ones before it: files read, commands run, results. Not only the words of the chat."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_agent_resume import SPEC, _World
from test_agent_tools_and_reasoning import TOKEN, _answer, _call, ws  # noqa: F401
from test_long_tasks import _is_summary, _well_formed

from memory_engine.server import create_app
from prism_core import follow_up
from prism_core.agent import AgentOrchestrator

SECRET = "PORTA_SEGRETA = 48151"


class _Chat(_World):
    """The chat as the window sends it: the words said so far, and which answer the new message follows."""

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.said: list[dict[str, Any]] = []
        self.context = "Cartella: progetto\n- a.py\n- b.py"

    def ask(self, text: str, run_id: str, *replies: Any, follows: str | None = None, **kwargs: Any) -> Any:
        self.model(*replies)
        self.said.append({"role": "user", "content": text})
        spec = kwargs.pop("spec", dict(SPEC))
        res = self.agent.start_turn(
            session_id="s", project_key="p", messages=[{"role": "system", "content": self.context}, *self.said],
            workspace=str(kwargs.pop("workspace", self.ws)), model_spec=spec, progress_id=run_id, follows=follows, **kwargs,
        )
        self.said.append({"role": "assistant", "content": res.answer})
        return res

    def last(self) -> list[dict[str, Any]]:
        return self.sent[-1]

    def text(self) -> str:
        return json.dumps(self.last(), ensure_ascii=False)


@pytest.fixture
def chat(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> _Chat:  # noqa: F811
    (ws / "a.py").write_text(f"{SECRET}\n", encoding="utf-8")
    (ws / "b.py").write_text("ALTRO = 2\n", encoding="utf-8")
    return _Chat(tmp_path, ws, monkeypatch)


def _read(chat: _Chat, path: str = "a.py", run_id: str = "r1", **kwargs: Any) -> None:
    chat.ask(f"Leggi {path}", run_id, _call("read_file", {"path": path}, f"lettura-{run_id}"), _answer("Letto."), **kwargs)


def test_the_next_message_still_has_what_was_read(chat: _Chat) -> None:
    _read(chat)
    before = chat.last()
    chat.ask("Che porta usa?", "r2", _answer("48151"), follows="r1")
    assert SECRET in chat.text() and chat.last()[-1]["content"].endswith("Che porta usa?")
    assert chat.last()[: len(before)] == before, "l'inizio non cambia: il modello non deve rileggerlo"
    _well_formed(chat.last())


def test_what_a_local_model_thought_stays_where_it_was(chat: _Chat) -> None:
    """The formats of the models keep it: without it the engine reads again all that came after, web pages included."""
    chat.ask("Leggi a.py", "r1", {**_call("read_file", {"path": "a.py"}), "reasoning": "Apro il file."}, {**_answer("Letto."), "reasoning": "Ora rispondo."})
    before = chat.last()
    chat.ask("Che porta usa?", "r2", _answer("48151"), follows="r1")
    assert chat.last()[: len(before)] == before
    assert [m.get("reasoning_content") for m in chat.last() if m["role"] == "assistant"] == ["Apro il file.", "Ora rispondo."]


def test_what_a_cloud_model_thought_is_not_sent_back_with_the_next_message(chat: _Chat) -> None:
    cloud = {"mode": "cloud", "cloud_model": "openai:prova", "ctx_size": 32768}
    chat.ask("Leggi a.py", "r1", {**_call("read_file", {"path": "a.py"}), "reasoning": "Apro il file."}, {**_answer("Letto."), "reasoning": "Ora rispondo."}, spec=cloud)
    chat.ask("Che porta usa?", "r2", _answer("48151"), follows="r1", spec=cloud)
    assert SECRET in chat.text() and "reasoning_content" not in chat.text(), "alcuni servizi lo rifiutano"


def test_it_is_still_there_after_a_restart_and_many_messages_later(chat: _Chat) -> None:
    _read(chat)
    chat.restart()
    chat.ask("Bene", "r2", _answer("Ok"), follows="r1")
    chat.restart()
    chat.ask("Che porta?", "r3", _answer("48151"), follows="r2")
    assert SECRET in chat.text() and [m["content"] for m in chat.last() if m["role"] == "assistant" and m["content"]] == ["Letto.", "Ok"]
    _well_formed(chat.last())


def test_asking_again_goes_back_to_the_answer_before(chat: _Chat) -> None:
    _read(chat)
    _read(chat, "b.py", "r2", follows="r1")
    del chat.said[-2:]
    chat.ask("Domanda cambiata", "r3", _answer("Ok"), follows="r1")
    assert SECRET in chat.text() and "ALTRO = 2" not in chat.text() and "Leggi b.py" not in chat.text()
    del chat.said[:]
    chat.ask("Da capo", "r4", _answer("Ok"))
    assert SECRET not in chat.text(), "il primo messaggio riscritto non segue nessuna risposta"


def test_an_answer_unknown_to_the_agent_starts_from_the_words_of_the_chat(chat: _Chat) -> None:
    _read(chat)
    chat.ask("E adesso?", "r2", _answer("Ok"), follows="mai-vista")
    assert SECRET not in chat.text() and [m["role"] for m in chat.last()] == ["system", "user", "assistant", "user"]


def test_what_was_said_without_the_agent_is_added(chat: _Chat) -> None:
    _read(chat)
    chat.said += [{"role": "user", "content": "Ciao"}, {"role": "assistant", "content": "Ciao a te"}]
    chat.ask("E la porta?", "r2", _answer("48151"), follows="r1", newer=3)
    assert SECRET in chat.text() and [m["content"] for m in chat.last()[-3:]] == ["Ciao", "Ciao a te", "E la porta?"]
    _well_formed(chat.last())


def test_a_file_changed_by_someone_else_is_told(chat: _Chat) -> None:
    _read(chat)
    _read(chat, "b.py", "r2", follows="r1")
    time.sleep(0.02)
    (chat.ws / "a.py").write_text("PORTA = 99999\n", encoding="utf-8")
    chat.ask("Che porta usa?", "r3", _answer("Ok"), follows="r2")
    told = chat.last()[-1]["content"]
    assert "a.py" in told and "b.py" not in told and "rilegg" in told.lower()
    chat.ask("E ora?", "r4", _answer("Ok"), follows="r3")
    assert "a.py" not in chat.last()[-1]["content"], "si dice una volta sola"


def test_a_file_changed_by_the_agent_itself_is_not_told(chat: _Chat) -> None:
    chat.ask("Cambia", "r1", _call("read_file", {"path": "a.py"}, "c1"),
             _call("edit_file", {"path": "a.py", "old_string": "48151", "new_string": "162342"}, "c2"), _answer("Fatto."), _answer("Fatto."), _answer("Fatto."))
    chat.ask("Ok", "r2", _answer("Ok"), follows="r1")
    assert chat.last()[-1]["content"] == "Ok"


def test_a_small_change_of_context_does_not_touch_the_beginning(chat: _Chat) -> None:
    _read(chat)
    first = chat.last()[0]
    chat.context = "Cartella: progetto\n- a.py\n- nuovo.py"
    chat.ask("Ok", "r2", _answer("Ok"), follows="r1")
    told = chat.last()[-1]["content"]
    assert chat.last()[0] == first and "- nuovo.py" in told and "- b.py" in told and "- a.py" not in told
    chat.ask("Ok", "r3", _answer("Ok"), follows="r2")
    assert chat.last()[-1]["content"] == "Ok", "si dice una volta sola"


def test_a_very_different_context_takes_the_place_of_the_old_one(chat: _Chat) -> None:
    _read(chat)
    chat.context = "\n".join(f"- file{n}.py" for n in range(200))
    chat.ask("Ok", "r2", _answer("Ok"), follows="r1")
    assert "- file150.py" in chat.last()[0]["content"] and "- b.py" not in chat.last()[0]["content"] and SECRET in chat.text()
    assert chat.last()[-1]["content"] == "Ok"


def test_another_folder_starts_from_the_words_of_the_chat(chat: _Chat, tmp_path: Path) -> None:
    _read(chat)
    (tmp_path / "altro").mkdir()
    chat.ask("Ok", "r2", _answer("Ok"), follows="r1", workspace=tmp_path / "altro")
    assert SECRET not in chat.text()


def test_what_a_local_model_read_does_not_go_to_a_cloud_one(chat: _Chat) -> None:
    _read(chat)
    chat.ask("Ok", "r2", _answer("Ok"), follows="r1", spec={"mode": "cloud", "cloud_model": "cloud:claude:x"})
    assert SECRET not in chat.text() and "Letto." in chat.text()


def test_pictures_are_left_out_when_the_model_was_started_without_its_eyes(chat: _Chat) -> None:
    picture = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}
    chat.model(_answer("Un gatto."))
    chat.agent.start_turn(session_id="s", project_key="p", workspace=str(chat.ws), model_spec=dict(SPEC), progress_id="r1", vision_capable=True,
                          messages=[{"role": "system", "content": chat.context}, {"role": "user", "content": [{"type": "text", "text": "Cosa vedi?"}, picture]}])
    chat.said = [{"role": "user", "content": "Cosa vedi?"}, {"role": "assistant", "content": "Un gatto."}]
    chat.ask("Che colore?", "r2", _answer("Nero"), follows="r1", vision_capable=True, needs_vision=True)
    assert "base64,AAAA" in chat.text()
    chat.ask("Ok", "r3", _answer("Ok"), follows="r2", vision_capable=True)
    assert "base64,AAAA" not in chat.text() and "Cosa vedi?" in chat.text()


def test_work_stopped_and_taken_up_again_is_remembered_whole(chat: _Chat) -> None:
    _read(chat)

    def stop(*_: Any) -> dict[str, Any]:
        chat.agent.cancel("r2")
        return _answer("")

    chat.ask("Leggi b.py", "r2", _call("read_file", {"path": "b.py"}, "c2"), stop, follows="r1")
    chat.ask("continua", "r3", _answer("Fatto."), continue_run="r2")
    chat.ask("Tutto?", "r4", _answer("Sì"), follows="r3")
    assert SECRET in chat.text() and "ALTRO = 2" in chat.text()
    _well_formed(chat.last())


def test_a_long_chat_is_summarised_not_lost(chat: _Chat) -> None:
    (chat.ws / "a.py").write_text("x = 1\n" * 2_000, encoding="utf-8")
    spec = {**SPEC, "ctx_size": 12_000, "max_tokens": 1_000}
    _read(chat, spec=dict(spec))
    follows = "r1"
    for n in range(2, 6):
        (chat.ws / f"f{n}.py").write_text(f"y{n} = 1\n" * 1_500, encoding="utf-8")
        chat.ask(f"Leggi f{n}.py", f"r{n}", *[lambda _s, m: _answer("RIASSUNTO") if _is_summary(m) else (
            _answer("Letto.") if m[-1]["role"] == "tool" else _call("read_file", {"path": "f2.py"}, uuid.uuid4().hex))] * 6, follows=follows, spec=dict(spec))
        follows = f"r{n}"
        _well_formed(chat.last())
    assert "RIASSUNTO" in chat.text()


def test_the_tools_of_the_chat_do_not_come_and_go(chat: _Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []

    def fake(_self: Any, _spec: Any, _messages: Any, tools: Any) -> dict[str, Any]:
        seen.append([tool["function"]["name"] for tool in tools or []])
        return _answer("Ok")

    monkeypatch.setattr(chat, "model", lambda *_: monkeypatch.setattr(AgentOrchestrator, "_call_llm", fake))
    chat.ask("Usa il browser", "r1", include_computer_use=True)
    chat.ask("Grazie", "r2", follows="r1")
    assert "browser_navigate" in seen[0] and seen[1] == seen[0]


def test_a_deleted_chat_leaves_nothing_and_the_list_stays_short(chat: _Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    _read(chat)
    chat.agent.discard_session("s")
    chat.ask("Ok", "r2", _answer("Ok"), follows="r1")
    assert SECRET in chat.text(), "togliere il lavoro a metà non tocca quello finito"
    chat.agent.forget_session("s")
    chat.ask("Ok", "r3", _answer("Ok"), follows="r2")
    assert SECRET not in chat.text()
    monkeypatch.setattr("prism_core.agent_runs.MAX_HISTORIES", 3)
    for n in range(6):
        chat.model(_answer("Ok"))
        chat.agent.start_turn(session_id=f"altra{n}", project_key="p", messages=[{"role": "user", "content": "x"}], workspace=str(chat.ws), model_spec=dict(SPEC))
    with sqlite3.connect(chat.db) as db:
        assert db.execute("SELECT COUNT(*) FROM agent_history").fetchone()[0] == 3
        assert "gettone-segreto" not in str(db.execute("SELECT * FROM agent_history").fetchall())


def test_the_app_says_which_answer_a_message_follows(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    (ws / "a.py").write_text(SECRET, encoding="utf-8")
    sent: list[str] = []

    def fake(_self: Any, _spec: Any, messages: list[dict[str, Any]], _tools: Any) -> dict[str, Any]:
        sent.append(json.dumps(messages))
        return _call("read_file", {"path": "a.py"}) if messages[-1]["content"] == "leggi" else _answer("Ok")

    monkeypatch.setattr(AgentOrchestrator, "_call_llm", fake)
    first, head = str(uuid.UUID(int=1)), {"Authorization": f"Bearer {TOKEN}"}
    with TestClient(create_app(db_path=tmp_path / "m.sqlite3", api_token=TOKEN)) as client:
        def turn(text: str, **more: Any) -> dict[str, Any]:
            body = {"session_id": "s", "messages": [{"role": "user", "content": text}], "workspace": str(ws), "model_spec": SPEC, **more}
            return client.post("/v1/agent/turn", headers=head, json=body).json()

        assert turn("leggi", progress_id=first)["run_id"] == first
        turn("e poi", follows=first, newer=1, progress_id=str(uuid.UUID(int=2)))
        assert SECRET in sent[-1]
        client.delete("/v1/agent/unfinished?session_id=s&forget=true", headers=head)
        turn("e poi", follows=first, newer=1)
        assert SECRET not in sent[-1]


@pytest.mark.parametrize(("old", "new", "told"), [
    ("a\nb", "a\nb", ""),
    ("a\nb", "a\nc", "c"),
    ("", "a", "a"),
    ("a", "\n".join(map(str, range(300))), None),
])
def test_only_what_changed_is_told(old: str, new: str, told: str | None) -> None:
    said = follow_up.changed_context(old, new)
    assert said is None if told is None else (said == "" if told == "" else told in said)


def test_a_file_read_in_an_earlier_message_counts_as_read(chat: _Chat) -> None:
    _read(chat)
    chat.ask("Leggi a.py e dimmi la porta", "r2", _answer("In a.py la porta è 48151."), follows="r1")
    assert chat.said[-1]["content"] == "In a.py la porta è 48151.", "non serve aprirlo di nuovo"


def test_the_private_folder_of_a_deleted_chat_goes_only_when_empty(chat: _Chat) -> None:
    from pathlib import Path

    for name, keeps in (("vuota", False), ("piena", True)):
        folder = chat.ws.parent / name
        folder.mkdir()
        if keeps:
            (folder / "nota.txt").write_text("mia")
        chat.agent.runs.recall = lambda _session, folder=folder: type("R", (), {"workspace": str(folder)})()  # type: ignore[method-assign]
        chat.agent.forget_session(name)
        assert Path(folder).exists() is keeps
