/** Typed API client for Prism's Unified Monster Benchmark Suite (/v1/bench/*). */

import { isTauri } from "@tauri-apps/api/core";
import { coreRequest, type CloudModelSpec } from "./core";

export type PillarId =
  | "speed"
  | "coding"
  | "tools"
  | "computer_use"
  | "long_context"
  | "enterprise"
  | "blender_3d"
  | "threejs";

export type PackId = "quick" | "standard" | "full" | "custom";
export type TaskStatus = "pending" | "running" | "passed" | "partial" | "failed" | "skipped" | "error";
export type ExportFormat = "html" | "md" | "csv" | "json";

export interface PillarMeta {
  id: PillarId;
  label_it: string;
  label_en: string;
  short_it: string;
  short_en: string;
  desc_it: string;
  desc_en: string;
}

export interface PackMeta {
  id: PackId;
  label_it: string;
  label_en: string;
  desc_it: string;
  desc_en: string;
}

export interface BenchTaskSummary {
  task_id: string;
  pillar: PillarId;
  title_it: string;
  title_en: string;
  difficulty: "easy" | "medium" | "hard" | "extreme";
  kind: string;
  in_quick: boolean;
  in_standard: boolean;
  requires_tool: string | null;
  requires_vision: boolean;
  supports_human_vote: boolean;
  reference_hint: string;
  user_prompt?: string;
}

export interface ToolReadiness {
  blender: { available: boolean; executable: string | null; version: string | null };
  node: { available: boolean; executable: string | null };
  threejs: { available: boolean; bundle: string | null };
  chrome_cdp?: { available: boolean; executable: string | null };
  python: { available: boolean; version: string };
  hardware: { gpu_name: string | null; usable_vram_gb: number };
}

export interface BenchOverview {
  suite_version: string;
  pillars: PillarMeta[];
  packs: PackMeta[];
  tasks: BenchTaskSummary[];
  tools: ToolReadiness;
  cloud_models: CloudModelSpec[];
}

export interface BenchModelSpec {
  model_key: string;
  display_name: string;
  kind: "local" | "cloud";
  local_id?: string | null;
  provider?: string | null;
  cloud_model_id?: string | null;
  engine: string;
  quant: string;
  params_b: number;
  size_bytes: number;
  vision: boolean;
}

export interface BenchRuntimeHandle {
  kind: "local" | "cloud";
  endpoint?: string;
  token?: string;
  served_model?: string;
  engine?: string;
  ctx_size?: number;
  target_pid?: number | null;
  provider?: string | null;
  cloud_model_id?: string | null;
  vision?: boolean;
}

export interface CheckDetail {
  name: string;
  passed: boolean;
  weight: number;
  detail: string;
}

export interface BenchMatrixCell {
  status: TaskStatus;
  effective_score: number | null;
  auto_score: number | null;
  human_stars: number | null;
  human_note?: string;
  failure_kind?: string | null;
  summary?: string;
  decode_tps?: number | null;
  ttft_ms?: number | null;
  duration_ms?: number;
  vram_used_mib?: number | null;
  spill_mib?: number | null;
  checks?: CheckDetail[];
  raw_output?: string;
  reasoning_output?: string;
  extracted_code?: string;
  artifacts?: Record<string, unknown>;
  prompt_tokens?: number;
  output_tokens?: number;
  repeats_count?: number;
}

export interface LeaderboardRow {
  rank: number;
  model_key: string;
  display_name: string;
  kind: "local" | "cloud";
  engine: string;
  quant: string;
  params_b: number;
  size_bytes: number;
  vision: boolean;
  overall_score: number;
  auto_score: number;
  ci_low: number;
  ci_high: number;
  mean_stars: number | null;
  pillar_scores: Record<string, number | null>;
  pillar_auto_scores: Record<string, number | null>;
  mean_tps: number | null;
  median_ttft_ms: number | null;
  mean_prefill_tps: number | null;
  peak_vram_mib: number | null;
  max_spill_mib: number | null;
  score_per_gib: number | null;
  total_duration_ms: number;
  total_cost_usd: number;
  counts: Record<string, number>;
  error_count?: number;
  incomplete?: boolean;
  completed_tasks: number;
  total_tasks: number;
  failures: Record<string, number>;
}

export interface BenchSessionMeta {
  session_id: string;
  title: string;
  status: string;
  pack: PackId;
  seed: number;
  ctx_size: number;
  temperature: number;
  max_tokens: number;
  repeats: number;
  suite_version: string;
  suite_hash: string;
  meta: Record<string, unknown>;
  created_at: number;
  updated_at: number;
}

export interface BenchSessionListItem extends BenchSessionMeta {
  model_count: number;
  models?: string[];
  profile_id?: string;
  task_count: number;
  pillars?: string[];
  completed_cells: number;
  total_cells: number;
  top_model: string | null;
  top_score: number | null;
}

export interface AvailableProfile {
  profile_id: string;
  pack: PackId;
  task_count: number;
  pillars: string[];
  model_count: number;
  scan_count: number;
}

