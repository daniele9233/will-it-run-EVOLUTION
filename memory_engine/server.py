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
import traceback
from collections import Counter
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from .base import MemoryEngine
from .factory import create_memory_engine
from .neural import get_default_embedder, get_default_reranker
from .reflection import IdleReflectionWorker
from .safe_db import keep_copy, make_sound
from .storage import MemoryStorage, resolve_memory_scope
from .systems import ActiveGraphMemorySystem
from .types import EngineId, GraphActivationEvent, GraphEdgeSnapshot, GraphNodeSnapshot, PromptLayoutMode, Role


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


class ConsolidateRequest(BaseModel):
    session_id: str = "default"
    project_key: str = "default"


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


ENGINE: EngineId = "hybrid_bc"  # the only one the app uses: it answered 14 of 14 test questions, the others 14, 9 and 4


class SessionPool:
    """Manages project-scoped & session-scoped MemoryEngine instances on one SQLite WAL DB."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        prefer_neural: bool = True,
        use_reranker: bool = True,
    ) -> None:
        self.storage = MemoryStorage(db_path)
        self.embedder = get_default_embedder(prefer_neural=prefer_neural)
        self.reranker = get_default_reranker(enabled=use_reranker)
        self.reflection_worker = IdleReflectionWorker(idle_delay_s=1.5)
        self._lock = threading.RLock()
        self._engines: dict[str, MemoryEngine] = {}

    def get(self, session_id: str, *, project_key: str = "default") -> MemoryEngine:
        sid = session_id.strip() or "default"
        scope_id, norm_pk, _ = resolve_memory_scope(sid, project_key)
        with self._lock:
            eng = self._engines.get(scope_id)
            if eng is None:
                saved_with = self.storage.ensure_session(scope_id, project_key=norm_pk, active_engine=ENGINE)["active_engine"]
                eng = create_memory_engine(
                    session_id=sid,
                    project_key=norm_pk,
                    storage=self.storage,
                    active_engine=ENGINE,
                    embedder=self.embedder,
                    reranker=self.reranker,
                    reflection_worker=self.reflection_worker,
                )
                if saved_with != ENGINE:  # saved when the engine could still be chosen
                    eng.hot_swap(ENGINE, backfill=True)
                self._engines[scope_id] = eng
            else:
                eng.chat_session_id = sid
            return eng

    def forget(self, scope_id: str) -> bool:
        with self._lock:
            eng = self._engines.pop(scope_id, None)
            forgotten = eng.forget() if eng is not None else self.storage.forget_scope(scope_id)
            if self.storage.db_path != ":memory:":
                keep_copy(Path(self.storage.db_path), at_once=True)
            return forgotten

    def shutdown(self) -> None:
        self.reflection_worker.shutdown()
        with self._lock:
            for eng in self._engines.values():
                eng.flush_writes()
                eng.shutdown()
            self._engines.clear()
        self.storage.checkpoint_wal()
        self.storage.close()


def _add_project_code(event: GraphActivationEvent, project_key: str) -> GraphActivationEvent:
    """Show the project's files next to the memories. File dots have negative ids, memories keep theirs."""
    folder = Path(project_key.removeprefix("folder:"))
    if not project_key.startswith("folder:") or not folder.is_absolute() or not folder.is_dir():
        return event
    from prism_core.code_map import for_project

    code = for_project(folder).graph()
    paths = [entry["path"] for entry in code["nodes"]]
    names = Counter(path.rpartition("/")[2].lower() for path in paths)
    # In chat a file is named by its path or, when there is only one, just by its name.
    known = {path.lower(): path for path in paths} | {
        name: path for path in paths if names[name := path.rpartition("/")[2].lower()] == 1
    }
    ids: dict[str, int] = {}
    same: dict[int, int] = {}
    for node in event.nodes:
        path = known.get(node.canonical_name.replace("\\", "/").lower()) if node.entity_type == "File" else None
        if path is not None:
            same[node.id] = ids.setdefault(path, node.id)
    event.nodes = [node for node in event.nodes if same.get(node.id, node.id) == node.id]
    for edge in event.edges:
        edge.source_id, edge.target_id = same.get(edge.source_id, edge.source_id), same.get(edge.target_id, edge.target_id)
    for field in ("anchor_node_ids", "retrieved_node_ids", "active_node_ids"):
        setattr(event, field, list(dict.fromkeys(same.get(node_id, node_id) for node_id in getattr(event, field))))
    dots = {node.id: node for node in event.nodes}
    most_links = max((entry["links"] for entry in code["nodes"]), default=1)
    for index, entry in enumerate(code["nodes"], 1):
        path = entry["path"]
        dot = GraphNodeSnapshot(
            id=ids.setdefault(path, -index), canonical_name=path, label=path.rpartition("/")[2], entity_type="Code", area=entry["area"],
            summary=", ".join(entry["defines"]), importance=round(entry["links"] / most_links, 3),
        )
        if (named := dots.get(dot.id)) is None:
            event.nodes.append(dot)
        else:
            for field in ("canonical_name", "label", "entity_type", "area", "summary", "importance"):
                setattr(named, field, getattr(dot, field))
    event.edges.extend(
        GraphEdgeSnapshot(
            id=-index, source_id=ids[edge["source"]], target_id=ids[edge["target"]], relation_type="USES",
            source_label=edge["source"], target_label=edge["target"], evidence_text=", ".join(edge["names"]),
        )
        for index, edge in enumerate(code["edges"], 1)
    )
    return event


