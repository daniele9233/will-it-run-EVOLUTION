"""Prism Multi-Architecture Persistent Memory Engine for Local LLMs.

Provides a unified Strategy Pattern facade (`MemoryEngine`) with hot-swappable
persistent memory backends:
  - System A: Virtual Context Manager (MemGPT-style hierarchical paged memory)
  - System B: Hybrid Episodic-Semantic Memory (BM25 + Dense RRF + Ebbinghaus ACT-R decay)
  - System C: Active Graph Memory (Bi-temporal KG + Weighted PPR + Graphify UI sync)
  - System D (Phase 4): Hybrid B+C Memory (RRF + Cognitive Decay + Multi-Hop PPR Subgraph)
"""

from .types import (
    ActiveTaskState,
    AssembledPrompt,
    ConsolidationReport,
    EngineId,
    GraphActivationEvent,
    GraphEdgeSnapshot,
    GraphNodeSnapshot,
    IngestReport,
    MemoryContextBundle,
    PromptLayoutMode,
    RawTurn,
    RecordStatus,
    RetrievedItemTrace,
    Role,
    TaskConstraint,
    TaskDecision,
)

__all__ = [
    "ActiveTaskState",
    "AssembledPrompt",
    "ConsolidationReport",
    "EngineId",
    "GraphActivationEvent",
    "GraphEdgeSnapshot",
    "GraphNodeSnapshot",
    "IngestReport",
    "MemoryContextBundle",
    "PromptLayoutMode",
    "RawTurn",
    "RecordStatus",
    "RetrievedItemTrace",
    "Role",
    "TaskConstraint",
    "TaskDecision",
]
