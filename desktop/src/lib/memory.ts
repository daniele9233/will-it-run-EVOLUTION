import { invoke, isTauri } from "@tauri-apps/api/core";
import type { Atlas, Cluster, Vertex } from "./atlas";
import { coreRequest } from "./core";

export type MemoryEngineId = "system_a" | "system_b" | "system_c" | "hybrid_bc";
export type MemoryEngineChoice = MemoryEngineId | "off";

export const MEMORY_ENGINES: Array<{ id: MemoryEngineChoice; short: string; label: string }> = [
  { id: "hybrid_bc", short: "D+ · B+C", label: "Sistema D+ · Ibrido B+C (Neurale + Reranker + Reflection)" },
  { id: "system_c", short: "C · Graph", label: "Sistema C · Active Graph (Graphify)" },
  { id: "system_b", short: "B · Hybrid", label: "Sistema B · Hybrid RRF + Ebbinghaus" },
  { id: "system_a", short: "A · VCM", label: "Sistema A · Virtual Context (OS)" },
  { id: "off", short: "Off", label: "Off" },
];

export interface TaskConstraint {
  id: string;
  text: string;
  status: "active" | "satisfied" | "superseded";
  turn_id: number;
  superseded_by?: string | null;
}

export interface TaskDecision {
  key: string;
  value: string;
  status: "active" | "superseded";
  turn_id: number;
  previous_value?: string | null;
}

export interface ActiveTaskState {
  current_goal: string;
  active_constraints: TaskConstraint[];
  decisions: TaskDecision[];
  modified_entities: string[];
  remaining_steps: string[];
  state_epoch: number;
  last_turn_id: number;
}

export interface RetrievedItemTrace {
  item_id: string;
  source: string;
  source_turn_id: number;
  score: number;
  components: Record<string, number>;
  status: "active" | "superseded";
  preview: string;
  tokens: number;
}

export interface GraphNodeSnapshot {
  id: number;
  canonical_name: string;
  label: string;
  entity_type: string;
  aliases: string[];
  summary: string;
  status: "active" | "superseded";
  importance: number;
  access_count: number;
  first_turn_id: number;
  last_turn_id: number;
  valid_from: number;
  invalidated_at?: number | null;
  superseded_by?: number | null;
  ppr_score: number;
  activation_role: "anchor" | "retrieved" | "active" | "superseded";
}

export interface GraphEdgeSnapshot {
  id: number;
  source_id: number;
  target_id: number;
  source_label: string;
  target_label: string;
  relation_type: string;
  confidence: number;
  weight: number;
  evidence_text: string;
  status: "active" | "superseded";
  source_turn_id: number;
  valid_from_turn: number;
  invalidated_turn?: number | null;
  superseded_by?: number | null;
  traversed: boolean;
}

export interface GraphActivationEvent {
  session_id: string;
  turn_id: number;
  engine_id: MemoryEngineId;
  anchor_node_ids: number[];
  retrieved_node_ids: number[];
  active_node_ids: number[];
  superseded_node_ids: number[];
  traversed_edge_ids: number[];
  superseded_edge_ids: number[];
  hop_distances: Record<string, number>;
  ppr_scores: Record<string, number>;
  nodes: GraphNodeSnapshot[];
  edges: GraphEdgeSnapshot[];
}

export interface MemoryContextBundle {
  engine_id: MemoryEngineId;
  session_id: string;
  query: string;
  core_memory_text: string;
  task_state_text: string;
  retrieved_memory_text: string;
  formatted_prompt_block: string;
  state_epoch: number;
  tokens_used: number;
  core_tokens: number;
  task_state_tokens: number;
  retrieved_tokens: number;
  token_budget: number;
  latency_ms: number;
  temporal_mode: "current" | "historical";
  retrieved_items: RetrievedItemTrace[];
  graph_activation?: GraphActivationEvent | null;
  debug_meta?: Record<string, unknown>;
}

export interface MemoryInspectState {
  session_id: string;
  chat_session_id?: string;
  project_key?: string;
  is_project_scoped?: boolean;
  linked_sessions_count?: number;
  active_engine: MemoryEngineId;
  registered_engines: MemoryEngineId[];
  neural_embedder?: string;
  neural_embedder_active?: boolean;
  state_epoch: number;
  db_size_bytes: number;
  task_state: ActiveTaskState;
  write_queue_pending: number;
  write_errors: string[];
  reflection?: {
    enabled: boolean;
    llm_model: string;
    runs: number;
    facts_added: number;
    triples_added: number;
    conflicts_resolved: number;
    last_latency_ms: number;
  } | null;
  engine_state: Record<string, unknown>;
  last_graph_activation?: GraphActivationEvent | null;
}

export interface MemoryGraphOverlay {
  anchors: Set<number>;
  retrieved: Set<number>;
  superseded: Set<number>;
  traversedEdges: Set<number>;
  supersededEdges: Set<number>;
  edgeLabels: Map<number, string>;
}

