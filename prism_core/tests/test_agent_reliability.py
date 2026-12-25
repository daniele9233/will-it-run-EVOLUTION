"""The agent against a model that falls silent, breaks, repeats itself or writes nonsense."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_agent_resume import _World, world  # noqa: F401
from test_agent_tools_and_reasoning import _answer, _call, ws  # noqa: F401

from prism_core.agent import AgentOrchestrator
from prism_core.cloud import CloudVault
from prism_core.model_link import explain
from prism_core.tools import ApprovalManager


class _Model:
    """A real HTTP server: each request runs the next step of the script, the last one again and again."""

    def __init__(self) -> None:
        self.script: list[Any] = []
        self.asked = 0
        self.bodies: list[dict[str, Any]] = []
        self.slots: Any = None  # what /slots says, as llama-server does
        model = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: Any) -> None: ...

            def do_GET(self) -> None:
                data = json.dumps(model.slots() if model.slots else {}).encode()
                self.send_response(200 if model.slots else 404)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self) -> None:
                model.bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                step = model.script[min(model.asked, len(model.script) - 1)]
                model.asked += 1
                try:
                    step(self)
                except OSError:
                    pass

            def say(self, **delta: Any) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                event = json.dumps({"choices": [{"delta": delta, "finish_reason": "stop"}]})
                self.wfile.write(f"data: {event}\n\ndata: [DONE]\n\n".encode())

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.spec = {"endpoint": f"http://127.0.0.1:{self.server.server_port}", "ctx_size": 32768, "native_timings": True}


@pytest.fixture
def model() -> Iterator[_Model]:
    fake = _Model()
    yield fake
    fake.server.shutdown()


def _broken(handler: Any) -> None:
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Content-Length", "1000")
    handler.end_headers()
    handler.wfile.write(b'data: {"choices": [{"delta": {"content": "met"}}]}\n\n')


def _turn(model: _Model, ws: Path, **kwargs: Any) -> Any:  # noqa: F811
    agent = AgentOrchestrator(approvals=ApprovalManager(), cloud_vault=CloudVault())
    kwargs.setdefault("messages", [{"role": "user", "content": "Lavora sul progetto"}])
    return agent, lambda: agent.start_turn(
        session_id="s", project_key="p", workspace=str(ws), model_spec=dict(model.spec), progress_id="r", **kwargs)


@pytest.mark.parametrize("headers_first", [True, False])
def test_stop_does_not_wait_for_a_silent_model(model: _Model, ws: Path, headers_first: bool) -> None:  # noqa: F811
    def silent(handler: Any) -> None:
        if headers_first:
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream")
            handler.end_headers()
        time.sleep(15)

    model.script = [silent]
    agent, turn = _turn(model, ws)
    found: list[Any] = []
    worker = threading.Thread(target=lambda: found.append(turn()))
    worker.start()
    while not model.asked:
        time.sleep(0.02)
    time.sleep(0.2)
    stopped = time.perf_counter()
    assert agent.cancel("r")
    worker.join(10)
    assert found and found[0].status == "cancelled" and time.perf_counter() - stopped < 1


def test_a_connection_that_breaks_once_is_tried_again(model: _Model, ws: Path) -> None:  # noqa: F811
    model.script = [_broken, lambda handler: handler.say(content="Eccomi.")]
    _agent, turn = _turn(model, ws)
    result = turn()
    assert (result.status, result.answer, model.asked) == ("completed", "Eccomi.", 2)


def test_a_model_that_keeps_breaking_is_explained_in_plain_words(model: _Model, ws: Path) -> None:  # noqa: F811
    model.script = [_broken]
    _agent, turn = _turn(model, ws)
    result = turn()
    assert result.status == "error" and "modello" in result.error and "peer closed" not in result.error


@pytest.mark.parametrize(("failure", "word"), [
    (httpx.ConnectError("[WinError 10061]"), "non risponde"),
    (httpx.ReadTimeout("timed out"), "minuti"),
    (RuntimeError("Runtime locale HTTP 500 · CUDA out of memory"), "memoria della scheda video"),
    (json.JSONDecodeError("Expecting value", "", 0), "illeggibile"),
    (RuntimeError("Nessun runtime locale attivo"), "Nessun runtime locale attivo"),
])
def test_errors_speak_the_language_of_the_person(failure: Exception, word: str) -> None:
    assert word in explain(failure)


def test_an_action_repeated_without_end_stops_early(world: _World) -> None:  # noqa: F811
    (world.ws / "a.txt").write_text("x", encoding="utf-8")
    same = [_call("read_file", {"path": "a.txt"}, f"c{n}") for n in range(40)]
    world.model(*same)
    result = world.turn()
    assert len(world.sent) <= 8 and "stessa azione" in result.answer
    assert world.agent.unfinished(), "il lavoro si può riprendere"
    told = [m["content"] for m in world.sent[-1] if m["role"] == "user"]
    assert any("a.txt" in str(text) and "read_file" in str(text) for text in told), "prima di fermarsi gli si spiega che cosa sta ripetendo"


def test_half_an_emoji_does_not_break_the_answer(world: _World) -> None:  # noqa: F811
    world.model(_call("write_file", {"path": "e.txt", "content": "ciao \ud83d fine"}), _answer("fatto \ud83d"))
    result = world.turn()
    assert result.status == "completed" and result.model_dump_json()
    assert (world.ws / "e.txt").read_text(encoding="utf-8").startswith("ciao ")


@pytest.mark.parametrize("args", [{"path": ["a"], "content": {"b": 1}}, {"path": "a.txt", "content": ["uno"]}])
def test_arguments_of_the_wrong_kind_are_sent_back(world: _World, args: dict[str, Any]) -> None:  # noqa: F811
    before = sorted(path.name for path in world.ws.iterdir())
    world.model(_call("write_file", args), _answer("ok"))
    world.turn()
    told = next(m["content"] for m in world.sent[-1] if m["role"] == "tool")
    assert told.startswith("ERROR") and sorted(path.name for path in world.ws.iterdir()) == before


def test_a_number_written_as_text_is_accepted(world: _World) -> None:  # noqa: F811
    (world.ws / "n.txt").write_text("uno\ndue\ntre\n", encoding="utf-8")
    world.model(_call("read_file", {"path": "n.txt", "offset": "2", "limit": "1"}), _answer("ok"))
    world.turn()
    told = next(m["content"] for m in world.sent[-1] if m["role"] == "tool")
    assert "due" in told and "uno" not in told


def test_a_busy_cloud_service_is_asked_again(model: _Model, monkeypatch: pytest.MonkeyPatch) -> None:
    from prism_core import cloud

    def busy(handler: Any) -> None:
        handler.send_response(429)
        handler.send_header("Retry-After", "0")
        handler.end_headers()

    def ready(handler: Any) -> None:
        handler.send_response(200)
        handler.end_headers()
        handler.wfile.write(json.dumps({"choices": [{"message": {"content": "Eccomi"}}]}).encode())

    monkeypatch.setitem(cloud.CLOUD_PROVIDERS["openai"], "base_url", model.spec["endpoint"])
    vault = CloudVault()
    monkeypatch.setattr(vault, "load_key", lambda _provider: "chiave")
    ask = {"provider": "openai", "model_id": "m", "messages": [{"role": "user", "content": "ciao"}], "cancelled": threading.Event()}
    model.script = [busy, busy, ready]
    assert vault.chat_completion(**ask)["content"] == "Eccomi" and model.asked == 3

    def refused(handler: Any) -> None:
        handler.send_response(401)
        handler.end_headers()

    model.script, model.asked = [refused], 0
    with pytest.raises(httpx.HTTPStatusError) as failure:
        vault.chat_completion(**ask)
    assert model.asked == 1 and "chiave" in explain(failure.value), "una chiave sbagliata non si riprova"


def test_the_interface_knows_when_the_model_went_away(model: _Model, ws: Path) -> None:  # noqa: F811
    model.script = [_broken]
    _agent, turn = _turn(model, ws)
    assert turn().model_lost is True

    def full(handler: Any) -> None:
        handler.send_response(500)
        handler.end_headers()
        handler.wfile.write(b'{"error": {"message": "CUDA out of memory"}}')

    model.script, model.asked = [full], 0
    _agent, turn = _turn(model, ws)
    assert turn().model_lost is False, "ripartire non serve se la memoria non basta"
