import { invoke, isTauri } from "@tauri-apps/api/core";
import { coreRequest } from "./core";

export type ComputerUseMode = "read_only" | "assisted" | "trusted_session";

export interface FocusLockWindow {
  hwnd: number;
  pid: number;
  title: string;
  process?: string;
  bbox: [number, number, number, number];
  is_foreground?: boolean;
}

export interface ComputerUsePolicy {
  enabled: boolean;
  mode: ComputerUseMode;
  allowed_domains: string[];
  blocked_domains: string[];
  allowed_apps: string[];
  focus_lock_window: FocusLockWindow | null;
  kill_switch_active: boolean;
  kill_switch_reason: string;
  isolated_browser_profile: boolean;
  max_tree_nodes: number;
  max_tree_tokens: number;
}

export interface BrowserCdpStatus {
  browser_available: boolean;
  browser_name: string | null;
  browser_path: string | null;
  session_active: boolean;
  headless: boolean;
  port: number | null;
  profile_dir: string;
  isolated_profile: boolean;
  current_url: string;
  current_title: string;
  tracked_elements: number;
}

export interface DesktopCapabilities {
  platform: string;
  backend: string;
  available: boolean;
  accessibility_permission: boolean | null;
}

export interface ComputerUseStatus {
  ok: boolean;
  vram_mb: number;
  policy: ComputerUsePolicy;
  browser: BrowserCdpStatus;
  desktop: DesktopCapabilities;
  cursor: [number, number];
  audit_count: number;
}

export interface ComputerAuditEntry {
  ts: number;
  action: string;
  risk: string;
  outcome: string;
  detail: Record<string, unknown>;
}

export interface ComputerSnapshotResult {
  ok: boolean;
  url?: string;
  title?: string;
  element_count?: number;
  compact_tree?: string;
  estimated_tokens?: number;
  artifact_path?: string;
  data_url?: string;
  error?: string;
  human_gate?: {
    human_intervention_required: boolean;
    gate_kind: string;
    message: string;
  } | null;
}

export async function getComputerUseStatus(): Promise<ComputerUseStatus | null> {
  if (!isTauri()) return null;
  try {
    return await coreRequest<ComputerUseStatus>("GET", "/v1/computer/status");
  } catch {
    return null;
  }
}

export async function updateComputerUsePolicy(
  patch: Partial<ComputerUsePolicy> & { clear_focus_lock?: boolean },
): Promise<ComputerUsePolicy> {
  return coreRequest<ComputerUsePolicy>("POST", "/v1/computer/policy", patch);
}

export async function toggleComputerKillSwitch(active: boolean, reason = ""): Promise<ComputerUsePolicy> {
  return coreRequest<ComputerUsePolicy>("POST", "/v1/computer/kill_switch", { active, reason });
}

export async function startIsolatedBrowser(headless = true, url = "about:blank"): Promise<BrowserCdpStatus> {
  return coreRequest<BrowserCdpStatus>("POST", "/v1/computer/browser/start", { headless, url });
}

export async function stopIsolatedBrowser(): Promise<{ ok: boolean; session_active: boolean }> {
  return coreRequest("POST", "/v1/computer/browser/stop", {});
}

export async function runBrowserCdpAction(req: {
  action: "navigate" | "snapshot" | "click" | "type" | "scroll" | "extract" | "screenshot" | "som";
  url?: string;
  ref?: string;
  text?: string;
  with_som?: boolean;
  highlight_ref?: string;
  approved?: boolean;
}): Promise<ComputerSnapshotResult> {
  return coreRequest<ComputerSnapshotResult>("POST", "/v1/computer/browser/action", req);
}

export async function listDesktopWindows(): Promise<{ windows: FocusLockWindow[]; cursor: [number, number] }> {
  return coreRequest("GET", "/v1/computer/desktop/windows");
}

export async function runDesktopAction(req: {
  action: "snapshot" | "focus" | "click" | "type" | "hotkey" | "screenshot" | "som" | "set_focus_lock" | "clear_focus_lock";
  hwnd?: number;
  title?: string;
  process?: string;
  ref?: string;
  text?: string;
  keys?: string;
  with_som?: boolean;
  approved?: boolean;
}): Promise<ComputerSnapshotResult & { policy?: ComputerUsePolicy }> {
  return coreRequest("POST", "/v1/computer/desktop/action", req);
}

export async function fetchComputerArtifactUrl(filename: string): Promise<string> {
  if (!isTauri()) throw new Error("Prism Desktop required");
  const bytes = await invoke<ArrayBuffer>("core_binary", {
    path: `/v1/computer/artifact?path=${encodeURIComponent(filename)}`,
  });
  return URL.createObjectURL(new Blob([bytes], { type: "image/png" }));
}

export async function getComputerAudit(limit = 30): Promise<ComputerAuditEntry[]> {
  if (!isTauri()) return [];
  const res = await coreRequest<{ entries: ComputerAuditEntry[] }>("GET", `/v1/computer/audit?limit=${limit}`);
  return res.entries ?? [];
}

// --- Pure helpers (unit-testable) ---
export function parseDomainList(raw: string): string[] {
  const seen = new Set<string>();
  for (const part of raw.split(/[\s,;]+/)) {
    const clean = part
      .trim()
      .toLowerCase()
      .replace(/^https?:\/\//, "")
      .replace(/\/.*$/, "")
      .replace(/^\*\./, "");
    if (clean && !seen.has(clean)) {
      seen.add(clean);
    }
  }
  return [...seen];
}

export function formatFocusLockLabel(win: FocusLockWindow | null | undefined): string {
  if (!win) return "Nessun blocco finestra";
  const proc = win.process ? `${win.process} · ` : "";
  const title = win.title.length > 42 ? `${win.title.slice(0, 41)}…` : win.title;
  return `${proc}${title}`;
}

export function isSingleShotOnly(approval: { risk?: string; never_bypass?: boolean } | null | undefined): boolean {
  return Boolean(approval?.never_bypass);
}

/** What one approval covers when the session cannot be trusted: this action only, or the same site for the rest of the request. */
export function approvalScope(approval: { risk?: string; never_bypass?: boolean; once_per_target?: boolean }): "" | "SINGLE-SHOT" | "RICHIESTA" {
  if (!approval.never_bypass) return "";
  return approval.once_per_target ? "RICHIESTA" : "SINGLE-SHOT";
}
