"""First the plan: the agent looks at everything, changes nothing, and starts only when the person says so."""

from __future__ import annotations

from test_agent_resume import _World, world  # noqa: F401
from test_agent_tools_and_reasoning import _answer, _call, ws  # noqa: F401


def test_a_plan_reads_but_never_changes_anything(world: _World) -> None:  # noqa: F811
    (world.ws / "a.txt").write_text("uno", encoding="utf-8")
    world.model(
        _call("read_file", {"path": "a.txt"}, "1"),
        _call("write_file", {"path": "a.txt", "content": "due"}, "2"),
        _call("powershell", {"command": "Remove-Item a.txt"}, "3"),
        _call("run_python", {"code": "open('b.txt','w').write('x')"}, "4"),
        _call("export_pdf", {"path": "x.pdf", "content": "# x"}, "5"),
        _call("todo", {"items": [{"text": "cambiare a.txt", "done": False}]}, "6"),
        _answer("1. Cambio a.txt"),
    )
    result = world.turn("Cambia il codice di a.txt e fammi un PDF riassunto.pdf", trust_session=True, plan=True)
    assert result.status == "completed" and result.answer == "1. Cambio a.txt", "né approvazioni, né controlli finali, né documenti"
    assert [(s.tool, s.status) for s in result.steps] == [
        ("read_file", "executed"), ("write_file", "denied"), ("powershell", "denied"), ("run_python", "denied"), ("export_pdf", "denied"), ("todo", "executed"),
    ]
    assert [p.name for p in world.ws.iterdir()] == ["a.txt"] and (world.ws / "a.txt").read_text(encoding="utf-8") == "uno"
    asked = next(m["content"] for m in world.sent[0] if m["role"] == "user")
    assert asked.startswith("Cambia il codice di a.txt e fammi un PDF riassunto.pdf") and "Modalità piano" in asked


def test_the_plan_then_becomes_work(world: _World) -> None:  # noqa: F811
    world.model(_answer("1. Creo b.txt"))
    world.turn("Crea b.txt", plan=True)
    world.model(_call("write_file", {"path": "b.txt", "content": "x"}, "1"), *[_answer("fatto")] * 3)
    result = world.turn("Va bene: esegui il piano.")
    assert result.steps[0].status == "executed" and (world.ws / "b.txt").exists()
    assert "Modalità piano" not in world.sent[-1][-1]["content"]
