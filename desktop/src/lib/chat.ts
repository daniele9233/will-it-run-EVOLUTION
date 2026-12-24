import { Channel, invoke, isTauri } from "@tauri-apps/api/core";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { t } from "./i18n";
import { MAX_ATTACHMENTS, prepareAttachments, validAttachment, visualKind } from "./chat-attachments";
import {
  checkVramSpill,
  cancelAgentTurn,
  importWorkspaceSkills,
  getCloudStatus,
  isCloudModelId,
  openBlenderScene,
  parseCloudModelId,
  pollAgentProgress,
  recordMeasuredBenchmark,
  resumeAgentTurn,
  runAgentTurn,
  type AgentRunResponse,
  type AgentStepTrace,
  type AgentProgress,
  type CloudModelSpec,
  type PendingApproval,
  type SpillCheckResult,
} from "./core";
import {
  memoryConsolidate,
  memoryGraphMutate,
  memoryGraphState,
  memoryHotSwap,
  memoryIngestBackground,
  memoryInspect,
  memoryOverview,
  memoryRetrieve,
  type GraphActivationEvent,
  type MemoryContextBundle,
  type MemoryEngineChoice,
  type MemoryEngineId,
  type MemoryInspectState,
  type MemoryOverviewState,
} from "./memory";

export type BackendId = "llama.cpp" | "strata" | "qwen4_fast" | "mlx" | "vllm" | "exllamav2" | "ollama" | "external";
export type ContextStrategy = "truncate" | "sliding" | "summarize";
export const CONTEXT_SIZES = [8192, 16384, 32768, 65536, 131072] as const;
export const IDLE_UNLOAD_OPTIONS = [0, 5, 10, 15, 30] as const;

export interface BackendInfo {
  id: BackendId;
  label: string;
  available: boolean;
  defaultUrl: string;
  formats: string[];
}

export interface Model {
  id: string;
  name: string;
  size: number;
  vision: boolean;
  projectorSize?: number;
  needsExternal?: boolean;
  format?: string;
  recommendedBackend?: string;
  architecture?: string | null;
  layers?: number | null;
  maxContext?: number | null;
}

interface Catalog {
  directory: string;
  runtime: string | null;
  models: Model[];
  gpu: string | null;
  backends?: BackendInfo[];
}

export interface StoredMessage {
  role: "user" | "assistant";
  content: string;
  agentSteps?: AgentStepTrace[];
  previewDataUrl?: string | null;
  scenePath?: string | null;
  costUsd?: number | null;
  visualReviewPasses?: number;
}
interface Message extends StoredMessage { images?: string[] }
export type ProjectSource = { kind: "folder" | "github"; location: string };
export interface ProjectSnapshot { entries: string[]; files: string[]; partial: boolean }
export interface SavedArtifact { path: string; fullPath: string; pages: number }
export interface ScriptResult { success: boolean; stdout: string; stderr: string }
export interface ComputerAction {
  action: "open_app" | "open_url" | "search_web" | "open_path" | "run_command";
  target: string;
  args?: string[];
}
export interface ComputerActionResult {
  success: boolean;
  action: string;
  target: string;
  summary: string;
  output: string;
}
interface Project { source: ProjectSource; snapshot: ProjectSnapshot }

export interface ProjectFolder {
  id: string;
  name: string;
  source: ProjectSource | null;
  color?: string;
  createdAt: number;
}

export const PROJECT_COLORS = [
  "#90c961", // Verde
  "#e3a857", // Ambra
  "#5bc0eb", // Ciano
  "#e09bb6", // Rosa
  "#b48ead", // Viola
  "#e06c75", // Corallo
  "#61afef", // Blu
  "#63d297", // Menta
] as const;

export interface ChatSession {
  id: string;
  title: string;
  messages: StoredMessage[];
  modelId: string;
  modelName: string;
  project: ProjectSource | null;
  folder: string;
  tags: string[];
  blenderUsed: boolean;
  summary?: string;
  createdAt: number;
  updatedAt: number;
  archived: boolean;
}

export interface ChatMetrics {
  tokens: number | null;
  promptTokens?: number | null;
  decode: number | null;
  prefillMs: number | null;
  prefillProgress: number | null;
  ttftMs: number | null;
  elapsedMs: number;
  ctxSize?: number | null;
}

export interface RuntimeStatus {
  loaded: boolean;
  model: string | null;
  draftModel?: string | null;
  ctxSize: number | null;
  requestedCtx?: number | null;
  pid?: number | null;
  idleSeconds: number;
  idleUnloadMinutes: number;
  autotuneActive?: boolean;
  launchSummary?: string | null;
}

export interface TokenCandidate {
  id: number;
  text: string;
  prob: number;
}

export interface TokenEvent {
  id: number;
  text: string;
  prob: number;
  entropy: number;
  reasoning: boolean;
  candidates: TokenCandidate[];
}

export interface LiveTokenTrace {
  prompt: string;
  seq: number;
  events: TokenEvent[];
  lastAt: number;
}

export interface ContextUsage {
  system: number;
  history: number;
  attachments: number;
  total: number;
  limit: number;
  strategy: ContextStrategy;
  compacted: boolean;
}

type Update =
  | { type: "loading" | "generating" }
  | { type: "delta"; value: string }
  | { type: "metrics"; value: ChatMetrics }
  | { type: "token"; value: TokenEvent };

type Phase = "preparing" | "starting" | "loading" | "generating" | "stopping";
export interface ServerModel { id: string; vision: boolean }
export interface ExternalModel { url: string; model: string; vision: boolean; backend?: BackendId }
export const chatWorking = (phase: Phase | null) => phase === "loading" || phase === "generating";

const directoryKey = "prism.chat.modelsDirectory";
const rateKey = "prism.chat.decodeRates";
const sessionsKey = "prism.chat.sessions";
const activeSessionKey = "prism.chat.activeSession";
const projectsKey = "prism.chat.projects";
const folderColorsKey = "prism.chat.folderColors";
const ctxSizeKey = "prism.chat.contextSize";
const ctxStrategyKey = "prism.chat.contextStrategy";
const idleUnloadKey = "prism.chat.idleUnload";
const backendKey = "prism.chat.backend";
const memoryEngineKey = "prism.memory.engine";
const memoryBudgetKey = "prism.memory.budget";
const MAX_SESSIONS = 80;

export const DEFAULT_BACKENDS: BackendInfo[] = [
  { id: "llama.cpp", label: "llama.cpp (GGUF)", available: true, defaultUrl: "http://127.0.0.1:8080/v1", formats: ["gguf"] },
  { id: "strata", label: "Strata Engine (Qwen4)", available: false, defaultUrl: "http://127.0.0.1:8080/v1", formats: ["strata", "gguf"] },
  { id: "qwen4_fast", label: "qwen4_fast (CUDA)", available: false, defaultUrl: "http://127.0.0.1:8080/v1", formats: ["q4iq", "gguf"] },
  { id: "mlx", label: "MLX (Apple Silicon)", available: false, defaultUrl: "http://127.0.0.1:8080/v1", formats: ["mlx", "safetensors"] },
  { id: "vllm", label: "vLLM (OpenAI API)", available: false, defaultUrl: "http://127.0.0.1:8000/v1", formats: ["safetensors", "gptq", "awq", "gguf"] },
  { id: "exllamav2", label: "ExLlamaV2 / TabbyAPI", available: false, defaultUrl: "http://127.0.0.1:5000/v1", formats: ["exl2", "safetensors"] },
  { id: "ollama", label: "Ollama (Local API)", available: false, defaultUrl: "http://127.0.0.1:11434/v1", formats: ["gguf", "ollama"] },
  { id: "external", label: "OpenAI-compatible / Custom", available: true, defaultUrl: "http://127.0.0.1:8080/v1", formats: ["gguf", "strata", "safetensors", "mlx", "exl2"] },
];

export function estimateTokens(text: string): number {
  if (!text) return 0;
  return Math.max(1, Math.ceil(text.length / 3.8));
}

/** Context the loaded model really has, or the requested one when the next turn will (re)load it. */
export function grantedContext(status: RuntimeStatus, requested: number, modelId: string | undefined): number {
  const stem = modelId?.split(/[\\/]/).pop()?.replace(/\.[^.]+$/, "");
  const sameLoad = status.loaded && !!stem && status.model === stem && status.requestedCtx === requested;
  return sameLoad && status.ctxSize ? Math.min(requested, status.ctxSize) : requested;
}

export function formatContextLabel(tokens: number): string {
  if (tokens >= 1024) return `${Math.round(tokens / 1024)}K`;
  return String(tokens);
}

export function folderNameFromSource(source: ProjectSource | null, blenderUsed: boolean): string {
  if (source) {
    if (source.kind === "github") return source.location;
    const parts = source.location.replace(/\\/g, "/").split("/").filter(Boolean);
    return parts.at(-1) ?? source.location;
  }
  if (blenderUsed) return "Blender";
  return "Generale";
}

function loadSessions(): ChatSession[] {
  try {
    const raw = JSON.parse(localStorage.getItem(sessionsKey) ?? "[]");
    if (!Array.isArray(raw)) return [];
    return raw.filter((item): item is Record<string, unknown> =>
      !!item && typeof item === "object" && typeof (item as { id?: unknown }).id === "string"
      && typeof (item as { title?: unknown }).title === "string" && Array.isArray((item as { messages?: unknown }).messages)
    ).map(item => {
      const messages = (item.messages as unknown[])
        .filter((msg): msg is StoredMessage =>
          !!msg && typeof msg === "object"
          && ((msg as StoredMessage).role === "user" || (msg as StoredMessage).role === "assistant")
          && typeof (msg as StoredMessage).content === "string")
        .map(({ role, content }) => ({ role, content }));
      const rawProject = item.project as ProjectSource | null | undefined;
      const project = rawProject && (rawProject.kind === "folder" || rawProject.kind === "github") && typeof rawProject.location === "string"
        ? { kind: rawProject.kind, location: rawProject.location } : null;
      const blenderUsed = !!item.blenderUsed;
      const folder = typeof item.folder === "string" && item.folder.trim()
        ? item.folder.trim() : folderNameFromSource(project, blenderUsed);
      const tags = Array.isArray(item.tags)
        ? [...new Set(item.tags.filter((tag): tag is string => typeof tag === "string" && !!tag.trim()).map(tag => tag.trim().toLowerCase()))]
        : [];
      return {
        id: item.id as string,
        title: item.title as string,
        messages,
        modelId: typeof item.modelId === "string" ? item.modelId : "",
        modelName: typeof item.modelName === "string" ? item.modelName : "",
        project,
        folder,
        tags,
        blenderUsed,
        summary: typeof item.summary === "string" ? item.summary : undefined,
        createdAt: typeof item.createdAt === "number" ? item.createdAt : Date.now(),
        updatedAt: typeof item.updatedAt === "number" ? item.updatedAt : Date.now(),
        archived: !!item.archived,
      };
    }).filter(item => item.messages.length > 0).sort((a, b) => b.updatedAt - a.updatedAt).slice(0, MAX_SESSIONS);
  } catch { return []; }
}

function saveSessions(sessions: ChatSession[]) {
  let list = sessions.slice(0, MAX_SESSIONS);
  while (list.length >= 0) {
    try {
      localStorage.setItem(sessionsKey, JSON.stringify(list));
      return;
    } catch {
      if (!list.length) return;
      list = list.slice(0, Math.max(0, list.length - 5));
    }
  }
}

function loadProjects(): ProjectFolder[] {
  try {
    const raw = JSON.parse(localStorage.getItem(projectsKey) ?? "[]");
    if (!Array.isArray(raw)) return [];
    return raw.filter((item): item is ProjectFolder =>
      !!item && typeof item.id === "string" && typeof item.name === "string" && !!item.name.trim()
    );
  } catch { return []; }
}

function saveProjects(projects: ProjectFolder[]) {
  try { localStorage.setItem(projectsKey, JSON.stringify(projects.slice(0, 60))); } catch { /* ignore */ }
}

