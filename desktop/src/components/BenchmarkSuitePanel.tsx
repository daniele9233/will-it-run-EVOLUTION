/** Clean 3-Tab Prism Benchmark Suite UI (Arena-inspired):
 *  1. Classifica — Category-filtered leaderboard (Generale, Coding, Agentica, Reasoning, 3D & Web, Velocità),
 *     3 highlight cards, vertical bar chart with 95% CI whiskers, Pareto frontier & clean ranking table.
 *  2. Errori & Analisi — Crystal-clear diagnosis of WHERE each model failed, WHICH exact check failed and WHY,
 *     plus unsolved-task frontier tracking across weeks/months as new local models arrive.
 *  3. Laboratorio 3D — Single visual 3D playground with 5 progressive Master Prompts (Lv.1 -> Lv.5) + Reference Photo -> 3D.
 *
 *  Single canonical test (32 tasks covering all sections) with strictly identical context & environment (`strictCtx: true`),
 *  automatic discovery of newly added local models, and guaranteed `unloadModel()` VRAM cleanup in `finally`.
 */

import { save as saveDialog } from "@tauri-apps/plugin-dialog";
import {
  AlertTriangle,
  Award,
  Box,
  Check,
  Code2,
  Download,
  ExternalLink,
  Eye,
  FolderOpen,
  History,
  KeyRound,
  Pause,
  Play,
  Plus,
  RefreshCw,
  ShieldCheck,
  Square,
  Trash2,
  TrendingUp,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  BENCH_CATEGORIES,
  buildFailureAnalysis,
  computeCategoryRanking,
  createBenchSession,
  deleteBenchSession,
  executeBenchTask,
  exportBenchReport,
  formatSuiteProfileLabel,
  getBenchArtifact,
  getBenchGlobalReport,
  getBenchOverview,
  getBenchReport,
  listBenchSessions,
  openBenchBlender,
  openBenchFile,
  patchBenchStatus,
  pickHighlights,
  saveBenchExport,
  saveBenchText,
  type BenchArtifactPayload,
  type BenchCategoryId,
  type BenchModelSpec,
  type BenchOverview,
  type BenchReport,
  type BenchSessionListItem,
  type ExportFormat,
  type PackId,
  type TaskFailureEntry,
} from "../lib/bench";
import { formatContextLabel, nativeChat, type Model } from "../lib/chat";
import { ensureLocalRuntime, getCloudStatus, type CloudProviderStatus } from "../lib/core";
import { ArenaBarChart, ArenaParetoChart } from "./BenchmarkCharts";
import { FrontierApiDrawer } from "./FrontierApiDrawer";
import type { PanelProps } from "./Terminal";
import { ThreeBenchPreview } from "./ThreeBenchPreview";
import { Visual3DLab } from "./Visual3DLab";
import "./BenchmarkPanel.css";

type MainTab = "ranking" | "errors" | "lab3d";
type SortCol = "rank" | "score" | "tps" | "time" | "errors";

const CANONICAL_PILLARS = [
  "speed",
  "coding",
  "tools",
  "computer_use",
  "long_context",
  "enterprise",
  "blender_3d",
  "threejs",
] as const;

function detectQuantFromName(name: string): string {
  const m = name.match(/(IQ[1-4]_[A-Z0-9]+|Q[2-8]_(?:K_[A-Z]+|0|1|K)|BF16|F16|FP16|FP8|PLE-Q4|3\.1bpw|Q4IQ)/i);
  return m ? m[1]!.toUpperCase() : "";
}

function detectParamsB(name: string): number {
  const m = name.match(/(\d+(?:\.\d+)?)\s*B\b/i);
  return m ? Number(m[1]) : 0;
}

