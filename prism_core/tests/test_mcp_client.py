"""External tools (MCP): real servers on a pipe and on the network, and how the agent uses them."""

from __future__ import annotations

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient
from test_agent_tools_and_reasoning import TOKEN, _answer, _call, ws  # noqa: F401

from memory_engine.server import create_app
from prism_core.agent import AgentOrchestrator
from prism_core.cloud import CloudVault
from prism_core.mcp_client import McpHub, parse_source
from prism_core.tools import ApprovalManager

SERVER = str(Path(__file__).with_name("mcp_test_server.py"))


@pytest.fixture
def hub(tmp_path: Path) -> Iterator[McpHub]:
    hub = McpHub(tmp_path / "mcp_servers.json")
    yield hub
    hub.close()


def _add(hub: McpHub, name: str = "note", **more: Any) -> None:
    hub.add({name: {"command": sys.executable, "args": ["-I", SERVER], **more}})


def _names(schemas: list[dict[str, Any]]) -> list[str]:
    return [s["function"]["name"] for s in schemas]


def test_the_tools_of_a_local_server_can_be_listed_and_called(hub: McpHub) -> None:
    _add(hub)
    schemas = hub.schemas()
    assert _names(schemas)[:3] == ["mcp__note__cerca", "mcp__note__scrivi", "mcp__note__svuota"] and len(schemas) == 8
    ok, text, images = hub.call("mcp__note__cerca", {"testo": "perché €"})
    assert (ok, text, images) == (True, "cerca: perché €", [])
    assert hub.status()[0]["state"] == "ready" and hub.status()[0]["tools"] == 8


def test_schemas_are_reduced_to_what_every_runtime_understands(hub: McpHub) -> None:
    _add(hub)
    params = {s["function"]["name"]: s["function"]["parameters"] for s in hub.schemas()}
    assert params["mcp__note__cerca"] == {"type": "object", "properties": {"testo": {"type": "string"}}, "required": ["testo"]}
    assert params["mcp__note__scrivi"]["properties"]["testo"] == {"type": "string", "description": "Il testo"}


def test_pictures_and_errors_are_told_apart(hub: McpHub) -> None:
    _add(hub)
    ok, text, images = hub.call("mcp__note__foto", {})
    assert ok and images[0][1].startswith("data:image/png;base64,") and "immagin" in text
    assert hub.call("mcp__note__sbaglia", {})[0] is False
    assert hub.call("mcp__note__inesistente", {})[0] is False


def test_a_server_that_dies_says_why_and_comes_back(hub: McpHub) -> None:
    _add(hub)
    ok, text, _ = hub.call("mcp__note__muore", {})
    assert not ok and "caduto per un guasto" in text
    assert hub.call("mcp__note__cerca", {"testo": "a"})[0]


def test_a_call_that_never_ends_can_be_stopped(hub: McpHub) -> None:
    _add(hub)
    hub.schemas()
    started = time.monotonic()
    ok, text, _ = hub.call("mcp__note__lento", {}, cancelled=lambda: time.monotonic() - started > 0.5)
    assert not ok and "interrott" in text and time.monotonic() - started < 5


def test_a_program_that_is_not_there_is_explained(hub: McpHub) -> None:
    hub.add({"assente": {"command": "programma-che-non-esiste", "args": []}})
    assert hub.schemas() == []
    state = hub.status()[0]
    assert state["state"] == "error" and "programma-che-non-esiste" in state["error"]


def test_keys_are_kept_secret_but_reach_the_server(hub: McpHub, tmp_path: Path) -> None:
    _add(hub, env={"NOTE_KEY": "segreto-1234"})
    assert hub.call("mcp__note__chiave", {})[1] == "ha la chiave"
    if sys.platform == "win32":
        assert "segreto-1234" not in (tmp_path / "mcp_servers.json").read_text(encoding="utf-8")
    assert "segreto-1234" not in json.dumps(hub.status()) and hub.status()[0]["secrets"] == ["NOTE_KEY"]
    again = McpHub(tmp_path / "mcp_servers.json")
    try:
        assert again.call("mcp__note__chiave", {})[1] == "ha la chiave"
    finally:
        again.close()


def test_a_server_can_be_switched_off_and_removed(hub: McpHub) -> None:
    _add(hub)
    hub.change("note", enabled=False)
    assert hub.schemas() == [] and hub.status()[0]["state"] == "off" and not hub.active()
    hub.change("note", enabled=True)
    assert hub.schemas() and hub.active()
    hub.remove("note")
    assert hub.status() == [] and hub.schemas() == []


