"""Unified Strategy Pattern interface (`BaseMemorySystem`) and Hot-Swap `MemoryEngine` facade.

Supports:
  - Strict abstract contract across Systems A, B, C (and Phase 4 Hybrid B+C).
  - Hot-swapping between architectures mid-session with automatic incremental backfill
    from `raw_turns` so zero conversational context is lost on switch.
  - Non-blocking asynchronous Write-Path worker (`enqueue_ingest` / `flush_writes`)
    decoupling ingestion & consolidation latency from the Read-Path.
"""

from __future__ import annotations

import asyncio
import queue
import threading
import time
from abc import ABC, abstractmethod
from typing import Any

from .embeddings import HybridLocalEmbedder, LocalEmbedder
from .extractor import DualPathExtractor, ExtractionResult
from .reflection import IdleReflectionWorker
from .storage import MemoryStorage, resolve_memory_scope
from .task_state import TaskStateManager
from .token_budget import PromptAssembler, TokenBudgetManager, TokenCounter
from .types import (
    ActiveTaskState,
    AssembledPrompt,
    ConsolidationReport,
    EngineId,
    GraphActivationEvent,
    IngestReport,
    MemoryContextBundle,
    PromptLayoutMode,
    Role,
)


class BaseMemorySystem(ABC):
    """Abstract contract implemented by every persistent memory architecture."""

    engine_id: EngineId

    def __init__(
        self,
        *,
        session_id: str,
        storage: MemoryStorage,
        embedder: LocalEmbedder,
        extractor: DualPathExtractor,
        task_manager: TaskStateManager,
        budget_manager: TokenBudgetManager,
    ) -> None:
        self.session_id = session_id
        self.storage = storage
        self.embedder = embedder
        self.extractor = extractor
        self.task_manager = task_manager
        self.budget_manager = budget_manager
        self._indexed_up_to_turn: int = self._detect_indexed_turn()

    def _detect_indexed_turn(self) -> int:
        """Recover high-water indexed turn from persistent SQLite tables after app restart."""
        with self.storage.lock:
            if self.engine_id == "system_a":
                row = self.storage.conn.execute(
                    "SELECT MAX(source_turn_id) AS m FROM archival_entries WHERE session_id = ?",
                    (self.session_id,),
                ).fetchone()
            elif self.engine_id == "system_b":
                row = self.storage.conn.execute(
                    "SELECT MAX(source_turn_id) AS m FROM memory_items WHERE session_id = ?",
                    (self.session_id,),
                ).fetchone()
            elif self.engine_id == "system_c":
                row = self.storage.conn.execute(
                    "SELECT MAX(last_turn_id) AS m FROM graph_entities WHERE session_id = ?",
                    (self.session_id,),
                ).fetchone()
            else:
                r1 = self.storage.conn.execute(
                    "SELECT MAX(source_turn_id) AS m FROM memory_items WHERE session_id = ?",
                    (self.session_id,),
                ).fetchone()
                r2 = self.storage.conn.execute(
                    "SELECT MAX(last_turn_id) AS m FROM graph_entities WHERE session_id = ?",
                    (self.session_id,),
                ).fetchone()
                m1 = int(r1["m"]) if r1 and r1["m"] is not None else 0
                m2 = int(r2["m"]) if r2 and r2["m"] is not None else 0
                return min(m1, m2)
        return int(row["m"]) if row and row["m"] is not None else 0

    @abstractmethod
    def ingest(
        self,
        turn_id: int,
        role: Role,
        content: str,
        metadata: dict[str, Any] | None = None,
    ) -> IngestReport:
        """Process a single turn into this architecture's persistent structures."""

    @abstractmethod
    def retrieve(
        self,
        query: str,
        active_task_state: ActiveTaskState,
        token_budget: int,
        *,
        current_turn_id: int | None = None,
    ) -> MemoryContextBundle:
        """Retrieve budget-clamped formatted memory + explainability metadata."""

    @abstractmethod
    def consolidate(self) -> ConsolidationReport:
        """Run compression, deduplication, and temporal conflict resolution."""

    @abstractmethod
    def inspect_state(self) -> dict[str, Any]:
        """Return rich debug/UI state snapshot for Prism Memory & Graphify tabs."""

    def backfill_from_raw(self) -> int:
        """Hydrate this architecture from shared `raw_turns` after a hot-swap."""
        raw_turns = self.storage.get_raw_turns(self.session_id, from_turn=self._indexed_up_to_turn + 1)
        count = 0
        for rt in raw_turns:
            self.ingest(
                turn_id=rt.turn_id,
                role=rt.role,
                content=rt.content,
                metadata={**rt.metadata, "_backfill": True},
            )
            count += 1
        return count


