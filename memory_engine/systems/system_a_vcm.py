"""Sistema A — Virtual Context Manager (OS / MemGPT-style Hierarchical Paged Memory).

Three-tier hierarchy:
  - Tier 1 (Core Memory — fixed ~800 token budget, always in Block 1):
      Editable canonical pages (`user_profile`, `project_context`, `active_task_state`).
  - Tier 2 (Recall Buffer — sliding/chunked window + Anchored Summaries):
      Evicted turns are compressed into anchored summaries pointing back to raw `turn_id`s
      stored immutably in SQLite `raw_turns`.
  - Tier 3 (Archival Storage):
      Persistent searchable long-term store with bi-temporal `slot_key` superseding.

Key mechanism:
  - Resilient command executor for `memory_replace`, `memory_append`, `archival_search`,
    `archival_insert`, and `fetch_raw_turn` with deterministic self-healing fallback when
    a small local LLM (7B-32B) emits no commands or malformed JSON.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

import numpy as np

from ..base import BaseMemorySystem
from ..embeddings import (
    batch_cosine,
    blob_to_vec,
    calibrate_cosine,
    detect_temporal_intent,
    embed_query_text,
    strip_accents,
    vec_to_blob,
)
from ..extractor import MemoryCommand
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

CORE_PAGE_CAPS: dict[str, int] = {
    "user_profile": 180,
    "project_context": 340,
    "active_task_state": 280,
}  # Total = 800 tokens hard ceiling

_USER_PREF_RE = re.compile(
    r"\b(?:preferisco|mi\s+chiamo|sono\s+un[oa]?|usa\s+sempre|rispondi\s+in|i\s+prefer|my\s+name\s+is|i\s+am\s+a|always\s+respond\s+in)\b.{4,140}",
    re.IGNORECASE,
)


class VirtualContextMemorySystem(BaseMemorySystem):
    """Sistema A: Hierarchical paged memory inspired by OS virtual memory / MemGPT."""

    engine_id: EngineId = "system_a"

    def __init__(
        self,
        *,
        recall_window_turns: int = 12,
        recall_chunk_size: int = 6,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.recall_window_turns = max(4, recall_window_turns)
        self.recall_chunk_size = max(2, recall_chunk_size)
        self._ensure_core_pages()

    def _ensure_core_pages(self) -> None:
        self.storage.ensure_session(self.session_id)
        now = time.time()
        with self.storage.lock:
            for name, cap in CORE_PAGE_CAPS.items():
                self.storage.conn.execute(
                    """
                    INSERT OR IGNORE INTO core_memory_blocks
                        (session_id, block_name, content, max_tokens, version, updated_turn_id, updated_at)
                    VALUES (?, ?, '', ?, 1, 0, ?)
                    """,
                    (self.session_id, name, cap, now),
                )
            self.storage.conn.commit()

    def _get_page(self, block_name: str) -> str:
        with self.storage.lock:
            row = self.storage.conn.execute(
                "SELECT content FROM core_memory_blocks WHERE session_id = ? AND block_name = ?",
                (self.session_id, block_name),
            ).fetchone()
            return str(row["content"]) if row else ""

    def _set_page(self, block_name: str, content: str, turn_id: int) -> bool:
        if block_name not in CORE_PAGE_CAPS:
            block_name = "project_context"
        cap = CORE_PAGE_CAPS[block_name]
        clamped = self.budget_manager.counter.truncate(content.strip(), cap, preserve_lines=True)
        prev = self._get_page(block_name)
        if clamped == prev:
            return False
        now = time.time()
        with self.storage.lock:
            self.storage.conn.execute(
                """
                UPDATE core_memory_blocks
                SET content = ?, version = version + 1, updated_turn_id = ?, updated_at = ?
                WHERE session_id = ? AND block_name = ?
                """,
                (clamped, turn_id, now, self.session_id, block_name),
            )
            self.storage.conn.commit()
        return True

    def _upsert_project_kv(self, key: str, value: str, turn_id: int, *, replaces_value: str | None = None) -> bool:
        """Deterministically replace or append a canonical `key: value` line in project_context."""
        current = self._get_page("project_context")
        lines = [ln.strip() for ln in current.splitlines() if ln.strip()]
        prefix = f"{key}:"
        rep_low = replaces_value.strip().lower() if replaces_value else ""
        resolved_key = key
        replaced = False
        out: list[str] = []
        for ln in lines:
            k_part, _, v_part = ln.partition(":")
            matches_key = ln.lower().startswith(prefix.lower())
            matches_rep = bool(rep_low and v_part.strip().lower() == rep_low)
            if matches_key or matches_rep:
                if matches_rep and resolved_key.startswith("choice:") and not k_part.strip().lower().startswith("choice:"):
                    resolved_key = k_part.strip()
                if not replaced:
                    out.append(f"{resolved_key}: {value}")
                    replaced = True
            else:
                out.append(ln)
        if not replaced:
            out.append(f"{resolved_key}: {value}")
        # Canonical sorted order guarantees stable KV-Cache prefix
        out.sort(key=lambda s: s.lower())
        return self._set_page("project_context", "\n".join(out), turn_id)

    def _insert_archival(
        self,
        *,
        turn_id: int,
        content: str,
        slot_key: str | None = None,
        replaces_value: str | None = None,
        tags: list[str] | None = None,
    ) -> tuple[int, int]:
        """Insert an archival record and deterministically supersede prior active records on same slot/value."""
        now = time.time()
        self.embedder.observe_document(content)
        vec = self.embedder.embed(content)
        blob = vec_to_blob(vec)
        superseded = 0
        with self.storage.lock:
            cur = self.storage.conn.execute(
                """
                INSERT INTO archival_entries (
                    session_id, source_turn_id, slot_key, content, tags_json,
                    embedding, status, valid_from, invalidated_at, superseded_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'active', ?, NULL, NULL, ?)
                """,
                (
                    self.session_id,
                    turn_id,
                    slot_key,
                    content.strip(),
                    json.dumps(tags or [], ensure_ascii=False),
                    blob,
                    now,
                    now,
                ),
            )
            new_id = int(cur.lastrowid)
            if slot_key:
                res = self.storage.conn.execute(
                    """
                    UPDATE archival_entries
                    SET status = 'superseded', invalidated_at = ?, superseded_by = ?
                    WHERE session_id = ? AND slot_key = ? AND status = 'active' AND id != ?
                    """,
                    (now, new_id, self.session_id, slot_key, new_id),
                )
                superseded += res.rowcount
            if replaces_value:
                res2 = self.storage.conn.execute(
                    """
                    UPDATE archival_entries
                    SET status = 'superseded', invalidated_at = ?, superseded_by = ?
                    WHERE session_id = ? AND status = 'active' AND id != ?
                      AND content LIKE ? COLLATE NOCASE
                    """,
                    (now, new_id, self.session_id, new_id, f"% {replaces_value}%"),
                )
                superseded += res2.rowcount
            self.storage.conn.commit()
        return new_id, superseded

    # ------------------------------------------------------------------
    # Explicit OS Memory Tools (callable by LLM directives or directly)
    # ------------------------------------------------------------------
    def execute_command(self, cmd: MemoryCommand, turn_id: int) -> dict[str, Any]:
        if cmd.op == "memory_replace":
            section = cmd.section if cmd.section in CORE_PAGE_CAPS else "project_context"
            curr = self._get_page(section)
            if cmd.old_text and cmd.old_text in curr:
                updated = curr.replace(cmd.old_text, cmd.new_text)
            elif cmd.old_text and cmd.old_text.lower() in curr.lower():
                updated = re.sub(re.escape(cmd.old_text), cmd.new_text, curr, count=1, flags=re.IGNORECASE)
            else:
                updated = (curr + "\n" + cmd.new_text).strip() if cmd.new_text else curr
            changed = self._set_page(section, updated, turn_id)
            return {"op": cmd.op, "section": section, "changed": changed, "repaired": cmd.repaired}

        if cmd.op == "memory_append":
            section = cmd.section if cmd.section in CORE_PAGE_CAPS else "project_context"
            curr = self._get_page(section)
            if cmd.new_text.strip() and cmd.new_text.strip() not in curr:
                updated = (curr + "\n" + cmd.new_text.strip()).strip()
                changed = self._set_page(section, updated, turn_id)
            else:
                changed = False
            return {"op": cmd.op, "section": section, "changed": changed, "repaired": cmd.repaired}

        if cmd.op == "archival_insert":
            aid, sup = self._insert_archival(turn_id=turn_id, content=cmd.new_text, slot_key=cmd.slot_key)
            return {"op": cmd.op, "archival_id": aid, "superseded": sup, "repaired": cmd.repaired}

        if cmd.op == "archival_search":
            hits = self.archival_search(cmd.query, top_k=5)
            return {"op": cmd.op, "results": hits, "repaired": cmd.repaired}

        if cmd.op == "fetch_raw_turn":
            if cmd.turn_id is None:
                return {"op": cmd.op, "turns": [], "error": "missing_turn_id"}
            turns = self.fetch_raw_turn(cmd.turn_id)
            return {"op": cmd.op, "turns": turns, "repaired": cmd.repaired}

        return {"op": cmd.op, "error": "unsupported_op"}

    def fetch_raw_turn(self, turn_id: int) -> list[dict[str, Any]]:
        return [t.model_dump() for t in self.storage.fetch_raw_turn(self.session_id, turn_id)]

    def archival_search(
        self,
        query: str,
        *,
        top_k: int = 8,
        include_superseded: bool = False,
    ) -> list[dict[str, Any]]:
        status_sql = "" if include_superseded else "AND status = 'active'"
        with self.storage.lock:
            rows = self.storage.conn.execute(
                f"SELECT * FROM archival_entries WHERE session_id = ? {status_sql} ORDER BY id DESC",
                (self.session_id,),
            ).fetchall()
        if not rows:
            return []

        q_vec = embed_query_text(self.embedder, query)
        q_terms = {t for t in re.findall(r"[A-Za-z0-9_./:-]{2,}", strip_accents(query.lower()))}
        mat = np.vstack([blob_to_vec(r["embedding"]) for r in rows])
        sims = batch_cosine(q_vec, mat)

        scored: list[tuple[float, Any]] = []
        for idx, row in enumerate(rows):
            content_low = strip_accents(row["content"].lower())
            lex_hits = sum(1 for qt in q_terms if qt in content_low)
            lex_score = lex_hits / max(1, len(q_terms))
            cal_sim = calibrate_cosine(float(sims[idx]), self.embedder)
            score = 0.65 * cal_sim + 0.35 * lex_score
            if row["status"] == "superseded" and not include_superseded:
                continue
            scored.append((score, row))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        out: list[dict[str, Any]] = []
        for score, r in scored[:top_k]:
            out.append({
                "id": int(r["id"]),
                "source_turn_id": int(r["source_turn_id"]),
                "slot_key": r["slot_key"],
                "content": r["content"],
                "status": r["status"],
                "score": round(score, 4),
            })
        return out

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
        self._ensure_core_pages()
        ext = self.extractor.extract(content, role=role)
        toks = self.budget_manager.counter.count(content)

        # 1. Update canonical ACTIVE_TASK_STATE & mirror to Core Memory page
        state, state_changed, epoch = self.task_manager.apply_extraction(
            self.session_id, turn_id, ext, role=role
        )
        self._set_page("active_task_state", state.render_canonical(), turn_id)

        items_added = 0
        items_superseded = 0
        applied_cmds: list[str] = []

        # 2. Apply any explicit memory commands (resilient parser)
        for cmd in ext.memory_commands:
            res = self.execute_command(cmd, turn_id)
            applied_cmds.append(f"{cmd.op}{'(repaired)' if cmd.repaired else ''}")
            if cmd.op == "archival_insert":
                items_added += 1
                items_superseded += int(res.get("superseded", 0))

        # 3. Deterministic self-healing fallback (so 7B models without tool calls still work!)
        if role == "user":
            pref_match = _USER_PREF_RE.search(content)
            if pref_match:
                curr_prof = self._get_page("user_profile")
                pref_line = pref_match.group(0).strip(" .")
                if pref_line.lower() not in curr_prof.lower():
                    self._set_page("user_profile", (curr_prof + "\n- " + pref_line).strip(), turn_id)

        for dec in ext.decisions:
            self._upsert_project_kv(dec.fact_key, dec.value, turn_id, replaces_value=dec.replaces_value)
            arch_text = (
                f"[T{turn_id}] Decision {dec.fact_key} = {dec.value}"
                + (f" (replaces {dec.replaces_value})" if dec.replaces_value else "")
                + f" | {dec.evidence}"
            )
            _, sup = self._insert_archival(
                turn_id=turn_id,
                content=arch_text,
                slot_key=dec.fact_key,
                replaces_value=dec.replaces_value,
                tags=["decision", dec.fact_key],
            )
            items_added += 1
            items_superseded += sup

        # Index code chunks compactly in Archival Storage so long files don't overflow truncation
        for ch in ext.code_chunks:
            loc = f"{ch.file_path} :: {ch.symbol}" if ch.file_path else ch.symbol
            chunk_text = f"[CODE T{turn_id} {loc}] " + " | ".join(ln.strip() for ln in ch.body.splitlines() if ln.strip())
            _, sup = self._insert_archival(
                turn_id=turn_id,
                content=chunk_text,
                tags=["code", ch.file_path, *ch.identifiers[:4]],
            )
            items_added += 1
            items_superseded += sup

        for tr in ext.triples:
            slot = f"rel:{strip_accents(tr.source.lower())}:{tr.relation.lower()}" if tr.is_functional else None
            rel_text = f"[T{turn_id}] {tr.source} -[{tr.relation}]-> {tr.target} | {tr.evidence}"
            _, sup = self._insert_archival(
                turn_id=turn_id,
                content=rel_text,
                slot_key=slot,
                tags=["relation", tr.relation.lower()],
            )
            items_added += 1
            items_superseded += sup

        if not ext.decisions and not ext.triples and (ext.importance >= 0.50 or ext.identifiers or ext.constraints):
            _, sup = self._insert_archival(
                turn_id=turn_id,
                content=f"[T{turn_id}] ({role}) {content.strip()}",
                tags=["salient"] + ext.identifiers[:4],
            )
            items_added += 1
            items_superseded += sup

        # 4. Compress evicted recall chunks into Anchored Summaries when window overflows
        self._maybe_compress_recall_buffer(turn_id)
        self._indexed_up_to_turn = max(self._indexed_up_to_turn, turn_id)

        return IngestReport(
            session_id=self.session_id,
            turn_id=turn_id,
            role=role,
            engine_id=self.engine_id,
            tokens_ingested=toks,
            items_added=items_added,
            items_superseded=items_superseded,
            commands_applied=applied_cmds,
            task_state_changed=state_changed,
            state_epoch=epoch,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    def _maybe_compress_recall_buffer(self, current_turn_id: int) -> int:
        """Compress turns older than the recall window into anchored summaries with turn_id pointers."""
        with self.storage.lock:
            row = self.storage.conn.execute(
                "SELECT MAX(end_turn_id) AS last_end FROM recall_summaries WHERE session_id = ?",
                (self.session_id,),
            ).fetchone()
            last_end = int(row["last_end"]) if row and row["last_end"] is not None else 0

        cutoff = current_turn_id - self.recall_window_turns
        if cutoff - last_end < self.recall_chunk_size:
            return 0

        chunk_start = last_end + 1
        chunk_end = last_end + self.recall_chunk_size
        turns = self.storage.get_raw_turns(self.session_id, from_turn=chunk_start, to_turn=chunk_end)
        if not turns:
            return 0

        anchor_turns: list[int] = []
        bullets: list[str] = []
        for rt in turns:
            ext = self.extractor.extract(rt.content, role=rt.role)
            if ext.decisions or ext.constraints or ext.goal_update or ext.triples or ext.identifiers or ext.importance >= 0.55:
                if rt.turn_id not in anchor_turns:
                    anchor_turns.append(rt.turn_id)
                snippet = re.sub(r"\s+", " ", rt.content).strip()
                if len(snippet) > 140:
                    snippet = snippet[:137] + "…"
                bullets.append(f"(T{rt.turn_id}) {snippet}")

        if not bullets:
            anchor_turns = [turns[0].turn_id]
            bullets = [f"(T{turns[0].turn_id}–T{turns[-1].turn_id}) Conversazione/digressione senza cambi di stato."]

        summary_text = f"[Turns #{chunk_start}–#{chunk_end} | ptr:{','.join(f'T{t}' for t in anchor_turns)}] " + " ; ".join(bullets[:5])
        toks = self.budget_manager.counter.count(summary_text)
        with self.storage.lock:
            self.storage.conn.execute(
                """
                INSERT INTO recall_summaries (
                    session_id, start_turn_id, end_turn_id, summary_text, anchor_turns_json, token_count, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self.session_id,
                    chunk_start,
                    chunk_end,
                    summary_text,
                    json.dumps(anchor_turns),
                    toks,
                    time.time(),
                ),
            )
            self.storage.conn.commit()
        return 1

    def retrieve(
        self,
        query: str,
        active_task_state: ActiveTaskState,
        token_budget: int,
        *,
        current_turn_id: int | None = None,
    ) -> MemoryContextBundle:
        t0 = time.perf_counter()
        self._ensure_core_pages()
        temporal_mode = detect_temporal_intent(query)
        include_sup = temporal_mode == "historical"

        core_cap, task_cap, retrieved_cap = self.budget_manager.allocate(
            token_budget, core_ratio=0.30, task_ratio=0.22, min_retrieved=160
        )

        # Tier 1: Core Memory (user_profile + project_context)
        profile = self._get_page("user_profile")
        proj_ctx = self._get_page("project_context")
        core_lines: list[str] = []
        if profile:
            core_lines.append("User Profile:\n" + profile)
        if proj_ctx:
            core_lines.append("Project Context:\n" + proj_ctx)
        core_text = "[CORE_MEMORY]\n" + ("\n".join(core_lines) if core_lines else "(empty)") + "\n[/CORE_MEMORY]"
        core_text = self.budget_manager.counter.truncate(core_text, min(core_cap, 520), preserve_lines=True)
        core_tokens = self.budget_manager.counter.count(core_text)

        # Task State Anchor
        task_text, task_tokens = self.task_manager.render_within_budget(active_task_state, min(task_cap, 280))

        # Tier 3: Archival search + Tier 2: Anchored Recall Summaries (+ pointer dereference for exact matches)
        arch_hits = self.archival_search(query, top_k=10, include_superseded=include_sup)
        candidate_lines: list[str] = []
        traces: list[RetrievedItemTrace] = []
        deref_turns: list[int] = []

        # Per-slot stale decision pairs + surgical sentence stripper (preserves unrelated active facts!)
        stale_pairs = build_stale_slot_pairs(active_task_state)

        def sanitize_text(text: str) -> str | None:
            if include_sup or not stale_pairs:
                return text
            return strip_stale_sentences(text, stale_pairs)

        for hit in arch_hits:
            if hit["score"] < 0.08:
                continue
            content_out = hit["content"]
            if hit["slot_key"] is None:
                cleaned = sanitize_text(content_out)
                if cleaned is None:
                    continue
                content_out = cleaned
            tag = "[SUPERSEDED] " if hit["status"] == "superseded" else ""
            line = f"- {tag}{content_out}"
            candidate_lines.append(line)
            traces.append(
                RetrievedItemTrace(
                    item_id=f"arch:{hit['id']}",
                    source="archival",
                    source_turn_id=hit["source_turn_id"],
                    score=hit["score"],
                    components={"archival_hybrid": hit["score"]},
                    status=hit["status"],
                    preview=content_out[:120],
                    tokens=self.budget_manager.counter.count(line),
                )
            )
            if hit["score"] >= 0.42 and hit["source_turn_id"] not in deref_turns:
                deref_turns.append(hit["source_turn_id"])

        # Tier 2 Anchored Recall Summaries matching query terms
        with self.storage.lock:
            summaries = self.storage.conn.execute(
                "SELECT * FROM recall_summaries WHERE session_id = ? ORDER BY end_turn_id DESC LIMIT 12",
                (self.session_id,),
            ).fetchall()
        q_terms = {t for t in re.findall(r"[A-Za-z0-9_./:-]{3,}", strip_accents(query.lower()))}
        for srow in summaries:
            s_low = strip_accents(srow["summary_text"].lower())
            overlap = sum(1 for qt in q_terms if qt in s_low) / max(1, len(q_terms))
            if overlap <= 0.0 and len(candidate_lines) >= 4:
                continue
            cleaned_sum = sanitize_text(str(srow["summary_text"]))
            if cleaned_sum is None:
                continue
            line = f"- {cleaned_sum}"
            candidate_lines.append(line)
            anchors = json.loads(srow["anchor_turns_json"] or "[]")
            traces.append(
                RetrievedItemTrace(
                    item_id=f"recall:{srow['id']}",
                    source="recall",
                    source_turn_id=int(anchors[0]) if anchors else int(srow["start_turn_id"]),
                    score=round(0.25 + overlap * 0.5, 4),
                    components={"recall_overlap": round(overlap, 4)},
                    status="active",
                    preview=cleaned_sum[:120],
                    tokens=self.budget_manager.counter.count(line),
                )
            )

        # Pointer dereference: fetch raw turn verbatim for top high-confidence anchor (max 2)
        for tid in deref_turns[:2]:
            for rt in self.storage.fetch_raw_turn(self.session_id, tid):
                if rt.role != "user":
                    continue
                cleaned_raw = sanitize_text(rt.content.strip())
                if cleaned_raw is None:
                    continue
                line = f"- [RAW_TURN T{tid}] {cleaned_raw}"
                candidate_lines.append(line)
                traces.append(
                    RetrievedItemTrace(
                        item_id=f"raw:{tid}",
                        source="recall_raw",
                        source_turn_id=tid,
                        score=0.55,
                        components={"pointer_deref": 1.0},
                        status="active",
                        preview=cleaned_raw[:120],
                        tokens=self.budget_manager.counter.count(line),
                    )
                )

        remaining_budget = max(64, token_budget - core_tokens - task_tokens)
        retrieved_text, retrieved_tokens, kept_idx = self.budget_manager.pack_lines(
            "[VIRTUAL_CONTEXT_RECALL]",
            candidate_lines,
            min(retrieved_cap + max(0, core_cap - core_tokens) + max(0, task_cap - task_tokens), remaining_budget),
            footer="[/VIRTUAL_CONTEXT_RECALL]",
        )
        kept_traces = [traces[i] for i in kept_idx if i < len(traces)]

        combined = "\n\n".join(p for p in (core_text, task_text, retrieved_text) if p)
        total_used = core_tokens + task_tokens + retrieved_tokens
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        return MemoryContextBundle(
            engine_id=self.engine_id,
            session_id=self.session_id,
            query=query,
            core_memory_text=core_text,
            task_state_text=task_text,
            retrieved_memory_text=retrieved_text,
            formatted_prompt_block=combined,
            state_epoch=active_task_state.state_epoch,
            tokens_used=total_used,
            core_tokens=core_tokens,
            task_state_tokens=task_tokens,
            retrieved_tokens=retrieved_tokens,
            token_budget=token_budget,
            latency_ms=latency_ms,
            temporal_mode=temporal_mode,
            retrieved_items=kept_traces,
            debug_meta={"archival_candidates": len(arch_hits), "recall_summaries": len(summaries)},
        )

    def consolidate(self) -> ConsolidationReport:
        t0 = time.perf_counter()
        max_t = self.storage.max_turn_id(self.session_id)
        compacted = 0
        while self._maybe_compress_recall_buffer(max_t):
            compacted += 1

        # Deduplicate exact active archival entries
        dups = 0
        with self.storage.lock:
            rows = self.storage.conn.execute(
                "SELECT id, content, slot_key FROM archival_entries WHERE session_id = ? AND status = 'active' ORDER BY id DESC",
                (self.session_id,),
            ).fetchall()
            seen: dict[str, int] = {}
            now = time.time()
            for r in rows:
                norm = re.sub(r"\[T\d+\]\s*", "", r["content"]).strip().lower()
                if norm in seen:
                    self.storage.conn.execute(
                        "UPDATE archival_entries SET status = 'superseded', invalidated_at = ?, superseded_by = ? WHERE id = ?",
                        (now, seen[norm], r["id"]),
                    )
                    dups += 1
                else:
                    seen[norm] = int(r["id"])
            self.storage.conn.commit()

        return ConsolidationReport(
            engine_id=self.engine_id,
            session_id=self.session_id,
            items_processed=len(rows),
            duplicates_merged=dups,
            pages_compacted=compacted,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            notes=[f"Compacted {compacted} recall chunks; deduplicated {dups} archival entries."],
        )

    def inspect_state(self) -> dict[str, Any]:
        with self.storage.lock:
            pages = [
                dict(r)
                for r in self.storage.conn.execute(
                    "SELECT block_name, content, max_tokens, version, updated_turn_id FROM core_memory_blocks WHERE session_id = ?",
                    (self.session_id,),
                ).fetchall()
            ]
            recall_count = self.storage.conn.execute(
                "SELECT COUNT(*) FROM recall_summaries WHERE session_id = ?", (self.session_id,)
            ).fetchone()[0]
            arch_active = self.storage.conn.execute(
                "SELECT COUNT(*) FROM archival_entries WHERE session_id = ? AND status = 'active'",
                (self.session_id,),
            ).fetchone()[0]
            arch_sup = self.storage.conn.execute(
                "SELECT COUNT(*) FROM archival_entries WHERE session_id = ? AND status = 'superseded'",
                (self.session_id,),
            ).fetchone()[0]
        return {
            "engine": self.engine_id,
            "core_pages": pages,
            "recall_summaries_count": int(recall_count),
            "archival_active_count": int(arch_active),
            "archival_superseded_count": int(arch_sup),
        }
