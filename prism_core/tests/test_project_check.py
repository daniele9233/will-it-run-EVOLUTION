"""After a change the agent hears what it broke in the rest of the project, and only that."""

from __future__ import annotations

import json
import shutil
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from test_agent_resume import _World, world  # noqa: F401
from test_agent_tools_and_reasoning import _answer, _call, _orchestrator, ws  # noqa: F401
from test_long_tasks import CTX, _long, _Model, _reads

from prism_core import project_check
from prism_core.agent import AgentOrchestrator

REAL_TSC = Path(__file__).resolve().parents[2] / "desktop" / "node_modules" / "typescript" / "bin" / "tsc"
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="needs node")
needs_tsc = pytest.mark.skipif(not shutil.which("node") or not REAL_TSC.is_file(), reason="needs node and the TypeScript of the desktop folder")
needs_cargo = pytest.mark.skipif(not shutil.which("cargo"), reason="needs cargo")

# A compiler in miniature: `NEEDS x` is a mistake unless some file says `GIVES x`. `wait.txt` makes it slow, `broken.txt` stops it.
SMALL_TSC = r"""
const fs = require('fs'), path = require('path');
fs.appendFileSync(path.join(__dirname, 'runs.txt'), 'x');
const files = fs.existsSync('src') ? fs.readdirSync('src').filter(n => /\.ts$/.test(n)).sort().map(n => 'src/' + n) : [];
if (fs.existsSync('wait.txt')) Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, Number(fs.readFileSync('wait.txt', 'utf8')));
if (fs.existsSync('broken.txt')) { console.log("error TS5083: Cannot read file 'base.json'."); process.exit(1); }
const all = files.map(f => fs.readFileSync(f, 'utf8')).join('\n');
let bad = 0;
for (const f of files) fs.readFileSync(f, 'utf8').split(/\r?\n/).forEach((row, at) => {
  const need = /NEEDS (\w+)/.exec(row);
  if (need && !new RegExp('GIVES ' + need[1] + '\\b').test(all)) { bad++; console.log(`${f}(${at + 1},1): error TS2304: Cannot find name '${need[1]}'.`); }
});
process.exit(bad ? 2 : 0);
"""


def _compiler(ws: Path, source: str = SMALL_TSC) -> Path:  # noqa: F811
    home = ws / "node_modules" / "typescript"
    home.mkdir(parents=True)
    (home / "package.json").write_text(json.dumps({"name": "typescript", "bin": {"tsc": "./tsc.js"}}), encoding="utf-8")
    (home / "tsc.js").write_text(source, encoding="utf-8")
    return home


def _files(ws: Path, **texts: str) -> None:  # noqa: F811
    (ws / "src").mkdir(exist_ok=True)
    for name, text in texts.items():
        (ws / "src" / f"{name}.ts").write_text(text, encoding="utf-8")


@pytest.fixture
def small(world: _World) -> _World:  # noqa: F811
    _compiler(world.ws)
    (world.ws / "tsconfig.json").write_text("{}", encoding="utf-8")
    return world


def _runs(world: _World) -> int:  # noqa: F811
    log = world.ws / "node_modules" / "typescript" / "runs.txt"
    return len(log.read_text(encoding="utf-8")) if log.is_file() else 0


def _edit(name: str, old: str, new: str, call_id: str) -> dict[str, Any]:
    return _call("edit_file", {"path": f"src/{name}.ts", "old_string": old, "new_string": new}, call_id)


def _together(*replies: dict[str, Any]) -> dict[str, Any]:
    """Several calls in one reply of the model."""
    return {"content": "", "tool_calls": [call for reply in replies for call in reply["tool_calls"]]}


def _heard(world: _World, call_id: str) -> str:  # noqa: F811
    return next(str(m["content"]) for m in world.sent[-1] if m.get("tool_call_id") == call_id)


# --- What the model hears after a change ---