function downloadTextFile(filename: string, content: string, mime = "text/plain;charset=utf-8") {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function formatShortDate(ts: number | null | undefined): string {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleString("it-IT", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatTaskSec(sec: number | null): string {
  if (sec == null) return "—";
  if (sec < 60) return `${sec.toFixed(1)}s`;
  const m = Math.floor(sec / 60);
  const rem = Math.round(sec % 60);
  return `${m}m ${String(rem).padStart(2, "0")}s`;
}

function statusGlyph(status: string): string {
  if (status === "passed") return "✓";
  if (status === "partial") return "◐";
  if (status === "failed") return "✗";
  if (status === "error") return "!";
  if (status === "skipped") return "–";
  if (status === "running") return "●";
  return "·";
}

function difficultyLabel(diff: string): string {
  if (diff === "easy") return "Facile";
  if (diff === "medium") return "Medio";
  if (diff === "hard") return "Difficile";
  return "Estremo";
}

/** Lazy on-demand artifact preview for visual/agent/UI failed tasks inside Errori & Analisi. */
function FailureArtifactPeek({
  sessionId,
  modelKey,
  taskId,
  taskKind,
  onOpenBlender,
  onSaveHtml,
}: {
  sessionId: string;
  modelKey: string;
  taskId: string;
  taskKind: string;
  onOpenBlender: () => void;
  onSaveHtml: (filename: string, html: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [art, setArt] = useState<BenchArtifactPayload | null>(null);

  const hasVisual =
    taskKind === "blender_3d" ||
    taskKind === "threejs" ||
    taskKind === "web_cdp" ||
    taskKind === "web_anim_cdp" ||
    taskKind === "ui_grounding" ||
    taskKind === "tool_agent" ||
    taskKind === "os_workflow" ||
    taskKind === "gui_wizard" ||
    taskKind === "cu_cdp_security";

  if (!hasVisual || !nativeChat) return null;

  async function toggle() {
    const next = !open;
    setOpen(next);
    if (next && !art && !loading) {
      setLoading(true);
      try {
        setArt(await getBenchArtifact(sessionId, modelKey, taskId));
      } catch {
        setArt(null);
      } finally {
        setLoading(false);
      }
    }
  }

  return (
    <div className="err-peek">
      <button type="button" className="arena-btn" onClick={() => void toggle()}>
        <Eye size={12} /> {open ? "Nascondi anteprima / traccia" : "Mostra anteprima / traccia"}
      </button>
      {open && (
        <div className="err-peek-body">
          {loading && <div className="arena-sub">Caricamento artefatto…</div>}
          {!loading && !art && <div className="arena-sub">Nessun artefatto salvato per questo tentativo.</div>}
          {!loading && art?.kind === "blender_3d" && (
            <div className="err-peek-media">
              {art.hero_url && <img src={art.hero_url} alt="Render Blender" />}
              {art.blend_path && (
                <button type="button" className="arena-btn" onClick={onOpenBlender}>
                  <ExternalLink size={12} /> Apri .blend in Blender
                </button>
              )}
            </div>
          )}
          {!loading && art?.kind === "threejs" && (
            <div className="err-peek-media">
              {art.scene_bundle && <ThreeBenchPreview bundle={art.scene_bundle} stats={art.stats} height={220} />}
              {art.html && (
                <button
                  type="button"
                  className="arena-btn"
                  onClick={() => onSaveHtml(`${modelKey.replace(/[^a-zA-Z0-9_-]+/g, "_")}_${taskId}.html`, art.html!)}
                >
                  <Download size={12} /> Esporta HTML
                </button>
              )}
            </div>
          )}
          {!loading && (art?.kind === "web_cdp" || art?.kind === "ui_grounding") && art.screen_url && (
            <div className="err-peek-media">
              <img src={art.screen_url} alt="Screenshot verifica" />
            </div>
          )}
          {!loading && art?.kind === "agent_timeline" && art.steps && art.steps.length > 0 && (
            <div className="bench-timeline">
              {art.steps.map((st, i) => (
                <div key={i} className="bench-step">
                  <div className="bench-step-head">
                    <b>#{st.step} · {st.tool}</b>
                    <span>{typeof st.args === "string" ? st.args.slice(0, 52) : JSON.stringify(st.args).slice(0, 68)}</span>
                  </div>
                  <pre>{st.result}</pre>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function BenchmarkSuitePanel(w: PanelProps) {
  const [tab, setTab] = useState<MainTab>("ranking");
  const [category, setCategory] = useState<BenchCategoryId>("all");
  const [paretoAxis, setParetoAxis] = useState<"speed" | "time">("speed");
  const [sortCol, setSortCol] = useState<SortCol>("rank");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("asc");

  // Compact drawers (content-first: hidden unless needed!)
  const [showRunnerDrawer, setShowRunnerDrawer] = useState(false);
  const [showHistoryDrawer, setShowHistoryDrawer] = useState(false);
  const [showApiDrawer, setShowApiDrawer] = useState(false);
  const [showExportMenu, setShowExportMenu] = useState(false);

  // Core data
  const [activeProfile, setActiveProfile] = useState<string>("auto");
  const [overview, setOverview] = useState<BenchOverview | null>(null);
  const [cloudProviders, setCloudProviders] = useState<CloudProviderStatus[]>([]);
  const [sessions, setSessions] = useState<BenchSessionListItem[]>([]);
  const [report, setReport] = useState<BenchReport | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [savedFilePath, setSavedFilePath] = useState<string | null>(null);

  // Model selection for the single canonical test
  const [selectedModelKeys, setSelectedModelKeys] = useState<string[]>([]);

  // Error analysis filters
  const [errModelFilter, setErrModelFilter] = useState<string>("all");
  const [errCategoryFilter, setErrCategoryFilter] = useState<BenchCategoryId>("all");
  const [errFocus, setErrFocus] = useState<"problems" | "unsolved" | "contested" | "all">("problems");

  // Live runner state
  const [running, setRunning] = useState(false);
  const [activeModelKey, setActiveModelKey] = useState<string | null>(null);
  const [activeTaskId, setActiveTaskId] = useState<string | null>(null);
  const [runStartedAt, setRunStartedAt] = useState<number | null>(null);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [liveStatusMsg, setLiveStatusMsg] = useState("");
  const pauseRef = useRef(false);
  const stopRef = useRef(false);
  const runLockRef = useRef(false);
  const autorunFiredRef = useRef(false);
  const initialLoadedRef = useRef(false);

  const setBenchAct = w.activity.setBench;

  // Canonical environment: 100% locked across all models!
  const canonical = useMemo(() => {
    const c = overview?.canonical;
    if (c) return c;
    const vram = overview?.tools.hardware.usable_vram_gb ?? 0;
    const ctx = vram >= 12 ? 32768 : vram >= 7 || vram <= 0 ? 16384 : 8192;
    return {
      pack: "full" as PackId,
      seed: 42,
      ctx_size: ctx,
      temperature: 0.0,
      max_tokens: 6144,
      repeats: 1,
      task_count: overview?.tasks.length || 32,
    };
  }, [overview]);

  // All available installed local models (GGUF, .basalt, Strata, qwen4_fast) + DPAPI Cloud
  const candidateModels = useMemo<BenchModelSpec[]>(() => {
    const out: BenchModelSpec[] = [];
    const locals: Model[] = (w.chat.catalog?.models ?? []).filter(m => !m.needsExternal);
    for (const m of locals) {
      out.push({
        model_key: `local:${m.id}`,
        display_name: m.name,
        kind: "local",
        local_id: m.id,
        engine: m.recommendedBackend || "llama.cpp",
        quant: detectQuantFromName(m.name),
        params_b: detectParamsB(m.name),
        size_bytes: m.size || 0,
        vision: !!m.vision,
      });
    }
    for (const cm of overview?.cloud_models ?? []) {
      out.push({
        model_key: cm.key,
        display_name: cm.label,
        kind: "cloud",
        provider: cm.provider,
        cloud_model_id: cm.model_id,
        engine: `cloud:${cm.provider}`,
        quant: "API",
        params_b: 0,
        size_bytes: 0,
        vision: !!cm.vision,
      });
    }
    return out;
  }, [w.chat.catalog?.models, overview?.cloud_models]);

  const localCandidateModels = useMemo(() => candidateModels.filter(m => m.kind === "local"), [candidateModels]);
  const cloudCandidateModels = useMemo(() => candidateModels.filter(m => m.kind === "cloud"), [candidateModels]);
  const cloudSpecByKey = useMemo(() => {
    const map = new Map<string, NonNullable<BenchOverview["cloud_models"]>[number]>();
    for (const cm of overview?.cloud_models ?? []) map.set(cm.key, cm);
    return map;
  }, [overview?.cloud_models]);
  const configuredApiProvidersCount = useMemo(
    () => cloudProviders.filter(p => p.configured).length,
    [cloudProviders],
  );

  // Auto-rescan local model library whenever the user enters Benchmark or opens the launcher
  useEffect(() => {
    if (!nativeChat || running || w.chat.phase !== null) return;
    void w.chat.scan(w.chat.catalog?.directory);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showRunnerDrawer]);

  // Map of models already benchmarked in the active full (canonical) profile on the CURRENT suite version
  const canonicalScoreByModel = useMemo(() => {
    const map = new Map<string, number>();
    if (!report || report.session.pack !== "full") return map;
    if (overview?.suite_version && report.session.suite_version !== overview.suite_version) return map;
    for (const row of report.leaderboard) {
      if (row.completed_tasks > 0) {
        map.set(row.model_key, row.overall_score);
        map.set(row.display_name.toLowerCase(), row.overall_score);
      }
    }
    return map;
  }, [report, overview?.suite_version]);

  // Default-select untested local models when opening the launcher
  useEffect(() => {
    if (selectedModelKeys.length > 0 || candidateModels.length === 0) return;
    const untestedLocals = candidateModels.filter(
      m => m.kind === "local" && !canonicalScoreByModel.has(m.model_key) && !canonicalScoreByModel.has(m.display_name.toLowerCase()),
    );
    const pick = untestedLocals.length > 0 ? untestedLocals.slice(0, 1) : candidateModels.slice(0, 1);
    setSelectedModelKeys(pick.map(m => m.model_key));
  }, [candidateModels, canonicalScoreByModel, selectedModelKeys.length]);

  // Live timer while running
  useEffect(() => {
    if (!running || !runStartedAt) return;
    setElapsedSec(Math.floor((Date.now() - runStartedAt) / 1000));
    const timer = window.setInterval(() => {
      setElapsedSec(Math.floor((Date.now() - runStartedAt) / 1000));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [running, runStartedAt]);

  const refreshData = useCallback(async () => {
    if (!nativeChat) return;
    setError("");
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        const [ov, sess, glob, cloudSt] = await Promise.all([
          getBenchOverview(42, 32768),
          listBenchSessions(),
          getBenchGlobalReport(activeProfile),
          getCloudStatus(),
        ]);
        if (ov) setOverview(ov);
        if (cloudSt) setCloudProviders(cloudSt.providers ?? []);
        setSessions(sess);
        if (!running && (!report || report.session.session_id.startsWith("global:"))) {
          if (glob) setReport(glob);
          else if (sess.length > 0) setReport(await getBenchReport(sess[0]!.session_id));
          else setReport(null);
        }
        if (!initialLoadedRef.current) {
          initialLoadedRef.current = true;
          if (!glob && sess.length === 0) setShowRunnerDrawer(true);
        }
        return;
      } catch (e) {
        if (attempt === 1) setError(String(e));
        else await new Promise(r => window.setTimeout(r, 900));
      }
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeProfile]);

  const handleCloudVaultChanged = useCallback(async () => {
    await Promise.all([refreshData(), w.chat.refreshCloudModels()]);
  }, [refreshData, w.chat]);

  useEffect(() => {
    void refreshData();
  }, [refreshData]);

  // Keep Right Panel ("Benchmark Radar") synced cleanly & strictly static when idle
  useEffect(() => {
    const top = report?.leaderboard[0] ?? null;
    setBenchAct(prev => ({
      ...prev,
      running,
      sessionTitle: report?.session.title ?? null,
      activeModel: activeModelKey
        ? (report?.leaderboard.find(r => r.model_key === activeModelKey)?.display_name ?? activeModelKey)
        : null,
      activeTask: activeTaskId
        ? (report?.tasks.find(t => t.task_id === activeTaskId)?.title_it ?? activeTaskId)
        : null,
      completed: report?.progress.completed ?? 0,
      total: report?.progress.total ?? 0,
      pct: report?.progress.pct ?? 0,
      topModel: top?.display_name ?? null,
      topScore: top?.overall_score ?? null,
      topTps: top?.mean_tps ?? null,
      pillars: report?.pillars ?? overview?.pillars ?? [],
      leaderboard: report?.leaderboard ?? [],
      tools: overview?.tools ?? null,
    }));
  }, [running, activeModelKey, activeTaskId, report, overview, setBenchAct]);

  // Derived Arena analytics
  const rankedModels = useMemo(() => (report ? computeCategoryRanking(report, category) : []), [report, category]);
  const highlights = useMemo(() => pickHighlights(rankedModels), [rankedModels]);
  const failureData = useMemo(
    () => (report ? buildFailureAnalysis(report) : { rows: [], unsolvedCount: 0, contestedCount: 0, solvedByAllCount: 0, evolution: [] }),
    [report],
  );

  // Sorted table rows (for semantic sortable table)
  const sortedTableRows = useMemo(() => {
    const dir = sortDir === "asc" ? 1 : -1;
    return [...rankedModels].sort((a, b) => {
      if (sortCol === "rank") return (a.rank - b.rank) * dir;
      if (sortCol === "score") return (a.score - b.score) * dir;
      if (sortCol === "tps") return ((a.row.mean_tps ?? -1) - (b.row.mean_tps ?? -1)) * dir;
      if (sortCol === "time") return ((a.avgTaskSec ?? 99999) - (b.avgTaskSec ?? 99999)) * dir;
      return ((a.failedCount + a.partialCount) - (b.failedCount + b.partialCount)) * dir;
    });
  }, [rankedModels, sortCol, sortDir]);

  function toggleSort(col: SortCol) {
    if (sortCol === col) {
      setSortDir(d => (d === "asc" ? "desc" : "asc"));
    } else {
      setSortCol(col);
      setSortDir(col === "rank" || col === "time" || col === "errors" ? "asc" : "desc");
    }
  }

  function jumpToModelErrors(modelKey: string) {
    setErrModelFilter(modelKey);
    setErrCategoryFilter(category);
    setErrFocus("problems");
    setTab("errors");
  }

  // Filtered diagnostic rows for Tab 2 (Errori & Analisi)
  const filteredDiagnostics = useMemo(() => {
    return failureData.rows.filter(item => {
      if (errCategoryFilter !== "all" && item.category.id !== errCategoryFilter) return false;
      if (errModelFilter !== "all") {
        const hasProblemForModel = item.problemModels.some(p => p.modelKey === errModelFilter);
        const passedForModel = item.passedModels.some(p => p.modelKey === errModelFilter);
        if (!hasProblemForModel && !passedForModel) return false;
        if (errFocus === "problems" && !hasProblemForModel) return false;
        if (errFocus === "unsolved" && !item.unsolvedByAll) return false;
        if (errFocus === "contested" && !item.contested) return false;
        return true;
      }
      if (errFocus === "problems") return item.problemModels.length > 0;
      if (errFocus === "unsolved") return item.unsolvedByAll;
      if (errFocus === "contested") return item.contested;
      return true;
    });
  }, [failureData.rows, errCategoryFilter, errModelFilter, errFocus]);

  function formatBenchRuntimeError(err: unknown): string {
    const raw = String(err ?? "").trim();
    switch (raw) {
      case "runtime_missing":
        return "Runtime locale non trovato (llama-server/engine mancante). Verifica i runtime in Impostazioni.";
      case "runtime_unloaded":
        return "Il runtime del modello è stato scaricato durante l'avvio. Riprova ad avviare la prova.";
      case "runtime_timeout":
        return "Timeout durante il caricamento del modello locale.";
      case "chat_busy":
        return "Un'altra operazione locale (Chat o Studio 3D) sta già usando il modello. Attendi il termine e riprova.";
      case "model_needs_external":
        return "Questo modello richiede un runtime esterno dedicato non rilevato.";
      default:
        return raw || "Errore sconosciuto durante l'avvio del modello.";
    }
  }

  // -------------------------------------------------------------------------
  // CORE VRAM-SAFE ORCHESTRATOR (STRICT IDENTICAL ENVIRONMENT + ALWAYS UNLOAD)
  // -------------------------------------------------------------------------
  async function runSessionQueue(
    initialReport: BenchReport,
    modelsPool: BenchModelSpec[] = candidateModels,
    lockAlreadyHeld = false,
  ) {
    if (!lockAlreadyHeld && (running || runLockRef.current)) return;
    runLockRef.current = true;
    pauseRef.current = false;
    stopRef.current = false;
    setRunning(true);
    setShowRunnerDrawer(false);
    setShowHistoryDrawer(false);
    setShowApiDrawer(false);
    setTab("ranking");
    setRunStartedAt(prev => prev ?? Date.now());
    setElapsedSec(0);
    setError("");
    setNotice("");

    let curReport = initialReport;
    const sid = curReport.session.session_id;
    const modelsDir = w.chat.catalog?.directory || "";
    const reqReps = Math.max(1, curReport.session.repeats || 1);
    const lockedCtx = curReport.session.ctx_size;
    const modelErrors: string[] = [];

    try {
      for (const mRow of curReport.leaderboard) {
        if (pauseRef.current || stopRef.current) break;

        const pendingPairs: Array<{ taskId: string; repeatIdx: number }> = [];
        for (const t of curReport.tasks) {
          const cell = curReport.matrix[t.task_id]?.[mRow.model_key];
          if (!cell || cell.status === "pending" || cell.status === "error") {
            for (let r = 0; r < reqReps; r++) pendingPairs.push({ taskId: t.task_id, repeatIdx: r });
          }
        }
        if (pendingPairs.length === 0) continue;

        setActiveModelKey(mRow.model_key);
        const spec = modelsPool.find(c => c.model_key === mRow.model_key);
        const isLocal = mRow.kind === "local";

        try {
          let runtimeHandle: {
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
          };

          if (isLocal) {
            const localId = spec?.local_id || mRow.model_key.replace(/^local:/, "");
            setLiveStatusMsg(`Avvio ${mRow.display_name} (${formatContextLabel(lockedCtx)} fisso)…`);
            // strictCtx=true guarantees identical context across every local model (no autotune/gateway drift!)
            const rt = await ensureLocalRuntime(modelsDir, localId, lockedCtx, true, null, true);
            runtimeHandle = {
              kind: "local",
              endpoint: rt.endpoint,
              token: rt.token,
              served_model: rt.model,
              engine: mRow.engine || "llama.cpp",
              ctx_size: rt.ctxSize,
              target_pid: rt.pid,
              vision: rt.vision ?? mRow.vision,
            };
          } else {
            const parts = mRow.model_key.split(":");
            runtimeHandle = {
              kind: "cloud",
              provider: spec?.provider ?? parts[1] ?? "",
              cloud_model_id: spec?.cloud_model_id ?? parts.slice(2).join(":"),
              engine: mRow.engine,
              ctx_size: lockedCtx,
              vision: mRow.vision,
            };
          }

          for (const item of pendingPairs) {
            if (pauseRef.current || stopRef.current) break;
            setActiveTaskId(item.taskId);
            const tMeta = curReport.tasks.find(x => x.task_id === item.taskId);
            if (isLocal) {
              const localId = spec?.local_id || mRow.model_key.replace(/^local:/, "");
              const rt = await ensureLocalRuntime(modelsDir, localId, lockedCtx, true, null, true);
              runtimeHandle = {
                kind: "local",
                endpoint: rt.endpoint,
                token: rt.token,
                served_model: rt.model,
                engine: mRow.engine || "llama.cpp",
                ctx_size: rt.ctxSize,
                target_pid: rt.pid,
                vision: rt.vision ?? mRow.vision,
              };
            }
            setLiveStatusMsg(`${mRow.display_name} → ${tMeta?.title_it ?? item.taskId}`);
            let taskDone = false;
            for (let attempt = 0; attempt < 2 && !taskDone; attempt++) {
              try {
                const execRes = await executeBenchTask(sid, {
                  model_key: mRow.model_key,
                  task_id: item.taskId,
                  repeat_idx: item.repeatIdx,
                  runtime: runtimeHandle,
                });
                curReport = execRes.report;
                setReport(curReport);
                taskDone = true;
              } catch (taskErr) {
                const errTxt = String(taskErr ?? "");
                const transient =
                  attempt === 0 &&
                  !pauseRef.current &&
                  !stopRef.current &&
                  (errTxt.includes("engine_timeout") || errTxt.includes("engine_unreachable"));
                if (transient) {
                  setLiveStatusMsg(`${mRow.display_name} → nuovo tentativo su ${tMeta?.title_it ?? item.taskId}…`);
                  continue;
                }
                const taskMsg = `Errore task ${tMeta?.title_it ?? item.taskId} (${mRow.display_name}): ${formatBenchRuntimeError(taskErr)}`;
                modelErrors.push(taskMsg);
                setError(taskMsg);
                taskDone = true;
              }
            }
          }
        } catch (err) {
          const msg = `Errore modello ${mRow.display_name}: ${formatBenchRuntimeError(err)}`;
          modelErrors.push(msg);
          setError(msg);
        } finally {
          if (isLocal) {
            setLiveStatusMsg(`Rilascio VRAM (${mRow.display_name})…`);
            await w.chat.unloadModel();
          }
        }
      }

      const finalStatus = stopRef.current
        ? "stopped"
        : pauseRef.current || (modelErrors.length > 0 && curReport.progress.completed < curReport.progress.total)
          ? "paused"
          : "completed";
      curReport = await patchBenchStatus(sid, finalStatus);
      setSessions(await listBenchSessions());
      if (finalStatus === "completed") {
        const glob = await getBenchGlobalReport("auto").catch(() => null);
        setActiveProfile("auto");
        setReport(glob ?? curReport);
        setNotice("Prova Unica completata · VRAM liberata · Classifica ed Errori aggiornati.");
      } else if (modelErrors.length > 0) {
        const glob = await getBenchGlobalReport("auto").catch(() => null);
        setReport(curReport.progress.completed > 0 ? curReport : (glob ?? curReport));
      } else {
        setReport(curReport);
        setNotice(finalStatus === "paused" ? "Benchmark in pausa (salvato in SQLite · VRAM liberata)." : "Benchmark fermato (VRAM liberata).");
      }
    } catch (e) {
      setError(formatBenchRuntimeError(e));
    } finally {
      setActiveModelKey(null);
      setActiveTaskId(null);
      setLiveStatusMsg("");
      setRunStartedAt(null);
      setRunning(false);
      runLockRef.current = false;
      await w.chat.unloadModel();
    }
  }

  // One-shot autorun support (when triggered via bench_autorun.once / PRISM_BENCH_AUTORUN)
  useEffect(() => {
    const specStr = w.activity.bench.autorunSpec;
    if (!specStr || autorunFiredRef.current || running || runLockRef.current || !nativeChat || !overview || !w.chat.catalog || candidateModels.length === 0) return;
    autorunFiredRef.current = true;
    runLockRef.current = true;
    setRunning(true);
    setRunStartedAt(Date.now());
    setElapsedSec(0);
    setLiveStatusMsg("Avvio automatico Prova Unica…");
    setBenchAct(prev => ({ ...prev, autorunSpec: null }));

    const [modelHintRaw, packHintRaw] = specStr.split(":");
    const hint = (modelHintRaw || "qwen4_fast").toLowerCase();
    const chosenPack: PackId = packHintRaw === "quick" || packHintRaw === "standard" ? packHintRaw : "full";
    const matched =
      candidateModels.find(m => m.engine.toLowerCase() === hint) ??
      candidateModels.find(m => m.display_name.toLowerCase().includes(hint)) ??
      candidateModels[0]!;

    void createBenchSession({
      title: `Prova Unica · ${matched.display_name}`,
      pack: chosenPack,
      pillars: [...CANONICAL_PILLARS],
      task_ids: [],
      models: [matched],
      seed: canonical.seed,
      ctx_size: canonical.ctx_size,
      temperature: canonical.temperature,
      max_tokens: canonical.max_tokens,
      repeats: canonical.repeats,
    })
      .then(created => {
        setReport(created);
        return runSessionQueue(created, candidateModels, true);
      })
      .catch(e => {
        setError(formatBenchRuntimeError(e));
        setRunning(false);
        setRunStartedAt(null);
        setLiveStatusMsg("");
        runLockRef.current = false;
      });
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [w.activity.bench.autorunSpec, overview, candidateModels, running]);

  async function handleStartCanonicalRun() {
    if (!nativeChat || running || runLockRef.current) return;
    const picked = candidateModels.filter(m => selectedModelKeys.includes(m.model_key));
    if (!picked.length) {
      setError("Seleziona almeno un modello da testare.");
      return;
    }
    // Acquire synchronous lock immediately so rapid double-clicks can never launch two overlapping runs
    runLockRef.current = true;
    setRunning(true);
    setShowRunnerDrawer(false);
    setShowHistoryDrawer(false);
    setShowApiDrawer(false);
    setTab("ranking");
    setRunStartedAt(Date.now());
    setElapsedSec(0);
    setLiveStatusMsg(`Preparazione Prova Unica (${picked.length} modell${picked.length === 1 ? "o" : "i"})…`);
    setError("");
    setNotice("");
    try {
      const label = picked.length === 1 ? `Prova Unica · ${picked[0]!.display_name}` : `Prova Unica · ${picked.length} modelli`;
      const created = await createBenchSession({
        title: label,
        pack: "full",
        pillars: [...CANONICAL_PILLARS],
        task_ids: [],
        models: picked,
        seed: canonical.seed,
        ctx_size: canonical.ctx_size,
        temperature: canonical.temperature,
        max_tokens: canonical.max_tokens,
        repeats: canonical.repeats,
      });
      setReport(created);
      setSessions(await listBenchSessions());
      await runSessionQueue(created, candidateModels, true);
    } catch (e) {
      setError(formatBenchRuntimeError(e));
      setRunning(false);
      setRunStartedAt(null);
      setLiveStatusMsg("");
      runLockRef.current = false;
    }
  }

  async function handleSelectGlobalProfile(profileId: string) {
    setError("");
    setActiveProfile(profileId);
    try {
      const glob = await getBenchGlobalReport(profileId);
      if (glob) setReport(glob);
    } catch (e) {
      setError(String(e));
    }
  }

  async function handleDeleteSession(sid: string) {
    if (running && report?.session.session_id === sid) return;
    try {
      await deleteBenchSession(sid);
      const [next, glob] = await Promise.all([
        listBenchSessions(),
        getBenchGlobalReport(activeProfile).catch(() => null),
      ]);
      setSessions(next);
      if (report?.session.session_id === sid || report?.session.session_id.startsWith("global:")) {
        setReport(glob ?? (next.length > 0 ? await getBenchReport(next[0]!.session_id) : null));
      }
    } catch (e) {
      setError(String(e));
    }
  }

  async function handleExport(sid: string, fmt: ExportFormat) {
    setShowExportMenu(false);
    setError("");
    setSavedFilePath(null);
    const extMeta: Record<ExportFormat, { name: string; exts: string[]; mime: string }> = {
      html: { name: "Report HTML", exts: ["html"], mime: "text/html;charset=utf-8" },
      md: { name: "Markdown", exts: ["md"], mime: "text/markdown;charset=utf-8" },
      csv: { name: "CSV Tabella", exts: ["csv"], mime: "text/csv;charset=utf-8" },
      json: { name: "JSON Completo", exts: ["json"], mime: "application/json;charset=utf-8" },
    };
    const meta = extMeta[fmt];
    const slug = (report?.session.title || sid).replace(/[^a-zA-Z0-9_-]+/g, "_").slice(0, 40) || "benchmark";
    const defaultName = `prism_benchmark_${slug}.${fmt}`;

    if (nativeChat) {
      try {
        let chosenPath: string | null = null;
        try {
          const picked = await saveDialog({
            title: `Salva report Benchmark (${fmt.toUpperCase()})`,
            defaultPath: defaultName,
            filters: [{ name: meta.name, extensions: meta.exts }],
          });
          if (picked === null) return;
          if (typeof picked === "string" && picked.trim()) chosenPath = picked;
        } catch {
          chosenPath = null;
        }
        const saved = await saveBenchExport(sid, fmt, chosenPath);
        setSavedFilePath(saved.path);
        setNotice(`Report ${fmt.toUpperCase()} salvato in ${saved.path}`);
        return;
      } catch (e) {
        setError(`Errore salvataggio ${fmt.toUpperCase()}: ${String(e)}`);
        return;
      }
    }
    try {
      const res = await exportBenchReport(sid, fmt);
      downloadTextFile(res.filename, res.content, meta.mime);
      setNotice(`Report esportato: ${res.filename}`);
    } catch (e) {
      setError(String(e));
    }
  }

  async function handleSaveThreeHtml(filename: string, htmlContent: string) {
    setError("");
    try {
      const saved = await saveBenchText(filename, htmlContent, null);
      setSavedFilePath(saved.path);
      setNotice(`Scena salvata in ${saved.path}`);
    } catch (e) {
      setError(String(e));
    }
  }

  const activeCategoryDef = BENCH_CATEGORIES.find(c => c.id === category) ?? BENCH_CATEGORIES[0]!;
  const isLegacyProfile =
    report != null &&
    (report.session.pack !== "full" ||
      (Boolean(overview?.suite_version) && report.session.suite_version !== overview?.suite_version));
  const mm = String(Math.floor(elapsedSec / 60)).padStart(2, "0");
  const ss = String(elapsedSec % 60).padStart(2, "0");

  return (
    <div className="bench-root arena-root">
      {/* TOP BAR: 3 CLEAN TABS + COMPACT ACTIONS */}
      <div className="arena-topbar">
        <div className="arena-tablist" role="tablist" aria-label="Sezioni Benchmark">
          <button
            type="button"
            role="tab"
            aria-selected={tab === "ranking"}
            onClick={() => setTab("ranking")}
          >
            <Award size={14} /> Classifica
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "errors"}
            onClick={() => setTab("errors")}
          >
            <AlertTriangle size={14} /> Errori &amp; Analisi
            {failureData.unsolvedCount > 0 && (
              <span className="arena-tab-badge">{failureData.unsolvedCount}</span>
            )}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "lab3d"}
            onClick={() => setTab("lab3d")}
          >
            <Box size={14} /> Laboratorio 3D
          </button>
        </div>

        <div className="arena-top-actions">
          {report && (
            <div className="arena-export-wrap">
              <button
                type="button"
                className="arena-btn"
                aria-expanded={showExportMenu}
                onClick={() => setShowExportMenu(v => !v)}
              >
                <Download size={13} /> Esporta
              </button>
              {showExportMenu && (
                <div className="arena-menu" role="menu">
                  {(["html", "md", "csv", "json"] as ExportFormat[]).map(fmt => (
                    <button
                      key={fmt}
                      type="button"
                      role="menuitem"
                      onClick={() => void handleExport(report.session.session_id, fmt)}
                    >
                      Report {fmt.toUpperCase()}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
          <button
            type="button"
            className="arena-btn"
            disabled={!nativeChat}
            aria-expanded={showApiDrawer}
            onClick={() => {
              setShowApiDrawer(v => !v);
              setShowRunnerDrawer(false);
              setShowHistoryDrawer(false);
            }}
          >
            <KeyRound size={13} /> API Frontiera{configuredApiProvidersCount > 0 ? ` (${configuredApiProvidersCount})` : ""}
          </button>
          <button
            type="button"
            className="arena-btn"
            aria-expanded={showHistoryDrawer}
            onClick={() => {
              setShowHistoryDrawer(v => !v);
              setShowRunnerDrawer(false);
              setShowApiDrawer(false);
            }}
          >
            <History size={13} /> Storico ({sessions.length})
          </button>
          <button
            type="button"
            className="arena-btn primary"
            disabled={!nativeChat || running}
            aria-expanded={showRunnerDrawer}
            onClick={() => {
              setShowRunnerDrawer(v => !v);
              setShowHistoryDrawer(false);
              setShowApiDrawer(false);
            }}
          >
            <Plus size={14} /> Testa modelli
          </button>
        </div>
      </div>

      {/* BANNERS */}
      {error && (
        <div className="core-banner warn">
          <span>{error}</span>
          <button type="button" onClick={() => setError("")}><X size={13} /></button>
        </div>
      )}
      {notice && (
        <div className="core-banner ok">
          <span>{notice}</span>
          <div className="bench-notice-actions">
            {savedFilePath && nativeChat && (
              <>
                <button type="button" className="arena-btn" onClick={() => void openBenchFile(savedFilePath, false).catch(e => setError(String(e)))}>
                  <ExternalLink size={12} /> Apri
                </button>
                <button type="button" className="arena-btn" onClick={() => void openBenchFile(savedFilePath, true).catch(e => setError(String(e)))}>
                  <FolderOpen size={12} /> Cartella
                </button>
              </>
            )}
            <button type="button" onClick={() => { setNotice(""); setSavedFilePath(null); }}><X size={13} /></button>
          </div>
        </div>
      )}

      {!nativeChat && (
        <div className="hw-idle-hint">
          <ShieldCheck size={16} />
          <span>La Benchmark Suite completa richiede l'app desktop <b>KikkoderisoPrism.exe</b>.</span>
        </div>
      )}

      {/* INLINE FRONTIER API KEY DRAWER (ANTHROPIC CLAUDE, OPENAI CHATGPT, DEEPSEEK, GEMINI) */}
      {showApiDrawer && nativeChat && (
        <FrontierApiDrawer
          providers={cloudProviders}
          onChanged={handleCloudVaultChanged}
          onClose={() => setShowApiDrawer(false)}
        />
      )}

      {/* INLINE RUNNER DRAWER — SINGLE CANONICAL 32-TASK TEST WITH LOCKED ENVIRONMENT */}
      {showRunnerDrawer && nativeChat && (
        <section className="arena-card arena-drawer" aria-label="Avvia Prova Unica">
          <div className="arena-card-head">
            <div>
              <h3>Prova Unica Prism v3 · Hard · {canonical.task_count} task su tutte le sezioni</h3>
              <p className="arena-sub">
                Test anti-saturazione con ambiente identico per locali e frontiera API: <b>{formatContextLabel(canonical.ctx_size)} contesto</b> · <b>T={canonical.temperature}</b> · <b>Seed {canonical.seed}</b> · Coding, Agentica Hard, Reasoning Hard, 3D &amp; Web, Velocità.
              </p>
            </div>
            <div className="arena-btn-group">
              <button
                type="button"
                className="arena-btn"
                onClick={() => {
                  setShowRunnerDrawer(false);
                  setShowApiDrawer(true);
                }}
              >
                <KeyRound size={13} /> {configuredApiProvidersCount > 0 ? `API Frontiera (${configuredApiProvidersCount})` : "Inserisci API Key"}
              </button>
              <button
                type="button"
                className="arena-btn"
                disabled={w.chat.scanning}
                onClick={() => void w.chat.scan(w.chat.catalog?.directory)}
              >
                <RefreshCw size={13} /> Aggiorna modelli
              </button>
              <button type="button" className="arena-btn" onClick={() => setShowRunnerDrawer(false)}>
                <X size={13} />
              </button>
            </div>
          </div>

          <div className="arena-drawer-tools">
            <span className="arena-sub">Selezionati: <b>{selectedModelKeys.length}</b></span>
            <div className="arena-btn-group">
              <button
                type="button"
                className="arena-btn"
                onClick={() =>
                  setSelectedModelKeys(
                    localCandidateModels
                      .filter(m => !canonicalScoreByModel.has(m.model_key) && !canonicalScoreByModel.has(m.display_name.toLowerCase()))
                      .map(m => m.model_key),
                  )
                }
              >
                Solo locali nuovi
              </button>
              <button
                type="button"
                className="arena-btn"
                onClick={() => setSelectedModelKeys(localCandidateModels.map(m => m.model_key))}
              >
                Tutti locali
              </button>
              {cloudCandidateModels.length > 0 && (
                <button
                  type="button"
                  className="arena-btn"
                  onClick={() => setSelectedModelKeys(cloudCandidateModels.map(m => m.model_key))}
                >
                  Frontiera API
                </button>
              )}
              <button type="button" className="arena-btn" onClick={() => setSelectedModelKeys([])}>
                Azzera
              </button>
            </div>
          </div>

          {/* Local Models Group */}
          <div className="bench-group-head">
            <span>Modelli Locali (GPU · Gratis)</span>
            <span>{localCandidateModels.length}</span>
          </div>
          {localCandidateModels.length === 0 ? (
            <p className="arena-sub">Nessun modello locale installato. Scarica o copia un modello in Modelli e premi Aggiorna modelli.</p>
          ) : (
            <div className="bench-model-grid">
              {localCandidateModels.map(m => {
                const checked = selectedModelKeys.includes(m.model_key);
                const existingScore =
                  canonicalScoreByModel.get(m.model_key) ?? canonicalScoreByModel.get(m.display_name.toLowerCase());
                return (
                  <label key={m.model_key} className={`bench-model-card${checked ? " selected" : ""}`}>
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() =>
                        setSelectedModelKeys(prev =>
                          prev.includes(m.model_key) ? prev.filter(k => k !== m.model_key) : [...prev, m.model_key],
                        )
                      }
                    />
                    <div className="bench-model-info">
                      <strong title={m.display_name}>{m.display_name}</strong>
                      <small>
                        {`${m.engine}${m.quant ? ` · ${m.quant}` : ""}${m.size_bytes > 0 ? ` · ${(m.size_bytes / 1024 ** 3).toFixed(1)} GiB` : ""}${m.vision ? " · Vision" : ""}`}
                      </small>
                      <span className={`arena-model-state ${existingScore != null ? "done" : "new"}`}>
                        {existingScore != null ? `In classifica v3 · ${existingScore.toFixed(1)}%` : "Nuovo v3 · Da testare"}
                      </span>
                    </div>
                  </label>
                );
              })}
            </div>
          )}

          {/* Frontier API Models Group */}
          <div className="bench-group-head">
            <span>Modelli di Frontiera (API Cloud · Anthropic · OpenAI · DeepSeek · Gemini · 0 VRAM)</span>
            <span>{cloudCandidateModels.length}</span>
          </div>
          {cloudCandidateModels.length === 0 ? (
            <div className="frontier-empty-cta">
              <span className="arena-sub">
                Confronta i tuoi modelli locali testa a testa con <b>Claude</b>, <b>ChatGPT / GPT-5</b>, <b>DeepSeek</b> e <b>Gemini</b> inserendo una API key (cifrata DPAPI, 0 VRAM).
              </span>
              <button
                type="button"
                className="arena-btn"
                onClick={() => {
                  setShowRunnerDrawer(false);
                  setShowApiDrawer(true);
                }}
              >
                <KeyRound size={13} /> Inserisci API Key
              </button>
            </div>
          ) : (
            <div className="bench-model-grid">
              {cloudCandidateModels.map(m => {
                const checked = selectedModelKeys.includes(m.model_key);
                const existingScore =
                  canonicalScoreByModel.get(m.model_key) ?? canonicalScoreByModel.get(m.display_name.toLowerCase());
                const cSpec = cloudSpecByKey.get(m.model_key);
                const priceTag =
                  cSpec && (cSpec.input_usd_per_1m > 0 || cSpec.output_usd_per_1m > 0)
                    ? ` · $${cSpec.input_usd_per_1m}/$${cSpec.output_usd_per_1m} /1M`
                    : "";
                return (
                  <label key={m.model_key} className={`bench-model-card${checked ? " selected" : ""}`}>
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() =>
                        setSelectedModelKeys(prev =>
                          prev.includes(m.model_key) ? prev.filter(k => k !== m.model_key) : [...prev, m.model_key],
                        )
                      }
                    />
                    <div className="bench-model-info">
                      <strong title={m.cloud_model_id || m.display_name}>
                        {m.display_name} <span className="arena-api-badge">API</span>
                      </strong>
                      <small>
                        {(m.provider || "cloud").toUpperCase()}{priceTag}{m.vision ? " · Vision" : ""}
                      </small>
                      <span className={`arena-model-state ${existingScore != null ? "done" : "new"}`}>
                        {existingScore != null ? `In classifica v3 · ${existingScore.toFixed(1)}%` : "Frontiera · Pronto"}
                      </span>
                    </div>
                  </label>
                );
              })}
            </div>
          )}

          <div className="arena-drawer-foot">
            <span className="arena-sub">
              Un modello alla volta · <b>VRAM svuotata automaticamente</b> al termine di ogni modello locale · salvataggio immediato in SQLite.
            </span>
            <button
              type="button"
              className="arena-btn primary"
              disabled={running || selectedModelKeys.length === 0}
              onClick={() => void handleStartCanonicalRun()}
            >
              <Play size={14} /> Avvia Prova Unica ({selectedModelKeys.length} × {canonical.task_count} task)
            </button>
          </div>
        </section>
      )}

      {/* COMPACT HISTORY DRAWER (ON DEMAND) */}
      {showHistoryDrawer && (
        <section className="arena-card arena-drawer" aria-label="Storico scansioni">
          <div className="arena-card-head">
            <div>
              <h3>Storico scansioni ({sessions.length})</h3>
              <p className="arena-sub">Riprendi una prova interrotta o elimina vecchie scansioni.</p>
            </div>
            <div className="arena-btn-group">
              {report && !report.session.session_id.startsWith("global:") && (
                <button type="button" className="arena-btn primary" onClick={() => { void handleSelectGlobalProfile("auto"); setShowHistoryDrawer(false); }}>
                  Torna alla Classifica Unificata
                </button>
              )}
              <button type="button" className="arena-btn" onClick={() => setShowHistoryDrawer(false)}>
                <X size={13} />
              </button>
            </div>
          </div>

          {sessions.length === 0 ? (
            <p className="arena-sub">Nessuna scansione salvata.</p>
          ) : (
            <div className="arena-history-list">
              {sessions.map(s => {
                const incomplete = s.completed_cells < s.total_cells;
                const headline = s.models && s.models.length > 0 ? s.models.join(", ") : s.title;
                return (
                  <div key={s.session_id} className="arena-history-row">
                    <div className="arena-history-info">
                      <strong title={headline}>{headline}</strong>
                      <small>
                        v{s.suite_version} · {formatSuiteProfileLabel(s.pack, s.task_count, s.pillars)} · {formatShortDate(s.created_at)} · ctx {formatContextLabel(s.ctx_size)} · {s.completed_cells}/{s.total_cells}
                        {s.top_score != null ? ` · ${s.top_score}%` : ""}
                      </small>
                    </div>
                    <div className="arena-btn-group">
                      {incomplete && !running && (
                        <button
                          type="button"
                          className="arena-btn primary"
                          onClick={async () => {
                            if (runLockRef.current || running) return;
                            runLockRef.current = true;
                            setRunning(true);
                            setShowHistoryDrawer(false);
                            setTab("ranking");
                            setRunStartedAt(Date.now());
                            setElapsedSec(0);
                            setLiveStatusMsg("Ripristino sessione benchmark…");
                            try {
                              const rep = await getBenchReport(s.session_id);
                              setReport(rep);
                              await runSessionQueue(rep, candidateModels, true);
                            } catch (e) {
                              setError(formatBenchRuntimeError(e));
                              setRunning(false);
                              setRunStartedAt(null);
                              setLiveStatusMsg("");
                              runLockRef.current = false;
                            }
                          }}
                        >
                          <Play size={12} /> Riprendi
                        </button>
                      )}
                      <button
                        type="button"
                        className="arena-btn"
                        onClick={async () => {
                          setReport(await getBenchReport(s.session_id));
                          setShowHistoryDrawer(false);
                          setTab("ranking");
                        }}
                      >
                        Apri
                      </button>
                      <button
                        type="button"
                        className="arena-btn danger"
                        disabled={running && report?.session.session_id === s.session_id}
                        onClick={() => void handleDeleteSession(s.session_id)}
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </section>
      )}

      {/* LIVE EXECUTION STRIP — ONLY SHOWN WHILE RUNNING */}
      {running && (
        <section className="arena-live-strip" aria-live="polite">
          <div className="arena-live-head">
            <div>
              <strong>● Test in corso · {mm}:{ss}</strong>
              <p className="arena-sub">{liveStatusMsg || "Preparazione runtime…"}</p>
            </div>
            <div className="arena-btn-group">
              {report && (
                <span className="arena-pill">
                  {report.progress.completed}/{report.progress.total} ({report.progress.pct.toFixed(0)}%)
                </span>
              )}
              <button
                type="button"
                className="arena-btn"
                onClick={() => {
                  pauseRef.current = true;
                  setLiveStatusMsg("Pausa al termine del task corrente…");
                }}
              >
                <Pause size={13} /> Pausa
              </button>
              <button
                type="button"
                className="arena-btn danger"
                onClick={() => {
                  stopRef.current = true;
                  setLiveStatusMsg("Arresto e rilascio VRAM…");
                }}
              >
                <Square size={13} /> Stop &amp; Libera VRAM
              </button>
            </div>
          </div>
          {report && (
            <>
              <progress className="chat-progress" max={100} value={report.progress.pct} />
              <div className="bench-heatmap">
                {report.leaderboard.map(m => (
                  <div key={m.model_key} className="bench-lane">
                    <span className="bench-lane-name" title={m.display_name}>{m.display_name}</span>
                    <div className="bench-cells">
                      {report.tasks.map(t => {
                        const cell = report.matrix[t.task_id]?.[m.model_key];
                        const isNow = activeModelKey === m.model_key && activeTaskId === t.task_id;
                        const st = isNow ? "running" : (cell?.status ?? "pending");
                        return (
                          <span
                            key={t.task_id}
                            className={`bench-cell ${st}`}
                            title={`${t.title_it} — ${st.toUpperCase()}`}
                          >
                            {statusGlyph(st)}
                          </span>
                        );
                      })}
                    </div>
                    <b className="arena-score-inline">{m.overall_score.toFixed(1)}%</b>
                  </div>
                ))}
              </div>
            </>
          )}
        </section>
      )}

      {/* ===================================================================== */}
      {/* TAB 1: CLASSIFICA (ARENA-STYLE CLEAN LEADERBOARD)                     */}
      {/* ===================================================================== */}
      {tab === "ranking" && (
        <div role="tabpanel" className="arena-panel">
          {!report ? (
            <div className="arena-empty">
              <Award size={26} />
              <h3>Nessun modello ancora in classifica</h3>
              <p className="arena-sub">
                Avvia la <b>Prova Unica Prism ({canonical.task_count} task)</b> sui tuoi modelli locali: tutti girano con lo stesso contesto ({formatContextLabel(canonical.ctx_size)}) e lo stesso ambiente.
              </p>
              <button
                type="button"
                className="arena-btn primary"
                disabled={!nativeChat || running}
                onClick={() => setShowRunnerDrawer(true)}
              >
                <Plus size={14} /> Avvia la prima Prova Unica
              </button>
            </div>
          ) : (
            <>
              {/* Category Filter Bar + Environment Meta */}
              <div className="arena-filter-bar">
                <div className="arena-cat-pills" role="group" aria-label="Filtra classifica per campo">
                  {BENCH_CATEGORIES.map(cat => (
                    <button
                      key={cat.id}
                      type="button"
                      className="arena-cat-pill"
                      aria-pressed={category === cat.id}
                      onClick={() => setCategory(cat.id)}
                    >
                      {cat.label}
                    </button>
                  ))}
                </div>
                <div className="arena-env-meta">
                  <span>
                    <b>v{report.session.suite_version}</b> · {report.tasks.length} task · ctx <b>{formatContextLabel(report.session.ctx_size)}</b> · T={report.session.temperature} · Seed {report.session.seed}
                  </span>
                  {report.available_profiles && report.available_profiles.length > 1 && report.session.session_id.startsWith("global:") && (
                    <select
                      className="v3d-select-sm"
                      aria-label="Dataset salvato"
                      value={report.session.session_id.replace(/^global:/, "")}
                      onChange={e => void handleSelectGlobalProfile(e.target.value)}
                    >
                      {report.available_profiles.map(p => (
                        <option key={p.profile_id} value={p.profile_id}>
                          {p.profile_id === "full_v3"
                            ? `Prova Unica v3 · Hard (${p.task_count} task · ${p.model_count} mod)`
                            : p.profile_id === "full"
                              ? `Archivio v2 (${p.task_count} task · ${p.model_count} mod)`
                              : `Archivio ${p.pack.toUpperCase()} (${p.task_count} task · ${p.model_count} mod)`}
                        </option>
                      ))}
                    </select>
                  )}
                </div>
              </div>

              {isLegacyProfile && !running && (
                <div className="arena-legacy-note">
                  <span>
                    Stai visualizzando dati archiviati (<b>v{report.session.suite_version} · {formatSuiteProfileLabel(report.session.pack, report.tasks.length, report.pillars.map(p => p.id))}</b>). Avvia la nuova <b>Prova Unica v3 · Hard ({canonical.task_count} task)</b> con Agentica, Reasoning e Long-Context molto più severi.
                  </span>
                  <button type="button" className="arena-btn primary" onClick={() => setShowRunnerDrawer(true)}>
                    <Plus size={13} /> Avvia Prova v3 Hard
                  </button>
                </div>
              )}

              {/* 3 CLEAN HIGHLIGHT CALLOUT CARDS (FRONTIER / BILANCIATO / PIÙ VELOCE) */}
              {highlights.length > 0 && (
                <div className="arena-highlights">
                  {highlights.map(h => (
                    <button
                      key={h.role}
                      type="button"
                      className={`arena-highlight role-${h.role}`}
                      onClick={() => jumpToModelErrors(h.model.row.model_key)}
                    >
                      <span className="arena-hl-badge">{h.badge}</span>
                      <strong className="arena-hl-name" title={h.model.row.display_name}>
                        {h.model.row.display_name}
                      </strong>
                      <span className="arena-hl-sub">{h.subtitle}</span>
                    </button>
                  ))}
                </div>
              )}

              {/* VERTICAL BAR CHART WITH 95% CI WHISKERS */}
              <section className="arena-card">
                <div className="arena-card-head">
                  <h3>Indice {activeCategoryDef.label} · Confronto Modelli</h3>
                  <span className="arena-sub">Clicca una barra per vedere dove ha sbagliato il modello</span>
                </div>
                <ArenaBarChart
                  models={rankedModels}
                  categoryLabel={activeCategoryDef.label}
                  onSelectModel={jumpToModelErrors}
                />
              </section>

              {/* PARETO FRONTIER + CLEAN RANKING TABLE */}
              <div className="arena-split-grid">
                <section className="arena-card">
                  <div className="arena-card-head">
                    <div>
                      <h3>Frontiera Pareto</h3>
                      <p className="arena-sub">I punti azzurri segnano il miglior rapporto qualità / velocità</p>
                    </div>
                    <div className="arena-seg" role="group" aria-label="Asse Pareto">
                      <button type="button" aria-pressed={paretoAxis === "speed"} onClick={() => setParetoAxis("speed")}>
                        Velocità
                      </button>
                      <button type="button" aria-pressed={paretoAxis === "time"} onClick={() => setParetoAxis("time")}>
                        Tempo
                      </button>
                    </div>
                  </div>
                  <ArenaParetoChart
                    models={rankedModels}
                    axis={paretoAxis}
                    onSelectModel={jumpToModelErrors}
                  />
                </section>

                <section className="arena-card">
                  <div className="arena-card-head">
                    <h3>Classifica {activeCategoryDef.label}</h3>
                    <span className="arena-sub">{rankedModels.length} modelli</span>
                  </div>
                  <div className="arena-table-wrap" tabIndex={0} role="region" aria-label={`Classifica ${activeCategoryDef.label}`}>
                    <table className="arena-table">
                      <thead>
                        <tr>
                          <th scope="col" aria-sort={sortCol === "rank" ? (sortDir === "asc" ? "ascending" : "descending") : undefined}>
                            <button type="button" aria-description="Ordinabile" onClick={() => toggleSort("rank")}>#</button>
                          </th>
                          <th scope="col">Modello</th>
                          <th scope="col" aria-sort={sortCol === "score" ? (sortDir === "asc" ? "ascending" : "descending") : undefined}>
                            <button type="button" aria-description="Ordinabile" onClick={() => toggleSort("score")}>Score</button>
                          </th>
                          <th scope="col" aria-sort={sortCol === "tps" ? (sortDir === "asc" ? "ascending" : "descending") : undefined}>
                            <button type="button" aria-description="Ordinabile" onClick={() => toggleSort("tps")}>tok/s</button>
                          </th>
                          <th scope="col" aria-sort={sortCol === "time" ? (sortDir === "asc" ? "ascending" : "descending") : undefined}>
                            <button type="button" aria-description="Ordinabile" onClick={() => toggleSort("time")}>Tempo/task</button>
                          </th>
                          <th scope="col" aria-sort={sortCol === "errors" ? (sortDir === "asc" ? "ascending" : "descending") : undefined}>
                            <button type="button" aria-description="Ordinabile" onClick={() => toggleSort("errors")}>Esito</button>
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        {sortedTableRows.map(item => {
                          const problems = item.failedCount + item.partialCount;
                          return (
                            <tr key={item.row.model_key}>
                              <td>
                                <span className={`arena-rank-badge r${item.rank <= 3 ? item.rank : "n"}`}>{item.rank}</span>
                              </td>
                              <td>
                                <div className="arena-model-cell">
                                  <strong title={item.row.display_name}>
                                    {item.row.display_name}
                                    {item.row.kind === "cloud" && <span className="arena-api-badge" style={{ marginInlineStart: 6 }}>API</span>}
                                    {item.isPareto && <i className="arena-pareto-dot" title="Sulla frontiera Pareto" />}
                                  </strong>
                                  <small>
                                    {item.row.kind === "cloud"
                                      ? `${item.row.engine.replace(/^cloud:/, "").toUpperCase()}${item.row.total_cost_usd > 0 ? ` · $${item.row.total_cost_usd.toFixed(3)}` : ""}`
                                      : `${item.row.engine}${item.row.quant ? ` · ${item.row.quant}` : ""}`}
                                  </small>
                                </div>
                              </td>
                              <td>
                                <div className="arena-score-cell">
                                  <b>{item.hasScore ? `${item.score.toFixed(1)}%` : "—"}</b>
                                  <div className="arena-mini-bar" aria-hidden="true">
                                    <i style={{ width: `${Math.max(0, Math.min(100, item.score))}%` }} />
                                  </div>
                                </div>
                              </td>
                              <td>{item.row.mean_tps != null ? `${item.row.mean_tps.toFixed(0)}` : "—"}</td>
                              <td>{formatTaskSec(item.avgTaskSec)}</td>
                              <td>
                                <button
                                  type="button"
                                  className={`arena-err-chip ${problems === 0 ? "ok" : "warn"}`}
                                  onClick={() => jumpToModelErrors(item.row.model_key)}
                                  title="Apri diagnosi errori per questo modello"
                                >
                                  {item.passedCount}/{item.totalCount} OK{problems > 0 ? ` · ${problems} err` : ""}
                                </button>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </section>
              </div>
            </>
          )}
        </div>
      )}

      {/* ===================================================================== */}
      {/* TAB 2: ERRORI & ANALISI — WHERE MODELS FAILED, WHY & PROGRESS OVER TIME */}
      {/* ===================================================================== */}
      {tab === "errors" && (
        <div role="tabpanel" className="arena-panel">
          {!report ? (
            <div className="arena-empty">
              <AlertTriangle size={24} />
              <h3>Nessun dato di errore ancora disponibile</h3>
              <p className="arena-sub">Esegui la Prova Unica per vedere esattamente quali controlli ogni modello sbaglia e perché.</p>
            </div>
          ) : (
            <>
              {/* 4 Crisp Failure Overview KPIs */}
              <div className="arena-kpi-row">
                <div className="arena-kpi rose">
                  <span>Irrisolti da tutti</span>
                  <strong>{failureData.unsolvedCount}</strong>
                  <small>Sfide aperte per i prossimi modelli</small>
                </div>
                <div className="arena-kpi amber">
                  <span>Contesi / Parziali</span>
                  <strong>{failureData.contestedCount}</strong>
                  <small>Dove i modelli migliori si staccano</small>
                </div>
                <div className="arena-kpi green">
                  <span>Superati da tutti</span>
                  <strong>{failureData.solvedByAllCount}</strong>
                  <small>Task ormai risolti dai modelli locali</small>
                </div>
                <div className="arena-kpi">
                  <span>Modelli testati</span>
                  <strong>{report.leaderboard.length}</strong>
                  <small>{report.tasks.length} prove · ctx {formatContextLabel(report.session.ctx_size)}</small>
                </div>
              </div>

              {/* Chronological Progress Strip (tracks whether new local models solve older failures!) */}
              {failureData.evolution.length >= 2 && (
                <section className="arena-card">
                  <div className="arena-card-head">
                    <h3><TrendingUp size={14} /> Progresso dei Modelli nel Tempo</h3>
                    <span className="arena-sub">Confronto cronologico: quali nuovi task i modelli successivi hanno sbloccato</span>
                  </div>
                  <div className="arena-evo-strip">
                    {failureData.evolution.map(step => (
                      <button
                        key={step.modelKey}
                        type="button"
                        className={`arena-evo-card${errModelFilter === step.modelKey ? " active" : ""}`}
                        onClick={() => setErrModelFilter(prev => (prev === step.modelKey ? "all" : step.modelKey))}
                      >
                        <small>{formatShortDate(step.testedAt)}</small>
                        <strong title={step.displayName}>{step.displayName}</strong>
                        <div className="arena-evo-nums">
                          <span><b>{step.overallScore.toFixed(1)}%</b></span>
                          <span>{step.passedCount}/{step.totalCount} OK</span>
                        </div>
                        {step.unlockedTasks.length > 0 ? (
                          <span className="arena-pill ok" title={step.unlockedTasks.join(" · ")}>
                            +{step.unlockedTasks.length} nuovi risolti
                          </span>
                        ) : (
                          <span className="arena-pill">Baseline / pari</span>
                        )}
                      </button>
                    ))}
                  </div>
                </section>
              )}

              {/* Clean Filter Row */}
              <div className="arena-filter-bar">
                <div className="arena-inline-filters">
                  <select
                    className="v3d-select-sm"
                    aria-label="Filtra per modello"
                    value={errModelFilter}
                    onChange={e => setErrModelFilter(e.target.value)}
                  >
                    <option value="all">Tutti i modelli ({report.leaderboard.length})</option>
                    {report.leaderboard.map(m => (
                      <option key={m.model_key} value={m.model_key}>
                        {m.display_name} ({m.overall_score.toFixed(1)}%)
                      </option>
                    ))}
                  </select>

                  <div className="arena-cat-pills" role="group" aria-label="Categoria errori">
                    {BENCH_CATEGORIES.map(c => (
                      <button
                        key={c.id}
                        type="button"
                        className="arena-cat-pill"
                        aria-pressed={errCategoryFilter === c.id}
                        onClick={() => setErrCategoryFilter(c.id)}
                      >
                        {c.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="arena-seg" role="group" aria-label="Filtro stato task">
                  {([
                    ["problems", "Solo errori"],
                    ["unsolved", "Irrisolti (0 OK)"],
                    ["contested", "Dove differiscono"],
                    ["all", "Tutti"],
                  ] as const).map(([fid, label]) => (
                    <button key={fid} type="button" aria-pressed={errFocus === fid} onClick={() => setErrFocus(fid)}>
                      {label}
                    </button>
                  ))}
                </div>
              </div>

              {/* Task-by-Task Failure Diagnostics Accordion */}
              {filteredDiagnostics.length === 0 ? (
                <div className="arena-empty">
                  <Check size={24} />
                  <h3>Nessun errore con questi filtri</h3>
                  <p className="arena-sub">Tutti i task filtrati risultano superati. Prova "Tutti" per rivedere l'intera lista.</p>
                </div>
              ) : (
                <div className="err-accordion">
                  {filteredDiagnostics.map(item => {
                    const visibleProblems: TaskFailureEntry[] =
                      errModelFilter === "all"
                        ? item.problemModels
                        : item.problemModels.filter(p => p.modelKey === errModelFilter);
                    const badgeCls = item.unsolvedByAll ? "bad" : item.contested ? "warn" : "ok";
                    const badgeTxt = item.unsolvedByAll
                      ? `IRRISOLTO · 0/${item.testedCount}`
                      : item.contested
                        ? `PARZIALE · ${item.passedModels.length}/${item.testedCount} OK`
                        : `SUPERATO · ${item.passedModels.length}/${item.testedCount}`;

                    return (
                      <details
                        key={item.task.task_id}
                        className={`err-item ${badgeCls}`}
                        open={errModelFilter !== "all" || item.unsolvedByAll}
                      >
                        <summary className="err-summary">
                          <span className={`arena-pill ${badgeCls}`}>{badgeTxt}</span>
                          <span className="err-title">{item.task.title_it}</span>
                          <span className="arena-pill">{item.category.label}</span>
                          <span className={`bench-diff ${item.task.difficulty}`}>{difficultyLabel(item.task.difficulty)}</span>
                        </summary>

                        <div className="err-body">
                          <p className="err-hint">
                            <b>Cosa richiede:</b> {item.task.reference_hint}
                          </p>

                          {/* Solved vs Unsolved tracker across models */}
                          {item.passedModels.length > 0 ? (
                            <div className="err-solved-row">
                              <span className="err-row-label">Risolto da:</span>
                              {item.passedModels.map(pm => (
                                <span key={pm.modelKey} className="arena-pill ok">
                                  ✓ {pm.displayName} ({pm.scorePct}%)
                                </span>
                              ))}
                            </div>
                          ) : (
                            <div className="err-unsolved-callout">
                              <AlertTriangle size={14} />
                              <span>
                                <b>Nessun modello locale testato ha ancora risolto questo task.</b> Quando uscirà un nuovo modello, qui vedrai subito se riesce a superarlo.
                              </span>
                            </div>
                          )}

                          {/* Detailed per-model failure reasons */}
                          {visibleProblems.length > 0 && (
                            <div className="err-failures-grid">
                              {visibleProblems.map(fp => (
                                <div key={fp.modelKey} className="err-model-box">
                                  <div className="err-model-head">
                                    <strong>{fp.displayName}</strong>
                                    <div className="arena-pills">
                                      <span className={`arena-pill ${fp.status === "partial" ? "warn" : "bad"}`}>
                                        {fp.scorePct != null ? `${fp.scorePct}%` : fp.status.toUpperCase()}
                                      </span>
                                      <span className="arena-pill bad">{fp.failureLabel}</span>
                                    </div>
                                  </div>

                                  {fp.failedChecks.length > 0 ? (
                                    <div className="err-checks-list">
                                      <div className="err-checks-caption">Punti falliti:</div>
                                      {fp.failedChecks.map((ck, idx) => (
                                        <div key={idx} className="bench-check-row fail">
                                          <b>✗</b>
                                          <span><b>{ck.name}:</b> {ck.detail || "Controllo fallito"}</span>
                                        </div>
                                      ))}
                                    </div>
                                  ) : (
                                    <p className="arena-sub">{fp.summary}</p>
                                  )}

                                  {fp.passedChecks.length > 0 && (
                                    <details className="err-sub-details">
                                      <summary>Controlli superati ({fp.passedChecks.length})</summary>
                                      <div className="bench-checks">
                                        {fp.passedChecks.map((ck, idx) => (
                                          <div key={idx} className="bench-check-row ok">
                                            <b>✓</b>
                                            <span><b>{ck.name}:</b> {ck.detail}</span>
                                          </div>
                                        ))}
                                      </div>
                                    </details>
                                  )}

                                  <div className="err-model-actions">
                                    <FailureArtifactPeek
                                      sessionId={report.session.session_id}
                                      modelKey={fp.modelKey}
                                      taskId={item.task.task_id}
                                      taskKind={item.task.kind}
                                      onOpenBlender={() =>
                                        void openBenchBlender(report.session.session_id, fp.modelKey, item.task.task_id).catch(e => setError(String(e)))
                                      }
                                      onSaveHtml={(fn, htmlStr) => void handleSaveThreeHtml(fn, htmlStr)}
                                    />
                                    {(fp.cell.extracted_code || fp.cell.raw_output) && (
                                      <details className="bench-code-details">
                                        <summary>
                                          <Code2 size={12} style={{ verticalAlign: "-2px" }} /> Output / codice del modello
                                        </summary>
                                        <pre>{fp.cell.extracted_code || fp.cell.raw_output}</pre>
                                      </details>
                                    )}
                                  </div>
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      </details>
                    );
                  })}
                </div>
              )}
            </>
          )}
        </div>
      )}

      {/* ===================================================================== */}
      {/* TAB 3: LABORATORIO 3D (SINGLE VISUAL 3D PLAYGROUND)                   */}
      {/* ===================================================================== */}
      {tab === "lab3d" && (
        <div role="tabpanel" className="arena-panel">
          <Visual3DLab
            chat={w.chat}
            disabled={running || w.chat.phase !== null}
            canonicalCtx={canonical.ctx_size}
            cloudModels={overview?.cloud_models ?? []}
            onOpenApiKeys={() => {
              setShowApiDrawer(true);
              setShowRunnerDrawer(false);
              setShowHistoryDrawer(false);
            }}
          />
        </div>
      )}
    </div>
  );
}