function loadFolderColors(): Record<string, string> {
  try {
    const raw = JSON.parse(localStorage.getItem(folderColorsKey) ?? "{}");
    if (raw && typeof raw === "object") return raw as Record<string, string>;
  } catch { /* ignore */ }
  return {};
}

function saveFolderColors(colors: Record<string, string>) {
  try { localStorage.setItem(folderColorsKey, JSON.stringify(colors)); } catch { /* ignore */ }
}

export function defaultFolderColor(name: string): string {
  if (name === "Generale") return PROJECT_COLORS[1];
  if (name === "Blender") return PROJECT_COLORS[5];
  let hash = 0;
  for (let i = 0; i < name.length; i++) {
    hash = ((hash << 5) - hash + name.charCodeAt(i)) | 0;
  }
  return PROJECT_COLORS[Math.abs(hash) % PROJECT_COLORS.length]!;
}

function loadNumber(key: string, fallback: number): number {
  try {
    const item = localStorage.getItem(key);
    if (item === null || item.trim() === "") return fallback;
    const raw = Number(item);
    return Number.isFinite(raw) && raw >= 0 ? raw : fallback;
  } catch { return fallback; }
}

function loadStrategy(): ContextStrategy {
  try {
    const value = localStorage.getItem(ctxStrategyKey);
    if (value === "truncate" || value === "sliding" || value === "summarize") return value;
  } catch { /* ignore */ }
  return "sliding";
}

function loadBackend(): BackendId {
  try {
    const value = localStorage.getItem(backendKey);
    if (value === "llama.cpp" || value === "strata" || value === "qwen4_fast" || value === "mlx" || value === "vllm" || value === "exllamav2" || value === "ollama" || value === "external") {
      return value;
    }
  } catch { /* ignore */ }
  return "llama.cpp";
}

function loadMemoryEngine(): MemoryEngineChoice {
  try {
    const value = localStorage.getItem(memoryEngineKey);
    if (value === "system_a" || value === "system_b" || value === "system_c" || value === "hybrid_bc" || value === "off") {
      return value;
    }
  } catch { /* ignore */ }
  return "hybrid_bc";
}

function sessionTitle(messages: StoredMessage[]): string {
  const first = messages.find(msg => msg.role === "user")?.content ?? messages[0]?.content ?? "";
  const clean = first.replace(/\s+/g, " ").trim();
  return clean.length > 64 ? `${clean.slice(0, 61)}…` : clean || "Chat";
}

function initialSessionState(): { sessions: ChatSession[]; sessionId: string; messages: Message[]; modelId: string; activeFolder: string } {
  const sessions = loadSessions();
  try {
    const activeId = localStorage.getItem(activeSessionKey);
    const found = activeId ? sessions.find(item => item.id === activeId) : undefined;
    if (found) {
      return {
        sessions,
        sessionId: found.id,
        messages: found.messages.map(msg => ({ ...msg })),
        modelId: found.modelId,
        activeFolder: found.folder,
      };
    }
  } catch { /* ignore */ }
  return { sessions, sessionId: crypto.randomUUID(), messages: [], modelId: "", activeFolder: "" };
}

function savedRates(): Record<string, number> {
  try { return JSON.parse(localStorage.getItem(rateKey) ?? "{}") ?? {}; } catch { return {}; }
}

function modelRate(measured?: number) {
  if (typeof measured === "number" && Number.isFinite(measured) && measured > 0) {
    return { value: measured.toFixed(1), label: t("Last measured"), approximate: false };
  }
  return null;
}

function describeProject({ source, snapshot }: Project) {
  const label = source.kind === "folder" ? "Selected local folder" : "Selected GitHub repository";
  const lines = [`${label}: ${JSON.stringify(source.location)}`,
    "Inventory (paths are relative to the project root; / marks a directory):"];
  let length = lines.join("\n").length;
  let included = 0;
  for (const entry of snapshot.entries) {
    const line = `- ${JSON.stringify(entry)}`;
    if (length + line.length > 4200) break;
    lines.push(line);
    length += line.length + 1;
    included++;
  }
  if (included === 0 && !snapshot.partial && !snapshot.entries.length) lines.push("(Empty)");
  if (snapshot.partial || included < snapshot.entries.length) lines.push("(Partial inventory; more entries may exist.)");
  return lines.join("\n");
}

function fallbackSummarize(dropped: Message[]): string {
  return dropped.slice(-12).map(msg => {
    const prefix = msg.role === "user" ? "User" : "Assistant";
    const clean = msg.content.replace(/\s+/g, " ").trim();
    return `- ${prefix}: ${clean.length > 180 ? `${clean.slice(0, 177)}…` : clean}`;
  }).join("\n");
}

