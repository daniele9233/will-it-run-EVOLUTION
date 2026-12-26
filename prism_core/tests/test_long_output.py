"""A long output is kept whole: the model sees the errors in the middle, and can read and search the rest."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any

import pytest

from prism_core import long_output
from prism_core.tools import MAX_OUTPUT, ApprovalManager, execute_workspace_tool

NOISE = "print('INIZIO')\nfor n in range(1, 4001):\n    print('src/app.ts:210 ERROR TS2304: Cannot find name Foo' if n == 2000 else f'passo {n} ok, 0 errors')\nprint('FINE')"


@pytest.fixture
def do(tmp_path: Path) -> Any:
    def run(tool: str, session: str = "s", **args: Any) -> Any:
        return execute_workspace_tool(tool, args, workspace=tmp_path, approvals=ApprovalManager(), session_id=session)

    return run


def _address(output: str) -> str:
    return re.search(r"@output/[0-9a-f]{8}\.txt", output).group(0)  # type: ignore[union-attr]


def test_the_error_in_the_middle_is_seen(do: Any) -> None:
    out = do("run_python", code=NOISE).output
    assert "INIZIO" in out and out.rstrip().endswith("FINE") and len(out) <= MAX_OUTPUT
    assert re.search(r"\n  2002: src/app\.ts:210 ERROR TS2304", out), "con il numero di riga del testo intero"
    assert out.count("0 errors") < 700 and "Righe con errori nella parte tolta:\n  2002" in out, "«0 errors» non è un errore"


def test_the_rest_can_be_read_and_searched(do: Any) -> None:
    where = _address(do("run_python", code=NOISE).output)
    assert do("read_file", path=where, line=2002).output.startswith("src/app.ts:210 ERROR")
    found = do("grep", path=where, pattern="passo 1777 ")
    assert found.ok and "passo 1777 ok" in found.output and where in found.output


def test_a_short_output_stays_as_it_is(do: Any) -> None:
    assert do("run_python", code="print('ciao')").output == "exit code 0\nciao" and not long_output._root().exists()


def test_only_its_own_chat_can_read_it(do: Any, tmp_path: Path) -> None:
    where = _address(do("run_python", code=NOISE).output)
    assert "non c'è più" in do("read_file", session="altra", path=where).output
    for path in ("@output/../s/" + where[8:], "@output/../../../segreto.txt", "@output/", "@output/a.txt"):
        result = do("read_file", session="altra", path=path)
        assert not result.ok and "non c'è più" in result.output
    long_output.forget("s")
    assert not do("read_file", path=where).ok


def test_one_endless_line_and_many_errors(do: Any) -> None:
    out = long_output.shorten("s", "x" * 500_000, MAX_OUTPUT)
    assert len(out) <= MAX_OUTPUT and "[troncato: altri" in out
    out = long_output.shorten("s", "\n".join(f"error number {n} " + "y" * 300 for n in range(5000)), MAX_OUTPUT)
    assert len(out) <= MAX_OUTPUT and "… e altre" in out


def test_secrets_are_not_kept(do: Any) -> None:
    long_output.shorten("s", "sk-" + "a1B2" * 12 + "\n" + "riga\n" * 9000, MAX_OUTPUT)
    assert "a1B2a1B2" not in next(long_output._root().glob("*/*.txt")).read_text(encoding="utf-8")


def test_old_ones_go_away() -> None:
    long_output.shorten("vecchia", "riga\n" * 9000, MAX_OUTPUT)
    old = next(long_output._root().glob("*/*.txt"))
    os.utime(old, (time.time() - 8 * 86_400,) * 2)
    long_output.shorten("nuova", "riga\n" * 9000, MAX_OUTPUT)
    assert not old.exists() and len(list(long_output._root().glob("*/*.txt"))) == 1