@needs_node
def test_a_change_that_breaks_another_file_is_told_at_once(small: _World) -> None:
    _files(small.ws, a="// GIVES somma\n", b="\n// NEEDS somma\n")
    small.model(_edit("a", "somma", "totale", "e1"), _edit("b", "somma", "totale", "e2"), _answer("Fatto."), _answer("Fatto."))
    assert small.turn().answer == "Fatto."
    first = _heard(small, "e1")
    assert "1 errore in più" in first and "src/b.ts:2" in first and "Cannot find name 'somma'" in first and "// NEEDS somma" in first
    assert "non ci sono più" in _heard(small, "e2")


@needs_node
def test_mistakes_that_were_already_there_are_not_told(small: _World) -> None:
    _files(small.ws, a="// prima\n// NEEDS vecchio\n", b="// NEEDS altro\n")
    small.model(_edit("a", "// prima", "// riga\n// riga\n// riga", "e1"), _answer("Fatto."), _answer("Fatto."))
    result = small.turn()
    assert "CONTROLLO" not in _heard(small, "e1") and "Attenzione" not in result.answer


@needs_node
def test_one_more_of_an_old_mistake_is_told_with_its_own_line(small: _World) -> None:
    _files(small.ws, a="// NEEDS x qui\n\n// fine\n")
    small.model(_edit("a", "// fine", "// NEEDS x nuovo", "e1"), _edit("a", "// NEEDS x nuovo", "// fine", "e2"), _answer("Fatto."), _answer("Fatto."))
    small.turn()
    assert "1 errore in più" in _heard(small, "e1") and "src/a.ts:3" in _heard(small, "e1")


@needs_node
def test_a_long_list_is_cut_and_the_changed_file_comes_first(small: _World) -> None:
    _files(small.ws, a="\n".join(f"// NEEDS n{n}" for n in range(20)), z="// GIVES " + "\n// GIVES ".join(f"n{n}" for n in range(20)) + "\n")
    small.model(_call("write_file", {"path": "src/z.ts", "content": "// NEEDS mio\n"}, "w1"), _answer("Fatto."), _answer("Fatto."))
    small.turn()
    heard = _heard(small, "w1")
    assert "21 errori in più" in heard and heard.index("src/z.ts:1") < heard.index("src/a.ts:1")
    assert "Cannot find name 'n6'" in heard and "Cannot find name 'n7'" not in heard
    assert "Anche in: src/a.ts:8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20" in heard


@needs_node
def test_the_same_mistake_is_explained_only_once(small: _World) -> None:
    _files(small.ws, a="// GIVES x\n// GIVES y\n", b="// NEEDS x\n", c="// NEEDS y\n// fine\n", d="// uno\n")
    small.model(
        _call("write_file", {"path": "src/a.ts", "content": "// niente\n"}, "e1"), _edit("d", "uno", "due", "e2"), _edit("c", "// fine", "// NEEDS z", "e3"),
        _edit("b", "NEEDS x", "x", "e4"), _edit("b", "x", "NEEDS x", "e5"), _answer("Fatto."), _answer("Fatto."),
    )
    small.turn()
    heard = [_heard(small, f"e{n}") for n in range(1, 6)]
    assert "name 'x'" in heard[0] and "name 'y'" in heard[0]
    assert "2 errori in più" in heard[1] and "Cannot find" not in heard[1] and "Già spiegati, ancora in: src/b.ts:1; src/c.ts:1" in heard[1]
    assert "name 'z'" in heard[2] and "name 'x'" not in heard[2] and "src/b.ts:1" in heard[2]
    assert "src/b.ts:1" not in heard[3] and "name 'x'" in heard[4], "corretto e poi tornato: va spiegato di nuovo"
    assert "name 'x'" in str(small.sent[-1][-1]["content"]) and "name 'y'" in str(small.sent[-1][-1]["content"]), "alla fine si dice tutto"


