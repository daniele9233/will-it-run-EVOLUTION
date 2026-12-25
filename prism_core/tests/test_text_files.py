"""Files that are not UTF-8, too big or in use: what is in them is found, and changing them ruins nothing."""

from __future__ import annotations

import errno
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_agent_tools_and_reasoning import ws  # noqa: F401

from prism_core import tools
from prism_core.file_search import decoded, encoded
from prism_core.tools import execute_workspace_tool

ROWS = "Nome;Città\r\nNiccolò;Forlì\r\n"


def _do(ws: Path, tool: str, **args: Any) -> str:  # noqa: F811
    return execute_workspace_tool(tool, args, workspace=ws).output


@pytest.mark.parametrize("encoding", ["cp1252", "utf-8", "utf-8-sig", "utf-16"])
def test_a_file_saved_by_another_program_keeps_its_encoding(ws: Path, encoding: str) -> None:  # noqa: F811
    path = ws / "clienti.csv"
    path.write_bytes(ROWS.encode(encoding))
    assert _do(ws, "read_file", path="clienti.csv") == ROWS.replace("\r\n", "\n")
    assert "clienti.csv:2: Niccolò;Forlì" in _do(ws, "grep", pattern="Forlì")
    _do(ws, "edit_file", path="clienti.csv", old_string="Forlì\n", new_string="Forlì\nÈlia;Cantù\n")
    assert path.read_bytes() == (ROWS + "Èlia;Cantù\r\n").encode(encoding)
    _do(ws, "write_file", path="clienti.csv", content="Nome;Città\nZoè;Patù\n")
    assert decoded(path.read_bytes())[1] == encoding
    assert "Patù" in path.read_bytes().decode(encoding)


def test_a_letter_the_old_encoding_does_not_have_turns_the_file_into_utf8(ws: Path) -> None:  # noqa: F811
    path = ws / "note.txt"
    path.write_bytes("città".encode("cp1252"))
    _do(ws, "edit_file", path="note.txt", old_string="città", new_string="città → 東京")
    assert path.read_text(encoding="utf-8") == "città → 東京"


def test_a_damaged_utf8_file_is_not_taken_for_an_old_one(ws: Path) -> None:  # noqa: F811
    data = "è già così più in là".encode() + b"\xff" + "perché".encode()
    text, encoding = decoded(data)
    assert "più in là" in text and encoding is None
    (ws / "rotto.txt").write_bytes(data)
    assert _do(ws, "edit_file", path="rotto.txt", old_string="già", new_string="ora").startswith("ERROR")
    assert (ws / "rotto.txt").read_bytes() == data


@pytest.mark.parametrize("encoding", ["cp1252", "utf-8", "utf-8-sig", "utf-16"])
def test_decoding_and_encoding_give_back_the_same_bytes(encoding: str) -> None:
    data = ROWS.encode(encoding)
    assert encoded(*decoded(data)) == data


def test_grep_reads_big_files_to_the_end(ws: Path) -> None:  # noqa: F811
    (ws / "grande.log").write_bytes(b"riga di prova\r\n" * 400_000 + "AGO nel pagliaio di Forlì\r\n".encode("cp1252"))
    assert _do(ws, "grep", pattern="AGO.*Forlì") == "grande.log:400001: AGO nel pagliaio di Forlì"


def test_grep_says_which_files_it_could_not_open(ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from prism_core import file_search

    (ws / "aperto.txt").write_text("AGO", encoding="utf-8")
    real = Path.open

    def busy(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self.name == "aperto.txt":
            raise PermissionError(errno.EACCES, "in uso")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", busy)
    found = file_search.search(ws, ws, "AGO")
    assert "Nessun risultato" in found and "aperto.txt" in found


def test_nothing_is_written_when_the_disk_has_no_room(ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    path = ws / "importante.txt"
    path.write_text("contenuto prezioso", encoding="utf-8")
    writes: list[Path] = []
    real = Path.write_bytes
    monkeypatch.setattr(tools.shutil, "disk_usage", lambda _path: SimpleNamespace(free=10))
    monkeypatch.setattr(tools.Path, "write_bytes", lambda self, data: writes.append(self) or real(self, data))
    assert "disco è pieno" in _do(ws, "write_file", path="importante.txt", content="x" * 2_000_000)
    assert path.resolve() not in writes and path.read_text(encoding="utf-8") == "contenuto prezioso"


def test_a_full_disk_leaves_the_file_as_it_was(ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    path = ws / "importante.txt"
    path.write_text("contenuto prezioso", encoding="utf-8")
    real, tries = Path.write_bytes, []

    def full(self: Path, data: bytes) -> int:
        if self == path.resolve() and not tries:
            tries.append(1)
            real(self, data[:5])
            raise OSError(errno.ENOSPC, "Spazio esaurito")
        return real(self, data)

    monkeypatch.setattr(tools.Path, "write_bytes", full)
    assert _do(ws, "write_file", path="importante.txt", content="testo nuovo molto lungo").startswith("ERROR")
    assert path.read_text(encoding="utf-8") == "contenuto prezioso"
