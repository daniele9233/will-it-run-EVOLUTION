"""Dedicated unit & integration tests for Sistema D+ pillars:
  1. Cross-Session Project Memory Scope + cold SQLite reopen + airtight project isolation
  2. Local Neural Multilingual Embeddings (E5 ONNX) + Cross-Encoder Reranker (Jina ONNX)
  3. Async Idle LLM Reflection (including reasoning-model <think> stripping & implicit superseding)
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from memory_engine.factory import create_memory_engine
from memory_engine.neural import get_default_embedder, get_default_reranker
from memory_engine.reflection import IdleReflectionWorker


def test_cross_session_project_memory_cold_reopen_and_isolation(tmp_path: Path) -> None:
    db_path = tmp_path / "cross_session.sqlite3"
    project_a = r"folder:D:\Projects\Quartiere_Nord"
    project_b = r"folder:D:\Projects\Altro_Progetto"

    # Session 1 in Project A
    eng1 = create_memory_engine(
        session_id="chat_1",
        project_key=project_a,
        db_path=db_path,
        active_engine="hybrid_bc",
        prefer_neural=False,
        use_reranker=False,
    )
    eng1.ingest(1, "user", "Obiettivo: Modellare Piazza Nord in Blender. Vincolo: Altezza massima 18.5 metri.")
    eng1.ingest(2, "user", "Per la pavimentazione usiamo Porfido_Grigio. Torre_Civica dipende da Campanile_Bronzo.")
    eng1.ingest(3, "user", "Passiamo da Porfido_Grigio a Basalto_Scuro.")
    eng1.consolidate()
    eng1.shutdown()
    eng1.storage.close()

    # Cold reopen: brand-new Chat 2 in SAME Project A
    eng2 = create_memory_engine(
        session_id="chat_2",
        project_key=project_a,
        db_path=db_path,
        active_engine="hybrid_bc",
        prefer_neural=False,
        use_reranker=False,
    )
    b2 = eng2.retrieve("Quali vincoli e quale pavimentazione usiamo? Da cosa dipende Torre_Civica?", token_budget=1200)
    assert "18.5" in b2.formatted_prompt_block
    assert "Basalto_Scuro" in b2.formatted_prompt_block
    assert "Campanile_Bronzo" in b2.formatted_prompt_block
    # Rolling history for Chat 2 must be empty (clean chat window!) even though project memory is populated
    assembled, _ = eng2.assemble_prompt(static_system_prompt="System", query="Stato?", bundle=b2)
    assert len(assembled.messages) == 2  # only [system, current_user]

    # Chat 2 supersedes Chat 1's material using local turn_id=1 (must auto-remap to global turn > 3!)
    eng2.ingest(1, "user", "Aggiornamento in chat 2: abbandoniamo Basalto_Scuro e usiamo Granito_Grigio.")
    eng2.consolidate()
    assert eng2.storage.count_origin_sessions(eng2.scope_id) == 2

    b2_after = eng2.retrieve("Che pavimentazione usiamo adesso?", token_budget=1024)
    assert "Granito_Grigio" in b2_after.task_state_text
    assert "Basalto_Scuro" not in b2_after.task_state_text
    eng2.shutdown()
    eng2.storage.close()

    # Isolation check: Project B must see ZERO memories from Project A!
    eng_b = create_memory_engine(
        session_id="chat_b1",
        project_key=project_b,
        db_path=db_path,
        active_engine="hybrid_bc",
        prefer_neural=False,
        use_reranker=False,
    )
    bb = eng_b.retrieve("Quale pavimentazione usiamo e da cosa dipende Torre_Civica?", token_budget=1024)
    assert "Granito_Grigio" not in bb.formatted_prompt_block
    assert "Torre_Civica" not in bb.formatted_prompt_block
    assert "18.5" not in bb.formatted_prompt_block
    eng_b.shutdown()
    eng_b.storage.close()


def test_neural_onnx_embedder_and_reranker_zero_overlap_paraphrase() -> None:
    emb = get_default_embedder(prefer_neural=True)
    rr = get_default_reranker(enabled=True)
    if not getattr(emb, "is_neural", False) or rr is None:
        return  # Skip cleanly on machines without local ONNX weights

    eng = create_memory_engine(
        session_id="neural_para_unit",
        active_engine="hybrid_bc",
        embedder=emb,
        reranker=rr,
    )
    try:
        eng.ingest(1, "user", "Posizioniamo Fontana_Tritone al centro della piazza con materiale Marmo_Carrara_01 bianco lucido.")
        eng.ingest(2, "user", "Il paziente Rossi assume Warfarin 5mg/die; vietata aspirina per rischio emorragico.")
        for t in range(3, 18):
            eng.ingest(t, "user", f"Nota di routine numero {t} sul calendario settimanale e orari ufficio.")
        eng.consolidate()

        b1 = eng.retrieve("Dove si trova lo specchio d'acqua chiaro nel cuore della piazza?", token_budget=600, current_turn_id=20)
        assert "Fontana_Tritone" in b1.retrieved_memory_text
        assert b1.debug_meta.get("reranker_used") is True

        b2 = eng.retrieve("Quale farmaco fluidificante del sangue prende il paziente e cosa evitare per sanguinamenti?", token_budget=600, current_turn_id=21)
        assert "Warfarin" in b2.retrieved_memory_text
    finally:
        eng.shutdown()
        eng.storage.close()


def test_idle_reflection_strips_think_tags_and_applies_implicit_superseding() -> None:
    def fake_reasoning_llm(_sys: str, _user: str) -> str:
        # Simulate a quantized reasoning LLM emitting <think> block + trailing-comma JSON
        return (
            "<think>The user says DuckDB locked under load so they went back to PostgreSQL, "
            "and BillingService talks to PushDaemon, and never touch archive_2024.</think>\n"
            "```json\n"
            "{\n"
            '  "goal": null,\n'
            '  "decisions": [{"slot": "tech:database", "value": "PostgreSQL", "replaces": "DuckDB",}],\n'
            '  "constraints": [{"text": "Mai modificare o eliminare la cartella archive_2024", "action": "add"}],\n'
            '  "triples": [{"source": "BillingService", "relation": "CONNECTS_TO", "target": "PushDaemon", "is_functional": false}],\n'
            "}\n"
            "```"
        )

    worker = IdleReflectionWorker(idle_delay_s=0.0, llm_caller=fake_reasoning_llm)
    worker.configure_llm("http://127.0.0.1:9999", "mock-reasoning-9b")

    eng = create_memory_engine(
        session_id="refl_unit",
        active_engine="hybrid_bc",
        prefer_neural=False,
        use_reranker=False,
        reflection_worker=worker,
    )
    try:
        eng.ingest(1, "user", "Per il database usiamo DuckDB.", enqueue_reflection=False)
        res = worker.reflect_turn_sync(
            eng,
            2,
            "user",
            "Ieri sotto carico DuckDB si e inchiodato sui lock, quindi siamo tornati a PostgreSQL; inoltre BillingService parla con PushDaemon e non toccare archive_2024.",
        )
        assert res["ran"] is True
        assert res["facts_added"] >= 2
        assert res["triples_added"] >= 1

        b = eng.retrieve("Quale database usiamo, con chi parla BillingService e cosa non toccare?", token_budget=1024, current_turn_id=3)
        assert "tech:database: PostgreSQL" in b.task_state_text
        assert "tech:database: DuckDB" not in b.task_state_text
        assert "archive_2024" in b.task_state_text
        assert "PushDaemon" in b.retrieved_memory_text
    finally:
        worker.shutdown()
        eng.shutdown()
        eng.storage.close()


def test_surgical_stale_sentence_stripping_preserves_active_facts() -> None:
    """Turn 2 contains BOTH a superseded pavement choice AND an unrelated active fountain placement."""
    eng = create_memory_engine(
        session_id="surgical_strip_unit",
        active_engine="hybrid_bc",
        prefer_neural=False,
        use_reranker=False,
    )
    try:
        eng.ingest(1, "user", "Obiettivo: Piazza Rinascimentale in Blender.")
        eng.ingest(
            2,
            "user",
            "Decisione: per la pavimentazione usiamo Porfido_Grigio. "
            "Posizioniamo Fontana_Tritone a (0.0, -3.5, 0.0) con materiale Marmo_Carrara_01.",
        )
        eng.ingest(3, "user", "Revisione: passiamo da Porfido_Grigio a Basalto_Scuro per la pavimentazione.")
        eng.consolidate()

        b = eng.retrieve("Dove si trova Fontana_Tritone e con quale materiale?", token_budget=1024, current_turn_id=4)
        assert "Fontana_Tritone" in b.retrieved_memory_text
        assert "Marmo_Carrara_01" in b.retrieved_memory_text
        # Zero leakage of the superseded Porfido_Grigio sentence!
        for ln in b.retrieved_memory_text.splitlines():
            if "supersedes" not in ln.lower() and "passiamo da" not in ln.lower() and "replaced_by" not in ln.lower():
                assert "Porfido_Grigio" not in ln
    finally:
        eng.shutdown()
        eng.storage.close()


def test_actr_anti_snowball_and_window_echo_dedup() -> None:
    """Sequential queries must never snowball distractors in ACT-R, and Block 3 must not echo Block 2."""
    eng = create_memory_engine(
        session_id="anti_snowball_unit",
        active_engine="hybrid_bc",
        prefer_neural=False,
        use_reranker=False,
    )
    try:
        eng.ingest(1, "user", "Obiettivo: Kernel storage locale. Vincolo: Zero panics.")
        eng.ingest(2, "user", "Systems Bug Report: allocator leaks slab pages after batch eviction (ticket SYS-8821).")
        for t in range(3, 30):
            eng.ingest(t, "user", f"Nota generica di routine numero {t}: calendario settimanale team #{t % 5}.")
        eng.consolidate()

        # Run 4 unrelated queries first — distractors must NOT snowball and bury T2!
        for qi, q in enumerate(
            [
                "Quali sono gli orari delle riunioni?",
                "Dove si trova il documento di bilancio?",
                "Quale tema cromatico preferiamo?",
                "Come funziona il parser audio?",
            ],
            start=31,
        ):
            eng.retrieve(q, token_budget=600, current_turn_id=qi)

        b_sys = eng.retrieve("C'e un bug di slab pages o ticket SYS-8821?", token_budget=700, current_turn_id=36)
        assert "SYS-8821" in b_sys.retrieved_memory_text

        # Verify Window-Echo Deduplication removes verbatim echoes of turns already in Block 2 rolling history!
        eng2 = create_memory_engine(session_id="echo_dedup_unit", active_engine="hybrid_bc", prefer_neural=False, use_reranker=False)
        try:
            eng2.ingest(1, "user", "Testo unico turno uno con segnale XRAY_ALPHA_99.")
            eng2.ingest(1, "assistant", "Risposta turno uno su XRAY_ALPHA_99.")
            assembled, _ = eng2.assemble_prompt(
                static_system_prompt="System statico.",
                query="Ripeti XRAY_ALPHA_99",
                token_budget=800,
            )
            last_user = assembled.messages[-1]["content"]
            assert "[EPI T1" not in last_user
        finally:
            eng2.shutdown()
            eng2.storage.close()
    finally:
        eng.shutdown()
        eng.storage.close()


_CONSTRAINT = "Vincolo: Altezza massima 18.5 metri."
_ACTIVE_CONSTRAINTS = "SELECT content FROM memory_items WHERE status = 'active' AND fact_key LIKE 'constraint:%' ORDER BY content"


def _engine(db_path: Path):
    return create_memory_engine(
        session_id="chat", project_key="p", db_path=db_path, active_engine="hybrid_bc", prefer_neural=False, use_reranker=False
    )


def test_a_repeated_constraint_is_recognised_after_a_restart(tmp_path: Path) -> None:
    script = (
        "import sys; from pathlib import Path; from memory_engine.tests.test_d_plus_features import _CONSTRAINT, _engine\n"
        "eng = _engine(Path(sys.argv[1])); eng.ingest(int(sys.argv[2]), 'user', _CONSTRAINT); eng.shutdown(); eng.storage.close()"
    )
    db_path = tmp_path / "memory.sqlite3"
    for turn, seed in ((1, "1"), (2, "2")):  # Python gives every run its own seed; fixed here so that they surely differ
        subprocess.run(
            [sys.executable, "-X", "utf8", "-c", script, str(db_path), str(turn)],
            check=True, cwd=Path(__file__).parents[2], env={**os.environ, "PYTHONHASHSEED": seed},
        )
    eng = _engine(db_path)
    assert len(eng.storage.conn.execute(_ACTIVE_CONSTRAINTS).fetchall()) == 1


def test_constraints_saved_by_older_versions_are_recognised(tmp_path: Path) -> None:
    eng = _engine(tmp_path / "memory.sqlite3")
    eng.ingest(1, "user", _CONSTRAINT)
    eng.storage.conn.execute("UPDATE memory_items SET fact_key = 'constraint:12345' WHERE fact_key LIKE 'constraint:%'")
    eng.ingest(2, "user", _CONSTRAINT)
    eng.ingest(3, "user", "Vincolo: Budget massimo 900 euro.")
    active = [row[0] for row in eng.storage.conn.execute(_ACTIVE_CONSTRAINTS)]
    assert len(active) == 2 and "18.5" in active[0] and "900" in active[1]
