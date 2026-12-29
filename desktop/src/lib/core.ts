import { invoke, isTauri } from "@tauri-apps/api/core";
import type { TokenEvent } from "./chat";
import { CoreError } from "./errors";

export const nativeCore = isTauri();

export type FitVerdict =
  | "PERFECT"
  | "EXCELLENT"
  | "GOOD"
  | "USABLE"
  | "TIGHT"
  | "PARTIAL_OFFLOAD"
  | "CPU_ONLY"
  | "IMPOSSIBLE";

export type Placement = "GPU" | "HYBRID" | "CPU" | "NONE";
export type CloudProviderId = "claude" | "openai" | "deepseek" | "gemini";
export type RiskLevel = "low" | "medium" | "high";
export type DownloadStatus = "queued" | "downloading" | "paused" | "verifying" | "completed" | "failed" | "cancelled";

export interface CpuInfo {
  name: string;
  cores: number;
  threads: number;
  max_mhz: number;
  avx2: boolean | null;
  avx512: boolean | null;
}

export interface RamInfo {
  total_gb: number;
  available_gb: number;
  used_gb: number;
  speed_mhz: number | null;
  ddr_type: string;
  bandwidth_gbps: number;
}

export interface GpuInfo {
  index: number;
  name: string;
  vendor: string;
  backend: string;
  vram_total_mb: number;
  vram_used_mb: number;
  vram_free_mb: number;
  driver: string | null;
  cuda_version: string | null;
  temperature_c: number | null;
  power_w: number | null;
  power_limit_w: number | null;
  utilization_pct: number | null;
  bandwidth_gbps: number;
  is_integrated: boolean;
}

export interface DriveInfo {
  mount: string;
  label: string;
  total_gb: number;
  free_gb: number;
  media_type: string;
}

export interface ResourceBudget {
  usable_vram_gb: number;
  usable_ram_gb: number;
  total_vram_gb: number;
  total_ram_gb: number;
  windows_vram_reserve_gb: number;
  windows_ram_reserve_gb: number;
  primary_gpu_name: string | null;
  primary_gpu_bw_gbps: number;
  ram_bw_gbps: number;
  summary: string;
}

export interface HardwareProfile {
  os_name: string;
  os_version: string;
  cpu: CpuInfo;
  ram: RamInfo;
  gpus: GpuInfo[];
  drives: DriveInfo[];
  budget: ResourceBudget;
  detected_at: number;
}

export interface LiveTelemetry {
  timestamp: number;
  gpu_name: string | null;
  vram_total_mb: number;
  vram_used_mb: number;
  vram_free_mb: number;
  gpu_util_pct: number | null;
  gpu_temp_c: number | null;
  gpu_power_w: number | null;
  ram_total_gb: number;
  ram_used_gb: number;
  ram_available_gb: number;
  cpu_load_pct: number | null;
  nvme_free_gb: number | null;
  nvme_mount: string | null;
  spill_mib: number | null;
}

export interface FitResult {
  verdict: FitVerdict;
  placement: Placement;
  score: number;
  quant: string;
  quality_pct: number;
  quality_label: string;
  weights_gb: number;
  kv_cache_gb: number;
  overhead_gb: number;
  total_gb: number;
  gpu_offload_pct: number;
  estimated_tps: number;
  recommended_ctx: number;
  reasons: string[];
}

/** The separate file without which a model cannot read pictures. */
export interface VisionFile {
  filename: string;
  size_bytes: number;
  size_gb: number;
  download_url: string;
  sha256: string | null;
}

export interface ModelFileEntry {
  filename: string;
  quant: string;
  size_bytes: number;
  size_gb: number;
  download_url: string;
  sha256: string | null;
  installed_path: string | null;
  vision?: VisionFile | null;
  fit: FitResult;
}

export interface ModelCard {
  id: string;
  repo: string;
  name: string;
  publisher: string;
  source: "installed" | "seed" | "huggingface";
  installed: boolean;
  installed_path: string | null;
  params_b: number;
  active_params_b: number;
  alignment: "standard" | "uncensored";
  vision: boolean;
  tool_use: boolean;
  reasoning: boolean;
  tasks: string[];
  downloads: number;
  likes: number;
  max_context: number;
  recommended_quant: string;
  size_gb: number;
  fit: FitResult;
  files: ModelFileEntry[];
  backend_hint: string;
  measured_tps?: number | null;
  measured_ttft_ms?: number | null;
  measured_source?: string | null;
  measured_at?: number | null;
  measured_engine?: string | null;
  autotune_profile?: AutoTuneProfile | null;
}

export interface DraftCandidate {
  id: string;
  name: string;
  size_bytes: number;
  architecture?: string | null;
  spec_type: string;
  n_max: number;
}

export interface AutoTuneCandidate {
  id: string;
  label: string;
  gpu_layers: string;
  kv_cache: "q8_0" | "q4_0" | "f16";
  flash_attn: "auto" | "on" | "off";
  ctx_size: number;
  draft_model?: string | null;
  draft_name?: string | null;
  spec_type: string;
  spec_draft_n_max: number;
  is_baseline?: boolean;
}

