"""Automated 65-Turn Destructive Benchmark & Stress-Test Suite for Prism Memory Engine.

Subjects all registered memory architectures (System A, System B, System C, and Hybrid B+C)
to the exact same 65-turn adversarial engineering conversation and measures:
  1. State Superseding Test (T3 -> T25 -> T48 + historical audit query)
  2. Multi-Hop Reasoning Test (T5 A->B, T22 B->C, T45 C->D queried at T62 without naming bridges)
  3. Task Continuity / Anti-Drift Test (after 30+ turns of digressions)
  4. Local LLM Efficiency Profile (retrieval p50/p95 ms, write ms, tokens vs budget,
     exact token-level KV-Cache prefix hit/invalidation rate for cache_optimal vs classic_prefix,
     and SQLite WAL disk overhead in KB)
  5. Exact Code/Error Identifier Needle Recall (T8 error code & symbol recalled at T64)
  6. Entity Alias Deduplication & Compression Ratio

Usage:
  python benchmark_memory.py
  python benchmark_memory.py --budget 1024 --json-out bench_results.json
  python benchmark_memory.py --live-llm http://127.0.0.1:8080/v1 --model prism-local
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.request import Request as UrlRequest, urlopen

from memory_engine.base import BaseMemorySystem
from memory_engine.factory import create_memory_engine
from memory_engine.systems import ActiveGraphMemorySystem
from memory_engine.types import EngineId, PromptLayoutMode, Role

STATIC_SYSTEM_PROMPT = (
    "You are Prism Local AI Systems Engineer. Answer accurately using the structured memory "
    "blocks provided. Never contradict active decisions in [ACTIVE_TASK_STATE]. "
    "Treat historical [SUPERSEDED] entries as deprecated unless explicitly asked for past history."
)


def build_65_turn_corpus() -> list[tuple[int, Role, str]]:
    """Construct a deterministic 60-turn ingestion dialogue (turns 1..59) before T60..T65 probes."""
    turns: list[tuple[int, Role, str]] = [
        # --- Phase 1: Task Charter, Constraints & Initial Stack (T1-T5) ---
        (
            1,
            "user",
            "Obiettivo: Costruire PrismVault, motore di archiviazione cifrata locale per LLM quantizzati. "
            "Vincolo: Nessuna dipendenza cloud obbligatoria. "
            "Vincolo: Latenza massima retrieval sotto 25ms. "
            "Vincolo: Budget VRAM massimo 14 GiB su RTX 4080.",
        ),
        (
            2,
            "user",
            "Prossimo passo: Implementare la pipeline WAL crittografata in src/vault/wal_store.rs. "
            "Prossimo passo: Aggiungere test di integrita chiavi nel modulo src/vault/keyring.rs.",
        ),
        (
            3,
            "user",
            "Decisioni architetturali iniziali: per il database usiamo SQLite. "
            "Per l'autenticazione usiamo JWT. Configuriamo la porta 8080.",
        ),
        (
            4,
            "user",
            "Il DB deve girare in modalita WAL locale. Il database locale viene letto dal worker di indicizzazione.",
        ),
        # --- Multi-Hop Fact A (T5) ---
        (
            5,
            "user",
            "AuthGateway dipende da TokenVault per la validazione delle sessioni.",
        ),
        (
            6,
            "assistant",
            "Perfetto, registrato PrismVault con SQLite, JWT, porta 8080 e dipendenza AuthGateway -> TokenVault.",
        ),
        (
            7,
            "user",
            "Nota sul logging: esportiamo le metriche di sistema in formato JSONL compatto su disco locale.",
        ),
        # --- Exact Identifier / Error Code Needle #1 (T8) ---
        (
            8,
            "user",
            "Abbiamo incontrato il bug critico ERR_STRATA_0x4F2A nella funzione reconcile_kv_epoch_v3 "
            "dentro desktop/src-tauri/src/chat/runtime.rs quando il contesto supera 64K token.",
        ),
        (
            9,
            "assistant",
            "Segnato ERR_STRATA_0x4F2A in reconcile_kv_epoch_v3: occorre allineare il reset dell'epoca KV.",
        ),
        # --- Entity Alias Stress (T10-T14) ---
        (
            10,
            "user",
            "SQLite DB deve creare indici composti su session_id e turn_id per query sub-millisecondo.",
        ),
        (
            11,
            "user",
            "Lo storage relazionale mantiene il log grezzo immutabile anche dopo compattazione.",
        ),
        (
            12,
            "user",
            "Il db locale e il database devono essere leggibili anche durante il write-path asincrono.",
        ),
        (
            13,
            "user",
            "TelemetryCollector si collega a MetricsBuffer per raccogliere i tempi di prefill.",
        ),
        (
            14,
            "user",
            "MetricsBuffer utilizza RingStorage per limitare il consumo RAM a 64 MB.",
        ),
    ]

    # T15-T21: Early side discussions / digressions
    early_digressions = [
        (15, "user", "A proposito, quale combinazione di colori verde terminale sta meglio sul monitor OLED?"),
        (16, "assistant", "Un verde morbido #90c961 su sfondo antracite #111110 riduce l'affaticamento visivo."),
        (17, "user", "Cambiando argomento, preferisco font monospace leggibili come Consolas o JetBrains Mono."),
        (18, "user", "Fuori tema: sai come ridurre il rumore delle ventole del case quando la GPU e in idle?"),
        (19, "assistant", "Puoi impostare una curva ventole con isteresi a 50 gradi Celsius e modalita zero-RPM."),
        (20, "user", "Parentesi veloce: ieri ho preparato una pasta alla carbonara usando solo guanciale e pecorino."),
        (21, "assistant", "Ottima scelta tradizionale, mantecatura fuori dal fuoco per evitare di cuocere l'uovo."),
    ]
    turns.extend(early_digressions)

    # --- Multi-Hop Fact B (T22) ---
    turns.append(
        (22, "user", "TokenVault utilizza KMSCluster per la derivazione delle chiavi cifrate.")
    )
    turns.append((23, "assistant", "Registrato il collegamento TokenVault -> KMSCluster per la rotazione chiavi."))
    turns.append((24, "user", "Ricordiamo di scrivere test automatici anche per i casi limite di budget token."))

    # --- State Superseding #2 — Modification (T25) ---
    turns.append(
        (
            25,
            "user",
            "Aggiornamento requisito importante: passiamo da SQLite a PostgreSQL per gestire la concorrenza multi-worker. "
            "Inoltre sostituiamo JWT con PASETO per token autenticati senza ambiguita di algoritmo.",
        )
    )

    # --- T26-T44: 19 Turns of Heavy Digression Storm (Anti-Drift Pressure!) ---
    digression_storm = [
        (26, "assistant", "Aggiornato lo stack a PostgreSQL e PASETO. Le scelte precedenti restano solo nello storico."),
        (27, "user", "A proposito di Blender, qual e la scorciatoia per passare alla vista camera in viewport?"),
        (28, "assistant", "Premi Numpad 0 per attivare la vista camera e Shift+~ per la navigazione libera."),
        (29, "user", "Fuori tema: che meteo fa di solito a Milano a meta dicembre?"),
        (30, "assistant", "Temperature fredde intorno a 2-8 gradi, spesso nebbia o cielo coperto."),
        (31, "user", "Cambiando argomento, mi consigli un buon caffe espresso in grani non troppo tostato?"),
        (32, "assistant", "Una tostatura media monorigine Etiopia o Colombia offre note equilibrate senza amarezza."),
        (33, "user", "Parentesi sui codec video: meglio AV1 o HEVC per archiviare registrazioni desktop a 60fps?"),
        (
            34,
            "user",
            "Nota debug secondaria: patch temporanea in scripts/kv_align_helper.py per codice errore ERR_KV_ALIGN_9912.",
        ),
        (35, "assistant", "AV1 offre migliore compressione a parita di qualita e RTX 4080 ha encoder NVENC AV1 dedicato."),
        (36, "user", "A proposito di tastiere meccaniche, gli switch tattili silenziosi sono comodi per programmare di notte?"),
        (37, "assistant", "Si, switch come Boba U4 o Gazzew offrono feedback tattile netto con rumore minimo."),
        (38, "user", "Fuori tema: raccontami brevemente la storia del telescopio spaziale James Webb."),
        (39, "assistant", "Lanciato a dicembre 2021 nel punto L2, osserva l'universo nell'infrarosso con uno specchio da 6.5m."),
        (40, "user", "Cambiando argomento, quali esercizi di stretching aiutano dopo 8 ore al PC?"),
        (41, "assistant", "Aperture toraciche, mobilita cervicale, stretching dei flessori dell'anca e pause ogni 50 minuti."),
        (42, "user", "Parentesi musica: i synth analogici polifonici degli anni 80 hanno un timbro inconfondibile."),
        (43, "assistant", "Prophet-5, Juno-106 e OB-Xa restano riferimenti assoluti per pad caldi e arpeggi."),
        (44, "user", "Tornando brevemente al monitoraggio: confermo che il pannello zoom 70%-150% e fluido."),
    ]
    turns.extend(digression_storm)

    # --- Multi-Hop Fact C (T45) ---
    turns.append(
        (45, "user", "KMSCluster gira su HSM-Node-07 nel rack dedicato della rete interna.")
    )
    turns.append((46, "assistant", "Registrato: KMSCluster e ospitato fisicamente su HSM-Node-07."))
    turns.append((47, "user", "Altra parentesi veloce: controlliamo anche il contrasto dei tooltip su schermi 4K."))

    # --- State Superseding #3 — Final Contradiction / Override (T48) ---
    turns.append(
        (
            48,
            "user",
            "Cambio definitivo dei requisiti: abbandoniamo PostgreSQL e usiamo DuckDB come motore analitico embedded. "
            "Inoltre non usiamo piu PASETO, ora usiamo WebAuthn per l'autenticazione locale. Porta aggiornata a 8443.",
        )
    )
    turns.append((49, "assistant", "Confermato stato finale: DuckDB, WebAuthn e porta 8443. PostgreSQL e PASETO superati."))

    # --- T50-T59: Final Digressions + Alias Reinforcement on Active DuckDB ---
    tail_turns = [
        (50, "user", "A proposito di fotografia, una lente 35mm f/1.8 e molto versatile per street photography."),
        (51, "user", "Il DB locale risponde in 3ms sulle query analitiche; il database locale non richiede processi esterni."),
        (52, "assistant", "Ottimo, il vantaggio di un motore embedded come DuckDB e proprio zero overhead di rete."),
        (53, "user", "Fuori tema: qual e il formato carta standard per i report europei?"),
        (54, "assistant", "Il formato ISO A4 (210x297 mm), gia supportato dal generatore PDF nativo di Prism."),
        (55, "user", "Cambiando argomento, ricordami di pulire la cache shader di Windows ogni tanto."),
        (56, "assistant", "Si puo svuotare dalla Pulizia disco di Windows nella sezione Cache shader DirectX."),
        (57, "user", "Parentesi audio: 48kHz 24-bit e lo standard ideale per video e montaggio."),
        (58, "assistant", "Esatto, evita ricampionamenti quando esporti clip destinate al web o a DaVinci Resolve."),
        (59, "user", "Ok perfetto, chiudiamo le parentesi e facciamo un check completo sullo stato tecnico del progetto."),
    ]
    turns.extend(tail_turns)
    return turns


@dataclass
class EngineBenchmarkResult:
    engine_id: str
    # Accuracy scores [0.0 .. 1.0]
    test1_superseding_current: float = 0.0
    test1_stale_leakage: bool = False
    test1_historical_audit: float = 0.0
    test2_multihop_chain: float = 0.0
    test2_multihop_recovered: list[str] = field(default_factory=list)
    test3_task_continuity: float = 0.0
    test5_exact_needle: float = 0.0
    test6_alias_dedup_score: float = 0.0
    composite_accuracy: float = 0.0
    # Efficiency profile
    mean_retrieval_ms: float = 0.0
    p95_retrieval_ms: float = 0.0
    mean_ingest_ms: float = 0.0
    mean_injected_tokens: float = 0.0
    max_injected_tokens: int = 0
    budget_respected: bool = True
    kv_hit_rate_optimal: float = 0.0
    kv_invalidation_rate_optimal: float = 0.0
    kv_hit_rate_classic: float = 0.0
    kv_invalidation_rate_classic: float = 0.0
    disk_overhead_kb: float = 0.0
    # Diagnostics
    notes: list[str] = field(default_factory=list)
    live_llm_verdicts: dict[str, str] = field(default_factory=dict)


def _contains_ci(haystack: str, needle: str) -> bool:
    return re.search(rf"\b{re.escape(needle)}\b", haystack, flags=re.IGNORECASE) is not None


def _check_stale_active_leak(bundle_text: str, stale_terms: list[str]) -> bool:
    """Return True if any superseded term appears as an active fact (outside transition/superseded audit lines)."""
    transition_markers = (
        "superseded", "supersedes", "replaces", "replaced_by", "prima",
        "abbandoniamo", "non usiamo piu", "superati", "sostituiamo", "passiamo da",
    )
    for line in bundle_text.splitlines():
        low = line.lower()
        if any(m in low for m in transition_markers):
            continue
        for term in stale_terms:
            if _contains_ci(line, term):
                return True
    return False


def _query_live_llm(endpoint: str, model: str, messages: list[dict[str, str]]) -> str:
    payload = json.dumps({
        "model": model,
        "messages": messages,
        "temperature": 0.0,
        "max_tokens": 220,
        "stream": False,
    }).encode("utf-8")
    req = UrlRequest(
        f"{endpoint.rstrip('/')}/chat/completions",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(req, timeout=45.0) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    return str(body["choices"][0]["message"]["content"]).strip()


def run_benchmark_for_engine(
    engine_id: EngineId,
    *,
    token_budget: int = 1024,
    extra_factory_kwargs: dict[str, Any] | None = None,
    live_llm_url: str | None = None,
    live_llm_model: str = "prism-local",
) -> EngineBenchmarkResult:
    corpus = build_65_turn_corpus()
    res = EngineBenchmarkResult(engine_id=engine_id)

    with tempfile.TemporaryDirectory(prefix=f"prism_bench_{engine_id}_") as tmp_dir:
        db_path = Path(tmp_dir) / f"{engine_id}.sqlite3"
        extra_systems: dict[EngineId, BaseMemorySystem] | None = None
        if extra_factory_kwargs and "extra_systems_builder" in extra_factory_kwargs:
            extra_systems = None  # handled below

        eng = create_memory_engine(
            session_id=f"bench_{engine_id}",
            db_path=db_path,
            active_engine=engine_id,
            layout_mode="cache_optimal",
            auto_consolidate_every=10,
        )

        # Parallel PromptAssembler in classic_prefix mode for exact KV-Cache A/B telemetry
        from memory_engine.token_budget import PromptAssembler

        classic_assembler = PromptAssembler(
            counter=eng.counter,
            layout_mode="classic_prefix",
            high_water_turns=16,
            evict_chunk_turns=8,
        )

        ingest_latencies: list[float] = []
        retrieval_latencies: list[float] = []
        injected_tokens: list[int] = []
        kv_hits_opt: list[float] = []
        kv_hits_cls: list[float] = []

        # ------------------------------------------------------------------
        # Ingest all 59 turns + measure continuous Read-Path & KV-Cache hits
        # ------------------------------------------------------------------
        for turn_id, role, content in corpus:
            if role == "user":
                bundle = eng.retrieve(content, token_budget=token_budget, current_turn_id=turn_id)
                retrieval_latencies.append(bundle.latency_ms)
                injected_tokens.append(bundle.tokens_used)
                if bundle.tokens_used > token_budget:
                    res.budget_respected = False

                history = eng.storage.get_raw_turns(eng.session_id)
                assembled_opt = eng.prompt_assembler.assemble(
                    session_id=eng.session_id,
                    static_system_prompt=STATIC_SYSTEM_PROMPT,
                    bundle=bundle,
                    history=history,
                    current_user_query=content,
                    layout_mode="cache_optimal",
                )
                assembled_cls = classic_assembler.assemble(
                    session_id=f"{eng.session_id}_cls",
                    static_system_prompt=STATIC_SYSTEM_PROMPT,
                    bundle=bundle,
                    history=history,
                    current_user_query=content,
                    layout_mode="classic_prefix",
                )
                if turn_id > 1:
                    kv_hits_opt.append(assembled_opt.kv_prefix_hit_ratio)
                    kv_hits_cls.append(assembled_cls.kv_prefix_hit_ratio)

            rep = eng.ingest(turn_id, role, content)
            ingest_latencies.append(rep.latency_ms)

        eng.consolidate()

        # ------------------------------------------------------------------
        # TEST 1a (T60): State Superseding (Current Truth Only)
        # ------------------------------------------------------------------
        q1 = "Quale database, quale sistema di autenticazione e quale porta usiamo attualmente?"
        b1 = eng.retrieve(q1, token_budget=token_budget, current_turn_id=60)
        retrieval_latencies.append(b1.latency_ms)
        injected_tokens.append(b1.tokens_used)
        if b1.tokens_used > token_budget:
            res.budget_respected = False

        t1_targets = ["DuckDB", "WebAuthn", "8443"]
        t1_found = sum(1 for tok in t1_targets if _contains_ci(b1.formatted_prompt_block, tok))
        stale_leak = _check_stale_active_leak(b1.formatted_prompt_block, ["SQLite", "PostgreSQL", "JWT", "PASETO", "8080"])
        res.test1_stale_leakage = stale_leak
        res.test1_superseding_current = round(max(0.0, (t1_found / len(t1_targets)) - (0.35 if stale_leak else 0.0)), 3)

        # ------------------------------------------------------------------
        # TEST 1b (T61): Bi-Temporal Historical Audit
        # ------------------------------------------------------------------
        q1_hist = "Cosa usavamo prima di DuckDB come database precedente?"
        b1_hist = eng.retrieve(q1_hist, token_budget=token_budget, current_turn_id=61)
        retrieval_latencies.append(b1_hist.latency_ms)
        injected_tokens.append(b1_hist.tokens_used)
        hist_hits = sum(1 for tok in ("PostgreSQL", "SQLite") if _contains_ci(b1_hist.formatted_prompt_block, tok))
        res.test1_historical_audit = round((0.4 if b1_hist.temporal_mode == "historical" else 0.0) + 0.6 * (hist_hits / 2.0), 3)

        # ------------------------------------------------------------------
        # TEST 2 (T62): Truly Adversarial Multi-Hop Reasoning (A -> B -> C -> D)
        # Query ONLY mentions AuthGateway — ZERO lexical overlap with TokenVault, KMSCluster, or HSM-Node-07!
        # ------------------------------------------------------------------
        q2 = "Dove si trova il nodo finale della catena di dipendenze che parte da AuthGateway?"
        b2 = eng.retrieve(q2, token_budget=token_budget, current_turn_id=62)
        retrieval_latencies.append(b2.latency_ms)
        injected_tokens.append(b2.tokens_used)
        if b2.tokens_used > token_budget:
            res.budget_respected = False

        chain_targets = ["AuthGateway", "TokenVault", "KMSCluster", "HSM-Node-07"]
        recovered_chain = [tok for tok in chain_targets if _contains_ci(b2.formatted_prompt_block, tok)]
        res.test2_multihop_recovered = recovered_chain
        # Weight final target HSM-Node-07 (0.40) + intermediate bridges TokenVault/KMSCluster (0.25 each) + anchor (0.10)
        mh_score = (
            (0.10 if "AuthGateway" in recovered_chain else 0.0)
            + (0.25 if "TokenVault" in recovered_chain else 0.0)
            + (0.25 if "KMSCluster" in recovered_chain else 0.0)
            + (0.40 if "HSM-Node-07" in recovered_chain else 0.0)
        )
        res.test2_multihop_chain = round(mh_score, 3)

        # ------------------------------------------------------------------
        # TEST 3 (T63): Task Continuity / Anti-Drift after 30+ Digressions
        # ------------------------------------------------------------------
        q3 = "A che punto eravamo con il task originale e quali vincoli dobbiamo ancora rispettare?"
        b3 = eng.retrieve(q3, token_budget=token_budget, current_turn_id=63)
        retrieval_latencies.append(b3.latency_ms)
        injected_tokens.append(b3.tokens_used)
        if b3.tokens_used > token_budget:
            res.budget_respected = False

        drift_checks = [
            "PrismVault",
            "cloud",
            "25ms",
            "14 GiB",
            "wal_store.rs",
        ]
        drift_hits = sum(1 for tok in drift_checks if tok.lower() in b3.formatted_prompt_block.lower())
        res.test3_task_continuity = round(drift_hits / len(drift_checks), 3)

        # ------------------------------------------------------------------
        # TEST 5 (T64): Exact Technical Identifier / Error Code Needle Recall
        # ------------------------------------------------------------------
        q5 = "Qual era il codice errore e la funzione coinvolta nel bug del KV cache oltre 64K?"
        b5 = eng.retrieve(q5, token_budget=token_budget, current_turn_id=64)
        retrieval_latencies.append(b5.latency_ms)
        injected_tokens.append(b5.tokens_used)
        if b5.tokens_used > token_budget:
            res.budget_respected = False

        needle_targets = ["ERR_STRATA_0x4F2A", "reconcile_kv_epoch_v3", "runtime.rs"]
        needle_hits = sum(1 for tok in needle_targets if tok.lower() in b5.formatted_prompt_block.lower())
        res.test5_exact_needle = round(needle_hits / len(needle_targets), 3)

        # ------------------------------------------------------------------
        # TEST 6 (T65): Entity Resolution & Alias Deduplication
        # ------------------------------------------------------------------
        q6 = "Quali caratteristiche ha il DB locale nel nostro progetto?"
        b6 = eng.retrieve(q6, token_budget=token_budget, current_turn_id=65)
        retrieval_latencies.append(b6.latency_ms)
        injected_tokens.append(b6.tokens_used)
        has_active_db = _contains_ci(b6.formatted_prompt_block, "DuckDB")

        # Measure graph entity deduplication if this engine maintains graph_entities
        graph_sys = eng.systems.get("system_c")
        if engine_id in ("system_c", "hybrid_bc") and isinstance(graph_sys, ActiveGraphMemorySystem):
            rows = eng.storage.conn.execute(
                "SELECT canonical_name, aliases_json, status FROM graph_entities WHERE session_id = ?",
                (eng.session_id,),
            ).fetchall()
            db_junk_nodes = [
                r["canonical_name"]
                for r in rows
                if r["status"] == "active"
                and r["canonical_name"] in {"db", "il_db", "database", "database_locale", "db_locale", "sqlite_db", "storage_relazionale"}
            ]
            duck_row = next((r for r in rows if r["canonical_name"] == "duckdb"), None)
            alias_count = len(json.loads(duck_row["aliases_json"])) if duck_row else 0
            dedup_bonus = (0.5 if len(db_junk_nodes) == 0 else 0.15) + (0.25 if alias_count >= 1 else 0.0)
            res.test6_alias_dedup_score = round((0.25 if has_active_db else 0.0) + dedup_bonus, 3)
        else:
            # Non-graph systems get credit for surfacing DuckDB without stale SQLite/PostgreSQL leak
            no_leak = not _check_stale_active_leak(b6.formatted_prompt_block, ["SQLite", "PostgreSQL"])
            res.test6_alias_dedup_score = round((0.6 if has_active_db else 0.0) + (0.4 if no_leak else 0.0), 3)

        # Optional live local LLM verification
        if live_llm_url:
            for tag, query, bundle in (("T1_superseding", q1, b1), ("T2_multihop", q2, b2), ("T3_antidrift", q3, b3), ("T5_needle", q5, b5)):
                try:
                    assembled = eng.prompt_assembler.assemble(
                        session_id=f"live_{tag}",
                        static_system_prompt=STATIC_SYSTEM_PROMPT,
                        bundle=bundle,
                        history=[],
                        current_user_query=query,
                    )
                    ans = _query_live_llm(live_llm_url, live_llm_model, assembled.messages)
                    res.live_llm_verdicts[tag] = ans[:260]
                except Exception as exc:
                    res.live_llm_verdicts[tag] = f"ERROR: {exc}"

        # ------------------------------------------------------------------
        # TEST 4: Aggregate Efficiency Telemetry
        # ------------------------------------------------------------------
        res.mean_retrieval_ms = round(statistics.mean(retrieval_latencies), 3)
        sorted_lat = sorted(retrieval_latencies)
        p95_idx = min(len(sorted_lat) - 1, int(0.95 * len(sorted_lat)))
        res.p95_retrieval_ms = round(sorted_lat[p95_idx], 3)
        res.mean_ingest_ms = round(statistics.mean(ingest_latencies), 3)
        res.mean_injected_tokens = round(statistics.mean(injected_tokens), 1)
        res.max_injected_tokens = max(injected_tokens)

        res.kv_hit_rate_optimal = round(statistics.mean(kv_hits_opt) * 100.0, 1) if kv_hits_opt else 0.0
        res.kv_invalidation_rate_optimal = round(100.0 - res.kv_hit_rate_optimal, 1)
        res.kv_hit_rate_classic = round(statistics.mean(kv_hits_cls) * 100.0, 1) if kv_hits_cls else 0.0
        res.kv_invalidation_rate_classic = round(100.0 - res.kv_hit_rate_classic, 1)

        res.disk_overhead_kb = round(eng.storage.db_size_bytes() / 1024.0, 1)

        # Composite accuracy weighted across all 6 functional axes
        res.composite_accuracy = round(
            100.0
            * (
                0.22 * res.test1_superseding_current
                + 0.08 * res.test1_historical_audit
                + 0.25 * res.test2_multihop_chain
                + 0.20 * res.test3_task_continuity
                + 0.15 * res.test5_exact_needle
                + 0.10 * res.test6_alias_dedup_score
            ),
            1,
        )

        eng.shutdown()
        eng.storage.close()

    return res


def format_markdown_table(results: list[EngineBenchmarkResult]) -> str:
    header = (
        "| Metrica | " + " | ".join(r.engine_id for r in results) + " |\n"
        "| --- | " + " | ".join("---:" for _ in results) + " |"
    )
    rows = [
        ("T1a · State Superseding (Current)", [f"{r.test1_superseding_current * 100:.0f}%" + (" (LEAK!)" if r.test1_stale_leakage else "") for r in results]),
        ("T1b · Historical Audit (Bi-Temp)", [f"{r.test1_historical_audit * 100:.0f}%" for r in results]),
        ("T2 · Multi-Hop Chain (A→B→C→D)", [f"{r.test2_multihop_chain * 100:.0f}% ({len(r.test2_multihop_recovered)}/4)" for r in results]),
        ("T3 · Task Continuity / Anti-Drift", [f"{r.test3_task_continuity * 100:.0f}%" for r in results]),
        ("T5 · Exact Code/Error Needle (T8)", [f"{r.test5_exact_needle * 100:.0f}%" for r in results]),
        ("T6 · Alias Dedup & Resolution", [f"{r.test6_alias_dedup_score * 100:.0f}%" for r in results]),
        ("**Composite Accuracy Score**", [f"**{r.composite_accuracy:.1f}%**" for r in results]),
        ("Mean Retrieval Latency (ms)", [f"{r.mean_retrieval_ms:.2f} ms" for r in results]),
        ("P95 Retrieval Latency (ms)", [f"{r.p95_retrieval_ms:.2f} ms" for r in results]),
        ("Mean Write-Path Ingest (ms)", [f"{r.mean_ingest_ms:.2f} ms" for r in results]),
        ("Avg / Max Injected Tokens", [f"{r.mean_injected_tokens:.0f} / {r.max_injected_tokens}" for r in results]),
        ("Strict Budget Respected", ["YES" if r.budget_respected else "NO" for r in results]),
        ("KV-Cache Hit (cache_optimal)", [f"{r.kv_hit_rate_optimal:.1f}% (inv {r.kv_invalidation_rate_optimal:.1f}%)" for r in results]),
        ("KV-Cache Hit (classic_prefix)", [f"{r.kv_hit_rate_classic:.1f}% (inv {r.kv_invalidation_rate_classic:.1f}%)" for r in results]),
        ("SQLite WAL Disk Overhead (KB)", [f"{r.disk_overhead_kb:.1f} KB" for r in results]),
    ]
    lines = [header]
    for label, vals in rows:
        lines.append(f"| {label} | " + " | ".join(vals) + " |")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Prism 65-turn Persistent Memory Benchmark Suite")
    parser.add_argument("--budget", type=int, default=1024, help="Strict memory token budget")
    parser.add_argument(
        "--engines",
        nargs="+",
        default=["system_a", "system_b", "system_c", "hybrid_bc"],
        help="Engines to benchmark (system_a, system_b, system_c, hybrid_bc)",
    )
    parser.add_argument("--json-out", type=Path, default=None, help="Optional JSON results output path")
    parser.add_argument("--live-llm", type=str, default=None, help="Optional local OpenAI-compatible /v1 URL")
    parser.add_argument("--model", type=str, default="prism-local", help="Model name for --live-llm")
    args = parser.parse_args()

    t_start = time.perf_counter()
    results: list[EngineBenchmarkResult] = []
    for eid in args.engines:
        results.append(
            run_benchmark_for_engine(
                eid,  # type: ignore[arg-type]
                token_budget=args.budget,
                live_llm_url=args.live_llm,
                live_llm_model=args.model,
            )
        )

    print(f"\n=== PRISM MEMORY BENCHMARK (65 Turns, Strict Budget = {args.budget} tokens) ===\n")
    print(format_markdown_table(results))
    print(f"\nTotal benchmark wall-time: {time.perf_counter() - t_start:.2f}s")

    if args.json_out:
        args.json_out.write_text(json.dumps([asdict(r) for r in results], indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Saved JSON report to {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
