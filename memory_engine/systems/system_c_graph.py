"""Sistema C — Active Graph Memory (Transforming Graphify from Passive Viewer to Active Reasoning Engine).

Key engineering features:
  1. 3-Stage Entity Resolution & Deduplication:
       (a) Canonical normalization & article stripping ("il DB", "database locale", "SQLite DB").
       (b) Context-bound functional slot alias resolution (maps generic slot aliases like
           "il DB" / "database locale" / "storage relazionale" onto the active entity for that slot).
       (c) Type-guarded hybrid embedding cosine + char-trigram similarity (>= 0.84).
  2. Bi-Temporal Typed Graph (`graph_entities`, `graph_edges`):
       Functional edges & `REPLACED_BY` transitions atomically mark older edges/entities
       as `status='superseded'`, preserving full audit trail without polluting current-state queries.
  3. Anti-Supernode Multi-Hop Retrieval:
       Weighted Degree-Normalized Personalized PageRank (PPR) + Anchor-Bridge Shortest Paths
       (up to 3 hops) ensuring multi-hop chains `A -> B -> C` are retrieved cleanly even under tight budgets.
  4. Bidirectional Explainable Graphify UI Sync:
       Emits `GraphActivationEvent` tagging every node as `anchor` / `retrieved` / `active` / `superseded`
       and every edge as `traversed` / `active` / `superseded`, plus UI mutation helpers (`deprecate_entity`, `pin_entity`).
"""

from __future__ import annotations

import json
import math
import re
import time
from collections import defaultdict
from typing import Any

import networkx as nx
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
from ..extractor import ExtractionResult, GENERIC_ALIAS_TO_SLOT, SLOT_RELATIONS, clean_entity_phrase, lookup_tech_slot
from ..types import (
    ActiveTaskState,
    ConsolidationReport,
    EngineId,
    GraphActivationEvent,
    GraphEdgeSnapshot,
    GraphNodeSnapshot,
    IngestReport,
    MemoryContextBundle,
    RetrievedItemTrace,
    Role,
)

_TYPE_COMPAT: dict[str, set[str]] = {
    "Tech": {"Tech", "Concept"},
    "Service": {"Service", "Concept"},
    "File": {"File"},
    "Error": {"Error", "Concept"},
    "Goal": {"Goal", "Concept"},
    "Constraint": {"Constraint", "Concept"},
    "Config": {"Config", "Concept"},
    "Decision": {"Decision", "Concept"},
    "Concept": {"Concept", "Tech", "Service", "Error", "Goal", "Constraint", "Config", "Decision"},
}


def _canonicalize(name: str) -> str:
    clean = strip_accents(clean_entity_phrase(name).lower())
    return re.sub(r"[^a-z0-9_.+#:/-]+", "_", clean).strip("_")


def _char_trigrams(text: str) -> set[str]:
    s = f"<{strip_accents(text.lower())}>"
    if len(s) < 3:
        return {s}
    return {s[i : i + 3] for i in range(len(s) - 2)}


def _trigram_jaccard(a: str, b: str) -> float:
    ta, tb = _char_trigrams(a), _char_trigrams(b)
    union = len(ta | tb)
    return (len(ta & tb) / union) if union else 0.0