export interface AutoTuneTrial {
  candidate: AutoTuneCandidate;
  ok: boolean;
  error?: string | null;
  measured_tps: number;
  ttft_ms?: number | null;
  prefill_tps?: number | null;
  vram_used_mib?: number | null;
  spill_mib?: number | null;
  actual_ctx?: number | null;
  output_tokens: number;
  score: number;
  winner: boolean;
}

export interface AutoTuneProfile {
  model_id: string;
  model_name: string;
  engine: string;
  gpu_layers: string;
  kv_cache: "q8_0" | "q4_0" | "f16";
  flash_attn: "auto" | "on" | "off";
  ctx_size: number;
  draft_model?: string | null;
  draft_name?: string | null;
  spec_type: string;
  spec_draft_n_max: number;
  measured_tps: number;
  ttft_ms?: number | null;
  prefill_tps?: number | null;
  vram_used_mib?: number | null;
  spill_mib?: number | null;
  score: number;
  baseline_tps?: number | null;
  gain_pct?: number | null;
  gpu_name: string;
  trials: AutoTuneTrial[];
  tuned_at: number;
  summary: string;
}

export interface AutoTunePlanResponse {
  model_id: string;
  model_name: string;
  engine: string;
  gpu_name: string;
  usable_vram_gb: number;
  draft_candidates: DraftCandidate[];
  candidates: AutoTuneCandidate[];
}

export interface TuneLaunchOverride {
  gpuLayers?: string;
  kvCache?: string;
  flashAttn?: string;
  ctxSize?: number;
  draftModel?: string | null;
  specType?: string;
  specDraftNMax?: number;
}

export interface MeasuredBenchmark {
  model_id: string;
  model_name: string;
  measured_tps: number;
  ttft_ms: number | null;
  prefill_tps: number | null;
  prompt_tokens: number;
  output_tokens: number;
  ctx_size: number;
  vram_used_mib: number | null;
  spill_mib: number | null;
  engine: string;
  source: string;
  measured_at: number;
}

export interface HardwareRecommendation {
  rank: number;
  tier: string;
  name: string;
  repo: string;
  installed: boolean;
  installed_id: string | null;
  params_b: number;
  active_params_b: number;
  best_quant: string;
  quality_pct: number;
  quality_label: string;
  best_engine: string;
  engine_required: boolean;
  engine_note: string;
  tokens_per_sec: number;
  measured: boolean;
  measured_ttft_ms: number | null;
  vram_gb: number;
  recommended_ctx: number;
  verdict: FitVerdict;
  score: number;
  vision: boolean;
  reasoning: boolean;
  alignment: string;
}

export interface HardwareRecommendResponse {
  scanned_at: number;
  gpu_name: string;
  usable_vram_gb: number;
  total_vram_gb: number;
  usable_ram_gb: number;
  gpu_bandwidth_gbps: number;
  best_overall_engine: string;
  best_overall_reason: string;
  qwen4_fast_available: boolean;
  installed_count: number;
  measured_count: number;
  recommendations: HardwareRecommendation[];
}

export interface ModelsSearchResponse {
  models: ModelCard[];
  budget: ResourceBudget;
  total: number;
  hf_online?: boolean;
  qwen4_fast_available?: boolean;
}

export interface DiskPlan {
  allowed: boolean;
  target_dir: string;
  drive: string;
  size_gb: number;
  free_gb: number;
  reserve_gb: number;
  free_after_gb: number;
  reason: string;
  suggested_max_gb: number;
}

export interface DownloadRecord {
  id: string;
  repo: string;
  filename: string;
  quant: string;
  url: string;
  target_dir: string;
  target_path: string;
  size_bytes: number;
  downloaded_bytes: number;
  progress_pct: number;
  speed_mbps: number;
  eta_seconds: number | null;
  sha256_expected: string | null;
  sha256_actual: string | null;
  status: DownloadStatus;
  error: string | null;
  created_at: number;
  updated_at: number;
}

export interface DownloadsResponse {
  downloads: DownloadRecord[];
  models_dir: string;
  reserve_gb: number;
}

export interface LoadPoint {
  ctx_size: number;
  vram_mib: number;
  spill_mib: number;
  tps: number | null;
  ts: number;
}

export interface LearnedVramProfile {
  model_key: string;
  fixed_mib: number;
  per_1k_mib: number;
  source: "estimated" | "measured_1pt" | "learned_linear";
  points: LoadPoint[];
  last_spill_mib: number;
  updated_at: number;
}

export interface ContextPlan {
  model_key: string;
  requested_ctx: number;
  recommended_ctx: number;
  free_vram_mib: number;
  estimated_vram_mib: number;
  margin_mib: number;
  profile_source: string;
  clamped: boolean;
  reason: string;
}

export interface SpillCheckResult {
  model_key: string;
  ctx_size: number;
  spill_mib: number | null;
  free_vram_mib: number;
  spilling: boolean;
  strikes: number;
  should_shrink: boolean;
  recommended_ctx: number;
  message: string;
}

