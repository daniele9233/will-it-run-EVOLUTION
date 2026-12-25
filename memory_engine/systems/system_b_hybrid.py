"""Sistema B — Hybrid Episodic-Semantic Memory with Ebbinghaus ACT-R Cognitive Decay.

Key mechanisms:
  1. Hybrid Retrieval:
       - Dense local 384-dim cosine similarity (NumPy contiguous matrix)
       - Sparse lexical BM25F via SQLite FTS5 (2.5x weight on exact technical identifiers)
       - Fused with Reciprocal Rank Fusion (RRF, k=60)
  2. Ebbinghaus + ACT-R Cognitive Scoring:
       Score = alpha * Relevance_RRF + beta * RecencyDecay + gamma * Importance + delta * AccessReinforcement
       where RecencyDecay = exp(-delta_t / S) and Stability S increases logarithmically
       with access_count (spaced-repetition reinforcement, never hard-deleting old memories).
  3. Episodic -> Semantic Consolidation & State Superseding:
       Extracts atomic semantic facts from episodic turns, detects contradictions via
       canonical `fact_key` + semantic similarity, and marks superseded records with
       `invalidated_at`, `invalidated_turn`, and `superseded_by`.
"""

from __future__ import annotations

import hashlib
import math
import re
import threading
import time
from typing import Any

import numpy as np

from ..base import BaseMemorySystem
from ..embeddings import (
    batch_cosine,
    blob_to_vec,
    calibrate_cosine,
    cosine_sim,
    detect_temporal_intent,
    embed_query_text,
    strip_accents,
    vec_to_blob,
)
from ..extractor import ExtractionResult
from ..storage import build_safe_fts_query
from ..task_state import build_stale_slot_pairs, strip_stale_sentences
from ..types import (
    ActiveTaskState,
    ConsolidationReport,
    EngineId,
    IngestReport,
    MemoryContextBundle,
    RetrievedItemTrace,
    Role,
)


