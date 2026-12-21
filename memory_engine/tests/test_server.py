"""End-to-end tests for the FastAPI local loopback sidecar (`memory_engine/server.py`)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from memory_engine.server import create_app


def test_memory_sidecar_auth_ingest_retrieve_hotswap_and_graph_mutate(tmp_path: Path) -> None:
    db_file = tmp_path / "sidecar.sqlite3"
    token = "secret-boot-token-123"
    app = create_app(db_path=db_file, api_token=token)
    headers = {"Authorization": f"Bearer {token}"}

    with TestClient(app) as client:
        # 1. Health endpoint works without auth
        r_health = client.get("/health")
        assert r_health.status_code == 200
        assert r_health.json()["status"] == "ok"

        # 2. Protected routes reject missing/wrong bearer token
        assert client.get("/v1/memory/sessions").status_code == 401
        assert client.get("/v1/memory/sessions", headers={"Authorization": "Bearer wrong"}).status_code == 401

        # 3. Background Write-Path ingest
        r_ing1 = client.post(
            "/v1/memory/ingest",
            headers=headers,
            json={
                "session_id": "sess_ui",
                "turn_id": 1,
                "role": "user",
                "content": "Obiettivo: Costruire il bridge memoria. Per il database usiamo SQLite. AuthGateway dipende da TokenVault.",
                "background": True,
            },
        )
        assert r_ing1.status_code == 200
        assert r_ing1.json()["queued"] is True

        r_ing2 = client.post(
            "/v1/memory/ingest",
            headers=headers,
            json={
                "session_id": "sess_ui",
                "turn_id": 2,
                "role": "user",
                "content": "Passiamo da SQLite a PostgreSQL. TokenVault utilizza KMSCluster.",
                "background": False,
            },
        )
        assert r_ing2.status_code == 200

        # 4. Read-Path retrieve returns active graph + task anchor + superseded SQLite
        r_ret = client.post(
            "/v1/memory/retrieve",
            headers=headers,
            json={
                "session_id": "sess_ui",
                "query": "Quale database usiamo e da cosa dipende AuthGateway?",
                "token_budget": 1200,
                "current_turn_id": 3,
            },
        )
        assert r_ret.status_code == 200
        bundle = r_ret.json()
        assert "PostgreSQL" in bundle["formatted_prompt_block"]
        assert "KMSCluster" in bundle["retrieved_memory_text"]
        assert bundle["graph_activation"] is not None
        nodes = bundle["graph_activation"]["nodes"]
        pg_node = next(n for n in nodes if n["canonical_name"] == "postgresql")
        assert pg_node["status"] == "active"

        # 5. Hot-swap to System A and System B cleanly
        for target in ("system_a", "system_b", "system_c"):
            r_swap = client.post(
                "/v1/memory/hot_swap",
                headers=headers,
                json={"session_id": "sess_ui", "target_engine": target, "backfill": True},
            )
            assert r_swap.status_code == 200
            assert r_swap.json()["active_engine"] == target

        # 6. Bidirectional Graphify mutation (deprecate + restore)
        r_dep = client.post(
            "/v1/memory/graph/mutate",
            headers=headers,
            json={"session_id": "sess_ui", "entity_id": pg_node["id"], "action": "deprecate"},
        )
        assert r_dep.status_code == 200
        assert pg_node["id"] in r_dep.json()["graph"]["superseded_node_ids"]

        r_res = client.post(
            "/v1/memory/graph/mutate",
            headers=headers,
            json={"session_id": "sess_ui", "entity_id": pg_node["id"], "action": "restore"},
        )
        assert r_res.status_code == 200
        assert pg_node["id"] not in r_res.json()["graph"]["superseded_node_ids"]

        # 7. Cross-session overview exposes persisted turns, memories, task states and latest graph
        r_ov = client.get("/v1/memory/overview", headers=headers)
        assert r_ov.status_code == 200
        ov = r_ov.json()
        assert len(ov["recent_turns"]) >= 2
        assert any("PostgreSQL" in t["content"] for t in ov["recent_turns"])
        assert len(ov["task_states"]) >= 1
        assert ov["latest_graph"] is not None
        assert len(ov["latest_graph"]["nodes"]) >= 1

    app.state.pool.shutdown()