@needs_node
def test_a_mistake_is_explained_again_when_the_old_part_of_the_talk_is_gone(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    _compiler(ws)
    (ws / "tsconfig.json").write_text("{}", encoding="utf-8")
    _files(ws, a="// GIVES somma\n", b="// NEEDS somma\n", c="// uno\n")
    read = _reads(ws, 30)
    model = _Model(CTX, lambda n, m: _edit("a", "somma", "totale", "e1") if n == 1 else read(n - 1, m) if n <= 31 else _edit("c", "uno", "due", "e2") if n == 32 else _answer("Fatto."))
    monkeypatch.setattr(AgentOrchestrator, "_call_llm", lambda *a: model(*a))
    _long(_orchestrator(tmp_path), ws)
    assert model.summaries
    heard = next(str(m["content"]) for m in model.sent[32] if m.get("tool_call_id") == "e2")
    assert "Cannot find name 'somma'" in heard and "Già spiegati" not in heard


# --- Several changes in one reply ---


@needs_node
def test_changes_made_together_are_checked_once_and_when_all_are_made(small: _World) -> None:
    _files(small.ws, a="// GIVES somma\n", b="// NEEDS somma\n", c="// NEEDS somma\n")
    small.model(
        _together(_edit("a", "somma", "totale", "e1"), _edit("b", "somma", "totale", "e2")), _together(_edit("c", "somma", "totale", "e3"), _call("read_file", {"path": "src/a.ts"}, "r1")),
        _answer("Fatto."), _answer("Fatto."),
    )
    small.turn()
    assert "CONTROLLO" not in _heard(small, "e1") and "1 errore in più" in _heard(small, "e2") and "src/c.ts:1" in _heard(small, "e2")
    assert "non ci sono più" in _heard(small, "e3") + _heard(small, "r1") and _runs(small) == 3


@needs_node
def test_what_broke_is_told_also_when_the_last_change_of_the_reply_fails(small: _World) -> None:
    _files(small.ws, a="// GIVES somma\n", b="// NEEDS somma\n")
    small.model(_together(_edit("a", "somma", "totale", "e1"), _edit("b", "parola che non esiste", "x", "e2")), _answer("Fatto."), _answer("Fatto."))
    small.turn()
    assert "ERROR" in _heard(small, "e2") and "src/b.ts:1" in _heard(small, "e1") + _heard(small, "e2")


@needs_node
def test_what_broke_is_told_also_when_the_person_refuses_the_last_change(small: _World) -> None:
    _files(small.ws, a="// GIVES somma\n", b="// NEEDS somma\n")
    small.model(_together(_edit("a", "somma", "totale", "e1"), _call("delete_file", {"path": "src/b.ts"}, "d1")), _answer("Fatto."), _answer("Fatto."))
    asked = small.turn()
    assert asked.status == "approval_required"
    small.agent.resume_turn(run_id=asked.run_id, decision="denied")
    assert "NEGATA" in _heard(small, "d1") and "src/b.ts:1" in _heard(small, "d1")


@needs_node
def test_a_deleted_file_is_a_change_too(small: _World) -> None:
    _files(small.ws, b="// NEEDS aiuto\n")
    small.model(
        _call("write_file", {"path": "src/aiuto.ts", "content": "// GIVES aiuto\n"}, "w1"), _call("delete_file", {"path": "src/aiuto.ts"}, "d1"),
        _answer("Fatto."), _answer("Fatto."),
    )
    small.turn()
    assert "CONTROLLO" not in _heard(small, "w1")
    assert "CONTROLLO" not in _heard(small, "d1"), "l'errore c'era già prima di questa richiesta"


@needs_node
@pytest.mark.parametrize("missing", ["compiler", "config", "other"])
def test_a_project_that_cannot_be_checked_is_left_alone(world: _World, missing: str) -> None:  # noqa: F811
    _files(world.ws, a="// GIVES x\n", b="// NEEDS x\n")
    if missing != "compiler":
        _compiler(world.ws)
    if missing != "config":
        (world.ws / "tsconfig.json").write_text("{}", encoding="utf-8")
    if missing == "other":  # plain tsc does not understand the files of these projects
        (world.ws / "node_modules" / "vue-tsc").mkdir()
    world.model(_edit("a", "GIVES x", "niente", "e1"), _answer("Fatto."), _answer("Fatto."))
    assert world.turn().answer == "Fatto." and "CONTROLLO" not in _heard(world, "e1") and _runs(world) == 0


@needs_node
def test_a_settings_file_outside_the_project_is_not_used(world: _World) -> None:  # noqa: F811
    (world.ws.parent / "tsconfig.json").write_text("{}", encoding="utf-8")
    _compiler(world.ws)
    _files(world.ws, a="// GIVES x\n")
    world.model(_edit("a", "GIVES x", "niente", "e1"), _answer("Fatto."), _answer("Fatto."))
    world.turn()
    assert _runs(world) == 0


def test_a_rust_project_above_the_chosen_folder_is_not_touched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project_check.shutil, "which", lambda name, **_: name)
    inside = tmp_path.resolve() / "parte"
    (inside / "src").mkdir(parents=True)
    (tmp_path / "Cargo.toml").write_text("[package]\n", encoding="utf-8")
    assert project_check._find(inside, inside / "src" / "a.rs") is None
    assert project_check._find(tmp_path.resolve(), inside / "src" / "a.rs") is not None


