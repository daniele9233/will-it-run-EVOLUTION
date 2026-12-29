import { Channel, invoke, isTauri } from "@tauri-apps/api/core";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { idle, type Activity, type Phase } from "./activity";
import { questionOf, type ApprovalDecision } from "./approval";
import { t } from "./i18n";
import { MAX_ATTACHMENTS, prepareAttachments, saveAttachments, validAttachment, visualKind } from "./chat-attachments";
import {
  checkVramSpill,
  cancelAgentTurn,
  discardAgentWork,
  findUnfinishedWork,
  importWorkspaceSkills,
  getCloudStatus,
  isCloudModelId,
  openBlenderScene,
  parseCloudModelId,
  pollAgentProgress,
  recordMeasuredBenchmark,
  runAgentTurn,
  sayToAgent,
  toolServers as listToolServers,
  type AgentRunResponse,
  type AgentStepTrace,
  type AgentProgress,
  type CloudModelSpec,
  type PendingApproval,
  type SpillCheckResult,
  type ChangedFile,
  type TodoItem,
  type ToolServer,
} from "./core";
import { chatsAreWritten, lostChats, onChatNotSaved, storedChats, writeChats } from "./chat-store";
import { MOST_LOOPS, rescued, wantsRepetition, type Again } from "./rescue";
import { engineNotice, readableError, type EngineHealth } from "./errors";
import {
  answersApproval, followedAnswer, forModel, onDisk, repaired, together, unfinishedRun, usesAttachments, withAdditions, withoutReply, withRun,
  type Message, type Queued,
} from "./chat-turns";
import {
  isChatWorkspace,
  newChatProject,
  memoryForget,
  memoryGraphState,
  memoryIngestBackground,
  memoryProjects,
  memoryRetrieve,
  sessionProjectKey,
  type GraphActivationEvent,
  type MemoryContextBundle,
  type MemoryProject,
} from "./memory";

export type BackendId = "llama.cpp" | "strata" | "basalt" | "qwen4_fast" | "mlx" | "vllm" | "exllamav2" | "ollama" | "external";
export const CONTEXT_SIZES = [8192, 16384, 32768, 65536, 131072] as const;
/** Prism chooses the largest window that stays fast on this computer. */
export const AUTO_CONTEXT = 0;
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
  expertCount?: number | null;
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
  /** Names of the files attached to this message. */
  attachments?: string[];
  /** What the person wrote while the answer was being prepared. */
  additions?: string[];
  /** Why this answer is not whole. */
  stopped?: "user" | "error" | "closed";
  /** Work of the agent that can still go on. */
  runId?: string;
  /** The run of the agent that gave this answer: the next message starts from what it did. */
  answerId?: string;
  /** Project files this answer created, changed or deleted, and where their old versions are. */
  changes?: { id: string; files: ChangedFile[] };
  todo?: TodoItem[];
  /** This answer is a plan: nothing was changed yet. */
  plan?: boolean;
  /** Times the model was put back on track, or started again, to get this answer. */
  rescued?: { loops: number; restarts: number };
}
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
  messages: Message[];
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
  /** Since the last sign of life of the model. */
  quietMs?: number;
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
  /** The model runs with its built-in acceleration. */
  mtp?: boolean;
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
  compacted: boolean;
}

type Update =
  | { type: "loading" | "generating" }
  | { type: "delta"; value: string }
  | { type: "metrics"; value: ChatMetrics }
  | { type: "token"; value: TokenEvent };

export interface ServerModel { id: string; vision: boolean }
export interface ExternalModel { url: string; model: string; vision: boolean; backend?: BackendId }
export const chatWorking = (phase: Phase | null) => phase === "loading" || phase === "generating";

const directoryKey = "prism.chat.modelsDirectory";
const rateKey = "prism.chat.decodeRates";
const activeSessionKey = "prism.chat.activeSession";
const projectsKey = "prism.chat.projects";
const folderColorsKey = "prism.chat.folderColors";
const ctxSizeKey = "prism.chat.contextSize";
const windowsKey = "prism.chat.autoWindows";
const idleUnloadKey = "prism.chat.idleUnload";
const backendKey = "prism.chat.backend";

export const DEFAULT_BACKENDS: BackendInfo[] = [
  { id: "llama.cpp", label: "llama.cpp (GGUF)", available: true, defaultUrl: "http://127.0.0.1:8080/v1", formats: ["gguf"] },
  { id: "strata", label: "Strata Engine", available: false, defaultUrl: "http://127.0.0.1:8080/v1", formats: ["strata", "gguf"] },
  { id: "basalt", label: "Basalt-RTX40 (CUDA)", available: false, defaultUrl: "http://127.0.0.1:8080/v1", formats: ["basalt"] },
  { id: "qwen4_fast", label: "qwen4_fast (CUDA)", available: false, defaultUrl: "http://127.0.0.1:8080/v1", formats: ["q4iq", "gguf"] },
  { id: "mlx", label: "MLX (Apple Silicon)", available: false, defaultUrl: "http://127.0.0.1:8080/v1", formats: ["mlx", "safetensors"] },
  { id: "vllm", label: "vLLM (OpenAI API)", available: false, defaultUrl: "http://127.0.0.1:8000/v1", formats: ["safetensors", "gptq", "awq", "gguf"] },
  { id: "exllamav2", label: "ExLlamaV2 / TabbyAPI", available: false, defaultUrl: "http://127.0.0.1:5000/v1", formats: ["exl2", "safetensors"] },
  { id: "ollama", label: "Ollama (Local API)", available: false, defaultUrl: "http://127.0.0.1:11434/v1", formats: ["gguf", "ollama"] },
  { id: "external", label: "OpenAI-compatible / Custom", available: true, defaultUrl: "http://127.0.0.1:8080/v1", formats: ["gguf", "strata", "basalt", "safetensors", "mlx", "exl2"] },
];

export function estimateTokens(text: string): number {
  if (!text) return 0;
  return Math.max(1, Math.ceil(text.length / 3.8));
}

/** The window each model got the last time Prism chose it, by file name. */
export type KnownWindows = Record<string, number>;

export function rememberWindow(known: KnownWindows, status: RuntimeStatus): KnownWindows {
  if (!status.loaded || !status.model || !status.ctxSize || status.requestedCtx !== AUTO_CONTEXT || known[status.model] === status.ctxSize) return known;
  return { ...known, [status.model]: status.ctxSize };
}

/** The sizes to choose from: automatic first, and also the current one when it is not a usual size. */
export function contextChoices(current: number): number[] {
  return [...new Set([AUTO_CONTEXT, ...CONTEXT_SIZES, current])].sort((a, b) => a - b);
}

export function startingContext(saved: string | null): number {
  const size = Number(saved);
  return size >= 8192 && size <= 262144 ? size : AUTO_CONTEXT;
}

/** Context the loaded model really has, or the requested one when the next turn will (re)load it. */
export function grantedContext(status: RuntimeStatus, requested: number, modelId: string | undefined, known: KnownWindows = {}): number {
  const stem = modelId?.split(/[\\/]/).pop()?.replace(/\.[^.]+$/, "");
  const sameLoad = status.loaded && !!stem && status.model === stem && status.requestedCtx === requested;
  if (requested === AUTO_CONTEXT) return (sameLoad && status.ctxSize) || known[stem ?? ""] || 32768;
  return sameLoad && status.ctxSize ? Math.min(requested, status.ctxSize) : requested;
}

export function formatContextLabel(tokens: number): string {
  if (tokens === AUTO_CONTEXT) return t("Automatic");
  if (tokens >= 1024) return `${Math.round(tokens / 1024)}K`;
  return String(tokens);
}

export function folderNameFromSource(source: ProjectSource | null, blenderUsed: boolean): string {
  if (source && !isChatWorkspace(source)) {
    if (source.kind === "github") return source.location;
    const parts = source.location.replace(/\\/g, "/").split("/").filter(Boolean);
    return parts.at(-1) ?? source.location;
  }
  if (blenderUsed) return "Blender";
  return "Generale";
}

