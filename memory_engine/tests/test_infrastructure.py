"""Phase 2 verification tests: storage, token budget, KV-Cache assembler, task state, extractor, embeddings."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from memory_engine.embeddings import (
    HybridLocalEmbedder, blob_to_vec, cosine_sim, detect_temporal_intent, extract_identifiers, vec_to_blob,
)
from memory_engine.extractor import DualPathExtractor, parse_memory_commands, repair_and_parse_json
from memory_engine.storage import MemoryStorage, build_safe_fts_query
from memory_engine.task_state import TaskStateManager
from memory_engine.token_budget import PromptAssembler, TokenBudgetManager, TokenCounter
from memory_engine.types import MemoryContextBundle


def test_storage_wal_and_fts_escaping(tmp_path: Path) -> None:
    db_file = tmp_path / "test_mem.sqlite3"
    store = MemoryStorage(db_file)
    try:
        sess = store.ensure_session("s1", project_key="prism")
        assert sess["state_epoch"] == 1
        store.save_raw_turn("s1", 1, "user", "Check ERR_STRATA_0x4F2A in src/chat/mod.rs", 12)
        turns = store.get_raw_turns("s1")
        assert len(turns) == 1
        assert turns[0].turn_id == 1
        assert store.db_size_bytes() > 0

        # Ensure safe FTS query never crashes SQLite FTS5 parser
        safe_q = build_safe_fts_query('Check "ERR-404" in src/auth/jwt.rs:88 (v2.1.4)?')
        assert '"src/auth/jwt.rs:88"' in safe_q or '"ERR-404"' in safe_q
        rows = store.conn.execute("SELECT * FROM memory_fts WHERE memory_fts MATCH ?", (safe_q,)).fetchall()
        assert rows == []
    finally:
        store.close()


def test_token_budget_strict_cap() -> None:
    counter = TokenCounter()
    mgr = TokenBudgetManager(counter)
    lines = [f"- Fact #{i}: service_node_{i} connects to cluster_alpha_{i} using protocol_v{i}" for i in range(60)]
    for budget in (120, 256, 512):
        rendered, used, kept = mgr.pack_lines("[RETRIEVED_MEMORY]", lines, budget, footer="[/RETRIEVED_MEMORY]")
        assert used <= budget
        assert counter.count(rendered) <= budget
        assert len(kept) > 0


def test_kv_cache_assembler_cache_optimal_beats_classic_prefix() -> None:
    store = MemoryStorage(":memory:")
    counter = TokenCounter()
    assembler_opt = PromptAssembler(counter=counter, layout_mode="cache_optimal", high_water_turns=16, evict_chunk_turns=8)
    assembler_cls = PromptAssembler(counter=counter, layout_mode="classic_prefix", high_water_turns=16, evict_chunk_turns=8)
    static_sys = "You are Prism Local Engine. Follow instructions deterministically."
    core_text = "[CORE_MEMORY]\nProject: Prism Desktop\n[/CORE_MEMORY]"
    task_text = "[ACTIVE_TASK_STATE]\nCurrent Goal: Build memory subsystem\n[/ACTIVE_TASK_STATE]"

    opt_hits: list[float] = []
    cls_hits: list[float] = []
    for t in range(1, 15):
        store.save_raw_turn("s_kv", t, "user", f"Turno {t}: analizziamo il modulo numero {t} della pipeline locale.", 16)
        store.save_raw_turn("s_kv", t, "assistant", f"Confermato turno {t}: il modulo {t} rispetta il budget VRAM locale.", 16)
        history = store.get_raw_turns("s_kv")
        bundle = MemoryContextBundle(
            engine_id="system_c",
            session_id="s_kv",
            query=f"Domanda specifica del turno {t}",
            core_memory_text=core_text,
            task_state_text=task_text,
            retrieved_memory_text=f"[RETRIEVED]\n- Dynamic turn {t} recall node_x{t} -> node_y{t}\n[/RETRIEVED]",
            state_epoch=1,
        )
        p_opt = assembler_opt.assemble(
            session_id="s_kv",
            static_system_prompt=static_sys,
            bundle=bundle,
            history=history,
            current_user_query=f"Domanda del turno {t}",
        )
        p_cls = assembler_cls.assemble(
            session_id="s_kv_cls",
            static_system_prompt=static_sys,
            bundle=bundle,
            history=history,
            current_user_query=f"Domanda del turno {t}",
        )
        if t > 1:
            opt_hits.append(p_opt.kv_prefix_hit_ratio)
            cls_hits.append(p_cls.kv_prefix_hit_ratio)

    avg_opt = sum(opt_hits) / len(opt_hits)
    avg_cls = sum(cls_hits) / len(cls_hits)
    assert avg_opt > 0.72, f"Expected high cache_optimal prefix hit, got {avg_opt:.3f}"
    assert avg_opt > avg_cls + 0.20, f"cache_optimal ({avg_opt:.3f}) should beat classic_prefix ({avg_cls:.3f})"
    store.close()


def test_task_state_superseding_and_epoch_stability() -> None:
    store = MemoryStorage(":memory:")
    extractor = DualPathExtractor()
    tm = TaskStateManager(store)

    # Turn 1: Goal + constraint + initial DB decision
    ext1 = extractor.extract(
        "Obiettivo: Costruire il motore di memoria persistente di Prism. "
        "Vincolo: Zero dipendenze cloud obbligatorie. Per il database usiamo SQLite."
    )
    st1, changed1, epoch1 = tm.apply_extraction("s_task", 1, ext1, role="user")
    assert changed1 is True
    assert "motore di memoria" in st1.current_goal.lower()
    assert len([c for c in st1.active_constraints if c.status == "active"]) >= 1
    active_db = [d for d in st1.decisions if d.key == "tech:database" and d.status == "active"]
    assert len(active_db) == 1 and active_db[0].value == "SQLite"

    # Turn 2: Pure smalltalk digression -> MUST NOT bump state_epoch!
    ext2 = extractor.extract("A proposito, che bella giornata oggi per prendere un caffe.")
    assert ext2.is_digression is True
    _, changed2, epoch2 = tm.apply_extraction("s_task", 2, ext2, role="user")
    assert changed2 is False
    assert epoch2 == epoch1

    # Turn 3: State superseding SQLite -> PostgreSQL
    ext3 = extractor.extract("Passiamo da SQLite a PostgreSQL per supportare il carico concorrente.")
    st3, changed3, epoch3 = tm.apply_extraction("s_task", 3, ext3, role="user")
    assert changed3 is True
    assert epoch3 == epoch1 + 1
    active_db3 = [d for d in st3.decisions if d.key == "tech:database" and d.status == "active"]
    superseded_db3 = [d for d in st3.decisions if d.key == "tech:database" and d.status == "superseded"]
    assert len(active_db3) == 1 and active_db3[0].value == "PostgreSQL"
    assert len(superseded_db3) == 1 and superseded_db3[0].value == "SQLite"
    store.close()


def test_resilient_json_and_memory_command_parser_for_small_llms() -> None:
    # Intentionally mangled 7B-style JSON: single quotes, trailing comma, unclosed brace!
    mangled = """<!-- MEM_OP: { op: 'memory_replace', section: 'project_context', old_text: 'SQLite', new_text: 'PostgreSQL', -->"""
    cmds = parse_memory_commands(mangled)
    assert len(cmds) == 1
    assert cmds[0].op == "memory_replace"
    assert cmds[0].old_text == "SQLite"
    assert cmds[0].new_text == "PostgreSQL"
    assert cmds[0].repaired is True

    # XML fallback
    xml_out = '<memory_append section="user_profile">Utente preferisce risposte concise in italiano.</memory_append>'
    cmds2 = parse_memory_commands(xml_out)
    assert len(cmds2) == 1
    assert cmds2[0].op == "memory_append"
    assert cmds2[0].section == "user_profile"
    assert "italiano" in cmds2[0].new_text

    # Direct repair helper
    obj = repair_and_parse_json("```json\n{goal: 'Test', count: 3,}\n```")
    assert obj is not None and obj["goal"] == "Test"


def test_embedder_similarity_and_temporal_intent() -> None:
    emb = HybridLocalEmbedder()
    v_db1 = emb.embed("Configurazione database locale SQLite con WAL")
    v_db2 = emb.embed("Il DB locale usa SQLite in modalita WAL")
    v_weather = emb.embed("Ricetta della pasta alla carbonara tradizionale")
    assert abs(float((v_db1 @ v_db1) ** 0.5) - 1.0) < 1e-4
    assert cosine_sim(v_db1, v_db2) > cosine_sim(v_db1, v_weather) + 0.25

    roundtrip = blob_to_vec(vec_to_blob(v_db1))
    assert cosine_sim(v_db1, roundtrip) > 0.9999

    assert detect_temporal_intent("Quale database usiamo adesso?") == "current"
    assert detect_temporal_intent("Cosa usavamo prima di PostgreSQL?") == "historical"
    assert detect_temporal_intent("What did we replace originally?") == "historical"


def test_repair_json_handles_escaped_quotes_and_raw_newlines() -> None:
    # Reproduces the Rancher RKE2 write_file bug where \"\"\" and raw newlines broke Stage 4 regex
    broken = (
        '{"tool": "write_file", "arguments": {"path": "docs/rancher.md", '
        '"content": "# Guida Rancher RKE2\n'
        '```bash\necho \\"kikkoderiso.rancher.com\\"\n```\n'
        '\\"\\"\\"docstring\\"\\"\\""}}'
    )
    parsed = repair_and_parse_json(broken)
    assert isinstance(parsed, dict)
    assert parsed["tool"] == "write_file"
    args = parsed["arguments"]
    assert args["path"] == "docs/rancher.md"
    assert "kikkoderiso.rancher.com" in args["content"]
    assert '"""docstring"""' in args["content"]


def test_conversational_italian_and_devops_extraction() -> None:
    from memory_engine.extractor import DualPathExtractor

    ext = DualPathExtractor()
    upd = ext.extract(
        "scrivi un documento enterprise per installare una console rancher rke2 su 3 nodi ubuntu 26.04, "
        "il certificato sarà autogenerato da letsencrypt e la console si chiamerà kikkoderiso.rancher.com. "
        "Ricorda che il team usa sempre ingress separati.",
        role="user",
    )
    dec_values = [d.value.lower() for d in upd.decisions]
    ent_names = [e.name.lower() for e in upd.entities]
    all_terms = " ".join(dec_values + ent_names)
    assert "rancher" in all_terms or "rke2" in all_terms
    assert "ubuntu" in all_terms
    assert "letsencrypt" in all_terms or "let's encrypt" in all_terms
    assert any("kikkoderiso.rancher.com" in v for v in dec_values) or any("kikkoderiso.rancher.com" in e for e in ent_names)
    assert any("ingress" in c.text.lower() for c in upd.constraints) or any("ingress" in v for v in dec_values)


@pytest.mark.parametrize("blob", ["QUJD" * 30_000, "a1b2c3d4" * 15_000, "x" * 120_000, "a/b" * 40_000], ids=["base64", "hex", "word", "path"])
def test_a_pasted_blob_does_not_freeze_the_memory(blob: str) -> None:
    """An image pasted as text or a very long code has no spaces: reading it must not take minutes."""
    text = "La porta è 8443. Kong dipende da Redis. Ecco il logo: data:image/png;base64,"
    started = time.perf_counter()
    found, expected = DualPathExtractor().extract(text + blob), DualPathExtractor().extract(text)
    extract_identifiers(text + blob)
    assert time.perf_counter() - started < 2
    assert found.triples and [str(triple) for triple in found.triples] == [str(triple) for triple in expected.triples]
    assert [decision.value for decision in found.decisions] == [decision.value for decision in expected.decisions]
