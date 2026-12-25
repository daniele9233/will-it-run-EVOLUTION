"""Prism asks only before what it cannot undo, and a file cut off by the length limit is finished, not lost."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import pytest
from test_agent_tools_and_reasoning import _answer, _call, _orchestrator, _scripted, _turn, ws  # noqa: F401

from prism_core import file_copies
from prism_core.computer_use import ComputerUseService
from prism_core.tools import ApprovalManager, classify_tool, execute_workspace_tool


def _do(ws: Path, tool: str, approvals: ApprovalManager | None = None, **args: Any) -> Any:
    return execute_workspace_tool(tool, args, workspace=ws, approvals=approvals, session_id="s")


def _asks(ws: Path, tool: str, approvals: ApprovalManager | None = None, **args: Any) -> bool:
    made = {"created_in_session": approvals.created_for("s"), "commands": approvals.commands_for("s")} if approvals else {}
    return classify_tool(tool, args, workspace=ws, **made).requires_approval


# --- Changes to project files: no question, but always a way back ---


def test_changing_a_project_file_needs_no_approval_and_can_be_undone(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (ws / "app.py").write_bytes(b"porta = 1\r\nnome = 'a'\r\n")
    steps = [
        _call("edit_file", {"path": "app.py", "old_string": "porta = 1", "new_string": "porta = 2"}),
        _call("write_file", {"path": "app.py", "content": "tutto nuovo\n"}),
        _answer("fatto"),
    ]
    _scripted(monkeypatch, lambda n, _m: steps[min(n, len(steps)) - 1])
    done = _turn(_orchestrator(tmp_path), ws)
    assert done.status == "completed" and [s.status for s in done.steps] == ["executed", "executed"]
    assert (ws / "app.py").read_text(encoding="utf-8") == "tutto nuovo\n"

    assert not _asks(ws, "restore_file", path="app.py")
    assert _do(ws, "restore_file", path="app.py").ok
    assert (ws / "app.py").read_bytes() == b"porta = 1\r\nnome = 'a'\r\n"  # before every change, byte for byte
    assert _do(ws, "restore_file", path="app.py").ok
    assert (ws / "app.py").read_text(encoding="utf-8") == "tutto nuovo\n"  # and undoing loses nothing either


def test_undo_keeps_what_the_person_wrote_in_the_meantime(ws: Path) -> None:
    file = ws / "note.txt"
    file.write_text("prima", encoding="utf-8")
    assert _do(ws, "write_file", path="note.txt", content="di Prism").ok
    file.write_text("scritto a mano", encoding="utf-8")
    assert _do(ws, "write_file", path="note.txt", content="ancora Prism").ok
    assert _do(ws, "restore_file", path="note.txt").ok
    assert file.read_text(encoding="utf-8") == "scritto a mano"


def test_the_model_is_told_about_the_copy_only_when_one_is_made(ws: Path) -> None:
    (ws / "a.txt").write_text("uno", encoding="utf-8")
    assert "restore_file" in _do(ws, "edit_file", path="a.txt", old_string="uno", new_string="due").output
    assert "restore_file" not in _do(ws, "edit_file", path="a.txt", old_string="due", new_string="tre").output
    assert "restore_file" not in _do(ws, "write_file", path="nuovo.txt", content="x").output


def test_nothing_is_changed_when_the_copy_cannot_be_saved(ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (ws / "a.txt").write_text("originale", encoding="utf-8")

    def full(*_a: Any, **_k: Any) -> bool:
        raise OSError("disco pieno")

    monkeypatch.setattr(file_copies, "save", full)
    for tool, args in (("write_file", {"content": "x"}), ("edit_file", {"old_string": "originale", "new_string": "x"}), ("delete_file", {})):
        assert not _do(ws, tool, path="a.txt", **args).ok
        assert (ws / "a.txt").read_text(encoding="utf-8") == "originale"


def test_restoring_without_a_copy_or_outside_the_project_is_refused(ws: Path) -> None:
    (ws / "a.txt").write_text("x", encoding="utf-8")
    assert not _do(ws, "restore_file", path="a.txt").ok
    assert not _do(ws, "restore_file", path="../fuori.txt").ok
    assert (ws / "a.txt").read_text(encoding="utf-8") == "x"


@pytest.mark.parametrize("name", [".env", ".env.local", ".git/config", "chiavi/id_rsa", "server.pem", "firma.pfx", ".npmrc"])
def test_secrets_and_git_internals_still_ask(ws: Path, name: str) -> None:
    (ws / name).parent.mkdir(parents=True, exist_ok=True)
    (ws / name).write_text("x", encoding="utf-8")
    assert _asks(ws, "write_file", path=name, content="y")
    assert _asks(ws, "edit_file", path=name, old_string="x", new_string="y")


def test_the_env_example_is_an_ordinary_file(ws: Path) -> None:
    (ws / ".env.example").write_text("x", encoding="utf-8")
    assert not _asks(ws, "write_file", path=".env.example", content="y")


def test_files_too_big_to_copy_still_ask(ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(file_copies, "MAX_COPY_BYTES", 10)
    (ws / "grande.txt").write_text("x" * 11, encoding="utf-8")
    assert _asks(ws, "write_file", path="grande.txt", content="y")
    assert _do(ws, "write_file", path="grande.txt", content="y").ok  # once approved it works


def test_old_copies_do_not_pile_up(ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def change(session: str, text: str) -> None:
        (ws / "a.txt").write_text(text, encoding="utf-8")
        assert execute_workspace_tool("write_file", {"path": "a.txt", "content": "nuovo"}, workspace=ws, session_id=session).ok

    def kept() -> set[str]:
        return {folder.name for folder in file_copies._root().iterdir()}

    change("vecchia", "x")
    long_ago = time.time() - 40 * 86_400
    for item in file_copies._root().rglob("*"):
        os.utime(item, (long_ago, long_ago))
    change("recente", "x")
    assert kept() == {"recente"}
    monkeypatch.setattr(file_copies, "MAX_TOTAL_BYTES", 5)
    change("ultima", "un testo piu lungo")
    assert "recente" in kept() and "ultima" in kept()  # one byte of copies fits
    change("finale", "x")
    assert "ultima" not in kept() and "finale" in kept()


# --- Deleting: the person's files ask, Prism's own do not ---


def test_deleting_asks_only_for_files_prism_did_not_make(ws: Path) -> None:
    approvals = ApprovalManager()
    (ws / "utente.txt").write_text("x", encoding="utf-8")
    assert _do(ws, "write_file", approvals, path="mio.txt", content="x").ok
    assert _do(ws, "run_python", approvals, code="open('uscita.txt', 'w').write('x')").ok
    assert _asks(ws, "delete_file", approvals, path="utente.txt")
    assert not _asks(ws, "delete_file", approvals, path="mio.txt")
    assert not _asks(ws, "delete_file", approvals, path="uscita.txt")
    assert _asks(ws, "delete_file", approvals, path="../fuori.txt")
    time.sleep(0.1)
    (ws / "dopo.txt").write_text("x", encoding="utf-8")  # the person adds a file while Prism is working
    assert _asks(ws, "delete_file", approvals, path="dopo.txt")


def test_a_deleted_file_can_be_brought_back(ws: Path) -> None:
    (ws / "a.txt").write_text("prezioso", encoding="utf-8")
    assert _do(ws, "delete_file", path="a.txt").ok and not (ws / "a.txt").exists()
    assert _do(ws, "restore_file", path="a.txt").ok
    assert (ws / "a.txt").read_text(encoding="utf-8") == "prezioso"


def _delete_three(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, decision: str) -> tuple[Any, Any]:
    (ws / "log").mkdir()
    names = ["a.tmp", "log/b.tmp", "log/c.tmp"]
    for name in names:
        (ws / name).write_text("x", encoding="utf-8")
    calls = [{"id": f"c{i}", "function": {"name": "delete_file", "arguments": json.dumps({"path": name})}} for i, name in enumerate(names)]
    _scripted(monkeypatch, lambda n, _m: {"content": "", "tool_calls": calls} if n == 1 else _answer("fatto"))
    orch = _orchestrator(tmp_path)
    paused = _turn(orch, ws)
    assert paused.status == "approval_required" and all(name in paused.pending_approval.reason for name in names)
    return paused, orch.resume_turn(run_id=paused.run_id, decision=decision)


def test_files_deleted_together_are_approved_together(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _paused, done = _delete_three(tmp_path, ws, monkeypatch, "approved")
    assert done.status == "completed" and [s.status for s in done.steps] == ["executed"] * 3
    assert not list(ws.rglob("*.tmp"))


def test_files_refused_together_all_stay(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _paused, done = _delete_three(tmp_path, ws, monkeypatch, "denied")
    assert done.status == "completed" and [s.status for s in done.steps] == ["denied"] * 3
    assert len(list(ws.rglob("*.tmp"))) == 3


def test_a_question_in_between_does_not_ask_for_the_same_deletions_twice(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("a.txt", ".env", "b.txt"):
        (ws / name).write_text("x", encoding="utf-8")
    wanted = [("delete_file", {"path": "a.txt"}), ("write_file", {"path": ".env", "content": "y"}), ("delete_file", {"path": "b.txt"})]
    calls = [_call(tool, args, f"c{i}")["tool_calls"][0] for i, (tool, args) in enumerate(wanted)]
    _scripted(monkeypatch, lambda n, _m: {"content": "", "tool_calls": calls} if n == 1 else _answer("fatto"))
    orch = _orchestrator(tmp_path)
    result, asked = _turn(orch, ws), []
    while result.status == "approval_required":
        asked.append(result.pending_approval.tool)
        result = orch.resume_turn(run_id=result.run_id, decision="approved")
    assert asked == ["delete_file", "write_file"] and [p.name for p in ws.iterdir()] == [".env"]


def test_approving_a_deletion_does_not_cover_the_next_reply(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("a.txt", "b.txt"):
        (ws / name).write_text("x", encoding="utf-8")
    _scripted(monkeypatch, lambda n, _m: _call("delete_file", {"path": "ab"[n - 1] + ".txt"}))
    orch = _orchestrator(tmp_path)
    again = orch.resume_turn(run_id=_turn(orch, ws).run_id, decision="approved")
    assert again.status == "approval_required" and (ws / "b.txt").exists() and not (ws / "a.txt").exists()


# --- Python scripts ---


@pytest.mark.parametrize("code", [
    "import subprocess\np = subprocess.Popen(['python', 'servizio.py'])",
    "import os\nif os.path.exists('uscita.json'):\n    os.remove('uscita.json')",
    "from pathlib import Path\nPath('uscita.json').unlink(missing_ok=True)",
])
def test_harmless_scripts_do_not_ask(ws: Path, code: str) -> None:
    assert not _asks(ws, "run_python", code=code)


@pytest.mark.parametrize("code", [
    "import os\nos.remove('utente.txt')",
    "import os\nfor nome in os.listdir('.'):\n    os.remove(nome)",
    "import os as sistema\nsistema.remove('utente.txt')",
    "from os import remove\nremove('utente.txt')",
    "import os\nos.chdir('..')\nos.remove('assente.txt')",
    "import os\nos.remove('../assente.txt')",
    "import shutil\nshutil.rmtree('assente')",
    "import subprocess, sys\nsubprocess.run([sys.executable, '-c', \"import os; os.remove('utente.txt')\"])",
    "from pathlib import Path\n[p.unlink() for p in Path('.').glob('*')]",
    "import os\nos.remove('utente.txt'",
])
def test_scripts_that_may_delete_the_persons_files_ask(ws: Path, code: str) -> None:
    (ws / "utente.txt").write_text("x", encoding="utf-8")
    assert _asks(ws, "run_python", code=code)


def test_a_script_may_remove_what_an_earlier_script_made(ws: Path) -> None:
    approvals = ApprovalManager()
    assert _do(ws, "run_python", approvals, code="open('attivita.json', 'w').write('[]')").ok
    remove = "import os\nos.remove('attivita.json')"
    assert not _asks(ws, "run_python", approvals, code=remove)
    assert _asks(ws, "run_python", ApprovalManager(), code=remove)  # another conversation did not make it


# --- Computer use: one approval covers the same window or site for the rest of the request ---


class _Screen:
    """The desktop as Windows reports it: which window is under a point and which one has the keyboard."""

    def __init__(self) -> None:
        self.front = 10
        self.done: list[str] = []
        self.windows = [
            {"hwnd": 10, "pid": 1, "process": "magazzino", "title": "Magazzino", "bbox": [0, 0, 100, 100]},
            {"hwnd": 20, "pid": 2, "process": "notepad", "title": "Appunti", "bbox": [200, 0, 300, 100]},
            {"hwnd": 30, "pid": 3, "process": "powershell", "title": "Terminale", "bbox": [400, 0, 500, 100]},
        ]
        self.elements = {
            "d1": {"name": "Cliente", "role": "Edit", "process": "magazzino", "window_title": "Magazzino", "bbox": [10, 10, 20, 20]},
            "d2": {"name": "Registra", "role": "Button", "process": "magazzino", "window_title": "Magazzino", "bbox": [30, 10, 40, 20]},
            "d3": {"name": "Elimina tutto", "role": "Button", "process": "magazzino", "window_title": "Magazzino", "bbox": [50, 10, 60, 20]},
            "d4": {"name": "Password", "role": "Edit", "process": "magazzino", "window_title": "Magazzino", "is_password": True, "bbox": [70, 10, 80, 20]},
            "d5": {"name": "Testo", "role": "Edit", "process": "notepad", "window_title": "Appunti", "bbox": [210, 10, 220, 20]},
        }

    def list_windows(self) -> list[dict[str, Any]]:
        return sorted(self.windows, key=lambda w: w["hwnd"] != self.front)

    def find_window(self, *, hwnd: int | None = None, title: str = "", process: str = "") -> dict[str, Any] | None:
        found = [w for w in self.list_windows() if (not hwnd or w["hwnd"] == hwnd) and title in w["title"] and process in w["process"]]
        return found[0] if found else None

    def get_element(self, ref: str) -> dict[str, Any] | None:
        return dict(self.elements[ref]) if ref in self.elements else None

    def get_foreground_hwnd(self) -> int:
        return self.front

    def window_at(self, x: int, y: int) -> int:
        return next((w["hwnd"] for w in self.windows if w["bbox"][0] <= x <= w["bbox"][2] and y <= w["bbox"][3]), 0)

    def click_xy(self, x: int, y: int) -> dict[str, Any]:
        self.front = self.window_at(x, y)
        self.done.append(f"clic {x}")
        return {"ok": True}

    def type_unicode_text(self, text: str) -> dict[str, Any]:
        self.done.append(text)
        return {"ok": True}

    def press_hotkey(self, keys: str) -> dict[str, Any]:
        self.done.append(keys)
        return {"ok": True}

    def check_user_mouse_interruption(self) -> bool:
        return False

    def clear_agent_cursor_tracking(self) -> None:
        pass


@pytest.fixture
def service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ComputerUseService:
    from prism_core import computer_use

    svc = ComputerUseService(data_dir=tmp_path / "cu")
    svc.desktop = _Screen()  # type: ignore[assignment]
    monkeypatch.setattr(computer_use, "_GLOBAL_SERVICE", svc)
    monkeypatch.setattr(svc, "build_approval_preview", lambda *_a, **_k: None)
    return svc


def _drive(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, actions: list[tuple[str, dict[str, Any]]]) -> list[str]:
    """Run the actions one per reply, approving every question; returns the ones that asked."""
    _scripted(monkeypatch, lambda n, _m: _call(*actions[n - 1]) if n <= len(actions) else _answer("fatto"))
    orch = _orchestrator(tmp_path)
    result, asked = _turn(orch, ws, include_computer_use=True), []
    while result.status == "approval_required":
        pending = result.pending_approval
        asked.append(" ".join([pending.tool, *(str(v) for v in pending.arguments.values())]))
        result = orch.resume_turn(run_id=result.run_id, decision="approved")
    assert result.status == "completed"
    return asked


def test_one_approval_covers_the_same_window(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, service: ComputerUseService) -> None:
    actions = [("desktop_click", {"ref": "d1"}), ("desktop_type", {"text": "Bianchi"}), ("desktop_hotkey", {"keys": "tab"}),
               ("desktop_type", {"ref": "d1", "text": "12"}), ("desktop_click", {"ref": "d2"})]
    assert _drive(tmp_path, ws, monkeypatch, actions) == ["desktop_click d1"]
    assert service.desktop.done == ["clic 15", "Bianchi", "tab", "clic 15", "12", "clic 35"]  # type: ignore[attr-defined]


def test_the_question_says_what_the_approval_covers(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, service: ComputerUseService) -> None:
    _scripted(monkeypatch, lambda _n, _m: _call("desktop_click", {"ref": "d1"}))
    reason = _turn(_orchestrator(tmp_path), ws, include_computer_use=True).pending_approval.reason
    assert "«Magazzino»" in reason and "richiesta" in reason


@pytest.mark.parametrize("action", [
    ("desktop_click", {"ref": "d5"}),            # another window
    ("desktop_click", {"ref": "d3"}),            # deletes
    ("desktop_type", {"ref": "d4", "text": "x"}),  # password
    ("desktop_hotkey", {"keys": "alt+f4"}),      # system shortcut
])
def test_the_approval_does_not_cover_other_windows_or_dangerous_actions(
    tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, service: ComputerUseService, action: tuple[str, dict[str, Any]],
) -> None:
    assert len(_drive(tmp_path, ws, monkeypatch, [("desktop_click", {"ref": "d1"}), action])) == 2


def test_dangerous_approvals_cover_nothing_else(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, service: ComputerUseService) -> None:
    assert len(_drive(tmp_path, ws, monkeypatch, [("desktop_click", {"ref": "d3"}), ("desktop_click", {"ref": "d1"})])) == 2


def test_typing_asks_again_when_another_window_comes_to_the_front(
    tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, service: ComputerUseService,
) -> None:
    screen: Any = service.desktop
    typed = screen.type_unicode_text

    def then_switch(text: str) -> dict[str, Any]:
        screen.front = 20
        return typed(text)

    screen.type_unicode_text = then_switch
    actions = [("desktop_click", {"ref": "d1"}), ("desktop_type", {"text": "uno"}), ("desktop_type", {"text": "due"})]
    assert _drive(tmp_path, ws, monkeypatch, actions) == ["desktop_click d1", "desktop_type due"]


def test_a_click_that_lands_on_a_covering_window_asks(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, service: ComputerUseService) -> None:
    screen: Any = service.desktop
    screen.windows.insert(0, {"hwnd": 40, "pid": 4, "process": "notepad", "title": "Sopra", "bbox": [30, 0, 45, 100]})
    assert len(_drive(tmp_path, ws, monkeypatch, [("desktop_click", {"ref": "d1"}), ("desktop_click", {"ref": "d2"})])) == 2


def test_system_apps_ask_every_time(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, service: ComputerUseService) -> None:
    service.desktop.front = 30  # type: ignore[attr-defined]
    assert len(_drive(tmp_path, ws, monkeypatch, [("desktop_type", {"text": "uno"}), ("desktop_type", {"text": "due"})])) == 2


def test_a_click_landing_on_a_system_app_is_never_covered(service: ComputerUseService) -> None:
    assert service.action_target("desktop_click", {"x": 250, "y": 50})
    assert service.action_target("desktop_click", {"x": 450, "y": 50}) is None  # PowerShell, though another app is in front


def test_the_next_request_asks_again(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, service: ComputerUseService) -> None:
    orch = _orchestrator(tmp_path)
    _scripted(monkeypatch, lambda n, _m: _call("desktop_click", {"ref": "d1"}) if n != 2 else _answer("fatto"))
    first = _turn(orch, ws, include_computer_use=True)
    assert orch.resume_turn(run_id=first.run_id, decision="approved").status == "completed"
    assert _turn(orch, ws, include_computer_use=True).status == "approval_required"


def test_one_approval_covers_the_same_site(service: ComputerUseService) -> None:
    here = service.action_target("browser_navigate", {"url": "http://127.0.0.1:8080/a"})
    service.browser._last_url = "http://127.0.0.1:8080/b"
    assert here and service.action_target("browser_click", {"ref": "e1"}) == here
    service.browser._last_url = "http://127.0.0.1:9090/b"
    other = service.action_target("browser_click", {"ref": "e1"})
    assert other and other[0] != here[0]
    service.browser._last_url = "about:blank"
    assert service.action_target("browser_click", {"ref": "e1"}) is None


# --- Files longer than one reply ---


def _cut(args: dict[str, Any], keep: int, name: str = "write_file") -> dict[str, Any]:
    raw = json.dumps(args, ensure_ascii=False)
    return {**_call(name, raw[:keep]), "finish_reason": "length"}


def _story(monkeypatch: pytest.MonkeyPatch, *replies: dict[str, Any]) -> list[list[dict[str, Any]]]:
    """Play the replies; like llama-server, refuse a history with broken tool-call arguments."""
    seen: list[list[dict[str, Any]]] = []

    def reply(n: int, messages: list[dict[str, Any]]) -> dict[str, Any]:
        for message in messages:
            for call in message.get("tool_calls") or []:
                assert isinstance(json.loads(call["function"]["arguments"]), dict)
        seen.append([dict(m) for m in messages])
        return replies[n - 1]

    _scripted(monkeypatch, reply)
    return seen


LINES = [f"riga {i} con «accenti» e \"virgolette\"\n" for i in range(1, 41)]


def test_a_file_cut_by_the_limit_is_saved_and_finished(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    text = "".join(LINES)
    seen = _story(
        monkeypatch,
        _cut({"path": "docs/lungo.md", "content": text}, 700),
        _call("write_file", {"path": "docs/lungo.md", "content": "resto\n", "append": True}),
        _answer("finito"),
    )
    done = _turn(_orchestrator(tmp_path), ws)
    assert done.status == "completed" and done.answer == "finito"
    written = (ws / "docs/lungo.md").read_text(encoding="utf-8")
    saved = written.removesuffix("resto\n")
    assert text.startswith(saved) and saved.endswith("\n") and saved.count("\n") > 10  # whole lines only
    told = seen[1][-1]["content"]
    assert "append=true" in told and saved.splitlines()[-1] in told and str(saved.count("\n")) in told
    assert json.loads(seen[1][-2]["tool_calls"][0]["function"]["arguments"])["content"] == saved


def test_a_file_can_be_cut_more_than_once(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    a, b, c = "".join(LINES[:15]), "".join(LINES[15:30]), "".join(LINES[30:])
    _story(
        monkeypatch,
        _cut({"path": "x.md", "content": a + "meta"}, len(json.dumps({"path": "x.md", "content": a + "meta"}, ensure_ascii=False)) - 4),
        _cut({"path": "x.md", "content": b + "meta"}, len(json.dumps({"path": "x.md", "content": b + "meta"}, ensure_ascii=False)) - 4),
        _call("write_file", {"path": "x.md", "content": c, "append": True}),
        _answer("finito"),
    )
    assert _turn(_orchestrator(tmp_path), ws).answer == "finito"
    assert (ws / "x.md").read_text(encoding="utf-8") == a + b + c


def test_starting_the_file_over_does_not_double_it(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    text = "".join(LINES)
    _story(monkeypatch, _cut({"path": "x.md", "content": text}, 700), _cut({"path": "x.md", "content": text}, 1100), _answer("basta"))
    _turn(_orchestrator(tmp_path), ws)
    written = (ws / "x.md").read_text(encoding="utf-8")
    assert text.startswith(written) and written.count("riga 1 ") == 1


def test_a_cut_reply_never_touches_an_existing_file(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (ws / "x.md").write_text("originale\n", encoding="utf-8")
    seen = _story(monkeypatch, _cut({"path": "x.md", "content": "".join(LINES)}, 700), _answer("ok"))
    done = _turn(_orchestrator(tmp_path), ws)
    assert (ws / "x.md").read_text(encoding="utf-8") == "originale\n"
    assert "append=true" in seen[1][-1]["content"] and "non" in seen[1][-1]["content"]
    assert done.answer == "ok"  # the person's file is whole: nothing to warn about


@pytest.mark.parametrize(("name", "args"), [
    ("edit_file", {"path": "x.md", "old_string": "a", "new_string": "b" * 50}),
    ("run_python", {"code": "print(1)\n" * 20}),
    ("write_file", {"content": "senza percorso\n" * 20, "path": "x.md"}),
    ("write_file", {"path": "../fuori.md", "content": "riga\n" * 20}),
])
def test_other_cut_calls_change_nothing_and_do_not_end_the_turn(
    tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, name: str, args: dict[str, Any],
) -> None:
    seen = _story(monkeypatch, _cut(args, 60, name), _answer("ok"))
    done = _turn(_orchestrator(tmp_path), ws)
    assert done.status == "completed" and "ERROR" in seen[1][-1]["content"]
    assert not list(ws.iterdir()) and not (ws.parent / "fuori.md").exists()


def test_the_person_is_told_when_a_file_stays_incomplete(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _story(monkeypatch, _cut({"path": "x.md", "content": "".join(LINES)}, 700), _answer("Ecco il file."))
    answer = _turn(_orchestrator(tmp_path), ws).answer
    assert answer.startswith("Ecco il file.") and "x.md" in answer and "incompleto" in answer


def test_a_cut_in_the_middle_of_an_emoji_is_still_saved(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    raw = json.dumps({"path": "x.txt", "content": "ciao \U0001F600"})
    _story(monkeypatch, {**_call("write_file", raw[:raw.index("\\ude00")]), "finish_reason": "length"}, _answer("ok"))
    assert _turn(_orchestrator(tmp_path), ws).status == "completed"
    assert (ws / "x.txt").read_text(encoding="utf-8") == "ciao "