export interface ConvertedMemoryGraph {
  atlas: Atlas;
  overlay: MemoryGraphOverlay;
  nodeByIdx: GraphNodeSnapshot[];
  edgesByIdx: GraphEdgeSnapshot[];
  idxByEntityId: Map<number, number>;
}

const ENTITY_TYPE_PALETTE: Record<string, { label: string; color: string }> = {
  Goal: { label: "Goal", color: "#90c961" },
  Decision: { label: "Decision", color: "#b59bdc" },
  Tech: { label: "Tech", color: "#5bc0eb" },
  Service: { label: "Service", color: "#d8a066" },
  File: { label: "File", color: "#87bdde" },
  Constraint: { label: "Constraint", color: "#e09bb6" },
  Error: { label: "Error", color: "#e06c75" },
  Config: { label: "Config", color: "#76c6b7" },
  Concept: { label: "Concept", color: "#98a7dd" },
};

/**
 * Convert a live GraphActivationEvent from Sistema C into an Atlas + MemoryGraphOverlay
 * directly renderable by Prism's hardware-accelerated 2D Canvas `constellation.ts` engine.
 */
export function graphEventToAtlas(
  event: GraphActivationEvent,
  showSuperseded = true,
): ConvertedMemoryGraph | null {
  const filteredNodes = showSuperseded
    ? event.nodes
    : event.nodes.filter(n => n.status !== "superseded");
  if (!filteredNodes.length) return null;

  const groupIndexByType = new Map<string, number>();
  const groups: Cluster[] = [];
  const getGroup = (etype: string): number => {
    const existing = groupIndexByType.get(etype);
    if (existing !== undefined) return existing;
    const spec = ENTITY_TYPE_PALETTE[etype] ?? { label: etype, color: "#98a7dd" };
    const idx = groups.length;
    groups.push({ label: spec.label, color: spec.color });
    groupIndexByType.set(etype, idx);
    return idx;
  };

  // Pre-register groups and pick one level-0 hub per entity type for clean radial clustering
  const idxByEntityId = new Map<number, number>();
  const firstOfType = new Set<string>();
  const nodes: Vertex[] = [];
  const nodeByIdx: GraphNodeSnapshot[] = [];

  const anchors = new Set<number>();
  const retrieved = new Set<number>();
  const superseded = new Set<number>();

  // Sort nodes so hubs/anchors/important nodes appear first per group
  const sorted = [...filteredNodes].sort((a, b) =>
    Number(b.activation_role === "anchor") - Number(a.activation_role === "anchor")
    || b.importance - a.importance
    || a.id - b.id,
  );

  for (const snap of sorted) {
    const id = nodes.length;
    const group = getGroup(snap.entity_type);
    const isHub = !firstOfType.has(snap.entity_type);
    firstOfType.add(snap.entity_type);
    const level = isHub ? 0 : snap.activation_role === "anchor" || snap.activation_role === "retrieved" ? 1 : 2;
    idxByEntityId.set(snap.id, id);
    nodes.push({
      id,
      label: snap.label,
      group,
      level,
      kind: snap.entity_type,
      neighbors: [],
    });
    nodeByIdx.push(snap);

    if (snap.status === "superseded" || snap.activation_role === "superseded") {
      superseded.add(id);
    } else if (snap.activation_role === "anchor") {
      anchors.add(id);
    } else if (snap.activation_role === "retrieved") {
      retrieved.add(id);
    }
  }

  const edges: [number, number][] = [];
  const edgesByIdx: GraphEdgeSnapshot[] = [];
  const traversedEdges = new Set<number>();
  const supersededEdges = new Set<number>();
  const edgeLabels = new Map<number, string>();
  const edgePairSeen = new Set<string>();

  for (const e of event.edges) {
    if (!showSuperseded && e.status === "superseded") continue;
    const u = idxByEntityId.get(e.source_id);
    const v = idxByEntityId.get(e.target_id);
    if (u === undefined || v === undefined || u === v) continue;
    const a = Math.min(u, v);
    const b = Math.max(u, v);
    const key = `${a}-${b}`;
    if (edgePairSeen.has(key)) continue;
    edgePairSeen.add(key);

    const edgeIdx = edges.length;
    edges.push([a, b]);
    edgesByIdx.push(e);
    nodes[a]!.neighbors.push(b);
    nodes[b]!.neighbors.push(a);
    edgeLabels.set(edgeIdx, e.relation_type);
    if (e.status === "superseded") {
      supersededEdges.add(edgeIdx);
    } else if (e.traversed) {
      traversedEdges.add(edgeIdx);
    }
  }

  return {
    atlas: { nodes, groups, edges },
    overlay: { anchors, retrieved, superseded, traversedEdges, supersededEdges, edgeLabels },
    nodeByIdx,
    edgesByIdx,
    idxByEntityId,
  };
}

