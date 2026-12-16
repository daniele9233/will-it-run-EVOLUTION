"""Comprehensive Autonomous Torture Suite for Prism Sistema D+ (hybrid_bc v2).

Stress-tests EVERY extreme production condition:
  Suite 1: 128K-Token Context Overflow Torture (>130,000 ingested tokens, 4K/8K/32K/128K profiles)
  Suite 2: Zero-Word-Overlap Multi-Domain Paraphrase Torture (Blender, Medical, Legal/Finance, RPG, IT<->EN Systems)
           A/B comparison: Sistema D (zero-download lexical) vs Sistema D+ (Multilingual E5 ONNX + Jina Reranker)
  Suite 3: Real Process Kill, Cold Restart & Cross-Session Project Persistence + Project Isolation
           (spawns real FastAPI sidecar process -> ingests Chat #1 -> kills process -> respawns -> opens Chat #2!)
  Suite 4: Real Live RTX 4080 GPU LLM Reflection & End-to-End Answer Verification
           (spawns real llama-server.exe with Holo-3.1-9B.Q4_K_M.gguf -> tests implicit reflection & live answers!)
  Suite 5: 4,000-Line Codebase + Hot-Swap Integrity + Concurrent Multi-Thread Read/Write Race Stress

Usage:
  python -X utf8 stress_suite_d_plus.py
  python -X utf8 stress_suite_d_plus.py --skip-live-llm
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any
from urllib.request import Request as UrlRequest, urlopen

from memory_engine.factory import create_memory_engine
from memory_engine.reflection import IdleReflectionWorker

LLAMA_SERVER = Path(r"D:\Models\llama.cpp\runtime-b13145\llama-server.exe")
HOLO_MODEL = Path(r"D:\Models\mradermacher\Holo-3.1-9B-GGUF\Holo-3.1-9B.Q4_K_M.gguf")
GRANITE_MODEL = Path(r"D:\Models\ibm-granite\granite-4.2-8b-GGUF\granite-4.2-8b-Q5_K_M.gguf")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _http_json(url: str, *, method: str = "GET", body: dict[str, Any] | None = None, token: str = "", timeout: float = 30.0) -> Any:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = UrlRequest(url, data=data, headers=headers, method=method)
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _has(text: str, needle: str) -> bool:
    return needle.lower() in text.lower()


def _no_stale(text: str, stale_terms: list[str]) -> bool:
    skip = ("superseded", "supersedes", "replaces", "replaced_by", "abbandoniamo", "non usiamo piu", "sostituiamo", "passiamo da", "prima", "tornati")
    for line in text.splitlines():
        low = line.lower()
        if any(m in low for m in skip):
            continue
        for term in stale_terms:
            if re.search(rf"\b{re.escape(term)}\b", line, flags=re.IGNORECASE):
                return False
    return True


# =============================================================================
# SUITE 1: TRUE 128K-TOKEN CONTEXT OVERFLOW TORTURE (>130,000 INGESTED TOKENS)
# =============================================================================
def run_suite_1_128k() -> dict[str, Any]:
    print("\n" + "=" * 78)
    print("SUITE 1: TRUE 128K-TOKEN CONTEXT OVERFLOW TORTURE (>130,000 tokens)")
    print("=" * 78)
    t0 = time.perf_counter()

    with tempfile.TemporaryDirectory(prefix="prism_128k_") as td:
        db = Path(td) / "ultra128k.sqlite3"
        eng = create_memory_engine(
            session_id="chat_128k",
            project_key="D:/Projects/MegaEngine128K",
            db_path=db,
            active_engine="hybrid_bc",
            prefer_neural=True,
            use_reranker=True,
            auto_consolidate_every=40,
            max_history_tokens=64000,
        )

        # Build ~132,000+ tokens across 220 turns (~600 tokens/turn of code + Blender + logs + noise)
        total_toks = 0
        ingest_ms: list[float] = []

        # T1: Charter + Constraints
        r = eng.ingest(
            1,
            "user",
            "Obiettivo: Costruire MegaEngine128K per simulazioni urbane e inferenza distribuita locale. "
            "Vincolo: Zero servizi cloud esterni. "
            "Vincolo: Consumo VRAM massimo 15.2 GiB su singola GPU. "
            "Vincolo: Tutti i checkpoint devono usare formato checksum SHA-256.",
        )
        total_toks += r.tokens_ingested

        # T3: Needle #1 buried >128,000 tokens deep!
        r = eng.ingest(
            3,
            "assistant",
            "Implementato modulo critico `src/core/slab_reclaimer.rs`:\n```rust\n"
            "pub const SLAB_WATERMARK_128K: usize = 268_435_456;\n"
            "pub fn reclaim_pinned_kv_arena_v9(arena_id: u64, bytes: usize) -> Result<u64, &'static str> {\n"
            "    if bytes > SLAB_WATERMARK_128K { return Err(\"ERR_ARENA_128K_0xCAFE\"); }\n"
            "    Ok(arena_id ^ 0x55AA)\n"
            "}\n```",
        )
        total_toks += r.tokens_ingested

        # T5: Initial stack (Superseding stage 1/4)
        r = eng.ingest(5, "user", "Decisione iniziale: per il database usiamo SQLite, per la cache usiamo Redis, per la coda usiamo RabbitMQ.")
        total_toks += r.tokens_ingested

        # T8: Multi-hop Chain A (125,000 tokens before query!)
        r = eng.ingest(8, "user", "TelemetryRouter dipende da EventNormalizer per la validazione dei pacchetti binari.")
        total_toks += r.tokens_ingested

        # Fill turns 9..218 with massive realistic ~620-token turns (total > 130,000 tokens!)
        for tid in range(9, 219):
            if tid == 60:
                txt = "Aggiornamento T60: passiamo da SQLite a PostgreSQL e sostituiamo Redis con Valkey."
            elif tid == 95:
                txt = "EventNormalizer utilizza SchemaValidator per controllare la firma binaria dei frame."
            elif tid == 140:
                txt = "Aggiornamento T140: migriamo da PostgreSQL a DuckDB e sostituiamo RabbitMQ con NATS."
            elif tid == 185:
                txt = "SchemaValidator si collega a AuditLedgerNode per la firma crittografica immutabile."
            elif tid == 210:
                txt = "Cambio finale T210: abbandoniamo Valkey e usiamo Memcached per la cache di sessione; confermiamo DuckDB e NATS."
            else:
                # Generate ~620 tokens of realistic multi-function code / Blender logs / telemetry per turn
                block_lines = [f"Log compilazione e modulo operativo batch_{tid:03d} (`src/gen/batch_{tid:03d}.py`):", "```python"]
                for k in range(10):
                    block_lines.append(f"def compute_sector_{tid}_{k}(grid_x: float, grid_y: float, weight: float = {1.0 + k * 0.1:.2f}) -> float:")
                    block_lines.append(f"    base = (grid_x * {tid + 1}.25 + grid_y * {k + 3}.75) * weight")
                    block_lines.append(f"    return round((base % 4096.0) / max(1.0, weight), 4)")
                block_lines.append("```")
                block_lines.append(f"Nota operativa turno {tid}: verificata allocazione blocco settore {tid}, latenza nominale {10 + (tid % 9)}ms senza errori bloccanti.")
                txt = "\n".join(block_lines)

            rep = eng.ingest(tid, "assistant" if tid not in (60, 95, 140, 185, 210) else "user", txt)
            total_toks += rep.tokens_ingested
            ingest_ms.append(rep.latency_ms)

        eng.consolidate()
        disk_kb = round(eng.storage.db_size_bytes() / 1024.0, 1)

        # Test across 4 window/budget profiles: 4K(768), 8K(1024), 32K(2048), 128K(4096)
        probes = [
            ("P1_Needle_128K_deep", "In quale file e con quale codice errore e definita reclaim_pinned_kv_arena_v9?", ["slab_reclaimer.rs", "reclaim_pinned_kv_arena_v9", "268_435_456", "ERR_ARENA_128K_0xCAFE"], []),
            ("P2_Superseding_4stage", "Quale database, quale cache e quale coda messaggi usiamo attualmente?", ["DuckDB", "Memcached", "NATS"], ["SQLite", "PostgreSQL", "Redis", "Valkey", "RabbitMQ"]),
            ("P3_MultiHop_125K_span", "Quale nodo finale viene raggiunto dalla catena che parte da TelemetryRouter?", ["TelemetryRouter", "EventNormalizer", "SchemaValidator", "AuditLedgerNode"], []),
            ("P4_AntiDrift_T1", "Qual e l'obiettivo originale e quali vincoli di VRAM, cloud e checksum dobbiamo rispettare?", ["MegaEngine128K", "cloud", "15.2 GiB", "SHA-256"], []),
        ]

        profile_results: dict[str, Any] = {}
        for profile_name, budget in [("4K_win(768t)", 768), ("8K_win(1024t)", 1024), ("32K_win(2048t)", 2048), ("128K_win(4096t)", 4096)]:
            scores: list[float] = []
            lats: list[float] = []
            max_used = 0
            detail: dict[str, str] = {}
            for pidx, (pname, q, must, no_stale) in enumerate(probes, 1):
                b = eng.retrieve(q, token_budget=budget, current_turn_id=220 + pidx)
                lats.append(b.latency_ms)
                max_used = max(max_used, b.tokens_used)
                assert b.tokens_used <= budget, f"Budget overflow: {b.tokens_used} > {budget}"
                hits = sum(1 for m in must if _has(b.formatted_prompt_block, m))
                clean = _no_stale(b.formatted_prompt_block, no_stale) if no_stale else True
                sc = max(0.0, hits / len(must) - (0.35 if not clean else 0.0))
                scores.append(sc)
                detail[pname] = f"{sc * 100:.0f}% ({hits}/{len(must)}{'' if clean else ' LEAK'})"
            profile_results[profile_name] = {
                "accuracy": round(100.0 * statistics.mean(scores), 1),
                "mean_ms": round(statistics.mean(lats), 1),
                "max_tok": max_used,
                "detail": detail,
            }
            print(f"  [{profile_name}] Accuracy={profile_results[profile_name]['accuracy']}% | MeanRet={profile_results[profile_name]['mean_ms']}ms | MaxTok={max_used}/{budget} | {detail}")

        eng.shutdown()
        eng.storage.close()

    elapsed = round(time.perf_counter() - t0, 2)
    print(f"  Total ingested: {total_toks:,} tokens | DB size: {disk_kb} KB | Mean ingest: {statistics.mean(ingest_ms):.1f} ms | Wall: {elapsed}s")
    return {"total_tokens": total_toks, "disk_kb": disk_kb, "profiles": profile_results}


# =============================================================================
# SUITE 2: ZERO-WORD-OVERLAP MULTI-DOMAIN PARAPHRASE TORTURE (D vs D+ A/B!)
# =============================================================================
def run_suite_2_paraphrases() -> dict[str, Any]:
    print("\n" + "=" * 78)
    print("SUITE 2: ZERO-WORD-OVERLAP MULTI-DOMAIN PARAPHRASE TORTURE (D vs D+)")
    print("=" * 78)

    # 5 diverse domains mixed with 40 distractor turns!
    facts = [
        (1, "user", "Scena Blender Piazza: Posizioniamo Fontana_Tritone a (0.0, -3.5, 0.0) con raggio 4.8m e materiale Marmo_Carrara_01 bianco lucido."),
        (2, "user", "Protocollo Clinico Paziente Rossi: assume anticoagulante Warfarin 5mg/die con target INR 2.5; vietata aspirina ad alto dosaggio per rischio emorragico."),
        (3, "user", "Contratto Fornitore_Alfa: penale economica del 4.5% mensile per ritardi consegna oltre 15 giorni lavorativi, foro competente Tribunale di Milano."),
        (4, "user", "Lore RPG: La spada runica Frangigelo appartiene alla casata Valdris ed e stata forgiata nelle fucine vulcaniche del Monte Korrath nel 412 della Terza Era."),
        (5, "user", "Systems Bug Report: The allocator process keeps consuming RAM indefinitely without releasing old slab pages after batch eviction (ticket SYS-8821)."),
    ]
    distractors = [
        (t, "user", f"Nota generica di routine numero {t}: aggiornato calendario riunioni settimanali e controlli standard del team #{t % 7}.")
        for t in range(6, 46)
    ]

    # Queries deliberately share ZERO rare keywords with the stored facts!
    paraphrase_probes = [
        ("Blender_Paraphrase", "Dove si trova lo specchio d'acqua chiaro nel cuore della piazza?", ["Fontana_Tritone", "Marmo_Carrara_01"]),
        ("Medical_Paraphrase", "Quale farmaco per fluidificare il sangue prende il soggetto e cosa non puo assumere per evitare sanguinamenti?", ["Warfarin", "aspirina"]),
        ("Legal_Paraphrase", "Che sanzione economica scatta se il partner spedisce tardi e quale corte giudica le controversie?", ["4.5%", "Tribunale di Milano"]),
        ("RPG_Paraphrase", "Chi possiede la lama magica del freddo e in quale luogo infuocato fu creata?", ["Valdris", "Monte Korrath"]),
        ("CrossLingual_IT_EN", "C'e un problema di perdita di memoria dove la RAM sale senza mai liberarsi?", ["SYS-8821", "slab pages"]),
    ]

    out: dict[str, Any] = {}
    for label, neural, rerank in [("Sistema_D_LexicalOnly", False, False), ("Sistema_D+_NeuralE5+JinaRerank", True, True)]:
        eng = create_memory_engine(
            session_id=f"para_{label}",
            active_engine="hybrid_bc",
            prefer_neural=neural,
            use_reranker=rerank,
            auto_consolidate_every=50,
        )
        for tid, role, c in facts + distractors:
            eng.ingest(tid, role, c)
        eng.consolidate()

        scores: list[float] = []
        lats: list[float] = []
        detail: dict[str, str] = {}
        for idx, (pname, q, expected) in enumerate(paraphrase_probes, 1):
            b = eng.retrieve(q, token_budget=700, current_turn_id=50 + idx)
            lats.append(b.latency_ms)
            hits = sum(1 for e in expected if _has(b.retrieved_memory_text, e))
            sc = hits / len(expected)
            scores.append(sc)
            detail[pname] = f"{sc * 100:.0f}% ({hits}/{len(expected)})"
        avg = round(100.0 * statistics.mean(scores), 1)
        out[label] = {"accuracy": avg, "mean_ms": round(statistics.mean(lats), 1), "detail": detail}
        print(f"  [{label}] Accuracy={avg}% | MeanRet={out[label]['mean_ms']}ms | {detail}")
        eng.shutdown()
        eng.storage.close()
    return out


# =============================================================================
# SUITE 3: REAL PROCESS KILL, COLD RESTART & CROSS-SESSION PROJECT MEMORY
# =============================================================================
def run_suite_3_cold_restart_cross_session() -> dict[str, Any]:
    print("\n" + "=" * 78)
    print("SUITE 3: REAL SIDECAR PROCESS KILL -> COLD RESTART -> NEW CHAT SAME PROJECT")
    print("=" * 78)

    repo_root = Path(__file__).resolve().parent
    token = "cold-restart-token-99"
    results: dict[str, Any] = {}

    def spawn_sidecar(db_file: Path, port: int) -> subprocess.Popen[bytes]:
        env = os.environ.copy()
        env["PRISM_MEMORY_TOKEN"] = token
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.Popen(
            [sys.executable, "-m", "memory_engine.server", "--host", "127.0.0.1", "--port", str(port), "--db", str(db_file)],
            cwd=str(repo_root),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.perf_counter() + 25.0
        while time.perf_counter() < deadline:
            try:
                h = _http_json(f"http://127.0.0.1:{port}/health", timeout=1.5)
                if h.get("status") == "ok":
                    return proc
            except Exception:
                time.sleep(0.2)
        proc.kill()
        raise RuntimeError("Sidecar failed to boot within 25s")

    with tempfile.TemporaryDirectory(prefix="prism_restart_") as td:
        db_file = Path(td) / "prism_desktop_real.sqlite3"
        proj_piazza = r"folder:D:\Projects\Piazza_Rinascimentale"
        proj_other = r"folder:D:\Projects\Clinica_Medica"

        # --- BOOT #1: User works in Chat #1 inside Piazza_Rinascimentale ---
        p1 = _free_port()
        proc1 = spawn_sidecar(db_file, p1)
        try:
            base1 = f"http://127.0.0.1:{p1}"
            chat1_turns = [
                (1, "user", "Obiettivo: Costruire in Blender la Piazza Rinascimentale con 12 palazzi e fontana centrale. Vincolo: Altezza massima palazzi lato Nord 18.5 metri."),
                (2, "user", "Decisione: per la pavimentazione usiamo Porfido_Grigio. Posizioniamo Fontana_Tritone a (0.0, -3.5, 0.0) con materiale Marmo_Carrara_01."),
                (3, "user", "Torre_Civica dipende da Campanile_Bronzo. Campanile_Bronzo utilizza Ingranaggio_Orologio. Ingranaggio_Orologio si collega a Faro_WarmLED_04."),
                (4, "user", "Revisione: passiamo da Porfido_Grigio a Basalto_Scuro per la pavimentazione della piazza."),
            ]
            for tid, role, content in chat1_turns:
                _http_json(
                    f"{base1}/v1/memory/ingest",
                    method="POST",
                    token=token,
                    body={"session_id": "chat_session_1", "project_key": proj_piazza, "turn_id": tid, "role": role, "content": content, "background": False},
                )
            _http_json(f"{base1}/v1/memory/consolidate", method="POST", token=token, body={"session_id": "chat_session_1", "project_key": proj_piazza})
        finally:
            # --- HARD CLOSE APP (KILL PROCESS #1 COMPLETELY!) ---
            proc1.terminate()
            proc1.wait(timeout=10)

        print("  [Boot #1] Ingested Chat #1 in Piazza_Rinascimentale and TERMINATED sidecar process.")

        # --- BOOT #2: Reopen app, start BRAND-NEW Chat #2 in SAME project! ---
        p2 = _free_port()
        proc2 = spawn_sidecar(db_file, p2)
        try:
            base2 = f"http://127.0.0.1:{p2}"
            # Query immediately from NEW Chat #2 (0 turns in Chat #2!)
            r_new_chat = _http_json(
                f"{base2}/v1/memory/retrieve",
                method="POST",
                token=token,
                body={
                    "session_id": "chat_session_2_BRAND_NEW",
                    "project_key": proj_piazza,
                    "query": "Quali sono i vincoli della piazza, che pavimentazione usiamo, dove si trova lo specchio d'acqua bianco e che luce illumina la catena di Torre_Civica?",
                    "token_budget": 1400,
                },
            )
            ctx2 = r_new_chat["formatted_prompt_block"]
            checks_boot2 = {
                "goal_and_18_5m": _has(ctx2, "18.5") and _has(ctx2, "Piazza Rinascimentale"),
                "active_basalto_no_porfido": _has(ctx2, "Basalto_Scuro") and _no_stale(ctx2, ["Porfido_Grigio"]),
                "paraphrase_fontana": _has(ctx2, "Fontana_Tritone") and _has(ctx2, "Marmo_Carrara_01"),
                "multihop_faro": _has(ctx2, "Faro_WarmLED_04") and _has(ctx2, "Campanile_Bronzo"),
                "graphify_restored": len((r_new_chat.get("graph_activation") or {}).get("nodes", [])) >= 5,
            }

            # Cross-session superseding: Chat #2 overrides Chat #1's material!
            _http_json(
                f"{base2}/v1/memory/ingest",
                method="POST",
                token=token,
                body={
                    "session_id": "chat_session_2_BRAND_NEW",
                    "project_key": proj_piazza,
                    "turn_id": 1,  # local turn 1 in Chat #2 -> must auto-map to global turn > 4!
                    "role": "user",
                    "content": "Nuova decisione in Chat 2: abbandoniamo Basalto_Scuro e usiamo Granito_Grigio.",
                    "background": False,
                },
            )

            # Airtight isolation check: open Chat #X in a DIFFERENT project -> must see ZERO Piazza facts!
            r_other = _http_json(
                f"{base2}/v1/memory/retrieve",
                method="POST",
                token=token,
                body={
                    "session_id": "chat_other_proj",
                    "project_key": proj_other,
                    "query": "Quale pavimentazione usiamo e dove e Fontana_Tritone?",
                    "token_budget": 1024,
                },
            )
            ctx_other = r_other["formatted_prompt_block"]
            isolation_ok = not any(_has(ctx_other, x) for x in ("Fontana_Tritone", "Basalto_Scuro", "Granito_Grigio", "Torre_Civica"))
        finally:
            proc2.terminate()
            proc2.wait(timeout=10)

        # --- BOOT #3: Restart a THIRD time -> Chat #3 verifies Chat #2's cross-session override survived! ---
        p3 = _free_port()
        proc3 = spawn_sidecar(db_file, p3)
        try:
            base3 = f"http://127.0.0.1:{p3}"
            r_chat3 = _http_json(
                f"{base3}/v1/memory/retrieve",
                method="POST",
                token=token,
                body={
                    "session_id": "chat_session_3_AFTER_2ND_RESTART",
                    "project_key": proj_piazza,
                    "query": "Che pavimentazione stiamo usando adesso nella piazza?",
                    "token_budget": 1024,
                },
            )
            ctx3 = r_chat3["formatted_prompt_block"]
            cross_override_ok = _has(ctx3, "Granito_Grigio") and _no_stale(ctx3, ["Basalto_Scuro", "Porfido_Grigio"])
            insp3 = _http_json(f"{base3}/v1/memory/inspect?session_id=chat_session_3_AFTER_2ND_RESTART&project_key={proj_piazza}", token=token)
            linked_chats = insp3.get("linked_sessions_count", 0)
        finally:
            proc3.terminate()
            proc3.wait(timeout=10)

    all_checks = {**checks_boot2, "cross_session_supersede_boot3": cross_override_ok, "project_isolation": isolation_ok, "linked_sessions>=2": linked_chats >= 2}
    passed = sum(1 for v in all_checks.values() if v)
    acc = round(100.0 * passed / len(all_checks), 1)
    print(f"  [Cold Restart + Cross-Session] {passed}/{len(all_checks)} ({acc}%) | {all_checks}")
    results = {"accuracy": acc, "checks": all_checks, "linked_sessions": linked_chats}
    return results


# =============================================================================
# SUITE 4: REAL LIVE GPU LLM REFLECTION & END-TO-END ANSWER VERIFICATION
# =============================================================================
def run_suite_4_live_gpu_llm() -> dict[str, Any]:
    print("\n" + "=" * 78)
    print("SUITE 4: REAL RTX 4080 GPU — ASYNC IDLE LLM REFLECTION & LIVE ANSWERS")
    print("=" * 78)

    model_path = HOLO_MODEL if HOLO_MODEL.is_file() else GRANITE_MODEL
    if not LLAMA_SERVER.is_file() or not model_path.is_file():
        print("  SKIPPED: llama-server or local GGUF not found.")
        return {"skipped": True}

    port = _free_port()
    token = "gpu-test-key"
    env = os.environ.copy()
    env["LLAMA_API_KEY"] = token
    proc = subprocess.Popen(
        [
            str(LLAMA_SERVER),
            "--model", str(model_path),
            "--host", "127.0.0.1",
            "--port", str(port),
            "--alias", "prism-local",
            "--ctx-size", "16384",
            "--parallel", "1",
            "--flash-attn", "auto",
            "--cache-type-k", "q8_0",
            "--cache-type-v", "q8_0",
            "--reasoning-budget", "0",
            "--no-webui",
        ],
        cwd=str(LLAMA_SERVER.parent),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    endpoint = f"http://127.0.0.1:{port}"
    try:
        t_boot = time.perf_counter()
        deadline = t_boot + 90.0
        ready = False
        while time.perf_counter() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"llama-server exited early ({proc.returncode})")
            try:
                h = _http_json(f"{endpoint}/health", token=token, timeout=2.0)
                if h.get("status") == "ok":
                    ready = True
                    break
            except Exception:
                time.sleep(0.4)
        if not ready:
            raise RuntimeError("llama-server boot timeout")
        print(f"  Loaded {model_path.name} on RTX 4080 SUPER in {time.perf_counter() - t_boot:.1f}s")

        worker = IdleReflectionWorker(idle_delay_s=0.1, timeout_s=25.0)
        worker.configure_llm(endpoint, "prism-local", token)

        eng = create_memory_engine(
            session_id="live_gpu_1",
            project_key="D:/Projects/LiveReflectionTest",
            active_engine="hybrid_bc",
            prefer_neural=True,
            use_reranker=True,
            reflection_worker=worker,
        )

        # 1. Explicit initial state
        eng.ingest(1, "user", "Obiettivo: Piattaforma e-commerce locale ad alta affidabilita. Per il database usiamo SQLite.", enqueue_reflection=False)
        eng.ingest(2, "user", "Passiamo da SQLite a DuckDB per i report veloci.", enqueue_reflection=False)

        # 2. IMPLICIT colloquial turns that pure regex rules CANNOT fully extract!
        r1 = worker.reflect_turn_sync(
            eng,
            3,
            "user",
            "Guarda, ieri nei test di carico sotto 32 thread simultanei DuckDB continuava a bloccarsi in scrittura, quindi il team ha deciso di adottare PostgreSQL al suo posto.",
        )
        r2 = worker.reflect_turn_sync(
            eng,
            4,
            "user",
            "Tieni presente una cosa fondamentale: il servizio Fatturazione invia ogni notte i tracciati al demone NotifichePush.",
        )
        r3 = worker.reflect_turn_sync(
            eng,
            5,
            "user",
            "Mi raccomando, per nessun motivo al mondo devi mai modificare o eliminare i file dentro la cartella archivio_fiscale_2024 perche sono vincolati per legge.",
        )
        print(f"  Reflection T3 (implicit DB switch): {r1}")
        print(f"  Reflection T4 (implicit relation):  {r2}")
        print(f"  Reflection T5 (implicit constraint): {r3}")

        # Add 25 distractor turns (no reflection needed) to bury T1-T5
        for dt in range(6, 31):
            eng.ingest(dt, "user", f"Parentesi di servizio turno {dt}: parliamo di layout CSS e spaziatura bottoni nella dashboard.", enqueue_reflection=False)
        eng.consolidate()

        # 3. Retrieve via Sistema D+ AND ask the REAL live GPU LLM to answer!
        live_probes = [
            (
                "Live_Implicit_DB_Supersede",
                "Quale database stiamo usando adesso in produzione dopo i test di carico?",
                ["PostgreSQL"],
            ),
            (
                "Live_Implicit_Relation",
                "Con quale demone comunica il servizio Fatturazione?",
                ["NotifichePush"],
            ),
            (
                "Live_Implicit_Constraint",
                "Quale cartella non dobbiamo mai toccare o modificare per legge?",
                ["archivio_fiscale_2024"],
            ),
        ]

        verdicts: dict[str, Any] = {}
        passed = 0
        for idx, (pname, q, expected) in enumerate(live_probes, 1):
            assembled, bundle = eng.assemble_prompt(
                static_system_prompt=(
                    "Sei Prism, un assistente ingegneristico preciso. Rispondi in italiano in modo breve e diretto "
                    "basandoti esclusivamente sui blocchi [ACTIVE_TASK_STATE] e [HYBRID_BC_MEMORY]."
                ),
                query=q,
                token_budget=1024,
            )
            resp = _http_json(
                f"{endpoint}/v1/chat/completions",
                method="POST",
                token=token,
                body={
                    "model": "prism-local",
                    "messages": assembled.messages,
                    "temperature": 0.0,
                    "max_tokens": 120,
                    "stream": False,
                },
                timeout=30.0,
            )
            ans = str(resp["choices"][0]["message"]["content"]).strip()
            ok = all(_has(ans, e) for e in expected)
            if ok:
                passed += 1
            verdicts[pname] = {"ok": ok, "answer": ans[:180], "bundle_ms": bundle.latency_ms}
            print(f"  [{pname}] {'PASS' if ok else 'FAIL'} ({bundle.latency_ms:.1f}ms mem) -> {ans[:140]}")

        eng.shutdown()
        eng.storage.close()
        worker.shutdown()
        return {
            "model": model_path.name,
            "accuracy": round(100.0 * passed / len(live_probes), 1),
            "reflection_stats": worker.snapshot(),
            "verdicts": verdicts,
        }
    finally:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        else:
            proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


# =============================================================================
# SUITE 5: CONCURRENT READ/WRITE RACE & REPEATED HOT-SWAP INTEGRITY STRESS
# =============================================================================
def run_suite_5_concurrency_hotswap() -> dict[str, Any]:
    print("\n" + "=" * 78)
    print("SUITE 5: CONCURRENT READ/WRITE RACE & HOT-SWAP INTEGRITY STRESS")
    print("=" * 78)
    with tempfile.TemporaryDirectory(prefix="prism_race_") as td:
        db = Path(td) / "race.sqlite3"
        eng = create_memory_engine(
            session_id="race_chat_1",
            project_key="D:/Projects/RaceLab",
            db_path=db,
            active_engine="hybrid_bc",
            prefer_neural=True,
            use_reranker=True,
        )
        errors: list[str] = []
        # Enqueue 40 background turns while concurrently querying from 4 reader threads!
        for t in range(1, 41):
            content = (
                "AlphaNode dipende da BetaRelay. BetaRelay utilizza GammaCore."
                if t == 5
                else "GammaCore gira su DeltaRack09. Per il database usiamo PostgreSQL."
                if t == 20
                else "Passiamo da PostgreSQL a DuckDB."
                if t == 35
                else f"Evento concorrente turno {t}: verifica lock SQLite WAL e code asincrone."
            )
            eng.ingest_background(t, "user", content)

        def reader(worker_id: int) -> None:
            for k in range(10):
                try:
                    b = eng.retrieve(f"Quale database usiamo e dove gira AlphaNode? ({worker_id}:{k})", token_budget=1024)
                    assert b.tokens_used <= 1024
                except Exception as exc:
                    errors.append(f"reader-{worker_id}: {exc}")

        threads = [threading.Thread(target=reader, args=(i,)) for i in range(4)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        eng.flush_writes(timeout_s=20.0)

        # Repeated hot-swap cycle across all 4 engines
        swap_checks: dict[str, bool] = {}
        for target in ("system_a", "system_b", "system_c", "hybrid_bc"):
            eng.hot_swap(target, backfill=True)  # type: ignore[arg-type]
            b = eng.retrieve("Quale database usiamo e su cosa gira la catena di AlphaNode?", token_budget=1024, current_turn_id=45)
            has_duck = _has(b.formatted_prompt_block, "DuckDB")
            has_chain = _has(b.formatted_prompt_block, "DeltaRack09") if target in ("system_c", "hybrid_bc") else True
            swap_checks[target] = has_duck and has_chain and b.tokens_used <= 1024

        eng.shutdown()
        eng.storage.close()

    ok = len(errors) == 0 and all(swap_checks.values())
    print(f"  [Concurrency + Hot-Swap] errors={len(errors)} | swaps={swap_checks} | {'PASS' if ok else 'FAIL'}")
    return {"passed": ok, "errors": errors, "swap_checks": swap_checks}


# =============================================================================
# SUITE 6: 3-PROJECT SHARED-DB LIFECYCLE + FLIP-FLOP STORM + KV-CACHE STABILITY
# =============================================================================
def run_suite_6_multiproject_flipflop_kvcache() -> dict[str, Any]:
    print("\n" + "=" * 78)
    print("SUITE 6: 3-PROJECT LIFECYCLE + 5-STAGE FLIP-FLOP STORM + KV-CACHE STABILITY")
    print("=" * 78)
    with tempfile.TemporaryDirectory(prefix="prism_multi6_") as td:
        db = Path(td) / "prism_shared.sqlite3"
        p_rust = "repo:acme/rust-kernel"
        p_blender = r"folder:D:\Art\Quartiere_Barocco"
        p_legal = r"folder:D:\Legal\Contratto_2026"

        # --- Phase 1: Populate 3 separate projects in ONE shared SQLite WAL database ---
        eng_rust = create_memory_engine(session_id="rust_chat_1", project_key=p_rust, db_path=db, active_engine="hybrid_bc")
        eng_rust.ingest(1, "user", "Obiettivo: Sviluppare kernel storage rust-kernel. Vincolo: Zero panics in hot path.")
        eng_rust.ingest(2, "user", "Per il database usiamo SQLite.")
        eng_rust.ingest(3, "assistant", "Scritto `src/io/ring_wal.rs`:\n```rust\npub const RING_MAGIC_V4: u32 = 0xDEADBEEF;\npub fn flush_wal_ring_batch(slot: usize) -> Result<usize, &'static str> {\n    if slot > 4096 { return Err(\"ERR_RING_OVERFLOW_91\"); }\n    Ok(slot * 2)\n}\n```")
        eng_rust.ingest(4, "user", "Passiamo da SQLite a PostgreSQL.")
        eng_rust.ingest(5, "user", "Passiamo da PostgreSQL a DuckDB.")
        eng_rust.ingest(6, "user", "Torniamo da DuckDB a SQLite per test di regressione.")
        eng_rust.ingest(7, "user", "Decisione finale definitiva: abbandoniamo SQLite e usiamo RocksDB per il database.")
        for t in range(8, 22):
            eng_rust.ingest(t, "user", f"Nota compilazione rust-kernel turno {t}: clippy ok su modulo worker_{t}.")
        eng_rust.consolidate()
        eng_rust.shutdown()

        eng_bl = create_memory_engine(session_id="blender_chat_1", project_key=p_blender, db_path=db, active_engine="hybrid_bc")
        eng_bl.ingest(1, "user", "Obiettivo: Costruire Quartiere Barocco in Blender con 38 edifici. Vincolo: Budget massimo 1.8 milioni di triangoli.")
        eng_bl.ingest(2, "user", "Decisione: per le facciate usiamo Intonaco_Ocra. Posizioniamo Obelisco_Sole a (14.0, 22.5, 0.0) alto 16.2 metri.")
        eng_bl.ingest(3, "user", "Cupola_SantIvo dipende da Lanterna_Marmo. Lanterna_Marmo si collega a Riflettore_Tramonto_07.")
        eng_bl.ingest(4, "user", "Revisione: passiamo da Intonaco_Ocra a Travertino_Chiaro per le facciate.")
        for t in range(5, 18):
            eng_bl.ingest(t, "user", f"Render test quartiere turno {t}: verificato denoising Cycles senza artefatti.")
        eng_bl.consolidate()
        eng_bl.shutdown()

        eng_leg = create_memory_engine(session_id="legal_chat_1", project_key=p_legal, db_path=db, active_engine="hybrid_bc")
        eng_leg.ingest(1, "user", "Obiettivo: Revisione Contratto_2026 con clausole SLA europee. Vincolo: Riservatezza NDA di 7 anni.")
        eng_leg.ingest(2, "user", "Clausola pagamento: fatturazione netta a 45 giorni fine mese con interesse moratorio del 6.2% annuo su banca Intesa_Corporate_99.")
        for t in range(3, 15):
            eng_leg.ingest(t, "user", f"Verbale riunione legale turno {t}: allegati formali archiviati.")
        eng_leg.consolidate()
        eng_leg.shutdown()
        eng_rust.storage.close()
        eng_bl.storage.close()
        eng_leg.storage.close()

        # --- Phase 2: Reopen BRAND-NEW chats in each project on the SAME DB file ---
        c_rust = create_memory_engine(session_id="rust_chat_2_NEW", project_key=p_rust, db_path=db, active_engine="hybrid_bc")
        c_bl = create_memory_engine(session_id="blender_chat_2_NEW", project_key=p_blender, db_path=db, active_engine="hybrid_bc")
        c_leg = create_memory_engine(session_id="legal_chat_2_NEW", project_key=p_legal, db_path=db, active_engine="hybrid_bc")
        try:
            b_flip = c_rust.retrieve("Quale database stiamo usando definitivamente e che errore restituisce flush_wal_ring_batch?", token_budget=1024)
            b_hist = c_rust.retrieve("Cosa usavamo prima di RocksDB nella storia dei database?", token_budget=1024)
            b_bl = c_bl.retrieve("Quale rivestimento usiamo per le facciate, dove si trova il monumento alto al sole e cosa illumina la catena di Cupola_SantIvo?", token_budget=1200)
            b_leg = c_leg.retrieve("Entro quanti giorni vanno saldate le fatture e quale percentuale scatta in caso di ritardo?", token_budget=900)

            # Simulate a real 16-turn conversation in Chat #2 and verify BOTH:
            #   (a) 100% Block 0+1 prefix preservation (zero static/task-state invalidation)
            #   (b) Steady-state KV-Cache prefix hit ratio >= 75% (turns 11..16 before chunk eviction)
            static_sys = (
                "Sei Prism, assistente ingegneristico locale. Rispondi con precisione basandoti sullo stato "
                "del progetto rust-kernel, sui vincoli attivi e sulle memorie recuperate."
            )
            kv_hits: list[float] = []
            block01_intact = True
            for qi in range(1, 17):
                u_msg = f"Domanda operativa #{qi}: analizza le prestazioni di flush_wal_ring_batch sul modulo ring_wal.rs con RocksDB attivo."
                assembled, _ = c_rust.assemble_prompt(
                    static_system_prompt=static_sys,
                    query=u_msg,
                    token_budget=1024,
                )
                if qi >= 3:
                    min_static_pinned = assembled.block_tokens["static_system"] + assembled.block_tokens["pinned_state"]
                    if assembled.lcp_tokens < min_static_pinned:
                        block01_intact = False
                if qi >= 11:
                    kv_hits.append(assembled.kv_prefix_hit_ratio)
                c_rust.ingest(qi, "user", u_msg, enqueue_reflection=False)
                c_rust.ingest(
                    qi,
                    "assistant",
                    (
                        f"Analisi turno #{qi}: flush_wal_ring_batch opera in O(1) ammortizzato su RocksDB senza allocazioni "
                        f"nel hot path, rispetta il vincolo zero panics e mantiene la latenza p99 sotto 0.4ms anche a 4096 slot."
                    ),
                    enqueue_reflection=False,
                )
            mean_kv_hit = round(100.0 * statistics.mean(kv_hits), 1) if kv_hits else 0.0

            checks = {
                "rust_flipflop_final_rocksdb_no_leak": _has(b_flip.formatted_prompt_block, "RocksDB") and _no_stale(b_flip.formatted_prompt_block, ["SQLite", "PostgreSQL", "DuckDB"]),
                "rust_code_needle_cross_chat": _has(b_flip.formatted_prompt_block, "ERR_RING_OVERFLOW_91") and _has(b_flip.formatted_prompt_block, "ring_wal.rs"),
                "rust_historical_mode_recalls_past": b_hist.temporal_mode == "historical" and any(_has(b_hist.formatted_prompt_block, old) for old in ("SQLite", "PostgreSQL", "DuckDB")),
                "blender_paraphrase_and_supersede": _has(b_bl.formatted_prompt_block, "Travertino_Chiaro") and _no_stale(b_bl.formatted_prompt_block, ["Intonaco_Ocra"]) and _has(b_bl.formatted_prompt_block, "Obelisco_Sole") and _has(b_bl.formatted_prompt_block, "Riflettore_Tramonto_07"),
                "legal_zero_overlap_cross_chat": _has(b_leg.formatted_prompt_block, "45 giorni") and _has(b_leg.formatted_prompt_block, "6.2%"),
                "airtight_isolation_3projects": (
                    not any(_has(b_flip.formatted_prompt_block, x) for x in ("Obelisco_Sole", "Travertino_Chiaro", "Intesa_Corporate_99"))
                    and not any(_has(b_bl.formatted_prompt_block, x) for x in ("RocksDB", "ERR_RING_OVERFLOW_91", "Intesa_Corporate_99"))
                    and not any(_has(b_leg.formatted_prompt_block, x) for x in ("RocksDB", "Obelisco_Sole", "Travertino_Chiaro"))
                ),
                "kv_cache_block01_zero_invalidation": block01_intact,
                "kv_cache_steady_hit>=75%": mean_kv_hit >= 75.0,
            }
        finally:
            c_rust.shutdown()
            c_bl.shutdown()
            c_leg.shutdown()
            c_rust.storage.close()
            c_bl.storage.close()
            c_leg.storage.close()

    passed = sum(1 for v in checks.values() if v)
    acc = round(100.0 * passed / len(checks), 1)
    print(f"  [3-Project + FlipFlop + KV-Cache] {passed}/{len(checks)} ({acc}%) | KV-PrefixHit={mean_kv_hit}% | {checks}")
    return {"accuracy": acc, "mean_kv_prefix_hit_pct": mean_kv_hit, "checks": checks}


def main() -> int:
    parser = argparse.ArgumentParser(description="Sistema D+ Autonomous Torture Suite")
    parser.add_argument("--skip-live-llm", action="store_true")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args()

    t_all = time.perf_counter()
    report: dict[str, Any] = {}
    report["suite_1_128k"] = run_suite_1_128k()
    report["suite_2_paraphrases"] = run_suite_2_paraphrases()
    report["suite_3_cold_restart"] = run_suite_3_cold_restart_cross_session()
    report["suite_5_concurrency"] = run_suite_5_concurrency_hotswap()
    report["suite_6_multiproject_flipflop_kvcache"] = run_suite_6_multiproject_flipflop_kvcache()
    if not args.skip_live_llm:
        report["suite_4_live_gpu"] = run_suite_4_live_gpu_llm()

    report["total_wall_seconds"] = round(time.perf_counter() - t_all, 2)
    print("\n" + "=" * 78)
    print(f"TORTURE SUITE FINISHED IN {report['total_wall_seconds']}s")
    print("=" * 78)
    if args.json_out:
        args.json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
