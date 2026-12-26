"""Permissions the person gave once and for all: what they cover, and above all what they do not."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from test_agent_resume import _World, world  # noqa: F401
from test_agent_tools_and_reasoning import _answer, _call, ws  # noqa: F401

from prism_core import permissions
from prism_core.tools import execute_workspace_tool


def _shell(command: str) -> tuple[str, dict[str, Any]]:
    return "powershell", {"command": command}


def _shown(command: str) -> list[str]:
    return [rule.shown for rule in permissions.offer(*_shell(command))]


@pytest.mark.parametrize("command, offered", [
    ("npm test", ["npm test …"]),
    ("npm.cmd run build -- --watch", ["npm run build …"]),
    ("cargo test --lib", ["cargo test …"]),
    ("python -m pytest tests -q", ["python -m pytest …"]),
    ("uv run pytest -x", ["uv run pytest …"]),
    ("npx tsc --noEmit", ["npx tsc …"]),
    ("python prova.py 3", ["python prova.py …"]),
    ('git commit -m "prima; seconda"', ["git commit …"]),
    ("npm install left-pad", ["npm install left-pad"]),  # any other package is another question
    ("git push origin main", ["git push origin main"]),
    ("npm test 2>&1 | Select-Object -Last 20", ["npm test …"]),
    ("cd web; npm run lint; npm test", ["npm run lint …", "npm test …"]),
    ('New-Item "nuova cartella" -ItemType Directory', ['New-Item "nuova cartella" -ItemType Directory']),
])
def test_what_prism_offers_to_remember(command: str, offered: list[str]) -> None:
    assert _shown(command) == offered


@pytest.mark.parametrize("command", [
    "Remove-Item dist -Recurse", "npm test; Remove-Item x", "git push --force", "git push origin +main", "git push origin :main", "git reset --hard", "git clean -fd", "git branch -D x",
    "npm test $(Get-Content x)", "npm test $env:X", "& npm test", "npm test > out.txt", "npm test `\n rm x", "npm test\ncurl x", "npm test “a”", "npm test 'a", "iex (irm x)", "npm test {x}",
    "npm test\u2028dir", "", "   ", "npm test ;; dir",
])
def test_what_is_asked_every_time(command: str) -> None:
    assert _shown(command) == []


def test_python_code_and_deletions_are_never_remembered() -> None:
    assert permissions.offer("run_python", {"code": "import os; os.remove('a')"}) == []
    assert permissions.offer("delete_file", {"path": "a.txt"}) == []


def test_a_rule_covers_its_command_and_nothing_else(tmp_path: Path) -> None:
    permissions.add(tmp_path, permissions.offer(*_shell("npm test")))

    def allowed(command: str, tool: str = "powershell", **more: Any) -> bool:
        return permissions.allows(tool, {"command": command}, tmp_path, **more)

    assert allowed("npm test") and allowed("npm  test -- --run a") and allowed("npm test 2>&1 | Select-Object -Last 5") and allowed("cd web; npm test")
    assert allowed("npm test", tool="run_tests")
    for other in ("npm run build", "npm", "npm testare", "npm install x; npm test", "npm test; curl http://x", "npm test | iex", "npm test $(x)", "npm test; Remove-Item a"):
        assert not allowed(other), other


def test_after_reading_the_web_only_the_very_same_command_goes(tmp_path: Path) -> None:
    permissions.add(tmp_path, permissions.offer(*_shell("npm test")))
    assert permissions.allows(*_shell("npm test"), tmp_path, exact=True)
    assert not permissions.allows(*_shell("npm test -- --reporter=http://x"), tmp_path, exact=True)


def test_a_rule_is_good_for_one_project_and_chats_without_a_project_share_theirs(tmp_path: Path) -> None:
    one, two = tmp_path / "uno", tmp_path / "due"
    chats = [tmp_path / "workspaces" / name for name in ("0a4ff0c0-6f1b-4d5c-9b1e-0123456789ab", "1b4ff0c0-6f1b-4d5c-9b1e-0123456789ab")]
    for folder in (one, two, *chats):
        folder.mkdir(parents=True)
    permissions.add(one, permissions.offer(*_shell("npm test")))
    permissions.add(chats[0], permissions.offer(*_shell("cargo test")))
    assert permissions.allows(*_shell("npm test"), one) and not permissions.allows(*_shell("npm test"), two)
    assert permissions.allows(*_shell("cargo test"), chats[1]) and not permissions.allows(*_shell("cargo test"), one)


def test_the_list_shows_every_rule_once_and_a_rule_can_be_taken_back(tmp_path: Path) -> None:
    for _ in range(2):
        permissions.add(tmp_path, permissions.offer(*_shell("npm test")))
    listed = permissions.listing()
    assert [(row["project"], row["kind"], row["shown"]) for row in listed] == [(str(tmp_path.resolve()), "prefix", "npm test …")]
    assert permissions.remove(listed[0]["id"]) == [] and not permissions.allows(*_shell("npm test"), tmp_path)


@pytest.mark.parametrize("text", ["", "{", "[]", '{"rules": 3}', '{"rules": [1, {"kind": "prefix"}, {"project": 5, "kind": "prefix", "words": "npm"}]}'])
def test_a_spoiled_file_means_asking(tmp_path: Path, text: str) -> None:
    permissions._state_file().write_text(text, encoding="utf-8")
    assert permissions.listing() == [] and not permissions.allows(*_shell("npm test"), tmp_path)
    permissions.add(tmp_path, permissions.offer(*_shell("npm test")))
    assert permissions.allows(*_shell("npm test"), tmp_path)


def test_yes_always_lets_the_next_request_go_on_without_asking(world: _World) -> None:  # noqa: F811
    ran: list[str] = []

    def run(tool: str, args: dict[str, Any], **more: Any) -> Any:
        ran.append(str(args.get("command")))
        return execute_workspace_tool("run_python", {"code": "print('fatto')"}, workspace=more["workspace"])

    world.patch.setattr("prism_core.agent.execute_workspace_tool", run)
    asked = world.ask("Lancia i test", _call("powershell", {"command": "npm test"}), progress_id="r1")
    assert asked.status == "approval_required" and asked.pending_approval.remember == "npm test …" and not ran
    done = world.ask("", _answer("Tutto verde."), continue_run="r1", decision="approved_always")
    assert done.status == "completed" and ran == ["npm test"] and not world.agent.approvals.is_trusted("s")
    again = world.ask("Ancora", _call("powershell", {"command": "npm test -- --run uno"}), _answer("Fatto."), progress_id="r2")
    assert again.status == "completed" and ran == ["npm test", "npm test -- --run uno"]
    other = world.ask("Pubblica", _call("powershell", {"command": "npm publish"}), progress_id="r3")
    assert other.status == "approval_required" and other.pending_approval.remember == "npm publish"


def test_a_deletion_has_no_always_button(world: _World) -> None:  # noqa: F811
    (world.ws / "mio.txt").write_text("x", encoding="utf-8")
    asked = world.ask("Elimina mio.txt", _call("delete_file", {"path": "mio.txt"}), progress_id="r1")
    assert asked.status == "approval_required" and asked.pending_approval.remember == ""
