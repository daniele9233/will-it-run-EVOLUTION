import { invoke } from "@tauri-apps/api/core";
import { coreRequest } from "./core";

const ROOT = "/v1/studio3d";

export type Studio3DStyle = "cycles" | "animation" | "anime" | "low-poly" | "cad";
export type Studio3DMode = "auto" | "sculpt" | "box";
export type Studio3DTransport = "auto" | "live" | "headless";
export type Studio3DEngine = "auto" | "blender" | "solidcraft" | "mapanything" | "hunyuan3d";
export type Studio3DStepKind = "blender" | "solidcraft" | "mapanything" | "hunyuan3d_shape" | "hunyuan3d_paint" | "unirig";

export interface Studio3DCritiqueResult {
  ok: boolean;
  project_id: string;
  pass_number: number;
  max_passes: number;
  score_10: number;
  summary: string;
  defects: string[];
  needs_refinement: boolean;
  patch_code: string;
}

export interface Studio3DRuntimeDiskGate {
  allowed: boolean;
  target_dir: string;
  drive: string;
  free_gb: number;
  required_gb: number;
  reserve_gb: number;
  free_after_gb: number;
  max_safe_install_gb: number;
  reason: string;
}

export interface Studio3DRuntimeHardware {
  supported: boolean;
  backend: string;
  low_vram_mode: boolean;
  reason: string;
}

export interface Studio3DRuntimeInstallJob {
  job_id: string;
  pack_id: string;
  backend: string;
  status: "running" | "completed" | "failed" | "cancelled";
  progress_pct: number;
  stage: string;
  error: string | null;
  started_at: number;
  finished_at: number | null;
}

export interface Studio3DRuntimePack {
  id: "mapanything" | "hunyuan3d" | "unirig";
  name: string;
  repo: string;
  milestone: number;
  available_to_install: boolean;
  installed: boolean;
  python_path: string | null;
  python_version: string;
  checkpoint: string;
  license_id: string;
  license_commercial_safe: boolean;
  requires_license_consent: boolean;
  license_notice: string;
  estimated_disk_gb: number;
  min_vram_gb: number;
  recommended_vram_gb: number;
  hardware: Studio3DRuntimeHardware;
  disk_gate: Studio3DRuntimeDiskGate;
  active_install: Studio3DRuntimeInstallJob | null;
}

export interface Studio3DRuntimesSummary {
  runtimes_root: string;
  uv_available: boolean;
  uv_path: string | null;
  disk_free_gb: number;
  disk_reserve_gb: number;
  packs: Studio3DRuntimePack[];
}

export interface Studio3DSkill {
  id: string;
  name: string;
  description: string;
  recommended_mode: Studio3DMode;
  recommended_style: Studio3DStyle;
  recommended_engine?: Studio3DEngine;
  auto_rig?: boolean;
  stages: string[];
  prompt_guidance: string;
}

export interface Studio3DSolidCraftStatus {
  available: boolean;
  binary_path: string | null;
  version: string | null;
  install_dir: string;
  license: string;
  vram_gb: number;
  formats: string[];
}

export interface Studio3DCadMetrics {
  triangles?: number;
  volume_cm3?: number | null;
  area_cm2?: number | null;
  bounds_m?: [number, number, number];
}

export interface Studio3DMcpState {
  connected: boolean;
  host: string;
  port: number;
  scene_name: string | null;
  object_count: number | null;
  error: string | null;
}

export interface Studio3DCapabilities {
  live_mcp: boolean;
  headless_blender: boolean;
  solidcraft_cad?: boolean;
  mapanything?: boolean;
  hunyuan3d?: boolean;
  unirig?: boolean;
  blender_autorig?: boolean;
  cuda: boolean;
  mps: boolean;
  gpu_name: string | null;
  vram_total_mb: number;
  vram_free_mb: number;
}

export interface Studio3DStatus {
  available: boolean;
  os: string;
  arch: string;
  blender_path: string | null;
  blender_version: string | null;
  mcp_live: Studio3DMcpState;
  solidcraft?: Studio3DSolidCraftStatus;
  runtimes?: Studio3DRuntimesSummary;
  memory_connected?: boolean;
  default_transport: "live" | "headless";
  capabilities: Studio3DCapabilities;
  active_job_id: string | null;
  skills: Studio3DSkill[];
}