// ---------------------------------------------------------------------------
// Native Tauri IPC wrappers (graceful no-op when running offline kikkoderiso.html)
// ---------------------------------------------------------------------------
export async function memoryRetrieve(params: {
  sessionId: string;
  projectKey?: string;
  query: string;
  tokenBudget?: number;
  currentTurnId?: number;
  engineId?: MemoryEngineId;
}): Promise<MemoryContextBundle | null> {
  if (!isTauri()) return null;
  try {
    return await invoke<MemoryContextBundle>("memory_retrieve", {
      payload: {
        session_id: params.sessionId,
        project_key: params.projectKey ?? "default",
        query: params.query,
        token_budget: params.tokenBudget ?? 1600,
        current_turn_id: params.currentTurnId ?? null,
        engine_id: params.engineId ?? null,
      },
    });
  } catch {
    return null;
  }
}

export async function memoryIngestBackground(params: {
  sessionId: string;
  projectKey?: string;
  turnId: number;
  role: "user" | "assistant" | "system" | "tool";
  content: string;
  metadata?: Record<string, unknown>;
  background?: boolean;
}): Promise<boolean> {
  if (!isTauri()) return false;
  try {
    await invoke("memory_ingest", {
      payload: {
        session_id: params.sessionId,
        project_key: params.projectKey ?? "default",
        turn_id: params.turnId,
        role: params.role,
        content: params.content,
        metadata: params.metadata ?? {},
        background: params.background ?? true,
      },
    });
    return true;
  } catch {
    return false;
  }
}

export async function memoryHotSwap(
  sessionId: string,
  targetEngine: MemoryEngineId,
  backfill = true,
  projectKey = "default",
): Promise<boolean> {
  if (!isTauri()) return false;
  try {
    await invoke("memory_hot_swap", { sessionId, projectKey, targetEngine, backfill });
    return true;
  } catch {
    return false;
  }
}

export async function memoryConsolidate(
  sessionId: string,
  projectKey = "default",
): Promise<Record<string, unknown> | null> {
  if (!isTauri()) return null;
  try {
    return await invoke<Record<string, unknown>>("memory_consolidate", { sessionId, projectKey });
  } catch {
    return null;
  }
}

export async function memoryInspect(
  sessionId: string,
  projectKey = "default",
): Promise<MemoryInspectState | null> {
  if (!isTauri()) return null;
  try {
    return await invoke<MemoryInspectState>("memory_inspect", { sessionId, projectKey });
  } catch {
    return null;
  }
}

export async function memoryGraphState(
  sessionId: string,
  projectKey = "default",
): Promise<GraphActivationEvent | null> {
  if (!isTauri()) return null;
  try {
    return await invoke<GraphActivationEvent>("memory_graph_state", { sessionId, projectKey });
  } catch {
    return null;
  }
}

export interface MemoryOverviewSession {
  session_id: string;
  project_key: string;
  active_engine: string;
  state_epoch: number;
  turn_count: number;
  active_memories: number;
  active_entities: number;
  updated_at: number;
}

export interface MemoryOverviewTurn {
  id: number;
  session_id: string;
  origin_session_id: string;
  project_key: string;
  turn_id: number;
  role: "user" | "assistant" | "system" | "tool";
  content: string;
  created_at: number;
}

export interface MemoryOverviewItem {
  id: number;
  session_id: string;
  project_key: string;
  memory_type: "episodic" | "semantic";
  fact_key?: string | null;
  content: string;
  importance: number;
  status: string;
  source_turn_id: number;
  created_at: number;
}

export interface MemoryOverviewTaskState {
  session_id: string;
  project_key: string;
  state_epoch: number;
  last_turn_id: number;
  current_goal: string;
  active_constraints: TaskConstraint[];
  decisions: TaskDecision[];
  updated_at: number;
}

export interface MemoryOverviewState {
  sessions: MemoryOverviewSession[];
  recent_turns: MemoryOverviewTurn[];
  memories: MemoryOverviewItem[];
  task_states: MemoryOverviewTaskState[];
  latest_graph?: GraphActivationEvent | null;
}

export async function memoryOverview(limitTurns = 80, limitItems = 80): Promise<MemoryOverviewState | null> {
  if (!isTauri()) return null;
  try {
    return await coreRequest<MemoryOverviewState>(
      "GET",
      `/v1/memory/overview?limit_turns=${limitTurns}&limit_items=${limitItems}`,
    );
  } catch {
    return null;
  }
}

export async function memoryGraphMutate(
  sessionId: string,
  entityId: number,
  action: "deprecate" | "restore",
  projectKey = "default",
): Promise<GraphActivationEvent | null> {
  if (!isTauri()) return null;
  try {
    const res = await invoke<{ ok: boolean; graph: GraphActivationEvent }>("memory_graph_mutate", {
      sessionId,
      projectKey,
      entityId,
      action,
    });
    return res.graph ?? null;
  } catch {
    return null;
  }
}