@needs_node
def test_when_the_project_could_not_be_checked_before_only_the_changed_files_count(small: _World) -> None:
    _files(small.ws, a="// uno\n", b="// NEEDS vecchio\n")
    (small.ws / "broken.txt").write_text("", encoding="utf-8")
    small.model(
        _edit("a", "uno", "due", "e1"), _call("delete_file", {"path": "broken.txt"}, "d1"), _edit("a", "due", "NEEDS mio", "e2"), _answer("Fatto."), _answer("Fatto."),
    )
    small.agent.approvals.set_trusted("s", True)
    small.turn()
    assert "src/a.ts:1" in _heard(small, "e2") and "src/b.ts" not in _heard(small, "e2")


# --- Before the answer ---


@needs_node
def test_the_work_is_sent_back_once_and_the_person_is_told_what_remains(small: _World) -> None:
    _files(small.ws, a="// GIVES somma\n", b="// NEEDS somma\n")
    small.model(_edit("a", "somma", "totale", "e1"), _answer("Tutto a posto."), _answer("Tutto a posto."))
    result = small.turn()
    assert len(small.sent) == 3 and "src/b.ts:1" in str(small.sent[-1][-1]["content"])
    assert result.answer.startswith("Tutto a posto.") and "Attenzione" in result.answer and "src/b.ts:1" in result.answer


@needs_node
def test_a_slow_check_waits_for_the_end_of_the_work(small: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project_check, "QUICK", 0.0)
    _files(small.ws, a="// GIVES somma\n", b="// NEEDS somma\n")
    small.model(
        _edit("a", "somma", "totale", "e1"), _edit("a", "totale", "tutto", "e2"), _answer("Fatto."), _edit("b", "somma", "tutto", "e3"), _answer("Sistemato."),
    )
    result = small.turn()
    assert result.answer == "Sistemato." and "src/b.ts:1" in str(small.sent[3][-1]["content"])
    assert "CONTROLLO" not in _heard(small, "e1") + _heard(small, "e2") and _runs(small) == 3, "una prima, una alla fine, una dopo la correzione"


@needs_node
def test_what_a_command_changed_is_seen_before_the_answer(small: _World) -> None:
    _files(small.ws, a="// GIVES somma\n", b="// NEEDS somma\n")
    script = "from pathlib import Path; p = Path('src/a.ts'); p.write_text(p.read_text().replace('GIVES somma', 'vuoto'))"
    small.model(_edit("b", "// NEEDS somma", "// NEEDS somma ", "e1"), _call("run_python", {"code": script}, "r1"), _answer("Fatto."), _answer("Fatto."))
    assert "src/b.ts:1" in small.turn().answer
    assert "CONTROLLO" not in _heard(small, "r1"), "quasi nessun comando cambia i file: non si controlla dopo ognuno"