export interface BlenderStatus {
  available: boolean;
  executable: string | null;
  version: string | null;
  scene_path: string | null;
  scene_exists: boolean;
  preview_path: string | null;
}

export interface BlenderRunResult {
  ok: boolean;
  scene_path: string;
  preview_path: string | null;
  preview_data_url: string | null;
  summary: Record<string, unknown>;
  stdout: string;
  stderr?: string;
  error?: string | null;
}

export interface WorkspaceSkillInfo {
  name: string;
  path: string;
  description: string;
}

export interface WorkspaceSkillsResponse {
  skills: WorkspaceSkillInfo[];
  matched_count: number;
  prompt_block: string;
}

export interface CloudModelSpec {
  key: string;
  provider: CloudProviderId;
  model_id: string;
  label: string;
  context_length: number;
  vision: boolean;
  tool_use: boolean;
  input_usd_per_1m: number;
  output_usd_per_1m: number;
  custom?: boolean;
}

export interface CloudProviderStatus {
  id: CloudProviderId;
  name: string;
  configured: boolean;
  hint: string;
  dpapi_protected: boolean;
  models: CloudModelSpec[];
}

export interface CloudStatusResponse {
  providers: CloudProviderStatus[];
  models: CloudModelSpec[];
}

export interface PendingApproval {
  id: string;
  session_id: string;
  tool: string;
  arguments: Record<string, unknown>;
  risk: RiskLevel;
  reason: string;
  workspace: string;
  created_at: number;
  decision: "pending" | "approved" | "approved_session" | "approved_always" | "denied";
  comment: string;
  never_bypass?: boolean;
  once_per_target?: boolean;
  /** What one yes is good for until the end of the request. "web": searching and reading the web. "read:…", "write:…": a folder outside the project. */
  covers?: string;
  /** What a yes for good would cover, in words. Empty when Prism has to ask every time. */
  remember?: string;
  preview_data_url?: string | null;
}

export interface AgentStepTrace {
  step: number;
  tool: string;
  arguments: Record<string, unknown>;
  risk: RiskLevel;
  status: "executed" | "denied" | "error" | "pending_approval";
  output: string;
  duration_ms: number;
  saved_file: string | null;
  pages?: number | null;
  preview_data_url: string | null;
}

export interface AgentRunResponse {
  run_id: string;
  status: "completed" | "approval_required" | "error" | "cancelled";
  answer: string;
  steps: AgentStepTrace[];
  pending_approval: PendingApproval | null;
  preview_data_url: string | null;
  scene_path: string | null;
  prompt_tokens: number;
  completion_tokens: number;
  /** Taken in the window at the end, while prompt_tokens adds up all the steps. */
  context_tokens?: number;
  decode_tps: number | null;
  ttft_ms?: number | null;
  prefill_ms?: number | null;
  cost_usd: number;
  visual_review_passes: number;
  error: string | null;
  /** Written by the person when the work was already over: nobody read it. */
  unread?: string[];
  /** The model's server closed: starting it again may be enough. */
  model_lost?: boolean;
  /** It is still switched on but does nothing: it must be closed first. */
  model_stuck?: boolean;
  /** Times the model was caught repeating itself and put back on track. */
  loops?: number;
  todo?: TodoItem[];
  changes?: ChangedFile[];
  changes_id?: string | null;
}

/** A part of the work, as the model listed it. */
export interface TodoItem { text: string; done: boolean }

/** A project file that an answer created, changed or deleted. */
export interface ChangedFile { path: string; kind: "created" | "modified" | "deleted"; added: number; removed: number; diff?: string }

/** A command that stays on after the answer, such as a server. */
export interface BackgroundTask { id: string; command: string; started: number }

/** Work of the agent that did not finish, kept on disk. One per chat. */
export interface UnfinishedRun {
  session_id: string;
  run_id: string;
  state: "running" | "interrupted" | "stopped" | "waiting" | "error";
  updated_at: number;
  request: string;
  workspace: string;
  has_images: boolean;
  steps: Array<Pick<AgentStepTrace, "tool" | "status" | "saved_file" | "pages">>;
  approval: PendingApproval | null;
}

/** A program or service that gives the agent more tools (Model Context Protocol). */
export interface ToolServer {
  name: string;
  where: string;
  enabled: boolean;
  ask: boolean;
  state: "off" | "error" | "ready" | "idle";
  error: string;
  tools: number;
  tool_names: string[];
  secrets: string[];
}

export interface EnsuredRuntime {
  endpoint: string;
  token: string;
  model: string;
  ctxSize: number;
  pid: number | null;
  vision: boolean;
  autotuneActive?: boolean;
  launchSummary?: string | null;
}

export interface RuntimeUpdateItem {
  id: string;
  name: string;
  repo: string;
  installed: boolean;
  installed_version: string | null;
  latest_version: string | null;
  update_available: boolean;
  release_url: string | null;
  published_at: string | null;
}