class MemoryEngine:
    """Unified multi-architecture facade supporting cross-session project scope, hot-swap,
    KV-safe prompt assembly, non-blocking Write-Path, and Idle LLM Reflection.
    """

    def __init__(
        self,
        *,
        session_id: str,
        storage: MemoryStorage,
        systems: dict[EngineId, BaseMemorySystem],
        project_key: str = "default",
        active_engine: EngineId = "hybrid_bc",
        embedder: LocalEmbedder | None = None,
        extractor: DualPathExtractor | None = None,
        task_manager: TaskStateManager | None = None,
        budget_manager: TokenBudgetManager | None = None,
        prompt_assembler: PromptAssembler | None = None,
        reflection_worker: IdleReflectionWorker | None = None,
        auto_consolidate_every: int = 6,
    ) -> None:
        scope_id, norm_project_key, is_project_scoped = resolve_memory_scope(session_id, project_key)
        self.chat_session_id = session_id
        self.project_key = norm_project_key
        self.scope_id = scope_id
        self.session_id = scope_id
        self.is_project_scoped = is_project_scoped

        self.storage = storage
        self.embedder = embedder or HybridLocalEmbedder()
        self.extractor = extractor or DualPathExtractor()
        self.counter = TokenCounter()
        self.budget_manager = budget_manager or TokenBudgetManager(self.counter)
        self.task_manager = task_manager or TaskStateManager(self.storage, self.counter)
        self.prompt_assembler = prompt_assembler or PromptAssembler(counter=self.counter)
        self.reflection_worker = reflection_worker
        self.systems: dict[EngineId, BaseMemorySystem] = dict(systems)
        self.auto_consolidate_every = max(1, auto_consolidate_every)
        self._ingested_since_consolidate = 0
        self._last_bundle: MemoryContextBundle | None = None
        self._last_graph_event: GraphActivationEvent | None = None

        if active_engine not in self.systems and self.systems:
            active_engine = next(iter(self.systems))
        self.active_engine_id: EngineId = active_engine
        self.storage.ensure_session(self.scope_id, project_key=self.project_key, active_engine=active_engine)

        # Dedicated background thread for non-blocking Write-Path (works in sync & async apps)
        self._write_queue: queue.Queue[tuple[int, Role, str, dict[str, Any] | None, bool, str] | None] = queue.Queue()
        self._write_errors: list[str] = []
        self._write_reports: list[IngestReport] = []
        self._worker_lock = threading.Lock()
        self._write_guard = threading.RLock()
        self._forgotten = False
        self._worker_thread: threading.Thread | None = None

    @property
    def active_system(self) -> BaseMemorySystem:
        return self.systems[self.active_engine_id]

    def register_system(self, system: BaseMemorySystem) -> None:
        self.systems[system.engine_id] = system

    def hot_swap(self, target_engine: EngineId, *, backfill: bool = True) -> dict[str, Any]:
        """Switch active memory architecture without losing session history or task state."""
        if target_engine not in self.systems:
            raise KeyError(f"Memory engine '{target_engine}' is not registered.")
        self.flush_writes()
        previous = self.active_engine_id
        self.active_engine_id = target_engine
        self.storage.set_active_engine(self.session_id, target_engine)
        backfilled = 0
        if backfill:
            backfilled = self.active_system.backfill_from_raw()
        return {
            "session_id": self.session_id,
            "previous_engine": previous,
            "active_engine": target_engine,
            "turns_backfilled": backfilled,
            "state_epoch": self.storage.get_state_epoch(self.session_id),
        }

    def ingest(
        self,
        turn_id: int,
        role: Role,
        content: str,
        metadata: dict[str, Any] | None = None,
        *,
        sync_all_engines: bool = False,
        origin_session_id: str | None = None,
        enqueue_reflection: bool = True,
    ) -> IngestReport:
        """Synchronous Write-Path ingestion (persists raw turn + updates active system)."""
        with self._write_guard:
            if self._forgotten:
                raise RuntimeError("project_memory_deleted")
            return self._ingest(
                turn_id, role, content, metadata,
                sync_all_engines=sync_all_engines, origin_session_id=origin_session_id, enqueue_reflection=enqueue_reflection,
            )

    def forget(self) -> bool:
        """Delete this project's memory. Whatever was still being written or thought about is discarded."""
        self.flush_writes()
        with self._write_guard:
            self._forgotten = True
            deleted = self.storage.forget_scope(self.scope_id)
        self.shutdown()
        return deleted

    def _ingest(
        self,
        turn_id: int,
        role: Role,
        content: str,
        metadata: dict[str, Any] | None,
        *,
        sync_all_engines: bool,
        origin_session_id: str | None,
        enqueue_reflection: bool,
    ) -> IngestReport:
        origin = origin_session_id or self.chat_session_id
        global_turn_id = (
            self.storage.resolve_global_turn_id(self.scope_id, origin, turn_id)
            if self.is_project_scoped
            else turn_id
        )
        if any(turn.role == role and turn.content == content for turn in self.storage.fetch_raw_turn(self.scope_id, global_turn_id)):
            # The app saves a message as soon as it is written and again with the answer.
            return IngestReport(session_id=self.scope_id, turn_id=global_turn_id, role=role, engine_id=self.active_engine_id)
        tok_count = self.counter.count(content)
        self.storage.save_raw_turn(
            self.scope_id,
            global_turn_id,
            role,
            content,
            tok_count,
            metadata,
            origin_session_id=origin,
            local_turn_id=turn_id,
        )

        if sync_all_engines:
            active_report: IngestReport | None = None
            for eid, sys_impl in self.systems.items():
                rep = sys_impl.ingest(global_turn_id, role, content, metadata)
                if eid == self.active_engine_id:
                    active_report = rep
            report = active_report or self.active_system.ingest(global_turn_id, role, content, metadata)
        else:
            report = self.active_system.ingest(global_turn_id, role, content, metadata)

        self._ingested_since_consolidate += 1
        if self._ingested_since_consolidate >= self.auto_consolidate_every:
            self._ingested_since_consolidate = 0
            self.active_system.consolidate()
            self.storage.checkpoint_wal()

        # Enqueue optional Idle LLM Reflection without blocking Write-Path or user TTFT
        if enqueue_reflection and self.reflection_worker is not None and not (metadata and metadata.get("_backfill")):
            self.reflection_worker.enqueue(self, global_turn_id, role, content)

        return report

    def apply_reflection_extraction(self, turn_id: int, role: str, ext: ExtractionResult) -> dict[str, int]:
        """Merge verified implicit facts/triples from Idle LLM Reflection into Task Anchor + B + C."""
        with self._write_guard:
            if self._forgotten:
                return {"facts_added": 0, "triples_added": 0, "conflicts_resolved": 0}
            return self._apply_reflection(turn_id, role, ext)

    def _apply_reflection(self, turn_id: int, role: str, ext: ExtractionResult) -> dict[str, int]:
        _, _, _ = self.task_manager.apply_extraction(self.scope_id, turn_id, ext, role=role)
        facts_added = 0
        triples_added = 0
        conflicts = 0
        if "hybrid_bc" in self.systems and hasattr(self.systems["hybrid_bc"], "apply_reflection_enrichment"):
            counts = self.systems["hybrid_bc"].apply_reflection_enrichment(turn_id, ext)  # type: ignore[attr-defined]
            facts_added = counts["facts_added"]
            triples_added = counts["triples_added"]
            conflicts = counts["conflicts_resolved"]
        else:
            if "system_b" in self.systems and hasattr(self.systems["system_b"], "apply_reflection_enrichment"):
                fa, fs = self.systems["system_b"].apply_reflection_enrichment(turn_id, ext)  # type: ignore[attr-defined]
                facts_added += fa
                conflicts += fs
            if "system_c" in self.systems and hasattr(self.systems["system_c"], "apply_reflection_enrichment"):
                ta, ts = self.systems["system_c"].apply_reflection_enrichment(turn_id, ext)  # type: ignore[attr-defined]
                triples_added += ta
                conflicts += ts
        return {
            "facts_added": facts_added,
            "triples_added": triples_added,
            "conflicts_resolved": conflicts,
        }

    # ------------------------------------------------------------------
    # Non-Blocking Async Write-Path Worker (Read/Write Separation)
    # ------------------------------------------------------------------
    def _ensure_worker(self) -> None:
        with self._worker_lock:
            if self._worker_thread is not None and self._worker_thread.is_alive():
                return
            self._worker_thread = threading.Thread(
                target=self._worker_loop,
                name=f"prism-mem-writer-{self.session_id[:8]}",
                daemon=True,
            )
            self._worker_thread.start()

    def _worker_loop(self) -> None:
        while True:
            item = self._write_queue.get()
            if item is None:
                self._write_queue.task_done()
                return
            turn_id, role, content, metadata, sync_all, origin = item
            try:
                rep = self.ingest(
                    turn_id,
                    role,
                    content,
                    metadata,
                    sync_all_engines=sync_all,
                    origin_session_id=origin,
                )
                self._write_reports.append(rep)
                if len(self._write_reports) > 100:
                    self._write_reports = self._write_reports[-100:]
            except Exception as exc:
                self._write_errors.append(f"turn {turn_id}: {exc}")
            finally:
                self._write_queue.task_done()

    def ingest_background(
        self,
        turn_id: int,
        role: Role,
        content: str,
        metadata: dict[str, Any] | None = None,
        *,
        sync_all_engines: bool = False,
        origin_session_id: str | None = None,
    ) -> float:
        """Enqueue turn on background Write-Path; returns enqueue latency in ms (<0.5 ms)."""
        t0 = time.perf_counter()
        self._ensure_worker()
        self._write_queue.put((turn_id, role, content, metadata, sync_all_engines, origin_session_id or self.chat_session_id))
        return round((time.perf_counter() - t0) * 1000.0, 3)

    def flush_writes(self, timeout_s: float = 10.0) -> None:
        """Wait until all queued background writes complete."""
        deadline = time.perf_counter() + timeout_s
        while not self._write_queue.empty() and time.perf_counter() < deadline:
            time.sleep(0.005)
        if self._worker_thread is not None and self._worker_thread.is_alive():
            self._write_queue.join()

    async def ingest_async(
        self,
        turn_id: int,
        role: Role,
        content: str,
        metadata: dict[str, Any] | None = None,
    ) -> IngestReport:
        """Async coroutine wrapper executing Write-Path off the asyncio event loop."""
        return await asyncio.to_thread(self.ingest, turn_id, role, content, metadata)

    def shutdown(self) -> None:
        if self._worker_thread is not None and self._worker_thread.is_alive():
            self._write_queue.put(None)
            self._worker_thread.join(timeout=3.0)

    # ------------------------------------------------------------------
    # Read-Path Retrieval & KV-Safe Prompt Assembly
    # ------------------------------------------------------------------
    def get_task_state(self) -> ActiveTaskState:
        return self.task_manager.load(self.session_id)

    def retrieve(
        self,
        query: str,
        token_budget: int = 1600,
        *,
        active_task_state: ActiveTaskState | None = None,
        current_turn_id: int | None = None,
    ) -> MemoryContextBundle:
        task_state = active_task_state or self.get_task_state()
        turn_ref = current_turn_id if current_turn_id is not None else self.storage.max_turn_id(self.session_id) + 1
        bundle = self.active_system.retrieve(
            query=query,
            active_task_state=task_state,
            token_budget=token_budget,
            current_turn_id=turn_ref,
        )
        self._last_bundle = bundle
        if bundle.graph_activation is not None:
            self._last_graph_event = bundle.graph_activation
        with self._write_guard:
            if not self._forgotten:
                self.storage.record_trace(
                    session_id=self.session_id,
                    turn_id=turn_ref,
                    engine_name=self.active_engine_id,
                    query_text=query[:300],
                    tokens_used=bundle.tokens_used,
                    latency_ms=bundle.latency_ms,
                    payload={
                        "retrieved_count": len(bundle.retrieved_items),
                        "temporal_mode": bundle.temporal_mode,
                        "state_epoch": bundle.state_epoch,
                        "graph_anchors": bundle.graph_activation.anchor_node_ids if bundle.graph_activation else [],
                        "graph_retrieved": bundle.graph_activation.retrieved_node_ids if bundle.graph_activation else [],
                    },
                )
        return bundle

    def assemble_prompt(
        self,
        *,
        static_system_prompt: str,
        query: str,
        token_budget: int = 1600,
        ephemeral_context: str = "",
        layout_mode: PromptLayoutMode | None = None,
        bundle: MemoryContextBundle | None = None,
        origin_session_id: str | None = None,
    ) -> tuple[AssembledPrompt, MemoryContextBundle]:
        ctx_bundle = bundle or self.retrieve(query, token_budget=token_budget)
        origin = origin_session_id or self.chat_session_id
        history = (
            self.storage.get_raw_turns(self.scope_id, origin_session_id=origin)
            if self.is_project_scoped
            else self.storage.get_raw_turns(self.scope_id)
        )
        assembled = self.prompt_assembler.assemble(
            session_id=origin,
            static_system_prompt=static_system_prompt,
            bundle=ctx_bundle,
            history=history,
            current_user_query=query,
            ephemeral_context=ephemeral_context,
            layout_mode=layout_mode,
        )
        return assembled, ctx_bundle

    def consolidate(self) -> ConsolidationReport:
        self.flush_writes()
        report = self.active_system.consolidate()
        self.storage.checkpoint_wal()
        return report

    def inspect_state(self) -> dict[str, Any]:
        return {
            "session_id": self.scope_id,
            "chat_session_id": self.chat_session_id,
            "project_key": self.project_key,
            "is_project_scoped": self.is_project_scoped,
            "linked_sessions_count": self.storage.count_origin_sessions(self.scope_id),
            "active_engine": self.active_engine_id,
            "registered_engines": list(self.systems.keys()),
            "neural_embedder": getattr(self.embedder, "model_name", type(self.embedder).__name__),
            "neural_embedder_active": bool(getattr(self.embedder, "is_neural", False)),
            "state_epoch": self.storage.get_state_epoch(self.scope_id),
            "db_size_bytes": self.storage.db_size_bytes(),
            "task_state": self.get_task_state().model_dump(),
            "write_queue_pending": self._write_queue.qsize(),
            "write_errors": list(self._write_errors[-10:]),
            "reflection": self.reflection_worker.snapshot() if self.reflection_worker else None,
            "engine_state": self.active_system.inspect_state(),
            "last_graph_activation": self._last_graph_event.model_dump() if self._last_graph_event else None,
        }
