"""Guides of the project (SKILL.md): the model sees what each one is for, and opens the one it needs."""

from __future__ import annotations

import json
from pathlib import Path

from test_agent_resume import _World, world  # noqa: F401
from test_agent_tools_and_reasoning import _answer, _call, ws  # noqa: F401

from prism_core import workspace_skills
from prism_core.workspace_skills import discover_workspace_skills, read_guide


def _guide(root: Path, name: str, description: str, body: str = "Fai così.", folder: str = ".claude/skills") -> Path:
    where = root / folder / name
    where.mkdir(parents=True)
    (where / "SKILL.md").write_text(f"---\nname: {name}\n{description}\n---\n{body}\n", encoding="utf-8")
    return where


def test_the_list_says_what_each_guide_is_for(tmp_path: Path) -> None:
    _guide(tmp_path, "fatture", "description: Come si impagina una fattura")
    _guide(tmp_path, "rilasci", "description: >\n  Che cosa fare prima\n  di pubblicare una versione\nlicense: MIT")
    block = discover_workspace_skills(tmp_path, "Prepara il conto per Rossi")["prompt_block"]
    assert "- fatture: Come si impagina una fattura" in block and "- rilasci: Che cosa fare prima di pubblicare una versione" in block
    assert "use_skill" in block and "Fai così." not in block


def test_a_guide_named_by_the_person_is_there_at_once(tmp_path: Path) -> None:
    _guide(tmp_path, "blender-piazza", "description: Piazze in 3D", "Usa wir_box.")
    found = discover_workspace_skills(tmp_path, "Costruisci una piazza con la guida blender-piazza")
    assert found["matched_count"] == 1 and "Usa wir_box." in found["prompt_block"]
    assert discover_workspace_skills(tmp_path, "Apri blender")["matched_count"] == 0, "una parola in comune non basta"


def test_many_guides_stay_within_their_space(tmp_path: Path) -> None:
    for number in range(60):
        _guide(tmp_path, f"guida-{number:02d}", f"description: {'Una spiegazione molto lunga. ' * 12}")
    block = discover_workspace_skills(tmp_path, "ciao")["prompt_block"]
    assert len(block) < workspace_skills.LIST_CHARS + 600 and all(f"guida-{number:02d}" in block for number in range(60))


def test_opening_a_guide_gives_its_text_and_the_files_around_it(tmp_path: Path) -> None:
    where = _guide(tmp_path, "fatture", "description: Fatture", "Leggi references/iva.md.")
    (where / "references").mkdir()
    (where / "references" / "iva.md").write_text("22%", encoding="utf-8")
    text = read_guide(tmp_path, "Fatture")
    assert "Leggi references/iva.md." in text and ".claude/skills/fatture/references/iva.md" in text and "description:" not in text
    _guide(tmp_path, "lunga", "description: Lunga", "riga\n" * 5000)
    assert "read_file" in read_guide(tmp_path, "lunga") and len(read_guide(tmp_path, "lunga")) < 13_000


def test_the_model_opens_the_guide_it_needs(world: _World) -> None:  # noqa: F811
    _guide(world.ws, "fatture", "description: Come si impagina una fattura", "Il numero va in alto a destra.")
    done = world.ask("Prepara il conto per Rossi", _call("use_skill", {"name": "fatture"}, "c1"), _answer("Fatto."), progress_id="r1")
    assert done.status == "completed" and "alto a destra" in done.steps[0].output and done.steps[0].status == "executed"
    done = world.ask("Ancora", _call("use_skill", {"name": "inesistente"}, "c2"), _answer("Fatto."), progress_id="r2")
    assert done.steps[0].status == "error" and "fatture" in done.steps[0].output


def test_without_guides_there_is_no_such_tool(world: _World) -> None:  # noqa: F811
    seen = []
    world.patch.setattr(type(world.agent), "_call_llm", lambda _self, _spec, messages, tools: seen.append((messages, tools)) or _answer("Ciao."))
    world.turn("Ciao", progress_id="r1")
    names = [tool["function"]["name"] for tool in seen[0][1]]
    assert "use_skill" not in names and "ask_user" in names and "WORKSPACE_SKILLS" not in json.dumps(seen[0][0])