def create_app(
    db_path: str | Path = ":memory:",
    api_token: str = "",
    *,
    prefer_neural: bool = True,
    use_reranker: bool = True,
) -> FastAPI:
    repairs: list[dict[str, Any]] = []
    if str(db_path) != ":memory:":
        for path in (Path(db_path), Path(db_path).parent / "prism_core.sqlite3"):
            if (repair := make_sound(path)) is not None:
                repairs.append(repair)
            # Unfinished work holds the words of a chat: it is not worth a second copy of them.
            keep_copy(path, without=("agent_runs",))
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
            "default_engine": ENGINE,
            "neural_embedder": getattr(pool.embedder, "model_name", type(pool.embedder).__name__),
            "neural_active": bool(getattr(pool.embedder, "is_neural", False)),
            "reranker": getattr(pool.reranker, "model_name", None) if pool.reranker else None,
            "reflection": pool.reflection_worker.snapshot(),
            "db_path": str(db_path),
            "db_size_bytes": pool.storage.db_size_bytes(),
            "repairs": repairs,
            "core_error": getattr(app.state, "core_error", None),
        }

    @app.get("/v1/memory/sessions", dependencies=[Depends(verify_auth)])
    def list_sessions() -> dict[str, Any]:
        return {"sessions": pool.storage.list_sessions()}

    @app.get("/v1/memory/projects", dependencies=[Depends(verify_auth)])
    def list_projects() -> dict[str, Any]:
        with pool._lock:
            for eng in pool._engines.values():
                eng.flush_writes(timeout_s=1.5)
        return {"projects": pool.storage.list_projects(), "known_chats": pool.storage.known_chats()}

    @app.delete("/v1/memory/projects/{scope_id:path}", dependencies=[Depends(verify_auth)])
    def forget_project(scope_id: str) -> dict[str, Any]:
        return {"forgotten": pool.forget(scope_id)}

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
        eng = pool.get(req.session_id, project_key=req.project_key)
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
        if not isinstance(sys_c, ActiveGraphMemorySystem):
            raise HTTPException(status_code=404, detail="graph_system_unavailable")
        sys_c.backfill_from_raw()
        prev = eng._last_graph_event
        if prev is not None and prev.session_id == eng.scope_id:
            event = sys_c.build_graph_activation_event(
                turn_id=prev.turn_id,
                anchor_ids=prev.anchor_node_ids,
                retrieved_ids=prev.retrieved_node_ids,
                traversed_edge_ids=prev.traversed_edge_ids,
                hop_distances=prev.hop_distances,
                ppr_scores=prev.ppr_scores,
            )
        else:
            event = sys_c.build_graph_activation_event(turn_id=eng.storage.max_turn_id(eng.scope_id))
        return _add_project_code(event, project_key).model_dump()

    # Mount Prism Core subsystems (Hardware, Fit, HF Catalog, Downloads, Smart VRAM Gateway,
    # Agentic Tool Loop, Headless Blender wir_*, Workspace SKILL.md + ECC, Cloud DPAPI).
    try:
        from prism_core.routes import attach_core_routes
        attach_core_routes(app, verify_auth, pool, db_path=Path(db_path) if str(db_path) != ":memory:" else None)
    except Exception as exc:
        # The memory still works without it, but the person has to know why the rest does not.
        app.state.prism_core = None
        app.state.core_error = f"{type(exc).__name__}: {exc}"[:400]
        traceback.print_exc()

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