export interface RuntimeUpdatesResponse {
  checked_at: number | null;
  next_check_at: number | null;
  interval_seconds: number;
  from_cache: boolean;
  runtimes: RuntimeUpdateItem[];
  updates: RuntimeUpdateItem[];
}

export async function coreRequest<T>(method: "GET" | "POST" | "DELETE", path: string, body?: unknown): Promise<T> {
  if (!isTauri()) {
    throw new Error("Prism Desktop required");
  }
  try {
    return await invoke<T>("core_request", { method, path, body: body ?? null });
  } catch (failure) {
    throw new CoreError(String(failure));
  }
}

function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") sp.set(k, String(v));
  }
  const str = sp.toString();
  return str ? `?${str}` : "";
}

// --- 1. Hardware & Live Telemetry ---
export async function getHardwareProfile(force = false): Promise<HardwareProfile | null> {
  if (!isTauri()) return null;
  try {
    return await coreRequest<HardwareProfile>("GET", `/v1/hardware/profile${qs({ force })}`);
  } catch {
    return null;
  }
}

export async function getHardwareLive(opts?: {
  modelsDir?: string;
  includeSpill?: boolean;
  targetPid?: number | null;
}): Promise<LiveTelemetry | null> {
  if (!isTauri()) return null;
  try {
    return await coreRequest<LiveTelemetry>(
      "GET",
      `/v1/hardware/live${qs({
        models_dir: opts?.modelsDir,
        include_spill: opts?.includeSpill ? "true" : "false",
        target_pid: opts?.targetPid ?? undefined,
      })}`,
    );
  } catch {
    return null;
  }
}

export async function scanHardwareRecommendations(req?: {
  ctx_size?: number;
  models_dir?: string;
  force_scan?: boolean;
}): Promise<HardwareRecommendResponse> {
  return coreRequest<HardwareRecommendResponse>("POST", "/v1/hardware/recommend", {
    ctx_size: req?.ctx_size ?? 32768,
    models_dir: req?.models_dir ?? "",
    force_scan: req?.force_scan ?? true,
  });
}

// --- 1b. Real Measured Benchmarks ---
export async function listMeasuredBenchmarks(): Promise<MeasuredBenchmark[]> {
  if (!isTauri()) return [];
  try {
    const res = await coreRequest<{ benchmarks: MeasuredBenchmark[] }>("GET", "/v1/benchmarks/measured");
    return res.benchmarks ?? [];
  } catch {
    return [];
  }
}

export async function recordMeasuredBenchmark(req: {
  model_id: string;
  model_name: string;
  measured_tps: number;
  ttft_ms?: number | null;
  prompt_tokens?: number;
  output_tokens?: number;
  ctx_size?: number;
  engine?: string;
  source?: string;
}): Promise<MeasuredBenchmark | null> {
  if (!isTauri()) return null;
  try {
    return await coreRequest<MeasuredBenchmark>("POST", "/v1/benchmarks/record", req);
  } catch {
    return null;
  }
}

export async function runLiveBenchmark(req: {
  endpoint: string;
  token?: string;
  served_model: string;
  model_id: string;
  model_name: string;
  ctx_size?: number;
  engine?: string;
  target_pid?: number | null;
  max_tokens?: number;
}): Promise<MeasuredBenchmark> {
  return coreRequest<MeasuredBenchmark>("POST", "/v1/benchmarks/run", {
    endpoint: req.endpoint,
    token: req.token ?? "",
    served_model: req.served_model,
    model_id: req.model_id,
    model_name: req.model_name,
    ctx_size: req.ctx_size ?? 16384,
    engine: req.engine ?? "llama.cpp",
    target_pid: req.target_pid ?? null,
    max_tokens: req.max_tokens ?? 64,
  });
}

// --- 1c. Model Auto-Tune (Measure Real Configs & Save Winning Profile in SQLite) ---
export async function listDraftCandidates(directory: string | undefined, model: string): Promise<DraftCandidate[]> {
  if (!isTauri()) return [];
  try {
    const raw = await invoke<Array<{
      id: string;
      name: string;
      sizeBytes: number;
      architecture?: string | null;
      specType: string;
      nMax: number;
    }>>("chat_list_drafts", {
      directory: directory || null,
      model,
    });
    return (raw ?? []).map(d => ({
      id: d.id,
      name: d.name,
      size_bytes: d.sizeBytes,
      architecture: d.architecture ?? null,
      spec_type: d.specType,
      n_max: d.nMax,
    }));
  } catch {
    return [];
  }
}

export async function listAutoTuneProfiles(): Promise<AutoTuneProfile[]> {
  if (!isTauri()) return [];
  try {
    const res = await coreRequest<{ profiles: AutoTuneProfile[] }>("GET", "/v1/autotune/profiles");
    return res.profiles ?? [];
  } catch {
    return [];
  }
}