@needs_node
def test_a_change_to_the_settings_is_seen_before_the_answer(small: _World) -> None:
    _files(small.ws, a="// uno\n", b="// NEEDS base\n")
    (small.ws / "src" / "base.ts").write_text("// GIVES base\n", encoding="utf-8")
    (small.ws / "node_modules" / "typescript" / "tsc.js").write_text(
        "const fs = require('fs'); if (fs.readFileSync('tsconfig.json', 'utf8').includes('strict')) { console.log(\"src/b.ts(1,1): error TS1: Troppo severo.\"); process.exit(2); }", encoding="utf-8",
    )
    small.model(
        _edit("a", "uno", "due", "e1"), _call("write_file", {"path": "tsconfig.json", "content": '{"compilerOptions": {"strict": true}}'}, "w1"), _answer("Fatto."), _answer("Fatto."),
    )
    assert "src/b.ts:1" in small.turn().answer


@needs_node
def test_when_all_is_well_again_the_model_is_told_it_need_not_look_by_itself(small: _World) -> None:
    _files(small.ws, a="// GIVES somma\n", b="// NEEDS somma\n")
    small.model(_edit("a", "somma", "totale", "e1"), _edit("b", "somma", "totale", "e2"), _answer("Fatto."))
    small.turn()
    assert "non serve rilanciarlo" in _heard(small, "e2")


@needs_node
@pytest.mark.parametrize("broken", [False, True])
def test_the_request_to_try_the_work_says_what_was_already_checked(small: _World, broken: bool) -> None:
    _files(small.ws, a="// GIVES somma\n", b="// NEEDS somma\n")
    small.model(_edit("a", "somma", "totale" if broken else "somma // uguale", "e1"), _answer("Fatto."), _answer("Fatto."))
    small.turn()
    asked = str(small.sent[-1][-1]["content"])
    assert "Non hai ancora provato" in asked and ("già controllato con TypeScript" in asked) is not broken


# --- Slow, stuck or interrupted ---


@needs_node
def test_a_check_that_never_ends_is_given_up_once(small: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project_check, "LIMIT_FIRST", 1)
    (small.ws / "wait.txt").write_text("60000", encoding="utf-8")
    _files(small.ws, a="// uno\n")
    small.model(_edit("a", "uno", "due", "e1"), _edit("a", "due", "tre", "e2"), _answer("Fatto."), _answer("Fatto."))
    started = time.perf_counter()
    assert small.turn().answer == "Fatto." and time.perf_counter() - started < 15
    assert "saltato" in _heard(small, "e1") and "saltato" not in _heard(small, "e2") and _runs(small) == 1


@needs_node
def test_stop_does_not_wait_for_the_check(small: _World) -> None:
    (small.ws / "wait.txt").write_text("60000", encoding="utf-8")
    _files(small.ws, a="// uno\n")
    small.model(_edit("a", "uno", "due", "e1"), _answer("mai"))
    threading.Timer(2.0, lambda: small.agent.cancel("r")).start()
    started = time.perf_counter()
    assert small.turn(progress_id="r").status == "cancelled" and time.perf_counter() - started < 15
    assert (small.ws / "src" / "a.ts").read_text(encoding="utf-8") == "// uno\n", "fermato prima di scrivere"


