"""End-to-end tests for AgentOrchestrator: Approval Gate pause/resume, fallback tool JSON,
Error->Fix Sistema D+ synergy, Cloud routing, and authenticated FastAPI core routes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from memory_engine.server import create_app
from prism_core.agent import AgentOrchestrator
from prism_core.cloud import CloudVault
from prism_core.tools import ApprovalManager


def test_agent_approval_pause_resume_and_deny(tmp_path: Path, monkeypatch: Any) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    target = ws / "important.txt"
    target.write_text("keep me", encoding="utf-8")

    calls = {"n": 0}

    def fake_call_llm(
        self: AgentOrchestrator,
        model_spec: dict[str, Any],
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
    ) -> dict[str, Any]:
        calls["n"] += 1
        if calls["n"] == 1:
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_del_1",
                        "function": {"name": "delete_file", "arguments": json.dumps({"path": "important.txt"})},
                    }
                ],
                "prompt_tokens": 120,
                "completion_tokens": 25,
                "cost_usd": 0.0,
            }
        return {
            "content": "Operazione gestita correttamente.",
            "tool_calls": [],
            "prompt_tokens": 140,
            "completion_tokens": 12,
            "cost_usd": 0.0,
        }

    monkeypatch.setattr(AgentOrchestrator, "_call_llm", fake_call_llm)
    orch = AgentOrchestrator(approvals=ApprovalManager(), cloud_vault=CloudVault(secrets_dir=tmp_path / "secrets"))

    # 1. Start turn -> MUST pause for approval on HIGH risk delete_file
    r1 = orch.start_turn(
        session_id="sess_ap",
        project_key="proj_ap",
        messages=[{"role": "user", "content": "Elimina important.txt"}],
        workspace=str(ws),
        model_spec={"mode": "local", "endpoint": "http://127.0.0.1:1", "model": "mock"},
        enable_tools=True,
    )
    assert r1.status == "approval_required"
    assert r1.pending_approval is not None
    assert r1.pending_approval.tool == "delete_file"
    assert r1.pending_approval.risk == "high"
    assert target.exists(), "File must NOT be deleted before human approval!"

    # 2. Deny -> file stays intact, turn completes
    r2 = orch.resume_turn(run_id=r1.run_id, decision="denied", comment="Non toccare quel file")
    assert r2.status == "completed"
    assert target.exists(), "Denied delete_file must preserve the file!"
    assert any(st.status == "denied" for st in r2.steps)

    # 3. Run again and APPROVE -> file is deleted safely
    calls["n"] = 0
    r3 = orch.start_turn(
        session_id="sess_ap2",
        project_key="proj_ap",
        messages=[{"role": "user", "content": "Elimina important.txt"}],
        workspace=str(ws),
        model_spec={"mode": "local", "endpoint": "http://127.0.0.1:1", "model": "mock"},
        enable_tools=True,
    )
    assert r3.status == "approval_required"
    r4 = orch.resume_turn(run_id=r3.run_id, decision="approved")
    assert r4.status == "completed"
    assert not target.exists(), "Approved delete_file must remove the file!"
    assert any(st.status == "executed" and st.tool == "delete_file" for st in r4.steps)


def test_agent_error_to_fix_sistema_d_plus_synergy(tmp_path: Path, monkeypatch: Any) -> None:
    """When run_tests fails, the agent fixes the file (via small-LLM fallback JSON),
    and run_tests passes -> Sistema D+ automatically ingests the verified fix!"""
    ws = tmp_path / "proj"
    ws.mkdir()
    (ws / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (ws / "test_calc.py").write_text(
        "from calc import add\ndef test_add():\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )

    ingested: list[tuple[str, str]] = []

    class DummyStorage:
        def max_turn_id(self, scope_id: str) -> int:
            return len(ingested)

    class DummyEngine:
        scope_id = "proj"
        storage = DummyStorage()

        def ingest(self, turn_id: int, role: str, content: str, **kwargs: Any) -> dict[str, Any]:
            ingested.append((role, content))
            return {"ok": True}

    class DummyPool:
        def get(self, session_id: str, project_key: str = "default") -> DummyEngine:
            return DummyEngine()

    step_calls = {"n": 0}

    def fake_call_llm(
        self: AgentOrchestrator,
        model_spec: dict[str, Any],
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
    ) -> dict[str, Any]:
        step_calls["n"] += 1
        if step_calls["n"] == 1:
            return {
                "content": "",
                "tool_calls": [
                    {"id": "c1", "function": {"name": "run_tests", "arguments": json.dumps({"runner": "pytest"})}}
                ],
                "prompt_tokens": 100,
                "completion_tokens": 20,
                "cost_usd": 0.0,
            }
        if step_calls["n"] == 2:
            # Small-LLM fallback nested JSON inside content (verifies balanced JSON extractor!)
            return {
                "content": '```json\n{"tool": "write_file", "arguments": {"path": "calc.py", "content": "def add(a, b):\\n    return a + b\\n", "protect_existing": false}}\n```',
                "tool_calls": [],
                "prompt_tokens": 150,
                "completion_tokens": 40,
                "cost_usd": 0.0,
            }
        if step_calls["n"] == 3:
            return {
                "content": "",
                "tool_calls": [
                    {"id": "c3", "function": {"name": "run_tests", "arguments": json.dumps({"runner": "pytest"})}}
                ],
                "prompt_tokens": 180,
                "completion_tokens": 20,
                "cost_usd": 0.0,
            }
        return {
            "content": "Bug in calc.py corretto e tutti i test passano.",
            "tool_calls": [],
            "prompt_tokens": 200,
            "completion_tokens": 15,
            "cost_usd": 0.0,
        }

    monkeypatch.setattr(AgentOrchestrator, "_call_llm", fake_call_llm)
    orch = AgentOrchestrator(
        approvals=ApprovalManager(),
        cloud_vault=CloudVault(secrets_dir=tmp_path / "secrets"),
        memory_pool=DummyPool(),
    )

    res = orch.start_turn(
        session_id="sess_fix",
        project_key="folder:proj",
        messages=[{"role": "user", "content": "Esegui i test e correggi calc.py"}],
        workspace=str(ws),
        model_spec={"mode": "local", "endpoint": "http://127.0.0.1:1", "model": "mock"},
        enable_tools=True,
        trust_session=True,
        max_steps=6,
    )
    assert res.status == "completed"
    assert len(res.steps) == 3
    assert [s.tool for s in res.steps] == ["run_tests", "write_file", "run_tests"]
    assert "return a + b" in (ws / "calc.py").read_text(encoding="utf-8")
    assert any("Fix verificato dai test" in txt and "calc.py" in txt for _, txt in ingested), (
        f"Expected Error->Fix ingest in Sistema D+, got: {ingested}"
    )


def test_core_routes_authenticated_endpoints(tmp_path: Path) -> None:
    token = "test-secret-token-prism"
    app = create_app(db_path=tmp_path / "mem.sqlite3", api_token=token)
    with TestClient(app) as client:
        r_unauth = client.get("/v1/hardware/live")
        assert r_unauth.status_code == 401

        headers = {"Authorization": f"Bearer {token}"}
        r_live = client.get("/v1/hardware/live", headers=headers)
        assert r_live.status_code == 200
        live = r_live.json()
        assert live["ram_total_gb"] > 0

        r_fit = client.post(
            "/v1/models/fit",
            headers=headers,
            json={"name": "Qwen3-14B-Q4_K_M.gguf", "ctx_size": 16384},
        )
        assert r_fit.status_code == 200
        fit = r_fit.json()
        assert fit["quant"] == "Q4_K_M"
        assert fit["estimated_tps"] > 0

        r_ecc = client.get("/v1/skills/ecc?lang=it", headers=headers)
        assert r_ecc.status_code == 200
        assert len(r_ecc.json()["items"]) == 20

        r_cloud = client.get("/v1/cloud/status", headers=headers)
        assert r_cloud.status_code == 200
        assert len(r_cloud.json()["providers"]) == 4

        r_q4 = client.get("/v1/models/qwen4_fast", headers=headers)
        assert r_q4.status_code == 200
        assert "available" in r_q4.json()

        r_rec = client.post("/v1/hardware/recommend", headers=headers, json={"ctx_size": 32768, "force_scan": False})
        assert r_rec.status_code == 200
        rec = r_rec.json()
        assert rec["best_overall_engine"]
        assert len(rec["recommendations"]) >= 1
        top = rec["recommendations"][0]
        assert top["best_quant"]
        assert top["best_engine"]
        assert top["tokens_per_sec"] > 0

        r_save_b = client.post(
            "/v1/benchmarks/record",
            headers=headers,
            json={
                "model_id": "Holo-3.1-9B.Q4_K_M",
                "model_name": "Holo-3.1-9B.Q4_K_M",
                "measured_tps": 88.4,
                "ttft_ms": 142.0,
                "output_tokens": 64,
                "ctx_size": 16384,
                "engine": "llama.cpp",
                "source": "benchmark",
            },
        )
        assert r_save_b.status_code == 200
        assert r_save_b.json()["measured_tps"] == 88.4

        r_list_b = client.get("/v1/benchmarks/measured", headers=headers)
        assert r_list_b.status_code == 200
        assert any(b["model_name"] == "Holo-3.1-9B.Q4_K_M" and b["measured_tps"] == 88.4 for b in r_list_b.json()["benchmarks"])
