"""Strongly typed Pydantic v2 models for the Prism Memory Engine."""

from __future__ import annotations

import hashlib
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

EngineId = Literal["system_a", "system_b", "system_c", "hybrid_bc"]
Role = Literal["user", "assistant", "system", "tool"]
RecordStatus = Literal["active", "superseded"]
ConstraintStatus = Literal["active", "satisfied", "superseded"]
PromptLayoutMode = Literal["cache_optimal", "classic_prefix"]
TemporalMode = Literal["current", "historical"]
ActivationRole = Literal["anchor", "retrieved", "active", "superseded"]


class RawTurn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    session_id: str
    turn_id: int
    role: Role
    content: str
    token_count: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: float = 0.0


class TaskConstraint(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    text: str
    status: ConstraintStatus = "active"
    turn_id: int = 0
    superseded_by: str | None = None


class TaskDecision(BaseModel):
    model_config = ConfigDict(extra="ignore")

    key: str
    value: str
    status: RecordStatus = "active"
    turn_id: int = 0
    previous_value: str | None = None


class ActiveTaskState(BaseModel):
    """Compact anti-drift anchor serialized deterministically without timestamps."""

    model_config = ConfigDict(extra="ignore")

    current_goal: str = ""
    active_constraints: list[TaskConstraint] = Field(default_factory=list)
    decisions: list[TaskDecision] = Field(default_factory=list)
    modified_entities: list[str] = Field(default_factory=list)
    remaining_steps: list[str] = Field(default_factory=list)
    state_epoch: int = 1
    last_turn_id: int = 0

    def up_to_date(self, text: str) -> str:
        """The same words with the choices of today: "usiamo A e niente librerie a pagamento" becomes "usiamo B e niente ..."."""
        current = {d.key.lower(): d.value for d in self.decisions if d.status == "active"}
        for old in self.decisions:
            new = current.get(old.key.lower(), old.value)
            if old.status != "active" and new.lower() != old.value.lower():
                adopted = rf"(?<!\bnon )(?<!\bnot )\b((?:usiamo|usare|usa|utilizziamo|use|using|è|is)\s+(?:il\s+|la\s+|the\s+)?){re.escape(old.value)}\b"
                text = re.sub(adopted, lambda match, new=new: match[1] + new, text, flags=re.IGNORECASE)
        return text

    def render_canonical(self) -> str:
        """Deterministic, zero-timestamp canonical rendering for KV-Cache prefix stability."""
        lines: list[str] = ["[ACTIVE_TASK_STATE]"]
        lines.append(f"Current Goal: {self.current_goal.strip() or '(none)'}")

        active_c = sorted(
            (c for c in self.active_constraints if c.status == "active"),
            key=lambda c: (c.id, c.text.lower()),
        )
        if active_c:
            lines.append("Active Constraints:")
            for c in active_c:
                lines.append(f"- [{c.id}] {c.text}")
        else:
            lines.append("Active Constraints: (none)")

        active_d = sorted(
            (d for d in self.decisions if d.status == "active"),
            key=lambda d: d.key.lower(),
        )
        if active_d:
            lines.append("Active Decisions:")
            for d in active_d:
                lines.append(f"- {d.key}: {d.value}")
        else:
            lines.append("Active Decisions: (none)")

        entities = sorted({e.strip() for e in self.modified_entities if e.strip()})
        if entities:
            lines.append(f"Files mentioned: {', '.join(entities)}")
        else:
            lines.append("Files mentioned: (none)")

        steps = [s.strip() for s in self.remaining_steps if s.strip()]
        if steps:
            lines.append("Remaining Steps:")
            for idx, step in enumerate(steps, 1):
                lines.append(f"{idx}. {step}")
        else:
            lines.append("Remaining Steps: (none)")

        lines.append("[/ACTIVE_TASK_STATE]")
        return "\n".join(lines)

    def canonical_hash(self) -> str:
        """SHA-256 of canonical rendering to detect true state transitions."""
        return hashlib.sha256(self.render_canonical().encode("utf-8")).hexdigest()


class RetrievedItemTrace(BaseModel):
    model_config = ConfigDict(extra="ignore")

    item_id: str
    source: str
    source_turn_id: int = 0
    score: float = 0.0
    components: dict[str, float] = Field(default_factory=dict)
    status: RecordStatus = "active"
    preview: str = ""
    tokens: int = 0


class GraphNodeSnapshot(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    canonical_name: str
    label: str
    entity_type: str
    aliases: list[str] = Field(default_factory=list)
    summary: str = ""
    status: RecordStatus = "active"
    importance: float = 0.5
    access_count: int = 0
    first_turn_id: int = 0
    last_turn_id: int = 0
    valid_from: float = 0.0
    invalidated_at: float | None = None
    superseded_by: int | None = None
    ppr_score: float = 0.0
    activation_role: ActivationRole = "active"
    area: str = ""  # folder of a source file; empty for a memory


class GraphEdgeSnapshot(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    source_id: int
    target_id: int
    source_label: str = ""
    target_label: str = ""
    relation_type: str
    confidence: float = 0.85
    weight: float = 1.0
    evidence_text: str = ""
    status: RecordStatus = "active"
    source_turn_id: int = 0
    valid_from_turn: int = 0
    invalidated_turn: int | None = None
    superseded_by: int | None = None
    traversed: bool = False


class GraphActivationEvent(BaseModel):
    """Bidirectional Explainable Memory payload emitted for Graphify UI."""

    model_config = ConfigDict(extra="ignore")

    session_id: str
    turn_id: int
    engine_id: EngineId
    anchor_node_ids: list[int] = Field(default_factory=list)
    retrieved_node_ids: list[int] = Field(default_factory=list)
    active_node_ids: list[int] = Field(default_factory=list)
    superseded_node_ids: list[int] = Field(default_factory=list)
    traversed_edge_ids: list[int] = Field(default_factory=list)
    superseded_edge_ids: list[int] = Field(default_factory=list)
    hop_distances: dict[int, int] = Field(default_factory=dict)
    ppr_scores: dict[int, float] = Field(default_factory=dict)
    nodes: list[GraphNodeSnapshot] = Field(default_factory=list)
    edges: list[GraphEdgeSnapshot] = Field(default_factory=list)


class IngestReport(BaseModel):
    model_config = ConfigDict(extra="ignore")

    session_id: str
    turn_id: int
    role: Role
    engine_id: EngineId
    tokens_ingested: int = 0
    items_added: int = 0
    items_superseded: int = 0
    entities_upserted: int = 0
    edges_upserted: int = 0
    edges_superseded: int = 0
    commands_applied: list[str] = Field(default_factory=list)
    task_state_changed: bool = False
    state_epoch: int = 1
    latency_ms: float = 0.0
    warnings: list[str] = Field(default_factory=list)


class MemoryContextBundle(BaseModel):
    model_config = ConfigDict(extra="ignore")

    engine_id: EngineId
    session_id: str
    query: str
    core_memory_text: str = ""
    task_state_text: str = ""
    retrieved_memory_text: str = ""
    formatted_prompt_block: str = ""
    state_epoch: int = 1
    tokens_used: int = 0
    core_tokens: int = 0
    task_state_tokens: int = 0
    retrieved_tokens: int = 0
    token_budget: int = 2048
    latency_ms: float = 0.0
    temporal_mode: TemporalMode = "current"
    retrieved_items: list[RetrievedItemTrace] = Field(default_factory=list)
    graph_activation: GraphActivationEvent | None = None
    debug_meta: dict[str, Any] = Field(default_factory=dict)


class ConsolidationReport(BaseModel):
    model_config = ConfigDict(extra="ignore")

    engine_id: EngineId
    session_id: str
    items_processed: int = 0
    semantic_facts_created: int = 0
    conflicts_resolved: int = 0
    duplicates_merged: int = 0
    pages_compacted: int = 0
    latency_ms: float = 0.0
    notes: list[str] = Field(default_factory=list)


class AssembledPrompt(BaseModel):
    model_config = ConfigDict(extra="ignore")

    messages: list[dict[str, str]]
    layout_mode: PromptLayoutMode = "cache_optimal"
    block_tokens: dict[str, int] = Field(default_factory=dict)
    kv_prefix_hit_ratio: float = 0.0
    lcp_tokens: int = 0
    total_prompt_tokens: int = 0
    eviction_triggered: bool = False
    window_start_turn: int = 1
    state_epoch: int = 1