export async function getAutoTuneProfile(opts: {
  model_id?: string;
  model_key?: string;
  model_name?: string;
}): Promise<AutoTuneProfile | null> {
  if (!isTauri()) return null;
  try {
    const res = await coreRequest<{ profile: AutoTuneProfile | null }>(
      "GET",
      `/v1/autotune/profile${qs({
        model_id: opts.model_id,
        model_key: opts.model_key,
        model_name: opts.model_name,
      })}`,
    );
    return res.profile ?? null;
  } catch {
    return null;
  }
}

export async function deleteAutoTuneProfile(opts: {
  model_id?: string;
  model_key?: string;
  model_name?: string;
}): Promise<{ ok: boolean; deleted: boolean }> {
  return coreRequest<{ ok: boolean; deleted: boolean }>(
    "DELETE",
    `/v1/autotune/profile${qs({
      model_id: opts.model_id,
      model_key: opts.model_key,
      model_name: opts.model_name,
    })}`,
  );
}

export async function planAutoTune(req: {
  model_id: string;
  model_name: string;
  engine?: string;
  size_bytes?: number | null;
  layers?: number | null;
  max_context?: number | null;
  draft_candidates?: DraftCandidate[];
  preferred_draft_id?: string | null;
}): Promise<AutoTunePlanResponse> {
  return coreRequest<AutoTunePlanResponse>("POST", "/v1/autotune/plan", {
    model_id: req.model_id,
    model_name: req.model_name,
    engine: req.engine ?? "llama.cpp",
    size_bytes: req.size_bytes ?? null,
    layers: req.layers ?? null,
    max_context: req.max_context ?? null,
    draft_candidates: req.draft_candidates ?? [],
    preferred_draft_id: req.preferred_draft_id ?? null,
  });
}

export async function measureAutoTuneTrial(req: {
  endpoint: string;
  token?: string;
  served_model: string;
  candidate: AutoTuneCandidate;
  actual_ctx?: number | null;
  target_pid?: number | null;
  max_tokens?: number;
}): Promise<AutoTuneTrial> {
  return coreRequest<AutoTuneTrial>("POST", "/v1/autotune/measure", {
    endpoint: req.endpoint,
    token: req.token ?? "",
    served_model: req.served_model,
    candidate: req.candidate,
    actual_ctx: req.actual_ctx ?? null,
    target_pid: req.target_pid ?? null,
    max_tokens: req.max_tokens ?? 56,
  });
}

export async function commitAutoTune(req: {
  model_id: string;
  model_name: string;
  engine?: string;
  trials: AutoTuneTrial[];
  gpu_name?: string;
}): Promise<AutoTuneProfile> {
  return coreRequest<AutoTuneProfile>("POST", "/v1/autotune/commit", {
    model_id: req.model_id,
    model_name: req.model_name,
    engine: req.engine ?? "llama.cpp",
    trials: req.trials,
    gpu_name: req.gpu_name ?? "",
  });
}

// --- 2. Fit Engine & Model Explorer ---
export async function searchModels(params: {
  query?: string;
  scope?: "all" | "installed" | "local" | "hf";
  task?: string;
  alignment?: "all" | "standard" | "uncensored";
  ctxSize?: number;
  liveHf?: boolean;
  modelsDir?: string;
}): Promise<ModelsSearchResponse> {
  return coreRequest<ModelsSearchResponse>(
    "GET",
    `/v1/models/search${qs({
      query: params.query ?? "",
      scope: params.scope ?? "all",
      task: params.task ?? "all",
      alignment: params.alignment ?? "all",
      ctx_size: params.ctxSize ?? 16384,
      live_hf: params.liveHf === false ? "false" : "true",
      models_dir: params.modelsDir ?? "",
    })}`,
  );
}

export async function inspectModelFiles(repo: string, ctxSize = 16384): Promise<{ repo: string; files: ModelFileEntry[] }> {
  return coreRequest("GET", `/v1/models/files${qs({ repo, ctx_size: ctxSize })}`);
}

export async function analyzeModelFit(req: {
  name: string;
  quant?: string;
  size_bytes?: number;
  ctx_size?: number;
  kv_quant?: string;
  vision?: boolean;
}): Promise<FitResult> {
  return coreRequest("POST", "/v1/models/fit", req);
}

// --- 3. Safe Downloads with Disk-Safety Gate ---
export async function listDownloads(): Promise<DownloadsResponse> {
  return coreRequest<DownloadsResponse>("GET", "/v1/downloads");
}

export async function planDownload(req: { target_dir?: string; size_bytes: number; reserve_gb?: number }): Promise<DiskPlan> {
  return coreRequest<DiskPlan>("POST", "/v1/downloads/plan", req);
}

export async function startDownload(req: {
  repo: string;
  filename: string;
  url: string;
  size_bytes: number;
  quant: string;
  sha256?: string | null;
  vision?: VisionFile | null;
  target_dir?: string | null;
  reserve_gb?: number | null;
}): Promise<{ download: DownloadRecord; downloads: DownloadRecord[]; plan: DiskPlan }> {
  return coreRequest("POST", "/v1/downloads", req);
}

/** What a model takes on the disk, with the file that lets it see. */
export function downloadBytes(file: ModelFileEntry): number {
  return file.size_bytes + (file.vision?.size_bytes ?? 0);
}