export interface Studio3DPlanStep {
  id: string;
  kind?: Studio3DStepKind;
  title: string;
  description: string;
  code: string;
  commands?: Record<string, unknown>[];
  checkpoint?: string | null;
  cad_glb_rel_path?: string | null;
}

export interface Studio3DPlan {
  summary: string;
  resolved_mode: "sculpt" | "box";
  resolved_engine?: "blender" | "solidcraft" | "mapanything" | "hunyuan3d";
  auto_rig?: boolean;
  memory_used?: boolean;
  uses_gpu?: boolean;
  style: Studio3DStyle;
  skill_id: string;
  source: "llm" | "procedural";
  model?: string;
  generation_seconds?: number;
  decode_tps?: number | null;
  steps: Studio3DPlanStep[];
}

export interface Studio3DJobStep {
  index: number;
  id: string;
  kind?: Studio3DStepKind;
  title: string;
  description: string;
  code: string;
  status: "pending" | "running" | "done" | "failed" | "cancelled";
  glb_path: string | null;
  render_path: string | null;
  triangles: number;
  duration_ms: number | null;
  worker_pid?: number | null;
  error: string | null;
}

export interface Studio3DLiveEvent {
  step: number;
  kind: "object" | "material" | string;
  name: string;
  ts: number;
}

export interface Studio3DPrevisArtifacts {
  ok: boolean;
  duration_s: number;
  fps: number;
  frames: number;
  resolution: [number, number];
  rgb_count: number;
  depth_count: number;
  normal_count: number;
  video_mp4: string | null;
  web_scroll_mp4: string | null;
  web_scroll_manifest: string | null;
  camera_json: string | null;
  storyboard_png: string | null;
  rgb_dir: string;
  depth_dir: string;
  normal_dir: string;
  hero_preview?: string | null;
  qa?: {
    collision_free?: boolean;
    final_collisions?: number;
    min_clearance_m?: number;
    total_travel_m?: number;
    max_speed_mps?: number;
  };
}

export interface Studio3DJob {
  job_id: string;
  project_id: string;
  prompt: string;
  style: Studio3DStyle;
  mode: "sculpt" | "box";
  skill_id: string;
  transport: "live" | "headless" | "solidcraft" | "neural";
  engine?: "blender" | "solidcraft" | "mapanything" | "hunyuan3d";
  uses_gpu?: boolean;
  status: "queued" | "running" | "completed" | "failed" | "cancelled";
  current_step: number;
  total_steps: number;
  active_label: string;
  gpu_lease: string;
  steps: Studio3DJobStep[];
  latest_glb: string | null;
  latest_render: string | null;
  blend_rel_path: string | null;
  step_rel_path?: string | null;
  stl_rel_path?: string | null;
  fbx_rel_path?: string | null;
  poses_rel_path?: string | null;
  bone_count?: number;
  animation_names?: string[];
  rig_engine?: string | null;
  critic_passes?: number;
  memory_saved?: boolean;
  cad_metrics?: Studio3DCadMetrics | null;
  previs_artifacts?: Studio3DPrevisArtifacts | null;
  worker_pids?: number[];
  live_events?: Studio3DLiveEvent[];
  render_device: string | null;
  triangles: number;
  bounds_m: [number, number, number];
  error: string | null;
  started_at: number;
  finished_at: number | null;
  duration_ms: number;
}

export interface ViewportCameraPose {
  position: [number, number, number];
  target: [number, number, number];
  fov: number;
}

export function studio3dArtifactUrl(projectId: string, relPath: string): string {
  const params = new URLSearchParams({ path: relPath });
  return `${ROOT}/projects/${encodeURIComponent(projectId)}/artifact?${params.toString()}`;
}

export function studio3dStatus(): Promise<Studio3DStatus> {
  return coreRequest<Studio3DStatus>("GET", `${ROOT}/status`);
}

export function studio3dProjects(limit = 16): Promise<{ projects: Studio3DJob[] }> {
  return coreRequest<{ projects: Studio3DJob[] }>("GET", `${ROOT}/projects?limit=${limit}`);
}