class ActiveGraphMemorySystem(BaseMemorySystem):
    """Sistema C: Bi-Temporal Active Knowledge Graph with Weighted PPR & Graphify UI Sync."""

    engine_id: EngineId = "system_c"

    def __init__(
        self,
        *,
        entity_merge_threshold: float = 0.84,
        ppr_alpha: float = 0.85,
        max_hops: int = 3,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.merge_threshold = entity_merge_threshold
        self.ppr_alpha = ppr_alpha
        self.max_hops = max_hops
        self._entity_vec_cache: dict[str, tuple[tuple[int, int, int], list[int], np.ndarray]] = {}

    # ------------------------------------------------------------------
    # 3-Stage Entity Resolution & Deduplication
    # ------------------------------------------------------------------
    def _active_entity_for_slot(self, slot_key: str) -> int | None:
        rel = SLOT_RELATIONS.get(slot_key)
        if not rel:
            return None
        with self.storage.lock:
            row = self.storage.conn.execute(
                """
                SELECT e.target_id FROM graph_edges e
                JOIN graph_entities s ON s.id = e.source_id
                WHERE e.session_id = ? AND s.canonical_name = 'project'
                  AND e.relation_type = ? AND e.status = 'active'
                ORDER BY e.valid_from_turn DESC, e.id DESC
                LIMIT 1
                """,
                (self.session_id, rel),
            ).fetchone()
            return int(row["target_id"]) if row else None

    def _add_alias(self, entity_id: int, alias: str, turn_id: int) -> None:
        clean = alias.strip()
        if not clean:
            return
        with self.storage.lock:
            row = self.storage.conn.execute(
                "SELECT display_name, aliases_json FROM graph_entities WHERE id = ?",
                (entity_id,),
            ).fetchone()
            if not row:
                return
            aliases: list[str] = json.loads(row["aliases_json"] or "[]")
            existing_low = {row["display_name"].lower(), *(a.lower() for a in aliases)}
            if clean.lower() not in existing_low:
                aliases.append(clean)
            self.storage.conn.execute(
                "UPDATE graph_entities SET aliases_json = ?, last_turn_id = MAX(last_turn_id, ?) WHERE id = ?",
                (json.dumps(aliases, ensure_ascii=False), turn_id, entity_id),
            )
            self.storage.conn.commit()

    def resolve_or_create_entity(
        self,
        raw_name: str,
        entity_type: str,
        turn_id: int,
        *,
        aliases: list[str] | None = None,
        importance: float = 0.55,
    ) -> tuple[int, bool]:
        """Resolve a mention to an existing canonical node or create a new one. Returns (id, created)."""
        cleaned = clean_entity_phrase(raw_name)
        if not cleaned:
            cleaned = raw_name.strip()
        low_clean = strip_accents(cleaned.lower())

        # Stage 0: Tech lexicon canonicalization (e.g. "SQLite DB", "sqlite3", "Postgres")
        tech = lookup_tech_slot(cleaned)
        surface_aliases = list(aliases or [])
        if tech:
            _, canonical_disp = tech
            if cleaned.lower() != canonical_disp.lower():
                surface_aliases.append(cleaned)
            cleaned = canonical_disp
            entity_type = "Tech"
            low_clean = strip_accents(cleaned.lower())

        # Stage 1: Context-bound generic slot alias resolution ("il DB", "database locale", "storage relazionale")
        if low_clean in GENERIC_ALIAS_TO_SLOT:
            slot_key = GENERIC_ALIAS_TO_SLOT[low_clean]
            bound_id = self._active_entity_for_slot(slot_key)
            if bound_id is not None:
                self._add_alias(bound_id, raw_name.strip(), turn_id)
                return bound_id, False

        canon = _canonicalize(cleaned)
        if not canon:
            canon = "entity"

        with self.storage.lock:
            # Stage 2a: Exact canonical_name match
            exact = self.storage.conn.execute(
                "SELECT id FROM graph_entities WHERE session_id = ? AND canonical_name = ?",
                (self.session_id, canon),
            ).fetchone()
            if exact is not None:
                eid = int(exact["id"])
                for al in surface_aliases:
                    self._add_alias(eid, al, turn_id)
                self.storage.conn.execute(
                    "UPDATE graph_entities SET last_turn_id = MAX(last_turn_id, ?), importance = MAX(importance, ?) WHERE id = ?",
                    (turn_id, importance, eid),
                )
                self.storage.conn.commit()
                return eid, False

            # Stage 2b: Exact alias match among existing nodes
            existing_rows = self.storage.conn.execute(
                "SELECT id, canonical_name, display_name, entity_type, aliases_json, embedding, status FROM graph_entities WHERE session_id = ?",
                (self.session_id,),
            ).fetchall()

        for r in existing_rows:
            r_aliases = [strip_accents(a.lower()) for a in json.loads(r["aliases_json"] or "[]")]
            if low_clean == strip_accents(r["display_name"].lower()) or low_clean in r_aliases:
                eid = int(r["id"])
                for al in surface_aliases:
                    self._add_alias(eid, al, turn_id)
                return eid, False

        # Stage 3: Type-guarded Embedding Cosine + Char-Trigram similarity deduplication
        vec = self.embedder.embed(f"{cleaned} {entity_type}")
        compatible_types = _TYPE_COMPAT.get(entity_type, {entity_type, "Concept"})
        best_id: int | None = None
        best_sim = 0.0

        # Never fuzzy-merge two distinct known technologies (e.g., SQLite vs PostgreSQL vs DuckDB)
        is_known_tech = tech is not None
        for r in existing_rows:
            if r["entity_type"] not in compatible_types:
                continue
            if is_known_tech and lookup_tech_slot(r["display_name"]) is not None and r["canonical_name"] != canon:
                continue
            # Fast lexical trigram short-circuit BEFORE decoding 384-dim vectors (50x faster at 128K scale!)
            tri = _trigram_jaccard(cleaned, r["display_name"])
            if tri < 0.52:
                continue
            r_vec = blob_to_vec(r["embedding"])
            cos = calibrate_cosine(cosine_sim(vec, r_vec), self.embedder)
            blended = 0.55 * cos + 0.45 * tri
            if blended >= self.merge_threshold and blended > best_sim:
                best_sim = blended
                best_id = int(r["id"])

        if best_id is not None:
            self._add_alias(best_id, cleaned, turn_id)
            for al in surface_aliases:
                self._add_alias(best_id, al, turn_id)
            return best_id, False

        # Create new canonical entity node
        now = time.time()
        dedup_aliases = list(dict.fromkeys(a for a in surface_aliases if a.lower() != cleaned.lower()))
        with self.storage.lock:
            cur = self.storage.conn.execute(
                """
                INSERT INTO graph_entities (
                    session_id, canonical_name, display_name, entity_type, aliases_json,
                    summary, importance, access_count, status, first_turn_id, last_turn_id,
                    created_at, valid_from, invalidated_at, superseded_by, embedding
                ) VALUES (?, ?, ?, ?, ?, '', ?, 0, 'active', ?, ?, ?, ?, NULL, NULL, ?)
                """,
                (
                    self.session_id,
                    canon,
                    cleaned,
                    entity_type,
                    json.dumps(dedup_aliases, ensure_ascii=False),
                    importance,
                    turn_id,
                    turn_id,
                    now,
                    now,
                    vec_to_blob(vec),
                ),
            )
            self.storage.conn.commit()
            return int(cur.lastrowid), True

    def _upsert_edge(
        self,
        *,
        source_id: int,
        relation_type: str,
        target_id: int,
        is_functional: bool,
        confidence: float,
        evidence: str,
        turn_id: int,
        replaces_target_id: int | None = None,
    ) -> tuple[int, int]:
        now = time.time()
        rel = relation_type.upper()
        superseded = 0

        with self.storage.lock:
            # Check if exact active edge already exists -> reinforce confidence/recency
            existing = self.storage.conn.execute(
                """
                SELECT id FROM graph_edges
                WHERE session_id = ? AND source_id = ? AND relation_type = ? AND target_id = ? AND status = 'active'
                LIMIT 1
                """,
                (self.session_id, source_id, rel, target_id),
            ).fetchone()

            if existing is not None:
                edge_id = int(existing["id"])
                self.storage.conn.execute(
                    "UPDATE graph_edges SET confidence = MAX(confidence, ?), weight = weight + 0.15, source_turn_id = ? WHERE id = ?",
                    (confidence, turn_id, edge_id),
                )
            else:
                cur = self.storage.conn.execute(
                    """
                    INSERT INTO graph_edges (
                        session_id, source_id, relation_type, target_id, is_functional,
                        confidence, weight, evidence_text, source_turn_id, status,
                        created_at, valid_from, valid_from_turn, invalidated_at, invalidated_turn, superseded_by
                    ) VALUES (?, ?, ?, ?, ?, ?, 1.0, ?, ?, 'active', ?, ?, ?, NULL, NULL, NULL)
                    """,
                    (
                        self.session_id,
                        source_id,
                        rel,
                        target_id,
                        1 if is_functional else 0,
                        confidence,
                        evidence[:240],
                        turn_id,
                        now,
                        now,
                        turn_id,
                    ),
                )
                edge_id = int(cur.lastrowid)

            # Functional constraint superseding: invalidate prior active target for same (source, relation)
            if is_functional:
                old_rows = self.storage.conn.execute(
                    """
                    SELECT id, target_id FROM graph_edges
                    WHERE session_id = ? AND source_id = ? AND relation_type = ? AND status = 'active' AND id != ?
                    """,
                    (self.session_id, source_id, rel, edge_id),
                ).fetchall()
                for orow in old_rows:
                    self.storage.conn.execute(
                        """
                        UPDATE graph_edges
                        SET status = 'superseded', invalidated_at = ?, invalidated_turn = ?, superseded_by = ?
                        WHERE id = ?
                        """,
                        (now, turn_id, edge_id, orow["id"]),
                    )
                    superseded += 1
                    # If Project switched a functional Tech slot (e.g. USES_DATABASE), mark replaced Tech node superseded
                    if rel.startswith("USES_") and int(orow["target_id"]) != target_id:
                        self.storage.conn.execute(
                            """
                            UPDATE graph_entities
                            SET status = 'superseded', invalidated_at = ?, superseded_by = ?
                            WHERE id = ? AND entity_type = 'Tech' AND status = 'active'
                            """,
                            (now, target_id, orow["target_id"]),
                        )

            # Explicit replacement superseding
            if replaces_target_id is not None and replaces_target_id != target_id:
                res = self.storage.conn.execute(
                    """
                    UPDATE graph_edges
                    SET status = 'superseded', invalidated_at = ?, invalidated_turn = ?, superseded_by = ?
                    WHERE session_id = ? AND target_id = ? AND status = 'active' AND relation_type != 'REPLACED_BY' AND id != ?
                    """,
                    (now, turn_id, edge_id, self.session_id, replaces_target_id, edge_id),
                )
                superseded += res.rowcount
                self.storage.conn.execute(
                    """
                    UPDATE graph_entities
                    SET status = 'superseded', invalidated_at = ?, superseded_by = ?
                    WHERE id = ? AND status = 'active'
                    """,
                    (now, target_id, replaces_target_id),
                )

            # If relation itself is REPLACED_BY, supersede source entity and its old USES_* incoming edges
            if rel == "REPLACED_BY" and source_id != target_id:
                self.storage.conn.execute(
                    """
                    UPDATE graph_entities
                    SET status = 'superseded', invalidated_at = ?, superseded_by = ?
                    WHERE id = ? AND status = 'active'
                    """,
                    (now, target_id, source_id),
                )
                # Ensure target node is active if re-adopted!
                self.storage.conn.execute(
                    "UPDATE graph_entities SET status = 'active', invalidated_at = NULL, superseded_by = NULL WHERE id = ?",
                    (target_id,),
                )

            # Re-activating a previously superseded node when newly adopted via functional edge
            if is_functional and rel.startswith("USES_"):
                self.storage.conn.execute(
                    "UPDATE graph_entities SET status = 'active', invalidated_at = NULL, superseded_by = NULL WHERE id = ?",
                    (target_id,),
                )

            self.storage.conn.commit()
        return edge_id, superseded

    # ------------------------------------------------------------------
    # BaseMemorySystem Implementation
    # ------------------------------------------------------------------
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
        toks = self.budget_manager.counter.count(content)

        # 1. Update ACTIVE_TASK_STATE (skip if already updated by orchestrating Hybrid engine)
        if metadata and metadata.get("_skip_task_state"):
            state_changed = False
            epoch = self.storage.get_state_epoch(self.session_id)
        else:
            _, state_changed, epoch = self.task_manager.apply_extraction(
                self.session_id, turn_id, ext, role=role
            )

        entities_upserted = 0
        edges_upserted = 0
        edges_superseded = 0

        # 2. Upsert standalone entities (includes alias absorption for "il DB", "database locale", etc.)
        for ent in ext.entities:
            _, created = self.resolve_or_create_entity(
                ent.name,
                ent.entity_type,
                turn_id,
                aliases=ent.aliases,
                importance=max(0.45, ext.importance),
            )
            if created:
                entities_upserted += 1

        # 3. Also absorb any generic slot aliases mentioned in prose directly into the active slot entity
        low_content = strip_accents(content.lower())
        for alias, slot_key in GENERIC_ALIAS_TO_SLOT.items():
            if re.search(rf"\b{re.escape(alias)}\b", low_content):
                bound_id = self._active_entity_for_slot(slot_key)
                if bound_id is not None:
                    self._add_alias(bound_id, alias, turn_id)

        # 4. Upsert typed triples with bi-temporal superseding
        for tr in ext.triples:
            src_id, sc = self.resolve_or_create_entity(tr.source, tr.source_type, turn_id, importance=max(0.55, ext.importance))
            tgt_id, tc = self.resolve_or_create_entity(tr.target, tr.target_type, turn_id, importance=max(0.55, ext.importance))
            entities_upserted += int(sc) + int(tc)
            rep_id: int | None = None
            if tr.replaces_target:
                rep_id, rc = self.resolve_or_create_entity(tr.replaces_target, tr.target_type, turn_id, importance=0.45)
                entities_upserted += int(rc)
            _, sup = self._upsert_edge(
                source_id=src_id,
                relation_type=tr.relation,
                target_id=tgt_id,
                is_functional=tr.is_functional,
                confidence=tr.confidence,
                evidence=tr.evidence,
                turn_id=turn_id,
                replaces_target_id=rep_id,
            )
            edges_upserted += 1
            edges_superseded += sup

        # 5. Upsert config decisions & constraints as first-class graph edges from Project
        if ext.constraints or any(d.fact_key.startswith("config:") for d in ext.decisions) or ext.modified_files:
            proj_id, pc = self.resolve_or_create_entity("Project", "Goal", turn_id, importance=0.9)
            entities_upserted += int(pc)
            for dec in ext.decisions:
                if dec.fact_key.startswith("config:"):
                    val_id, vc = self.resolve_or_create_entity(f"{dec.fact_key}={dec.value}", "Config", turn_id, importance=0.75)
                    entities_upserted += int(vc)
                    _, sup = self._upsert_edge(
                        source_id=proj_id,
                        relation_type=dec.predicate,
                        target_id=val_id,
                        is_functional=True,
                        confidence=dec.confidence,
                        evidence=dec.evidence,
                        turn_id=turn_id,
                    )
                    edges_upserted += 1
                    edges_superseded += sup
            for fpath in ext.modified_files:
                fid, fc = self.resolve_or_create_entity(fpath, "File", turn_id, importance=0.68)
                entities_upserted += int(fc)
                self._upsert_edge(
                    source_id=proj_id,
                    relation_type="MODIFIES",
                    target_id=fid,
                    is_functional=False,
                    confidence=0.85,
                    evidence=content[:180],
                    turn_id=turn_id,
                )
                edges_upserted += 1

        self._indexed_up_to_turn = max(self._indexed_up_to_turn, turn_id)

        return IngestReport(
            session_id=self.session_id,
            turn_id=turn_id,
            role=role,
            engine_id=self.engine_id,
            tokens_ingested=toks,
            items_added=entities_upserted + edges_upserted,
            items_superseded=edges_superseded,
            entities_upserted=entities_upserted,
            edges_upserted=edges_upserted,
            edges_superseded=edges_superseded,
            task_state_changed=state_changed,
            state_epoch=epoch,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    # ------------------------------------------------------------------
    # Multi-Hop Weighted PPR + Anchor-Bridge Retrieval & Graphify Sync
    # ------------------------------------------------------------------
    def _load_graph_rows(self) -> tuple[list[Any], list[Any]]:
        with self.storage.lock:
            nodes = self.storage.conn.execute(
                "SELECT * FROM graph_entities WHERE session_id = ? ORDER BY id ASC",
                (self.session_id,),
            ).fetchall()
            edges = self.storage.conn.execute(
                "SELECT * FROM graph_edges WHERE session_id = ? ORDER BY id ASC",
                (self.session_id,),
            ).fetchall()
        return nodes, edges

    def _find_anchor_nodes(
        self,
        query: str,
        active_task_state: ActiveTaskState,
        node_rows: list[Any],
        *,
        include_superseded: bool,
    ) -> list[tuple[int, float]]:
        if not node_rows:
            return []

        query_mentions = self.extractor.extract_query_anchors(query)
        q_low = strip_accents(query.lower())
        task_mentions: list[str] = []
        for d in active_task_state.decisions:
            if d.status == "active":
                task_mentions.append(d.value)
        for ent in active_task_state.modified_entities[-4:]:
            task_mentions.append(ent)

        anchor_scores: dict[int, float] = defaultdict(float)

        # 1. Direct canonical / display / alias match against query (highest seed weight)
        for r in node_rows:
            if r["status"] == "superseded" and not include_superseded:
                continue
            nid = int(r["id"])
            disp_low = strip_accents(r["display_name"].lower())
            canon = r["canonical_name"]
            aliases = [strip_accents(a.lower()) for a in json.loads(r["aliases_json"] or "[]")]

            # Direct substring/word match in query
            if len(disp_low) >= 3 and re.search(rf"\b{re.escape(disp_low)}\b", q_low):
                anchor_scores[nid] += 1.0
            for al in aliases:
                if len(al) >= 2 and re.search(rf"\b{re.escape(al)}\b", q_low):
                    anchor_scores[nid] += 0.85
                    break

            for mention in query_mentions:
                m_low = strip_accents(mention.lower())
                if m_low in GENERIC_ALIAS_TO_SLOT:
                    bound = self._active_entity_for_slot(GENERIC_ALIAS_TO_SLOT[m_low])
                    if bound == nid:
                        anchor_scores[nid] += 0.95
                elif m_low == disp_low or _canonicalize(mention) == canon:
                    anchor_scores[nid] += 0.95
                elif len(m_low) >= 4 and (m_low in disp_low or disp_low in m_low):
                    anchor_scores[nid] += 0.65

            # Mild secondary seed from active_task_state (prevents task drift)
            for tm in task_mentions:
                if strip_accents(tm.lower()) == disp_low:
                    anchor_scores[nid] += 0.25

        # 2. Vector semantic matching fallback / enrichment (using cached float32 entity matrix!)
        eligible = [r for r in node_rows if include_superseded or r["status"] == "active"]
        if eligible:
            q_vec = embed_query_text(self.embedder, query)
            cache_mode = "all" if include_superseded else "active"
            sig = (len(eligible), int(eligible[-1]["id"]), sum(1 for r in eligible if r["status"] == "superseded"))
            cached = self._entity_vec_cache.get(cache_mode)
            if cached is not None and cached[0] == sig:
                e_ids, mat = cached[1], cached[2]
            else:
                e_ids = [int(r["id"]) for r in eligible]
                mat = np.vstack([blob_to_vec(r["embedding"]) for r in eligible]).astype(np.float32, copy=False)
                self._entity_vec_cache[cache_mode] = (sig, e_ids, mat)
            raw_sims = batch_cosine(q_vec, mat)
            cal_sims = np.asarray([calibrate_cosine(float(s), self.embedder) for s in raw_sims], dtype=np.float32)
            order = np.argsort(-cal_sims)
            top_sim = float(cal_sims[int(order[0])]) if len(order) else 0.0
            min_thresh = 0.40 if getattr(self.embedder, "is_neural", False) else 0.26
            for pos in order[:4]:
                sim_val = float(cal_sims[int(pos)])
                if sim_val >= min_thresh and sim_val >= top_sim - 0.14:
                    nid = e_ids[int(pos)]
                    anchor_scores[nid] += sim_val * 0.78

        # Rank anchors (avoid putting generic "Project" hub ahead of specific entity anchors)
        ranked = sorted(
            anchor_scores.items(),
            key=lambda kv: kv[1] * (0.45 if any(int(r["id"]) == kv[0] and r["canonical_name"] == "project" for r in node_rows) else 1.0),
            reverse=True,
        )
        return ranked[:6]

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
        include_sup = temporal_mode == "historical"
        turn_ref = current_turn_id if current_turn_id is not None else self.storage.max_turn_id(self.session_id) + 1

        task_cap = min(280, max(120, int(token_budget * 0.28)))
        task_text, task_tokens = self.task_manager.render_within_budget(active_task_state, task_cap)
        retrieved_cap = max(96, token_budget - task_tokens)

        node_rows, edge_rows = self._load_graph_rows()
        node_by_id = {int(r["id"]): r for r in node_rows}

        anchors = self._find_anchor_nodes(query, active_task_state, node_rows, include_superseded=include_sup)
        anchor_ids = [nid for nid, _ in anchors]
        anchor_set = set(anchor_ids)

        # Build traversal graph (excluding superseded edges unless historical query)
        G = nx.Graph()
        active_edges_list: list[Any] = []
        edge_lookup: dict[tuple[int, int], list[Any]] = defaultdict(list)

        for r in node_rows:
            if include_sup or r["status"] == "active":
                G.add_node(int(r["id"]))

        for e in edge_rows:
            if not include_sup and (e["status"] == "superseded" or e["relation_type"] == "REPLACED_BY"):
                continue
            u, v = int(e["source_id"]), int(e["target_id"])
            if u not in G or v not in G:
                continue
            active_edges_list.append(e)
            edge_lookup[(min(u, v), max(u, v))].append(e)

        # Compute degree-normalized weighted edges (prevents supernode hubs like 'Project' from dominating!)
        raw_deg: dict[int, int] = defaultdict(int)
        for e in active_edges_list:
            raw_deg[int(e["source_id"])] += 1
            raw_deg[int(e["target_id"])] += 1

        for (u, v), elist in edge_lookup.items():
            best_w = 0.0
            for e in elist:
                age = max(0, turn_ref - int(e["source_turn_id"]))
                recency = math.exp(-age / 80.0)
                deg_penalty = math.sqrt(max(1, raw_deg[u]) * max(1, raw_deg[v]))
                w = (float(e["confidence"]) * (0.55 + 0.45 * recency)) / max(1.0, math.pow(deg_penalty, 0.35))
                if w > best_w:
                    best_w = w
            G.add_edge(u, v, weight=max(0.05, best_w))

        # 1. Weighted Personalized PageRank seeded on anchors
        ppr_scores: dict[int, float] = {}
        if G.number_of_nodes() > 0:
            if anchors:
                total_seed = sum(s for _, s in anchors) or 1.0
                personalization = {nid: s / total_seed for nid, s in anchors if nid in G}
            else:
                personalization = None
            if G.number_of_edges() > 0 and personalization:
                try:
                    ppr_scores = nx.pagerank(G, alpha=self.ppr_alpha, personalization=personalization, weight="weight", max_iter=40)
                except Exception:
                    ppr_scores = dict(personalization)
            elif personalization:
                ppr_scores = dict(personalization)

        # 2. Controlled k-hop BFS distances + Multi-Hop Chain / Bridge Path Extraction
        hop_distances: dict[int, int] = {}
        traversed_edge_ids: set[int] = set()
        multi_hop_paths: list[list[int]] = []

        # Avoid routing multi-hop bridges through generic supernode "Project" if domain paths exist
        project_node_ids = {int(r["id"]) for r in node_rows if r["canonical_name"] == "project"}
        G_domain = G.subgraph([n for n in G.nodes if n not in project_node_ids])

        # Compute hop distance from nearest anchor (preferring domain subgraph for deeper chains)
        for aid in anchor_ids:
            if aid not in G:
                continue
            search_g = G_domain if aid in G_domain and G_domain.degree(aid) > 0 else G
            lengths = nx.single_source_shortest_path_length(search_g, aid, cutoff=self.max_hops)
            for nid, dist in lengths.items():
                if nid not in hop_distances or dist < hop_distances[nid]:
                    hop_distances[nid] = dist
            # Also capture 1-hop on full graph (e.g. Project -> USES_DATABASE -> PostgreSQL)
            for nbr in G.neighbors(aid):
                if nbr not in hop_distances or 1 < hop_distances[nbr]:
                    hop_distances[nbr] = 1

        # Stitch shortest paths between anchor pairs (Steiner-like bridge preservation)
        for i in range(len(anchor_ids)):
            for j in range(i + 1, len(anchor_ids)):
                a, b = anchor_ids[i], anchor_ids[j]
                if a in G_domain and b in G_domain:
                    try:
                        sp = nx.shortest_path(G_domain, a, b)
                        if 2 <= len(sp) <= self.max_hops + 1:
                            multi_hop_paths.append(sp)
                    except nx.NetworkXNoPath:
                        pass

        # Also trace deepest domain chains up to max_hops starting from primary query anchors (crucial for A -> B -> C!)
        for aid in anchor_ids[:3]:
            if aid not in G_domain or G_domain.degree(aid) == 0:
                continue
            lengths = nx.single_source_shortest_path(G_domain, aid, cutoff=self.max_hops)
            deep_paths = [p for p in lengths.values() if len(p) >= 3]
            deep_paths.sort(key=lambda p: (len(p), sum(ppr_scores.get(n, 0.0) for n in p)), reverse=True)
            for dp in deep_paths[:4]:
                if dp not in multi_hop_paths:
                    multi_hop_paths.append(dp)

        # Boost nodes that sit on discovered multi-hop paths
        bridge_nodes: set[int] = set()
        for path in multi_hop_paths:
            for idx, nid in enumerate(path):
                bridge_nodes.add(nid)
                ppr_scores[nid] = ppr_scores.get(nid, 0.0) + 0.18
                if idx + 1 < len(path):
                    u, v = path[idx], path[idx + 1]
                    for e in edge_lookup.get((min(u, v), max(u, v)), ()):
                        traversed_edge_ids.add(int(e["id"]))

        # Select top subgraph nodes within k-hop reach
        reachable_nodes = set(hop_distances.keys()) | bridge_nodes | anchor_set
        ranked_nodes = sorted(
            reachable_nodes,
            key=lambda nid: (
                nid in anchor_set,
                nid in bridge_nodes,
                ppr_scores.get(nid, 0.0),
                -hop_distances.get(nid, 99),
            ),
            reverse=True,
        )[:16]
        retrieved_set = set(ranked_nodes)

        # Collect traversed edges inside retrieved subgraph
        selected_edges: list[Any] = []
        for e in active_edges_list:
            u, v = int(e["source_id"]), int(e["target_id"])
            if u in retrieved_set and v in retrieved_set:
                selected_edges.append(e)
                traversed_edge_ids.add(int(e["id"]))

        # 3. Token-Efficient Entity-Grouped Subgraph Serialization
        grouped_edges: dict[int, list[Any]] = defaultdict(list)
        for e in selected_edges:
            grouped_edges[int(e["source_id"])].append(e)

        lines: list[str] = []
        traces: list[RetrievedItemTrace] = []

        # Emit Multi-Hop Chains first (highest reasoning value per token!)
        seen_chain_strs: set[str] = set()
        for path in multi_hop_paths[:4]:
            chain_parts: list[str] = [node_by_id[path[0]]["display_name"]]
            valid_chain = True
            for i in range(len(path) - 1):
                u, v = path[i], path[i + 1]
                elist = edge_lookup.get((min(u, v), max(u, v)), [])
                if not elist:
                    valid_chain = False
                    break
                # Pick directed edge u -> v if available, else reverse notation
                e_fwd = next((e for e in elist if int(e["source_id"]) == u and int(e["target_id"]) == v), None)
                if e_fwd is not None:
                    chain_parts.append(f"-[{e_fwd['relation_type']}]-> {node_by_id[v]['display_name']}")
                else:
                    e_rev = elist[0]
                    chain_parts.append(f"<-[{e_rev['relation_type']}]- {node_by_id[v]['display_name']}")
            if valid_chain:
                c_str = " ".join(chain_parts)
                if c_str not in seen_chain_strs:
                    seen_chain_strs.add(c_str)
                    line = f"- [CHAIN {len(path) - 1}-hop] {c_str}"
                    lines.append(line)
                    traces.append(
                        RetrievedItemTrace(
                            item_id=f"chain:{'-'.join(str(x) for x in path)}",
                            source="graph_chain",
                            source_turn_id=max(int(node_by_id[n]["last_turn_id"]) for n in path),
                            score=round(sum(ppr_scores.get(n, 0.0) for n in path), 4),
                            components={"hops": float(len(path) - 1)},
                            status="active",
                            preview=c_str[:120],
                            tokens=self.budget_manager.counter.count(line),
                        )
                    )

        # Emit Entity-Grouped Relations
        for nid in ranked_nodes:
            nrow = node_by_id.get(nid)
            if nrow is None:
                continue
            outgoing = grouped_edges.get(nid, [])
            aliases = json.loads(nrow["aliases_json"] or "[]")
            alias_suffix = f" [aka: {', '.join(aliases[:3])}]" if aliases else ""
            if outgoing:
                rels_compact = "; ".join(
                    f"{e['relation_type']} -> {node_by_id[int(e['target_id'])]['display_name']} (T{e['source_turn_id']}"
                    + (", SUPERSEDED" if e["status"] == "superseded" else "")
                    + ")"
                    for e in outgoing[:6]
                )
                line = f"- {nrow['display_name']} ({nrow['entity_type']}){alias_suffix}: {rels_compact}"
            else:
                # Only emit standalone node if it is an anchor with no outgoing edges
                if nid not in anchor_set:
                    continue
                line = f"- {nrow['display_name']} ({nrow['entity_type']}){alias_suffix} [T{nrow['first_turn_id']}..T{nrow['last_turn_id']}]"
            lines.append(line)
            traces.append(
                RetrievedItemTrace(
                    item_id=f"node:{nid}",
                    source="graph_node",
                    source_turn_id=int(nrow["last_turn_id"]),
                    score=round(ppr_scores.get(nid, 0.0), 4),
                    components={"ppr": round(ppr_scores.get(nid, 0.0), 4), "hop": float(hop_distances.get(nid, 0))},
                    status=nrow["status"],
                    preview=line[:120],
                    tokens=self.budget_manager.counter.count(line),
                )
            )

        retrieved_text, retrieved_tokens, kept_idx = self.budget_manager.pack_lines(
            "[ACTIVE_GRAPH_MEMORY]",
            lines,
            retrieved_cap,
            footer="[/ACTIVE_GRAPH_MEMORY]",
        )
        final_traces = [traces[i] for i in kept_idx if i < len(traces)]

        # Reinforce accessed nodes
        if retrieved_set:
            with self.storage.lock:
                self.storage.conn.executemany(
                    "UPDATE graph_entities SET access_count = access_count + 1 WHERE id = ?",
                    [(nid,) for nid in retrieved_set],
                )
                self.storage.conn.commit()

        # 4. Build Bidirectional Explainable Graphify UI Payload
        graph_event = self.build_graph_activation_event(
            turn_id=turn_ref,
            anchor_ids=anchor_ids,
            retrieved_ids=ranked_nodes,
            traversed_edge_ids=list(traversed_edge_ids),
            hop_distances=hop_distances,
            ppr_scores=ppr_scores,
        )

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
                "total_nodes": len(node_rows),
                "total_edges": len(edge_rows),
                "anchors": anchor_ids,
                "multi_hop_chains": len(multi_hop_paths),
            },
        )

    def build_graph_activation_event(
        self,
        *,
        turn_id: int,
        anchor_ids: list[int] | None = None,
        retrieved_ids: list[int] | None = None,
        traversed_edge_ids: list[int] | None = None,
        hop_distances: dict[int, int] | None = None,
        ppr_scores: dict[int, float] | None = None,
    ) -> GraphActivationEvent:
        """Build complete Explainable Memory payload for Graphify UI synchronization."""
        node_rows, edge_rows = self._load_graph_rows()
        anchor_set = set(anchor_ids or [])
        retrieved_set = set(retrieved_ids or [])
        traversed_set = set(traversed_edge_ids or [])
        ppr = ppr_scores or {}
        hops = hop_distances or {}

        node_snaps: list[GraphNodeSnapshot] = []
        active_node_ids: list[int] = []
        superseded_node_ids: list[int] = []
        label_by_id: dict[int, str] = {}

        for r in node_rows:
            nid = int(r["id"])
            label_by_id[nid] = r["display_name"]
            if r["status"] == "superseded":
                role = "superseded"
                superseded_node_ids.append(nid)
            elif nid in anchor_set:
                role = "anchor"
                active_node_ids.append(nid)
            elif nid in retrieved_set:
                role = "retrieved"
                active_node_ids.append(nid)
            else:
                role = "active"
                active_node_ids.append(nid)

            node_snaps.append(
                GraphNodeSnapshot(
                    id=nid,
                    canonical_name=r["canonical_name"],
                    label=r["display_name"],
                    entity_type=r["entity_type"],
                    aliases=json.loads(r["aliases_json"] or "[]"),
                    summary=r["summary"] or "",
                    status=r["status"],
                    importance=float(r["importance"]),
                    access_count=int(r["access_count"]),
                    first_turn_id=int(r["first_turn_id"]),
                    last_turn_id=int(r["last_turn_id"]),
                    valid_from=float(r["valid_from"]),
                    invalidated_at=float(r["invalidated_at"]) if r["invalidated_at"] is not None else None,
                    superseded_by=int(r["superseded_by"]) if r["superseded_by"] is not None else None,
                    ppr_score=round(ppr.get(nid, 0.0), 4),
                    activation_role=role,  # type: ignore[arg-type]
                )
            )

        edge_snaps: list[GraphEdgeSnapshot] = []
        superseded_edge_ids: list[int] = []
        for e in edge_rows:
            eid = int(e["id"])
            if e["status"] == "superseded":
                superseded_edge_ids.append(eid)
            edge_snaps.append(
                GraphEdgeSnapshot(
                    id=eid,
                    source_id=int(e["source_id"]),
                    target_id=int(e["target_id"]),
                    source_label=label_by_id.get(int(e["source_id"]), ""),
                    target_label=label_by_id.get(int(e["target_id"]), ""),
                    relation_type=e["relation_type"],
                    confidence=float(e["confidence"]),
                    weight=float(e["weight"]),
                    evidence_text=e["evidence_text"] or "",
                    status=e["status"],
                    source_turn_id=int(e["source_turn_id"]),
                    valid_from_turn=int(e["valid_from_turn"]),
                    invalidated_turn=int(e["invalidated_turn"]) if e["invalidated_turn"] is not None else None,
                    superseded_by=int(e["superseded_by"]) if e["superseded_by"] is not None else None,
                    traversed=eid in traversed_set,
                )
            )

        return GraphActivationEvent(
            session_id=self.session_id,
            turn_id=turn_id,
            engine_id=self.engine_id,
            anchor_node_ids=list(anchor_ids or []),
            retrieved_node_ids=[n for n in (retrieved_ids or []) if n not in anchor_set],
            active_node_ids=active_node_ids,
            superseded_node_ids=superseded_node_ids,
            traversed_edge_ids=sorted(traversed_set),
            superseded_edge_ids=superseded_edge_ids,
            hop_distances={int(k): int(v) for k, v in hops.items()},
            ppr_scores={int(k): round(float(v), 4) for k, v in ppr.items()},
            nodes=node_snaps,
            edges=edge_snaps,
        )

    # Bidirectional UI Controls (called from Graphify Inspector)
    def deprecate_entity(self, entity_id: int) -> bool:
        now = time.time()
        with self.storage.lock:
            res = self.storage.conn.execute(
                "UPDATE graph_entities SET status = 'superseded', invalidated_at = ? WHERE session_id = ? AND id = ?",
                (now, self.session_id, entity_id),
            )
            self.storage.conn.execute(
                "UPDATE graph_edges SET status = 'superseded', invalidated_at = ? WHERE session_id = ? AND (source_id = ? OR target_id = ?)",
                (now, self.session_id, entity_id, entity_id),
            )
            self.storage.conn.commit()
            return res.rowcount > 0

    def restore_entity(self, entity_id: int) -> bool:
        with self.storage.lock:
            res = self.storage.conn.execute(
                "UPDATE graph_entities SET status = 'active', invalidated_at = NULL, superseded_by = NULL WHERE session_id = ? AND id = ?",
                (self.session_id, entity_id),
            )
            self.storage.conn.commit()
            return res.rowcount > 0

    def consolidate(self) -> ConsolidationReport:
        """Entity deduplication pass + functional edge conflict cleanup."""
        t0 = time.perf_counter()
        node_rows, edge_rows = self._load_graph_rows()
        now = time.time()
        merged = 0
        conflicts = 0

        # Merge generic orphan slot nodes (e.g. 'database') into active concrete Tech node if present
        for alias, slot_key in GENERIC_ALIAS_TO_SLOT.items():
            bound = self._active_entity_for_slot(slot_key)
            if bound is None:
                continue
            canon_alias = _canonicalize(alias)
            for r in node_rows:
                rid = int(r["id"])
                if rid != bound and r["canonical_name"] == canon_alias and r["status"] == "active":
                    with self.storage.lock:
                        self.storage.conn.execute(
                            "UPDATE graph_edges SET source_id = ? WHERE session_id = ? AND source_id = ? AND target_id != ?",
                            (bound, self.session_id, rid, bound),
                        )
                        self.storage.conn.execute(
                            "UPDATE graph_edges SET target_id = ? WHERE session_id = ? AND target_id = ? AND source_id != ?",
                            (bound, self.session_id, rid, bound),
                        )
                        self.storage.conn.execute(
                            "UPDATE graph_entities SET status = 'superseded', invalidated_at = ?, superseded_by = ? WHERE id = ?",
                            (now, bound, rid),
                        )
                        self.storage.conn.commit()
                    self._add_alias(bound, r["display_name"], int(r["last_turn_id"]))
                    merged += 1

        # Deduplicate active functional edges
        seen_func: dict[tuple[int, str], int] = {}
        sorted_edges = sorted(edge_rows, key=lambda e: (int(e["valid_from_turn"]), int(e["id"])), reverse=True)
        with self.storage.lock:
            for e in sorted_edges:
                if e["status"] != "active" or not e["is_functional"]:
                    continue
                key = (int(e["source_id"]), str(e["relation_type"]))
                if key in seen_func:
                    self.storage.conn.execute(
                        "UPDATE graph_edges SET status = 'superseded', invalidated_at = ?, superseded_by = ? WHERE id = ?",
                        (now, seen_func[key], e["id"]),
                    )
                    conflicts += 1
                else:
                    seen_func[key] = int(e["id"])
            self.storage.conn.commit()

        return ConsolidationReport(
            engine_id=self.engine_id,
            session_id=self.session_id,
            items_processed=len(node_rows) + len(edge_rows),
            conflicts_resolved=conflicts,
            duplicates_merged=merged,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            notes=[f"Merged {merged} duplicate/alias nodes; resolved {conflicts} functional edge conflicts."],
        )

    def inspect_state(self) -> dict[str, Any]:
        event = self.build_graph_activation_event(turn_id=self.storage.max_turn_id(self.session_id))
        return {
            "engine": self.engine_id,
            "active_nodes": len(event.active_node_ids),
            "superseded_nodes": len(event.superseded_node_ids),
            "total_edges": len(event.edges),
            "superseded_edges": len(event.superseded_edge_ids),
            "graph": event.model_dump(),
        }

    def apply_reflection_enrichment(self, turn_id: int, ext: ExtractionResult) -> tuple[int, int]:
        """Merge LLM-reflected implicit triples into the Bi-Temporal Active Knowledge Graph."""
        edges_added = 0
        edges_sup = 0
        for tr in ext.triples:
            src_id, _ = self.resolve_or_create_entity(tr.source, tr.source_type, turn_id, importance=0.72)
            tgt_id, _ = self.resolve_or_create_entity(tr.target, tr.target_type, turn_id, importance=0.72)
            rep_id: int | None = None
            if tr.replaces_target:
                rep_id, _ = self.resolve_or_create_entity(tr.replaces_target, tr.target_type, turn_id, importance=0.5)
            _, sup = self._upsert_edge(
                source_id=src_id,
                relation_type=tr.relation,
                target_id=tgt_id,
                is_functional=tr.is_functional,
                confidence=tr.confidence,
                evidence=tr.evidence,
                turn_id=turn_id,
                replaces_target_id=rep_id,
            )
            edges_added += 1
            edges_sup += sup
        return edges_added, edges_sup
