"""The agent opens apps, sites, folders and documents on the PC. A program given by its path needs a yes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from prism_core import open_on_pc
from prism_core.tools import classify_tool, execute_workspace_tool, get_openai_tool_schemas


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[str]:
    seen: list[str] = []
    monkeypatch.setattr(open_on_pc, "_open_with_system", seen.append)
    monkeypatch.setattr(open_on_pc, "_start", lambda command: seen.append(" ".join(command)))
    monkeypatch.setattr(open_on_pc.outside, "person_folder", lambda name: tmp_path / "home" / name)
    (tmp_path / "home" / "Downloads").mkdir(parents=True)
    return seen


@pytest.mark.parametrize(("target", "kind"), [
    ("https://example.com/a?b=c", "site"), ("www.repubblica.it", "site"), ("github.com/x/y", "site"), ("Download", "place"), ("relazione.docx", "place"),
    ("index.html", "place"), ("setup.exe", "program"), ("script.ps1", "program"), ("scorciatoia.lnk", "program"), ("Spotify", "app"), ("blocco note", "app"),
])
def test_what_is_meant(target: str, kind: str, tmp_path: Path, opened: list[str]) -> None:
    for name in ("relazione.docx", "index.html", "setup.exe", "script.ps1", "scorciatoia.lnk"):
        (tmp_path / name).write_text("x")
    assert open_on_pc.what_is(target, tmp_path)[0] == kind
    risky = classify_tool("open_on_pc", {"target": target}, workspace=tmp_path)
    assert risky.requires_approval is (kind == "program")
    assert opened == [], "decidere non apre nulla"


@pytest.mark.parametrize("target", ["", r"\\server\cartella", "//server/x", "file:///C:/x", "ms-settings:", "a & calc", "javascript:alert(1)", "C:/non/esiste.txt"])
def test_what_makes_no_sense_is_refused(target: str, tmp_path: Path, opened: list[str]) -> None:
    result = execute_workspace_tool("open_on_pc", {"target": target}, workspace=tmp_path)
    assert not result.ok and result.output.startswith("ERROR") and opened == []


def test_it_opens(tmp_path: Path, opened: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    def run(target: str) -> Any:
        return execute_workspace_tool("open_on_pc", {"target": target}, workspace=tmp_path)

    (tmp_path / "conti.xlsx").write_text("x")
    assert run("conti.xlsx").ok and run("example.com").ok and run("Downloads").ok
    assert opened == [str((tmp_path / "conti.xlsx").resolve()), "https://example.com", str((tmp_path / "home" / "Downloads").resolve())]
    monkeypatch.setattr(open_on_pc, "_in_start_menu", lambda name: None)
    monkeypatch.setattr(open_on_pc.shutil, "which", lambda name: None)
    if open_on_pc.sys.platform != "darwin":
        assert "non è installata" in run("ProgrammaInesistente").output


@pytest.mark.skipif(open_on_pc.os.name != "nt", reason="menu Start di Windows")
def test_apps_are_found_in_the_start_menu(tmp_path: Path, opened: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    menu = tmp_path / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    (menu / "GIMP").mkdir(parents=True)
    for name in ("GIMP/GIMP 3.0.lnk", "GIMP/Disinstalla GIMP.lnk", "Gimpressione.lnk"):
        (menu / name).write_text("x")
    monkeypatch.setenv("ProgramData", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path / "vuoto"))
    open_on_pc.open_it("gimp", tmp_path)
    open_on_pc.open_it("Calcolatrice", tmp_path)
    assert opened == [str(menu / "GIMP" / "GIMP 3.0.lnk"), "calc"]


def test_the_model_can_ask_for_it() -> None:
    assert "open_on_pc" in {tool["function"]["name"] for tool in get_openai_tool_schemas()}