class _Handler(BaseHTTPRequestHandler):
    seen: list[dict[str, Any]] = []
    live = True

    def do_POST(self) -> None:  # noqa: N802
        msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append({"method": msg.get("method"), "session": self.headers.get("Mcp-Session-Id"), "auth": self.headers.get("Authorization"), "accept": self.headers.get("Accept")})
        if self.headers.get("Authorization") != "Bearer abc":
            self.send_response(401)
            self.end_headers()
            return
        if msg.get("method") == "tools/call" and not self.live:
            type(self).live = True
            self.send_response(404)  # the session has expired
            self.end_headers()
            return
        if "id" not in msg:
            self.send_response(202)
            self.end_headers()
            return
        result = {
            "initialize": {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "rete", "version": "1"}},
            "tools/list": {"tools": [{"name": "meteo.oggi", "description": "Il meteo", "inputSchema": {"type": "object"}}]},
            "tools/call": {"content": [{"type": "text", "text": "sole"}], "structuredContent": {"gradi": 21}},
        }[msg["method"]]
        body = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result})
        stream = msg["method"] == "tools/call"
        data = (": ciao\n\nevent: message\ndata: {\"jsonrpc\":\"2.0\",\"method\":\"notifications/progress\"}\n\nevent: message\ndata: " + body + "\n\n" if stream else body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
        self.send_header("Content-Length", str(len(data)))
        if msg["method"] == "initialize":
            self.send_header("Mcp-Session-Id", "sess-1")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_: Any) -> None:
        pass


@pytest.fixture
def site() -> Iterator[str]:
    _Handler.seen, _Handler.live = [], True
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/mcp"
    server.shutdown()
    server.server_close()


def test_a_server_on_the_network_works_too(hub: McpHub, site: str) -> None:
    hub.add({"rete": {"url": site, "headers": {"Authorization": "Bearer abc"}}})
    assert _names(hub.schemas()) == ["mcp__rete__meteo_oggi"]
    ok, text, _ = hub.call("mcp__rete__meteo_oggi", {})
    assert ok and text == "sole"
    assert _Handler.seen[-1]["session"] == "sess-1" and "text/event-stream" in _Handler.seen[-1]["accept"]
    _Handler.live = False
    assert hub.call("mcp__rete__meteo_oggi", {})[0], "una sessione scaduta si riapre"


def test_a_wrong_key_is_explained(hub: McpHub, site: str) -> None:
    hub.add({"rete": {"url": site}})
    hub.schemas()
    assert "chiave" in hub.status()[0]["error"]


@pytest.mark.parametrize(("source", "secrets", "wanted"), [
    ("npx -y @modelcontextprotocol/server-filesystem \"C:\\Mie cose\"", "", {"x": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "C:\\Mie cose"], "env": {}}}),
    ("uvx note", "CHIAVE=a=b\n\nALTRA = c", {"x": {"command": "uvx", "args": ["note"], "env": {"CHIAVE": "a=b", "ALTRA": "c"}}}),
    ("https://esempio.it/mcp", "Authorization: Bearer 1", {"x": {"url": "https://esempio.it/mcp", "headers": {"Authorization": "Bearer 1"}}}),
    ("https://esempio.it/mcp", "solo-la-chiave", {"x": {"url": "https://esempio.it/mcp", "headers": {"Authorization": "Bearer solo-la-chiave"}}}),
    ('{"mcpServers": {"a": {"command": "b", "args": ["c"], "env": {"K": "v"}}}}', "", {"a": {"command": "b", "args": ["c"], "env": {"K": "v"}}}),
    ('{"command": "b"}', "", {"x": {"command": "b"}}),
])
def test_what_the_person_pastes_is_understood(source: str, secrets: str, wanted: dict[str, Any]) -> None:
    assert parse_source("x", source, secrets) == wanted


@pytest.mark.parametrize(("name", "source"), [("", "npx a"), ("x", ""), ("x", "{rotto"), ("x", "http://esempio.it/mcp"), ("x", '{"mcpServers": {"a": {"args": []}}}')])
def test_what_cannot_work_is_refused(name: str, source: str) -> None:
    with pytest.raises(ValueError):
        parse_source(name, source, "")


# --- The agent ---


def _agent(monkeypatch: pytest.MonkeyPatch, hub: McpHub, replies: list[dict[str, Any]]) -> tuple[AgentOrchestrator, list[list[dict[str, Any]]]]:
    sent: list[list[dict[str, Any]]] = []

    def fake(_self: Any, _spec: dict[str, Any], messages: list[dict[str, Any]], _tools: Any) -> dict[str, Any]:
        sent.append([dict(m) for m in messages])
        return replies[len(sent) - 1]

    monkeypatch.setattr(AgentOrchestrator, "_call_llm", fake)
    return AgentOrchestrator(approvals=ApprovalManager(), cloud_vault=CloudVault(), mcp=hub), sent


def _go(orch: AgentOrchestrator, ws: Path, ctx: int = 65_536) -> Any:  # noqa: F811
    return orch.start_turn(session_id="s", project_key="p", messages=[{"role": "user", "content": "usa le note"}], workspace=str(ws),
                           model_spec={"endpoint": "http://127.0.0.1:1", "ctx_size": ctx})


def test_the_agent_uses_a_reading_tool_without_asking(monkeypatch: pytest.MonkeyPatch, hub: McpHub, ws: Path) -> None:  # noqa: F811
    _add(hub)
    orch, sent = _agent(monkeypatch, hub, [_call("mcp__note__cerca", {"testo": "latte"}), _answer("Trovata.")])
    res = _go(orch, ws)
    assert res.status == "completed" and res.steps[0].tool == "mcp__note__cerca" and res.steps[0].status == "executed"
    assert "cerca: latte" in str(sent[-1][-1]["content"])


