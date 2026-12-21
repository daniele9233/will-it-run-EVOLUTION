"""Local loopback HTTP+JSON sidecar for Prism Desktop (Tauri <-> Python Memory Engine D+).

Features:
  - Default engine: Sistema D+ (`hybrid_bc` with Multilingual Neural ONNX Embedder +
    Cross-Encoder Reranker + Bi-Temporal Graphify PPR + Async Idle LLM Reflection).
  - True Cross-Session Project Memory (`project_key`): every chat inside the same
    project folder/repo shares decisions, constraints, code chunks, and Graphify state
    persistently across app restarts!
  - Loopback-only (`127.0.0.1`) with per-boot bearer token (`PRISM_MEMORY_TOKEN`).
"""

from __future__ import annotations

import argparse
import os
import threading
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from .base import MemoryEngine
from .factory import create_memory_engine
from .neural import get_default_embedder, get_default_reranker
from .reflection import IdleReflectionWorker
from .storage import MemoryStorage, resolve_memory_scope
from .systems import ActiveGraphMemorySystem
from .types import EngineId, PromptLayoutMode, Role


class IngestRequest(BaseModel):
    session_id: str = "default"
    project_key: str = "default"
    turn_id: int
    role: Role
    content: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    background: bool = True
    sync_all_engines: bool = False


class RetrieveRequest(BaseModel):
    session_id: str = "default"
    project_key: str = "default"
    query: str
    token_budget: int = 1600
    current_turn_id: int | None = None
    engine_id: EngineId | None = None


class HotSwapRequest(BaseModel):
    session_id: str = "default"
    project_key: str = "default"
    target_engine: EngineId
    backfill: bool = True


class ConsolidateRequest(BaseModel):
    session_id: str = "default"
    project_key: str = "default"


class GraphMutateRequest(BaseModel):
    session_id: str = "default"
    project_key: str = "default"
    entity_id: int
    action: str  # "deprecate" | "restore"


class AssembleRequest(BaseModel):
    session_id: str = "default"
    project_key: str = "default"
    static_system_prompt: str
    query: str
    token_budget: int = 1600
    ephemeral_context: str = ""
    layout_mode: PromptLayoutMode = "cache_optimal"


class LlmRuntimeConfigRequest(BaseModel):
    endpoint_url: str = ""
    model_id: str = "prism-local"
    bearer_token: str = ""
    busy: bool | None = None


class ReflectNowRequest(BaseModel):
    session_id: str = "default"
    project_key: str = "default"
    turn_id: int | None = None
    role: Role = "user"
    content: str = ""


