"""Phase 3 tests covering System A (VCM), System B (Hybrid RRF + Ebbinghaus), System C (Active Graph),
hot-swap, async Write-Path, state superseding, multi-hop reasoning, and Graphify bidirectional sync.
"""

from __future__ import annotations

import pytest

from memory_engine.factory import create_memory_engine
from memory_engine.systems import ActiveGraphMemorySystem, HybridEpisodicSemanticSystem, VirtualContextMemorySystem
from memory_engine.types import EngineId


@pytest.mark.parametrize("engine_id", ["system_a", "system_b", "system_c", "hybrid_bc"])
def test_state_superseding_across_all_three_systems(engine_id: EngineId) -> None:
    eng = create_memory_engine(session_id=f"sup_{engine_id}", active_engine=engine_id)
    try:
        eng.ingest(1, "user", "Obiettivo: Progettare backend locale ad alta affidabilita. Per il database usiamo SQLite.")
        eng.ingest(2, "assistant", "Perfetto, impostiamo SQLite come database iniziale.")
        eng.ingest(10, "user", "Passiamo da SQLite a PostgreSQL per gestire la concorrenza.")
        eng.ingest(20, "user", "Cambio definitivo: sostituiamo PostgreSQL con DuckDB per le query analitiche.")
        eng.consolidate()

        # Current-state query MUST surface DuckDB and MUST NOT present SQLite or PostgreSQL as active truth!
        bundle = eng.retrieve("Quale database usiamo attualmente nel progetto?", token_budget=1200, current_turn_id=25)
        assert bundle.tokens_used <= 1200
        assert bundle.temporal_mode == "current"
        full_ctx = bundle.formatted_prompt_block
        assert "DuckDB" in full_ctx
        # In Task State Anchor, only DuckDB is active
        assert "tech:database: DuckDB" in bundle.task_state_text
        assert "tech:database: SQLite" not in bundle.task_state_text
        assert "tech:database: PostgreSQL" not in bundle.task_state_text

        # Historical query MUST be able to inspect superseded history!
        hist = eng.retrieve("Cosa usavamo prima di DuckDB come database precedente?", token_budget=1200, current_turn_id=26)
        assert hist.temporal_mode == "historical"
        assert "SQLite" in hist.formatted_prompt_block or "PostgreSQL" in hist.formatted_prompt_block
    finally:
        eng.shutdown()
        eng.storage.close()


def test_system_a_resilient_commands_and_pointer_dereference() -> None:
    eng = create_memory_engine(session_id="sys_a_cmd", active_engine="system_a")
    try:
        eng.ingest(1, "user", "Preferisco sempre risposte tecniche in italiano. Usiamo SQLite per i dati.")
        # Simulate a small quantized 7B model emitting broken JSON memory command
        eng.ingest(
            2,
            "assistant",
            "Aggiorno la memoria.\n<!-- MEM_OP: { op: 'memory_replace', section: 'project_context', old_text: 'SQLite', new_text: 'PostgreSQL', -->",
        )
        # Push enough turns to trigger anchored recall buffer compression
        for t in range(3, 24):
            eng.ingest(t, "user", f"Turno {t}: discussione tecnica su codice ERR_MEM_PAGE_{t} nel modulo core_{t}.py")
        eng.consolidate()

        sys_a = eng.systems["system_a"]
        assert isinstance(sys_a, VirtualContextMemorySystem)
        state = sys_a.inspect_state()
        assert state["recall_summaries_count"] >= 1
        raw_t7 = sys_a.fetch_raw_turn(7)
        assert len(raw_t7) == 1 and "ERR_MEM_PAGE_7" in raw_t7[0]["content"]

        bundle = eng.retrieve("Dove compare ERR_MEM_PAGE_7?", token_budget=1000, current_turn_id=25)
        assert bundle.tokens_used <= 1000
        assert "ERR_MEM_PAGE_7" in bundle.formatted_prompt_block
    finally:
        eng.shutdown()
        eng.storage.close()


def test_system_b_hybrid_bm25_exact_identifier_and_ebbinghaus_reinforcement() -> None:
    eng = create_memory_engine(session_id="sys_b_cog", active_engine="system_b")
    try:
        eng.ingest(1, "user", "Errore critico ERR_STRATA_0x4F2A rilevato nella funzione reconcile_kv_epoch_v3 dentro desktop/src-tauri/src/chat/runtime.rs.")
        for t in range(2, 32):
            eng.ingest(t, "user", f"Nota generica numero {t} su argomenti vari e formattazione UI.")
        eng.consolidate()

        # Retrieve exact identifier 30 turns later -> BM25F + exact ident boost MUST pull it to top!
        b1 = eng.retrieve("Come risolviamo ERR_STRATA_0x4F2A in reconcile_kv_epoch_v3?", token_budget=900, current_turn_id=33)
        assert b1.tokens_used <= 900
        assert "ERR_STRATA_0x4F2A" in b1.retrieved_memory_text
        assert "reconcile_kv_epoch_v3" in b1.retrieved_memory_text

        # Check ACT-R access reinforcement incremented access_count on retrieved item
        sys_b = eng.systems["system_b"]
        assert isinstance(sys_b, HybridEpisodicSemanticSystem)
        reinforced_ids = b1.debug_meta.get("reinforced_ids", [])
        assert len(reinforced_ids) >= 1
        row = eng.storage.conn.execute("SELECT access_count FROM memory_items WHERE id = ?", (reinforced_ids[0],)).fetchone()
        assert int(row["access_count"]) >= 1
    finally:
        eng.shutdown()
        eng.storage.close()


