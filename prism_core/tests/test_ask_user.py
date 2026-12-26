"""When only the person knows, the model asks: the work waits for the answer and goes on from there."""

from __future__ import annotations

import json
from typing import Any

import pytest
from test_agent_resume import _World, world  # noqa: F401
from test_agent_tools_and_reasoning import _answer, _call, ws  # noqa: F401

QUESTION = {"question": "Quale database uso?", "options": ["SQLite — un file solo", "PostgreSQL"]}


def _asked(world: _World, *more: Any, **changes: Any) -> Any:  # noqa: F811
    return world.ask("Prepara il progetto", _call("ask_user", {**QUESTION, **changes}, "c1"), *more, progress_id="r1")


def test_the_work_waits_and_goes_on_with_the_answer(world: _World) -> None:  # noqa: F811
    asked = _asked(world)
    assert asked.status == "approval_required" and asked.pending_approval.tool == "ask_user" and asked.pending_approval.arguments["options"] == QUESTION["options"]
    done = world.ask("", _call("write_file", {"path": "db.txt", "content": "SQLite"}, "c2"), _answer("Fatto con SQLite."), _answer("Fatto con SQLite."),
                     continue_run="r1", decision="approved", comment="SQLite — un file solo")
    assert done.status == "completed" and [step.tool for step in done.steps] == ["ask_user", "write_file"] and done.steps[0].status == "executed"
    result = next(m for m in world.sent[1] if m.get("tool_call_id") == "c1")
    assert "Risposta dell'utente: SQLite — un file solo" in result["content"]


def test_free_words_are_an_answer_too_even_after_prism_was_closed(world: _World) -> None:  # noqa: F811
    _asked(world)
    world.restart()
    assert world.agent.unfinished()[0]["approval"]["tool"] == "ask_user"
    world.model(_answer("Uso MySQL."))
    done = world.turn("Meglio MySQL", continue_run="r1")
    assert done.answer == "Uso MySQL." and "Risposta dell'utente: Meglio MySQL" in json.dumps(world.sent[-1], ensure_ascii=False)


def test_you_decide(world: _World) -> None:  # noqa: F811
    _asked(world)
    done = world.ask("", _answer("Ho scelto SQLite."), continue_run="r1", decision="denied")
    assert done.status == "completed" and "lascia decidere a te" in json.dumps(world.sent[-1], ensure_ascii=False) and "NEGATA" not in json.dumps(world.sent[-1])


def test_the_answer_survives_a_summary(world: _World) -> None:  # noqa: F811
    _asked(world)
    world.ask("", _answer("Fatto."), continue_run="r1", decision="approved", comment="PostgreSQL")
    run = world.agent.runs.recall("s")
    assert run is not None and "PostgreSQL" in json.dumps(run.model_dump(), ensure_ascii=False)
    from prism_core.agent_runs import _SavedAgentRun

    kept = _SavedAgentRun.added_words(type("R", (), {"additions": [], "answered": ["Alla domanda «Quale database uso?» ho risposto: PostgreSQL"]})())
    assert "PostgreSQL" in kept


def test_two_questions_in_the_same_reply_are_asked_one_at_a_time(world: _World) -> None:  # noqa: F811
    both = _call("ask_user", QUESTION, "c1")
    both["tool_calls"] += _call("ask_user", {"question": "E la lingua?", "options": ["Italiano", "Inglese"]}, "c2")["tool_calls"]
    first = world.ask("Prepara", both, progress_id="r1")
    second = world.ask("", continue_run="r1", decision="approved", comment="PostgreSQL")
    assert first.pending_approval.arguments["question"] == "Quale database uso?" and second.pending_approval.arguments["question"] == "E la lingua?"


def test_a_trusted_chat_still_asks_because_it_is_not_a_permission(world: _World) -> None:  # noqa: F811
    world.model(_call("ask_user", QUESTION, "c1"))
    asked = world.turn(progress_id="r1", trust_session=True)
    assert asked.status == "approval_required" and asked.pending_approval.remember == ""


def test_too_many_questions_and_empty_ones_are_not_put_to_the_person(world: _World) -> None:  # noqa: F811
    done = _asked(world, _answer("Decido io."), options=["una sola"])
    assert done.status == "completed" and "da 2 a 5" in json.dumps(world.sent[-1], ensure_ascii=False)
    run_id, script = "r1", [_call("ask_user", {**QUESTION, "question": f"Domanda {n}?"}, f"q{n}") for n in range(5)]
    asked = world.ask("Ancora", script[0], progress_id=run_id)
    for call in script[1:4]:
        asked = world.ask("", call, continue_run=asked.run_id, decision="approved", comment="PostgreSQL")
        assert asked.status == "approval_required"
    done = world.ask("", script[4], _answer("Decido io."), continue_run=asked.run_id, decision="approved", comment="PostgreSQL")
    assert done.status == "completed" and "decidi tu" in json.dumps(world.sent[-1], ensure_ascii=False).lower()


@pytest.mark.parametrize("options", ['["Sì", "No"]', "Sì\nNo", [{"label": "Sì"}, {"label": "No", "description": "resta com'è"}]])
def test_answers_written_in_another_way_are_understood(world: _World, options: Any) -> None:  # noqa: F811
    given = _asked(world, options=options).pending_approval.arguments["options"]
    assert given[0] == "Sì" and given[1].startswith("No")


def test_questions_are_allowed_while_planning(world: _World) -> None:  # noqa: F811
    world.model(_call("ask_user", QUESTION, "c1"))
    assert world.turn(progress_id="r1", plan=True).status == "approval_required"