export function formatSuiteProfileLabel(pack: PackId | string, taskCount: number, pillars?: string[]): string {
  const pSet = new Set((pillars ?? []).map(p => p.toLowerCase()));
  if (pSet.size > 0 && [...pSet].every(p => p === "blender_3d" || p === "threejs")) {
    return `Solo 3D · Blender + Three.js (${taskCount} task)`;
  }
  const pNote = pSet.size > 0 ? ` · ${pSet.size} pilastri` : "";
  if (pack === "quick") return `Lampo (${taskCount} task${pNote})`;
  if (pack === "standard") return `Standard (${taskCount} task${pNote})`;
  if (pack === "full") return `Mostro Completo (${taskCount} task${pNote})`;
  return `Personalizzato (${taskCount} task${pNote})`;
}

export interface BenchDuelReport {
  model_a: LeaderboardRow;
  model_b: LeaderboardRow;
  score_delta: number;
  wins_a: number;
  wins_b: number;
  ties: number;
  sign_test_p: number;
  significant: boolean;
  pillar_deltas: Array<{
    pillar: PillarId;
    label_it: string;
    score_a: number | null;
    score_b: number | null;
    delta: number | null;
  }>;
  divergent_tasks: Array<{
    task_id: string;
    pillar: PillarId;
    title_it: string;
    winner: "a" | "b";
    score_a: number;
    score_b: number;
    summary_a: string;
    summary_b: string;
  }>;
}

export interface BenchQuantReport {
  available: boolean;
  auto_grouped_families?: string[];
  reference?: {
    model_key: string;
    display_name: string;
    quant: string;
    bpw: number;
    score: number;
    mean_tps: number | null;
    vram_mib: number | null;
  };
  rows: Array<{
    model_key: string;
    display_name: string;
    quant: string;
    bpw: number;
    size_gb: number | null;
    vram_mib: number | null;
    mean_tps: number | null;
    score: number;
    shared_tasks: number;
    diff_pct: number;
    diff_ci_low: number;
    diff_ci_high: number;
    wins_vs_ref: number;
    losses_vs_ref: number;
    p_raw: number;
    p_holm: number;
    min_detectable_gap: number | null;
    verdict: "real_loss" | "real_gain" | "noise";
  }>;
}

export interface BenchReport {
  session: BenchSessionMeta;
  pillars: PillarMeta[];
  tasks: BenchTaskSummary[];
  leaderboard: LeaderboardRow[];
  matrix: Record<string, Record<string, BenchMatrixCell>>;
  progress: { completed: number; total: number; pct: number };
  duel_default: BenchDuelReport | null;
  quantizations: BenchQuantReport;
  available_profiles?: AvailableProfile[];
}

export interface ThreeSceneBundle {
  scene: Record<string, unknown>;
  camera: { position: [number, number, number]; fov: number; target: [number, number, number] };
  times: number[];
  tracks: Record<string, number[][]>;
}

export interface BenchArtifactPayload {
  kind: "blender_3d" | "threejs" | "web_cdp" | "ui_grounding" | "agent_timeline" | "none";
  mode?: "interactive_website" | "code_animation";
  stats?: Record<string, unknown>;
  hero_url?: string | null;
  top_url?: string | null;
  wire_url?: string | null;
  blend_path?: string | null;
  hero_contrast?: number;
  render_ms?: number;
  scene_bundle?: ThreeSceneBundle;
  html?: string;
  html_path?: string;
  screen_url?: string | null;
  frame0_url?: string | null;
  frame1_url?: string | null;
  canvas_w?: number;
  canvas_h?: number;
  expected_bbox?: number[] | null;
  predicted_bbox?: number[] | null;
  click_xy?: number[] | null;
  iou?: number;
  steps?: Array<{ step: number; tool: string; args: unknown; result: string }>;
  final_config?: Record<string, unknown>;
  wizard_state?: Record<string, unknown>;
}

export const MODEL_COLORS = [
  "#90c961", // Prism Lime
  "#e09bb6", // Prism Rose
  "#5bc0eb", // Electric Cyan
  "#f2c14e", // Amber Gold
  "#c084fc", // Violet
  "#fb923c", // Orange
  "#34d399", // Emerald
  "#f87171", // Coral
];

export function modelColor(index: number): string {
  return MODEL_COLORS[index % MODEL_COLORS.length]!;
}

function qs(params: Record<string, string | number | undefined | null>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") sp.set(k, String(v));
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
}

export async function getBenchOverview(seed = 42, ctxSize = 16384): Promise<BenchOverview | null> {
  if (!isTauri()) return null;
  return coreRequest<BenchOverview>("GET", `/v1/bench/overview${qs({ seed, ctx_size: ctxSize })}`);
}

export async function listBenchSessions(): Promise<BenchSessionListItem[]> {
  if (!isTauri()) return [];
  const res = await coreRequest<{ sessions: BenchSessionListItem[] }>("GET", "/v1/bench/sessions");
  return res.sessions ?? [];
}