export function studio3dPlan(payload: {
  prompt: string;
  style: Studio3DStyle;
  mode: Studio3DMode;
  skill_id: string;
  engine?: Studio3DEngine;
  include_blender_lookdev?: boolean;
  auto_rig?: boolean;
  use_memory?: boolean;
  reference?: string;
  references?: string[];
  model_id?: string;
  models_dir?: string;
}): Promise<Studio3DPlan> {
  return coreRequest<Studio3DPlan>("POST", `${ROOT}/plan`, payload);
}

export function studio3dCritique(
  projectId: string,
  payload: {
    prompt: string;
    pass_number: number;
    reference?: string;
    model_id: string;
    models_dir?: string;
  },
): Promise<Studio3DCritiqueResult> {
  return coreRequest<Studio3DCritiqueResult>("POST", `${ROOT}/projects/${encodeURIComponent(projectId)}/critique`, payload);
}

export function studio3dApplyPatch(
  projectId: string,
  payload: {
    patch_code: string;
    pass_number: number;
    style: Studio3DStyle;
    samples?: number;
  },
): Promise<{
  ok: boolean;
  project_id: string;
  pass_number: number;
  glb_path: string;
  render_path: string;
  render_device: string | null;
  triangles: number;
  duration_ms: number;
}> {
  return coreRequest("POST", `${ROOT}/projects/${encodeURIComponent(projectId)}/apply_patch`, payload);
}

export function studio3dRun(payload: {
  prompt: string;
  style: Studio3DStyle;
  mode: Studio3DMode;
  skill_id: string;
  engine?: Studio3DEngine;
  transport: Studio3DTransport;
  uses_gpu?: boolean;
  references?: string[];
  steps: Studio3DPlanStep[];
  render_final?: boolean;
  render_samples?: number;
  project_id?: string;
}): Promise<Studio3DJob> {
  return coreRequest<Studio3DJob>("POST", `${ROOT}/run`, payload);
}

export function studio3dRuntimes(): Promise<Studio3DRuntimesSummary> {
  return coreRequest<Studio3DRuntimesSummary>("GET", `${ROOT}/runtimes`);
}

export function studio3dRuntimeInstall(
  packId: "mapanything" | "hunyuan3d" | "unirig",
  licenseAccepted: boolean,
): Promise<Studio3DRuntimeInstallJob> {
  return coreRequest<Studio3DRuntimeInstallJob>("POST", `${ROOT}/runtimes/${encodeURIComponent(packId)}/install`, {
    license_accepted: licenseAccepted,
  });
}

export function studio3dRuntimeJob(jobId: string): Promise<Studio3DRuntimeInstallJob> {
  return coreRequest<Studio3DRuntimeInstallJob>("GET", `${ROOT}/runtimes/jobs/${encodeURIComponent(jobId)}`);
}

export function studio3dRuntimeCancel(jobId: string): Promise<{ cancelled: boolean; found: boolean }> {
  return coreRequest("POST", `${ROOT}/runtimes/jobs/${encodeURIComponent(jobId)}/cancel`);
}

export function studio3dRuntimeUninstall(packId: string): Promise<{ ok: boolean; pack_id: string; removed: boolean }> {
  return coreRequest("DELETE", `${ROOT}/runtimes/${encodeURIComponent(packId)}`);
}

export function studio3dCadBuild(payload: {
  prompt: string;
  commands?: Record<string, unknown>[];
  style?: Studio3DStyle;
  skill_id?: string;
  project_id?: string;
}): Promise<{
  ok: boolean;
  project_id: string;
  engine: "solidcraft";
  uses_gpu: false;
  transport: string;
  glb_path: string;
  step_path: string | null;
  stl_path: string | null;
  metrics: Studio3DCadMetrics;
  duration_ms: number;
}> {
  return coreRequest("POST", `${ROOT}/cad/build`, payload);
}

export function studio3dJob(jobId: string): Promise<Studio3DJob> {
  return coreRequest<Studio3DJob>("GET", `${ROOT}/jobs/${encodeURIComponent(jobId)}`);
}

export function studio3dCancel(jobId: string): Promise<{ cancelled: boolean; found: boolean }> {
  return coreRequest<{ cancelled: boolean; found: boolean }>("POST", `${ROOT}/jobs/${encodeURIComponent(jobId)}/cancel`);
}