@needs_node
def test_the_first_look_survives_the_end_of_prism(small: _World) -> None:
    _files(small.ws, a="// GIVES somma\n", b="// NEEDS somma\n// NEEDS vecchio\n")
    small.cut(_edit("a", "somma", "totale", "e1"))
    small.model(_edit("a", "totale", "tutto", "e2"), _answer("Fatto."), _answer("Fatto."))
    small.turn(None, continue_run=small.agent.unfinished("s")[0]["run_id"])
    heard = _heard(small, "e1") + _heard(small, "e2")
    assert "1 errore in più" in _heard(small, "e2") and "src/b.ts:1" in _heard(small, "e2") and heard.count("name 'somma'") == 1 and "vecchio" not in heard


# --- The real compilers ---


@needs_tsc
def test_the_real_typescript_follows_the_parts_of_a_project_and_leaves_nothing_behind(world: _World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    temporary = tmp_path.parent / f"{tmp_path.name}-temp"
    temporary.mkdir()
    monkeypatch.setattr(project_check.tempfile, "gettempdir", lambda: str(temporary))
    _compiler(world.ws, f"require({json.dumps(str(REAL_TSC.parent.parent / 'lib' / 'tsc.js'))});\n")
    (world.ws / "tsconfig.json").write_text('{"files": [], "references": [{"path": "./tsconfig.app.json"}]}', encoding="utf-8")
    (world.ws / "tsconfig.app.json").write_text(
        '{ // con note e "@/*", come nei progetti veri\n "compilerOptions": {"strict": true, "module": "esnext", "moduleResolution": "bundler", "types": [], "paths": {"@/*": ["./src/*"]}},\n "include": ["src"],\n}\n',
        encoding="utf-8",
    )
    _files(world.ws, a="export const somma = (a: number, b: number) => a + b;\n", b='import { somma } from "@/a";\nexport const due = somma(1, 1);\n')
    there = {p for p in world.ws.rglob("*") if "node_modules" not in p.parts}
    world.model(_edit("a", "b: number", "b: string", "e1"), _edit("b", "1, 1", '1, "1"', "e2"), _answer("Fatto."), _answer("Fatto."))
    world.turn()
    assert "src/b.ts:2" in _heard(world, "e1") and "TS2345" in _heard(world, "e1") and "non ci sono più" in _heard(world, "e2")
    assert {p for p in world.ws.rglob("*") if "node_modules" not in p.parts} == there


@needs_cargo
def test_the_real_cargo_is_understood(world: _World) -> None:  # noqa: F811
    (world.ws / "src").mkdir()
    (world.ws / "Cargo.toml").write_text('[package]\nname = "prova"\nversion = "0.1.0"\nedition = "2021"\n', encoding="utf-8")
    (world.ws / "src" / "main.rs").write_text('mod calc;\nfn main() {\n    println!("{}", calc::somma(1, 1));\n}\n', encoding="utf-8")
    (world.ws / "src" / "calc.rs").write_text("pub fn somma(a: i32, b: i32) -> i32 { a + b }\n", encoding="utf-8")
    world.model(_call("edit_file", {"path": "src/calc.rs", "old_string": "pub fn somma", "new_string": "pub fn totale"}, "e1"), _answer("Fatto."), _answer("Fatto."))
    assert "src/main.rs:3" in world.turn().answer
    assert "E0425" in _heard(world, "e1") and "calc::somma(1, 1)" in _heard(world, "e1")


def test_what_cargo_prints_is_read_without_cargo(tmp_path: Path) -> None:
    printed = (
        "    Checking prova v0.1.0 (C:\\prova)\n"
        "src\\main.rs:4:20: error[E0425]: cannot find value `y` in this scope: not found in this scope\n"
        "src\\main.rs:2:9: warning: unused variable: `x`\n"
        'error: could not compile `prova` (bin "prova") due to 1 previous error\n'
    )
    assert project_check.rust_mistakes(printed) == [("src\\main.rs", 4, "E0425", "cannot find value `y` in this scope: not found in this scope")]
    assert project_check.rust_mistakes("error: unclosed table, expected `]`\n --> Cargo.toml:1:9\n") == [("", 0, "", "unclosed table, expected `]`")]