export async function getBenchGlobalReport(profile = "auto"): Promise<BenchReport | null> {
  if (!isTauri()) return null;
  const res = await coreRequest<{ report: BenchReport | null }>("GET", `/v1/bench/global${qs({ profile })}`);
  return res.report ?? null;
}

export async function createBenchSession(req: {
  title?: string;
  pack: PackId;
  pillars?: PillarId[];
  task_ids?: string[];
  models: BenchModelSpec[];
  seed: number;
  ctx_size: number;
  temperature: number;
  max_tokens: number;
  repeats: number;
}): Promise<BenchReport> {
  return coreRequest<BenchReport>("POST", "/v1/bench/sessions", req);
}

export async function getBenchReport(sessionId: string): Promise<BenchReport> {
  return coreRequest<BenchReport>("GET", `/v1/bench/sessions/${encodeURIComponent(sessionId)}`);
}

export async function executeBenchTask(
  sessionId: string,
  req: { model_key: string; task_id: string; repeat_idx?: number; runtime: BenchRuntimeHandle },
): Promise<{ result: Record<string, unknown>; report: BenchReport }> {
  return coreRequest("POST", `/v1/bench/sessions/${encodeURIComponent(sessionId)}/execute`, {
    model_key: req.model_key,
    task_id: req.task_id,
    repeat_idx: req.repeat_idx ?? 0,
    runtime: req.runtime,
  });
}

export async function voteBenchResult(
  sessionId: string,
  req: { model_key: string; task_id: string; stars: number | null; note?: string },
): Promise<BenchReport> {
  return coreRequest<BenchReport>("POST", `/v1/bench/sessions/${encodeURIComponent(sessionId)}/vote`, req);
}

export async function patchBenchStatus(
  sessionId: string,
  status: "created" | "running" | "paused" | "completed" | "stopped",
  title?: string,
): Promise<BenchReport> {
  return coreRequest<BenchReport>("POST", `/v1/bench/sessions/${encodeURIComponent(sessionId)}/status`, {
    status,
    title: title ?? null,
  });
}

export async function deleteBenchSession(sessionId: string): Promise<{ ok: boolean }> {
  return coreRequest("DELETE", `/v1/bench/sessions/${encodeURIComponent(sessionId)}`);
}

export async function compareBenchSessions(sessionIds: string[], title = ""): Promise<BenchReport> {
  return coreRequest<BenchReport>("POST", "/v1/bench/compare", { session_ids: sessionIds, title });
}

export async function getBenchDuel(sessionId: string, modelA: string, modelB: string): Promise<BenchDuelReport> {
  return coreRequest<BenchDuelReport>(
    "GET",
    `/v1/bench/sessions/${encodeURIComponent(sessionId)}/duel${qs({ model_a: modelA, model_b: modelB })}`,
  );
}

export async function getBenchQuants(sessionId: string, reference = ""): Promise<BenchQuantReport> {
  return coreRequest<BenchQuantReport>(
    "GET",
    `/v1/bench/sessions/${encodeURIComponent(sessionId)}/quants${qs({ reference })}`,
  );
}

export async function getBenchArtifact(sessionId: string, modelKey: string, taskId: string): Promise<BenchArtifactPayload> {
  return coreRequest<BenchArtifactPayload>(
    "GET",
    `/v1/bench/sessions/${encodeURIComponent(sessionId)}/artifact${qs({ model_key: modelKey, task_id: taskId })}`,
  );
}

export async function openBenchBlender(sessionId: string, modelKey: string, taskId: string): Promise<{ ok: boolean; blend_path: string }> {
  return coreRequest(
    "POST",
    `/v1/bench/sessions/${encodeURIComponent(sessionId)}/open_blender${qs({ model_key: modelKey, task_id: taskId })}`,
  );
}

export async function exportBenchReport(
  sessionId: string,
  fmt: ExportFormat,
): Promise<{ filename: string; format: ExportFormat; content: string }> {
  return coreRequest("GET", `/v1/bench/sessions/${encodeURIComponent(sessionId)}/export${qs({ fmt })}`);
}

export async function saveBenchExport(
  sessionId: string,
  fmt: ExportFormat,
  path?: string | null,
): Promise<{ ok: boolean; path: string; filename: string; bytes: number }> {
  return coreRequest("POST", `/v1/bench/sessions/${encodeURIComponent(sessionId)}/export_save`, {
    fmt,
    path: path ?? null,
  });
}

export async function saveBenchText(
  filename: string,
  content: string,
  path?: string | null,
): Promise<{ ok: boolean; path: string; filename: string; bytes: number }> {
  return coreRequest("POST", "/v1/bench/save_text", { filename, content, path: path ?? null });
}

export async function openBenchFile(path: string, reveal = false): Promise<{ ok: boolean; path: string }> {
  return coreRequest("POST", "/v1/bench/open_file", { path, reveal });
}
