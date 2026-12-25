import { invoke, isTauri } from "@tauri-apps/api/core";
import type { Atlas, Cluster, Vertex } from "./atlas";
import { coreRequest } from "./core";
import { t } from "./i18n";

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
  /** Folder of a source file; empty or missing for a memory. */
  area?: string;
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

export interface MemoryGraphOverlay {
  anchors: Set<number>;
  retrieved: Set<number>;
  traversedEdges: Set<number>;
}

export interface ConvertedMemoryGraph {
  atlas: Atlas;
  overlay: MemoryGraphOverlay;
  nodeByIdx: GraphNodeSnapshot[];
  edgesByIdx: GraphEdgeSnapshot[];
  idxByEntityId: Map<number, number>;
}

const MEMORY_COLOR = "#90c961";
const MEMORY_KINDS: Record<string, { label: () => string; color: string }> = {
  Goal: { label: () => t("Goals"), color: MEMORY_COLOR },
  Decision: { label: () => t("Decisions"), color: "#b59bdc" },
  Tech: { label: () => t("Technologies"), color: "#5bc0eb" },
  Service: { label: () => t("Services"), color: "#d8a066" },
  File: { label: () => t("Files"), color: "#87bdde" },
  Constraint: { label: () => t("Rules"), color: "#e09bb6" },
  Error: { label: () => t("Problems"), color: "#e06c75" },
  Config: { label: () => t("Settings"), color: "#76c6b7" },
};
const OTHER_KIND = { label: () => t("Topics"), color: "#98a7dd" };
const FOLDER_COLORS = ["#5bc0eb", "#d8a066", "#b59bdc", "#76c6b7", "#e09bb6", "#87bdde", "#e06c75", "#d6c765", "#98a7dd"];

/** The folder Prism makes for one chat that has to save files: it holds the chat's files, it is not a project the person chose. */
const CHAT_WORKSPACE = /[\\/]workspaces[\\/][0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}[\\/]?$/i;

export function isChatWorkspace(source: { kind: string; location: string } | null | undefined): boolean {
  return source?.kind === "folder" && CHAT_WORKSPACE.test(source.location);
}

/** A new chat keeps the project the person chose, never the private folder of the chat before it. */
export function newChatProject<T extends { source: { kind: string; location: string } }>(current: T | null): T | null {
  return isChatWorkspace(current?.source) ? null : current;
}

/** What to call the folder, repository or chat a memory belongs to. Empty for a chat without a project. */
export function projectName(projectKey: string): string {
  if (!projectKey || projectKey === "default" || CHAT_WORKSPACE.test(projectKey)) return "";
  if (projectKey.startsWith("github:")) return projectKey.slice("github:".length);
  const folder = projectKey.replace(/^folder:/, "");
  return folder.replace(/\\/g, "/").split("/").filter(Boolean).at(-1) ?? folder;
}

type Source = { kind: string; location: string } | null;

/** Chats of the same folder or repository share one memory; a chat without a project has its own.
 *  The list of projects gives the path when the chat only carries the project's name. */
export function sessionProjectKey(chat: { folder: string; project: Source }, projects: Array<{ name: string; source: Source }> = []): string {
  const source = chat.project ?? projects.find(p => p.name === chat.folder)?.source;
  if (source?.location) return `${source.kind}:${source.location}`;
  return chat.folder && chat.folder !== "Generale" ? `folder:${chat.folder}` : "default";
}

export function relationLabel(relation: string): string {
  if (relation === "USES" || relation.startsWith("USES_")) return t("uses");
  if (relation === "REPLACED_BY") return t("replaced by");
  if (relation === "NAMED") return t("is called");
  if (relation === "MODIFIES") return t("changes");
  if (relation === "MENTIONS") return t("mentions");
  if (relation === "DEPENDS_ON") return t("depends on");
  return t("linked to");
}

