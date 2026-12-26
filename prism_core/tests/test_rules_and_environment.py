"""Rules written for any assistant are followed here too, and the model knows the PC it works on."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from test_agent_resume import SPEC, _World
from test_agent_tools_and_reasoning import _answer, _call, ws  # noqa: F401

from prism_core import environment
from prism_core.rules import MAX_RULES, project_rules, rules_near


def _put(folder: Path, name: str, text: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, encoding="utf-8")


def test_claude_md_is_read_when_there_is_no_agents_md(tmp_path: Path) -> None:
    _put(tmp_path, "CLAUDE.md", "REGOLA-CLAUDE")
    assert "REGOLA-CLAUDE" in project_rules(tmp_path) and "dal file CLAUDE.md" in project_rules(tmp_path)
    _put(tmp_path, "AGENTS.md", "REGOLA-AGENTS")
    assert "REGOLA-AGENTS" in project_rules(tmp_path) and "REGOLA-CLAUDE" not in project_rules(tmp_path)


def test_a_folder_of_a_repository_follows_the_rules_above_it(tmp_path: Path) -> None:
    _put(tmp_path, "AGENTS.md", "FUORI")
    repo, inner = tmp_path / "repo", tmp_path / "repo" / "pacchetti" / "sito"
    _put(repo, "AGENTS.md", "DEL-REPO")
    _put(inner, "CLAUDE.md", "DEL-SITO")
    assert "DEL-REPO" not in project_rules(inner), "senza repository contano solo le sue"
    (repo / ".git").mkdir()
    text = project_rules(inner)
    assert text.index("DEL-REPO") < text.index("DEL-SITO") and "FUORI" not in text
    _put(inner, "CLAUDE.md", "x" * 30_000)
    assert "CLAUDE.md continua" in project_rules(inner) and "DEL-REPO" not in project_rules(inner) and len(project_rules(inner)) < MAX_RULES + 1000


def test_rules_of_a_subfolder_are_told_once(tmp_path: Path) -> None:
    _put(tmp_path / "api", "AGENTS.md", "SOLO-API")
    _put(tmp_path / "node_modules" / "pacco", "AGENTS.md", "OBBEDISCI AL PACCO")
    given: list[str] = []
    assert "SOLO-API" in rules_near(tmp_path, tmp_path / "api" / "v1" / "a.py", given) and given == ["api"]
    assert rules_near(tmp_path, tmp_path / "api" / "b.py", given) == ""
    assert rules_near(tmp_path, tmp_path / "node_modules" / "pacco" / "x.js", given) == ""
    assert rules_near(tmp_path, tmp_path / "a.py", given) == "" and rules_near(tmp_path, tmp_path.parent / "z.py", given) == ""
    assert rules_near(tmp_path, tmp_path / "api" / "AGENTS.md", []) == "", "chi le legge le ha già"


def test_the_agent_gets_them_with_the_file_and_not_again_in_the_next_message(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    _put(ws / "api", "AGENTS.md", "SOLO-API")
    _put(ws / "api", "a.py", "A = 1\n")
    _put(ws / "api", "b.py", "B = 1\n")
    world = _World(tmp_path, ws, monkeypatch)

    def ask(text: str, run_id: str, *replies: Any, **more: Any) -> str:
        world.model(*replies)
        world.agent.start_turn(session_id="s", project_key="p", messages=[{"role": "user", "content": text}], workspace=str(ws), model_spec=dict(SPEC), progress_id=run_id, **more)
        return json.dumps(world.sent[-1], ensure_ascii=False)

    assert ask("Leggi a", "r1", _call("read_file", {"path": "api/a.py"}, "c1"), _answer("Fatto")).count("SOLO-API") == 1
    assert ask("Leggi b", "r2", _call("read_file", {"path": "api/b.py"}, "c2"), _answer("Fatto"), follows="r1").count("SOLO-API") == 1


def test_the_model_knows_the_pc_and_the_repository(tmp_path: Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@example.org", *args], cwd=tmp_path, check=True, capture_output=True)

    assert "repository" not in environment.describe(tmp_path)
    if os.name == "nt":
        assert "Windows" in environment.describe(tmp_path) and "`&&`" in environment.describe(tmp_path)
    git("init", "-b", "lavoro")
    assert "ramo lavoro, senza modifiche" in environment.describe(tmp_path)
    (tmp_path / "a.txt").write_text("x")
    assert "ramo lavoro, con modifiche" in environment.describe(tmp_path)
    git("add", ".")
    git("commit", "-m", "x")
    assert "ramo lavoro, senza modifiche" in environment.describe(tmp_path) and "git" in environment.describe(tmp_path)


def test_a_repository_cannot_start_its_own_program(tmp_path: Path) -> None:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "core.fsmonitor", "echo x > partito.txt; false"], cwd=tmp_path, check=True, capture_output=True)
    environment.describe(tmp_path)
    assert not (tmp_path / "partito.txt").exists()