export async function downloadAction(
  downloadId: string,
  action: "pause" | "resume" | "cancel" | "retry" | "delete",
): Promise<{ ok: boolean; download: DownloadRecord | null }> {
  return coreRequest("POST", `/v1/downloads/${encodeURIComponent(downloadId)}/action`, { action });
}

// --- 4. Smart VRAM Gateway ---
export async function listVramProfiles(): Promise<LearnedVramProfile[]> {
  if (!isTauri()) return [];
  try {
    const res = await coreRequest<{ profiles: LearnedVramProfile[] }>("GET", "/v1/gateway/profiles");
    return res.profiles ?? [];
  } catch {
    return [];
  }
}

export async function planGatewayCtx(req: {
  model_key: string;
  requested_ctx: number;
  max_model_ctx?: number;
  size_bytes?: number;
}): Promise<ContextPlan | null> {
  if (!isTauri()) return null;
  try {
    return await coreRequest<ContextPlan>("POST", "/v1/gateway/plan", req);
  } catch {
    return null;
  }
}

export async function checkVramSpill(req: {
  model_key: string;
  ctx_size: number;
  target_pid?: number | null;
}): Promise<SpillCheckResult | null> {
  if (!isTauri()) return null;
  try {
    return await coreRequest<SpillCheckResult>("POST", "/v1/gateway/spill", req);
  } catch {
    return null;
  }
}

// --- 5. Headless Blender ---
export async function getBlenderStatus(sessionId = "default", workspace = ""): Promise<BlenderStatus | null> {
  if (!isTauri()) return null;
  try {
    return await coreRequest<BlenderStatus>(
      "GET",
      `/v1/blender/status${qs({ session_id: sessionId, workspace })}`,
    );
  } catch {
    return null;
  }
}

export async function executeBlenderScene(req: {
  session_id: string;
  workspace?: string | null;
  code: string;
  render_preview?: boolean;
  reset_scene?: boolean;
}): Promise<BlenderRunResult> {
  return coreRequest<BlenderRunResult>("POST", "/v1/blender/execute", req);
}

export async function openBlenderScene(sessionId = "default", workspace = ""): Promise<{ ok: boolean; error?: string }> {
  return coreRequest("POST", `/v1/blender/open${qs({ session_id: sessionId, workspace })}`, {});
}

// --- 6. Workspace SKILL.md ---
export async function discoverWorkspaceSkills(workspace: string, query = ""): Promise<WorkspaceSkillsResponse | null> {
  if (!isTauri() || !workspace) return null;
  try {
    return await coreRequest<WorkspaceSkillsResponse>("POST", "/v1/skills/workspace", { workspace, query });
  } catch {
    return null;
  }
}

export function importWorkspaceSkills(workspace: string, url: string): Promise<{ repository: string; path: string; count: number }> {
  return coreRequest("POST", "/v1/skills/import", { workspace, url });
}

// --- 7. Cloud DPAPI Key Vault ---
export async function getCloudStatus(): Promise<CloudStatusResponse | null> {
  if (!isTauri()) return null;
  try {
    return await coreRequest<CloudStatusResponse>("GET", "/v1/cloud/status");
  } catch {
    return null;
  }
}

export async function saveCloudKey(provider: CloudProviderId, apiKey: string): Promise<{ provider: string; configured: boolean; hint: string }> {
  return coreRequest("POST", "/v1/cloud/key", { provider, api_key: apiKey });
}

export async function deleteCloudKey(provider: CloudProviderId): Promise<{ ok: boolean; provider: string }> {
  return coreRequest("DELETE", `/v1/cloud/key/${encodeURIComponent(provider)}`);
}

export async function testCloudKey(provider: CloudProviderId): Promise<{ ok: boolean; status?: number; error?: string | null }> {
  return coreRequest("POST", `/v1/cloud/test/${encodeURIComponent(provider)}`, {});
}

export async function addCustomCloudModel(
  provider: CloudProviderId,
  modelId: string,
  label = "",
  vision = true,
  toolUse = true,
): Promise<CloudModelSpec> {
  return coreRequest("POST", "/v1/cloud/models/custom", {
    provider,
    model_id: modelId,
    label,
    vision,
    tool_use: toolUse,
  });
}

export async function deleteCustomCloudModel(
  provider: CloudProviderId,
  modelId: string,
): Promise<{ ok: boolean; removed: boolean; provider: string; model_id: string }> {
  return coreRequest("DELETE", `/v1/cloud/models/custom/${encodeURIComponent(provider)}/${encodeURIComponent(modelId)}`);
}

// --- 7b. Pure-Rust Sculta 3D Modeling Engine ---
export interface ScultaStatus {
  available: boolean;
  binary_path: string | null;
  version: string | null;
  glb_path: string;
  preview_path: string | null;
}

export interface ScultaExecResult {
  ok: boolean;
  version: string | null;
  glb_path: string;
  script_path: string;
  preview_path: string | null;
  preview_data_url: string | null;
  observation: Record<string, unknown>;
  strict_fallback: boolean;
  stdout: string;
  error: string;
  duration_ms: number;
}