/** The memory calls the project and whoever writes "Project" and "User". */
export function personalName(node: GraphNodeSnapshot): string {
  if (node.entity_type !== "Goal") return node.label;
  return node.label === "Project" ? t("This project") : node.label === "User" ? t("You") : node.label;
}

/** Turn the project graph into the shape the canvas draws. Facts replaced later are left out. */
export function graphEventToAtlas(event: GraphActivationEvent): ConvertedMemoryGraph | null {
  const current = event.nodes.filter(n => n.status !== "superseded").map(n => ({ ...n, label: personalName(n) }));
  if (!current.length) return null;

  const withCode = current.some(n => n.area);
  const groupIndexes = new Map<string, number>();
  const groups: Cluster[] = [];
  const getGroup = (snap: GraphNodeSnapshot): number => {
    const kind = MEMORY_KINDS[snap.entity_type] ?? OTHER_KIND;
    const key = snap.area ? `folder:${snap.area}` : withCode ? "memories" : kind.color;
    const existing = groupIndexes.get(key);
    if (existing !== undefined) return existing;
    const index = groups.length;
    groups.push(snap.area
      ? { label: snap.area === "…" ? t("Other folders") : snap.area, color: FOLDER_COLORS[[...groupIndexes.keys()].filter(k => k.startsWith("folder:")).length % FOLDER_COLORS.length]! }
      : withCode ? { label: t("Memories"), color: MEMORY_COLOR } : { label: kind.label(), color: kind.color });
    groupIndexes.set(key, index);
    return index;
  };

  // One level-0 hub per group gives a clean radial layout
  const idxByEntityId = new Map<number, number>();
  const hubs = new Set<number>();
  const nodes: Vertex[] = [];
  const nodeByIdx: GraphNodeSnapshot[] = [];

  const anchors = new Set<number>();
  const retrieved = new Set<number>();

  // Sort nodes so hubs/anchors/important nodes appear first per group
  const sorted = [...current].sort((a, b) =>
    Number(b.activation_role === "anchor") - Number(a.activation_role === "anchor")
    || b.importance - a.importance
    || a.id - b.id,
  );

  for (const snap of sorted) {
    const id = nodes.length;
    const group = getGroup(snap);
    const isHub = !hubs.has(group);
    hubs.add(group);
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

    if (snap.activation_role === "anchor") {
      anchors.add(id);
    } else if (snap.activation_role === "retrieved") {
      retrieved.add(id);
    }
  }

  const edges: [number, number][] = [];
  const edgesByIdx: GraphEdgeSnapshot[] = [];
  const traversedEdges = new Set<number>();
  const edgePairSeen = new Set<string>();

  for (const e of event.edges) {
    if (e.status === "superseded") continue;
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
    if (e.traversed) traversedEdges.add(edgeIdx);
  }

  return {
    atlas: { nodes, groups, edges },
    overlay: { anchors, retrieved, traversedEdges },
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
  currentTurnId?: number;
}): Promise<MemoryContextBundle | null> {
  if (!isTauri()) return null;
  try {
    return await invoke<MemoryContextBundle>("memory_retrieve", {
      payload: {
        session_id: params.sessionId,
        project_key: params.projectKey ?? "default",
        query: params.query,
        current_turn_id: params.currentTurnId ?? null,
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

export interface MemoryProject {
  scope_id: string;
  project_key: string;
  chats: number;
  updated_at: number;
  goal: string;
  remembered_count: number;
  remembered: Array<{ text: string; at: number }>;
}

/** Every project Prism remembers, and the chats that must not be imported again. */
export async function memoryProjects(): Promise<{ projects: MemoryProject[]; known_chats: string[] } | null> {
  if (!isTauri()) return null;
  try {
    return await coreRequest("GET", "/v1/memory/projects");
  } catch {
    return null;
  }
}

export async function memoryForget(scopeId: string): Promise<void> {
  if (isTauri()) await coreRequest("DELETE", `/v1/memory/projects/${encodeURIComponent(scopeId)}`);
}
