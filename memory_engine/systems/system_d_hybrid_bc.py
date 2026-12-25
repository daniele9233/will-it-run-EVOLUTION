"""Sistema D+ — Hybrid B+C Memory System with Neural Embeddings, Cross-Encoder Reranking & Reflection.

Evolution of Sistema D (`hybrid_bc`) into full Local State-of-the-Art (`D+`):
  1. Cross-Session Project Scope (handled seamlessly via shared project `scope_id`).
  2. Multilingual Neural Dense Embeddings (`multilingual-e5-small` INT8 ONNX, 0 MB VRAM)
     fused with SQLite FTS5 BM25F (exact technical identifiers) and Ebbinghaus ACT-R decay.
  3. Multilingual Cross-Encoder Reranker (`jina-reranker-v2-base-multilingual` INT8 ONNX)
     over the top-15 fused candidates using batch-relative + calibrated probability scoring
     for zero-word-overlap IT/EN paraphrase recall AND noise rejection.
  4. Active Graph Memory (Weighted PPR + Multi-Hop Bridge Paths + Bidirectional Graphify UI).
  5. Confidence-Gated Adaptive Query Router preserving compact Block 3 token budgets and
     high KV-Cache Prefix Hit Rates even across 128K-token ultra-long workloads.
"""

from __future__ import annotations

import re
import time
from typing import Any

from ..base import BaseMemorySystem
from ..embeddings import detect_temporal_intent, extract_identifiers, strip_accents
from ..extractor import ExtractionResult
from ..neural import LocalReranker
from ..types import (
    ActiveTaskState,
    ConsolidationReport,
    EngineId,
    IngestReport,
    MemoryContextBundle,
    RetrievedItemTrace,
    Role,
)
from .system_b_hybrid import HybridEpisodicSemanticSystem
from .system_c_graph import ActiveGraphMemorySystem

_NEEDLE_QUERY_HINTS = re.compile(
    r"\b(?:errore|error|bug|codice|funzione|function|file|patch|crash|eccezione|exception|stack|simbolo|riga|line|log|kv\s*cache|64k|coordinate|raggio|materiale|costante|soglia|memory\s+leak|ram)\b",
    re.IGNORECASE,
)
_RELATIONAL_QUERY_HINTS = re.compile(
    r"\b(?:dipend|catena|colleg|nodo|gira\s+su|ospitat|usa|utilizz|architett|relazion|chain|depends|connect|runs\s+on|graph|grafo|percorso|path|illumina|meccanismo)\b",
    re.IGNORECASE,
)


