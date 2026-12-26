"""Somebody notices when the model goes round in circles or stops answering, and puts it back on track."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from test_agent_reliability import _Model, _turn, model  # noqa: F401
from test_agent_resume import _World, world  # noqa: F401
from test_agent_tools_and_reasoning import _answer, _call, ws  # noqa: F401

from prism_core import watchdog
from prism_core.watchdog import loop_start

CASES = json.loads((Path(__file__).parents[2] / "desktop/src/lib/repetition-cases.json").read_text(encoding="utf-8"))


def _text(case: dict[str, Any]) -> str:
    order = case.get("order") or [0] * case["times"]
    return case["before"] + "".join(case["pieces"][which].replace("#", str(n + 1)) for n, which in enumerate(order))


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_only_real_repetition_is_a_loop(case: dict[str, Any]) -> None:
    text = _text(case)
    keep = loop_start(text, code=case.get("code", False))
    assert (keep is not None) == case["loop"]
    if keep is not None:
        assert len(case["before"]) <= keep < len(text) / 2 and text[:keep].startswith(case["before"].strip()), "resta una copia sola"


def test_the_sentence_that_stays_is_whole() -> None:
    assert loop_start("Ecco. " + "Riprovo ancora una volta. " * 40) == len("Ecco. Riprovo ancora una volta.")


def _pieces(handler: Any, kind: str, pieces: Any, pause: float = 0.0) -> None:
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.end_headers()
    for piece in pieces:
        if kind == "tool":
            delta: dict[str, Any] = {"tool_calls": [{"index": 0, "id": "c1", "function": piece}]}
        else:
            delta = {kind: piece}
        handler.wfile.write(f"data: {json.dumps({'choices': [{'delta': delta}]})}\n\n".encode())
        handler.wfile.flush()
        time.sleep(pause)


def _forever(piece: str) -> Any:
    while True:
        yield piece


def test_an_answer_that_repeats_itself_is_cut_and_goes_on(model: _Model, ws: Path) -> None:  # noqa: F811
    def looping(handler: Any) -> None:
        _pieces(handler, "content", iter(["Il file ha tre errori. "] + ["Bisogna controllare di nuovo il file. "] * 5000))

    model.script = [looping, lambda handler: handler.say(content="Li ho corretti tutti.")]
    _agent, turn = _turn(model, ws)
    started = time.perf_counter()
    result = turn()
    assert result.status == "completed" and result.loops == 1 and time.perf_counter() - started < 5
    assert result.answer.startswith("Il file ha tre errori.") and result.answer.endswith("Li ho corretti tutti.")
    assert result.answer.count("Bisogna controllare") == 1
    first, second = model.bodies
    assert "ripet" in second["messages"][-1]["content"] and second["temperature"] > first["temperature"] and second["dry_multiplier"] > 0
    assert second["messages"][: len(first["messages"])] == first["messages"], "la memoria del modello resta valida"


def test_a_model_that_only_repeats_itself_is_stopped_and_it_is_said(model: _Model, ws: Path) -> None:  # noqa: F811
    model.script = [lambda handler: _pieces(handler, "content", _forever("ancora la stessa cosa "))]
    _agent, turn = _turn(model, ws)
    result = turn()
    assert model.asked == watchdog.MOST_LOOPS + 1 and result.status == "completed" and "si ripeteva" in result.answer and "continua" in result.answer


def test_a_person_may_ask_for_repetition(model: _Model, ws: Path) -> None:  # noqa: F811
    line = "Non devo parlare durante la lezione. "
    model.script = [lambda handler: handler.say(content=line * 100)]
    _agent, turn = _turn(model, ws, messages=[{"role": "user", "content": "Scrivi 100 volte: Non devo parlare durante la lezione."}])
    result = turn()
    assert result.loops == 0 and result.answer.count("lezione") == 100


def test_a_file_that_never_ends_is_not_saved(model: _Model, ws: Path) -> None:  # noqa: F811
    def looping(handler: Any) -> None:
        start = {"name": "write_file", "arguments": '{"path": "pagina.html", "content": "<table>'}
        _pieces(handler, "tool", iter([start, *[{"arguments": "<tr><td class='x'></td></tr>\\n"}] * 5000]))

    model.script = [looping, lambda handler: handler.say(content="Fatto in un altro modo.")]
    _agent, turn = _turn(model, ws)
    result = turn()
    assert result.loops == 1 and result.answer == "Fatto in un altro modo." and not (ws / "pagina.html").exists()
    assert "write_file" in model.bodies[1]["messages"][-1]["content"] and "pagina.html" in model.bodies[1]["messages"][-1]["content"]


def test_thinking_in_circles_ends_in_an_answer(model: _Model, ws: Path) -> None:  # noqa: F811
    model.spec["enable_thinking"] = True
    model.script = [lambda handler: _pieces(handler, "reasoning_content", _forever("Aspetta, forse no. Ricontrollo tutto. ")),
                    lambda handler: handler.say(content="La risposta è 4.")]
    _agent, turn = _turn(model, ws)
    result = turn()
    assert result.answer == "La risposta è 4." and result.loops == 1
    assert [body["chat_template_kwargs"]["enable_thinking"] for body in model.bodies] == [True, False]


@pytest.fixture
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(watchdog, "QUIET_WRITING", 1.0)
    monkeypatch.setattr(watchdog, "QUIET_READING", 1.0)
    monkeypatch.setattr(watchdog, "ASK_AFTER", 0.2)
    monkeypatch.setattr(watchdog, "ASK_EVERY", 0.2)


@pytest.mark.usefixtures("_quick")
def test_a_frozen_model_is_noticed(model: _Model, ws: Path) -> None:  # noqa: F811
    def frozen(handler: Any) -> None:
        _pieces(handler, "content", ["Comincio"])
        time.sleep(20)

    model.script = [frozen]
    model.slots = lambda: [{"id": 0, "is_processing": True, "next_token": [{"n_decoded": 7}]}]
    _agent, turn = _turn(model, ws)
    started = time.perf_counter()
    result = turn()
    assert result.status == "error" and result.model_lost and result.model_stuck and time.perf_counter() - started < 5
    assert "bloccato" in result.error


@pytest.mark.usefixtures("_quick")
def test_a_silent_model_that_is_working_is_left_alone(model: _Model, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(watchdog, "QUIET_READING", 2.0)  # two answers of the engine have to fit in, on a busy computer too
    counted = iter(range(10_000))

    def slow(handler: Any) -> None:
        time.sleep(3)
        handler.say(content="Ecco.")

    model.script = [slow]
    model.slots = lambda: [{"id": 0, "is_processing": True, "next_token": [{"n_decoded": next(counted)}]}]
    _agent, turn = _turn(model, ws)
    assert turn().answer == "Ecco."


def test_a_sleeping_computer_is_not_a_stuck_model(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(watchdog.time, "monotonic", lambda: clock[0])
    pulse = watchdog.Pulse()
    pulse.beat(writing=True)
    for step in [0.2] * 10 + [3600.0] + [0.2] * 10:
        clock[0] += step
        pulse.check()
    assert pulse.quiet < 10
    clock[0] += 3600.0
    pulse.beat()  # it speaks as soon as the computer wakes up
    pulse.check()
    assert pulse.quiet == 0
    with pytest.raises(watchdog.Stuck):
        for _ in range(400):
            clock[0] += 0.2
            pulse.check()


def test_the_same_failure_again_and_again_asks_for_another_way(world: _World) -> None:  # noqa: F811
    tries = [_call("run_python", {"code": f"x = {n}\nraise ValueError('manca la chiave')"}, f"c{n}") for n in range(30)]
    world.model(*tries)
    result = world.turn(trust_session=True)
    told = [m["content"] for m in world.sent[-1] if m["role"] == "user" and "[Controllo di Prism]" in str(m["content"])]
    assert len(told) == 1 and "manca la chiave" in told[0] and "altra strada" in told[0]
    assert result.status == "completed" and "manca la chiave" in result.answer and len(result.steps) == watchdog.SAME_FAILURE_LIMIT


def test_continue_starts_with_new_patience(world: _World) -> None:  # noqa: F811
    looping = watchdog.Looping("text", "Ecco. ")
    world.model(*[looping] * 3)
    assert "si ripeteva" in world.turn().answer
    world.model(looping, looping, *[_answer("fatto")] * 3)
    result = world.turn("continua")
    assert result.answer.endswith("fatto") and result.loops == 2


def test_changing_a_file_back_and_forth_is_noticed(world: _World) -> None:  # noqa: F811
    (world.ws / "a.py").write_text("x = 1\n", encoding="utf-8")
    swaps = [_call("edit_file", {"path": "a.py", "old_string": f"x = {1 + n % 2}", "new_string": f"x = {2 - n % 2}"}, f"c{n}") for n in range(30)]
    world.model(*swaps)
    result = world.turn()
    told = [m["content"] for m in world.sent[-1] if m["role"] == "user" and "[Controllo di Prism]" in str(m["content"])]
    assert len(told) == 1 and "a.py" in told[0] and len(result.steps) < 20


def test_real_progress_is_not_a_loop(world: _World) -> None:  # noqa: F811
    tries = [_call("run_python", {"code": f"raise ValueError('mancano {9 - n} righe')"}, f"c{n}") for n in range(9)]
    world.model(*tries, *[_answer("fatto")] * 3)
    result = world.turn(trust_session=True)
    assert len(result.steps) == 9 and result.answer == "fatto"
    assert not any("altra strada" in str(m["content"]) for m in world.sent[-1])


def test_the_interface_knows_what_the_model_is_doing(model: _Model, ws: Path) -> None:  # noqa: F811
    (ws / "a.txt").write_text("uno", encoding="utf-8")
    seen: list[dict[str, Any]] = []

    def steps(handler: Any) -> None:
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.end_headers()
        for event in ({"prompt_progress": {"total": 1000, "cache": 200, "processed": 600}, "choices": [{"delta": {"role": "assistant", "content": None}}]},
                      {"choices": [{"delta": {"reasoning_content": "Vediamo"}}]},
                      {"choices": [{"delta": {"content": "Leggo il file."}}]},
                      {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c", "function": {"name": "read_file", "arguments": '{"path": "a.txt"'}}]}}]},
                      {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "}"}}]}, "finish_reason": "tool_calls"}]}):
            handler.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
            handler.wfile.flush()
            time.sleep(0.2)
            seen.append(agent.progress("r") or {})
        handler.wfile.write(b"data: [DONE]\n\n")

    model.script = [steps, lambda handler: handler.say(content="C'è scritto uno.")]
    agent, turn = _turn(model, ws)
    turn()
    assert model.bodies[0]["return_progress"] is True
    assert [(s["stage"], s.get("target")) for s in seen] == [("reading", ""), ("thinking", ""), ("writing", ""), ("calling", "a.txt"), ("calling", "a.txt")]
    assert seen[0]["read"] == 0.5 and isinstance(seen[0]["quiet"], (int, float))
