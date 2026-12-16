"""Factory creating a fully-wired MemoryEngine with Sistema A, B, C and Sistema D+ (Hybrid B+C)."""

from __future__ import annotations

from pathlib import Path

from .base import BaseMemorySystem, MemoryEngine
from .embeddings import HybridLocalEmbedder, LocalEmbedder
from .extractor import DualPathExtractor
from .neural import LocalReranker, get_default_embedder, get_default_reranker
from .reflection import IdleReflectionWorker
from .storage import MemoryStorage, resolve_memory_scope
from .systems import (
    ActiveGraphMemorySystem,
    HybridBCMemorySystem,
    HybridEpisodicSemanticSystem,
    VirtualContextMemorySystem,
)
from .task_state import TaskStateManager
from .token_budget import PromptAssembler, TokenBudgetManager, TokenCounter
from .types import EngineId, PromptLayoutMode


def create_memory_engine(
    *,
    session_id: str,
    project_key: str = "default",
    db_path: str | Path = ":memory:",
    storage: MemoryStorage | None = None,
    active_engine: EngineId = "hybrid_bc",
    layout_mode: PromptLayoutMode = "cache_optimal",
    embedder: LocalEmbedder | None = None,
    prefer_neural: bool = True,
    use_reranker: bool = True,
    reranker: LocalReranker | None = None,
    reflection_worker: IdleReflectionWorker | None = None,
    llm_endpoint: str | None = None,
    llm_model: str = "prism-local",
    llm_token: str = "",
    auto_consolidate_every: int = 6,
    max_history_tokens: int = 3200,
    extra_systems: dict[EngineId, BaseMemorySystem] | None = None,
) -> MemoryEngine:
    store = storage or MemoryStorage(db_path)
    scope_id, norm_project_key, _ = resolve_memory_scope(session_id, project_key)
    emb = embedder if embedder is not None else (get_default_embedder(prefer_neural=prefer_neural) if prefer_neural else HybridLocalEmbedder())
    rr = reranker if reranker is not None else (get_default_reranker(enabled=use_reranker) if use_reranker else None)

    ext = DualPathExtractor(llm_endpoint=llm_endpoint, llm_model=llm_model, llm_token=llm_token)
    counter = TokenCounter()
    budget = TokenBudgetManager(counter)
    task_mgr = TaskStateManager(store, counter)
    assembler = PromptAssembler(counter=counter, layout_mode=layout_mode, max_history_tokens=max_history_tokens)

    if reflection_worker is None and llm_endpoint:
        reflection_worker = IdleReflectionWorker()
        reflection_worker.configure_llm(llm_endpoint, llm_model, llm_token)

    shared_kwargs = dict(
        session_id=scope_id,
        storage=store,
        embedder=emb,
        extractor=ext,
        task_manager=task_mgr,
        budget_manager=budget,
    )
    sys_a = VirtualContextMemorySystem(**shared_kwargs)
    sys_b = HybridEpisodicSemanticSystem(**shared_kwargs)
    sys_c = ActiveGraphMemorySystem(**shared_kwargs)
    sys_d = HybridBCMemorySystem(system_b=sys_b, system_c=sys_c, reranker=rr, **shared_kwargs)
    systems: dict[EngineId, BaseMemorySystem] = {
        "system_a": sys_a,
        "system_b": sys_b,
        "system_c": sys_c,
        "hybrid_bc": sys_d,
    }
    if extra_systems:
        systems.update(extra_systems)

    return MemoryEngine(
        session_id=session_id,
        project_key=norm_project_key,
        storage=store,
        systems=systems,
        active_engine=active_engine,
        embedder=emb,
        extractor=ext,
        task_manager=task_mgr,
        budget_manager=budget,
        prompt_assembler=assembler,
        reflection_worker=reflection_worker,
        auto_consolidate_every=auto_consolidate_every,
    )
