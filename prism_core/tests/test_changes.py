"""What one answer changed in the project can be seen line by line, undone and put back."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_agent_resume import _World, world  # noqa: F401
from test_agent_tools_and_reasoning import _answer, _call, ws  # noqa: F401

from memory_engine.server import create_app
from prism_core import changes, file_copies

OK = [_answer("fatto")] * 4


@pytest.fixture(autouse=True)
def _own_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PRISM_DATA_DIR", str(tmp_path / "dati"))


def _files(ws: Path) -> dict[str, str]:  # noqa: F811
    return {p.relative_to(ws).as_posix(): p.read_text(encoding="utf-8") for p in sorted(ws.rglob("*")) if p.is_file()}


def test_everything_an_answer_did_can_be_undone_and_put_back(world: _World) -> None:  # noqa: F811
    (world.ws / "a.txt").write_text("uno\ndue\ntre\n", encoding="utf-8")
    (world.ws / "via.txt").write_text("da togliere\n", encoding="utf-8")
    (world.ws / "fermo.txt").write_text("fermo", encoding="utf-8")
    before = _files(world.ws)
    world.model(
        _call("edit_file", {"path": "a.txt", "old_string": "due", "new_string": "DUE"}, "1"),
        _call("edit_file", {"path": "a.txt", "old_string": "tre", "new_string": "tre\nquattro"}, "2"),
        _call("write_file", {"path": "nuovo/b.md", "content": "ciao\n"}, "3"),
        _call("delete_file", {"path": "via.txt"}, "4"), *OK,
    )
    result = world.turn(trust_session=True)
    after = _files(world.ws)
    assert {c["path"]: (c["kind"], c["added"], c["removed"]) for c in result.changes} == {
        "a.txt": ("modified", 2, 1), "nuovo/b.md": ("created", 1, 0), "via.txt": ("deleted", 0, 1),
    }
    seen = {c["path"]: c["diff"] for c in changes.listing("s", result.changes_id)["files"]}
    assert "-due" in seen["a.txt"] and "+DUE" in seen["a.txt"] and "+quattro" in seen["a.txt"] and " uno" in seen["a.txt"]

    assert changes.undo("s", result.changes_id) == {"undone": True, "done": ["a.txt", "nuovo/b.md", "via.txt"], "skipped": []}
    assert _files(world.ws) == before and not (world.ws / "nuovo").exists()
    assert changes.listing("s", result.changes_id)["undone"] is True
    assert changes.undo("s", result.changes_id, back=True)["undone"] is False
    assert _files(world.ws) == after


def test_what_a_command_changes_is_seen_too(world: _World) -> None:  # noqa: F811
    (world.ws / "a.txt").write_text("uno", encoding="utf-8")
    code = "open('a.txt','w').write('due'); open('c.txt','w').write('x')"
    world.model(_call("run_python", {"code": code}, "1"), *OK)
    result = world.turn(trust_session=True)
    assert [(c["path"], c["kind"]) for c in result.changes] == [("a.txt", "modified"), ("c.txt", "created")]
    changes.undo("s", result.changes_id)
    assert _files(world.ws)["a.txt"] == "uno" and "c.txt" not in _files(world.ws)


def test_undo_does_not_touch_what_the_person_wrote_later(world: _World) -> None:  # noqa: F811
    (world.ws / "a.txt").write_text("uno", encoding="utf-8")
    world.model(_call("write_file", {"path": "a.txt", "content": "due"}, "1"), _call("write_file", {"path": "b.txt", "content": "x"}, "2"), *OK)
    result = world.turn()
    (world.ws / "a.txt").write_text("scritto a mano", encoding="utf-8")
    assert changes.undo("s", result.changes_id) == {"undone": True, "done": ["b.txt"], "skipped": ["a.txt"]}
    assert _files(world.ws)["a.txt"] == "scritto a mano"


def test_the_model_is_told_that_its_work_was_undone(world: _World) -> None:  # noqa: F811
    world.model(_call("write_file", {"path": "a.txt", "content": "due"}, "1"), *OK)
    result = world.turn()
    changes.undo("s", result.changes_id)
    world.model(*OK)
    world.turn("e adesso?")
    last = world.sent[-1][-1]["content"]
    assert "a.txt" in last and "annullato" in last and last.endswith("e adesso?")
    world.turn("altro")
    assert "annullato" not in world.sent[-1][-1]["content"]


def test_an_answer_that_changes_nothing_has_no_changes(world: _World) -> None:  # noqa: F811
    (world.ws / "a.txt").write_text("uno", encoding="utf-8")
    world.model(
        _call("edit_file", {"path": "a.txt", "old_string": "uno", "new_string": "due"}, "1"),
        _call("edit_file", {"path": "a.txt", "old_string": "due", "new_string": "uno"}, "2"), *OK,
    )
    result = world.turn()
    assert result.changes == [] and result.changes_id is None


def test_work_that_goes_on_after_a_restart_keeps_one_list(world: _World) -> None:  # noqa: F811
    world.cut(_call("write_file", {"path": "a.txt", "content": "uno"}, "1"))
    world.model(_call("write_file", {"path": "b.txt", "content": "due"}, "2"), *OK)
    result = world.turn(None, continue_run=world.agent.unfinished("s")[0]["run_id"])
    assert [c["path"] for c in result.changes] == ["a.txt", "b.txt"]


def test_the_interface_can_ask_for_it(tmp_path: Path, ws: Path) -> None:  # noqa: F811
    (ws / "a.txt").write_text("uno", encoding="utf-8")
    changes.keep("chat 1", "giro", ws, ws / "a.txt")
    (ws / "a.txt").write_text("due", encoding="utf-8")
    changes.close("chat 1", "giro")
    app = create_app(tmp_path / "m.sqlite3", prefer_neural=False, use_reranker=False)
    with TestClient(app) as client:
        assert client.get("/v1/agent/changes/giro", params={"session_id": "chat 1"}).json()["files"][0]["path"] == "a.txt"
        assert client.post("/v1/agent/changes/giro", json={"session_id": "chat 1", "back": False}).json()["done"] == ["a.txt"]
        assert client.get("/v1/agent/changes/niente", params={"session_id": "chat 1"}).status_code == 404
        assert client.get("/v1/agent/changes/..%2F..", params={"session_id": "chat 1"}).status_code == 404
    app.state.prism_core.shutdown()
    app.state.pool.shutdown()
    assert (ws / "a.txt").read_text(encoding="utf-8") == "uno"


def test_a_copy_that_cannot_be_saved_costs_neither_the_answer_nor_the_undo(ws: Path) -> None:  # noqa: F811
    """A full disk, an antivirus or a path too long for Windows. A folder in its place makes the disk refuse the copy."""
    target = ws / "a.txt"
    target.write_bytes(b"prima")
    changes.keep("s", "c", ws, target)
    target.write_bytes(b"dopo")
    (changes._folder("s", "c") / f"{hashlib.sha256(b'dopo').hexdigest()}.copy").mkdir()

    assert changes.close("s", "c") == [{"path": "a.txt", "kind": "modified", "added": 1, "removed": 1}]
    assert changes.listing("s", "c")["files"] == [{"path": "a.txt", "kind": "modified", "added": 0, "removed": 0, "diff": ""}]
    assert changes.undo("s", "c")["done"] == ["a.txt"]
    assert target.read_bytes() == b"prima"
    assert changes.undo("s", "c", back=True)["skipped"] == ["a.txt"]
    assert target.read_bytes() == b"prima"


def test_an_answer_whose_changes_cannot_be_written_down_is_not_lost(ws: Path) -> None:  # noqa: F811
    changes.keep("s", "c", ws, ws / "nuovo.txt")
    (ws / "nuovo.txt").write_text("ciao", encoding="utf-8")
    (changes._folder("s", "c") / "index.new").mkdir()
    assert changes.close("s", "c") == []


def test_a_command_is_not_lost_when_what_it_changed_cannot_be_kept(ws: Path) -> None:  # noqa: F811
    (ws / "a.txt").write_text("prima", encoding="utf-8")
    watch = changes.Watch(ws)
    watch.look()
    (ws / "a.txt").write_text("dopo, scritto da un comando", encoding="utf-8")
    place = changes._folder("s", "c")
    place.parent.mkdir(parents=True)
    place.write_text("al posto della cartella", encoding="utf-8")
    watch.record("s", "c")
    assert changes.close("s", "c") == []


def test_a_file_already_written_is_not_reported_as_failed(ws: Path) -> None:  # noqa: F811
    target = ws / "a.txt"
    target.write_text("scritto da Prism", encoding="utf-8")
    (file_copies._folder("s", target) / "info.json").mkdir(parents=True)
    file_copies.wrote("s", target)
    assert file_copies.save("s", target)  # not known as Prism's own text: a copy more, never one less