def test_system_c_multihop_entity_dedup_and_graphify_payload() -> None:
    eng = create_memory_engine(session_id="sys_c_graph", active_engine="system_c")
    try:
        # Entity alias stress test: SQLite referred to 5 different ways -> MUST deduplicate!
        eng.ingest(1, "user", "Per la persistenza locale usiamo SQLite.")
        eng.ingest(2, "user", "Il DB salva tutte le sessioni in modalita WAL.")
        eng.ingest(3, "user", "Il database locale supporta anche FTS5.")
        eng.ingest(4, "user", "SQLite DB e lo storage relazionale devono restare senza cloud.")

        # Multi-hop chain A -> B -> C spread across distant turns!
        eng.ingest(5, "user", "AuthGateway dipende da TokenVault per la verifica delle firme.")
        for t in range(6, 20):
            eng.ingest(t, "user", f"Digressione turno {t}: parliamo di colori del tema e font terminale.")
        eng.ingest(22, "user", "TokenVault utilizza KMSCluster per ruotare le chiavi cifrate.")
        for t in range(23, 40):
            eng.ingest(t, "user", f"Altra nota di interfaccia turno {t} sullo zoom e le scorciatoie.")
        eng.ingest(45, "user", "KMSCluster gira su HSM-Node-07 nel rack dedicato.")
        eng.consolidate()

        # Query mentions A ("AuthGateway") and asks where its key infrastructure runs (C = "HSM-Node-07") WITHOUT naming B ("TokenVault" or "KMSCluster")!
        bundle = eng.retrieve("Su quale nodo hardware gira l'infrastruttura di AuthGateway?", token_budget=1100, current_turn_id=50)
        assert bundle.tokens_used <= 1100
        assert "AuthGateway" in bundle.retrieved_memory_text
        assert "TokenVault" in bundle.retrieved_memory_text
        assert "KMSCluster" in bundle.retrieved_memory_text
        assert "HSM-Node-07" in bundle.retrieved_memory_text

        # Verify Graphify Explainable Memory payload
        ev = bundle.graph_activation
        assert ev is not None
        assert len(ev.anchor_node_ids) >= 1
        assert len(ev.traversed_edge_ids) >= 2
        sqlite_nodes = [n for n in ev.nodes if n.canonical_name == "sqlite"]
        assert len(sqlite_nodes) == 1
        assert len(sqlite_nodes[0].aliases) >= 2  # absorbed "il db", "database locale", etc.

        # Bidirectional Graphify control: deprecate & restore node
        sys_c = eng.systems["system_c"]
        assert isinstance(sys_c, ActiveGraphMemorySystem)
        nid = sqlite_nodes[0].id
        assert sys_c.deprecate_entity(nid) is True
        ev2 = sys_c.build_graph_activation_event(turn_id=51)
        assert nid in ev2.superseded_node_ids
        assert sys_c.restore_entity(nid) is True
    finally:
        eng.shutdown()
        eng.storage.close()


def test_hot_swap_and_async_background_write_path() -> None:
    eng = create_memory_engine(session_id="hotswap_test", active_engine="system_a")
    try:
        # Enqueue turns asynchronously on background Write-Path
        q_ms = eng.ingest_background(1, "user", "Obiettivo: Motore multi-memoria locale. AuthGateway dipende da TokenVault.")
        assert q_ms < 50.0  # Non-blocking enqueue
        eng.ingest_background(2, "user", "TokenVault utilizza KMSCluster.")
        eng.flush_writes()

        # Hot-swap from System A -> System C with automatic backfill!
        swap_info = eng.hot_swap("system_c", backfill=True)
        assert swap_info["active_engine"] == "system_c"
        assert swap_info["turns_backfilled"] == 2

        bundle = eng.retrieve("Da cosa dipende AuthGateway?", token_budget=900, current_turn_id=3)
        assert "TokenVault" in bundle.retrieved_memory_text
        assert "KMSCluster" in bundle.retrieved_memory_text

        # Hot-swap from System C -> System B with automatic backfill!
        swap_b = eng.hot_swap("system_b", backfill=True)
        assert swap_b["active_engine"] == "system_b"
        assert swap_b["turns_backfilled"] == 2
        bundle_b = eng.retrieve("TokenVault KMSCluster", token_budget=900, current_turn_id=4)
        assert "KMSCluster" in bundle_b.retrieved_memory_text

        # Hot-swap to Hybrid B+C -> retains multi-hop + Graphify activation
        swap_d = eng.hot_swap("hybrid_bc", backfill=True)
        assert swap_d["active_engine"] == "hybrid_bc"
        bundle_d = eng.retrieve("Da cosa dipende AuthGateway?", token_budget=900, current_turn_id=5)
        assert "KMSCluster" in bundle_d.retrieved_memory_text
        assert bundle_d.graph_activation is not None
        assert bundle_d.graph_activation.engine_id == "hybrid_bc"
    finally:
        eng.shutdown()
        eng.storage.close()