/** The messages of a saved chat. What is not named here does not come back when Prism opens again. */
export function savedMessages(messages: unknown[]): StoredMessage[] {
  return messages
    .filter((msg): msg is StoredMessage =>
      !!msg && typeof msg === "object"
      && ((msg as StoredMessage).role === "user" || (msg as StoredMessage).role === "assistant")
      && typeof (msg as StoredMessage).content === "string")
    .map(({ role, content, scenePath, costUsd, visualReviewPasses, attachments, additions, stopped, runId, answerId, changes, todo, plan }): StoredMessage =>
      ({ role, content, scenePath, costUsd, visualReviewPasses, attachments, additions, stopped, runId, answerId, changes, todo, plan }));
}

function loadSessions(): ChatSession[] {
  const sessions = storedChats().filter((item): item is Record<string, unknown> =>
      !!item && typeof item === "object" && typeof (item as { id?: unknown }).id === "string"
      && typeof (item as { title?: unknown }).title === "string" && Array.isArray((item as { messages?: unknown }).messages)
    ).map(item => {
      const messages = savedMessages(item.messages as unknown[]);
      const rawProject = item.project as ProjectSource | null | undefined;
      const project = rawProject && (rawProject.kind === "folder" || rawProject.kind === "github") && typeof rawProject.location === "string"
        ? { kind: rawProject.kind, location: rawProject.location } : null;
      const blenderUsed = !!item.blenderUsed;
      const folder = typeof item.folder === "string" && item.folder.trim() && !(isChatWorkspace(project) && project!.location.endsWith(item.folder.trim()))
        ? item.folder.trim() : folderNameFromSource(project, blenderUsed);
      const tags = Array.isArray(item.tags)
        ? [...new Set(item.tags.filter((tag): tag is string => typeof tag === "string" && !!tag.trim()).map(tag => tag.trim().toLowerCase()))]
        : [];
      return {
        id: item.id as string,
        title: item.title as string,
        messages: repaired(messages),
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
    }).filter(item => item.messages.length > 0).sort((a, b) => b.updatedAt - a.updatedAt);
  chatsAreWritten(sessions);
  return sessions;
}

function saveSessions(sessions: ChatSession[]) {
  void writeChats(sessions, session => ({ ...session, messages: onDisk(session.messages) }));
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
  try { localStorage.setItem(projectsKey, JSON.stringify(projects)); } catch { /* ignore */ }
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

function loadBackend(): BackendId {
  try {
    const value = localStorage.getItem(backendKey);
    if (value === "llama.cpp" || value === "strata" || value === "basalt" || value === "qwen4_fast" || value === "mlx" || value === "vllm" || value === "exllamav2" || value === "ollama" || value === "external") {
      return value;
    }
  } catch { /* ignore */ }
  return "llama.cpp";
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

/** The tools and their rules take about 4K tokens: a smaller window would have no room left for the chat. */
export const MIN_TOOLS_WINDOW = 12_288;

/** Every local chat works with tools. Not with a window too small for them, nor when Blender is open and waits for code to run by hand. */
export function worksWithTools(chat: { cloud: boolean; window: number; blenderByHand: boolean }): boolean {
  return !chat.cloud && !chat.blenderByHand && chat.window >= MIN_TOOLS_WINDOW;
}

/** `everyday`: a chat without a project. It talks as the model does on its own, and shows its tokens live. */
export function managedAgentSpec(options: {
  modelId: string; modelsDir: string | undefined; ctxSize: number; backend: BackendId; reasoning: boolean; everyday?: boolean;
}): Record<string, unknown> {
  const agent = managedAgentBasics(options);
  return options.everyday ? { ...agent, temperature: 0.6, trace: true, enable_thinking: agent.enable_thinking || "auto" } : agent;
}

function managedAgentBasics(options: { modelId: string; modelsDir: string | undefined; ctxSize: number; backend: BackendId; reasoning: boolean }) {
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

const WRITE = "(?:crea(?:re|mi|lo|la)?|genera(?:re|mi)?|scriv(?:i|ere|imi)|prepara(?:re|mi)?|redig(?:i|ere)|compila(?:re)?|produ(?:ci|rre)|realizza(?:re)?|stend(?:i|ere)"
  + "|salva(?:re|lo|la|li|le|mi)?|esporta(?:re|lo|la)?|converti(?:re|lo|la)?|trasforma(?:re|lo|la)?|mett(?:i|ilo|ila|ere)"
  + "|write|create|make|generate|save|export|convert|produce|prepare|draft|turn|put)";
// "I would like a document" makes one, "I would like to read the document" does not.
const WISH = "(?:fai|fare|fammi|dammi|vorrei|voglio|mi serve|ho bisogno di|give me|i need|i want)(?!\\s+(?:capire|vedere|sapere|leggere|to)\\b)";
const FILE_KIND = "(?:file|documento|documenti|docx|csv|markdown|[\\w-]+\\.(?:md|txt|docx|csv|json|html|css|js|ts|py|sql|xml|ya?ml|svg|sh|ps1))";
// "A summary of the document" reads a file; "a document with the rules" makes one.
const FROM = "(?:d[aei]l(?:l[aeo])?|dell|dei|degli|di|da|questo|questa|quest|quel|quello|sul|sullo|sulla|of|from|this|that|the|about)\\b";
const MAKES_FILE = new RegExp(`\\b(?:${WRITE}|${WISH}\\s+(?:un|uno|due|tre|a|an|some))\\s+(?:(?!${FROM})\\S+\\s+){0,3}(?:${FILE_KIND}|(?:word\\s+)?document)\\b`, "i");
const AS_FILE = new RegExp(`\\b(?:${WRITE}|${WISH})\\b[^.!?\\n]{0,160}\\b(?:in|come|as|into|to)\\s+(?:(?:(?:un|uno|a|an|formato|format|word)\\s+){0,3}(?:${FILE_KIND}|document)|(?:formato\\s+|microsoft\\s+)?word)\\b`, "i");
const ASKS_HOW = /^\s*(?:come|cos['’]?[aè]?|che|perch[eé]|quando|qual[ei]?|spiega\w*|how|what|why|when|which|explain)\b/i;

/** Detect whether the message asks for files, so that a chat without a project gets a folder of its own to save them in. */
export function wantsFiles(message: string): boolean {
  const buildsSomething = /\b(?:crea(?:re)?|genera(?:re)?|realizza(?:re)?|sviluppa(?:re)?|costruisci|build|create|generate|implementa)\b/i.test(message)
    && /\b(?:browser|app|gioco|game|sito|website|file|progetto|script|pagina|html|blender)\b/i.test(message);
  return buildsSomething || (!ASKS_HOW.test(message) && (MAKES_FILE.test(message) || AS_FILE.test(message)));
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

/** What an answer leaves behind besides its words. */
const workOf = (resp: AgentRunResponse): Pick<StoredMessage, "changes" | "todo"> => ({
  changes: resp.changes?.length && resp.changes_id ? { id: resp.changes_id, files: resp.changes } : undefined,
  todo: resp.todo?.length ? resp.todo : undefined,
});

const readableFailure = (failure: unknown) => readableError(String(failure));

export function chatError(error: string) {
  switch (error) {
    case "disk_full": return t("The disk is full: this chat is not saved. Free some space before closing Prism.");
    case "invalid_directory": return t("Choose an existing folder with an absolute path.");
    case "invalid_model": return t("This model is no longer available. Scan the model folder again.");
    case "runtime_missing": return t("llama-server was not found. Configure a local runtime to chat.");
    case "runtime_timeout": return t("The model took too long to load.");
    case "model_needs_external": return t("This model needs its own runtime. Connect its local OpenAI-compatible server.");
    case "invalid_runtime_endpoint": return t("Enter a local HTTP server address such as http://127.0.0.1:8080/v1.");
    case "external_runtime_unreachable": return t("The model server did not return a model list.");
    case "invalid_messages": return t("The conversation is too long. Start a new chat or shorten the message.");
    case "work_unavailable": return t("This work can no longer go on. Write the request again.");
    case "chat_busy": return t("A response is already in progress.");
    case "model_stuck": return t("The model stopped giving signs of life. Prism closed it: write «continue» and it starts again.");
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
    default: return readableError(error);
  }
}

type AgentMessage = Parameters<typeof runAgentTurn>[0]["messages"][number];

/** A question, with the chat before it, and what its answer depends on. */
interface Turn {
  conversation: Message[];
  message: string;
  source: ProjectSource | null;
  /** Where a chat without a project keeps the files it makes. Nobody sees it until there are some. */
  ownFolder?: ProjectSource | null;
  modelId: string;
  modelName: string;
  isCloud: boolean;
  startedAt: number;
  summary?: string;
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
  const [error, setError] = useState(() => lostChats() ? t("{n} saved chats could not be read: their files are damaged.", { n: lostChats() }) : "");
  const [metrics, setMetrics] = useState<ChatMetrics | null>(null);
  const [activity, setActivity] = useState<Activity>(idle);
  const [startedAt, setStartedAt] = useState(0);
  const rescues = useRef({ loops: 0, restarts: 0 });
  const wasRescued = () => rescues.current.loops || rescues.current.restarts ? { ...rescues.current } : undefined;
  const [rates, setRates] = useState(savedRates);
  const [files, setFiles] = useState<File[]>([]);
  const [fileIssue, setFileIssue] = useState("");
  const [context, setContext] = useState<{ label: string; text: string }[]>([]);
  const [project, setProject] = useState<Project | null>(null);
  const [blender, setBlender] = useState<string | null>(null);
  const [externalModels, setExternalModels] = useState<Record<string, ExternalModel | undefined>>({});
  const [contextSize, setContextSizeState] = useState<number>(() => {
    try { return startingContext(localStorage.getItem(ctxSizeKey)); } catch { return AUTO_CONTEXT; }
  });
  const [windows, setWindows] = useState<KnownWindows>(() => {
    try { return JSON.parse(localStorage.getItem(windowsKey) ?? "{}") as KnownWindows ?? {}; } catch { return {}; }
  });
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
  const [agentReasoning, setAgentReasoningState] = useState<boolean>(() => {
    try { return localStorage.getItem("prism.agent.reasoning") === "1"; } catch { return false; }
  });
  function setAgentReasoning(next: boolean) {
    setAgentReasoningState(next);
    try { localStorage.setItem("prism.agent.reasoning", next ? "1" : "0"); } catch { /* ignore */ }
  }
  const [lastMemoryBundle, setLastMemoryBundle] = useState<MemoryContextBundle | null>(null);
  const [liveGraphEvent, setLiveGraphEvent] = useState<GraphActivationEvent | null>(null);
  const [graphProjectKey, setGraphProjectKey] = useState("default");
  const [rememberedProjects, setRememberedProjects] = useState<MemoryProject[] | null>(null);
  const memoryRefresh = useRef(0);
  const backfilledSessionsRef = useRef<Set<string>>(new Set());

  // --- Cloud models and workspace agent ---
  const [cloudModels, setCloudModels] = useState<CloudModelSpec[]>([]);
  const [agentSteps, setAgentSteps] = useState<AgentProgress["steps"]>([]);
  const [todo, setTodo] = useState<TodoItem[]>([]);
  const [planFirst, setPlanFirst] = useState(false);
  const agentRun = useRef<string | null>(null);
  const stopRequested = useRef(false);
  const queue = useRef<Queued[]>([]);
  const [queued, setQueued] = useState<Queued[]>([]);
  const [held, setHeld] = useState(false);
  const said = useRef<string[]>([]);
  const [unheard, setUnheard] = useState(0);
  const [toolServers, setToolServers] = useState<ToolServer[]>([]);
  const [pendingApproval, setPendingApproval] = useState<{
    runId: string;
    approval: PendingApproval;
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
  const managedEngine = model?.recommendedBackend === "strata" || model?.recommendedBackend === "basalt" || model?.recommendedBackend === "qwen4_fast";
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

  const grantedCtx = external || selectedCloudModel ? contextSize || 131072 : grantedContext(runtimeStatus, contextSize, model?.id, windows);
  const maxModelCtx = model?.maxContext && model.maxContext >= 4096 ? model.maxContext : grantedCtx;
  const effectiveLimit = external ? Math.min(contextSize, 32768) : Math.min(grantedCtx, maxModelCtx);

  const contextUsage: ContextUsage = useMemo(() => {
    let system = project?.source.kind === "folder" ? 310 : 150;
    if (blender !== null) system += 260;
    if (project) system += estimateTokens(describeProject(project));
    const history = forModel(messages).reduce((sum, msg) => sum + estimateTokens(msg.content) + 8, 0)
      + (pending ? estimateTokens(pending.answer) + 4 : 0);
    const attachments = context.reduce((sum, item) => sum + estimateTokens(item.text) + 12, 0)
      + files.reduce((sum, file) => sum + (visualKind(file) ? 256 : Math.min(2000, Math.ceil(file.size / 4))), 0);
    const estTotal = system + history + attachments;
    const total = metrics?.promptTokens && metrics.promptTokens > estTotal ? metrics.promptTokens : estTotal;
    if (total > estTotal) system += total - estTotal;
    return { system, history, attachments, total, limit: effectiveLimit, compacted: lastCompacted };
  }, [blender, project, messages, pending, context, files, metrics?.promptTokens, effectiveLimit, lastCompacted]);

  useEffect(() => { setWindows(known => rememberWindow(known, runtimeStatus)); }, [runtimeStatus]);
  useEffect(() => {
    try { localStorage.setItem(windowsKey, JSON.stringify(windows)); } catch { /* keep in memory */ }
  }, [windows]);

  /** The window of the model in memory right now, for a measured speed. */
  async function windowInUse(): Promise<number> {
    const status = nativeChat ? await invoke<RuntimeStatus>("chat_runtime_status").catch(() => null) : null;
    return status?.loaded && status.ctxSize ? status.ctxSize : grantedCtx;
  }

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

  const refreshToolServers = useCallback(async () => {
    setToolServers(await listToolServers().catch(() => []));
  }, []);

  useEffect(() => onChatNotSaved(setError), []);

  useEffect(() => {
    if (!nativeChat) return;
    void invoke<EngineHealth>("memory_status").then(engineNotice, readableFailure).then(notice => {
      if (notice) setError(current => current || notice);
    });
  }, []);

  const opened = useRef(sessionId);
  useEffect(() => { opened.current = sessionId; }, [sessionId]);

  /** Work the agent did not finish in this chat, also before a restart: it can go on, or get the answer it waits for. */
  const restoreWork = useCallback(async (id: string) => {
    const work = nativeChat ? await findUnfinishedWork(id).catch(() => undefined) : undefined;
    if (!work || opened.current !== id || active.current) return;
    setMessages(current => withRun(current, work.run_id));
    if (work.state === "waiting" && work.approval) setPendingApproval({ runId: work.run_id, approval: work.approval });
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

  function setBackend(next: BackendId) {
    setBackendState(next);
    try { localStorage.setItem(backendKey, next); } catch { /* ignore */ }
  }

  const memoryProjectKey = useMemo(() => sessionProjectKey({
    folder: activeFolder.trim().replace(/^Generale$/, "") || (blender !== null ? "Blender" : ""),
    project: project?.source ?? sessions.find(session => session.id === sessionId)?.project ?? null,
  }, projects), [project, activeFolder, blender, sessions, sessionId, projects]);

  const refreshMemoryState = useCallback(async (sid?: string, pkey?: string) => {
    if (!nativeChat) return;
    const request = ++memoryRefresh.current;
    let shownKey = pkey ?? memoryProjectKey;
    const [current, memory] = await Promise.all([
      memoryGraphState(sid ?? sessionId, shownKey),
      memoryProjects(),
    ]);
    let graph = current;
    const latest = memory?.projects[0];
    if (!graph?.nodes.length && shownKey === "default" && latest) {
      // A chat that knows nothing yet: show the project used last, under its own name.
      shownKey = latest.project_key;
      graph = await memoryGraphState(latest.scope_id, shownKey);
    }
    if (request !== memoryRefresh.current) return; // a newer request is already on its way
    if (memory) setRememberedProjects(memory.projects);
    setGraphProjectKey(shownKey);
    // The same graph keeps the same object, so the map does not jump while someone is looking at it.
    setLiveGraphEvent(previous => JSON.stringify(previous) === JSON.stringify(graph) ? previous : graph);
  }, [sessionId, memoryProjectKey]);

  /** The only thing a person can do to the memory: make Prism forget one project. */
  async function forgetProject(scopeId: string) {
    await memoryForget(scopeId);
    setLastMemoryBundle(null);
    await refreshMemoryState();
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
    setLastCompacted(false);
    setSavedArtifacts([]);
    setComputerResults([]);
    setPendingPcCommand("");
    setLastMemoryBundle(null);
    setLiveGraphEvent(null);
    setPendingApproval(null);
    setSpillAlert(null);
    setLiveTrace(prev => ({ prompt: "", seq: prev.seq + 1, events: [], lastAt: 0 }));
    if (typeof folderOverride === "string") setActiveFolder(folderOverride);
    setProject(newChatProject);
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
  }

  function attach(incoming: FileList | File[]) {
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
      if (nativeChat) {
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
      void refreshToolServers();
      void restoreWork(initial.current!.sessionId);
      // The chat reopened at startup works on its project again, as if it had just been picked from the list.
      const source = initial.current?.sessions.find(session => session.id === initial.current?.sessionId)?.project;
      if (source) {
        void invoke<ProjectSnapshot>("project_snapshot", { source })
          .then(snapshot => setProject(current => current ?? { source, snapshot }))
          .catch(() => undefined);
      }
      // Chats made before the memory existed are read once; what was forgotten stays forgotten.
      void (async () => {
        const memory = await memoryProjects();
        if (!memory) return;
        const known = new Set(memory.known_chats);
        const missing = sessions.filter(s => s.messages.length > 0 && !known.has(s.id) && !backfilledSessionsRef.current.has(s.id)).slice(0, 10);
        for (const s of missing) {
          backfilledSessionsRef.current.add(s.id);
          let tIdx = 1;
          for (const m of s.messages.slice(-12)) {
            await memoryIngestBackground({
              sessionId: s.id,
              projectKey: sessionProjectKey(s, projects),
              turnId: tIdx,
              role: m.role,
              content: m.content,
              background: true,
            });
            if (m.role === "assistant") tIdx++;
          }
        }
        await refreshMemoryState();
      })();
    }
  }, [open, scan, idleUnloadMinutes, refreshRuntimeStatus, refreshCloudModels, refreshToolServers, restoreWork, sessions, projects, refreshMemoryState]);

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
          ctx_size: status.ctxSize ?? grantedCtx,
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
      if (step.status === "executed" && step.saved_file && ["write_file", "edit_file", "export_pdf", "export_docx", "export_xlsx"].includes(step.tool)) {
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

  function newTurn(conversation: Message[], source: ProjectSource | null): Turn {
    return {
      conversation, source, message: conversation.at(-1)?.content ?? "", modelName: model?.name ?? "", modelId: selected,
      isCloud: !!selectedCloudModel, startedAt: performance.now(),
    };
  }

  /** Keep the chat as it stands now: on screen, in the list and on disk. */
  function keepChat(next: Message[], turn: Turn) {
    setMessages(next);
    const now = Date.now();
    setSessions(current => {
      const existing = current.find(item => item.id === sessionId);
      const source = turn.source ?? existing?.project ?? null;
      const blenderUsed = blender !== null || next.some(message => !!message.scenePath) || !!existing?.blenderUsed;
      const entry: ChatSession = {
        id: sessionId,
        title: sessionTitle(next),
        messages: next,
        modelId: turn.modelId,
        modelName: turn.modelName,
        project: source,
        folder: existing?.folder && existing.folder !== "Generale" ? existing.folder : activeFolder || folderNameFromSource(source, blenderUsed),
        tags: existing?.tags ?? [],
        blenderUsed,
        summary: turn.summary ?? existing?.summary,
        createdAt: existing?.createdAt ?? now,
        updatedAt: now,
        archived: false,
      };
      const list = [entry, ...current.filter(item => item.id !== sessionId)];
      saveSessions(list);
      try { localStorage.setItem(activeSessionKey, sessionId); } catch { /* ignore */ }
      return list;
    });
  }

  const projectKeyOf = (source: ProjectSource | null) => source?.location ? `${source.kind}:${source.location}` : memoryProjectKey;

  /** What was said goes to the memory in the background: nobody waits for it. */
  function rememberTurn(turn: Turn, answer: string) {
    if (!nativeChat || !answer) return;
    const turnId = Math.ceil(turn.conversation.length / 2);
    const projectKey = projectKeyOf(turn.source);
    const question = [turn.message, ...turn.conversation.at(-1)?.additions ?? []].join("\n\n");
    void (async () => {
      await memoryIngestBackground({ sessionId, projectKey, turnId, role: "user", content: question, background: false });
      await memoryIngestBackground({ sessionId, projectKey, turnId, role: "assistant", content: answer, background: true });
      await refreshMemoryState(sessionId, projectKey);
    })();
  }

  /** The answer is not whole: keep the question and what there is, tied to the work that can go on. */
  async function leaveUnfinished(turn: Turn, answer: string, why: "user" | "error", resp?: AgentRunResponse) {
    const steps = resp?.steps;
    const work = nativeChat ? await findUnfinishedWork(sessionId).catch(() => undefined) : undefined;
    keepChat([...turn.conversation, {
      role: "assistant", content: answer.trim(), stopped: why, runId: work?.run_id, agentSteps: steps?.length ? steps : undefined, ...resp && workOf(resp),
    }], turn);
    if (nativeChat && turn.source?.kind === "folder") void refreshProject(turn.source).catch(() => undefined);
  }

  /** A notice of the system, only when Prism is not the window in use. */
  function announce(title: string, body: string) {
    if (nativeChat) void invoke("app_notify", { title, body: body.replace(/\s+/g, " ").trim().slice(0, 180) }).catch(() => undefined);
  }

  function completeAgentTurn(turn: Turn, resp: AgentRunResponse, plan?: boolean) {
    const rawAnswer = (resp.answer || "").trim();
    const cleanedAnswer = rawAnswer.replace(/<!--\s*SAVE_PDF:\s*[^\r\n>]+?\s*-->/gi, "").trim();
    const finalText = cleanedAnswer || (resp.steps.length ? "✓ Operazione completata." : "");
    keepChat([...turn.conversation, {
      role: "assistant",
      content: finalText,
      agentSteps: resp.steps.length ? resp.steps : undefined,
      ...workOf(resp),
      answerId: resp.run_id || undefined,
      plan: plan || undefined,
      rescued: wasRescued(),
      previewDataUrl: resp.preview_data_url ?? undefined,
      scenePath: resp.scene_path ?? undefined,
      costUsd: resp.cost_usd > 0 ? resp.cost_usd : undefined,
      visualReviewPasses: resp.visual_review_passes > 0 ? resp.visual_review_passes : undefined,
    }], turn);
    setMetrics({
      tokens: resp.completion_tokens || null,
      promptTokens: resp.context_tokens || null,
      decode: resp.decode_tps,
      prefillMs: resp.prefill_ms ?? null,
      prefillProgress: 1,
      ttftMs: resp.ttft_ms ?? null,
      elapsedMs: Math.max(1, performance.now() - turn.startedAt),
      ctxSize: grantedCtx,
    });
    if (turn.source?.kind === "folder") {
      const folderSource = turn.source;
      const alreadyHasPdf = resp.steps.some(
        step => step.status === "executed" && !!step.saved_file?.toLowerCase().endsWith(".pdf"),
      );
      const pdfFallback = !alreadyHasPdf && rawAnswer
        ? parseSaveDirectives(turn.message, rawAnswer).directives.find(d => d.kind === "pdf")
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
            await refreshProject(folderSource);
          } catch (saveErr) {
            setError(String(saveErr));
          }
        })();
      } else {
        void refreshProject(folderSource).catch(() => undefined);
      }
    }
    if (!turn.isCloud && resp.decode_tps && resp.completion_tokens >= 16) {
      const speed = resp.decode_tps;
      if (model?.id === turn.modelId && Number.isFinite(speed) && speed > 0) {
        setRates(current => {
          const next = { ...current, [keyFor(model)]: speed };
          try { localStorage.setItem(rateKey, JSON.stringify(next)); } catch { /* keep in memory */ }
          return next;
        });
      }
      void windowInUse().then(ctx_size => recordMeasuredBenchmark({
        model_id: turn.modelId, model_name: turn.modelName, measured_tps: speed,
        ttft_ms: resp.ttft_ms ?? null, prompt_tokens: resp.prompt_tokens, output_tokens: resp.completion_tokens,
        ctx_size, engine: external?.backend ?? backend, source: "chat",
      }));
    }
    rememberTurn(turn, finalText);
    if (!turn.isCloud && resp.completion_tokens > 0) {
      void runPostTurnSpillWatchdog(turn.modelId);
    }
  }

  async function refreshProject(source: ProjectSource) {
    const refreshed = await invoke<ProjectSnapshot>("project_snapshot", { source });
    setProject(curr => curr?.source.location === source.location ? { ...curr, snapshot: refreshed } : curr);
  }

  function changeQueue(change: (current: Queued[]) => Queued[]) {
    queue.current = change(queue.current);
    setQueued(queue.current);
  }

  /** Hand the agent what was written meanwhile. Files wait for the next turn, and so does what was written after them. */
  async function deliver(runId: string) {
    while (queue.current.length && !queue.current[0]!.files.length) {
      const item = queue.current[0]!;
      if (!(await sayToAgent(runId, item.text))) return;
      changeQueue(current => current.filter(entry => entry !== item));
      said.current.push(item.text);
      setMessages(current => withAdditions(current, [item.text]));
    }
  }

  async function withAgentProgress(runId: string, turn: Turn, run: () => Promise<AgentRunResponse>) {
    agentRun.current = runId;
    said.current = [];
    const files = turn.source ?? turn.ownFolder ?? null;
    let traced = 0;
    let done = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function poll() {
      try {
        const progress = await pollAgentProgress(runId, turn.ownFolder ? traced : undefined);
        if (progress?.trace?.length) {
          const tokens = progress.trace;
          traced = progress.traced ?? traced + tokens.length;
          setLiveTrace(prev => ({ ...prev, events: [...prev.events, ...tokens].slice(-241), lastAt: performance.now() }));
        }
        if (progress && !done) {
          if (stopRequested.current) {
            await cancelAgentTurn(runId);
          } else {
            await deliver(runId);
            setPhase(current => current === "stopping" ? current : "generating");
            const answer = progress.text.replace(/<think>[\s\S]*?(?:<\/think>|$)/gi, "").trim();
            setPending({ prompt: turn.message, answer });
            setActivity(current => ({
              ...current, stage: progress.stage ?? "", tool: progress.tool ?? "", target: progress.target ?? "", read: progress.read ?? null,
              quiet: progress.quiet ?? null, heardAt: performance.now(), steps: progress.steps.length, loops: progress.loops ?? 0,
            }));
            setUnheard(Math.max(0, said.current.length - (progress.heard ?? 0)));
            setAgentSteps(progress.steps);
            setTodo(progress.todo ?? []);
            showAgentFiles(progress.steps, files);
            setMetrics(previous => ({
              tokens: progress.tokens, decode: progress.decode ?? previous?.decode ?? null,
              prefillMs: null, prefillProgress: null, ttftMs: null,
              elapsedMs: performance.now() - turn.startedAt, ctxSize: grantedCtx,
            }));
          }
        }
      } catch { /* The main request reports errors. */ }
      if (!done) timer = setTimeout(() => void poll(), 350);
    }
    timer = setTimeout(() => void poll(), 200);
    try {
      const result = await run();
      showAgentFiles(result.steps, files);
      return result;
    }
    finally {
      done = true;
      if (timer !== undefined) clearTimeout(timer);
      agentRun.current = null;
      setAgentSteps([]);
      setTodo([]);
      setUnheard(0);
    }
  }

  function agentModelSpec(everyday: boolean): Record<string, unknown> {
    if (selectedCloudModel) {
      const parsedCloud = parseCloudModelId(selectedCloudModel.key);
      if (!parsedCloud) throw new Error("Modello cloud non valido.");
      return { mode: "cloud", cloud_model: selectedCloudModel.key, provider: parsedCloud.provider, model_id: parsedCloud.modelId };
    }
    if (external) return { mode: "local", endpoint: external.url, token: "", model: external.model };
    return managedAgentSpec({
      modelId: selected, modelsDir: catalog?.directory, ctxSize: contextSize, backend, reasoning: agentReasoning, everyday,
    });
  }

  /** Let the agent answer. With `run` it goes on with unfinished work; without messages it goes on exactly from where it was. */
  async function agentTurn(id: string, turn: Turn, request: {
    messages: AgentMessage[];
    workspace: string | null;
    tools: boolean;
    blender?: boolean;
    computer?: boolean;
    needsVision?: boolean;
    run?: string;
    decision?: ApprovalDecision;
    comment?: string;
    plan?: boolean;
    follows?: string;
    newer?: number;
  }) {
    const sees = !!model && visionFor(model);
    const earlier = request.run ? await findUnfinishedWork(sessionId) : undefined;
    const goesOn = !!earlier && earlier.run_id === request.run;
    if (!goesOn && !request.messages.length) throw new Error("work_unavailable");
    setPhase(selectedCloudModel || external ? "generating" : "loading");
    const everyday = turn.source?.kind !== "folder" || isChatWorkspace(turn.source);
    const spec = agentModelSpec(everyday);
    const body: Parameters<typeof runAgentTurn>[0] = {
      session_id: sessionId,
      project_key: projectKeyOf(turn.source),
      messages: request.messages,
      workspace: request.workspace ?? (goesOn ? earlier.workspace : null),
      model_spec: { ...spec, max_tokens: 8192 },
      enable_tools: request.tools,
      include_blender: !!request.blender,
      include_computer_use: !!request.computer,
      visual_review: false,
      vision_capable: sees,
      needs_vision: sees && (!!request.needsVision || (goesOn && earlier.has_images)),
      progress_id: id,
      continue_run: goesOn ? earlier.run_id : undefined,
      decision: goesOn ? request.decision : undefined,
      comment: goesOn ? request.comment : undefined,
      plan: request.plan,
      follows: request.follows,
      newer: request.newer,
    };
    const ownFolder = everyday && body.workspace ? { kind: "folder" as const, location: body.workspace } : null;
    turn = { ...turn, ownFolder };
    const freed = async (reply: AgentRunResponse) => {
      // A model that is switched on but frozen would only be found again, still frozen.
      if (reply.model_stuck && spec.mode === "managed") await invoke("chat_unload").catch(() => undefined);
      return reply;
    };
    let resp = await freed(await withAgentProgress(id, turn, () => runAgentTurn(body)));
    let told = said.current;
    if (resp.status === "error" && resp.model_lost && spec.mode === "managed" && !stopRequested.current) {
      // The model's server closed in the middle of the work: start it again and go on from the last step, once.
      const again = crypto.randomUUID();
      setPhase("loading");
      rescues.current.restarts++;
      setActivity({ ...idle(), ...rescues.current });
      resp = await freed(await withAgentProgress(again, { ...turn, conversation: withAdditions(turn.conversation, told) }, () => runAgentTurn({
        ...body, messages: [], progress_id: again, continue_run: resp.run_id, decision: undefined, comment: undefined,
      })));
      told = [...told, ...said.current];
    }
    rescues.current.loops += resp.loops ?? 0;
    const late = resp.unread ?? [];
    const asked = { ...turn, conversation: withAdditions(turn.conversation, told.slice(0, told.length - late.length)) };
    if (late.length) changeQueue(current => [...late.map(text => ({ id: crypto.randomUUID(), text, files: [] })), ...current]);
    if (resp.status === "approval_required" && resp.pending_approval) {
      keepChat(asked.conversation, asked);
      setPendingApproval({ runId: resp.run_id, approval: resp.pending_approval });
      if (nativeChat && asked.source?.kind === "folder") void refreshProject(asked.source).catch(() => undefined);
      announce(t("Prism is waiting for your answer"), resp.pending_approval.reason);
    } else if (resp.status === "cancelled") {
      await leaveUnfinished(asked, resp.answer, "user", resp);
    } else if (resp.status === "error") {
      setError(resp.error || "Errore agente.");
      await leaveUnfinished(asked, resp.answer, "error", resp);
      announce(t("The work stopped because of an error"), resp.error || turn.message);
    } else {
      completeAgentTurn(asked, resp, request.plan);
      if (ownFolder && !turn.source && (resp.changes?.length || resp.steps.some(step => step.saved_file))) await showOwnFolder(ownFolder);
      announce(t("Prism has finished"), resp.answer || turn.message);
    }
  }

  /** A chat that now has files of its own shows them, like any project. */
  async function showOwnFolder(source: ProjectSource) {
    const snapshot = await invoke<ProjectSnapshot>("project_snapshot", { source });
    setProject(current => current ?? { source, snapshot });
    setSessions(current => {
      const next = current.map(item => item.id === sessionId && !item.project ? { ...item, project: source } : item);
      saveSessions(next);
      return next;
    });
  }

  function begin(message: string, first: Phase): string {
    const id = crypto.randomUUID();
    active.current = id;
    stopRequested.current = false;
    setPending({ prompt: message, answer: "" });
    setPhase(first);
    setStartedAt(performance.now());
    setActivity(idle());
    rescues.current = { loops: 0, restarts: 0 };
    setMetrics(null);
    setError("");
    setLastCompacted(false);
    setSavedArtifacts([]);
    setComputerResults([]);
    setPendingPcCommand("");
    setPendingApproval(null);
    return id;
  }

  function end() {
    active.current = null;
    setPending(null);
    setPhase(null);
    void refreshRuntimeStatus();
  }

  /** Go on with work that was stopped, cut by a restart, or that waits for an answer. */
  async function continueWork(runId: string, decision?: ApprovalDecision, comment = "", shown = comment): Promise<void> {
    if (active.current || !model || !runtimeReady) return;
    const before = messages;
    const turn = newTurn(withAdditions(withoutReply(messages), shown ? [shown] : []), project?.source ?? null);
    const id = begin(turn.message, "starting");
    setMessages(turn.conversation);
    try {
      await agentTurn(id, turn, { messages: [], workspace: null, tools: true, run: runId, decision, comment });
    } catch (failure) {
      if (!stopRequested.current) setError(failure instanceof Error ? failure.message : String(failure));
      setMessages(before);
    } finally {
      end();
    }
    void restoreWork(sessionId);
  }

  function decideApproval(decision: ApprovalDecision, comment = ""): Promise<void> {
    if (!pendingApproval) return Promise.resolve();
    const question = questionOf(pendingApproval.approval)?.question;
    return continueWork(pendingApproval.runId, decision, comment, question && comment ? `${question} → ${comment}` : comment);
  }

  /** Send a message. While Prism works it goes to the agent, or waits for its turn. False when it stays in the draft. */
  async function send(prompt: string, options: { traceTokens?: boolean; files?: File[]; plan?: boolean; again?: { history: Message[]; message: Message } } = {}): Promise<boolean> {
    const text = prompt.trim();
    const { again } = options;
    const attached = again ? again.message.files ?? [] : options.files ?? files;
    if (active.current) {
      if (!text && !attached.length) return false;
      changeQueue(current => [...current, { id: crypto.randomUUID(), text, files: attached }]);
      setFiles([]);
      setFileIssue("");
      return true;
    }
    if (pendingApproval && text && !again) {
      const question = !!questionOf(pendingApproval.approval);
      const decision = question ? "approved" : answersApproval(text);
      void decideApproval(decision, question || decision === "denied" ? text : "");
      return true;
    }
    const notes = again ? [] : context;
    if ((!text && !attached.length && !notes.length && !project) || (!catalog && !selectedCloudModel) || !runtimeReady || !model
      || (!visionFor(model) && attached.some(visualKind))) return false;
    const message = text || (project && !attached.length && !notes.length ? t("Describe the selected project.") : t("Describe the attached files."));
    const history = again?.history ?? messages;
    const run = again ? undefined : unfinishedRun(messages);
    const skillLink = /\b(?:skills?|SKILL\.md)\b/i.test(message) && /\b(?:installa(?:re)?|usa(?:re)?|importa(?:re)?|install|use|import)\b/i.test(message)
      ? /https:\/\/github\.com\/[a-z0-9_-][a-z0-9_.-]*\/[a-z0-9_-][a-z0-9_.-]*/i.exec(message)
      : null;
    const skillUrl = skillLink?.[0].replace(/\.+$/, "");
    const skillSetupOnly = skillLink !== null
      && /^\s*(?:usa|use|installa|install|importa|import)\s+(?:(?:questa|queste|la|le|this|these|the)\s+)?(?:skills?|SKILL\.md)\s*[:-]?\s*$/i.test(message.slice(0, skillLink.index))
      && /^\s*[.!?]?\s*$/.test(message.slice(skillLink.index + skillLink[0].length));
    const worksOnFiles = attached.length > 0 && usesAttachments(message);
    const plan = options.plan ?? planFirst;
    const needsFolder = plan || !!skillUrl || wantsFiles(message) || wantsPdfDocument(message) || worksOnFiles;
    const externalTools = toolServers.some(server => server.enabled);
    const wantsBob = /\bbob 3d\b|\b(?:usa|use|con|with)\s+bob\b|\.pipe\b/i.test(message);
    const includeBlender = wantsBlenderTools(message, !!history.at(-1)?.scenePath);
    const wantsCU = wantsComputerUseTools(message);
    let turnProject = project;
    let answer = "";
    let turn: Turn | null = null;

    const id = begin(message, attached.length || project || blender !== null ? "preparing" : "starting");
    const question: Message = {
      role: "user", content: message, files: attached,
      attachments: again ? again.message.attachments : attached.length ? attached.map(file => file.name) : undefined,
    };
    setMessages([...history, question]);
    if (!again) { setFiles([]); setFileIssue(""); }
    setLiveTrace(prev => ({ prompt: message, seq: prev.seq + 1, events: [], lastAt: performance.now() }));
    const goOn = () => { if (stopRequested.current) throw new Error("stopped"); };

    try {
      if (again && nativeChat) await discardAgentWork(sessionId).catch(() => undefined);
      const prepared = await prepareAttachments(attached);
      goOn();
      if (nativeChat && ((needsFolder && turnProject?.source.kind !== "folder") || (externalTools && !turnProject))) {
        const location = await invoke<string>("project_workspace", { session: sessionId });
        const source = { kind: "folder" as const, location };
        const snapshot = await invoke<ProjectSnapshot>("project_snapshot", { source });
        turnProject = { source, snapshot };
        setProject(turnProject);
      }
      const read = [...prepared.context];
      if (nativeChat && worksOnFiles && turnProject?.source.kind === "folder") {
        const copies = await saveAttachments(turnProject.source.location, attached);
        read.push(`[PRISM] I file allegati sono nel progetto, pronti da usare: ${copies.join(", ")}`);
      }
      if (again && !attached.length && question.attachments?.length) {
        read.push(`[PRISM] Questi allegati non si possono più rileggere: ${question.attachments.join(", ")}`);
      }
      const conversation = [...history, { ...question, images: prepared.images, sources: read.join("\n\n") || undefined }];
      turn = newTurn(conversation, turnProject?.source ?? null);
      keepChat(conversation, turn); // from here on the question is safe, whatever happens
      const sources = [...notes.map(entry => `--- ${entry.label} ---\n${entry.text}`), ...read];
      let projectInventory = "";
      if (turnProject) {
        if (skillUrl && turnProject.source.kind === "folder" && nativeChat) {
          setPending({ prompt: message, answer: t("Importing project skills…") });
          const imported = await importWorkspaceSkills(turnProject.source.location, skillUrl);
          const importedText = t("Imported {count} guides from {repo}.", { count: imported.count, repo: imported.repository });
          if (skillSetupOnly && !prepared.images.length && !sources.length) {
            completeAgentTurn(turn, {
              run_id: "", status: "completed", answer: `${importedText} ${t("Tell me what to build with these skills.")}`, steps: [], pending_approval: null,
              preview_data_url: null, scene_path: null, prompt_tokens: 0, completion_tokens: 0,
              decode_tps: null, cost_usd: 0, visual_review_passes: 0, error: null,
            });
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
      goOn();

      // Read-Path: Persistent Memory retrieval (non-blocking, KV-Cache Block 1 + Block 3)
      let memoryPinned = "";
      let memoryRetrieved = "";
      const turnId = Math.ceil(conversation.length / 2);
      const projectKey = projectKeyOf(turn.source);
      let memoryAnswered = false;
      if (nativeChat) {
        const memBundle = await memoryRetrieve({ sessionId, projectKey, query: message, currentTurnId: turnId });
        if (memBundle) {
          memoryAnswered = true;
          setLastMemoryBundle(memBundle);
          memoryPinned = [memBundle.core_memory_text, memBundle.task_state_text].filter(Boolean).join("\n\n");
          memoryRetrieved = memBundle.retrieved_memory_text;
        }
        // Saved right away, so nothing written in chat is ever lost.
        void memoryIngestBackground({ sessionId, projectKey, turnId, role: "user", content: message, background: false })
          .then(() => refreshMemoryState(sessionId, projectKey));
      }

      // Long-context management with Chunked Watermark Eviction (preserves KV-Cache prefix stability)
      const outputReserve = external ? 2048 : 4096;
      const memoryTokensEst = estimateTokens(memoryPinned) + estimateTokens(memoryRetrieved);
      const fixedTokens = estimateTokens(projectInventory) + sources.reduce((sum, s) => sum + estimateTokens(s), 0) + memoryTokensEst + (blender !== null ? 260 : 48);
      const historyBudget = Math.max(1024, grantedCtx - fixedTokens - outputReserve);
      const workingHistory = forModel(conversation);
      const everyday = nativeChat && worksWithTools({ cloud: !!selectedCloudModel, window: grantedCtx, blenderByHand: blender !== null && !includeBlender });
      const chosenFolder = turnProject?.source.kind === "folder" ? turnProject.source.location : null;
      const workspace = chosenFolder ?? (everyday ? await invoke<string>("project_workspace", { session: sessionId }) : null);
      const agentic = nativeChat && (!!selectedCloudModel || !!workspace || includeBlender || wantsCU || externalTools || !!run);
      // The agent still has the work of the messages before, and makes room by itself.
      const followed = agentic ? followedAnswer(workingHistory) : undefined;
      const historyToks = (list: Message[]) => list.reduce((sum, m) => sum + estimateTokens(m.content) + 8, 0);

      if (!followed && historyToks(workingHistory) > historyBudget && workingHistory.length > 1) {
        setLastCompacted(true);
        const dropped: Message[] = [];
        if (workingHistory.length > 4) {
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
        // The memory already holds what leaves the window; without it, a summary takes its place.
        if (!memoryAnswered && dropped.length > 0) {
          const rawTranscript = dropped.map(m => `${m.role === "user" ? "User" : "Assistant"}: ${m.content}`).join("\n\n");
          try {
            turn.summary = await invoke<string>("chat_summarize", { transcript: rawTranscript });
          } catch {
            turn.summary = fallbackSummarize(dropped);
          }
          if (turn.summary) {
            sources.unshift(`--- Earlier conversation summary ---\n${turn.summary}`);
          }
        }
      }
      goOn();

      let slots = visionFor(model) ? 8 : 0;
      const messagesForEngine = [...workingHistory].reverse().map(({ role, content, images: seen }) => {
        const images = seen?.slice(0, slots) ?? [];
        slots -= images.length;
        return { role, content, images };
      }).reverse();

      const projectContext = sources.join("\n\n").slice(0, 48000);
      if (agentic) {
        const agentMessages: AgentMessage[] = [];
        const liveBlender = includeBlender && !wantsBob
          ? "Blender MCP & Headless Blender are always active. For 3D modeling or scene edits, prefer calling `blender_execute` directly (it bridges live Blender MCP :9876 automatically when open, or renders Scene.blend headless on any PC) or provide a complete runnable `import bpy` script."
          : "";
        const bobMode = wantsBob ? "For this 3D task, read the Bob language with bob_spec, then build the scene with bob_eval." : "";
        const onGithub = turnProject?.source.kind === "github" && workspace
          ? `The files of the repository are not in the working folder. Read one with web_fetch: https://raw.githubusercontent.com/${turnProject.source.location}/HEAD/<path>` : "";
        const sysExtras = [projectInventory, onGithub, memoryPinned, liveBlender, bobMode].filter(Boolean).join("\n\n");
        if (sysExtras) {
          agentMessages.push({ role: "system", content: sysExtras });
        }
        const ephemeralPrefix = [memoryRetrieved, projectContext].filter(Boolean).join("\n\n");
        messagesForEngine.forEach((entry, idx) => {
          const isLast = idx + 1 === messagesForEngine.length && entry.role === "user";
          const content = isLast && ephemeralPrefix ? `${ephemeralPrefix}\n\n[USER_QUERY]\n${entry.content}` : entry.content;
          agentMessages.push({
            role: entry.role,
            content: entry.images.length ? [
              { type: "text", text: content },
              ...entry.images.map(url => ({ type: "image_url", image_url: { url } })),
            ] : content,
          });
        });
        await agentTurn(id, turn, {
          messages: agentMessages,
          workspace,
          tools: !!workspace || wantsCU || externalTools,
          blender: includeBlender,
          computer: wantsCU,
          needsVision: !!chosenFolder && messagesForEngine.some(entry => entry.role === "user" && wantsProjectImages(entry.content)),
          run,
          plan,
          ...followed,
        });
        return true;
      }

      let lastMetrics: ChatMetrics | null = null;
      const seen = (some: Partial<Activity>) => setActivity(current =>
        some.stage === current.stage && Object.keys(some).length === 1 ? current : { ...current, ...some, heardAt: performance.now() });
      const result = await rescued({
        send: (retry: Again | null, hear) => {
          setPhase(current => current === "stopping" ? current : "starting");
          const events = new Channel<Update>(update => {
            if (active.current !== id) return;
            if (update.type === "delta") {
              seen({ stage: "writing" });
              hear("text", update.value);
            } else if (update.type === "metrics") {
              lastMetrics = update.value;
              setMetrics(lastMetrics);
              seen({ read: lastMetrics.prefillProgress, quiet: (lastMetrics.quietMs ?? 0) / 1000 });
            } else if (update.type === "token") {
              const tok = update.value;
              if (tok.reasoning) {
                seen({ stage: "thinking" });
                hear("thought", tok.text);
              }
              setLiveTrace(prev => ({
                ...prev,
                events: [...prev.events.slice(-240), tok],
                lastAt: performance.now(),
              }));
            } else {
              setPhase(current => current === "stopping" ? current : update.type);
            }
          });
          return invoke<boolean>("chat_send", {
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
              traceTokens: !!options.traceTokens,
              external: external ? { url: external.url, model: external.model, vision: external.vision } : null,
              again: retry,
            },
            events,
          });
        },
        hangUp: () => void invoke("chat_stop", { id }).catch(() => undefined),
        show: text => {
          answer = text;
          setPending({ prompt: message, answer });
        },
        note: why => {
          rescues.current[why === "loop" ? "loops" : "restarts"]++;
          setActivity({ ...idle(), ...rescues.current });
        },
        patient: wantsRepetition(message),
        canRestart: !external,
        stopped: () => stopRequested.current,
      });
      const complete = result.complete;
      answer = result.answer;
      if (result.loops > MOST_LOOPS) {
        answer += `\n\n${t("I stopped: the model kept repeating itself, even after being put back on track. Write «continue», better with one more hint, or try another model.")}`;
      }
      recordChatSpeed(lastMetrics);
      if (!complete) {
        await leaveUnfinished(turn, answer, "user");
      } else if (!answer.trim()) {
        throw new Error("empty_response");
      } else {
        await completeChatTurn(turn, answer);
        if (performance.now() - turn.startedAt > 20_000) announce(t("Prism has finished"), answer);
        if (!selectedCloudModel) void runPostTurnSpillWatchdog(selected);
      }
    } catch (failure) {
      const halted = stopRequested.current;
      if (!halted) setError(failure instanceof Error ? failure.message : String(failure));
      if (!turn && !halted) {
        setMessages(messages);
        if (!again) setFiles(attached);
        return false;
      }
      await leaveUnfinished(turn ?? newTurn([...history, question], project?.source ?? null), answer, halted ? "user" : "error");
    } finally {
      end();
    }
    return true;
  }

  function recordChatSpeed(stats: ChatMetrics | null) {
    const measured = stats?.decode;
    if (!measured || !Number.isFinite(measured) || measured <= 0 || (stats.tokens ?? 0) < 16) return;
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
        ttft_ms: stats.ttftMs ?? null,
        prompt_tokens: stats.promptTokens ?? 0,
        output_tokens: stats.tokens ?? 0,
        ctx_size: stats.ctxSize ?? grantedCtx,
        engine: external?.backend ?? backend,
        source: "chat",
      });
    }
  }

  /** A whole answer of the plain chat: do what it asks of the PC and save the files it declares. */
  async function completeChatTurn(turn: Turn, answer: string) {
    const pcParsed = nativeChat ? parseComputerActions(answer) : { actions: [], cleanAnswer: answer };
    const pcActions = [...pcParsed.actions];
    if (nativeChat && !pcActions.length) {
      const inferred = inferSafeComputerAction(turn.message);
      if (inferred) pcActions.push(inferred);
    }
    const safePcActions = pcActions.filter(a => a.action !== "run_command");
    const cmdAction = pcActions.find(a => a.action === "run_command");
    if (cmdAction) setPendingPcCommand(cmdAction.target);

    const parsed = nativeChat && turn.source?.kind === "folder"
      ? parseSaveDirectives(turn.message, pcParsed.cleanAnswer)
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

    keepChat([...turn.conversation, { role: "assistant", content: finalAnswer, rescued: wasRescued() }], turn);
    rememberTurn(turn, finalAnswer);
    if (parsed.directives.length && turn.source?.kind === "folder") {
      const folderSource = turn.source;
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
        await refreshProject(folderSource);
      } catch (saveErr) {
        setError(String(saveErr));
      }
    }
  }

  async function stop() {
    if (!active.current || stopRequested.current) return;
    stopRequested.current = true;
    setPhase("stopping");
    try {
      await invoke("chat_stop", { id: active.current });
      if (agentRun.current) await cancelAgentTurn(agentRun.current);
    }
    catch (failure) { setError(String(failure)); }
  }

  /** Ask again from a message already sent, changed or as it was: what came after it leaves the chat. */
  function edit(index: number, text: string) {
    const message = messages[index];
    if (active.current || message?.role !== "user" || !text.trim()) return;
    void send(text, { again: { history: messages.slice(0, index), message } });
  }

  /** The person approves the plan of the last answer. */
  function runPlan() {
    setPlanFirst(false);
    void send(t("I approve the plan: carry it out now."), { plan: false });
  }

  function regenerate() {
    const index = messages.map(message => message.role).lastIndexOf("user");
    const message = messages[index];
    if (message) edit(index, [message.content, ...message.additions ?? []].join("\n\n"));
  }

  // What waited is sent as one message as soon as the answer is whole. After a stop or an error it goes back to the draft.
  const interrupted = !!messages.at(-1)?.stopped;
  const returning = phase === null && queued.length > 0 && !pendingApproval && (interrupted || held);
  useEffect(() => {
    if (phase !== null || !queued.length || pendingApproval || interrupted || held || active.current) return;
    const next = together(queued);
    changeQueue(() => []);
    void send(next.text, { files: next.files.slice(0, MAX_ATTACHMENTS) }).then(sent => {
      if (sent) return;
      changeQueue(() => queued);
      setHeld(true);
    });
  });

  function takeQueue(): string {
    const waiting = together(queued);
    changeQueue(() => []);
    setHeld(false);
    setFiles(current => [...waiting.files, ...current].slice(0, MAX_ATTACHMENTS));
    return waiting.text;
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
    setMessages(repaired(target.messages));
    void restoreWork(target.id);
    setActiveFolder(target.folder);
    if (target.modelId && (catalog?.models.some(entry => entry.id === target.modelId) || cloudModels.some(entry => entry.key === target.modelId))) {
      setSelected(target.modelId);
    }
    setFiles([]);
    setFileIssue("");
    setContext([]);
    setMetrics(null);
    setError("");
    setLastCompacted(false);
    setSavedArtifacts([]);
    setComputerResults([]);
    setPendingPcCommand("");
    setLastMemoryBundle(null);
    setPendingApproval(null);
    setSpillAlert(null);
    void refreshMemoryState(target.id, sessionProjectKey(target, projects));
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
    void discardAgentWork(id, true).catch(() => undefined);
    // What only this chat knew goes with it. What it added to a project stays with the project.
    void memoryForget(id).then(() => refreshMemoryState()).catch(() => undefined);
    if (id === sessionId) {
      const nextId = crypto.randomUUID();
      setSessionId(nextId);
      setMessages([]);
      setMetrics(null);
      setError("");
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
    scanError, scan, messages, pending, phase, send, stop, reset, error, metrics, visualBlocked,
    files, attach, fileIssue, removeFile: (index: number) => { setFiles(current => current.filter((_, position) => position !== index)); setFileIssue(""); },
    context, addContext, removeContext: (label: string) => setContext(current => current.filter(entry => entry.label !== label)),
    project, chooseProject, blender, setBlender, external, bindRuntime, runtimeReady,
    sessions, projects, sessionId, activeFolder, openSession, archiveSession, deleteSession,
    createProject, deleteProject, projectColor, setProjectColor, assignSessionFolder, addSessionTag, removeSessionTag,
    backends, backend, setBackend, contextSize, setContextSize,
    contextUsage, idleUnloadMinutes, setIdleUnloadMinutes, runtimeStatus, unloadModel, liveTrace,
    savedArtifacts, exportLastAsPdf, openSavedFile, revealInExplorer, runFolderPython,
    computerResults, pendingPcCommand, runComputerAction, computerUseEnabled, setComputerUseEnabled,
    agentReasoning, setAgentReasoning, agentReasoningAvailable: supportsAgentReasoning(backend, !!selectedCloudModel, !!external),
    lastMemoryBundle, liveGraphEvent, graphProjectKey, rememberedProjects, refreshMemoryState, forgetProject,
    cloudModels, selectedCloudModel, refreshCloudModels,
    activity, startedAt, agentSteps, todo, planFirst, setPlanFirst, openHeadlessBlender,
    refreshFiles: () => { if (project?.source.kind === "folder") void refreshProject(project.source).catch(() => undefined); },
    pendingApproval, decideApproval, continueWork, edit, regenerate, runPlan, queued, unheard, returning, takeQueue,
    dropQueued: (id: string) => changeQueue(current => current.filter(item => item.id !== id)),
    toolServers, setToolServers, spillAlert, applyRecommendedCtx, dismissSpillAlert: () => setSpillAlert(null),
  };
}

export type LocalChatState = ReturnType<typeof useChat>;