class SessionPool:
    """Manages project-scoped & session-scoped MemoryEngine instances on one SQLite WAL DB."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        default_engine: EngineId = "hybrid_bc",
        prefer_neural: bool = True,
        use_reranker: bool = True,
    ) -> None:
        self.storage = MemoryStorage(db_path)
        self.default_engine = default_engine
        self.embedder = get_default_embedder(prefer_neural=prefer_neural)
        self.reranker = get_default_reranker(enabled=use_reranker)
        self.reflection_worker = IdleReflectionWorker(idle_delay_s=1.5)
        self._lock = threading.RLock()
        self._engines: dict[str, MemoryEngine] = {}

    def get(
        self,
        session_id: str,
        *,
        project_key: str = "default",
        engine_hint: EngineId | None = None,
    ) -> MemoryEngine:
        sid = session_id.strip() or "default"
        scope_id, norm_pk, _ = resolve_memory_scope(sid, project_key)
        with self._lock:
            eng = self._engines.get(scope_id)
            if eng is None:
                sess = self.storage.ensure_session(
                    scope_id,
                    project_key=norm_pk,
                    active_engine=engine_hint or self.default_engine,
                )
                active = engine_hint or sess.get("active_engine") or self.default_engine
                if active not in ("system_a", "system_b", "system_c", "hybrid_bc"):
                    active = self.default_engine
                eng = create_memory_engine(
                    session_id=sid,
                    project_key=norm_pk,
                    storage=self.storage,
                    active_engine=active,  # type: ignore[arg-type]
                    embedder=self.embedder,
                    reranker=self.reranker,
                    reflection_worker=self.reflection_worker,
                )
                self._engines[scope_id] = eng
            else:
                eng.chat_session_id = sid
                if engine_hint and engine_hint != eng.active_engine_id and engine_hint in eng.systems:
                    eng.hot_swap(engine_hint, backfill=True)
            return eng

    def shutdown(self) -> None:
        self.reflection_worker.shutdown()
        with self._lock:
            for eng in self._engines.values():
                eng.flush_writes()
                eng.shutdown()
            self._engines.clear()
        self.storage.checkpoint_wal()
        self.storage.close()


def create_app(
    db_path: str | Path = ":memory:",
    api_token: str = "",
    *,
    prefer_neural: bool = True,
    use_reranker: bool = True,
) -> FastAPI:
    pool = SessionPool(db_path, prefer_neural=prefer_neural, use_reranker=use_reranker)
    app = FastAPI(title="Prism Local Memory Engine D+", version="2.0.0")
    app.state.pool = pool

    def verify_auth(authorization: str | None = Header(default=None)) -> None:
        if not api_token:
            return
        if not authorization or authorization != f"Bearer {api_token}":
            raise HTTPException(status_code=401, detail="unauthorized")

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": "2.0.0-D+",
            "default_engine": pool.default_engine,
            "neural_embedder": getattr(pool.embedder, "model_name", type(pool.embedder).__name__),
            "neural_active": bool(getattr(pool.embedder, "is_neural", False)),
            "reranker": getattr(pool.reranker, "model_name", None) if pool.reranker else None,
            "reflection": pool.reflection_worker.snapshot(),
            "db_path": str(db_path),
            "db_size_bytes": pool.storage.db_size_bytes(),
        }

    @app.get("/v1/memory/sessions", dependencies=[Depends(verify_auth)])
    def list_sessions() -> dict[str, Any]:
        return {"sessions": pool.storage.list_sessions()}

    @app.get("/v1/memory/overview", dependencies=[Depends(verify_auth)])
    def memory_overview(limit_turns: int = 80, limit_items: int = 80) -> dict[str, Any]:
        with pool._lock:
            for eng in pool._engines.values():
                eng.flush_writes(timeout_s=1.5)
        ov = pool.storage.get_overview(
            limit_turns=max(10, min(200, limit_turns)),
            limit_items=max(10, min(200, limit_items)),
        )
        latest_graph = None
        scope_info = ov.get("latest_graph_scope")
        if isinstance(scope_info, dict) and scope_info.get("session_id"):
            try:
                sid = str(scope_info["session_id"])
                pk = str(scope_info.get("project_key") or "default")
                eng = pool.get(sid, project_key=pk)
                sys_c = eng.systems.get("system_c")
                if isinstance(sys_c, ActiveGraphMemorySystem):
                    sys_c.backfill_from_raw()
                    ev = sys_c.build_graph_activation_event(turn_id=eng.storage.max_turn_id(eng.scope_id))
                    if ev.nodes:
                        latest_graph = ev.model_dump()
            except Exception:
                latest_graph = None
        ov["latest_graph"] = latest_graph
        return ov

    @app.post("/v1/memory/llm_runtime", dependencies=[Depends(verify_auth)])
    def configure_llm_runtime(req: LlmRuntimeConfigRequest) -> dict[str, Any]:
        if req.endpoint_url:
            pool.reflection_worker.configure_llm(req.endpoint_url, req.model_id, req.bearer_token)
        if req.busy is not None:
            pool.reflection_worker.set_llm_busy(req.busy)
        return {"ok": True, "reflection": pool.reflection_worker.snapshot()}

    @app.post("/v1/memory/reflect", dependencies=[Depends(verify_auth)])
    def reflect_now(req: ReflectNowRequest) -> dict[str, Any]:
        eng = pool.get(req.session_id, project_key=req.project_key)
        eng.flush_writes(timeout_s=2.0)
        if req.content.strip():
            tid = req.turn_id if req.turn_id is not None else max(1, eng.storage.max_turn_id(eng.scope_id))
            return pool.reflection_worker.reflect_turn_sync(eng, tid, req.role, req.content)
        pool.reflection_worker.flush(timeout_s=15.0)
        return {"flushed": True, "reflection": pool.reflection_worker.snapshot()}

    @app.post("/v1/memory/ingest", dependencies=[Depends(verify_auth)])
    def ingest_turn(req: IngestRequest) -> dict[str, Any]:
        eng = pool.get(req.session_id, project_key=req.project_key)
        if req.background:
            enqueue_ms = eng.ingest_background(
                turn_id=req.turn_id,
                role=req.role,
                content=req.content,
                metadata=req.metadata,
                sync_all_engines=req.sync_all_engines,
                origin_session_id=req.session_id,
            )
            return {
                "queued": True,
                "session_id": req.session_id,
                "project_key": eng.project_key,
                "scope_id": eng.scope_id,
                "turn_id": req.turn_id,
                "enqueue_ms": enqueue_ms,
                "engine_id": eng.active_engine_id,
            }
        eng.flush_writes(timeout_s=5.0)
        report = eng.ingest(
            turn_id=req.turn_id,
            role=req.role,
            content=req.content,
            metadata=req.metadata,
            sync_all_engines=req.sync_all_engines,
            origin_session_id=req.session_id,
        )
        return report.model_dump()

    @app.post("/v1/memory/retrieve", dependencies=[Depends(verify_auth)])
    def retrieve_context(req: RetrieveRequest) -> dict[str, Any]:
        eng = pool.get(req.session_id, project_key=req.project_key, engine_hint=req.engine_id)
        eng.flush_writes(timeout_s=2.0)
        bundle = eng.retrieve(
            query=req.query,
            token_budget=req.token_budget,
            current_turn_id=req.current_turn_id,
        )
        if bundle.graph_activation is None and "system_c" in eng.systems:
            sys_c = eng.systems["system_c"]
            if isinstance(sys_c, ActiveGraphMemorySystem):
                sys_c.backfill_from_raw()
                bundle.graph_activation = sys_c.build_graph_activation_event(
                    turn_id=req.current_turn_id or eng.storage.max_turn_id(eng.scope_id)
                )
        return bundle.model_dump()

    @app.post("/v1/memory/assemble", dependencies=[Depends(verify_auth)])
    def assemble_prompt(req: AssembleRequest) -> dict[str, Any]:
        eng = pool.get(req.session_id, project_key=req.project_key)
        eng.flush_writes(timeout_s=2.0)
        assembled, bundle = eng.assemble_prompt(
            static_system_prompt=req.static_system_prompt,
            query=req.query,
            token_budget=req.token_budget,
            ephemeral_context=req.ephemeral_context,
            layout_mode=req.layout_mode,
            origin_session_id=req.session_id,
        )
        return {"prompt": assembled.model_dump(), "bundle": bundle.model_dump()}

    @app.post("/v1/memory/hot_swap", dependencies=[Depends(verify_auth)])
    def hot_swap(req: HotSwapRequest) -> dict[str, Any]:
        eng = pool.get(req.session_id, project_key=req.project_key)
        try:
            return eng.hot_swap(req.target_engine, backfill=req.backfill)
        except KeyError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/v1/memory/consolidate", dependencies=[Depends(verify_auth)])
    def consolidate(req: ConsolidateRequest) -> dict[str, Any]:
        eng = pool.get(req.session_id, project_key=req.project_key)
        return eng.consolidate().model_dump()

    @app.get("/v1/memory/inspect", dependencies=[Depends(verify_auth)])
    def inspect_state(session_id: str = "default", project_key: str = "default") -> dict[str, Any]:
        eng = pool.get(session_id, project_key=project_key)
        eng.flush_writes(timeout_s=2.0)
        return eng.inspect_state()

    @app.get("/v1/memory/graph", dependencies=[Depends(verify_auth)])
    def graph_state(session_id: str = "default", project_key: str = "default") -> dict[str, Any]:
        eng = pool.get(session_id, project_key=project_key)
        eng.flush_writes(timeout_s=2.0)
        sys_c = eng.systems["system_c"]
        if isinstance(sys_c, ActiveGraphMemorySystem):
            sys_c.backfill_from_raw()
            if eng._last_graph_event is not None and eng._last_graph_event.session_id == eng.scope_id:
                prev = eng._last_graph_event
                return sys_c.build_graph_activation_event(
                    turn_id=prev.turn_id,
                    anchor_ids=prev.anchor_node_ids,
                    retrieved_ids=prev.retrieved_node_ids,
                    traversed_edge_ids=prev.traversed_edge_ids,
                    hop_distances=prev.hop_distances,
                    ppr_scores=prev.ppr_scores,
                ).model_dump()
            return sys_c.build_graph_activation_event(
                turn_id=eng.storage.max_turn_id(eng.scope_id)
            ).model_dump()
        raise HTTPException(status_code=404, detail="graph_system_unavailable")

    @app.post("/v1/memory/graph/mutate", dependencies=[Depends(verify_auth)])
    def graph_mutate(req: GraphMutateRequest) -> dict[str, Any]:
        eng = pool.get(req.session_id, project_key=req.project_key)
        eng.flush_writes(timeout_s=2.0)
        sys_c = eng.systems["system_c"]
        if not isinstance(sys_c, ActiveGraphMemorySystem):
            raise HTTPException(status_code=404, detail="graph_system_unavailable")
        ok = False
        if req.action == "deprecate":
            ok = sys_c.deprecate_entity(req.entity_id)
        elif req.action == "restore":
            ok = sys_c.restore_entity(req.entity_id)
        else:
            raise HTTPException(status_code=400, detail="invalid_action")
        event = sys_c.build_graph_activation_event(turn_id=eng.storage.max_turn_id(eng.scope_id))
        return {"ok": ok, "graph": event.model_dump()}

    # Mount Prism Core subsystems (Hardware, Fit, HF Catalog, Downloads, Smart VRAM Gateway,
    # Agentic Tool Loop, Headless Blender wir_*, Workspace SKILL.md + ECC, Cloud DPAPI).
    try:
        from prism_core.routes import attach_core_routes
        attach_core_routes(app, verify_auth, pool, db_path=Path(db_path) if str(db_path) != ":memory:" else None)
    except Exception:
        app.state.prism_core = None

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Prism Local Memory Engine D+ sidecar")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", default="prism_memory.sqlite3")
    parser.add_argument("--token", default=os.environ.get("PRISM_MEMORY_TOKEN", ""))
    args = parser.parse_args()

    import uvicorn

    app = create_app(db_path=args.db, api_token=args.token)
    try:
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    finally:
        if getattr(app.state, "prism_core", None) is not None:
            app.state.prism_core.shutdown()
        app.state.pool.shutdown()


if __name__ == "__main__":
    main()
