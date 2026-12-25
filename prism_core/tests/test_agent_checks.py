"""Before it says «done», the agent looks at its list, tries what it wrote and never gives an empty answer."""

from __future__ import annotations

from typing import Any

import pytest
from test_agent_resume import _World, world  # noqa: F401
from test_agent_tools_and_reasoning import _answer, _call, ws  # noqa: F401

WRITE = _call("write_file", {"path": "conto.py", "content": "print(1 + 1)\n"}, "w")


def _todo(*done: bool) -> dict[str, Any]:
    return _call("todo", {"items": [{"text": f"parte {n}", "done": flag} for n, flag in enumerate(done, 1)]}, f"t{sum(done)}{len(done)}")


def _told(world: _World) -> str:  # noqa: F811
    return str(world.sent[-1][-1]["content"])


def test_code_that_was_never_tried_is_sent_back_once(world: _World) -> None:  # noqa: F811
    world.model(WRITE, _answer("Fatto."), _call("run_python", {"code": "import runpy; runpy.run_path('conto.py')"}, "r"), _answer("Provato: stampa 2."))
    assert world.turn().answer == "Provato: stampa 2."
    asked = [m["content"] for m in world.sent[2] if m["role"] == "user"][-1]
    assert "conto.py" in asked and "Lavora sul progetto" in asked


def test_the_agent_may_say_that_it_cannot_try(world: _World) -> None:  # noqa: F811
    world.model(WRITE, _answer("Fatto."), _answer("Qui non si può provare."))
    assert world.turn().answer == "Qui non si può provare." and len(world.sent) == 3


def test_failing_tests_are_not_a_finished_work(world: _World) -> None:  # noqa: F811
    (world.ws / "test_x.py").write_text("def test_x():\n    assert 1 == 2\n", encoding="utf-8")
    world.model(_call("run_tests", {}, "r"), _answer("Tutto a posto."), _answer("Un test fallisce ancora."))
    assert world.turn().answer == "Un test fallisce ancora."
    assert "fallit" in _told(world)


@pytest.mark.parametrize("replies", [
    [WRITE, _call("run_python", {"code": "print(2)"}, "r"), _answer("Provato.")],
    [_call("write_file", {"path": "note.md", "content": "ciao"}, "w"), _answer("Scritto.")],
    [_call("list_dir", {}, "l"), _answer("Ecco i file.")],
])
def test_nothing_is_sent_back_without_a_reason(world: _World, replies: list[Any]) -> None:  # noqa: F811
    world.model(*replies)
    assert world.turn().answer == replies[-1]["content"] and len(world.sent) == len(replies)


def test_open_items_of_the_list_are_not_forgotten(world: _World) -> None:  # noqa: F811
    seen: list[Any] = []

    def look(_spec: Any, _messages: Any) -> dict[str, Any]:
        seen.append(world.agent.progress("r")["todo"])
        return _answer("Fatto.")

    world.model(_todo(True, False), look, _todo(True, True), _answer("Fatte entrambe."))
    result = world.turn(progress_id="r")
    assert result.answer == "Fatte entrambe."
    assert seen == [[{"text": "parte 1", "done": True}, {"text": "parte 2", "done": False}]]
    assert "parte 2" in str(world.sent[2][-1]["content"]) and "parte 1" not in str(world.sent[2][-1]["content"])
    assert result.todo == [{"text": "parte 1", "done": True}, {"text": "parte 2", "done": True}]


def test_the_list_survives_a_restart(world: _World) -> None:  # noqa: F811
    world.cut(_todo(True, False))
    world.restart()
    world.model(_answer("Fatto."), _answer("La seconda parte non serve più."))
    result = world.turn(None, continue_run=world.agent.unfinished("s")[0]["run_id"])
    assert result.answer == "La seconda parte non serve più." and "parte 2" in _told(world)


def test_an_empty_reply_is_asked_again(world: _World) -> None:  # noqa: F811
    world.model(_call("list_dir", {}, "l"), _answer(""), _answer("Ci sono due file."))
    assert world.turn().answer == "Ci sono due file."


def test_a_model_that_says_nothing_at_all_is_reported(world: _World) -> None:  # noqa: F811
    world.model(*[_answer("") for _ in range(5)])
    result = world.turn()
    assert len(world.sent) <= 3 and result.status == "error" and "vuota" in result.error