export function studio3dRender(
  projectId: string,
  payload: { style: Studio3DStyle; samples?: number; camera_pose?: ViewportCameraPose | null },
): Promise<{ ok: boolean; project_id: string; render_path: string; render_device: string | null; duration_ms: number }> {
  return coreRequest("POST", `${ROOT}/projects/${encodeURIComponent(projectId)}/render`, payload);
}

export function studio3dSyncLive(
  projectId: string,
): Promise<{ ok: boolean; project_id: string; glb_path: string; triangles: number; bounds_m: [number, number, number]; duration_ms: number }> {
  return coreRequest("POST", `${ROOT}/projects/${encodeURIComponent(projectId)}/sync_live`, {});
}

export function studio3dExport(projectId: string, relPath: string, destination: string): Promise<{ ok: boolean; destination: string }> {
  return coreRequest("POST", `${ROOT}/projects/${encodeURIComponent(projectId)}/export`, {
    rel_path: relPath,
    destination,
  });
}

export function studio3dOpen(
  projectId: string,
  kind: "blend" | "glb" | "step" | "stl" | "fbx" | "mp4" | "web_scroll_mp4" | "storyboard" | "camera_json" | "folder",
  relPath?: string,
): Promise<{ ok: boolean; path: string }> {
  return coreRequest("POST", `${ROOT}/projects/${encodeURIComponent(projectId)}/open`, {
    kind,
    rel_path: relPath,
  });
}

/**
 * Fetch a binary artifact (`.glb` or `.png`) directly as raw `ArrayBuffer` via Tauri `core_binary`.
 * Avoids Base64 JSON bloat (+33% RAM) and UI thread freezes on textured/sculpted meshes.
 */
export async function studio3dFetchBinary(projectId: string, relPath: string): Promise<ArrayBuffer> {
  const raw = await invoke<ArrayBuffer | number[] | Uint8Array>("core_binary", {
    path: studio3dArtifactUrl(projectId, relPath),
  });
  if (raw instanceof ArrayBuffer) return raw;
  if (raw instanceof Uint8Array) {
    const copy = new Uint8Array(raw.byteLength);
    copy.set(raw);
    return copy.buffer;
  }
  return new Uint8Array(raw).buffer;
}

function stringifyErrorField(val: unknown): string {
  if (typeof val === "string") return val.trim();
  if (Array.isArray(val)) {
    const parts = val
      .map(item => {
        if (typeof item === "string") return item.trim();
        if (item && typeof item === "object") {
          const rec = item as { msg?: unknown; loc?: unknown; detail?: unknown; message?: unknown };
          const loc = Array.isArray(rec.loc) ? rec.loc.filter(Boolean).join(".") : "";
          const msg =
            typeof rec.msg === "string"
              ? rec.msg
              : typeof rec.detail === "string"
                ? rec.detail
                : typeof rec.message === "string"
                  ? rec.message
                  : JSON.stringify(item);
          return loc ? `${loc}: ${msg}` : msg;
        }
        return String(item ?? "");
      })
      .filter(Boolean);
    return parts.join(" · ");
  }
  if (val && typeof val === "object") {
    const rec = val as { detail?: unknown; error?: unknown; message?: unknown };
    for (const candidate of [rec.detail, rec.error, rec.message]) {
      if (typeof candidate === "string" && candidate.trim()) return candidate.trim();
    }
    try {
      return JSON.stringify(val);
    } catch {
      return String(val);
    }
  }
  return val == null ? "" : String(val);
}

export function formatStudio3DError(err: unknown): string {
  const raw =
    err instanceof Error
      ? err.message
      : typeof err === "string"
        ? err
        : stringifyErrorField(err) || "Errore Studio 3D";
  const jsonStart = raw.indexOf("{");
  if (jsonStart >= 0) {
    try {
      const parsed = JSON.parse(raw.slice(jsonStart)) as { detail?: unknown; error?: unknown; message?: unknown };
      for (const candidate of [parsed.detail, parsed.error, parsed.message]) {
        const formatted = stringifyErrorField(candidate);
        if (formatted) return formatted;
      }
    } catch {
      /* keep raw message */
    }
  }
  return raw || "Errore Studio 3D";
}