class HybridBCMemorySystem(BaseMemorySystem):
    """Sistema D+: Neural + BM25F + Cross-Encoder Reranker + Active Graph PPR + Graphify Sync."""

    engine_id: EngineId = "hybrid_bc"

    def __init__(
        self,
        *,
        system_b: HybridEpisodicSemanticSystem | None = None,
        system_c: ActiveGraphMemorySystem | None = None,
        reranker: LocalReranker | None = None,
        rerank_top_k: int = 10,
        min_hybrid_score: float = 0.42,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        shared = dict(
            session_id=self.session_id,
            storage=self.storage,
            embedder=self.embedder,
            extractor=self.extractor,
            task_manager=self.task_manager,
            budget_manager=self.budget_manager,
        )
        self.sys_b = system_b or HybridEpisodicSemanticSystem(**shared)
        self.sys_c = system_c or ActiveGraphMemorySystem(**shared)
        self.reranker = reranker
        self.rerank_top_k = max(5, min(24, rerank_top_k))
        self.min_hybrid_score = min_hybrid_score

    def ingest(
        self,
        turn_id: int,
        role: Role,
        content: str,
        metadata: dict[str, Any] | None = None,
    ) -> IngestReport:
        t0 = time.perf_counter()
        rep_b = self.sys_b.ingest(turn_id, role, content, metadata)
        c_meta = {**(metadata or {}), "_skip_task_state": True}
        rep_c = self.sys_c.ingest(turn_id, role, content, c_meta)
        self._indexed_up_to_turn = max(self._indexed_up_to_turn, turn_id)
        return IngestReport(
            session_id=self.session_id,
            turn_id=turn_id,
            role=role,
            engine_id=self.engine_id,
            tokens_ingested=rep_b.tokens_ingested,
            items_added=rep_b.items_added + rep_c.items_added,
            items_superseded=rep_b.items_superseded + rep_c.items_superseded,
            entities_upserted=rep_c.entities_upserted,
            edges_upserted=rep_c.edges_upserted,
            edges_superseded=rep_c.edges_superseded,
            task_state_changed=rep_b.task_state_changed or rep_c.task_state_changed,
            state_epoch=max(rep_b.state_epoch, rep_c.state_epoch),
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    def apply_reflection_enrichment(self, turn_id: int, ext: ExtractionResult) -> dict[str, int]:
        """Propagate LLM-reflected implicit knowledge into both Hybrid RAG (B) and Graphify (C)."""
        f_add, f_sup = self.sys_b.apply_reflection_enrichment(turn_id, ext)
        e_add, e_sup = self.sys_c.apply_reflection_enrichment(turn_id, ext)
        return {
            "facts_added": f_add,
            "triples_added": e_add,
            "conflicts_resolved": f_sup + e_sup,
        }

    def _classify_route(self, query: str) -> tuple[str, float, float]:
        """Adaptive router returning (route_label, graph_share, hybrid_share)."""
        has_ident = bool(extract_identifiers(query))
        needle_hit = bool(_NEEDLE_QUERY_HINTS.search(query))
        rel_hit = bool(_RELATIONAL_QUERY_HINTS.search(query))
        if (has_ident or needle_hit) and not rel_hit:
            return "needle_priority", 0.35, 0.65
        if rel_hit and not (has_ident or needle_hit):
            return "graph_priority", 0.65, 0.35
        return "balanced", 0.48, 0.52

    def retrieve(
        self,
        query: str,
        active_task_state: ActiveTaskState,
        token_budget: int,
        *,
        current_turn_id: int | None = None,
    ) -> MemoryContextBundle:
        t0 = time.perf_counter()
        temporal_mode = detect_temporal_intent(query)
        turn_ref = current_turn_id if current_turn_id is not None else self.storage.max_turn_id(self.session_id) + 1

        # 1. Canonical ACTIVE_TASK_STATE in Block 1 (stable KV-Cache prefix)
        task_cap = min(320, max(120, int(token_budget * 0.27)))
        task_text, task_tokens = self.task_manager.render_within_budget(active_task_state, task_cap)
        retrieved_cap = max(96, token_budget - task_tokens)

        route, graph_share, hybrid_share = self._classify_route(query)
        graph_budget = max(96, int(retrieved_cap * graph_share))
        # Pull a slightly wider pool from System B (up to 15 candidates) so Cross-Encoder Reranker has full recall!
        hybrid_pool_budget = max(480, int(retrieved_cap * max(0.85, hybrid_share * 1.45)))

        # 2. Run Active Graph Memory (System C) -> multi-hop chains + Graphify activation
        c_bundle = self.sys_c.retrieve(
            query=query,
            active_task_state=active_task_state,
            token_budget=task_tokens + graph_budget + 80,
            current_turn_id=turn_ref,
        )

        # 3. Run Hybrid Episodic-Semantic Memory (System B) with deferred ACT-R reinforcement
        #    (prevents un-reranked distractors from snowballing in access_count!)
        b_bundle = self.sys_b.retrieve(
            query=query,
            active_task_state=active_task_state,
            token_budget=task_tokens + hybrid_pool_budget,
            current_turn_id=turn_ref,
            reinforce_access=False,
        )

        # 4. Extract candidate lines from C and B
        c_lines = [
            ln.strip()
            for ln in c_bundle.retrieved_memory_text.splitlines()
            if ln.strip() and not ln.strip().startswith("[ACTIVE_GRAPH_MEMORY]") and not ln.strip().startswith("[/ACTIVE_GRAPH_MEMORY]")
        ]
        b_lines_raw = [
            ln.strip()
            for ln in b_bundle.retrieved_memory_text.splitlines()
            if ln.strip() and not ln.strip().startswith("[HYBRID_MEMORY_RECALL]") and not ln.strip().startswith("[/HYBRID_MEMORY_RECALL]")
        ]

        b_pairs: list[tuple[str, RetrievedItemTrace]] = []
        for idx, tr in enumerate(b_bundle.retrieved_items):
            if idx < len(b_lines_raw):
                b_pairs.append((b_lines_raw[idx], tr))

        # 5. Cross-Encoder Neural Reranking on top-K candidates from System B (Sistema D+ killer upgrade!)
        #    Adaptive fast-path: skip CPU cross-encoder ONLY when a single-part query already hit an
        #    unambiguous exact technical identifier (bm25_rank=1 + dense_cos>=0.42).
        reranker_ms = 0.0
        reranker_used = False
        is_compound_query = query.count("?") > 1 or "," in query or len(query) > 95
        top_exact_hit = bool(
            b_pairs
            and not is_compound_query
            and b_pairs[0][1].components.get("exact_ident_boost", 0.0) > 0.0
            and b_pairs[0][1].components.get("bm25_rank", 0.0) == 1.0
            and b_pairs[0][1].components.get("dense_cos", 0.0) >= 0.42
        )
        if self.reranker is not None and len(b_pairs) >= 2 and not top_exact_hit:
            tr0 = time.perf_counter()
            top_slice = b_pairs[: self.rerank_top_k]
            passages = [
                re.sub(r"^-\s*\[[^\]]+\]\s*", "", ln).strip()
                for ln, _ in top_slice
            ]
            try:
                probs = self.reranker.score_pairs(query, passages)
                reranker_used = True
                p_min = min(probs) if probs else 0.0
                p_max = max(probs) if probs else 1.0
                span = max(1e-6, p_max - p_min)
                reranked: list[tuple[float, str, RetrievedItemTrace]] = []
                for (ln, tr), prob in zip(top_slice, probs):
                    rel_prob = (prob - p_min) / span if span > 0.005 else prob
                    rr_signal = 0.65 * rel_prob + 0.35 * prob
                    ident_bonus = tr.components.get("exact_ident_boost", 0.0)
                    pre_score = tr.score
                    # Blend cross-encoder precision with RRF/Ebbinghaus + exact identifier protection
                    blended = 0.54 * rr_signal + 0.36 * min(1.0, pre_score) + ident_bonus
                    tr.components["pre_rerank_score"] = round(pre_score, 4)
                    tr.components["rerank_prob"] = round(prob, 4)
                    tr.components["rerank_rel"] = round(rel_prob, 4)
                    tr.score = round(blended, 4)
                    reranked.append((blended, ln, tr))
                reranked.sort(key=lambda item: item[0], reverse=True)
                b_pairs = [(ln, tr) for _, ln, tr in reranked]
            except Exception:
                reranker_used = False
            reranker_ms = round((time.perf_counter() - tr0) * 1000.0, 2)

        # 6. Confidence-Gated Filtering & Cross-Channel Deduplication
        b_gated: list[tuple[str, RetrievedItemTrace]] = []
        for rank_i, (ln, tr) in enumerate(b_pairs):
            has_exact_boost = tr.components.get("exact_ident_boost", 0.0) > 0.0
            bm25_r = tr.components.get("bm25_rank", 0)
            dense_c = tr.components.get("dense_cos", 0.0)
            pre_score = tr.components.get("pre_rerank_score", tr.score)
            has_bm25_top = 0 < bm25_r <= 5
            has_dense_hit = dense_c >= 0.24
            # Protect strong bi-encoder/BM25 sub-clause hits inside multi-question compound queries!
            has_compound_subhit = is_compound_query and (
                (0 < bm25_r <= 4 and dense_c >= 0.36)
                or (dense_c >= 0.46 and pre_score >= 0.55)
            )
            has_rerank_top = reranker_used and (
                tr.components.get("rerank_rel", 0.0) >= 0.35
                or tr.components.get("rerank_prob", 0.0) >= 0.15
                or rank_i < 2
            )
            if (
                has_exact_boost
                or has_rerank_top
                or has_compound_subhit
                or temporal_mode == "historical"
                or (tr.score >= self.min_hybrid_score and (has_bm25_top or has_dense_hit))
            ):
                b_gated.append((ln, tr))

        merged_lines: list[str] = []
        merged_traces: list[RetrievedItemTrace] = []
        covered_signatures: set[str] = set()

        def norm_sig(text: str) -> str:
            return re.sub(r"[^a-z0-9]+", " ", strip_accents(text.lower())).strip()

        def push_c() -> None:
            for idx, ln in enumerate(c_lines):
                sig = norm_sig(ln)
                if sig in covered_signatures:
                    continue
                covered_signatures.add(sig)
                merged_lines.append(ln)
                if idx < len(c_bundle.retrieved_items):
                    merged_traces.append(c_bundle.retrieved_items[idx])

        def push_b(limit: int = 8) -> None:
            added = 0
            for ln, tr in b_gated:
                if added >= limit:
                    break
                preview_sig = norm_sig(tr.preview)
                if any(preview_sig and preview_sig in cs for cs in covered_signatures):
                    continue
                covered_signatures.add(preview_sig)
                merged_lines.append(ln)
                merged_traces.append(tr)
                added += 1

        if route == "needle_priority":
            push_b(limit=7)
            push_c()
        elif route == "graph_priority":
            push_c()
            push_b(limit=7 if is_compound_query else 5)
        else:
            # In balanced mode, place top-2 neural reranked hits first if reranker fired strongly, then graph chains!
            if reranker_used and b_gated and b_gated[0][1].components.get("rerank_rel", 0.0) >= 0.85:
                push_b(limit=2)
                push_c()
                push_b(limit=6 if is_compound_query else 5)
            else:
                push_c()
                push_b(limit=7 if is_compound_query else 6)

        retrieved_text, retrieved_tokens, kept_idx = self.budget_manager.pack_lines(
            "[HYBRID_BC_MEMORY] T1, T2… è l'ordine nel tempo: se due ricordi si contraddicono, vale quello con il numero T più alto.",
            merged_lines,
            retrieved_cap,
            footer="[/HYBRID_BC_MEMORY]",
        )
        final_traces = [merged_traces[i] for i in kept_idx if i < len(merged_traces)]

        # Deferred high-confidence ACT-R reinforcement ONLY on verified injected System B items!
        reinforced_b_ids: list[int] = []
        for tr in final_traces:
            if not tr.item_id.startswith("mem:"):
                continue
            high_conf = (
                tr.components.get("exact_ident_boost", 0.0) > 0.0
                or tr.components.get("rerank_rel", 0.0) >= 0.55
                or tr.components.get("rerank_prob", 0.0) >= 0.12
                or (not reranker_used and tr.score >= 0.55)
            )
            if high_conf:
                try:
                    reinforced_b_ids.append(int(tr.item_id[4:]))
                except ValueError:
                    pass
        if reinforced_b_ids:
            self.sys_b.reinforce_items(reinforced_b_ids, turn_ref)

        graph_event = c_bundle.graph_activation
        if graph_event is not None:
            graph_event.engine_id = self.engine_id

        combined = "\n\n".join(p for p in (task_text, retrieved_text) if p)
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        return MemoryContextBundle(
            engine_id=self.engine_id,
            session_id=self.session_id,
            query=query,
            core_memory_text="",
            task_state_text=task_text,
            retrieved_memory_text=retrieved_text,
            formatted_prompt_block=combined,
            state_epoch=active_task_state.state_epoch,
            tokens_used=task_tokens + retrieved_tokens,
            core_tokens=0,
            task_state_tokens=task_tokens,
            retrieved_tokens=retrieved_tokens,
            token_budget=token_budget,
            latency_ms=latency_ms,
            temporal_mode=temporal_mode,
            retrieved_items=final_traces,
            graph_activation=graph_event,
            debug_meta={
                "route": route,
                "neural_embedder": getattr(self.embedder, "model_name", type(self.embedder).__name__),
                "reranker_used": reranker_used,
                "reranker_model": getattr(self.reranker, "model_name", None) if reranker_used else None,
                "reranker_ms": reranker_ms,
                "graph_candidates": len(c_lines),
                "hybrid_gated_candidates": len(b_gated),
                "hybrid_raw_candidates": len(b_lines_raw),
            },
        )

    def consolidate(self) -> ConsolidationReport:
        t0 = time.perf_counter()
        rb = self.sys_b.consolidate()
        rc = self.sys_c.consolidate()
        return ConsolidationReport(
            engine_id=self.engine_id,
            session_id=self.session_id,
            items_processed=rb.items_processed + rc.items_processed,
            semantic_facts_created=rb.semantic_facts_created,
            conflicts_resolved=rb.conflicts_resolved + rc.conflicts_resolved,
            duplicates_merged=rb.duplicates_merged + rc.duplicates_merged,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            notes=rb.notes + rc.notes,
        )

    def inspect_state(self) -> dict[str, Any]:
        return {
            "engine": self.engine_id,
            "neural_embedder": getattr(self.embedder, "model_name", type(self.embedder).__name__),
            "reranker": getattr(self.reranker, "model_name", None) if self.reranker else None,
            "system_b": self.sys_b.inspect_state(),
            "system_c": self.sys_c.inspect_state(),
        }
