"""Shared fixtures: tests never write into the real Prism data folder."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _copies_in_a_test_folder(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    from prism_core import file_copies, long_output, permissions, web

    folder: Path = tmp_path_factory.mktemp("file-copies")
    monkeypatch.setattr(file_copies, "_root", lambda: folder)
    monkeypatch.setattr(long_output, "_root", lambda: folder / "long-output")
    monkeypatch.setattr(web, "_state_file", lambda: folder / "web.json")
    monkeypatch.setattr(permissions, "_state_file", lambda: folder / "permissions.json")