class HybridEpisodicSemanticSystem(BaseMemorySystem):
    """Sistema B: Hybrid BM25 + Dense RRF + Ebbinghaus Decay + Episodic->Semantic Reflection."""

    engine_id: EngineId = "system_b"

    def __init__(
        self,
        *,
        alpha_relevance: float = 0.55,
        beta_recency: float = 0.18,
        gamma_importance: float = 0.17,
        delta_reinforcement: float = 0.10,
        base_stability_turns: float = 22.0,
        stability_lambda: float = 0.85,
        rrf_k: int = 20,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.alpha = alpha_relevance
        self.beta = beta_recency
        self.gamma = gamma_importance
        self.delta = delta_reinforcement
        self.base_stability = base_stability_turns
        self.stability_lambda = stability_lambda
        self.rrf_k = rrf_k
        self._vec_cache_lock = threading.Lock()
        self._vec_cache: dict[str, tuple[tuple[int, int, int], list[int], np.ndarray]] = {}

    def _get_vector_index(self, include_sup: bool) -> tuple[list[int], np.ndarray]:
        """Return cached contiguous float32 matrix of embeddings, validated O(1) against SQLite."""
        mode = "all" if include_sup else "active"
        with self.storage.lock:
            sig_row = self.storage.conn.execute(
                """
                SELECT COUNT(*) AS cnt,
                       COALESCE(MAX(id), 0) AS max_id,
                       COALESCE(SUM(CASE WHEN status = 'superseded' THEN 1 ELSE 0 END), 0) AS sup_cnt
                FROM memory_items
                WHERE session_id = ?
                """,
                (self.session_id,),
            ).fetchone()
            sig = (int(sig_row["cnt"]), int(sig_row["max_id"]), int(sig_row["sup_cnt"]))
            with self._vec_cache_lock:
                cached = self._vec_cache.get(mode)
                if cached is not None and cached[0] == sig:
                    return cached[1], cached[2]

            status_clause = "" if include_sup else "AND status = 'active'"
            rows = self.storage.conn.execute(
                f"SELECT id, embedding FROM memory_items WHERE session_id = ? {status_clause} ORDER BY id ASC",
                (self.session_id,),
            ).fetchall()

        if not rows:
            empty = np.zeros((0, self.embedder.dim), dtype=np.float32)
            with self._vec_cache_lock:
                self._vec_cache[mode] = (sig, [], empty)
            return [], empty

        ids = [int(r["id"]) for r in rows]
        mat = np.vstack([blob_to_vec(r["embedding"]) for r in rows]).astype(np.float32, copy=False)
        with self._vec_cache_lock:
            self._vec_cache[mode] = (sig, ids, mat)
        return ids, mat

    def reinforce_items(self, item_ids: list[int], turn_ref: int) -> None:
        """Apply ACT-R spaced-repetition reinforcement to verified injected memory IDs."""
        if not item_ids:
            return
        now = time.time()
        with self.storage.lock:
            self.storage.conn.executemany(
                """
                UPDATE memory_items
                SET access_count = access_count + 1, last_accessed_turn = ?, last_accessed_at = ?
                WHERE id = ?
                """,
                [(turn_ref, now, iid) for iid in item_ids],
            )
            self.storage.conn.commit()

    def _constraint_key(self, text: str) -> str:
        """Same constraint, same key, in every run. Keys of older versions changed at every start: the matching ones are renamed."""

        def key(value: str) -> str:
            normal = re.sub(r"\s+", " ", strip_accents(value.lower())).strip(" .;,")
            return f"constraint:{hashlib.blake2b(normal.encode('utf-8'), digest_size=8).hexdigest()}"

        wanted = key(text)
        with self.storage.lock:
            rows = self.storage.conn.execute(
                "SELECT id, content FROM memory_items WHERE session_id = ? AND status = 'active' AND fact_key LIKE 'constraint:%' AND fact_key != ?",
                (self.session_id, wanted),
            ).fetchall()
            for row in rows:
                if key(str(row["content"]).removeprefix("Constraint: ")) == wanted:
                    self.storage.conn.execute("UPDATE memory_items SET fact_key = ? WHERE id = ?", (wanted, row["id"]))
        return wanted

    def _insert_memory_item(
        self,
        *,
        memory_type: str,
        content: str,
        turn_id: int,
        importance: float,
        confidence: float = 0.88,
        fact_key: str | None = None,
        replaces_value: str | None = None,
        identifiers: list[str] | None = None,
        consolidated: int = 0,
        precomputed_vec: np.ndarray | None = None,
    ) -> tuple[int, int]:
        """Insert episodic/semantic item, index in FTS5, and supersede conflicting active facts."""
        now = time.time()
        clean = content.strip()
        ident_str = " ".join(identifiers or [])
        if precomputed_vec is not None:
            vec = precomputed_vec
        else:
            self.embedder.observe_document(clean)
            vec = self.embedder.embed(f"{clean} {ident_str}".strip())
        blob = vec_to_blob(vec)
        superseded = 0

        with self.storage.lock:
            cur = self.storage.conn.execute(
                """
                INSERT INTO memory_items (
                    session_id, memory_type, fact_key, content, identifiers,
                    importance, confidence, access_count, last_accessed_turn, last_accessed_at,
                    source_turn_id, consolidated, status, created_at, valid_from, valid_from_turn,
                    invalidated_at, invalidated_turn, superseded_by, embedding
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, 'active', ?, ?, ?, NULL, NULL, NULL, ?)
                """,
                (
                    self.session_id,
                    memory_type,
                    fact_key,
                    clean,
                    ident_str,
                    importance,
                    confidence,
                    turn_id,
                    now,
                    turn_id,
                    consolidated,
                    now,
                    now,
                    turn_id,
                    blob,
                ),
            )
            new_id = int(cur.lastrowid)
            self.storage.conn.execute(
                "INSERT INTO memory_fts (content, identifiers, fact_key, session_id, item_id) VALUES (?, ?, ?, ?, ?)",
                (clean, ident_str, fact_key or "", self.session_id, new_id),
            )

            # Deterministic + Transitive Value-Chain State Superseding
            if memory_type == "semantic":
                if fact_key:
                    res = self.storage.conn.execute(
                        """
                        UPDATE memory_items
                        SET status = 'superseded', invalidated_at = ?, invalidated_turn = ?, superseded_by = ?
                        WHERE session_id = ? AND fact_key = ? AND status = 'active' AND id != ?
                        """,
                        (now, turn_id, new_id, self.session_id, fact_key, new_id),
                    )
                    superseded += res.rowcount
                if replaces_value:
                    rep_pat = f"% {replaces_value}%"
                    res2 = self.storage.conn.execute(
                        """
                        UPDATE memory_items
                        SET status = 'superseded', invalidated_at = ?, invalidated_turn = ?, superseded_by = ?
                        WHERE session_id = ? AND memory_type = 'semantic' AND status = 'active' AND id != ?
                          AND (content LIKE ? COLLATE NOCASE)
                        """,
                        (now, turn_id, new_id, self.session_id, new_id, rep_pat),
                    )
                    superseded += res2.rowcount
            self.storage.conn.commit()
        return new_id, superseded

    def ingest(
        self,
        turn_id: int,
        role: Role,
        content: str,
        metadata: dict[str, Any] | None = None,
    ) -> IngestReport:
        t0 = time.perf_counter()
        self.storage.ensure_session(self.session_id)
        ext = self.extractor.extract(content, role=role)
        if role == "assistant":
            self.task_manager.keep_settled(self.task_manager.load(self.session_id), ext)
        toks = self.budget_manager.counter.count(content)

        # 1. Update canonical ACTIVE_TASK_STATE
        _, state_changed, epoch = self.task_manager.apply_extraction(
            self.session_id, turn_id, ext, role=role
        )

        items_added = 0
        items_superseded = 0

        # 2. Store Episodic turn (prose-compact when large code blocks are chunked separately!)
        if ext.code_chunks:
            prose_preview = re.sub(r"```[\s\S]*?```", "[code]", content).strip()
            if prose_preview:
                self._insert_memory_item(
                    memory_type="episodic",
                    content=f"[T{turn_id} {role}] {prose_preview[:480]}",
                    turn_id=turn_id,
                    importance=ext.importance,
                    confidence=0.90,
                    identifiers=ext.modified_files + ext.identifiers[:12],
                    consolidated=1,
                )
                items_added += 1
            # Code-Aware Function-Level Chunk Indexing with single batched ONNX forward pass!
            chunk_specs: list[tuple[str, list[str]]] = []
            embed_inputs: list[str] = []
            for ch in ext.code_chunks:
                loc = f"{ch.file_path} :: {ch.symbol}" if ch.file_path else ch.symbol
                chunk_text = f"[CODE T{turn_id} {loc}] " + " | ".join(ln.strip() for ln in ch.body.splitlines() if ln.strip())
                chunk_idents = list(dict.fromkeys(([ch.file_path] if ch.file_path else []) + ch.identifiers))
                chunk_specs.append((chunk_text, chunk_idents))
                embed_inputs.append(f"{chunk_text} {' '.join(chunk_idents)}".strip())
            if embed_inputs:
                batch_vecs = self.embedder.embed_batch(embed_inputs)
                for (chunk_text, chunk_idents), vec in zip(chunk_specs, batch_vecs):
                    self._insert_memory_item(
                        memory_type="semantic",
                        content=chunk_text,
                        turn_id=turn_id,
                        importance=min(0.88, max(0.58, ext.importance)),
                        confidence=0.90,
                        identifiers=chunk_idents,
                        consolidated=1,
                        precomputed_vec=vec,
                    )
                    items_added += 1
        else:
            self._insert_memory_item(
                memory_type="episodic",
                content=f"[T{turn_id} {role}] {content.strip()}",
                turn_id=turn_id,
                importance=ext.importance,
                confidence=0.90,
                identifiers=ext.identifiers + ext.modified_files,
                consolidated=0,
            )
            items_added += 1

        # 3. Immediate Semantic facts for high-confidence decisions (guarantees instant superseding)
        for dec in ext.decisions:
            fact_text = f"Decision [{dec.fact_key}]: {dec.subject} {dec.predicate} {dec.value}"
            if dec.replaces_value:
                fact_text += f" (supersedes {dec.replaces_value})"
            _, sup = self._insert_memory_item(
                memory_type="semantic",
                content=fact_text,
                turn_id=turn_id,
                importance=max(0.82, ext.importance),
                confidence=dec.confidence,
                fact_key=dec.fact_key,
                replaces_value=dec.replaces_value,
                identifiers=ext.identifiers,
                consolidated=1,
            )
            items_added += 1
            items_superseded += sup

        for c in ext.constraints:
            if c.action == "add":
                ck = self._constraint_key(c.text)
                _, sup = self._insert_memory_item(
                    memory_type="semantic",
                    content=f"Constraint: {c.text}",
                    turn_id=turn_id,
                    importance=0.90,
                    confidence=0.92,
                    fact_key=ck,
                    identifiers=ext.identifiers,
                    consolidated=1,
                )
                items_added += 1
                items_superseded += sup

        for tr in ext.triples:
            fk = f"rel:{strip_accents(tr.source.lower())}:{tr.relation.lower()}" if tr.is_functional else None
            _, sup = self._insert_memory_item(
                memory_type="semantic",
                content=f"Fact: {tr.source} {tr.relation} {tr.target}",
                turn_id=turn_id,
                importance=max(0.75, ext.importance),
                confidence=tr.confidence,
                fact_key=fk,
                identifiers=ext.identifiers,
                consolidated=1,
            )
            items_added += 1
            items_superseded += sup

        self._indexed_up_to_turn = max(self._indexed_up_to_turn, turn_id)

        return IngestReport(
            session_id=self.session_id,
            turn_id=turn_id,
            role=role,
            engine_id=self.engine_id,
            tokens_ingested=toks,
            items_added=items_added,
            items_superseded=items_superseded,
            task_state_changed=state_changed,
            state_epoch=epoch,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    def _compute_cognitive_score(
        self,
        *,
        rrf_norm: float,
        dense_cal: float = 0.0,
        delta_turns: int,
        importance: float,
        access_count: int,
        memory_type: str,
    ) -> tuple[float, dict[str, float]]:
        stability = self.base_stability * (1.0 + self.stability_lambda * math.log1p(access_count)) * (1.0 + 0.5 * importance)
        recency = math.exp(-max(0, delta_turns) / max(1.0, stability))
        reinforcement = 1.0 - math.exp(-access_count / 5.0)
        # Blend sharper RRF rank with calibrated dense cosine without penalizing pure BM25 #1 hits
        # when using non-neural fallback embedders, and modulate decay/reinforcement by relevance.
        if dense_cal > 0.0:
            relevance = min(1.0, max(0.85 * rrf_norm, 0.65 * rrf_norm + 0.35 * dense_cal))
        else:
            relevance = rrf_norm
        rel_gate = 0.30 + 0.70 * relevance
        base_score = (
            self.alpha * relevance
            + rel_gate * (self.beta * recency + self.delta * reinforcement)
            + self.gamma * importance
        )
        # Prefer consolidated semantic facts slightly over verbose episodic logs
        sem_bonus = 0.08 if memory_type == "semantic" else 0.0
        final = base_score + sem_bonus
        return final, {
            "rrf": round(rrf_norm, 4),
            "relevance": round(relevance, 4),
            "recency": round(recency, 4),
            "importance": round(importance, 4),
            "reinforcement": round(reinforcement, 4),
            "semantic_bonus": sem_bonus,
        }

    def retrieve(
        self,
        query: str,
        active_task_state: ActiveTaskState,
        token_budget: int,
        *,
        current_turn_id: int | None = None,
        reinforce_access: bool = True,
    ) -> MemoryContextBundle:
        t0 = time.perf_counter()
        temporal_mode = detect_temporal_intent(query)
        include_sup = temporal_mode == "historical"
        turn_ref = current_turn_id if current_turn_id is not None else self.storage.max_turn_id(self.session_id) + 1

        # Reserve compact Task Anchor budget and give maximum room to Hybrid Retrieved memories
        task_cap = min(280, max(120, int(token_budget * 0.28)))
        task_text, task_tokens = self.task_manager.render_within_budget(active_task_state, task_cap)
        retrieved_cap = max(96, token_budget - task_tokens)

        # 1. Dense Vector Ranking via O(1)-validated contiguous float32 cache (no per-query BLOB decode!)
        ids, mat = self._get_vector_index(include_sup)
        if not ids:
            return MemoryContextBundle(
                engine_id=self.engine_id,
                session_id=self.session_id,
                query=query,
                task_state_text=task_text,
                retrieved_memory_text="",
                formatted_prompt_block=task_text,
                state_epoch=active_task_state.state_epoch,
                tokens_used=task_tokens,
                task_state_tokens=task_tokens,
                token_budget=token_budget,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                temporal_mode=temporal_mode,
            )

        id_to_pos = {iid: idx for idx, iid in enumerate(ids)}
        q_vec = embed_query_text(self.embedder, query)
        sims = batch_cosine(q_vec, mat)
        top_dense_n = min(len(ids), 48)
        if len(ids) > top_dense_n:
            part = np.argpartition(-sims, top_dense_n - 1)[:top_dense_n]
            dense_order = part[np.argsort(-sims[part])]
        else:
            dense_order = np.argsort(-sims)

        dense_rank: dict[int, int] = {}
        dense_sim_map: dict[int, float] = {}
        for rank_idx, pos in enumerate(dense_order, 1):
            p = int(pos)
            iid = ids[p]
            cal_sim = calibrate_cosine(float(sims[p]), self.embedder)
            dense_sim_map[iid] = cal_sim
            if cal_sim > 0.05 or rank_idx <= 25:
                dense_rank[iid] = rank_idx

        # 2. Sparse BM25F Ranking via SQLite FTS5
        bm25_rank: dict[int, int] = {}
        fts_q = build_safe_fts_query(query)
        if fts_q:
            with self.storage.lock:
                try:
                    fts_rows = self.storage.conn.execute(
                        """
                        SELECT item_id, bm25(memory_fts, 1.0, 2.5, 1.5) AS rank_score
                        FROM memory_fts
                        WHERE memory_fts MATCH ? AND session_id = ?
                        ORDER BY rank_score ASC
                        LIMIT 40
                        """,
                        (fts_q, self.session_id),
                    ).fetchall()
                except Exception:
                    fts_rows = []
            pos_idx = 1
            for fr in fts_rows:
                iid = int(fr["item_id"])
                if iid in id_to_pos:
                    bm25_rank[iid] = pos_idx
                    pos_idx += 1

        # Selective SQLite load (content/metadata ONLY for top candidates + active slotted facts, no BLOBs!)
        cand_id_list = list(set(dense_rank.keys()) | set(bm25_rank.keys()))
        row_by_id: dict[int, Any] = {}
        with self.storage.lock:
            if cand_id_list:
                placeholders = ",".join("?" for _ in cand_id_list)
                cand_rows = self.storage.conn.execute(
                    f"""
                    SELECT id, memory_type, fact_key, content, identifiers,
                           importance, confidence, access_count, last_accessed_turn, source_turn_id, status
                    FROM memory_items
                    WHERE session_id = ? AND id IN ({placeholders})
                    """,
                    (self.session_id, *cand_id_list),
                ).fetchall()
                for r in cand_rows:
                    row_by_id[int(r["id"])] = r
            slot_rows = self.storage.conn.execute(
                """
                SELECT id, memory_type, fact_key, content, identifiers,
                       importance, confidence, access_count, last_accessed_turn, source_turn_id, status
                FROM memory_items
                WHERE session_id = ? AND memory_type = 'semantic' AND status = 'active' AND fact_key IS NOT NULL
                """,
                (self.session_id,),
            ).fetchall()
            for r in slot_rows:
                row_by_id[int(r["id"])] = r

        # 3. Reciprocal Rank Fusion (RRF) + Cognitive Scoring + Surgical Stale Sentence Stripping
        stale_slot_pairs = build_stale_slot_pairs(active_task_state)
        max_rrf = (1.0 / (self.rrf_k + 1)) * 2.0
        q_idents = {tok.lower() for tok in re.findall(r"\b(?:[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+|0x[0-9a-fA-F]+)\b", query)}

        scored_entries: list[tuple[float, int, str, dict[str, float]]] = []
        for iid, row in row_by_id.items():
            raw_content = str(row["content"])
            display_content = raw_content

            # Surgical per-slot anti-leakage guard: strip ONLY sentences mentioning a superseded
            # slot value without its replacement (preserving unrelated active facts in the same turn!).
            # A rule naming the old choice stays in ACTIVE_TASK_STATE, where it is brought up to date.
            keyed_fact = row["memory_type"] == "semantic" and row["fact_key"] and not row["fact_key"].startswith("constraint:")
            if not include_sup and stale_slot_pairs and not keyed_fact:
                cleaned = strip_stale_sentences(raw_content, stale_slot_pairs)
                if cleaned is None:
                    continue
                display_content = cleaned

            low_content = display_content.lower()
            cal_dense = dense_sim_map.get(iid)
            if cal_dense is None and iid in id_to_pos:
                cal_dense = calibrate_cosine(float(sims[id_to_pos[iid]]), self.embedder)
                dense_sim_map[iid] = cal_dense
            cal_dense = cal_dense or 0.0

            rrf_raw = 0.0
            if iid in dense_rank:
                rrf_raw += 1.0 / (self.rrf_k + dense_rank[iid])
            if iid in bm25_rank:
                rrf_raw += 1.0 / (self.rrf_k + bm25_rank[iid])
            rrf_norm = min(1.0, rrf_raw / max_rrf)

            # Exact technical identifier match boost (protects error codes / function names)
            ident_boost = 0.0
            if q_idents:
                row_idents = str(row["identifiers"]).lower()
                if any(qi in row_idents or qi in low_content for qi in q_idents):
                    ident_boost = 0.25

            delta_t = max(0, turn_ref - int(row["last_accessed_turn"]))
            cog_score, comps = self._compute_cognitive_score(
                rrf_norm=rrf_norm,
                dense_cal=cal_dense,
                delta_turns=delta_t,
                importance=float(row["importance"]),
                access_count=int(row["access_count"]),
                memory_type=str(row["memory_type"]),
            )
            final_score = cog_score + ident_boost
            comps["dense_cos"] = round(cal_dense, 4)
            comps["bm25_rank"] = float(bm25_rank.get(iid, 0))
            if ident_boost:
                comps["exact_ident_boost"] = ident_boost
            scored_entries.append((final_score, iid, display_content, comps))

        scored_entries.sort(key=lambda item: item[0], reverse=True)

        # Deduplicate near-identical content lines before packing
        lines: list[str] = []
        traces: list[RetrievedItemTrace] = []
        kept_item_ids: list[int] = []
        kept_comps: list[dict[str, float]] = []
        seen_norms: set[str] = set()

        for score, iid, display_content, comps in scored_entries[:24]:
            row = row_by_id[iid]
            norm_line = re.sub(r"\[T\d+[^\]]*\]\s*", "", display_content).strip().lower()
            if norm_line in seen_norms:
                continue
            seen_norms.add(norm_line)
            badge = "SEM" if row["memory_type"] == "semantic" else "EPI"
            sup_badge = " SUPERSEDED" if row["status"] == "superseded" else ""
            line = f"- [{badge}{sup_badge} T{row['source_turn_id']} s={score:.2f}] {display_content}"
            lines.append(line)
            kept_item_ids.append(iid)
            kept_comps.append(comps)
            traces.append(
                RetrievedItemTrace(
                    item_id=f"mem:{iid}",
                    source=str(row["memory_type"]),
                    source_turn_id=int(row["source_turn_id"]),
                    score=round(score, 4),
                    components=comps,
                    status=row["status"],
                    preview=display_content[:120],
                    tokens=self.budget_manager.counter.count(line),
                )
            )

        retrieved_text, retrieved_tokens, kept_idx = self.budget_manager.pack_lines(
            "[HYBRID_MEMORY_RECALL]",
            lines,
            retrieved_cap,
            footer="[/HYBRID_MEMORY_RECALL]",
        )
        final_traces = [traces[i] for i in kept_idx if i < len(traces)]
        accessed_ids = [
            kept_item_ids[i]
            for i in kept_idx
            if i < len(kept_item_ids)
            and (
                kept_comps[i].get("exact_ident_boost", 0.0) > 0.0
                or kept_comps[i].get("dense_cos", 0.0) >= 0.34
                or kept_comps[i].get("rrf", 0.0) >= 0.42
            )
        ]

        # ACT-R Access Reinforcement update ONLY on high-relevance injected memories (prevents distractor snowball!)
        if reinforce_access and accessed_ids:
            self.reinforce_items(accessed_ids, turn_ref)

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
            debug_meta={
                "dense_hits": len(dense_rank),
                "bm25_hits": len(bm25_rank),
                "total_pool": len(ids),
                "reinforced_ids": accessed_ids if reinforce_access else [],
            },
        )

    def consolidate(self) -> ConsolidationReport:
        """Promote unconsolidated episodic items to semantic facts and resolve duplicates/conflicts."""
        t0 = time.perf_counter()
        now = time.time()
        processed = 0
        sem_created = 0
        conflicts_resolved = 0
        dups_merged = 0

        with self.storage.lock:
            episodic_rows = self.storage.conn.execute(
                """
                SELECT * FROM memory_items
                WHERE session_id = ? AND memory_type = 'episodic' AND consolidated = 0 AND status = 'active'
                ORDER BY source_turn_id ASC
                """,
                (self.session_id,),
            ).fetchall()

        for row in episodic_rows:
            processed += 1
            raw_text = re.sub(r"^\[T\d+\s+\w+\]\s*", "", row["content"])
            ext = self.extractor.extract(raw_text)
            turn_id = int(row["source_turn_id"])

            # Promote high-salience episodic observations (errors, identifier findings, architectural notes)
            if not ext.decisions and not ext.triples and (ext.identifiers or ext.modified_files or ext.importance >= 0.65):
                summary_fact = f"Observation (T{turn_id}): {raw_text[:220]}"
                self._insert_memory_item(
                    memory_type="semantic",
                    content=summary_fact,
                    turn_id=turn_id,
                    importance=float(row["importance"]),
                    confidence=0.82,
                    identifiers=ext.identifiers + ext.modified_files,
                    consolidated=1,
                )
                sem_created += 1

            with self.storage.lock:
                self.storage.conn.execute("UPDATE memory_items SET consolidated = 1 WHERE id = ?", (row["id"],))
                self.storage.conn.commit()

        # Semantic deduplication & conflict sweep (O(1) exact hash + vectorized cosine on prose facts only!)
        with self.storage.lock:
            sem_rows = self.storage.conn.execute(
                """
                SELECT * FROM memory_items
                WHERE session_id = ? AND memory_type = 'semantic' AND status = 'active'
                ORDER BY valid_from_turn DESC, id DESC
                """,
                (self.session_id,),
            ).fetchall()

        kept_prose_ids: list[int] = []
        kept_prose_fks: list[str | None] = []
        kept_prose_vecs: list[np.ndarray] = []
        seen_fact_keys: dict[str, int] = {}
        seen_exact_text: dict[str, int] = {}
        with self.storage.lock:
            for r in sem_rows:
                rid = int(r["id"])
                fk = r["fact_key"]
                content_str = str(r["content"])

                if fk and fk in seen_fact_keys:
                    self.storage.conn.execute(
                        "UPDATE memory_items SET status = 'superseded', invalidated_at = ?, superseded_by = ? WHERE id = ?",
                        (now, seen_fact_keys[fk], rid),
                    )
                    conflicts_resolved += 1
                    continue
                if fk:
                    seen_fact_keys[fk] = rid

                # O(1) exact text deduplication (handles both code chunks and prose without O(N^2) scans!)
                norm_body = re.sub(r"^\[CODE T\d+\s+", "[CODE ", content_str).strip().lower()
                if norm_body in seen_exact_text:
                    self.storage.conn.execute(
                        "UPDATE memory_items SET status = 'superseded', invalidated_at = ?, superseded_by = ? WHERE id = ?",
                        (now, seen_exact_text[norm_body], rid),
                    )
                    dups_merged += 1
                    continue
                seen_exact_text[norm_body] = rid

                # Never fuzzy-merge distinct [CODE ...] chunks under neural E5 embeddings!
                if content_str.startswith("[CODE "):
                    continue

                vec = blob_to_vec(r["embedding"])
                duplicate_of: int | None = None
                if kept_prose_vecs:
                    # Cap semantic dedup window to latest 150 prose facts via vectorized NumPy dot product
                    mat = np.vstack(kept_prose_vecs[-150:])
                    offset = max(0, len(kept_prose_vecs) - 150)
                    sims = batch_cosine(vec, mat)
                    for pos, raw_s in enumerate(sims):
                        g_idx = offset + pos
                        if kept_prose_fks[g_idx] == fk and calibrate_cosine(float(raw_s), self.embedder) >= 0.96:
                            duplicate_of = kept_prose_ids[g_idx]
                            break
                if duplicate_of is not None:
                    self.storage.conn.execute(
                        "UPDATE memory_items SET status = 'superseded', invalidated_at = ?, superseded_by = ? WHERE id = ?",
                        (now, duplicate_of, rid),
                    )
                    dups_merged += 1
                else:
                    kept_prose_ids.append(rid)
                    kept_prose_fks.append(fk)
                    kept_prose_vecs.append(vec)
            self.storage.conn.commit()

        return ConsolidationReport(
            engine_id=self.engine_id,
            session_id=self.session_id,
            items_processed=processed,
            semantic_facts_created=sem_created,
            conflicts_resolved=conflicts_resolved,
            duplicates_merged=dups_merged,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            notes=[
                f"Consolidated {processed} episodic turns -> {sem_created} semantic facts; "
                f"resolved {conflicts_resolved} conflicts, merged {dups_merged} duplicates."
            ],
        )

    def inspect_state(self) -> dict[str, Any]:
        with self.storage.lock:
            counts = self.storage.conn.execute(
                """
                SELECT memory_type, status, COUNT(*) AS cnt
                FROM memory_items
                WHERE session_id = ?
                GROUP BY memory_type, status
                """,
                (self.session_id,),
            ).fetchall()
            top_sem = self.storage.conn.execute(
                """
                SELECT id, fact_key, content, importance, access_count, source_turn_id, status, superseded_by
                FROM memory_items
                WHERE session_id = ? AND memory_type = 'semantic'
                ORDER BY status ASC, valid_from_turn DESC, id DESC
                LIMIT 30
                """,
                (self.session_id,),
            ).fetchall()
        return {
            "engine": self.engine_id,
            "weights": {"alpha": self.alpha, "beta": self.beta, "gamma": self.gamma, "delta": self.delta},
            "counts": [dict(r) for r in counts],
            "semantic_facts": [dict(r) for r in top_sem],
        }

    def apply_reflection_enrichment(self, turn_id: int, ext: ExtractionResult) -> tuple[int, int]:
        """Merge LLM-reflected implicit decisions, constraints, and triples into semantic memory."""
        added = 0
        superseded = 0
        for dec in ext.decisions:
            fact_text = f"Decision [{dec.fact_key}]: {dec.subject} {dec.predicate} {dec.value}"
            if dec.replaces_value:
                fact_text += f" (supersedes {dec.replaces_value})"
            _, sup = self._insert_memory_item(
                memory_type="semantic",
                content=fact_text,
                turn_id=turn_id,
                importance=0.88,
                confidence=dec.confidence,
                fact_key=dec.fact_key,
                replaces_value=dec.replaces_value,
                consolidated=1,
            )
            added += 1
            superseded += sup
        for c in ext.constraints:
            if c.action == "add":
                ck = self._constraint_key(c.text)
                _, sup = self._insert_memory_item(
                    memory_type="semantic",
                    content=f"Constraint: {c.text}",
                    turn_id=turn_id,
                    importance=0.90,
                    confidence=0.88,
                    fact_key=ck,
                    consolidated=1,
                )
                added += 1
                superseded += sup
        for tr in ext.triples:
            fk = f"rel:{strip_accents(tr.source.lower())}:{tr.relation.lower()}" if tr.is_functional else None
            _, sup = self._insert_memory_item(
                memory_type="semantic",
                content=f"Fact: {tr.source} {tr.relation} {tr.target}",
                turn_id=turn_id,
                importance=0.80,
                confidence=tr.confidence,
                fact_key=fk,
                replaces_value=tr.replaces_target,
                consolidated=1,
            )
            added += 1
            superseded += sup
        return added, superseded