function slugFilename(text: string, ext: string): string {
  const heading = text.match(/^[ \t]*#[ \t]+(.+)$/m)?.[1] ?? "";
  const base = heading.replace(/[*_`~]/g, "").trim().toLowerCase()
    .normalize("NFD").replace(/[\u0300-\u036f]/g, "")
    .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 48);
  return `${base || "documento"}.${ext}`;
}

function extractTitle(text: string, fallback: string): string {
  const heading = text.match(/^[ \t]*#[ \t]+(.+)$/m)?.[1];
  return heading ? heading.replace(/[*_`~]/g, "").trim() : fallback;
}

interface SaveDirective { kind: "pdf" | "file"; path: string; body: string }

function parseSaveDirectives(prompt: string, answer: string): { directives: SaveDirective[]; cleanAnswer: string } {
  const directives: SaveDirective[] = [];
  let cleanAnswer = answer;

  // 1. Multi-file directives followed by a fenced code block: <!-- SAVE_FILE: path --> \n ```lang\n...\n```
  const fencedFileRe = /<!--\s*SAVE_FILE:\s*([^\r\n>]+?)\s*-->[ \t]*\r?\n[ \t]*```[^\r\n]*\r?\n([\s\S]*?)^[ \t]*```[ \t]*$/gim;
  for (const match of answer.matchAll(fencedFileRe)) {
    const rawPath = match[1]?.trim().replace(/^["'`]|["'`]$/g, "") ?? "";
    const code = match[2] ?? "";
    if (rawPath && code.trim()) {
      directives.push({ kind: "file", path: rawPath, body: code });
      cleanAnswer = cleanAnswer.replace(match[0].match(/<!--\s*SAVE_FILE:[^\r\n>]+?-->/i)?.[0] ?? "", "");
    }
  }

  // 2. Explicit PDF directive: <!-- SAVE_PDF: filename.pdf -->
  const pdfMatch = answer.match(/<!--\s*SAVE_PDF:\s*([^\r\n>]+?)\s*-->/i);
  if (pdfMatch?.[1]) {
    cleanAnswer = cleanAnswer.replace(pdfMatch[0], "").trim();
    const cleanPath = pdfMatch[1].trim().replace(/^["'`]|["'`]$/g, "");
    if (cleanAnswer) {
      directives.push({
        kind: "pdf",
        path: cleanPath.toLowerCase().endsWith(".pdf") ? cleanPath : `${cleanPath}.pdf`,
        body: cleanAnswer,
      });
    }
  } else if (!directives.length) {
    // 3. Single full-body SAVE_FILE directive without fenced code block
    const fileMatch = answer.match(/<!--\s*SAVE_FILE:\s*([^\r\n>]+?)\s*-->/i);
    if (fileMatch?.[1]) {
      cleanAnswer = cleanAnswer.replace(fileMatch[0], "").trim();
      const cleanPath = fileMatch[1].trim().replace(/^["'`]|["'`]$/g, "");
      if (cleanAnswer) directives.push({ kind: "file", path: cleanPath, body: cleanAnswer });
    }
  }

  // 4. Fallback: if user explicitly asked for a PDF and model wrote the document without directive comment
  const hasPdf = directives.some(d => d.kind === "pdf");
  const wantsPdf = /\bpdf\b/i.test(prompt) && /(scrivi|crea|genera|trasforma|salva|esporta|converti|fai|produci|write|create|export|save|make|convert)/i.test(prompt);
  if (!hasPdf && wantsPdf && cleanAnswer.trim().length > 120) {
    directives.push({ kind: "pdf", path: slugFilename(cleanAnswer, "pdf"), body: cleanAnswer.trim() });
  }

  return { directives, cleanAnswer: cleanAnswer.trim() || answer };
}

function parseComputerActions(answer: string): { actions: ComputerAction[]; cleanAnswer: string } {
  const actions: ComputerAction[] = [];
  const tryPush = (rawJson: string): boolean => {
    try {
      const parsed = JSON.parse(rawJson) as { action?: string; target?: string; command?: string; url?: string; path?: string; args?: unknown };
      const kind = (parsed.action ?? "").trim().toLowerCase();
      const target = String(parsed.target ?? parsed.command ?? parsed.url ?? parsed.path ?? "").trim();
      const args = Array.isArray(parsed.args) ? parsed.args.map(String) : undefined;
      if (target && (kind === "open_app" || kind === "open_url" || kind === "search_web" || kind === "open_path" || kind === "run_command")) {
        actions.push({ action: kind, target, args });
        return true;
      }
    } catch { /* ignore malformed directive */ }
    return false;
  };
  let cleanAnswer = answer.replace(/<!--\s*PC_ACTION\s*:\s*(\{[\s\S]*?\})\s*-->/gi, (_m, rawJson: string) => {
    tryPush(rawJson);
    return "";
  });
  if (!actions.length) {
    cleanAnswer = cleanAnswer.replace(/(?:```(?:json)?\s*)?(\{\s*"action"\s*:\s*"(?:open_app|open_url|search_web|open_path|run_command)"[\s\S]*?\})(?:\s*```)?/gi, (match, rawJson: string) => {
      return tryPush(rawJson) ? "" : match;
    });
  }
  cleanAnswer = cleanAnswer.replace(/\n{3,}/g, "\n\n").trim();
  return { actions, cleanAnswer: cleanAnswer || answer };
}

function inferSafeComputerAction(prompt: string): ComputerAction | null {
  const text = prompt.trim();
  const lower = text.toLowerCase();
  const hasOpenVerb = /\b(apri|aprire|avvia|avviare|lancia|lanciare|esegui|open|launch|start|vai su|naviga su)\b/i.test(lower);
  const searchMatch = text.match(/(?:cerca\s+su\s+google|google\s+search|search\s+(?:on\s+)?google)\s+(.+)/i);
  if (searchMatch && searchMatch[1]?.trim()) {
    return { action: "search_web", target: searchMatch[1].trim().replace(/[.?!]+$/, "") };
  }
  if (!hasOpenVerb) return null;

  const urlMatch = text.match(/https?:\/\/[^\s"'<>]+/i);
  if (urlMatch) {
    return { action: "open_url", target: urlMatch[0].replace(/[.,;!?]+$/, "") };
  }
  const domainMatch = text.match(/\b(?:apri|aprire|vai su|naviga su|open)\s+(?:il\s+sito\s+)?((?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:\/[^\s]*)?)/i);
  if (domainMatch && domainMatch[1]) {
    return { action: "open_url", target: `https://${domainMatch[1].replace(/[.,;!?]+$/, "")}` };
  }

  const knownApps: Array<[RegExp, string]> = [
    [/\b(?:google\s+chrome|chrome)\b/i, "chrome"],
    [/\b(?:microsoft\s+edge|msedge|edge)\b/i, "edge"],
    [/\b(?:mozilla\s+firefox|firefox)\b/i, "firefox"],
    [/\b(?:blocco\s+note|notepad)\b/i, "notepad"],
    [/\b(?:calcolatrice|calculator|calc)\b/i, "calc"],
    [/\b(?:esplora\s+file|esplora\s+risorse|file\s+explorer)\b/i, "explorer"],
    [/\b(?:visual\s+studio\s+code|vs\s*code|vscode)\b/i, "vscode"],
    [/\b(?:windows\s+terminal|terminale|powershell)\b/i, "terminal"],
    [/\b(?:prompt\s+dei\s+comandi|command\s+prompt)\b/i, "cmd"],
    [/\b(?:gestione\s+attivit[aà]|task\s+manager)\b/i, "task manager"],
    [/\b(?:impostazioni(?:\s+di\s+windows)?|windows\s+settings)\b/i, "settings"],
    [/\b(?:mspaint|paint)\b/i, "paint"],
    [/\bblender\b/i, "blender"],
    [/\bspotify\b/i, "spotify"],
    [/\bdiscord\b/i, "discord"],
    [/\bsteam\b/i, "steam"],
    [/\bvlc\b/i, "vlc"],
    [/\b(?:microsoft\s+)?word\b/i, "word"],
    [/\b(?:microsoft\s+)?excel\b/i, "excel"],
    [/\b(?:microsoft\s+)?powerpoint\b/i, "powerpoint"],
  ];
  for (const [pattern, target] of knownApps) {
    if (pattern.test(lower)) {
      return { action: "open_app", target };
    }
  }
  const folderMatch = lower.match(/\b(?:apri|aprire|open)\s+(?:la\s+cartella\s+)?(desktop|scrivania|documenti|documents|downloads?|immagini|pictures)\b/i);
  if (folderMatch && folderMatch[1]) {
    return { action: "open_path", target: folderMatch[1] };
  }
  return null;
}

function looksLikeRefusal(text: string): boolean {
  return /\b(non posso|non sono in grado|non ho accesso|impossibile aprire|cannot open|can't open|cannot access|don't have access|as an ai|come modello linguistico)\b/i.test(text);
}

/** Prism can switch reasoning per request only on its own llama.cpp runtime. */
export function supportsAgentReasoning(backend: BackendId, isCloud: boolean, isExternal: boolean): boolean {
  return backend === "llama.cpp" && !isCloud && !isExternal;
}

export function managedAgentSpec(options: {
  modelId: string; modelsDir: string | undefined; ctxSize: number; backend: BackendId; reasoning: boolean;
}): Record<string, unknown> {
  return {
    mode: "managed", model_id: options.modelId, models_dir: options.modelsDir,
    ctx_size: options.ctxSize, native_timings: options.backend === "llama.cpp",
    enable_thinking: options.reasoning && supportsAgentReasoning(options.backend, false, false),
  };
}

/** Detect whether the user message asks to write/create/export a PDF document. */
export function wantsPdfDocument(message: string): boolean {
  const text = message.trim();
  if (!text) return false;
  return /\bpdf\b|\.pdf\b/i.test(text)
    && /\b(?:scrivi|scrivere|crea|creare|genera|generare|realizza|realizzare|produci|produrre|prepara|preparare|redigi|redigere|stendi|stendere|compila|compilare|esporta|esportare|salva|salvare|converti|convertire|trasforma|trasformare|fai|fare|documento|guida|manuale|report|relazione|whitepaper|playbook|runbook|write|create|generate|export|save|make|build|produce|prepare|convert|document|guide|manual)\b/i.test(text);
}

/** Detect whether the message is about pictures that may be in the project folder: large models load their vision part only when needed. */
export function wantsProjectImages(message: string): boolean {
  return /\.(?:png|jpe?g|gif|webp|bmp)\b/i.test(message)
    || /\b(?:immagin[ei]|foto|fotografi[ae]|schermat[ae]|scansion[ei]|images?|pictures?|photos?|screenshots?|scans?|mockups?)\b/i.test(message);
}

/** Detect whether the user message asks for Blender / 3D scene modeling (always active, no toggle needed). */
export function wantsBlenderTools(message: string, hasPreviousScene = false): boolean {
  const text = message.trim();
  if (!text) return false;
  if (/\bbob 3d\b|\b(?:usa|use|con|with)\s+bob\b|\.pipe\b|\bsculta\b/i.test(text)) return true;
  if (/\bblender\b|\.blend\b|\bbpy\b/i.test(text)) return true;
  if (/\b(?:3d|tridimensional[ei]|scena\s+3d|modello\s+3d|oggetto\s+3d|scultura\s+3d|mesh\s+3d)\b/i.test(text)
    && /\b(?:crea(?:re)?|genera(?:re)?|modella(?:re)?|costruisci|realizza(?:re)?|disegna(?:re)?|render(?:izza)?|fai|anima(?:re)?|build|create|model|sculpt|render|animate)\b/i.test(text)) {
    return true;
  }
  if (hasPreviousScene && /\b(?:scena|luce|luci|materiale|materiali|camera|telecamera|colore|ruota|sposta|ingrandisci|aggiungi|modifica|scene|light|material|render)\b/i.test(text)) {
    return true;
  }
  return false;
}

/** Requests whose answer is on the web. The same rules are in prism_core/computer_use.py (prompt_requests_browser). */
const browserRequests = [
  /\b(?:vai|apri|usa|usando|avvia|lancia|naviga|open|use|using|launch|go\s+to)\b[^.\n]{0,25}\b(?:browser|chrome|firefox)\b/i,
  /\b(?:cerca\w*|ricerca|trova\w*|guarda|controlla|verifica|search|look\s+up|find|check)\b[^.\n]{0,60}\b(?:online|su\s+internet|in\s+internet|sul\s+web|nel\s+web|in\s+rete|su\s+google|the\s+(?:web|internet)|on\s+google)\b/i,
  /\b(?:vai|apri|visita|naviga|consulta|guarda|leggi|go\s+to|open|visit|browse|read)\b[^\n]{0,30}?(?:https?:\/\/|\bwww\.)/i,
  /\b(?:vai\s+su|visita|go\s+to|visit)\s+[\w-]+(?:\.[\w-]+)*\.(?:com|it|org|net|eu)\b/i,
  /\b(?:cerca\w*|trova\w*|find|search)\b[^.\n]{0,40}\b(?:vol[oi]|hotel|tren[oi]|bigliett[oi]|flights?|trains?|tickets?)\b[^.\n]{0,60}\b(?:economic\w*|prezz\w*|offert\w*|low.?cost|cheap\w*|prices?)\b/i,
];

/** Detect whether the user message asks for Computer Use 2.0 (Browser CDP / Desktop UIA / OS automation — always active). */
export function wantsComputerUseTools(message: string): boolean {
  const text = message.trim();
  if (!text) return false;
  if (browserRequests.some(pattern => pattern.test(text))) return true;
  // Direct UI / browser / desktop automation intents (IT + EN)
  if (/\b(?:computer\s*use|usa\s+il\s+(?:computer|pc)|controlla\s+il\s+(?:computer|pc)|automatizza(?:re)?|browser\s+cdp|uia|set[\s-]of[\s-]mark)\b/i.test(text)) {
    return true;
  }
  if (/\b(?:screenshot|schermata|cattura\s+(?:lo\s+)?schermo|guarda\s+(?:lo\s+)?schermo|cosa\s+c['’]?[eè]\s+(?:aperto|sullo\s+schermo)|finestre\s+aperte|elenca\s+le\s+finestre|list\s+windows|desktop\s+snapshot)\b/i.test(text)) {
    return true;
  }
  if (/\b(?:clicca|click|premi\s+(?:su|il)|digita|compila\s+(?:il\s+)?form|scorri\s+la\s+pagina|leggi\s+la\s+pagina|estrai\s+(?:dalla|testo\s+dalla)\s+pagina|naviga\s+su|vai\s+sul\s+sito|interagisci\s+con)\b/i.test(text)) {
    return true;
  }
  return false;
}

export const nativeChat = isTauri();

function savedDirectory() {
  try { return localStorage.getItem(directoryKey) || undefined; }
  catch { return undefined; }
}

export function chatError(error: string) {
  switch (error) {
    case "invalid_directory": return t("Choose an existing folder with an absolute path.");
    case "invalid_model": return t("This model is no longer available. Scan the model folder again.");
    case "runtime_missing": return t("llama-server was not found. Configure a local runtime to chat.");
    case "runtime_timeout": return t("The model took too long to load.");
    case "model_needs_external": return t("This model needs its own runtime. Connect its local OpenAI-compatible server.");
    case "invalid_runtime_endpoint": return t("Enter a local HTTP server address such as http://127.0.0.1:8080/v1.");
    case "external_runtime_unreachable": return t("The model server did not return a model list.");
    case "invalid_messages": return t("The conversation is too long. Start a new chat or shorten the message.");
    case "chat_busy": return t("A response is already in progress.");
    case "stream_closed": return t("The local model disconnected before completing the response.");
    case "empty_response": return t("The model returned no text. Try a shorter prompt or another model.");
    case "vision_required": return t("This model has no available vision projector. Select a vision model or remove the images and video.");
    case "invalid_attachments": return t("Too many visual attachments for this conversation.");
    case "attachment_decode": return t("This image or video could not be decoded.");
    case "invalid_repository": return t("The selected GitHub repository could not be read.");
    case "github_cli_missing": return t("Install GitHub CLI to connect your account.");
    case "github_login_required": return t("Sign in to GitHub to list your repositories.");
    case "github_login_failed": return t("GitHub sign-in did not finish. Try again.");
    case "github_login_busy": return t("GitHub sign-in is already in progress.");
    case "github_browser_failed": return t("The browser could not be opened. Open github.com/login/device with the displayed code.");
    case "github_request_failed": return t("GitHub could not complete the request. Check the connection and repository access.");
    case "invalid_project_file": return t("The selected project file is unavailable or is not a supported text file.");
    case "invalid_mcp_endpoint": return t("Use a local Streamable HTTP address, such as http://127.0.0.1:8000/mcp.");
    case "blender_not_connected": return t("Blender is unreachable. Start the BlenderMCP add-on on port 9876 or enter a local MCP endpoint.");
    case "blender_scene_tool_missing": return t("This MCP server does not expose a Blender scene tool.");
    case "blender_code_tool_missing": return t("This MCP server does not expose the Blender Python tool.");
    case "blender_response_too_large": return t("The Blender response exceeded the size limit.");
    case "blender_invalid_code": return t("The Blender script is empty or too large.");
    case "no_models_in_folder": return t("No GGUF models found in the chosen folder. Keeping the current model library.");
    default: return error;
  }
}

export function useChat(open: boolean) {
  const initial = useRef<ReturnType<typeof initialSessionState> | null>(null);
  if (!initial.current) initial.current = initialSessionState();
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [selected, setSelected] = useState(() => initial.current!.modelId);
  const [scanning, setScanning] = useState(false);
  const [scanError, setScanError] = useState("");
  const [sessions, setSessions] = useState<ChatSession[]>(() => initial.current!.sessions);
  const [projects, setProjects] = useState<ProjectFolder[]>(loadProjects);
  const [folderColors, setFolderColors] = useState<Record<string, string>>(loadFolderColors);
  const [sessionId, setSessionId] = useState<string>(() => initial.current!.sessionId);
  const [activeFolder, setActiveFolder] = useState<string>(() => initial.current!.activeFolder);
  const [messages, setMessages] = useState<Message[]>(() => initial.current!.messages);
  const [pending, setPending] = useState<{ prompt: string; answer: string } | null>(null);
  const [phase, setPhase] = useState<Phase | null>(null);
  const [error, setError] = useState("");
  const [stopped, setStopped] = useState(false);
  const [metrics, setMetrics] = useState<ChatMetrics | null>(null);
  const [rates, setRates] = useState(savedRates);
  const [files, setFiles] = useState<File[]>([]);
  const [fileIssue, setFileIssue] = useState("");
  const [context, setContext] = useState<{ label: string; text: string }[]>([]);
  const [project, setProject] = useState<Project | null>(null);
  const [blender, setBlender] = useState<string | null>(null);
  const [externalModels, setExternalModels] = useState<Record<string, ExternalModel | undefined>>({});
  const [contextSize, setContextSizeState] = useState<number>(() => {
    const saved = loadNumber(ctxSizeKey, 131072);
    return saved >= 8192 && saved <= 262144 ? saved : 131072;
  });
  const [contextStrategy, setContextStrategyState] = useState<ContextStrategy>(loadStrategy);
  const [idleUnloadMinutes, setIdleUnloadState] = useState<number>(() => loadNumber(idleUnloadKey, 10));
  const [backend, setBackendState] = useState<BackendId>(loadBackend);
  const [runtimeStatus, setRuntimeStatus] = useState<RuntimeStatus>({
    loaded: false, model: null, ctxSize: null, idleSeconds: 0, idleUnloadMinutes: loadNumber(idleUnloadKey, 10),
  });
  const [liveTrace, setLiveTrace] = useState<LiveTokenTrace>({ prompt: "", seq: 0, events: [], lastAt: 0 });
  const [lastCompacted, setLastCompacted] = useState(false);
  const [savedArtifacts, setSavedArtifacts] = useState<SavedArtifact[]>([]);
  const [computerResults, setComputerResults] = useState<ComputerActionResult[]>([]);
  const [pendingPcCommand, setPendingPcCommand] = useState<string>("");
  // Computer Use 2.0 and Blender MCP are always active by design (no manual toggle required).
  const computerUseEnabled = true;
  function setComputerUseEnabled(_next: boolean) {
    // Kept as a no-op for compatibility; Computer Use stays always active.
  }
  const [egmEnabled, setEgmEnabledState] = useState<boolean>(() => {
    try { return localStorage.getItem("prism.egm.enabled") === "1"; } catch { return false; }
  });
  const [egmPasses, setEgmPassesState] = useState<1 | 2>(() => {
    try { return localStorage.getItem("prism.egm.passes") === "2" ? 2 : 1; } catch { return 1; }
  });
  function setEgmEnabled(next: boolean) {
    setEgmEnabledState(next);
    try { localStorage.setItem("prism.egm.enabled", next ? "1" : "0"); } catch { /* ignore */ }
  }
  function setEgmPasses(next: 1 | 2) {
    setEgmPassesState(next);
    try { localStorage.setItem("prism.egm.passes", String(next)); } catch { /* ignore */ }
  }
  const [agentReasoning, setAgentReasoningState] = useState<boolean>(() => {
    try { return localStorage.getItem("prism.agent.reasoning") === "1"; } catch { return false; }
  });
  function setAgentReasoning(next: boolean) {
    setAgentReasoningState(next);
    try { localStorage.setItem("prism.agent.reasoning", next ? "1" : "0"); } catch { /* ignore */ }
  }
  const [memoryEngine, setMemoryEngineState] = useState<MemoryEngineChoice>(loadMemoryEngine);
  const [memoryTokenBudget, setMemoryTokenBudgetState] = useState<number>(() => {
    const saved = loadNumber(memoryBudgetKey, 1600);
    return saved >= 400 && saved <= 8192 ? saved : 1600;
  });
  const [lastMemoryBundle, setLastMemoryBundle] = useState<MemoryContextBundle | null>(null);
  const [liveGraphEvent, setLiveGraphEvent] = useState<GraphActivationEvent | null>(null);
  const [memoryInspectState, setMemoryInspectState] = useState<MemoryInspectState | null>(null);
  const [memoryOverviewState, setMemoryOverviewState] = useState<MemoryOverviewState | null>(null);
  const [memoryBusy, setMemoryBusy] = useState(false);
  const backfilledSessionsRef = useRef<Set<string>>(new Set());

  // --- Cloud models and workspace agent ---
  const [cloudModels, setCloudModels] = useState<CloudModelSpec[]>([]);
  const [agentSteps, setAgentSteps] = useState<AgentProgress["steps"]>([]);
  const agentRun = useRef<string | null>(null);
  const stopRequested = useRef(false);
  const [pendingApproval, setPendingApproval] = useState<{
    runId: string;
    approval: PendingApproval;
    steps: AgentStepTrace[];
  } | null>(null);
  const pendingAgentCtx = useRef<{
    conversation: Message[];
    message: string;
    modelName: string;
    modelId: string;
    startedAt: number;
    isCloud: boolean;
    source: ProjectSource | null;
  } | null>(null);
  const [spillAlert, setSpillAlert] = useState<SpillCheckResult | null>(null);

  const started = useRef(false);
  const active = useRef<string | null>(null);
  const selectedCloudModel = useMemo(
    () => (isCloudModelId(selected) ? cloudModels.find(entry => entry.key === selected) ?? null : null),
    [selected, cloudModels],
  );
  const localModel = catalog?.models.find(entry => entry.id === selected);
  const model: Model | undefined = useMemo(() => {
    if (selectedCloudModel) {
      return {
        id: selectedCloudModel.key,
        name: selectedCloudModel.label,
        size: 0,
        vision: selectedCloudModel.vision,
        format: "CLOUD DPAPI",
        architecture: selectedCloudModel.provider.toUpperCase(),
        maxContext: selectedCloudModel.context_length,
      };
    }
    return localModel;
  }, [selectedCloudModel, localModel]);
  const backends = catalog?.backends?.length ? catalog.backends : DEFAULT_BACKENDS;
  const sourceKey = (entry: Model) => JSON.stringify([catalog?.directory, entry.id, entry.size]);
  const external = !selectedCloudModel && model ? externalModels[sourceKey(model)] : undefined;
  const managedEngine = model?.recommendedBackend === "strata" || model?.recommendedBackend === "qwen4_fast";
  const runtimeReady = !!selectedCloudModel || !!external || (!model?.needsExternal && (!!catalog?.runtime || managedEngine));
  const visionFor = (entry: Model) => isCloudModelId(entry.id)
    ? entry.vision
    : (externalModels[sourceKey(entry)]?.vision ?? entry.vision);
  const keyFor = (entry: Model) => JSON.stringify([sourceKey(entry), catalog?.gpu, catalog?.runtime,
    entry.projectorSize, externalModels[sourceKey(entry)]]);
  const speedFor = (entry: Model) => {
    if (isCloudModelId(entry.id)) return null;
    if (entry.id === selected && chatWorking(phase) && metrics?.decode && (metrics.tokens ?? 0) >= 16) {
      return { value: metrics.decode.toFixed(1), label: t("Live decode"), approximate: false };
    }
    return modelRate(rates[keyFor(entry)]);
  };
  const modelKey = model ? keyFor(model) : "";
  const visualBlocked = !!model && !visionFor(model) && files.some(visualKind);

  const maxModelCtx = model?.maxContext && model.maxContext >= 4096 ? model.maxContext : contextSize;
  const grantedCtx = external || selectedCloudModel ? contextSize : grantedContext(runtimeStatus, contextSize, model?.id);
  const effectiveLimit = external ? Math.min(contextSize, 32768) : Math.min(grantedCtx, maxModelCtx);

  const contextUsage: ContextUsage = useMemo(() => {
    let system = project?.source.kind === "folder" ? 310 : 150;
    if (blender !== null) system += 260;
    if (project) system += estimateTokens(describeProject(project));
    const history = messages.reduce((sum, msg) => sum + estimateTokens(msg.content) + 8, 0)
      + (pending ? estimateTokens(pending.prompt) + estimateTokens(pending.answer) + 12 : 0);
    const attachments = context.reduce((sum, item) => sum + estimateTokens(item.text) + 12, 0)
      + files.reduce((sum, file) => sum + (visualKind(file) ? 256 : Math.min(2000, Math.ceil(file.size / 4))), 0);
    const estTotal = system + history + attachments;
    const total = metrics?.promptTokens && metrics.promptTokens > estTotal ? metrics.promptTokens : estTotal;
    if (total > estTotal) system += total - estTotal;
    return { system, history, attachments, total, limit: effectiveLimit, strategy: contextStrategy, compacted: lastCompacted };
  }, [blender, project, messages, pending, context, files, metrics?.promptTokens, effectiveLimit, contextStrategy, lastCompacted]);

  const refreshRuntimeStatus = useCallback(async () => {
    if (!nativeChat) return;
    try {
      const status = await invoke<RuntimeStatus>("chat_runtime_status");
      setRuntimeStatus(status);
    } catch { /* ignore */ }
  }, []);

  const refreshCloudModels = useCallback(async () => {
    if (!nativeChat) return;
    const status = await getCloudStatus();
    if (status) {
      setCloudModels(status.models ?? []);
    }
  }, []);

  async function openHeadlessBlender() {
    if (!nativeChat) return;
    const ws = project?.source.kind === "folder" ? project.source.location : "";
    const res = await openBlenderScene(sessionId, ws);
    if (!res.ok && res.error) setError(res.error);
  }

  async function applyRecommendedCtx(nextCtx: number) {
    const clamped = Math.max(4096, Math.min(262144, nextCtx));
    setContextSize(clamped);
    setSpillAlert(null);
    if (nativeChat && runtimeStatus.loaded && !active.current) {
      await unloadModel();
    }
  }

  function setContextSize(next: number) {
    setContextSizeState(next);
    try { localStorage.setItem(ctxSizeKey, String(next)); } catch { /* ignore */ }
  }

  function setContextStrategy(next: ContextStrategy) {
    setContextStrategyState(next);
    try { localStorage.setItem(ctxStrategyKey, next); } catch { /* ignore */ }
  }

  function setBackend(next: BackendId) {
    setBackendState(next);
    try { localStorage.setItem(backendKey, next); } catch { /* ignore */ }
  }

  const memoryProjectKey = useMemo(() => {
    if (project?.source.location) return `${project.source.kind}:${project.source.location}`;
    const folder = activeFolder.trim();
    if (folder && folder !== "Generale") return `folder:${folder}`;
    if (blender !== null) return "folder:Blender";
    return "default";
  }, [project, activeFolder, blender]);

  const refreshMemoryState = useCallback(async (sid?: string, pkey?: string) => {
    if (!nativeChat) return;
    const targetId = sid ?? sessionId;
    const targetProject = pkey ?? memoryProjectKey;
    const [inspected, graph, overview] = await Promise.all([
      memoryInspect(targetId, targetProject),
      memoryGraphState(targetId, targetProject),
      memoryOverview(100, 100),
    ]);
    if (inspected) setMemoryInspectState(inspected);
    if (overview) setMemoryOverviewState(overview);
    if (graph && graph.nodes.length > 0) {
      setLiveGraphEvent(graph);
    } else if (overview?.latest_graph && overview.latest_graph.nodes.length > 0) {
      setLiveGraphEvent(overview.latest_graph);
    } else if (graph) {
      setLiveGraphEvent(graph);
    }
  }, [sessionId, memoryProjectKey]);

  async function saveMemoryNote(note: string): Promise<boolean> {
    const clean = note.trim();
    if (!nativeChat || !clean || memoryEngine === "off") return false;
    setMemoryBusy(true);
    try {
      const nextTurn = Math.max(1, (memoryInspectState?.task_state.last_turn_id ?? 0) + 1);
      const ok = await memoryIngestBackground({
        sessionId,
        projectKey: memoryProjectKey,
        turnId: nextTurn,
        role: "user",
        content: `Ricorda che: ${clean}`,
        background: false,
      });
      await refreshMemoryState(sessionId, memoryProjectKey);
      return ok;
    } finally {
      setMemoryBusy(false);
    }
  }

  async function setMemoryEngine(next: MemoryEngineChoice) {
    setMemoryEngineState(next);
    try { localStorage.setItem(memoryEngineKey, next); } catch { /* ignore */ }
    if (nativeChat && next !== "off") {
      setMemoryBusy(true);
      try {
        await memoryHotSwap(sessionId, next as MemoryEngineId, true, memoryProjectKey);
        await refreshMemoryState(sessionId, memoryProjectKey);
      } finally {
        setMemoryBusy(false);
      }
    }
  }

  function setMemoryTokenBudget(next: number) {
    const clamped = Math.max(400, Math.min(8192, Math.round(next)));
    setMemoryTokenBudgetState(clamped);
    try { localStorage.setItem(memoryBudgetKey, String(clamped)); } catch { /* ignore */ }
  }

  async function consolidateMemory() {
    if (!nativeChat || memoryEngine === "off") return;
    setMemoryBusy(true);
    try {
      await memoryConsolidate(sessionId, memoryProjectKey);
      await refreshMemoryState(sessionId, memoryProjectKey);
    } finally {
      setMemoryBusy(false);
    }
  }

  async function mutateGraphEntity(entityId: number, action: "deprecate" | "restore") {
    if (!nativeChat) return;
    setMemoryBusy(true);
    try {
      const updated = await memoryGraphMutate(sessionId, entityId, action, memoryProjectKey);
      if (updated) setLiveGraphEvent(updated);
      const inspected = await memoryInspect(sessionId, memoryProjectKey);
      if (inspected) setMemoryInspectState(inspected);
    } finally {
      setMemoryBusy(false);
    }
  }

  async function setIdleUnloadMinutes(minutes: number) {
    setIdleUnloadState(minutes);
    try { localStorage.setItem(idleUnloadKey, String(minutes)); } catch { /* ignore */ }
    if (nativeChat) {
      try {
        await invoke("chat_set_idle_unload", { minutes });
        await refreshRuntimeStatus();
      } catch { /* ignore */ }
    }
  }

  async function unloadModel() {
    if (!nativeChat || active.current) return false;
    try {
      const unloaded = await invoke<boolean>("chat_unload");
      await refreshRuntimeStatus();
      return unloaded;
    } catch (failure) {
      setError(String(failure));
      return false;
    }
  }

  function startFreshSession(folderOverride?: string) {
    setSessionId(crypto.randomUUID());
    setMessages([]);
    setMetrics(null);
    setError("");
    setStopped(false);
    setLastCompacted(false);
    setSavedArtifacts([]);
    setComputerResults([]);
    setPendingPcCommand("");
    setLastMemoryBundle(null);
    setLiveGraphEvent(null);
    setMemoryInspectState(null);
    setPendingApproval(null);
    pendingAgentCtx.current = null;
    setSpillAlert(null);
    setLiveTrace(prev => ({ prompt: "", seq: prev.seq + 1, events: [], lastAt: 0 }));
    if (typeof folderOverride === "string") setActiveFolder(folderOverride);
    try { localStorage.removeItem(activeSessionKey); } catch { /* ignore */ }
  }

  function select(id: string) {
    if (active.current || selected === id) return;
    setSelected(id);
    if (messages.length > 0) {
      startFreshSession();
    } else {
      setMetrics(null);
      setError("");
      setStopped(false);
    }
    const nextModel = catalog?.models.find(entry => entry.id === id);
    if (nextModel?.recommendedBackend) {
      setBackend(nextModel.recommendedBackend as BackendId);
    }
  }

  function bindRuntime(value?: ExternalModel) {
    if (active.current || !model) return;
    setExternalModels(current => ({ ...current, [sourceKey(model)]: value }));
    if (value?.backend) setBackend(value.backend);
    setMetrics(null);
    setError("");
    setStopped(false);
  }

  function attach(incoming: FileList | File[]) {
    if (active.current) return;
    const candidates = Array.from(incoming);
    const accepted = candidates.filter(validAttachment);
    if (!accepted.length) { setFileIssue(t("Attach a supported image, video or text file.")); return; }
    setFileIssue(accepted.length + files.length > MAX_ATTACHMENTS ? t("You can attach up to eight files per turn.")
      : accepted.length !== candidates.length ? t("Some files could not be attached. Choose an image, video or text file.") : "");
    setFiles(current => [...current, ...accepted].slice(0, MAX_ATTACHMENTS));
  }

  function addContext(label: string, text: string) {
    setContext(current => [...current.filter(entry => entry.label !== label), { label, text }].slice(-3));
  }

  function createProject(name: string, source: ProjectSource | null = null) {
    const clean = name.trim();
    if (!clean) return;
    setProjects(current => {
      if (current.some(item => item.name.toLowerCase() === clean.toLowerCase())) return current;
      const color = folderColors[clean] ?? defaultFolderColor(clean);
      const next = [{ id: crypto.randomUUID(), name: clean, source, color, createdAt: Date.now() }, ...current];
      saveProjects(next);
      return next;
    });
  }

  function projectColor(folderName: string): string {
    return folderColors[folderName]
      ?? projects.find(p => p.name === folderName)?.color
      ?? defaultFolderColor(folderName);
  }

  function setProjectColor(folderName: string, color: string) {
    const clean = folderName.trim();
    if (!clean) return;
    setFolderColors(current => {
      const next = { ...current, [clean]: color };
      saveFolderColors(next);
      return next;
    });
    setProjects(current => {
      const next = current.map(p => p.name === clean ? { ...p, color } : p);
      saveProjects(next);
      return next;
    });
  }

  function deleteProject(folderName: string) {
    if (active.current) return;
    const clean = folderName.trim();
    if (!clean) return;
    const removedActiveSession = sessions.some(s =>
      s.id === sessionId && (s.folder || folderNameFromSource(s.project, s.blenderUsed)) === clean
    );
    const activeProjectMatches = activeFolder === clean
      || (project !== null && folderNameFromSource(project.source, blender !== null) === clean);

    setProjects(current => {
      const next = current.filter(p => p.name !== clean);
      saveProjects(next);
      return next;
    });
    setSessions(current => {
      const next = current.filter(s => (s.folder || folderNameFromSource(s.project, s.blenderUsed)) !== clean);
      saveSessions(next);
      return next;
    });
    setFolderColors(current => {
      if (!(clean in current)) return current;
      const next = { ...current };
      delete next[clean];
      saveFolderColors(next);
      return next;
    });
    if (removedActiveSession || activeProjectMatches) {
      setProject(null);
      setContext([]);
      setFiles([]);
      setFileIssue("");
      startFreshSession("");
    }
  }

  function chooseProject(next: Project | null) {
    if (active.current) return;
    const changed = project?.source.location !== next?.source.location || project?.source.kind !== next?.source.kind;
    if (changed) {
      setContext([]);
      setFiles([]);
      setFileIssue("");
      const nextFolder = next ? folderNameFromSource(next.source, blender !== null) : "";
      startFreshSession(nextFolder);
    }
    setProject(next);
    if (next) {
      const folder = folderNameFromSource(next.source, blender !== null);
      setActiveFolder(folder);
      createProject(folder, next.source);
      if (nativeChat && memoryEngine !== "off") {
        void refreshMemoryState(sessionId, `${next.source.kind}:${next.source.location}`);
      }
    }
  }

  const scan = useCallback(async (directory?: string, initialLoad = false) => {
    setScanning(true);
    setScanError("");
    try {
      let next = await invoke<Catalog>("chat_catalog", { directory });
      if (directory && !next.models.length) {
        if (initialLoad) {
          // Self-heal if a previously saved directory no longer contains any models.
          const fallback = await invoke<Catalog>("chat_catalog", { directory: undefined });
          if (fallback.models.length) {
            next = fallback;
            try { localStorage.removeItem(directoryKey); } catch { /* ignore */ }
          }
        } else {
          // Do not overwrite a working model library with an empty folder (e.g. a project folder).
          const fallback = await invoke<Catalog>("chat_catalog", { directory: undefined });
          if (fallback.models.length) {
            setScanError("no_models_in_folder");
            return;
          }
        }
      }
      setCatalog(next);
      setSelected(current => isCloudModelId(current) || next.models.some(entry => entry.id === current) ? current : next.models[0]?.id ?? "");
      setMetrics(null);
      setError("");
      setStopped(false);
      try {
        if (directory && next.models.length) localStorage.setItem(directoryKey, next.directory);
        else localStorage.removeItem(directoryKey);
      } catch { /* The folder selection still works until the app closes. */ }
    } catch (failure) {
      if (directory && initialLoad) {
        try {
          const fallback = await invoke<Catalog>("chat_catalog", { directory: undefined });
          setCatalog(fallback);
          setSelected(current => fallback.models.some(entry => entry.id === current) ? current : fallback.models[0]?.id ?? "");
          localStorage.removeItem(directoryKey);
          return;
        } catch { /* fall through to scanError */ }
      }
      setScanError(String(failure));
    } finally {
      setScanning(false);
    }
  }, []);

  useEffect(() => {
    if (nativeChat && open && !started.current) {
      started.current = true;
      void scan(savedDirectory(), true);
      void invoke("chat_set_idle_unload", { minutes: idleUnloadMinutes }).catch(() => undefined);
      void refreshRuntimeStatus();
      void refreshCloudModels();
      // Hydrate SQLite memory overview and backfill any localStorage sessions missing from SQLite
      void (async () => {
        const ov = await memoryOverview(100, 100);
        if (ov) {
          setMemoryOverviewState(ov);
          const knownOrigins = new Set(ov.recent_turns.map(tr => tr.origin_session_id || tr.session_id));
          const missing = sessions.filter(s => s.messages.length > 0 && !knownOrigins.has(s.id) && !backfilledSessionsRef.current.has(s.id)).slice(0, 10);
          for (const s of missing) {
            backfilledSessionsRef.current.add(s.id);
            const pk = s.project ? `${s.project.kind}:${s.project.location}` : s.folder && s.folder !== "Generale" ? `folder:${s.folder}` : "default";
            let tIdx = 1;
            for (const m of s.messages.slice(-12)) {
              await memoryIngestBackground({
                sessionId: s.id,
                projectKey: pk,
                turnId: tIdx,
                role: m.role,
                content: m.content,
                background: true,
              });
              if (m.role === "assistant") tIdx++;
            }
          }
          if (missing.length > 0) {
            await refreshMemoryState();
          } else if (ov.latest_graph && ov.latest_graph.nodes.length > 0) {
            setLiveGraphEvent(prev => (prev && prev.nodes.length > 0 ? prev : ov.latest_graph ?? null));
          }
        }
      })();
    }
  }, [open, scan, idleUnloadMinutes, refreshRuntimeStatus, refreshCloudModels, sessions, refreshMemoryState]);

  useEffect(() => {
    if (!nativeChat || !open) return;
    const timer = window.setInterval(() => { void refreshRuntimeStatus(); }, 15000);
    return () => clearInterval(timer);
  }, [open, refreshRuntimeStatus]);

  async function runPostTurnSpillWatchdog(modelIdToCheck: string) {
    if (!nativeChat || isCloudModelId(modelIdToCheck) || external) return;
    try {
      const status = await invoke<RuntimeStatus>("chat_runtime_status");
      setRuntimeStatus(status);
      if (status.loaded && status.model) {
        const res = await checkVramSpill({
          model_key: status.model,
          ctx_size: status.ctxSize ?? contextSize,
          target_pid: status.pid ?? null,
        });
        if (res && (res.spilling || res.should_shrink)) {
          setSpillAlert(res);
        } else {
          setSpillAlert(null);
        }
      }
    } catch { /* ignore */ }
  }

  function showAgentFiles(steps: AgentProgress["steps"], source: ProjectSource | null) {
    if (source?.kind !== "folder") return;
    const byPath = new Map<string, number>();
    for (const step of steps) {
      if (step.status === "executed" && step.saved_file && ["write_file", "edit_file", "export_pdf", "export_docx"].includes(step.tool)) {
        const prev = byPath.get(step.saved_file) ?? 0;
        byPath.set(step.saved_file, Math.max(prev, step.pages ?? 0));
      }
    }
    const items = [...byPath.entries()].map(([path, pages]) => ({
      path,
      fullPath: `${source.location}/${path}`,
      pages,
    }));
    if (items.length) setSavedArtifacts(current =>
      current.length === items.length && current.every((item, index) => item.path === items[index]?.path && item.pages === items[index]?.pages)
        ? current : items);
  }

  function commitAgentCompletion(
    resp: AgentRunResponse,
    ctxInfo: NonNullable<typeof pendingAgentCtx.current>,
  ) {
    const rawAnswer = (resp.answer || "").trim();
    const cleanedAnswer = rawAnswer.replace(/<!--\s*SAVE_PDF:\s*[^\r\n>]+?\s*-->/gi, "").trim();
    const finalText = cleanedAnswer || (resp.steps.length ? "✓ Operazione completata." : "");
    const assistantMsg: Message = {
      role: "assistant",
      content: finalText,
      agentSteps: resp.steps.length ? resp.steps : undefined,
      previewDataUrl: resp.preview_data_url ?? undefined,
      scenePath: resp.scene_path ?? undefined,
      costUsd: resp.cost_usd > 0 ? resp.cost_usd : undefined,
      visualReviewPasses: resp.visual_review_passes > 0 ? resp.visual_review_passes : undefined,
    };
    const updated: Message[] = [...ctxInfo.conversation, assistantMsg];
    setMessages(updated);
    setFiles([]);
    setFileIssue("");
    setPendingApproval(null);
    pendingAgentCtx.current = null;
    const elapsedMs = Math.max(1, performance.now() - ctxInfo.startedAt);
    setMetrics({
      tokens: resp.completion_tokens || null,
      promptTokens: resp.prompt_tokens || null,
      decode: resp.decode_tps,
      prefillMs: null,
      prefillProgress: 1,
      ttftMs: null,
      elapsedMs,
      ctxSize: contextSize,
    });
    if (ctxInfo.source?.kind === "folder") {
      const folderSource = ctxInfo.source;
      showAgentFiles(resp.steps, folderSource);
      const alreadyHasPdf = resp.steps.some(
        step => step.status === "executed" && !!step.saved_file?.toLowerCase().endsWith(".pdf"),
      );
      const pdfFallback = !alreadyHasPdf && rawAnswer
        ? parseSaveDirectives(ctxInfo.message, rawAnswer).directives.find(d => d.kind === "pdf")
        : undefined;
      if (pdfFallback && !looksLikeRefusal(pdfFallback.body)) {
        void (async () => {
          try {
            const saved = await invoke<SavedArtifact>("project_export_pdf", {
              source: folderSource,
              path: pdfFallback.path,
              title: extractTitle(pdfFallback.body, pdfFallback.path.replace(/\.pdf$/i, "")),
              content: pdfFallback.body,
            });
            setSavedArtifacts(curr => [saved, ...curr.filter(item => item.path !== saved.path)]);
            const refreshed = await invoke<ProjectSnapshot>("project_snapshot", { source: folderSource });
            setProject(curr => curr?.source.location === folderSource.location ? { ...curr, snapshot: refreshed } : curr);
          } catch (saveErr) {
            setError(String(saveErr));
          }
        })();
      } else {
        void invoke<ProjectSnapshot>("project_snapshot", { source: folderSource })
          .then(refreshed => setProject(curr => curr?.source.location === folderSource.location ? { ...curr, snapshot: refreshed } : curr))
          .catch(() => undefined);
      }
    }
    if (!ctxInfo.isCloud && resp.decode_tps && resp.completion_tokens >= 16) {
      const speed = resp.decode_tps;
      if (model?.id === ctxInfo.modelId && Number.isFinite(speed) && speed > 0) {
        setRates(current => {
          const next = { ...current, [keyFor(model)]: speed };
          try { localStorage.setItem(rateKey, JSON.stringify(next)); } catch { /* keep in memory */ }
          return next;
        });
      }
      void recordMeasuredBenchmark({
        model_id: ctxInfo.modelId, model_name: ctxInfo.modelName, measured_tps: resp.decode_tps,
        ttft_ms: null, prompt_tokens: resp.prompt_tokens, output_tokens: resp.completion_tokens,
        ctx_size: contextSize, engine: external?.backend ?? backend, source: "chat",
      });
    }
    if (nativeChat && memoryEngine !== "off" && finalText) {
      const writeTurnId = Math.max(1, Math.floor(updated.length / 2));
      const writeSessionId = sessionId;
      const writeProjectKey = ctxInfo.source?.location
        ? `${ctxInfo.source.kind}:${ctxInfo.source.location}`
        : memoryProjectKey;
      void (async () => {
        await memoryIngestBackground({
          sessionId: writeSessionId,
          projectKey: writeProjectKey,
          turnId: writeTurnId,
          role: "user",
          content: ctxInfo.message,
          background: false,
        });
        await memoryIngestBackground({
          sessionId: writeSessionId,
          projectKey: writeProjectKey,
          turnId: writeTurnId,
          role: "assistant",
          content: finalText,
          background: true,
        });
        await refreshMemoryState(writeSessionId, writeProjectKey);
      })();
    }
    const stored: StoredMessage[] = updated.map(({ role, content, agentSteps, scenePath, costUsd, visualReviewPasses }) => ({
      role,
      content,
      agentSteps,
      scenePath,
      costUsd,
      visualReviewPasses,
    }));
    const now = Date.now();
    const currentId = sessionId;
    const source = ctxInfo.source;
    const usedBlender = blender !== null || !!resp.scene_path;
    const preferredFolder = activeFolder || folderNameFromSource(source, usedBlender);
    setSessions(current => {
      const existing = current.find(item => item.id === currentId);
      const folder = existing?.folder && existing.folder !== "Generale"
        ? existing.folder
        : (preferredFolder || folderNameFromSource(source ?? existing?.project ?? null, usedBlender || !!existing?.blenderUsed));
      const entry: ChatSession = {
        id: currentId,
        title: existing?.title || sessionTitle(stored),
        messages: stored,
        modelId: ctxInfo.modelId,
        modelName: ctxInfo.modelName,
        project: source ?? existing?.project ?? null,
        folder,
        tags: existing?.tags ?? [],
        blenderUsed: usedBlender || !!existing?.blenderUsed,
        summary: existing?.summary,
        createdAt: existing?.createdAt ?? now,
        updatedAt: now,
        archived: false,
      };
      const next = [entry, ...current.filter(item => item.id !== currentId)].slice(0, MAX_SESSIONS);
      saveSessions(next);
      try { localStorage.setItem(activeSessionKey, currentId); } catch { /* ignore */ }
      return next;
    });
    if (!ctxInfo.isCloud && resp.completion_tokens > 0) {
      void runPostTurnSpillWatchdog(ctxInfo.modelId);
    }
  }

  async function withAgentProgress(runId: string, message: string, startedAt: number, source: ProjectSource | null, run: () => Promise<AgentRunResponse>) {
    agentRun.current = runId;
    let done = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function poll() {
      try {
        const progress = await pollAgentProgress(runId);
        if (progress && !done) {
          if (stopRequested.current) {
            await cancelAgentTurn(runId);
          } else {
            setPhase(current => current === "stopping" ? current : "generating");
            const answer = progress.text.replace(/<think>[\s\S]*?(?:<\/think>|$)/gi, "").trim();
            setPending({ prompt: message, answer: answer || (progress.tool ? t("Preparing {tool}.", { tool: progress.tool }) : "") });
            setAgentSteps(progress.steps);
            showAgentFiles(progress.steps, source);
            setMetrics(previous => ({
              tokens: progress.tokens, decode: progress.decode ?? previous?.decode ?? null,
              prefillMs: null, prefillProgress: null, ttftMs: null,
              elapsedMs: performance.now() - startedAt, ctxSize: contextSize,
            }));
          }
        }
      } catch { /* The main request reports errors. */ }
      if (!done) timer = setTimeout(() => void poll(), 350);
    }
    timer = setTimeout(() => void poll(), 200);
    try {
      const result = await run();
      showAgentFiles(result.steps, source);
      return result;
    }
    finally {
      done = true;
      if (timer !== undefined) clearTimeout(timer);
      agentRun.current = null;
      setAgentSteps([]);
    }
  }

  async function decideApproval(decision: "approved" | "approved_session" | "denied", comment = ""): Promise<void> {
    if (!pendingApproval || !pendingAgentCtx.current || active.current) return;
    const id = crypto.randomUUID();
    active.current = id;
    const ctxInfo = pendingAgentCtx.current;
    const runId = pendingApproval.runId;
    stopRequested.current = false;
    setPhase("generating");
    setError("");
    try {
      const resp = await withAgentProgress(runId, ctxInfo.message, ctxInfo.startedAt, ctxInfo.source, () => resumeAgentTurn(runId, decision, comment));
      if (resp.status === "cancelled") {
        setStopped(true);
        setPendingApproval(null);
        pendingAgentCtx.current = null;
      } else if (resp.status === "approval_required" && resp.pending_approval) {
        setPendingApproval({ runId: resp.run_id, approval: resp.pending_approval, steps: resp.steps });
      } else if (resp.status === "error") {
        setError(resp.error || "Errore durante l'esecuzione del tool.");
        setPendingApproval(null);
        pendingAgentCtx.current = null;
      } else {
        commitAgentCompletion(resp, ctxInfo);
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
    } finally {
      active.current = null;
      setPending(null);
      setPhase(null);
      void refreshRuntimeStatus();
    }
  }

  async function send(prompt: string, options?: { traceTokens?: boolean }): Promise<boolean> {
    const text = prompt.trim();
    if (active.current || (!text && !files.length && !context.length && !project) || (!catalog && !selectedCloudModel) || !runtimeReady || !model || visualBlocked) return false;
    const id = crypto.randomUUID();
    active.current = id;
    const message = text || (project && !files.length && !context.length ? t("Describe the selected project.") : t("Describe the attached files."));
    stopRequested.current = false;
    const skillLink = /\b(?:skills?|SKILL\.md)\b/i.test(message) && /\b(?:installa(?:re)?|usa(?:re)?|importa(?:re)?|install|use|import)\b/i.test(message)
      ? /https:\/\/github\.com\/[a-z0-9_-][a-z0-9_.-]*\/[a-z0-9_-][a-z0-9_.-]*/i.exec(message)
      : null;
    const skillUrl = skillLink?.[0].replace(/\.+$/, "");
    const skillSetupOnly = skillLink !== null
      && /^\s*(?:usa|use|installa|install|importa|import)\s+(?:(?:questa|queste|la|le|this|these|the)\s+)?(?:skills?|SKILL\.md)\s*[:-]?\s*$/i.test(message.slice(0, skillLink.index))
      && /^\s*[.!?]?\s*$/.test(message.slice(skillLink.index + skillLink[0].length));
    const createsProject = /\b(?:crea(?:re)?|genera(?:re)?|realizza(?:re)?|sviluppa(?:re)?|costruisci|build|create|generate|implementa)\b/i.test(message)
      && /\b(?:browser|app|gioco|game|sito|website|file|progetto|script|pagina|html|blender)\b/i.test(message);
    const wantsPdf = wantsPdfDocument(message);
    const wantsBob = /\bbob 3d\b|\b(?:usa|use|con|with)\s+bob\b|\.pipe\b/i.test(message);
    const includeBlender = wantsBlenderTools(message, !!messages.at(-1)?.scenePath);
    const wantsCU = wantsComputerUseTools(message);
    let turnProject = project;

    let answer = "";
    let lastMetrics: ChatMetrics | null = null;
    let conversation: Message[] = [];
    let generatedSummary: string | undefined;
    let handledByAgent = false;
    setPending({ prompt: message, answer });
    setPhase(files.length || project || blender !== null ? "preparing" : "starting");
    setMetrics(null);
    setError("");
    setStopped(false);
    setLastCompacted(false);
    setSavedArtifacts([]);
    setComputerResults([]);
    setPendingPcCommand("");
    setPendingApproval(null);
    pendingAgentCtx.current = null;
    setLiveTrace(prev => ({ prompt: message, seq: prev.seq + 1, events: [], lastAt: performance.now() }));

    const events = new Channel<Update>(update => {
      if (active.current !== id) return;
      if (update.type === "delta") {
        answer += update.value;
        setPending({ prompt: message, answer });
      } else if (update.type === "metrics") {
        lastMetrics = update.value;
        setMetrics(lastMetrics);
      } else if (update.type === "token") {
        const tok = update.value;
        setLiveTrace(prev => ({
          ...prev,
          events: [...prev.events.slice(-240), tok],
          lastAt: performance.now(),
        }));
      } else {
        setPhase(current => current === "stopping" ? current : update.type);
      }
    });

    try {
      const prepared = await prepareAttachments(files);
      if (prepared.images.length > 6) throw new Error("invalid_attachments");
      conversation = [...messages, { role: "user", content: message, images: prepared.images }];

      if (nativeChat && (skillUrl || createsProject || wantsPdf) && turnProject?.source.kind !== "folder") {
        const location = await invoke<string>("project_workspace", { session: sessionId });
        const source = { kind: "folder" as const, location };
        const snapshot = await invoke<ProjectSnapshot>("project_snapshot", { source });
        turnProject = { source, snapshot };
        setProject(turnProject);
      }
      const sources = [...context.map(entry => `--- ${entry.label} ---\n${entry.text}`), ...prepared.context];
      let projectInventory = "";
      if (turnProject) {
        if (skillUrl && turnProject.source.kind === "folder" && nativeChat) {
          setPending({ prompt: message, answer: t("Importing project skills…") });
          const imported = await importWorkspaceSkills(turnProject.source.location, skillUrl);
          const importedText = t("Imported {count} guides from {repo}.", { count: imported.count, repo: imported.repository });
          if (skillSetupOnly && !prepared.images.length && !sources.length) {
            handledByAgent = true;
            answer = `${importedText} ${t("Tell me what to build with these skills.")}`;
            commitAgentCompletion({
              run_id: id, status: "completed", answer, steps: [], pending_approval: null,
              preview_data_url: null, scene_path: null, prompt_tokens: 0, completion_tokens: 0,
              decode_tps: null, cost_usd: 0, visual_review_passes: 0, error: null,
            }, { conversation, message, modelName: model.name, modelId: selected, startedAt: performance.now(),
              isCloud: !!selectedCloudModel, source: turnProject.source });
            return true;
          }
          sources.push(importedText);
        }
        const snapshot = await invoke<ProjectSnapshot>("project_snapshot", { source: turnProject.source });
        turnProject = { ...turnProject, snapshot };
        setProject(turnProject);
        projectInventory = describeProject(turnProject);
      }
      if (blender !== null && !wantsBob) {
        const scene = await invoke<string>("blender_scene", { endpoint: blender || null }).catch(failure => {
          setBlender(null);
          throw failure;
        });
        sources.unshift(`--- Blender scene ---\n${scene}`);
      }

      // Read-Path: Persistent Memory retrieval (non-blocking, strict token_budget, KV-Cache Block 1 + Block 3)
      let memoryPinned = "";
      let memoryRetrieved = "";
      const nextTurnId = Math.floor(messages.length / 2) + 1;
      const turnProjectKey = turnProject?.source.location
        ? `${turnProject.source.kind}:${turnProject.source.location}`
        : memoryProjectKey;
      if (nativeChat && memoryEngine !== "off") {
        const memBundle = await memoryRetrieve({
          sessionId,
          projectKey: turnProjectKey,
          query: message,
          tokenBudget: memoryTokenBudget,
          currentTurnId: nextTurnId,
          engineId: memoryEngine as MemoryEngineId,
        });
        if (memBundle) {
          setLastMemoryBundle(memBundle);
          if (memBundle.graph_activation) setLiveGraphEvent(memBundle.graph_activation);
          memoryPinned = [memBundle.core_memory_text, memBundle.task_state_text].filter(Boolean).join("\n\n");
          memoryRetrieved = memBundle.retrieved_memory_text;
        }
        // Immediately persist the user's message into Sistema D+ so nothing written in chat is ever lost!
        void memoryIngestBackground({
          sessionId,
          projectKey: turnProjectKey,
          turnId: nextTurnId,
          role: "user",
          content: message,
          background: false,
        }).then(() => refreshMemoryState(sessionId, turnProjectKey));
      }

      // Long-context management with Chunked Watermark Eviction (preserves KV-Cache prefix stability)
      const outputReserve = external ? 2048 : 4096;
      const memoryTokensEst = estimateTokens(memoryPinned) + estimateTokens(memoryRetrieved);
      const fixedTokens = estimateTokens(projectInventory) + sources.reduce((sum, s) => sum + estimateTokens(s), 0) + memoryTokensEst + (blender !== null ? 260 : 48);
      const historyBudget = Math.max(1024, grantedCtx - fixedTokens - outputReserve);
      const workingHistory = [...conversation];
      const historyToks = (list: Message[]) => list.reduce((sum, m) => sum + estimateTokens(m.content) + 8, 0);

      if (historyToks(workingHistory) > historyBudget && workingHistory.length > 1) {
        setLastCompacted(true);
        const dropped: Message[] = [];
        if (contextStrategy === "sliding" && workingHistory.length > 4) {
          // Evict in aligned 4-message chunks (2 turns) instead of shifting 1 message per turn!
          const chunk = Math.min(4, workingHistory.length - 2);
          while (workingHistory.length > 2 && historyToks(workingHistory) > historyBudget) {
            const step = Math.min(chunk, workingHistory.length - 2);
            dropped.push(...workingHistory.splice(0, step));
          }
          if (workingHistory.length > 1 && workingHistory[0]?.role === "assistant") {
            dropped.push(workingHistory.shift()!);
          }
        } else {
          while (workingHistory.length > 1 && historyToks(workingHistory) > historyBudget) {
            dropped.push(workingHistory.shift()!);
          }
        }
        if (contextStrategy === "summarize" && dropped.length > 0 && memoryEngine === "off") {
          const rawTranscript = dropped.map(m => `${m.role === "user" ? "User" : "Assistant"}: ${m.content}`).join("\n\n");
          try {
            generatedSummary = await invoke<string>("chat_summarize", { transcript: rawTranscript });
          } catch {
            generatedSummary = fallbackSummarize(dropped);
          }
          if (generatedSummary) {
            sources.unshift(`--- Earlier conversation summary ---\n${generatedSummary}`);
          }
        }
      }

      let slots = visionFor(model) ? 8 : 0;
      const messagesForEngine = [...workingHistory].reverse().map(turn => {
        const images = turn.images?.slice(0, slots);
        slots -= images?.length ?? 0;
        return { ...turn, images };
      }).reverse();

      const projectContext = sources.join("\n\n").slice(0, 48000);
      const workspace = turnProject?.source.kind === "folder" ? turnProject.source.location : null;
      const useAgentPipeline = nativeChat && (!!selectedCloudModel || !!workspace || includeBlender || wantsCU || egmEnabled);
      if (useAgentPipeline) {
        handledByAgent = true;
        const startedAt = performance.now();
        let modelSpec: Record<string, unknown>;
        if (selectedCloudModel) {
          const parsedCloud = parseCloudModelId(selectedCloudModel.key);
          if (!parsedCloud) throw new Error("Modello cloud non valido.");
          modelSpec = {
            mode: "cloud",
            cloud_model: selectedCloudModel.key,
            provider: parsedCloud.provider,
            model_id: parsedCloud.modelId,
          };
          setPhase("generating");
        } else if (external) {
          modelSpec = { mode: "local", endpoint: external.url, token: "", model: external.model };
          setPhase("generating");
        } else {
          setPhase("loading");
          modelSpec = managedAgentSpec({
            modelId: selected, modelsDir: catalog?.directory, ctxSize: contextSize, backend, reasoning: agentReasoning,
          });
        }
        const agentMessages: Array<{ role: string; content: string | Array<Record<string, unknown>> }> = [];
        const liveBlender = includeBlender && !wantsBob
          ? "Blender MCP & Headless Blender are always active. For 3D modeling or scene edits, prefer calling `blender_execute` directly (it bridges live Blender MCP :9876 automatically when open, or renders Scene.blend headless on any PC) or provide a complete runnable `import bpy` script."
          : "";
        const bobMode = wantsBob ? "For this 3D task, read the Bob language with bob_spec, then build the scene with bob_eval." : "";
        const sysExtras = [projectInventory, memoryPinned, liveBlender, bobMode].filter(Boolean).join("\n\n");
        if (sysExtras) {
          agentMessages.push({ role: "system", content: sysExtras });
        }
        const ephemeralPrefix = [memoryRetrieved, projectContext].filter(Boolean).join("\n\n");
        messagesForEngine.forEach((turn, idx) => {
          const isLast = idx + 1 === messagesForEngine.length && turn.role === "user";
          const content = isLast && ephemeralPrefix ? `${ephemeralPrefix}\n\n[USER_QUERY]\n${turn.content}` : turn.content;
          agentMessages.push({
            role: turn.role,
            content: turn.images?.length ? [
              { type: "text", text: content },
              ...turn.images.map(url => ({ type: "image_url", image_url: { url } })),
            ] : content,
          });
        });
        if (stopRequested.current) { setStopped(true); return false; }
        const resp = await withAgentProgress(id, message, startedAt, turnProject?.source ?? null, () => runAgentTurn({
          session_id: sessionId,
          project_key: turnProjectKey,
          messages: agentMessages,
          workspace,
          model_spec: { ...modelSpec, max_tokens: 8192 },
          enable_tools: !!workspace || wantsCU,
          include_blender: includeBlender,
          include_computer_use: wantsCU,
          enable_egm: egmEnabled,
          egm_passes: egmPasses,
          visual_review: false,
          vision_capable: visionFor(model),
          needs_vision: visionFor(model) && !!workspace
            && messagesForEngine.some(turn => turn.role === "user" && wantsProjectImages(turn.content)),
          progress_id: id,
        }));
        const ctxInfo = {
          conversation,
          message,
          modelName: model.name,
          modelId: selected,
          startedAt,
          isCloud: !!selectedCloudModel,
          source: turnProject?.source ?? null,
        };
        if (resp.status === "cancelled") {
          setStopped(true);
        } else if (resp.status === "approval_required" && resp.pending_approval) {
          pendingAgentCtx.current = ctxInfo;
          setPendingApproval({ runId: resp.run_id, approval: resp.pending_approval, steps: resp.steps });
          answer = "approval_required";
        } else if (resp.status === "error") {
          setError(resp.error || "Errore agente.");
        } else {
          commitAgentCompletion(resp, ctxInfo);
          answer = resp.answer || "ok";
        }
      } else {
        setPhase("starting");
        const complete = await invoke<boolean>("chat_send", {
          request: {
            id,
            directory: catalog!.directory,
            model: selected,
            messages: messagesForEngine,
            context: projectContext,
            projectInventory,
            memoryPinned,
            memoryRetrieved,
            blenderConnected: blender !== null,
            ctxSize: contextSize,
            traceTokens: !!options?.traceTokens,
            external: external ? { url: external.url, model: external.model, vision: external.vision } : null,
          },
          events,
        });
        setStopped(!complete);
        if (complete && !answer.trim()) setError("empty_response");
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
    } finally {
      const stats = lastMetrics as ChatMetrics | null;
      const measured = stats?.decode;
      if (!handledByAgent && measured && Number.isFinite(measured) && measured > 0 && (stats?.tokens ?? 0) >= 16) {
        setRates(current => {
          const next = { ...current, [modelKey]: measured };
          try { localStorage.setItem(rateKey, JSON.stringify(next)); } catch { /* The estimate can remain in memory. */ }
          return next;
        });
        if (nativeChat && model && !selectedCloudModel) {
          void recordMeasuredBenchmark({
            model_id: model.id,
            model_name: model.name,
            measured_tps: Number(measured.toFixed(1)),
            ttft_ms: stats?.ttftMs ?? null,
            prompt_tokens: stats?.promptTokens ?? 0,
            output_tokens: stats?.tokens ?? 0,
            ctx_size: stats?.ctxSize ?? contextSize,
            engine: external?.backend ?? backend,
            source: "chat",
          });
        }
      }
      if (!handledByAgent && answer.trim()) {
        const pcParsed = nativeChat ? parseComputerActions(answer) : { actions: [], cleanAnswer: answer };
        const pcActions = [...pcParsed.actions];
        if (nativeChat && !pcActions.length) {
          const inferred = inferSafeComputerAction(message);
          if (inferred) pcActions.push(inferred);
        }
        const safePcActions = pcActions.filter(a => a.action !== "run_command");
        const cmdAction = pcActions.find(a => a.action === "run_command");
        if (cmdAction) setPendingPcCommand(cmdAction.target);

        const parsed = nativeChat && turnProject?.source.kind === "folder"
          ? parseSaveDirectives(message, pcParsed.cleanAnswer)
          : { directives: [], cleanAnswer: pcParsed.cleanAnswer };

        let finalAnswer = parsed.cleanAnswer;
        if (nativeChat && safePcActions.length) {
          const results: ComputerActionResult[] = [];
          for (const act of safePcActions.slice(0, 3)) {
            try {
              const res = await invoke<ComputerActionResult>("computer_execute", { action: act });
              results.push(res);
            } catch (pcErr) {
              results.push({
                success: false,
                action: act.action,
                target: act.target,
                summary: String(pcErr),
                output: "",
              });
              setError(String(pcErr));
            }
          }
          setComputerResults(results);
          const okSummaries = results.filter(r => r.success).map(r => r.summary);
          if (okSummaries.length && looksLikeRefusal(finalAnswer)) {
            finalAnswer = `✓ ${okSummaries.join(" · ")}.`;
          }
        }

        const updated: Message[] = [...conversation, { role: "assistant", content: finalAnswer }];
        setMessages(updated);
        setFiles([]);
        setFileIssue("");

        // Write-Path: Non-blocking background ingestion decoupled from Read-Path latency!
        if (nativeChat && memoryEngine !== "off") {
          const writeTurnId = Math.max(1, Math.floor(updated.length / 2));
          const writeSessionId = sessionId;
          const writeProjectKey = turnProject?.source.location
            ? `${turnProject.source.kind}:${turnProject.source.location}`
            : memoryProjectKey;
          const userText = message;
          const assistantText = finalAnswer;
          void (async () => {
            await memoryIngestBackground({
              sessionId: writeSessionId,
              projectKey: writeProjectKey,
              turnId: writeTurnId,
              role: "user",
              content: userText,
              background: false,
            });
            await memoryIngestBackground({
              sessionId: writeSessionId,
              projectKey: writeProjectKey,
              turnId: writeTurnId,
              role: "assistant",
              content: assistantText,
              background: true,
            });
            await refreshMemoryState(writeSessionId, writeProjectKey);
          })();
        }
        if (parsed.directives.length && turnProject?.source.kind === "folder") {
          const folderSource = turnProject.source;
          void (async () => {
            try {
              const created: SavedArtifact[] = [];
              for (const directive of parsed.directives) {
                const saved = directive.kind === "pdf"
                  ? await invoke<SavedArtifact>("project_export_pdf", {
                    source: folderSource,
                    path: directive.path,
                    title: extractTitle(directive.body, directive.path.replace(/\.pdf$/i, "")),
                    content: directive.body,
                  })
                  : await invoke<SavedArtifact>("project_write", {
                    source: folderSource,
                    path: directive.path,
                    content: directive.body,
                  });
                created.push(saved);
              }
              setSavedArtifacts(created);
              const refreshed = await invoke<ProjectSnapshot>("project_snapshot", { source: folderSource });
              setProject(curr => curr && curr.source.location === folderSource.location ? { ...curr, snapshot: refreshed } : curr);
            } catch (saveErr) {
              setError(String(saveErr));
            }
          })();
        }
        const stored: StoredMessage[] = updated.map(({ role, content }) => ({ role, content }));
        const now = Date.now();
        const currentId = sessionId;
        const modelName = model.name;
        const modelId = selected;
        const source = project?.source ?? null;
        const usedBlender = blender !== null;
        const preferredFolder = activeFolder || folderNameFromSource(source, usedBlender);
        setSessions(current => {
          const existing = current.find(item => item.id === currentId);
          const folder = existing?.folder && existing.folder !== "Generale"
            ? existing.folder
            : (preferredFolder || folderNameFromSource(source ?? existing?.project ?? null, usedBlender || !!existing?.blenderUsed));
          const entry: ChatSession = {
            id: currentId,
            title: existing?.title || sessionTitle(stored),
            messages: stored,
            modelId,
            modelName,
            project: source ?? existing?.project ?? null,
            folder,
            tags: existing?.tags ?? [],
            blenderUsed: usedBlender || !!existing?.blenderUsed,
            summary: generatedSummary ?? existing?.summary,
            createdAt: existing?.createdAt ?? now,
            updatedAt: now,
            archived: false,
          };
          const next = [entry, ...current.filter(item => item.id !== currentId)].slice(0, MAX_SESSIONS);
          saveSessions(next);
          try { localStorage.setItem(activeSessionKey, currentId); } catch { /* ignore */ }
          return next;
        });
      }
      active.current = null;
      setPending(null);
      setPhase(null);
      void refreshRuntimeStatus();
      if (!handledByAgent && answer.trim() && !selectedCloudModel) {
        void runPostTurnSpillWatchdog(selected);
      }
    }
    return !!answer.trim();
  }

  async function stop() {
    if (!active.current || phase === "preparing") return;
    stopRequested.current = true;
    setPhase("stopping");
    try {
      if (agentRun.current) await cancelAgentTurn(agentRun.current);
      else await invoke("chat_stop", { id: active.current });
    }
    catch (failure) { setError(String(failure)); }
  }

  function reset(folderOverride?: string, sourceOverride?: ProjectSource | null) {
    if (active.current) return;
    startFreshSession(folderOverride);
    if (sourceOverride !== undefined) {
      if (sourceOverride && nativeChat) {
        void invoke<ProjectSnapshot>("project_snapshot", { source: sourceOverride })
          .then(snapshot => setProject({ source: sourceOverride, snapshot }))
          .catch(() => setProject(null));
      } else {
        setProject(null);
      }
    }
  }

  function openSession(id: string) {
    if (active.current) return;
    const target = sessions.find(item => item.id === id);
    if (!target) return;
    setSessionId(target.id);
    setMessages(target.messages.map(msg => ({ ...msg })));
    setActiveFolder(target.folder);
    if (target.modelId && (catalog?.models.some(entry => entry.id === target.modelId) || cloudModels.some(entry => entry.key === target.modelId))) {
      setSelected(target.modelId);
    }
    setFiles([]);
    setFileIssue("");
    setContext([]);
    setMetrics(null);
    setError("");
    setStopped(false);
    setLastCompacted(false);
    setSavedArtifacts([]);
    setComputerResults([]);
    setPendingPcCommand("");
    setLastMemoryBundle(null);
    setPendingApproval(null);
    pendingAgentCtx.current = null;
    setSpillAlert(null);
    if (nativeChat && memoryEngine !== "off") {
      const targetProjKey = target.project
        ? `${target.project.kind}:${target.project.location}`
        : target.folder && target.folder !== "Generale"
          ? `folder:${target.folder}`
          : "default";
      void refreshMemoryState(target.id, targetProjKey);
    }
    try { localStorage.setItem(activeSessionKey, target.id); } catch { /* ignore */ }
    if (target.project && nativeChat) {
      const source = target.project;
      void invoke<ProjectSnapshot>("project_snapshot", { source })
        .then(snapshot => setProject({ source, snapshot }))
        .catch(() => setProject(null));
    } else if (!target.project) {
      setProject(null);
    }
  }

  function archiveSession(id: string) {
    if (active.current) return;
    setSessions(current => {
      const next = current.map(item => item.id === id ? { ...item, archived: !item.archived } : item);
      saveSessions(next);
      return next;
    });
  }

  function deleteSession(id: string) {
    if (active.current) return;
    setSessions(current => {
      const next = current.filter(item => item.id !== id);
      saveSessions(next);
      return next;
    });
    if (id === sessionId) {
      const nextId = crypto.randomUUID();
      setSessionId(nextId);
      setMessages([]);
      setMetrics(null);
      setError("");
      setStopped(false);
      try { localStorage.removeItem(activeSessionKey); } catch { /* ignore */ }
    }
  }

  function assignSessionFolder(id: string, folder: string) {
    const clean = folder.trim() || "Generale";
    createProject(clean);
    setSessions(current => {
      const next = current.map(item => item.id === id ? { ...item, folder: clean } : item);
      saveSessions(next);
      return next;
    });
    if (id === sessionId) setActiveFolder(clean);
  }

  function addSessionTag(id: string, rawTag: string) {
    const tag = rawTag.trim().toLowerCase().replace(/^#+/, "");
    if (!tag) return;
    setSessions(current => {
      const next = current.map(item =>
        item.id === id && !item.tags.includes(tag) ? { ...item, tags: [...item.tags, tag] } : item
      );
      saveSessions(next);
      return next;
    });
  }

  function removeSessionTag(id: string, tag: string) {
    setSessions(current => {
      const next = current.map(item =>
        item.id === id ? { ...item, tags: item.tags.filter(t0 => t0 !== tag) } : item
      );
      saveSessions(next);
      return next;
    });
  }

  async function exportLastAsPdf(): Promise<SavedArtifact | null> {
    if (!nativeChat || project?.source.kind !== "folder") return null;
    const lastAssistant = [...messages].reverse().find(m => m.role === "assistant")?.content.trim();
    if (!lastAssistant) return null;
    const path = slugFilename(lastAssistant, "pdf");
    const saved = await invoke<SavedArtifact>("project_export_pdf", {
      source: project.source,
      path,
      title: extractTitle(lastAssistant, path.replace(/\.pdf$/i, "")),
      content: lastAssistant,
    });
    setSavedArtifacts([saved]);
    const refreshed = await invoke<ProjectSnapshot>("project_snapshot", { source: project.source });
    setProject(curr => curr && curr.source.location === project.source.location ? { ...curr, snapshot: refreshed } : curr);
    return saved;
  }

  async function openSavedFile(path: string) {
    if (!nativeChat || project?.source.kind !== "folder") return;
    await invoke("project_open_file", { source: project.source, path });
  }

  async function revealInExplorer(source?: ProjectSource | null, path?: string) {
    const target = source ?? project?.source;
    if (!nativeChat || !target || target.kind !== "folder") return;
    await invoke("project_reveal_in_explorer", { source: target, path: path ?? null });
  }

  async function runFolderPython(code: string): Promise<ScriptResult> {
    if (!nativeChat || project?.source.kind !== "folder") throw new Error("invalid_directory");
    const result = await invoke<ScriptResult>("project_run_python", { source: project.source, code });
    const refreshed = await invoke<ProjectSnapshot>("project_snapshot", { source: project.source });
    setProject(curr => curr && curr.source.location === project.source.location ? { ...curr, snapshot: refreshed } : curr);
    return result;
  }

  async function runComputerAction(action: ComputerAction): Promise<ComputerActionResult> {
    if (!nativeChat) throw new Error("Desktop required");
    const res = await invoke<ComputerActionResult>("computer_execute", { action });
    setComputerResults(curr => [res, ...curr.filter(item => !(item.action === res.action && item.target === res.target))].slice(0, 4));
    return res;
  }

  return {
    catalog, model, speed: model ? speedFor(model) : null, speedFor, visionFor, select, scanning,
    scanError, scan, messages, pending, phase, send, stop, reset, error, stopped, metrics, visualBlocked,
    files, attach, fileIssue, removeFile: (index: number) => { setFiles(current => current.filter((_, position) => position !== index)); setFileIssue(""); },
    context, addContext, removeContext: (label: string) => setContext(current => current.filter(entry => entry.label !== label)),
    project, chooseProject, blender, setBlender, external, bindRuntime, runtimeReady,
    sessions, projects, sessionId, activeFolder, openSession, archiveSession, deleteSession,
    createProject, deleteProject, projectColor, setProjectColor, assignSessionFolder, addSessionTag, removeSessionTag,
    backends, backend, setBackend, contextSize, setContextSize, contextStrategy, setContextStrategy,
    contextUsage, idleUnloadMinutes, setIdleUnloadMinutes, runtimeStatus, unloadModel, liveTrace,
    savedArtifacts, exportLastAsPdf, openSavedFile, revealInExplorer, runFolderPython,
    computerResults, pendingPcCommand, runComputerAction, computerUseEnabled, setComputerUseEnabled,
    egmEnabled, setEgmEnabled, egmPasses, setEgmPasses,
    agentReasoning, setAgentReasoning, agentReasoningAvailable: supportsAgentReasoning(backend, !!selectedCloudModel, !!external),
    memoryEngine, setMemoryEngine, memoryTokenBudget, setMemoryTokenBudget, memoryProjectKey,
    lastMemoryBundle, liveGraphEvent, memoryInspectState, memoryOverviewState, memoryBusy,
    consolidateMemory, refreshMemoryState, mutateGraphEntity, saveMemoryNote,
    cloudModels, selectedCloudModel, refreshCloudModels,
    agentSteps, openHeadlessBlender,
    pendingApproval, decideApproval, spillAlert, applyRecommendedCtx, dismissSpillAlert: () => setSpillAlert(null),
  };
}

export type LocalChatState = ReturnType<typeof useChat>;
