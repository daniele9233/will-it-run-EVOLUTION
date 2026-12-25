"""What makes the tools dependable: they show the end of a long output, notice broken files, find near misses, keep servers running."""

from __future__ import annotations

import os
import shutil
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

import pytest
from test_agent_tools_and_reasoning import ws  # noqa: F401

from prism_core import background
from prism_core.tools import MAX_OUTPUT, ApprovalManager, execute_workspace_tool, get_openai_tool_schemas


@pytest.fixture
def do(ws: Path) -> Any:  # noqa: F811
    approvals = ApprovalManager()
    approvals.set_trusted("s", True)
    yield lambda tool, **args: execute_workspace_tool(tool, args, workspace=ws, approvals=approvals, session_id="s").output
    background.stop_all()


def test_a_long_output_keeps_its_end_where_errors_are(do: Any) -> None:
    out = do("run_python", code="print('INIZIO')\nfor n in range(20000): print('riga', n)\nraise ValueError('guasto in fondo')")
    assert "INIZIO" in out and "ValueError: guasto in fondo" in out and "[troncato: altri" in out and len(out) <= MAX_OUTPUT + 200


@pytest.mark.skipif(os.name != "nt", reason="the Windows shell")
def test_accents_printed_by_the_shell_are_readable(do: Any) -> None:
    assert "perché è già città €" in do("powershell", command="Write-Output 'perché è già città €'")
    assert "perché" in do("powershell", command=f"& '{sys.executable}' -c \"print('perch' + chr(233))\"")


@pytest.mark.parametrize(("name", "broken", "line"), [
    ("a.py", "def f():\n    return 1\n\nprint('x'\n", "riga 4"),
    ("a.json", '{\n "a": 1,\n}\n', "riga 2"),
    ("a.toml", "[a]\nb = \n", "riga 2"),
])
def test_a_file_that_does_not_parse_is_reported_at_once(do: Any, name: str, broken: str, line: str) -> None:
    out = do("write_file", path=name, content=broken)
    assert "sintassi" in out and line in out


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_javascript_is_checked_too_also_inside_a_page(do: Any) -> None:
    assert "riga 2" in do("write_file", path="a.js", content="const a = 1;\nfunction ( {\n")
    assert "sintassi" not in do("write_file", path="b.js", content="import x from './a.js';\nexport const y = await x();\n")
    page = "<html>\n<body>\n<script type=\"application/ld+json\">{</script>\n<script>\nlet a = 1;\nlet a = 2;\n</script>\n</body></html>\n"
    assert "riga 6" in do("write_file", path="i.html", content=page)
    assert "sintassi" not in do("write_file", path="ok.html", content=page.replace("let a = 2;", "a = 2;"))


def test_good_files_and_settings_with_comments_raise_no_alarm(do: Any) -> None:
    for name, text in (("a.py", "x = 1\n"), ("tsconfig.json", '{ // nota\n "a": 1, }'), ("a.md", "{{{"), ("vuoto.json", ""), ("s.py", "")):
        assert "sintassi" not in do("write_file", path=name, content=text or "\n")


def test_an_edit_that_breaks_the_file_is_reported(do: Any, ws: Path) -> None:  # noqa: F811
    (ws / "m.py").write_text("def f(a):\n    return a\n", encoding="utf-8")
    assert "riga 1" in do("edit_file", path="m.py", old_string="def f(a):", new_string="def f(a:")


def test_an_edit_forgives_spaces_at_the_end_of_lines(do: Any, ws: Path) -> None:  # noqa: F811
    (ws / "m.py").write_text("def f(a):   \n    return a\n\nx = 1\n", encoding="utf-8")
    assert do("edit_file", path="m.py", old_string="def f(a):\n    return a", new_string="def f(a):\n    return -a").startswith("Modificato")
    assert (ws / "m.py").read_text(encoding="utf-8") == "def f(a):\n    return -a\n\nx = 1\n"