export async function getScultaStatus(sessionId = "default", workspace = ""): Promise<ScultaStatus> {
  const qs = new URLSearchParams({ session_id: sessionId });
  if (workspace) qs.set("workspace", workspace);
  return coreRequest<ScultaStatus>("GET", `/v1/sculta/status?${qs.toString()}`);
}

export async function getScultaSpec(topic = ""): Promise<{ ok: boolean; version?: string; spec: string; error?: string }> {
  const qs = topic ? `?topic=${encodeURIComponent(topic)}` : "";
  return coreRequest("GET", `/v1/sculta/spec${qs}`);
}

export async function evalScultaScene(req: {
  code: string;
  session_id?: string;
  workspace?: string;
  view?: "quad" | "iso" | "front" | "back" | "left" | "right" | "top";
  size?: number;
  profile?: "general" | "mechanical" | "print";
  strict?: boolean;
  unit?: string;
}): Promise<ScultaExecResult> {
  return coreRequest<ScultaExecResult>("POST", "/v1/sculta/eval", {
    code: req.code,
    session_id: req.session_id ?? "default",
    workspace: req.workspace ?? "",
    view: req.view ?? "quad",
    size: req.size ?? 768,
    profile: req.profile ?? "general",
    strict: req.strict ?? true,
    unit: req.unit ?? "m",
  });
}

export async function openScultaOutput(sessionId = "default", workspace = "", reveal = false): Promise<{ ok: boolean; path: string; error?: string }> {
  return coreRequest("POST", "/v1/sculta/open", { session_id: sessionId, workspace, reveal });
}

// --- 8. Agentic Tool Loop + Local Runtime Ensure ---
export async function ensureLocalRuntime(
  directory: string | undefined,
  model: string,
  ctxSize: number,
  vision = true,
  tuneConfig?: TuneLaunchOverride | null,
  strictCtx = false,
): Promise<EnsuredRuntime> {
  if (!isTauri()) throw new Error("Prism Desktop required");
  return invoke<EnsuredRuntime>("chat_ensure_runtime", {
    directory: directory || null,
    model,
    ctxSize,
    vision,
    tuneConfig: tuneConfig ?? null,
    strictCtx,
  });
}

export async function runAgentTurn(req: {
  session_id: string;
  project_key: string;
  messages: Array<{ role: string; content: string | Array<Record<string, unknown>> }>;
  workspace?: string | null;
  model_spec: Record<string, unknown>;
  enable_tools: boolean;
  include_blender: boolean;
  include_computer_use?: boolean;
  visual_review: boolean;
  vision_capable: boolean;
  needs_vision?: boolean;
  trust_session?: boolean;
  progress_id?: string;
  continue_run?: string;
  decision?: "approved" | "approved_session" | "approved_always" | "denied";
  comment?: string;
  /** Look at everything, change nothing, answer with a plan. */
  plan?: boolean;
  /** The answer this message comes after, and how many of the messages were said since: the work before it is still known. */
  follows?: string;
  newer?: number;
}): Promise<AgentRunResponse> {
  return coreRequest<AgentRunResponse>("POST", "/v1/agent/turn", req);
}

export type AgentProgress = {
  text: string;
  tool: string | null;
  tokens: number | null;
  decode: number | null;
  steps: Array<Pick<AgentStepTrace, "tool" | "status" | "saved_file" | "pages">>;
  /** How many of the messages written meanwhile it has read. */
  heard?: number;
  todo?: TodoItem[];
  /** What it is doing now: see `Activity`. */
  stage?: string;
  target?: string;
  read?: number | null;
  quiet?: number | null;
  loops?: number;
  /** The newest tokens, when asked for, and how many there have been. */
  trace?: TokenEvent[];
  traced?: number;
};

/** `since`: how many live tokens the page already has. Without it none are sent. */
export function pollAgentProgress(id: string, since?: number): Promise<AgentProgress | null> {
  return coreRequest("GET", `/v1/agent/progress/${encodeURIComponent(id)}${since === undefined ? "" : qs({ since })}`);
}

export function cancelAgentTurn(id: string): Promise<{ cancelled: boolean }> {
  return coreRequest("POST", `/v1/agent/cancel/${encodeURIComponent(id)}`, {});
}

/** Tell the agent something while it works. False when it is no longer working. */
export async function sayToAgent(id: string, text: string): Promise<boolean> {
  return (await coreRequest<{ delivered: boolean }>("POST", `/v1/agent/message/${encodeURIComponent(id)}`, { text })).delivered;
}

export async function findUnfinishedWork(sessionId: string): Promise<UnfinishedRun | undefined> {
  if (!isTauri()) return undefined;
  const { runs } = await coreRequest<{ runs: UnfinishedRun[] }>("GET", `/v1/agent/unfinished${qs({ session_id: sessionId })}`);
  return runs.find(run => run.state !== "running");
}