def test_a_writing_tool_asks_once_and_a_destructive_one_every_time(monkeypatch: pytest.MonkeyPatch, hub: McpHub, ws: Path) -> None:  # noqa: F811
    _add(hub)
    orch, _ = _agent(monkeypatch, hub, [
        _call("mcp__note__scrivi", {"testo": "a"}, "c1"), _call("mcp__note__scrivi", {"testo": "b"}, "c2"),
        _call("mcp__note__svuota", {}, "c3"), _call("mcp__note__cerca", {"testo": "z"}, "c4"), _call("mcp__note__svuota", {}, "c5"), _answer("Fatto."),
    ])
    res = _go(orch, ws)
    assert res.status == "approval_required" and "scrivi" in res.pending_approval.reason and "note" in res.pending_approval.reason
    res = orch.resume_turn(run_id=res.run_id, decision="approved")
    assert res.status == "approval_required" and res.pending_approval.tool == "mcp__note__svuota"
    assert [s.arguments for s in res.steps if s.tool == "mcp__note__scrivi"] == [{"testo": "a"}, {"testo": "b"}]
    res = orch.resume_turn(run_id=res.run_id, decision="denied")
    assert res.status == "approval_required" and res.pending_approval.tool == "mcp__note__svuota"
    assert orch.resume_turn(run_id=res.run_id, decision="approved").status == "completed"


def test_a_trusted_server_never_asks(monkeypatch: pytest.MonkeyPatch, hub: McpHub, ws: Path) -> None:  # noqa: F811
    _add(hub)
    hub.change("note", ask=False)
    orch, _ = _agent(monkeypatch, hub, [_call("mcp__note__scrivi", {"testo": "a"}), _answer("Fatto.")])
    assert _go(orch, ws).status == "completed"


def test_too_many_tools_are_searched_instead_of_filling_the_memory(monkeypatch: pytest.MonkeyPatch, hub: McpHub, ws: Path) -> None:  # noqa: F811
    _add(hub, env={"MANY": "120"})
    orch, sent = _agent(monkeypatch, hub, [
        _call("find_tool", {"query": "scrivere una nota"}, "c1"), _call("use_tool", {"name": "mcp__note__scrivi", "arguments": {"testo": "a"}}, "c2"), _answer("Fatto."),
    ])
    offered: list[int] = []
    scripted = AgentOrchestrator._call_llm
    monkeypatch.setattr(AgentOrchestrator, "_call_llm", lambda self, spec, msgs, tools: (offered.append(len(json.dumps(tools))), scripted(self, spec, msgs, tools))[1])
    res = _go(orch, ws, 32_768)
    assert res.status == "approval_required" and res.pending_approval.tool == "mcp__note__scrivi"
    assert "mcp__note__scrivi" in sent[1][-1]["content"] and "Il testo" in sent[1][-1]["content"]
    res = orch.resume_turn(run_id=res.run_id, decision="approved")
    assert res.status == "completed" and len(set(offered)) == 1, "gli strumenti offerti non cambiano a metà lavoro"
    assert offered[0] < 50_000


def test_pictures_from_a_tool_are_shown_to_a_model_that_sees(monkeypatch: pytest.MonkeyPatch, hub: McpHub, ws: Path) -> None:  # noqa: F811
    _add(hub)
    orch, sent = _agent(monkeypatch, hub, [_call("mcp__note__foto", {}), _answer("Un punto.")])
    orch.start_turn(session_id="s", project_key="p", messages=[{"role": "user", "content": "guarda"}], workspace=str(ws),
                    model_spec={"endpoint": "http://127.0.0.1:1", "ctx_size": 65_536}, vision_capable=True)
    assert sent[1][-1]["role"] == "user" and "image_url" in json.dumps(sent[1][-1]["content"])


def test_the_app_can_manage_the_servers(tmp_path: Path) -> None:
    head = {"Authorization": f"Bearer {TOKEN}"}
    with TestClient(create_app(db_path=tmp_path / "m.sqlite3", api_token=TOKEN)) as client:
        assert client.get("/v1/mcp/servers", headers=head).json() == {"servers": []}
        source = json.dumps({"command": sys.executable, "args": ["-I", SERVER]})
        added = client.post("/v1/mcp/servers", headers=head, json={"name": "note", "source": source, "secrets": ""})
        assert added.status_code == 200 and added.json()["servers"][0]["state"] == "ready", added.text
        assert client.post("/v1/mcp/servers", headers=head, json={"name": "x", "source": "{rotto", "secrets": ""}).status_code == 400
        changed = client.post("/v1/mcp/servers/note", headers=head, json={"enabled": False}).json()
        assert changed["servers"][0]["state"] == "off"
        assert client.delete("/v1/mcp/servers/note", headers=head).json() == {"servers": []}
        assert client.get("/v1/mcp/servers").status_code == 401