def test_an_edit_that_misses_shows_the_nearest_text(do: Any, ws: Path) -> None:  # noqa: F811
    (ws / "m.py").write_text("import os\n\n\nclass A:\n    def total(self, rows):\n        return sum(rows)\n", encoding="utf-8")
    out = do("edit_file", path="m.py", old_string="def total(self, rows):\n    return sum(rows)", new_string="x")
    assert out.startswith("ERROR") and "righe 5-6" in out and "        return sum(rows)" in out
    out = do("edit_file", path="m.py", old_string="def totale(self, righe):", new_string="x")
    assert "def total(self, rows):" in out
    assert (ws / "m.py").read_text(encoding="utf-8").startswith("import os")


def test_files_are_found_by_name(do: Any, ws: Path) -> None:  # noqa: F811
    for name in ("a/uno.xlsx", "a/b/due.xlsx", "tre.txt", "node_modules/no.xlsx"):
        (ws / name).parent.mkdir(parents=True, exist_ok=True)
        (ws / name).write_text("x", encoding="utf-8")
    out = do("list_dir", glob="*.xlsx")
    assert "a/uno.xlsx" in out and "a/b/due.xlsx" in out and "tre.txt" not in out and "node_modules" not in out
    assert "a/b/due.xlsx" in do("list_dir", path="a", glob="b/*") and "Nessun file" in do("list_dir", glob="*.png")


def test_a_big_folder_says_what_it_leaves_out(do: Any, ws: Path) -> None:  # noqa: F811
    for n in range(230):
        (ws / f"f{n:03}.txt").touch()
    assert "altri 30" in do("list_dir")


SERVER = "import http.server,sys\nprint('acceso su 0', flush=True)\ns=http.server.HTTPServer(('127.0.0.1',0),http.server.SimpleHTTPRequestHandler)\nprint('porta',s.server_port,flush=True)\ns.serve_forever()"


def test_a_server_stays_on_while_the_work_goes_on(do: Any, ws: Path) -> None:  # noqa: F811
    (ws / "s.py").write_text(SERVER, encoding="utf-8")
    started = time.perf_counter()
    out = do("powershell", command=f"& '{sys.executable}' s.py", background=True)
    assert time.perf_counter() - started < 8 and "porta" in out and "bg1" in out
    port = out.split("porta", 1)[1].split()[0]
    assert urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5).status == 200
    assert "GET /" in do("background_task", id="bg1", action="read")
    assert [task["id"] for task in background.running("s")] == ["bg1"] and background.running("un'altra chat") == []
    assert "fermato" in do("background_task", id="bg1", action="stop").lower()
    with pytest.raises(OSError):
        urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2)
    assert background.running("s") == []


def test_a_background_command_that_fails_at_once_says_so(do: Any) -> None:
    out = do("powershell", command=f"& '{sys.executable}' -c \"raise SystemExit('porta occupata')\"", background=True)
    assert "porta occupata" in out and "terminato" in out


def test_waiting_for_a_background_command_gives_only_what_is_new(do: Any) -> None:
    do("powershell", command=f"& '{sys.executable}' -u -c \"import time; print('uno'); time.sleep(3); print('due')\"", background=True)
    out = do("background_task", id="bg1", action="read", wait=20)
    assert "due" in out and "uno" not in out and "codice 0" in out
    assert "Nessun" in do("background_task", id="bg9", action="read")


def test_a_command_that_never_ends_is_told_about_the_background(do: Any) -> None:
    assert "background" in do("powershell", command=f"& '{sys.executable}' -c \"import time; time.sleep(60)\"", timeout=2)


def test_the_new_tools_are_offered() -> None:
    names = {tool["function"]["name"]: tool["function"]["parameters"]["properties"] for tool in get_openai_tool_schemas()}
    assert "background" in names["powershell"] and "glob" in names["list_dir"] and "background_task" in names