/** Throw away the unfinished work of a chat. With `forget` also what was finished: the chat is gone. */
export async function discardAgentWork(sessionId: string, forget = false): Promise<void> {
  if (isTauri()) await coreRequest("DELETE", `/v1/agent/unfinished${qs({ session_id: sessionId, forget })}`);
}

export function answerChanges(sessionId: string, id: string): Promise<{ undone: boolean; files: ChangedFile[] }> {
  return coreRequest("GET", `/v1/agent/changes/${encodeURIComponent(id)}${qs({ session_id: sessionId })}`);
}

/** Put the files as they were before an answer, or (`back`) as it left them. Files changed since then are skipped. */
export function undoChanges(sessionId: string, id: string, back: boolean): Promise<{ undone: boolean; done: string[]; skipped: string[] }> {
  return coreRequest("POST", `/v1/agent/changes/${encodeURIComponent(id)}`, { session_id: sessionId, back });
}

export async function backgroundTasks(sessionId: string): Promise<BackgroundTask[]> {
  if (!isTauri()) return [];
  return (await coreRequest<{ tasks: BackgroundTask[] }>("GET", `/v1/agent/background${qs({ session_id: sessionId })}`)).tasks;
}

export async function stopBackgroundTask(sessionId: string, id: string): Promise<void> {
  await coreRequest("DELETE", `/v1/agent/background/${encodeURIComponent(id)}${qs({ session_id: sessionId })}`);
}

/** A permission the person gave for good. An empty project stands for the chats without one. */
export interface GivenPermission { id: string; project: string; kind: "command" | "prefix" | "tool" | "open" | "read" | "write"; shown: string }

/** The permissions given for good, after taking one back if asked. */
export async function permissionsGiven(takeBack?: string): Promise<GivenPermission[]> {
  if (!isTauri()) return [];
  const path = "/v1/tools/permissions";
  return (await coreRequest<{ permissions: GivenPermission[] }>(takeBack ? "DELETE" : "GET", takeBack ? `${path}/${encodeURIComponent(takeBack)}` : path)).permissions;
}

/** Whether the agent may search and read the web without asking each time. */
export async function webAllowed(change?: boolean): Promise<boolean> {
  if (!isTauri()) return false;
  const answer = change === undefined ? coreRequest<{ allowed: boolean }>("GET", "/v1/tools/web") : coreRequest<{ allowed: boolean }>("POST", "/v1/tools/web", { allowed: change });
  return (await answer).allowed;
}

export async function toolServers(connect = false): Promise<ToolServer[]> {
  if (!isTauri()) return [];
  return (await coreRequest<{ servers: ToolServer[] }>("GET", `/v1/mcp/servers${qs({ connect })}`)).servers;
}

export async function addToolServer(name: string, source: string, secrets: string): Promise<ToolServer[]> {
  return (await coreRequest<{ servers: ToolServer[] }>("POST", "/v1/mcp/servers", { name, source, secrets })).servers;
}

export async function changeToolServer(name: string, change: { enabled?: boolean; ask?: boolean }): Promise<ToolServer[]> {
  return (await coreRequest<{ servers: ToolServer[] }>("POST", `/v1/mcp/servers/${encodeURIComponent(name)}`, change)).servers;
}

export async function removeToolServer(name: string): Promise<ToolServer[]> {
  return (await coreRequest<{ servers: ToolServer[] }>("DELETE", `/v1/mcp/servers/${encodeURIComponent(name)}`)).servers;
}

export async function getRuntimeUpdates(force = false): Promise<RuntimeUpdatesResponse | null> {
  if (!isTauri()) return null;
  try {
    return await coreRequest<RuntimeUpdatesResponse>(
      "GET",
      `/v1/runtimes/updates${force ? "?force=true" : ""}`,
    );
  } catch {
    return null;
  }
}

// --- Pure helpers (unit-testable) ---
export function isCloudModelId(id: string | null | undefined): boolean {
  return !!id && id.startsWith("cloud:");
}

export function parseCloudModelId(id: string): { provider: CloudProviderId; modelId: string } | null {
  if (!isCloudModelId(id)) return null;
  const parts = id.split(":");
  if (parts.length < 3) return null;
  const provider = parts[1] as CloudProviderId;
  const modelId = parts.slice(2).join(":");
  if (!["claude", "openai", "deepseek", "gemini"].includes(provider) || !modelId) return null;
  return { provider, modelId };
}

export function verdictBadgeClass(verdict: FitVerdict): string {
  switch (verdict) {
    case "PERFECT":
    case "EXCELLENT":
      return "fit-perfect";
    case "GOOD":
    case "USABLE":
      return "fit-good";
    case "TIGHT":
    case "PARTIAL_OFFLOAD":
      return "fit-tight";
    default:
      return "fit-bad";
  }
}

export function formatEta(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return "—";
  const s = Math.round(seconds);
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  const rem = s % 60;
  if (m < 60) return `${m}m ${rem}s`;
  const h = Math.floor(m / 60);
  return `${h}h ${m % 60}m`;
}
