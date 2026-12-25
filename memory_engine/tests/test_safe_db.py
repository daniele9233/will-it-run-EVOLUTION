"""A damaged database must not keep Prism closed, and must cost as little as possible."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from memory_engine.server import create_app


@contextmanager
def _start(folder: Path) -> Iterator[TestClient]:
    app = create_app(db_path=folder / "memory.sqlite3", prefer_neural=False, use_reranker=False)
    with TestClient(app) as client:
        yield client
    app.state.prism_core.shutdown()
    app.state.pool.shutdown()


def _say(client: TestClient, session: str, text: str) -> None:
    body = {"session_id": session, "project_key": "default", "turn_id": 1, "role": "user", "content": text, "background": False}
    assert client.post("/v1/memory/ingest", json=body).status_code == 200


def _ruin(path: Path, how: str) -> None:
    for suffix in ("-wal", "-shm"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)
    raw = bytearray(path.read_bytes())
    raw = bytearray(os.urandom(4096)) + raw[4096:] if how == "header" else raw[: len(raw) // 2]
    path.write_bytes(raw)


@pytest.mark.parametrize("how", ["header", "half"])
def test_the_copy_of_the_last_start_takes_the_place_of_a_damaged_memory(tmp_path: Path, how: str) -> None:
    with _start(tmp_path) as client:
        _say(client, "a", "La consegna è il 15 gennaio")
    with _start(tmp_path) as client:  # this start keeps a copy
        assert client.get("/health").json()["repairs"] == []
    _ruin(tmp_path / "memory.sqlite3", how)
    with _start(tmp_path) as client:
        repairs = client.get("/health").json()["repairs"]
        assert [(entry["database"], entry["restored"]) for entry in repairs] == [("memory", True)]
        assert "a" in client.get("/v1/memory/projects").json()["known_chats"]
    assert list(tmp_path.glob("memory.sqlite3.damaged-*"))


def test_prism_opens_even_without_a_copy(tmp_path: Path) -> None:
    with _start(tmp_path) as client:
        client.get("/v1/downloads")
    for name in ("memory.sqlite3", "prism_core.sqlite3"):
        _ruin(tmp_path / name, "header")
        (tmp_path / f"{name}.copy").unlink(missing_ok=True)
    with _start(tmp_path) as client:
        repairs = client.get("/health").json()["repairs"]
        assert sorted((entry["database"], entry["restored"]) for entry in repairs) == [("memory", False), ("prism_core", False)]
        assert client.get("/v1/downloads").status_code == 200
        _say(client, "b", "Si ricomincia")


def test_what_the_person_deletes_leaves_the_copy_too(tmp_path: Path) -> None:
    with _start(tmp_path) as client:
        _say(client, "segreto", "La parola segreta è zafferano")
    with _start(tmp_path) as client:
        assert "zafferano".encode() in (tmp_path / "memory.sqlite3.copy").read_bytes()
        assert client.delete("/v1/memory/projects/segreto").json()["forgotten"]
        assert "zafferano".encode() not in (tmp_path / "memory.sqlite3.copy").read_bytes()


def test_a_part_that_does_not_start_is_not_hidden(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: object, **_kwargs: object) -> None:
        raise ImportError("manca un pezzo")

    monkeypatch.setattr("prism_core.routes.attach_core_routes", broken)
    with TestClient(create_app(tmp_path / "memory.sqlite3", api_token="", prefer_neural=False, use_reranker=False)) as client:
        assert "manca un pezzo" in client.get("/health").json()["core_error"]
        _say(client, "a", "La memoria funziona lo stesso")
        client.app.state.pool.shutdown()
