"""A long task survives the end of Prism, a stop and the person's second thoughts, without doing anything twice."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_agent_tools_and_reasoning import TOKEN, _answer, _call, ws  # noqa: F401
from test_long_tasks import _is_summary, _well_formed

from memory_engine.server import create_app
from prism_core import documents
from prism_core.agent import AgentOrchestrator
from prism_core.agent_runs import RunStore
from prism_core.cloud import CloudVault
from prism_core.tools import ApprovalManager

SPEC = {"endpoint": "http://127.0.0.1:1", "token": "gettone-segreto", "ctx_size": 40_000, "max_tokens": 4096}


class _PowerCut(BaseException):
    """Prism is closed here: nothing after this point runs."""


class _World:
    """The same data folder across restarts of Prism, with a scripted model."""

    def __init__(self, tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
        self.db, self.ws, self.patch = tmp_path / "core.sqlite3", ws, monkeypatch
        self.sent: list[list[dict[str, Any]]] = []
        self.restart()

    def restart(self) -> None:
        documents._drafts.clear()
        self.agent = AgentOrchestrator(approvals=ApprovalManager(), cloud_vault=CloudVault(), runs=RunStore(self.db))

    def model(self, *replies: Any) -> None:
        script = list(replies)

        def fake(_self: Any, spec: dict[str, Any], messages: list[dict[str, Any]], _tools: Any) -> dict[str, Any]:
            self.sent.append(json.loads(json.dumps(messages)))
            reply = script.pop(0)
            if isinstance(reply, BaseException):
                raise reply
            return reply(spec, messages) if callable(reply) else reply

        self.patch.setattr(AgentOrchestrator, "_call_llm", fake)

    def turn(self, text: str | None = "Lavora sul progetto", **kwargs: Any) -> Any:
        messages = [] if text is None else [{"role": "user", "content": text}]
        return self.agent.start_turn(session_id="s", project_key="p", messages=messages, workspace=str(self.ws), model_spec=dict(SPEC), **kwargs)

    def ask(self, text: str, *replies: Any, **kwargs: Any) -> Any:
        """One message, or none to go on, with what the model will say."""
        self.model(*replies)
        return self.turn(text or None, **kwargs)

    def cut(self, *replies: Any, **kwargs: Any) -> None:
        self.model(*replies, _PowerCut())
        with pytest.raises(_PowerCut):
            self.turn(**kwargs)
        self.restart()


@pytest.fixture
def world(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> _World:  # noqa: F811
    return _World(tmp_path, ws, monkeypatch)


def test_a_task_cut_by_the_end_of_prism_goes_on_from_there(world: _World) -> None:
    world.cut(_call("write_file", {"path": "a.txt", "content": "uno"}, "c1"), _call("write_file", {"path": "b.txt", "content": "due"}, "c2"))
    (run,) = world.agent.unfinished()
    assert run["session_id"] == "s" and run["state"] == "interrupted" and run["request"] == "Lavora sul progetto" and len(run["steps"]) == 2
    (world.ws / "a.txt").write_text("toccato a mano", encoding="utf-8")
    world.model(_answer("Finito."), _answer("Finito."))  # the second time after reading the request again
    res = world.turn(None, continue_run=run["run_id"])
    assert res.status == "completed" and res.answer == "Finito." and [s.tool for s in res.steps] == ["write_file", "write_file"]
    assert (world.ws / "a.txt").read_text(encoding="utf-8") == "toccato a mano", "un passo già fatto non si ripete"
    _well_formed(world.sent[-1])
    assert any(m.get("tool_call_id") == "c2" for m in world.sent[-1]) and world.agent.unfinished() == []


def test_an_action_cut_in_the_middle_is_checked_not_repeated(world: _World) -> None:
    calls = _call("run_python", {"code": "print(1)"}, "c1")
    calls["tool_calls"] += _call("write_file", {"path": "dopo.txt", "content": "x"}, "c2")["tool_calls"]
    real = AgentOrchestrator._run_one_tool

    def cut(self: Any, run: Any, name: str, args: dict[str, Any]) -> Any:
        if name == "run_python":
            raise _PowerCut
        return real(self, run, name, args)

    world.patch.setattr(AgentOrchestrator, "_run_one_tool", cut)
    world.model(calls)
    with pytest.raises(_PowerCut):
        world.turn()
    world.restart()
    world.model(_answer("Controllato."))
    world.turn(None, continue_run=world.agent.unfinished()[0]["run_id"])
    told = next(m["content"] for m in world.sent[-1] if m.get("tool_call_id") == "c1")
    assert "controlla" in told and (world.ws / "dopo.txt").is_file(), "le azioni non ancora iniziate si fanno"
    _well_formed(world.sent[-1])


def test_a_question_waits_for_its_answer_across_a_restart(world: _World) -> None:
    (world.ws / "vecchio.txt").write_text("x", encoding="utf-8")
    world.model(_call("delete_file", {"path": "vecchio.txt"}))
    first = world.turn(progress_id="r1")
    assert first.status == "approval_required"
    world.restart()
    (run,) = world.agent.unfinished()
    assert run["state"] == "waiting" and run["approval"]["tool"] == "delete_file" and run["approval"]["reason"]
    world.model(_answer("Eliminato."))
    res = world.turn(None, continue_run="r1", decision="approved")
    assert res.status == "completed" and not (world.ws / "vecchio.txt").exists()


def test_the_question_can_be_refused_in_words(world: _World) -> None:
    (world.ws / "vecchio.txt").write_text("x", encoding="utf-8")
    world.model(_call("delete_file", {"path": "vecchio.txt"}))
    world.turn(progress_id="r1")
    world.restart()
    world.model(_answer("Va bene."))
    world.turn("No, tienilo e fanne una copia", continue_run="r1")
    assert (world.ws / "vecchio.txt").exists() and "fanne una copia" in json.dumps(world.sent[-1], ensure_ascii=False)
    _well_formed(world.sent[-1])


def test_no_key_or_address_is_written_down(world: _World) -> None:
    world.cut(_call("list_dir", {}, "c1"))
    stored = b"".join(p.read_bytes() for p in world.db.parent.glob("core.sqlite3*"))
    assert b"gettone-segreto" not in stored and b"127.0.0.1:1" not in stored


def test_a_finished_task_leaves_nothing(world: _World) -> None:
    world.model(_answer("Fatto."))
    world.turn()
    assert world.agent.unfinished() == []


def _stopping(world: _World, reply: dict[str, Any], run_id: str = "r1", **how: Any) -> Any:
    def stop(*_: Any) -> dict[str, Any]:
        world.agent.cancel(run_id, **how)
        return reply
    return stop


def test_after_a_stop_any_message_goes_on_with_what_was_done(world: _World) -> None:
    world.model(_call("read_file", {"path": "app.py"}, "c1"), _stopping(world, _answer("Stavo per cambiare il ti")))
    res = world.turn("Cambia il titolo", progress_id="r1")
    assert res.status == "cancelled" and res.answer == "Stavo per cambiare il ti"
    assert world.agent.unfinished()[0]["state"] == "stopped"
    world.restart()
    world.model(_answer("Ora in blu."))
    res = world.turn("No, cambia il colore", continue_run="r1", progress_id="r2")
    assert res.status == "completed" and res.run_id == "r2" and res.steps == []
    roles = [m["role"] for m in world.sent[-1]]
    assert roles == ["system", "user", "assistant", "tool", "assistant", "user"]
    assert world.sent[-1][-1]["content"].endswith("No, cambia il colore")


def test_a_file_attached_to_the_new_message_arrives_whole(world: _World) -> None:
    world.model(_stopping(world, _answer("Stavo per")))
    world.turn("Cambia il titolo", progress_id="r1")
    world.model(_answer("Letto."))
    world.turn("Testo del contratto allegato\n\n[USER_QUERY]\nUsa questo contratto", continue_run="r1", vision_capable=False)
    assert "Testo del contratto allegato" in world.sent[-1][-1]["content"]


def test_a_stop_between_two_actions_leaves_a_readable_conversation(world: _World) -> None:
    calls = _call("write_file", {"path": "a.txt", "content": "1"}, "c1")
    calls["tool_calls"] += _call("write_file", {"path": "b.txt", "content": "2"}, "c2")["tool_calls"]
    real = AgentOrchestrator._run_one_tool

    def stop_after(self: Any, run: Any, name: str, args: dict[str, Any]) -> Any:
        self.cancel("r1")
        return real(self, run, name, args)

    world.patch.setattr(AgentOrchestrator, "_run_one_tool", stop_after)
    world.model(calls)
    assert world.turn(progress_id="r1").status == "cancelled"
    assert not (world.ws / "b.txt").exists()
    world.model(_answer("Ok."))
    world.turn("vai avanti", continue_run="r1")
    _well_formed(world.sent[-1])


def test_closing_the_window_is_not_the_same_as_stopping(world: _World) -> None:
    world.model(_stopping(world, _answer(""), closed=True))
    world.turn(progress_id="r1")
    assert world.agent.unfinished()[0]["state"] == "interrupted"
    world.model(_answer("Finito."))
    assert world.turn(None, continue_run="r1").answer == "Finito."


def test_a_failed_answer_can_be_tried_again(world: _World) -> None:
    world.model(_call("write_file", {"path": "a.txt", "content": "1"}, "c1"), RuntimeError("il modello è caduto"))
    assert world.turn(progress_id="r1").status == "error"
    assert world.agent.unfinished()[0]["state"] == "error"
    world.model(_answer("Finito."))
    res = world.turn(None, continue_run="r1")
    assert res.answer == "Finito." and len(res.steps) == 1


def test_a_document_written_in_parts_can_be_finished_after_a_restart(world: _World) -> None:
    world.cut(_call("export_docx", {"path": "guida.docx", "content": "# Guida\n\n## Uno\n\nPrima parte."}, "c1"))
    world.model(_call("export_docx", {"path": "guida.docx", "content": "## Due\n\nSeconda parte.", "append": True}, "c2"), _answer("Fatto."))
    res = world.turn(None, continue_run=world.agent.unfinished()[0]["run_id"])
    assert [s.status for s in res.steps] == ["executed", "executed"], res.steps[-1].output


def test_a_model_that_does_not_see_goes_on_without_the_pictures(world: _World) -> None:
    world.model(_PowerCut())
    picture = [{"type": "text", "text": "guarda"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]
    with pytest.raises(_PowerCut):
        world.agent.start_turn(session_id="s", project_key="p", messages=[{"role": "user", "content": picture}], workspace=str(world.ws),
                               model_spec=dict(SPEC), vision_capable=True, progress_id="r1")
    world.restart()
    assert world.agent.unfinished()[0]["has_images"] is True
    world.model(_answer("Ok."))
    world.turn(None, continue_run="r1", vision_capable=False)
    assert "image_url" not in json.dumps(world.sent[-1]) and "guarda" in json.dumps(world.sent[-1])


def test_unfinished_tasks_can_be_thrown_away_and_old_ones_go_by_themselves(world: _World) -> None:
    world.cut()
    run = world.agent.unfinished()[0]
    world.agent.discard(run["run_id"])
    assert world.agent.unfinished() == [] and world.turn(None, continue_run=run["run_id"]).status == "error"
    world.cut()
    with sqlite3.connect(world.db) as db:
        db.execute("UPDATE agent_runs SET updated_at = ?", (time.time() - 60 * 86_400,))
    world.restart()
    assert world.agent.unfinished() == []


# --- Writing to the agent while it works ---


def _saying(world: _World, reply: Any, *words: str) -> Any:
    def say(*_: Any) -> Any:
        for text in words:
            assert world.agent.say("r1", text)
        return reply
    return say


def test_what_the_person_adds_is_read_at_the_next_step(world: _World) -> None:
    world.model(_saying(world, _call("list_dir", {}, "c1"), "usa il verde"), _answer("Fatto in verde."))
    res = world.turn(progress_id="r1")
    assert res.status == "completed" and res.unread == []
    assert world.sent[-1][-1]["role"] == "user" and "usa il verde" in world.sent[-1][-1]["content"]
    _well_formed(world.sent[-1])


def test_what_is_added_during_the_last_answer_is_given_back(world: _World) -> None:
    world.model(_saying(world, _answer("Fatto."), "e anche il titolo"))
    res = world.turn(progress_id="r1")
    assert res.answer == "Fatto." and res.unread == ["e anche il titolo"]
    assert world.agent.say("r1", "troppo tardi") is False


def test_words_added_before_a_question_wait_for_its_answer(world: _World) -> None:
    (world.ws / "vecchio.txt").write_text("x", encoding="utf-8")
    world.model(_saying(world, _call("delete_file", {"path": "vecchio.txt"}), "poi fai il blu"))
    assert world.turn(progress_id="r1").unread == []
    world.restart()
    world.model(_answer("Ok."))
    world.turn(None, continue_run="r1", decision="denied")
    assert "poi fai il blu" in json.dumps(world.sent[-1])


def test_added_words_survive_a_full_memory(world: _World) -> None:
    for i in range(6):
        (world.ws / f"f{i}.txt").write_text("parola " * 1600, encoding="utf-8")
    steps = iter(range(1, 60))

    def work(_spec: Any, messages: list[dict[str, Any]]) -> dict[str, Any]:
        if _is_summary(messages):
            return _answer("RIASSUNTO senza quel dettaglio")
        n = next(steps)
        if n == 1:
            assert world.agent.say("r1", "il colore è #12ab34")
        used = len(json.dumps(messages)) // 4
        return {**(_call("read_file", {"path": f"f{n % 6}.txt", "offset": n}, f"c{n}") if n < 25 else _answer("Fatto.")), "prompt_tokens": used, "completion_tokens": 10}

    world.model(*[work] * 60)
    assert world.turn(progress_id="r1").status == "completed"
    assert any("RIASSUNTO" in json.dumps(m) for m in world.sent) and "#12ab34" in json.dumps(world.sent[-1])


def test_the_answer_says_how_full_the_window_is_not_the_sum_of_the_steps(world: _World) -> None:
    (world.ws / "a.txt").write_text("uno", encoding="utf-8")
    world.model({**_call("read_file", {"path": "a.txt"}, "c1"), "prompt_tokens": 9000, "completion_tokens": 50},
                {**_answer("C'è scritto uno."), "prompt_tokens": 9100, "completion_tokens": 20})
    done = world.turn()
    assert (done.prompt_tokens, done.context_tokens) == (18100, 9120)


def test_the_app_can_list_continue_and_discard(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    R = {n: str(uuid.UUID(int=n)) for n in range(5)}
    head = {"Authorization": f"Bearer {TOKEN}"}
    arrived, go = threading.Event(), threading.Event()

    def fake(_self: Any, _spec: Any, _messages: Any, _tools: Any) -> dict[str, Any]:
        arrived.set()
        go.wait(10)
        return _answer("Fatto.")

    monkeypatch.setattr(AgentOrchestrator, "_call_llm", fake)
    with TestClient(create_app(db_path=tmp_path / "m.sqlite3", api_token=TOKEN)) as client:
        body = {"session_id": "s", "messages": [{"role": "user", "content": "ciao"}], "workspace": str(ws), "model_spec": SPEC, "progress_id": R[1]}
        done: dict[str, Any] = {}
        turn = threading.Thread(target=lambda: done.update(client.post("/v1/agent/turn", headers=head, json=body).json()))
        turn.start()
        assert arrived.wait(10)
        assert client.get("/v1/agent/unfinished", headers=head).json()["runs"][0]["state"] == "running"
        assert client.post("/v1/agent/message/" + R[1], headers=head, json={"text": "aspetta"}).json() == {"delivered": True}
        client.post("/v1/agent/cancel/" + R[1], headers=head)
        go.set()
        turn.join(10)
        assert done["status"] == "cancelled"
        assert client.post("/v1/agent/message/" + R[1], headers=head, json={"text": "ora"}).json() == {"delivered": False}
        assert client.post("/v1/agent/turn", headers=head, json={**body, "messages": [], "continue_run": R[1], "progress_id": R[3]}).json()["answer"] == "Fatto."
        client.post("/v1/agent/turn", headers=head, json={**body, "progress_id": R[4]})
        assert client.delete("/v1/agent/unfinished?session_id=s", headers=head).json() == {"runs": []}
