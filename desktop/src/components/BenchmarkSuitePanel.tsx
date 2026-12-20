/** Unified Monster Benchmark Suite UI (Arena + Multimodal + 3D Blender + Three.js + Agents + Long-Context).
 *
 * Strictly zero LM Studio dependency: drives Prism's native Rust runtimes (`llama-server`, `Strata`,
 * `qwen4_fast`) and DPAPI Cloud models one model at a time, with guaranteed `unloadModel()` in `finally`.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { save as saveDialog } from "@tauri-apps/plugin-dialog";
import {
  Activity,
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
  Layers,
  Pause,
  Play,
  Plus,
  RefreshCw,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Square,
  Star,
  Swords,
  Trash2,
  X,
} from "lucide-react";

import { CONTEXT_SIZES, formatContextLabel, nativeChat, type Model } from "../lib/chat";
import { ensureLocalRuntime } from "../lib/core";
import { getLang, t } from "../lib/i18n";
import {
  createBenchSession,
  deleteBenchSession,
  executeBenchTask,
  exportBenchReport,
  formatSuiteProfileLabel,
  getBenchArtifact,
  getBenchDuel,
  getBenchGlobalReport,
  getBenchOverview,
  getBenchQuants,
  getBenchReport,
  listBenchSessions,
  openBenchBlender,
  openBenchFile,
  patchBenchStatus,
  saveBenchExport,
  saveBenchText,
  voteBenchResult,
  type BenchArtifactPayload,
  type BenchDuelReport,
  type BenchMatrixCell,
  type BenchModelSpec,
  type BenchOverview,
  type BenchQuantReport,
  type BenchReport,
  type BenchSessionListItem,
  type ExportFormat,
  type PackId,
  type PillarId,
} from "../lib/bench";
import { BenchParetoChart, BenchRadarChart, PillarDeltaBars } from "./BenchmarkCharts";
import { ThreeBenchPreview } from "./ThreeBenchPreview";
import { PrismStudio3D } from "./PrismStudio3D";
import type { PanelProps } from "./Terminal";
import "./BenchmarkPanel.css";

type SubTab = "setup" | "live" | "ranking" | "gallery" | "duel" | "history" | "studio3d";

function detectQuantFromName(name: string): string {
  const m = name.match(/(IQ[1-4]_[A-Z0-9]+|Q[2-8]_(?:K_[A-Z]|0|1|K)|BF16|F16|FP16|FP8|PLE)/i);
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

function formatShortDate(ts: number): string {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleString(undefined, { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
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

function GalleryArtifactCard({
  sessionId,
  modelKey,
  displayName,
  taskId,
  taskKind,
  cell,
  onVote,
  onZoom,
  onOpenBlender,
  onSaveThreeHtml,
}: {
  sessionId: string;
  modelKey: string;
  displayName: string;
  taskId: string;
  taskKind: string;
  cell: BenchMatrixCell | undefined;
  onVote: (stars: number | null) => void;
  onZoom: (url: string, label: string) => void;
  onOpenBlender: () => void;
  onSaveThreeHtml: (filename: string, html: string) => void;
}) {
  const [artifact, setArtifact] = useState<BenchArtifactPayload | null>(null);
  const [loadingArt, setLoadingArt] = useState(false);
  const [angle, setAngle] = useState<"hero" | "top" | "wire">("hero");
  const [animFrame, setAnimFrame] = useState<"frame1" | "frame0">("frame1");

  const hasRichArt = !!cell && cell.status !== "pending" && (
    taskKind === "blender_3d" || taskKind === "threejs" || taskKind === "web_cdp" || taskKind === "web_anim_cdp" ||
    taskKind === "ui_grounding" || taskKind === "tool_agent" || taskKind === "tool_schema" ||
    taskKind === "tool_injection" || taskKind === "os_workflow" || taskKind === "gui_wizard" ||
    taskKind === "cu_cdp_security"
  );

  useEffect(() => {
    if (!hasRichArt || !nativeChat) {
      setArtifact(null);
      return;
    }
    let cancelled = false;
    setLoadingArt(true);
    void getBenchArtifact(sessionId, modelKey, taskId)
      .then(data => { if (!cancelled) setArtifact(data); })
      .catch(() => { if (!cancelled) setArtifact(null); })
      .finally(() => { if (!cancelled) setLoadingArt(false); });
    return () => { cancelled = true; };
  }, [sessionId, modelKey, taskId, hasRichArt, cell?.status, cell?.duration_ms]);

  if (!cell || cell.status === "pending") {
    return (
      <div className="bench-art-card">
        <div className="bench-art-head">
          <strong title={displayName}>{displayName}</strong>
          <span className="core-pill">IN ATTESA</span>
        </div>
        <div className="bench-render-empty">Task non ancora eseguito su questo modello.</div>
      </div>
    );
  }

  const effPct = cell.effective_score != null ? `${Math.round(cell.effective_score * 100)}%` : "—";
  const pillCls =
    cell.status === "passed" ? "fit-perfect"
      : cell.status === "partial" ? "fit-tight"
        : cell.status === "skipped" ? ""
          : "fit-bad";

  const activeBlenderUrl =
    angle === "hero" ? artifact?.hero_url : angle === "top" ? artifact?.top_url : artifact?.wire_url;
  const blStats = (artifact?.stats ?? {}) as Record<string, unknown>;

  return (
    <div className="bench-art-card">
      <div className="bench-art-head">
        <strong title={displayName}>{displayName}</strong>
        <div className="core-badges">
          <span className={`core-pill ${pillCls}`}>{cell.status.toUpperCase()} · {effPct}</span>
          {cell.decode_tps != null && <span className="core-pill">{cell.decode_tps.toFixed(1)} tok/s</span>}
          {cell.duration_ms != null && <span className="core-pill">{(cell.duration_ms / 1000).toFixed(1)}s</span>}
        </div>
      </div>

      {/* BLENDER 3D — 3-ANGLE STUDIO VIEWER + .BLEND LAUNCH */}
      {taskKind === "blender_3d" && (
        <>
          <div className="bench-angle-tabs">
            <button type="button" aria-pressed={angle === "hero"} onClick={() => setAngle("hero")}>Hero Studio</button>
            <button type="button" aria-pressed={angle === "top"} onClick={() => setAngle("top")}>Top CAD</button>
            <button type="button" aria-pressed={angle === "wire"} onClick={() => setAngle("wire")}>Wireframe</button>
            {artifact?.blend_path && (
              <button type="button" className="core-btn green" style={{ marginLeft: "auto" }} onClick={onOpenBlender}>
                <ExternalLink /> Apri in Blender
              </button>
            )}
          </div>
          <div className="bench-render-frame">
            {loadingArt ? (
              <div className="bench-render-empty">Caricamento render…</div>
            ) : activeBlenderUrl ? (
              <img
                src={activeBlenderUrl}
                alt={`${displayName} ${angle}`}
                onClick={() => onZoom(activeBlenderUrl, `${displayName} · ${angle.toUpperCase()}`)}
              />
            ) : (
              <div className="bench-render-empty">{cell.summary || "Nessun render generato"}</div>
            )}
          </div>
          {blStats.mesh_count != null && (
            <div className="core-meta">
              <span>Oggetti <b>{String(Number(blStats.mesh_count || 0) + Number(blStats.curve_count || 0))}</b></span>
              <span>Vertici <b>{Number(blStats.total_verts || 0).toLocaleString()}</b></span>
              <span>Facce <b>{Number(blStats.total_faces || 0).toLocaleString()}</b></span>
              <span>Mat PBR <b>{String(blStats.pbr_materials ?? 0)}</b></span>
              {artifact?.hero_contrast != null && <span>σ <b>{artifact.hero_contrast.toFixed(1)}</b></span>}
            </div>
          )}
        </>
      )}

      {/* THREE.JS — LIVE INTERACTIVE 60 FPS WEBGL VIEWER */}
      {taskKind === "threejs" && (
        <>
          {loadingArt ? (
            <div className="bench-render-frame"><div className="bench-render-empty">Caricamento scena WebGL…</div></div>
          ) : artifact?.scene_bundle ? (
            <ThreeBenchPreview bundle={artifact.scene_bundle} stats={artifact.stats} height={240} />
          ) : (
            <div className="bench-render-frame"><div className="bench-render-empty">{cell.summary || "Scena Three.js non valida"}</div></div>
          )}
          {artifact?.html && (
            <div className="core-card-actions">
              <button
                type="button"
                className="core-btn green"
                onClick={() => onSaveThreeHtml(`${modelKey.replace(/[^a-zA-Z0-9_-]+/g, "_")}_${taskId}.html`, artifact.html!)}
              >
                <Download /> Esporta HTML interattivo
              </button>
            </div>
          )}
        </>
      )}

      {/* WEB CDP — LIVE CHROME SCREENSHOTS (WEBSITE & PROCEDURAL CODE ANIMATION) */}
      {(taskKind === "web_cdp" || taskKind === "web_anim_cdp") && (
        <>
          {taskKind === "web_anim_cdp" && (artifact?.frame0_url || artifact?.frame1_url) && (
            <div className="bench-angle-tabs">
              <button type="button" aria-pressed={animFrame === "frame0"} onClick={() => setAnimFrame("frame0")}>Frame T=0s</button>
              <button type="button" aria-pressed={animFrame === "frame1"} onClick={() => setAnimFrame("frame1")}>Frame T+0.55s</button>
            </div>
          )}
          <div className="bench-render-frame">
            {loadingArt ? (
              <div className="bench-render-empty">Caricamento anteprima Chrome CDP…</div>
            ) : (() => {
              const imgUrl = taskKind === "web_anim_cdp"
                ? (animFrame === "frame0" ? artifact?.frame0_url : artifact?.frame1_url) ?? artifact?.screen_url
                : artifact?.screen_url;
              return imgUrl ? (
                <img
                  src={imgUrl}
                  alt={`${displayName} Chrome CDP`}
                  onClick={() => onZoom(imgUrl, `${displayName} · ${taskId}`)}
                />
              ) : (
                <div className="bench-render-empty">{cell.summary || "Nessuno screenshot Chrome CDP"}</div>
              );
            })()}
          </div>
          {artifact?.stats && (
            <div className="core-meta">
              {artifact.stats.motion_pct != null && <span>Moto <b>{String(artifact.stats.motion_pct)}%</b></span>}
              {artifact.stats.contrast != null && <span>Contrasto σ <b>{String(artifact.stats.contrast)}</b></span>}
              {artifact.stats.js_errors != null && <span>Errori JS <b>{String(artifact.stats.js_errors)}</b></span>}
            </div>
          )}
          {artifact?.html && (
            <div className="core-card-actions">
              <button
                type="button"
                className="core-btn green"
                onClick={() => onSaveThreeHtml(`${modelKey.replace(/[^a-zA-Z0-9_-]+/g, "_")}_${taskId}.html`, artifact.html!)}
              >
                <Download /> Esporta HTML interattivo
              </button>
            </div>
          )}
        </>
      )}

      {/* UI GROUNDING — SCREENSHOT + EXPECTED vs PREDICTED BBOX OVERLAY */}
      {taskKind === "ui_grounding" && artifact?.screen_url && (
        <div className="bench-ground-wrap">
          <img src={artifact.screen_url} alt="UI Grounding canvas" />
          <svg
            className="bench-ground-svg"
            viewBox={`0 0 ${artifact.canvas_w ?? 800} ${artifact.canvas_h ?? 500}`}
            preserveAspectRatio="none"
          >
            {artifact.expected_bbox && (
              <rect
                x={artifact.expected_bbox[0]}
                y={artifact.expected_bbox[1]}
                width={artifact.expected_bbox[2]! - artifact.expected_bbox[0]!}
                height={artifact.expected_bbox[3]! - artifact.expected_bbox[1]!}
                fill="rgba(144,201,97,0.14)"
                stroke="#90c961"
                strokeWidth="3"
                strokeDasharray="6 4"
              />
            )}
            {artifact.predicted_bbox && (
              <rect
                x={artifact.predicted_bbox[0]}
                y={artifact.predicted_bbox[1]}
                width={artifact.predicted_bbox[2]! - artifact.predicted_bbox[0]!}
                height={artifact.predicted_bbox[3]! - artifact.predicted_bbox[1]!}
                fill="rgba(224,155,182,0.18)"
                stroke="#e09bb6"
                strokeWidth="3"
              />
            )}
            {artifact.click_xy && (
              <g>
                <circle cx={artifact.click_xy[0]} cy={artifact.click_xy[1]} r="7" fill="none" stroke="#5bc0eb" strokeWidth="2.5" />
                <line x1={artifact.click_xy[0]! - 11} y1={artifact.click_xy[1]} x2={artifact.click_xy[0]! + 11} y2={artifact.click_xy[1]} stroke="#5bc0eb" strokeWidth="2" />
                <line x1={artifact.click_xy[0]} y1={artifact.click_xy[1]! - 11} x2={artifact.click_xy[0]} y2={artifact.click_xy[1]! + 11} stroke="#5bc0eb" strokeWidth="2" />
              </g>
            )}
          </svg>
        </div>
      )}

      {/* AGENT & COMPUTER-USE STEP TIMELINE */}
      {artifact?.kind === "agent_timeline" && artifact.steps && artifact.steps.length > 0 && (
        <div className="bench-timeline">
          {artifact.steps.map((st, idx) => (
            <div key={idx} className="bench-step">
              <div className="bench-step-head">
                <b>#{st.step} · {st.tool}</b>
                <span>{typeof st.args === "string" ? st.args.slice(0, 48) : JSON.stringify(st.args).slice(0, 64)}</span>
              </div>
              <pre>{st.result}</pre>
            </div>
          ))}
        </div>
      )}

      {/* DETERMINISTIC CHECKS BREAKDOWN */}
      <div className="bench-checks">
        {(cell.checks ?? []).map((ck, i) => (
          <div key={i} className={`bench-check-row ${ck.passed ? "ok" : "fail"}`}>
            <b>{ck.passed ? "✓" : "✗"}</b>
            <span><b>{ck.name}:</b> {ck.detail}</span>
          </div>
        ))}
      </div>

      {/* TELEMETRY + 1-5 STAR HUMAN VISUAL VOTE */}
      <div className="core-card-head" style={{ paddingTop: ".25em", borderTop: "1px dashed #292824" }}>
        <div className="bench-stars" role="group" aria-label="Voto visivo 1-5 stelle">
          <span style={{ fontSize: ".8em", color: "var(--muted)", marginRight: ".35em" }}>Voto:</span>
          {[1, 2, 3, 4, 5].map(n => (
            <button
              key={n}
              type="button"
              className={(cell.human_stars ?? 0) >= n ? "lit" : ""}
              title={`${n}/5 stelle (clicca di nuovo per rimuovere)`}
              onClick={() => onVote(cell.human_stars === n ? null : n)}
            >
              <Star fill={(cell.human_stars ?? 0) >= n ? "currentColor" : "none"} />
            </button>
          ))}
        </div>
        <div className="core-meta" style={{ fontSize: ".78em" }}>
          {cell.ttft_ms != null && <span>TTFT <b>{Math.round(cell.ttft_ms)} ms</b></span>}
          {cell.vram_used_mib != null && cell.vram_used_mib > 0 && <span>VRAM <b>{(cell.vram_used_mib / 1024).toFixed(1)}G</b></span>}
          {cell.spill_mib != null && cell.spill_mib >= 300 && <span className="pink">Spill +{Math.round(cell.spill_mib)}M</span>}
        </div>
      </div>

      {/* EXPANDABLE CODE / RAW OUTPUT */}
      {(cell.extracted_code || cell.raw_output) && (
        <details className="bench-code-details">
          <summary><Code2 style={{ verticalAlign: "-2px" }} /> Ispeziona {cell.extracted_code ? "codice estratto" : "risposta completa"} ({(cell.extracted_code || cell.raw_output || "").length} char)</summary>
          <pre>{cell.extracted_code || cell.raw_output}</pre>
        </details>
      )}
    </div>
  );
}

export function BenchmarkSuitePanel(w: PanelProps) {
  const lang = getLang();
  const [tab, setTab] = useState<SubTab>("ranking");
  const [activeProfile, setActiveProfile] = useState<string>("auto");
  const [overview, setOverview] = useState<BenchOverview | null>(null);
  const [sessions, setSessions] = useState<BenchSessionListItem[]>([]);
  const [report, setReport] = useState<BenchReport | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [savedFilePath, setSavedFilePath] = useState<string | null>(null);

  // Setup state (Automatic Mode ON by default — zero guesswork for the user!)
  const [title, setTitle] = useState("");
  const [pack, setPack] = useState<PackId>("quick");
  const [preset3dOnly, setPreset3dOnly] = useState(false);
  const [autoParams, setAutoParams] = useState(true);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [showPillarPicker, setShowPillarPicker] = useState(false);
  const [selectedPillars, setSelectedPillars] = useState<PillarId[]>([
    "speed", "coding", "tools", "computer_use", "long_context", "enterprise", "blender_3d", "threejs",
  ]);
  const [selectedTaskIds, setSelectedTaskIds] = useState<string[]>([]);
  const [selectedModelKeys, setSelectedModelKeys] = useState<string[]>([]);
  const [seed, setSeed] = useState(42);
  const [ctxSize, setCtxSize] = useState(16384);
  const [temperature, setTemperature] = useState(0.0);
  const [maxTokens, setMaxTokens] = useState(6144);
  const [repeats, setRepeats] = useState(1);

  // Runner refs & live state
  const [running, setRunning] = useState(false);
  const [activeModelKey, setActiveModelKey] = useState<string | null>(null);
  const [activeTaskId, setActiveTaskId] = useState<string | null>(null);
  const [lastDoneCell, setLastDoneCell] = useState<{ modelKey: string; taskId: string } | null>(null);
  const [runStartedAt, setRunStartedAt] = useState<number | null>(null);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [liveStatusMsg, setLiveStatusMsg] = useState("");
  const pauseRef = useRef(false);
  const stopRef = useRef(false);
  const autorunFiredRef = useRef(false);
  const initialLoadedRef = useRef(false);

  // Gallery / Duel / Quant state
  const [galleryPillar, setGalleryPillar] = useState<PillarId | "all">("all");
  const [galleryFilter, setGalleryFilter] = useState<"all" | "errors" | "diff" | "3d">("all");
  const [selectedGalleryTask, setSelectedGalleryTask] = useState<string>("");
  const [lightbox, setLightbox] = useState<{ url: string; label: string } | null>(null);
  const [duelA, setDuelA] = useState("");
  const [duelB, setDuelB] = useState("");
  const [duelReport, setDuelReport] = useState<BenchDuelReport | null>(null);
  const [quantRef, setQuantRef] = useState("");
  const [quantReport, setQuantReport] = useState<BenchQuantReport | null>(null);

  const setBenchAct = w.activity.setBench;

  // Build candidate model list: ALL installed local models (zero LM Studio!) + configured Cloud models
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
        display_name: `${cm.label} (Cloud)`,
        kind: "cloud",
        provider: cm.provider,
        cloud_model_id: cm.model_id,
        engine: `cloud:${cm.provider}`,
        quant: "CLOUD",
        params_b: 0,
        size_bytes: 0,
        vision: !!cm.vision,
      });
    }
    return out;
  }, [w.chat.catalog?.models, overview?.cloud_models]);

  // Live ticking timer while benchmark runs
  useEffect(() => {
    if (!running || !runStartedAt) return;
    setElapsedSec(Math.floor((Date.now() - runStartedAt) / 1000));
    const timer = window.setInterval(() => {
      setElapsedSec(Math.floor((Date.now() - runStartedAt) / 1000));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [running, runStartedAt]);

  // Automatic hardware-calibrated parameters when autoParams === true
  const autoComputed = useMemo(() => {
    const vram = overview?.tools.hardware.usable_vram_gb ?? 0;
    const autoCtx = vram >= 12 ? 32768 : vram >= 7 ? 16384 : 8192;
    return { ctxSize: autoCtx, seed: 42, temperature: 0.0, maxTokens: 6144, repeats: 1 };
  }, [overview?.tools.hardware.usable_vram_gb]);

  const activeCtxSize = autoParams ? autoComputed.ctxSize : ctxSize;
  const activeSeed = autoParams ? autoComputed.seed : seed;
  const activeTemp = autoParams ? autoComputed.temperature : temperature;
  const activeMaxTokens = autoParams ? autoComputed.maxTokens : maxTokens;
  const activeRepeats = autoParams ? autoComputed.repeats : repeats;

  // Auto-select first 1-2 installed local models once catalog loads
  useEffect(() => {
    if (selectedModelKeys.length === 0 && candidateModels.length > 0) {
      setSelectedModelKeys(candidateModels.slice(0, Math.min(2, candidateModels.length)).map(m => m.model_key));
    }
  }, [candidateModels, selectedModelKeys.length]);

  const refreshData = useCallback(async () => {
    if (!nativeChat) return;
    setError("");
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        const [ov, sess, glob] = await Promise.all([
          getBenchOverview(seed, ctxSize),
          listBenchSessions(),
          getBenchGlobalReport(activeProfile),
        ]);
        if (ov) setOverview(ov);
        setSessions(sess);
        if (!running && (!report || report.session.session_id.startsWith("global:"))) {
          if (glob) {
            setReport(glob);
          } else if (sess.length > 0) {
            setReport(await getBenchReport(sess[0]!.session_id));
          } else {
            setReport(null);
          }
        }
        if (!initialLoadedRef.current) {
          initialLoadedRef.current = true;
          if (!glob && sess.length === 0) setTab("setup");
        }
        return;
      } catch (e) {
        if (attempt === 1) setError(String(e));
        else await new Promise(r => window.setTimeout(r, 900));
      }
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seed, ctxSize, activeProfile]);

  async function handleSelectGlobalProfile(profileId: string) {
    setError("");
    setActiveProfile(profileId);
    try {
      const glob = await getBenchGlobalReport(profileId);
      if (glob) {
        setReport(glob);
        const first3d = glob.tasks.find(t => t.pillar === "blender_3d" || t.pillar === "threejs");
        setSelectedGalleryTask((first3d ?? glob.tasks[0])?.task_id ?? "");
      }
    } catch (e) {
      setError(String(e));
    }
  }

  useEffect(() => {
    void refreshData();
  }, [refreshData]);

  // Sync Right Panel contextual telemetry cleanly (activity-gated!)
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

  // Keep Duel & Quant selectors synced with active report
  useEffect(() => {
    if (!report) return;
    if (!selectedGalleryTask && report.tasks.length > 0) {
      const first3d = report.tasks.find(t => t.pillar === "blender_3d" || t.pillar === "threejs");
      setSelectedGalleryTask((first3d ?? report.tasks[0]!).task_id);
    }
    if (report.leaderboard.length >= 2) {
      setDuelA(prev => prev && report.leaderboard.some(m => m.model_key === prev) ? prev : report.leaderboard[0]!.model_key);
      setDuelB(prev => prev && report.leaderboard.some(m => m.model_key === prev) ? prev : report.leaderboard[1]!.model_key);
    }
    setDuelReport(report.duel_default);
    setQuantReport(report.quantizations);
  }, [report, selectedGalleryTask]);

  useEffect(() => {
    if (!report || !duelA || !duelB || duelA === duelB || !nativeChat) return;
    void getBenchDuel(report.session.session_id, duelA, duelB).then(setDuelReport).catch(() => {});
  }, [report, duelA, duelB]);

  useEffect(() => {
    if (!report || !quantRef || !nativeChat) return;
    void getBenchQuants(report.session.session_id, quantRef).then(setQuantReport).catch(() => {});
  }, [report, quantRef]);

  // Compute effective task count preview in Setup tab
  const effectiveSetupTasks = useMemo(() => {
    const all = overview?.tasks ?? [];
    if (preset3dOnly) return all.filter(t => t.pillar === "blender_3d" || t.pillar === "threejs");
    if (pack === "custom") {
      if (selectedTaskIds.length > 0) return all.filter(t => selectedTaskIds.includes(t.task_id));
      return all.filter(t => selectedPillars.includes(t.pillar));
    }
    const base = pack === "quick" ? all.filter(t => t.in_quick) : pack === "standard" ? all.filter(t => t.in_standard) : all;
    return base.filter(t => selectedPillars.includes(t.pillar));
  }, [overview?.tasks, pack, preset3dOnly, selectedPillars, selectedTaskIds]);

  // -------------------------------------------------------------------------
  // CORE VRAM-SAFE ORCHESTRATOR LOOP (1 MODEL AT A TIME, ALWAYS UNLOAD VRAM!)
  // -------------------------------------------------------------------------
  async function runSessionQueue(initialReport: BenchReport, modelsPool: BenchModelSpec[] = candidateModels) {
    if (running) return;
    pauseRef.current = false;
    stopRef.current = false;
    setRunning(true);
    setRunStartedAt(Date.now());
    setElapsedSec(0);
    setLastDoneCell(null);
    setError("");
    setNotice("");
    setTab("live");

    let curReport = initialReport;
    const sid = curReport.session.session_id;
    const modelsDir = w.chat.catalog?.directory || "";
    const reqReps = Math.max(1, curReport.session.repeats || 1);

    try {
      for (const mRow of curReport.leaderboard) {
        if (pauseRef.current || stopRef.current) break;

        // Collect tasks still pending OR failed with technical `error` (retried on resume!)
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
            setLiveStatusMsg(`Avvio runtime nativo ${mRow.engine}: ${mRow.display_name} (${formatContextLabel(curReport.session.ctx_size)})…`);
            const rt = await ensureLocalRuntime(modelsDir, localId, curReport.session.ctx_size);
            runtimeHandle = {
              kind: "local",
              endpoint: rt.endpoint,
              token: rt.token,
              served_model: rt.model,
              engine: mRow.engine || "llama.cpp",
              ctx_size: rt.ctxSize,
              target_pid: rt.pid,
              vision: mRow.vision,
            };
          } else {
            const parts = mRow.model_key.split(":");
            runtimeHandle = {
              kind: "cloud",
              provider: spec?.provider ?? parts[1] ?? "",
              cloud_model_id: spec?.cloud_model_id ?? parts.slice(2).join(":"),
              engine: mRow.engine,
              ctx_size: curReport.session.ctx_size,
              vision: mRow.vision,
            };
          }

          for (const item of pendingPairs) {
            if (pauseRef.current || stopRef.current) break;
            setActiveTaskId(item.taskId);
            const tMeta = curReport.tasks.find(x => x.task_id === item.taskId);
            if (isLocal) {
              // Refresh Rust runtime keepalive & auto-reconnect before EVERY task so idle watchdog never kills llama-server mid-run
              const localId = spec?.local_id || mRow.model_key.replace(/^local:/, "");
              const rt = await ensureLocalRuntime(modelsDir, localId, curReport.session.ctx_size);
              runtimeHandle = {
                kind: "local",
                endpoint: rt.endpoint,
                token: rt.token,
                served_model: rt.model,
                engine: mRow.engine || "llama.cpp",
                ctx_size: rt.ctxSize,
                target_pid: rt.pid,
                vision: mRow.vision,
              };
            }
            setLiveStatusMsg(`${mRow.display_name} → [${tMeta?.pillar.toUpperCase()}] ${tMeta?.title_it ?? item.taskId}`);
            const execRes = await executeBenchTask(sid, {
              model_key: mRow.model_key,
              task_id: item.taskId,
              repeat_idx: item.repeatIdx,
              runtime: runtimeHandle,
            });
            curReport = execRes.report;
            setReport(curReport);
            setLastDoneCell({ modelKey: mRow.model_key, taskId: item.taskId });
          }
        } catch (err) {
          setError(`Errore modello ${mRow.display_name}: ${String(err)}`);
        } finally {
          // NON-NEGOTIABLE VRAM HYGIENE (AGENTS.md): always unload local model before switching or exiting!
          if (isLocal) {
            setLiveStatusMsg(`Scaricamento VRAM pulito (${mRow.display_name})…`);
            await w.chat.unloadModel();
          }
        }
      }

      const finalStatus = stopRef.current ? "stopped" : pauseRef.current ? "paused" : "completed";
      curReport = await patchBenchStatus(sid, finalStatus);
      setSessions(await listBenchSessions());
      if (finalStatus === "completed") {
        const glob = await getBenchGlobalReport("auto").catch(() => null);
        if (glob) {
          setActiveProfile("auto");
          setReport(glob);
        } else {
          setReport(curReport);
        }
        setNotice(`Benchmark completato! VRAM GPU liberata al 100%. Classifica aggiornata automaticamente con tutti i modelli testati!`);
        setTab("ranking");
      } else {
        setReport(curReport);
        setNotice(finalStatus === "paused" ? "Benchmark in pausa: tutti i risultati sono salvati in SQLite (VRAM liberata)." : "Benchmark fermato (VRAM liberata).");
      }
    } catch (e) {
      setError(String(e));
    } finally {
      setActiveModelKey(null);
      setActiveTaskId(null);
      setLiveStatusMsg("");
      setRunStartedAt(null);
      setRunning(false);
      // Double-safety guarantee: ensure VRAM is unloaded on any unexpected exit
      await w.chat.unloadModel();
    }
  }

  // One-shot autorun handler (only when explicitly triggered via bench_autorun.once / PRISM_BENCH_AUTORUN)
  useEffect(() => {
    const specStr = w.activity.bench.autorunSpec;
    if (!specStr || autorunFiredRef.current || running || !nativeChat || !overview || !w.chat.catalog || candidateModels.length === 0) return;
    autorunFiredRef.current = true;
    setBenchAct(prev => ({ ...prev, autorunSpec: null }));

    const [modelHintRaw, packHintRaw] = specStr.split(":");
    const hint = (modelHintRaw || "qwen4_fast").toLowerCase();
    const chosenPack: PackId = (packHintRaw === "standard" || packHintRaw === "full") ? packHintRaw : "quick";
    const matched =
      candidateModels.find(m => m.engine.toLowerCase() === hint) ??
      candidateModels.find(m => m.engine.toLowerCase().includes(hint)) ??
      candidateModels.find(m => m.display_name.toLowerCase().includes(hint) || (hint === "qwen4_fast" && m.display_name.toLowerCase().includes("ngram"))) ??
      candidateModels.find(m => hint === "qwen4_fast" && m.display_name.toLowerCase().includes("qwen4")) ??
      candidateModels[0]!;

    setSelectedModelKeys([matched.model_key]);
    setPack(chosenPack);
    setAutoParams(true);

    void createBenchSession({
      title: `Live Test · ${matched.display_name} (${chosenPack.toUpperCase()})`,
      pack: chosenPack,
      pillars: ["speed", "coding", "tools", "computer_use", "long_context", "enterprise", "blender_3d", "threejs"],
      task_ids: [],
      models: [matched],
      seed: autoComputed.seed,
      ctx_size: autoComputed.ctxSize,
      temperature: autoComputed.temperature,
      max_tokens: autoComputed.maxTokens,
      repeats: autoComputed.repeats,
    }).then(created => {
      setReport(created);
      setSelectedGalleryTask(created.tasks[0]?.task_id ?? "");
      return runSessionQueue(created, candidateModels);
    }).catch(e => setError(String(e)));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [w.activity.bench.autorunSpec, overview, candidateModels, running]);

  async function handleStartNew() {
    if (!nativeChat || running) return;
    const pickedModels = candidateModels.filter(m => selectedModelKeys.includes(m.model_key));
    if (!pickedModels.length) {
      setError("Seleziona almeno un modello locale o cloud.");
      return;
    }
    if (!effectiveSetupTasks.length) {
      setError("Seleziona almeno un pilastro o un task.");
      return;
    }
    setError("");
    try {
      const created = await createBenchSession({
        title: title.trim() || (preset3dOnly ? `3D Blender + Three.js · ${pickedModels.length} modelli` : ""),
        pack: preset3dOnly ? "full" : pack,
        pillars: preset3dOnly ? ["blender_3d", "threejs"] : selectedPillars,
        task_ids: (!preset3dOnly && pack === "custom" && selectedTaskIds.length > 0) ? selectedTaskIds : [],
        models: pickedModels,
        seed: activeSeed,
        ctx_size: activeCtxSize,
        temperature: activeTemp,
        max_tokens: activeMaxTokens,
        repeats: activeRepeats,
      });
      setReport(created);
      setSelectedGalleryTask(created.tasks[0]?.task_id ?? "");
      setSessions(await listBenchSessions());
      await runSessionQueue(created);
    } catch (e) {
      setError(String(e));
    }
  }

  async function handleOpenSession(sid: string, targetTab: SubTab = "ranking") {
    setError("");
    try {
      const rep = await getBenchReport(sid);
      setReport(rep);
      setSelectedGalleryTask(rep.tasks[0]?.task_id ?? "");
      setTab(targetTab);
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
    setError("");
    setSavedFilePath(null);
    const extMeta: Record<ExportFormat, { name: string; exts: string[]; mime: string }> = {
      html: { name: "Report HTML", exts: ["html"], mime: "text/html;charset=utf-8" },
      md: { name: "Markdown", exts: ["md"], mime: "text/markdown;charset=utf-8" },
      csv: { name: "CSV Tabella", exts: ["csv"], mime: "text/csv;charset=utf-8" },
      json: { name: "JSON Completo", exts: ["json"], mime: "application/json;charset=utf-8" },
    };
    const meta = extMeta[fmt];
    const slug = (report?.session.title || sid).replace(/[^a-zA-Z0-9_-]+/g, "_").slice(0, 42) || "benchmark";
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
          if (picked === null) return; // User clicked Cancel cleanly
          if (typeof picked === "string" && picked.trim()) chosenPath = picked;
        } catch {
          // Fallback to automatic Downloads\Kikkoderiso-Benchmarks save if dialog fails
          chosenPath = null;
        }
        const saved = await saveBenchExport(sid, fmt, chosenPath);
        setSavedFilePath(saved.path);
        setNotice(`Report ${fmt.toUpperCase()} salvato in: ${saved.path}`);
        return;
      } catch (e) {
        setError(`Errore salvataggio report ${fmt.toUpperCase()}: ${String(e)}`);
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
    setSavedFilePath(null);
    if (nativeChat) {
      try {
        let chosenPath: string | null = null;
        try {
          const picked = await saveDialog({
            title: "Salva scena Three.js HTML",
            defaultPath: filename,
            filters: [{ name: "Pagina HTML Three.js", extensions: ["html"] }],
          });
          if (picked === null) return;
          if (typeof picked === "string" && picked.trim()) chosenPath = picked;
        } catch {
          chosenPath = null;
        }
        const saved = await saveBenchText(filename, htmlContent, chosenPath);
        setSavedFilePath(saved.path);
        setNotice(`Scena Three.js salvata in: ${saved.path}`);
        return;
      } catch (e) {
        setError(`Errore salvataggio HTML Three.js: ${String(e)}`);
        return;
      }
    }
    downloadTextFile(filename, htmlContent, "text/html;charset=utf-8");
    setNotice(`Scena Three.js scaricata: ${filename}`);
  }

  async function handleVote(modelKey: string, taskId: string, stars: number | null) {
    if (!report) return;
    try {
      const updated = await voteBenchResult(report.session.session_id, { model_key: modelKey, task_id: taskId, stars });
      setReport(updated);
    } catch (e) {
      setError(String(e));
    }
  }

  // Filtered tasks for Gallery
  const galleryTasks = useMemo(() => {
    if (!report) return [];
    return report.tasks.filter(t => {
      if (galleryPillar !== "all" && t.pillar !== galleryPillar) return false;
      if (galleryFilter === "3d") return t.pillar === "blender_3d" || t.pillar === "threejs" || t.kind === "ui_grounding";
      const cells = report.leaderboard.map(m => report.matrix[t.task_id]?.[m.model_key]);
      if (galleryFilter === "errors") return cells.some(c => c && (c.status === "failed" || c.status === "error" || c.status === "partial"));
      if (galleryFilter === "diff") {
        const scores = cells.map(c => c?.effective_score).filter((v): v is number => v != null);
        return scores.length >= 2 && (Math.max(...scores) - Math.min(...scores)) >= 0.15;
      }
      return true;
    });
  }, [report, galleryPillar, galleryFilter]);

  const currentGalleryTask = useMemo(() => {
    if (!galleryTasks.length) return null;
    return galleryTasks.find(t => t.task_id === selectedGalleryTask) ?? galleryTasks[0]!;
  }, [galleryTasks, selectedGalleryTask]);

  return (
    <div className="bench-root">
      {/* TOP SUB-NAVIGATION BAR */}
      <div className="bench-nav-bar">
        <div className="bench-tabs" role="tablist" aria-label="Benchmark Suite">
          {([
            ["ranking", "Classifica & Radar", Award, false],
            ["gallery", "Galleria 3D & Test", Eye, false],
            ["studio3d", t("Photoreal 3D benchmark"), Box, false],
            ["duel", "Duello 1v1 & Quant", Swords, false],
            ["setup", "Nuova prova", Plus, true],
            ["live", running ? `● Live (${report?.progress.pct.toFixed(0) ?? 0}%)` : "Live", Activity, false],
            ["history", `Storico (${sessions.length})`, History, false],
          ] as const).map(([id, label, Icon, isCta]) => (
            <button
              key={id}
              type="button"
              role="tab"
              className={isCta ? "cta" : undefined}
              aria-pressed={tab === id}
              onClick={() => setTab(id)}
            >
              <Icon /> {label}
            </button>
          ))}
        </div>
        {report && (
          <div className="bench-session-pill">
            <span className="core-pill fit-perfect">
              {formatSuiteProfileLabel(report.session.pack, report.tasks.length, report.pillars.map(p => p.id))}
            </span>
            <b>{report.session.title}</b> · {report.leaderboard.length} {report.leaderboard.length === 1 ? "modello" : "modelli"}
          </div>
        )}
      </div>

      {error && (
        <div className="core-banner warn">
          <span>{error}</span>
          <button type="button" onClick={() => setError("")}><X /></button>
        </div>
      )}
      {notice && (
        <div className="core-banner ok">
          <span>{notice}</span>
          <div className="bench-notice-actions">
            {savedFilePath && nativeChat && (
              <>
                <button type="button" className="core-btn green" onClick={() => void openBenchFile(savedFilePath, false).catch(e => setError(String(e)))}>
                  <ExternalLink /> Apri file
                </button>
                <button type="button" className="core-btn" onClick={() => void openBenchFile(savedFilePath, true).catch(e => setError(String(e)))}>
                  <FolderOpen /> Mostra in Explorer
                </button>
              </>
            )}
            <button type="button" onClick={() => { setNotice(""); setSavedFilePath(null); }}><X /></button>
          </div>
        </div>
      )}

      {!nativeChat && (
        <div className="hw-idle-hint">
          <ShieldCheck />
          <span>La Benchmark Suite completa (esecuzione modelli locali, Blender 3D, Three.js Node sandbox, Agenti e SQLite) richiede l'eseguibile desktop nativo <b>KikkoderisoPrism.exe</b>.</span>
        </div>
      )}

      {/* ===================================================================== */}
      {/* TAB 1: SETUP & LAUNCH (AUTOMATIC BY DEFAULT — ZERO GUESSWORK!)        */}
      {/* ===================================================================== */}
      {tab === "studio3d" && nativeChat &&
        <PrismStudio3D chat={w.chat} mode="benchmark" disabled={running || w.chat.phase !== null}/>}
      {tab === "setup" && (
        <>
          {/* Crystal-clear 3-step guide */}
          <div className="bench-howto">
            <div className="bench-howto-step">
              <span className="bench-howto-num">1</span>
              <div><b>Scegli i modelli</b>Spunta uno o più modelli installati (o Cloud) da mettere alla prova uno dopo l'altro.</div>
            </div>
            <div className="bench-howto-step">
              <span className="bench-howto-num">2</span>
              <div><b>Scegli la prova</b>Lampo (8 prove su tutti i pilastri), Solo 3D Blender+Three.js, Standard o Mostro Completo.</div>
            </div>
            <div className="bench-howto-step">
              <span className="bench-howto-num">3</span>
              <div><b>Premi Avvia (Automatico)</b>Prism regola contesto e parametri per la tua GPU, esegue i test live e svuota la VRAM alla fine.</div>
            </div>
          </div>

          {/* Live tool readiness strip */}
          {overview && (
            <div className="bench-tools-strip">
              <span style={{ color: "var(--muted)", marginRight: ".3em" }}>Motori pronti:</span>
              <span className={`bench-tool-chip ${overview.tools.blender.available ? "ok" : "warn"}`}>
                <Box /> Blender {overview.tools.blender.available ? (overview.tools.blender.version || "Pronto") : "Assente"}
              </span>
              <span className={`bench-tool-chip ${overview.tools.threejs.available ? "ok" : "warn"}`}>
                <Layers /> Three.js + Node {overview.tools.threejs.available ? "Pronto" : "Assente"}
              </span>
              {overview.tools.chrome_cdp && (
                <span className={`bench-tool-chip ${overview.tools.chrome_cdp.available ? "ok" : "warn"}`}>
                  <Eye /> Chrome CDP {overview.tools.chrome_cdp.available ? "Pronto" : "Assente"}
                </span>
              )}
              <span className="bench-tool-chip ok">
                <Code2 /> Python {overview.tools.python.version} + SQLite
              </span>
              {overview.tools.hardware.gpu_name && (
                <span className="bench-tool-chip ok" style={{ marginLeft: "auto" }}>
                  {overview.tools.hardware.gpu_name} · {overview.tools.hardware.usable_vram_gb} GiB usabili
                </span>
              )}
            </div>
          )}

          {/* 1. Model Selector (Zero LM Studio — native local + DPAPI Cloud) */}
          <div className="bench-section">
            <div className="bench-section-head">
              <h3>1 · Scegli i Modelli ({selectedModelKeys.length} selezionati)</h3>
              <div className="core-inline-controls">
                <button
                  type="button"
                  className="core-btn"
                  onClick={() => setSelectedModelKeys(candidateModels.filter(m => m.kind === "local").map(m => m.model_key))}
                >
                  Tutti locali
                </button>
                <button type="button" className="core-btn" onClick={() => setSelectedModelKeys([])}>Azzera</button>
              </div>
            </div>
            {candidateModels.length === 0 ? (
              <p className="core-subline">Nessun modello installato nella libreria locale. Vai in Modelli o imposta una chiave Cloud in Impostazioni.</p>
            ) : (
              <div className="bench-model-grid">
                {candidateModels.map(m => {
                  const checked = selectedModelKeys.includes(m.model_key);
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
                          {m.kind === "cloud"
                            ? `CLOUD DPAPI · 0 VRAM`
                            : `${m.engine} · ${m.quant || "GGUF"}${m.size_bytes > 0 ? ` · ${(m.size_bytes / (1024 ** 3)).toFixed(1)} GiB` : ""}${m.vision ? " · Vision" : ""}`}
                        </small>
                      </div>
                    </label>
                  );
                })}
              </div>
            )}
          </div>

          {/* 2. Simple Preset Selector + Optional Pillar Filter */}
          <div className="bench-section">
            <div className="bench-section-head">
              <h3>2 · Scegli il Tipo di Prova ({effectiveSetupTasks.length} task)</h3>
              <button type="button" className="core-btn" onClick={() => setShowPillarPicker(v => !v)}>
                <SlidersHorizontal /> {showPillarPicker ? "Nascondi pilastri" : "Scegli pilastri"}
              </button>
            </div>
            <div className="bench-pack-row">
              {(overview?.packs ?? []).filter(p => p.id !== "custom").map(p => (
                <button
                  key={p.id}
                  type="button"
                  className="bench-pack-btn"
                  aria-pressed={!preset3dOnly && pack === p.id}
                  onClick={() => {
                    setPreset3dOnly(false);
                    setPack(p.id);
                    setSelectedTaskIds([]);
                    setSelectedPillars(["speed", "coding", "tools", "computer_use", "long_context", "enterprise", "blender_3d", "threejs"]);
                  }}
                >
                  <strong>{lang === "it" ? p.label_it : p.label_en}</strong>
                  <small>{lang === "it" ? p.desc_it : p.desc_en}</small>
                </button>
              ))}
              <button
                type="button"
                className="bench-pack-btn"
                aria-pressed={preset3dOnly}
                onClick={() => {
                  setPreset3dOnly(true);
                  setPack("full");
                  setSelectedTaskIds([]);
                  setSelectedPillars(["blender_3d", "threejs"]);
                }}
              >
                <strong>Solo 3D & Web/Anim · Blender + Three.js + Chrome (10 task)</strong>
                <small>5 sfide Blender 3D + 3 scene Three.js WebGL + Sito Web interattivo e Animazione procedurale live in Chrome CDP.</small>
              </button>
            </div>

            {(showPillarPicker || pack === "custom") && (
              <>
                <div className="bench-pillar-chips">
                  {(overview?.pillars ?? []).map(pil => {
                    const on = selectedPillars.includes(pil.id);
                    const count = (overview?.tasks ?? []).filter(t => t.pillar === pil.id).length;
                    return (
                      <button
                        key={pil.id}
                        type="button"
                        className="bench-pillar-chip"
                        aria-pressed={on}
                        title={lang === "it" ? pil.desc_it : pil.desc_en}
                        onClick={() => {
                          setPreset3dOnly(false);
                          setSelectedPillars(prev =>
                            prev.includes(pil.id) ? prev.filter(x => x !== pil.id) : [...prev, pil.id],
                          );
                        }}
                      >
                        {on && <Check />} {lang === "it" ? pil.label_it : pil.label_en} ({count})
                      </button>
                    );
                  })}
                  <button
                    type="button"
                    className="bench-pillar-chip"
                    aria-pressed={pack === "custom"}
                    onClick={() => { setPreset3dOnly(false); setPack(pack === "custom" ? "quick" : "custom"); }}
                  >
                    Singoli task…
                  </button>
                </div>

                {pack === "custom" && overview && (
                  <div className="bench-task-checklist">
                    {overview.tasks.map(t => {
                      const checked = selectedTaskIds.length === 0 ? selectedPillars.includes(t.pillar) : selectedTaskIds.includes(t.task_id);
                      return (
                        <label key={t.task_id} className="bench-task-item" title={t.reference_hint}>
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => {
                              setSelectedTaskIds(prev => {
                                const base = prev.length === 0
                                  ? overview.tasks.filter(x => selectedPillars.includes(x.pillar)).map(x => x.task_id)
                                  : prev;
                                return base.includes(t.task_id) ? base.filter(id => id !== t.task_id) : [...base, t.task_id];
                              });
                            }}
                          />
                          <span>[{t.pillar}] {t.title_it}</span>
                          <i className={`bench-diff ${t.difficulty}`}>{t.difficulty}</i>
                        </label>
                      );
                    })}
                  </div>
                )}
              </>
            )}
          </div>

          {/* 3. Automatic Parameters Bar (Advanced knobs hidden unless expanded!) */}
          <div className="bench-auto-bar">
            <div className="bench-auto-summary">
              <Sparkles style={{ color: "var(--green)" }} />
              {autoParams ? (
                <span>
                  <b>Modalità Automatica attiva</b> · Context <b>{formatContextLabel(activeCtxSize)}</b> · Seed <b>{activeSeed}</b> · T=<b>{activeTemp}</b> · Max <b>{activeMaxTokens}</b> tok · <b>{activeRepeats}×</b>
                </span>
              ) : (
                <span>
                  <b>Modalità Manuale</b> · Context <b>{formatContextLabel(activeCtxSize)}</b> · Seed <b>{activeSeed}</b> · T=<b>{activeTemp}</b> · Max <b>{activeMaxTokens}</b> tok · <b>{activeRepeats}×</b>
                </span>
              )}
            </div>
            <div className="core-inline-controls">
              {!autoParams && (
                <button type="button" className="core-btn green" onClick={() => { setAutoParams(true); setShowAdvanced(false); }}>
                  <Sparkles /> Ripristina Automatico
                </button>
              )}
              <button
                type="button"
                className="core-btn"
                onClick={() => {
                  const next = !showAdvanced;
                  setShowAdvanced(next);
                  if (next && autoParams) {
                    setCtxSize(autoComputed.ctxSize);
                    setSeed(autoComputed.seed);
                    setTemperature(autoComputed.temperature);
                    setMaxTokens(autoComputed.maxTokens);
                    setRepeats(autoComputed.repeats);
                  }
                }}
              >
                <SlidersHorizontal /> {showAdvanced ? "Chiudi avanzati" : "Parametri avanzati"}
              </button>
            </div>
          </div>

          {showAdvanced && (
            <div className="bench-section">
              <div className="bench-section-head">
                <h3>Parametri Avanzati (opzionali)</h3>
                <label style={{ display: "inline-flex", alignItems: "center", gap: ".4em", fontSize: ".86em", cursor: "pointer" }}>
                  <input type="checkbox" checked={autoParams} style={{ accentColor: "var(--green)" }} onChange={e => setAutoParams(e.target.checked)} />
                  Gestione automatica consigliata
                </label>
              </div>
              <div className="bench-params-grid">
                <label className="bench-field">
                  <span>Titolo sfida (opzionale)</span>
                  <input type="text" value={title} onChange={e => setTitle(e.target.value)} placeholder="es. Qwen4 vs Holo · RTX 4080" />
                </label>
                <label className="bench-field">
                  <span>Context Window</span>
                  <select value={activeCtxSize} onChange={e => { setAutoParams(false); setCtxSize(Number(e.target.value)); }}>
                    {CONTEXT_SIZES.map(c => <option key={c} value={c}>{formatContextLabel(c)}</option>)}
                  </select>
                </label>
                <label className="bench-field">
                  <span>Seed deterministico</span>
                  <input type="number" value={activeSeed} onChange={e => { setAutoParams(false); setSeed(Number(e.target.value) || 42); }} />
                </label>
                <label className="bench-field">
                  <span>Temperatura</span>
                  <input type="number" step="0.1" min="0" max="1.2" value={activeTemp} onChange={e => { setAutoParams(false); setTemperature(Number(e.target.value)); }} />
                </label>
                <label className="bench-field">
                  <span>Max Token / Task</span>
                  <select value={activeMaxTokens} onChange={e => { setAutoParams(false); setMaxTokens(Number(e.target.value)); }}>
                    {[2048, 3072, 4096, 6144, 8192].map(n => <option key={n} value={n}>{n}</option>)}
                  </select>
                </label>
                <label className="bench-field">
                  <span>Ripetizioni (McNemar)</span>
                  <select value={activeRepeats} onChange={e => { setAutoParams(false); setRepeats(Number(e.target.value)); }}>
                    <option value={1}>1× (Veloce · T=0)</option>
                    <option value={3}>3× (Media statistica)</option>
                  </select>
                </label>
              </div>
            </div>
          )}

          {/* Launch Bar */}
          <div className="bench-launch-bar">
            <div className="bench-launch-meta">
              <span><b>{selectedModelKeys.length} modelli</b> × <b>{effectiveSetupTasks.length} prove</b> = <b>{selectedModelKeys.length * effectiveSetupTasks.length * activeRepeats} test automatici</b></span>
              <span>Un modello alla volta · <b>scaricamento VRAM automatico</b> garantito · salvataggio immediato in SQLite.</span>
            </div>
            <button
              type="button"
              className="hw-scan-btn"
              disabled={!nativeChat || running || selectedModelKeys.length === 0 || effectiveSetupTasks.length === 0}
              onClick={() => void handleStartNew()}
            >
              <Play /> {autoParams ? "Avvia Test Automatico" : "Avvia Benchmark Suite"}
            </button>
          </div>
        </>
      )}

      {/* ===================================================================== */}
      {/* TAB 2: LIVE EXECUTION COCKPIT                                         */}
      {/* ===================================================================== */}
      {tab === "live" && (
        <>
          {!report ? (
            <div className="hw-idle-hint"><Activity /><span>Nessuna sessione attiva. Configura e avvia una sfida da <b>Nuova sfida</b>.</span></div>
          ) : (
            <>
              <div className={`bench-live-banner${running ? "" : " idle"}`}>
                <div className="bench-launch-meta">
                  <b>{running ? liveStatusMsg || "Esecuzione in corso…" : `Sessione: ${report.session.title} (${report.session.status.toUpperCase()})`}</b>
                  <span>Progresso: <b>{report.progress.completed}/{report.progress.total}</b> ({report.progress.pct.toFixed(1)}%) · Context {formatContextLabel(report.session.ctx_size)} · Seed {report.session.seed}</span>
                </div>
                <div className="bench-live-ctrls">
                  {running ? (
                    <>
                      <button type="button" className="core-btn" onClick={() => { pauseRef.current = true; setLiveStatusMsg("Pausa al termine del task corrente…"); }}>
                        <Pause /> Pausa
                      </button>
                      <button type="button" className="core-btn" style={{ color: "var(--pink)", borderColor: "#e06c7566" }} onClick={() => { stopRef.current = true; setLiveStatusMsg("Arresto e scaricamento VRAM…"); }}>
                        <Square /> Stop & Libera VRAM
                      </button>
                    </>
                  ) : report.progress.completed < report.progress.total ? (
                    <button type="button" className="core-btn green" onClick={() => void runSessionQueue(report)}>
                      <Play /> Riprendi task mancanti
                    </button>
                  ) : (
                    <button type="button" className="core-btn green" onClick={() => setTab("ranking")}>
                      <Award /> Apri Classifica & Galleria
                    </button>
                  )}
                </div>
              </div>

              {/* Real-time Telemetry KPI Strip */}
              {(() => {
                const lead = report.leaderboard.find(m => m.model_key === activeModelKey) ?? report.leaderboard[0];
                const mm = String(Math.floor(elapsedSec / 60)).padStart(2, "0");
                const ss = String(elapsedSec % 60).padStart(2, "0");
                return (
                  <div className="bench-live-kpis">
                    <div className="bench-kpi"><span>Cronometro</span><strong>{running ? `${mm}:${ss}` : `${((lead?.total_duration_ms ?? 0) / 1000).toFixed(1)}s`}</strong></div>
                    <div className="bench-kpi"><span>Score Parziale</span><strong className="green">{lead ? `${lead.overall_score.toFixed(1)}%` : "—"}</strong></div>
                    <div className="bench-kpi"><span>Velocità Reale</span><strong>{lead?.mean_tps != null ? `${lead.mean_tps.toFixed(1)} tok/s` : "Misurazione…"}</strong></div>
                    <div className="bench-kpi"><span>TTFT Mediano</span><strong>{lead?.median_ttft_ms != null ? `${Math.round(lead.median_ttft_ms)} ms` : "—"}</strong></div>
                    <div className="bench-kpi"><span>VRAM Picco</span><strong>{lead?.peak_vram_mib ? `${(lead.peak_vram_mib / 1024).toFixed(1)} GiB` : "—"}</strong></div>
                  </div>
                );
              })()}

              <progress className="chat-progress" max={100} value={report.progress.pct} />

              <div className="bench-section">
                <div className="bench-section-head">
                  <h3>Matrice Live Modelli × Task (clicca una cella per aprirla in Galleria)</h3>
                </div>
                <div className="bench-heatmap">
                  {report.leaderboard.map(m => (
                    <div key={m.model_key} className="bench-lane">
                      <span className="bench-lane-name" title={m.display_name}>{m.display_name}</span>
                      <div className="bench-cells">
                        {report.tasks.map(t => {
                          const cell = report.matrix[t.task_id]?.[m.model_key];
                          const isNow = running && activeModelKey === m.model_key && activeTaskId === t.task_id;
                          const st = isNow ? "running" : (cell?.status ?? "pending");
                          const tip = `${t.title_it} [${t.pillar}] — ${st.toUpperCase()}${cell?.effective_score != null ? ` (${Math.round(cell.effective_score * 100)}%)` : ""}`;
                          return (
                            <button
                              key={t.task_id}
                              type="button"
                              className={`bench-cell ${st}`}
                              title={tip}
                              onClick={() => { setSelectedGalleryTask(t.task_id); setTab("gallery"); }}
                            >
                              {statusGlyph(st)}
                            </button>
                          );
                        })}
                      </div>
                      <b style={{ fontSize: ".88em", color: "var(--green)" }}>{m.overall_score.toFixed(1)}%</b>
                    </div>
                  ))}
                </div>
              </div>

              {/* Live Latest-Completed Task Preview (shows Blender 3D / Three.js / Checks immediately!) */}
              {lastDoneCell && (() => {
                const tMeta = report.tasks.find(t => t.task_id === lastDoneCell.taskId);
                const mMeta = report.leaderboard.find(m => m.model_key === lastDoneCell.modelKey);
                if (!tMeta || !mMeta) return null;
                return (
                  <div className="bench-section">
                    <div className="bench-section-head">
                      <h3>Ultimo Risultato Completato Live · [{tMeta.pillar.toUpperCase()}] {tMeta.title_it}</h3>
                      <button type="button" className="core-btn" onClick={() => { setSelectedGalleryTask(tMeta.task_id); setTab("gallery"); }}>
                        <Eye /> Apri in Galleria
                      </button>
                    </div>
                    <GalleryArtifactCard
                      sessionId={report.session.session_id}
                      modelKey={mMeta.model_key}
                      displayName={mMeta.display_name}
                      taskId={tMeta.task_id}
                      taskKind={tMeta.kind}
                      cell={report.matrix[tMeta.task_id]?.[mMeta.model_key]}
                      onVote={stars => void handleVote(mMeta.model_key, tMeta.task_id, stars)}
                      onZoom={(url, label) => setLightbox({ url, label })}
                      onOpenBlender={() => void openBenchBlender(report.session.session_id, mMeta.model_key, tMeta.task_id).catch(e => setError(String(e)))}
                      onSaveThreeHtml={(fn, htmlStr) => void handleSaveThreeHtml(fn, htmlStr)}
                    />
                  </div>
                );
              })()}
            </>
          )}
        </>
      )}

      {/* ===================================================================== */}
      {/* TAB 3: LEADERBOARD, 8-AXIS RADAR & PARETO FRONTIER                    */}
      {/* ===================================================================== */}
      {tab === "ranking" && (
        <>
          {!report ? (
            <div className="hw-idle-hint">
              <Award />
              <span>Nessun modello ancora testato. Avvia una prova automatica e i risultati appariranno subito confrontati qui.</span>
              <button type="button" className="core-btn green" style={{ marginLeft: "auto" }} onClick={() => setTab("setup")}>
                <Plus /> Avvia la prima prova
              </button>
            </div>
          ) : (
            <>
              {/* Automatic Global Profile Switcher OR Return-to-Global bar */}
              {((report.available_profiles && report.available_profiles.length > 0) || !report.session.session_id.startsWith("global:")) && (
                <div className="bench-profile-bar">
                  <div className="bench-profile-pills">
                    {!report.session.session_id.startsWith("global:") ? (
                      <>
                        <span style={{ fontSize: ".82em", color: "var(--muted)" }}>Stai visualizzando una singola scansione dello storico.</span>
                        <button type="button" className="core-btn green" onClick={() => void handleSelectGlobalProfile("auto")}>
                          <Award /> Torna alla Classifica Automatica (tutti i modelli)
                        </button>
                      </>
                    ) : (
                      <>
                        <span style={{ fontSize: ".8em", color: "var(--muted)", marginRight: ".2em" }}>Confronto automatico per prova:</span>
                        {(report.available_profiles ?? []).map(pr => {
                          const currentGlobalId = report.session.session_id.replace(/^global:/, "");
                          return (
                            <button
                              key={pr.profile_id}
                              type="button"
                              className="bench-profile-pill"
                              aria-pressed={currentGlobalId === pr.profile_id}
                              onClick={() => void handleSelectGlobalProfile(pr.profile_id)}
                            >
                              <span>{formatSuiteProfileLabel(pr.pack, pr.task_count, pr.pillars)}</span>
                              <small>({pr.model_count} {pr.model_count === 1 ? "modello" : "modelli"})</small>
                            </button>
                          );
                        })}
                      </>
                    )}
                  </div>
                  <button type="button" className="core-btn green" onClick={() => setTab("setup")}>
                    <Plus /> Testa altro modello
                  </button>
                </div>
              )}

              {/* Clear Session & Pack Identity Banner */}
              <div className="bench-session-banner">
                <div className="bench-session-banner-main">
                  <div className="bench-session-banner-title">
                    <span className="core-pill fit-perfect">
                      {formatSuiteProfileLabel(report.session.pack, report.tasks.length, report.pillars.map(p => p.id))}
                    </span>
                    <strong>{report.session.title}</strong>
                  </div>
                  <div className="bench-session-banner-meta">
                    <span>Aggiornato <b>{formatShortDate(report.session.created_at)}</b></span>
                    <span>Context <b>{formatContextLabel(report.session.ctx_size)}</b></span>
                    <span>Seed <b>{report.session.seed}</b></span>
                    <span>Completati <b>{report.progress.completed}/{report.progress.total}</b></span>
                    <span>Pilastri: <b>{report.pillars.map(p => (lang === "it" ? p.label_it : p.label_en)).join(", ")}</b></span>
                  </div>
                </div>
                <div className="core-inline-controls">
                  {(["html", "md", "csv", "json"] as ExportFormat[]).map(f => (
                    <button key={f} type="button" className="core-btn green" onClick={() => void handleExport(report.session.session_id, f)}>
                      <Download /> {f.toUpperCase()}
                    </button>
                  ))}
                </div>
              </div>

              {/* Podium Top 3 */}
              <div className="bench-podium">
                {report.leaderboard.slice(0, 3).map(m => (
                  <div key={m.model_key} className={`bench-podium-card rank-${m.rank}`}>
                    <div className="bench-podium-top">
                      <span className="bench-podium-rank">#{m.rank}</span>
                      <span className="bench-podium-score">{m.overall_score.toFixed(1)}%</span>
                    </div>
                    <div className="bench-podium-name" title={m.display_name}>{m.display_name}</div>
                    <div className="bench-podium-meta">
                      <span>IC95 [{m.ci_low.toFixed(1)}–{m.ci_high.toFixed(1)}]</span>
                      <span>{m.mean_tps != null ? `${m.mean_tps.toFixed(1)} tok/s` : "— tok/s"}</span>
                      <span>{m.peak_vram_mib != null ? (m.kind === "cloud" ? "Cloud 0G" : `${(m.peak_vram_mib / 1024).toFixed(1)} GiB`) : "—"}</span>
                      {m.mean_stars != null && <span style={{ color: "#f2c14e" }}>★ {m.mean_stars.toFixed(1)}</span>}
                      {(m.error_count ?? 0) > 0 && (
                        <span className="bench-warn-pill" title="Uno o più task sono falliti per errore tecnico/connessione e valgono 0%.">
                          <AlertTriangle size={12} /> {m.error_count} err
                        </span>
                      )}
                    </div>
                  </div>
                ))}
              </div>

              {/* 8-Axis Radar + Pareto Speed/Quality */}
              <div className="bench-charts-grid">
                <div className="bench-section">
                  <div className="bench-section-head"><h3>Radar 8 Pilastri</h3></div>
                  <BenchRadarChart pillars={report.pillars} models={report.leaderboard} lang={lang} />
                </div>
                <div className="bench-section">
                  <div className="bench-section-head"><h3>Frontiera Pareto · Velocità vs Qualità</h3></div>
                  <BenchParetoChart models={report.leaderboard} />
                </div>
              </div>

              {/* Full Metrics & Pillar Table */}
              <div className="bench-section">
                <div className="bench-section-head">
                  <h3>Classifica Completa & Efficienza VRAM</h3>
                  <div className="core-inline-controls">
                    {(["html", "md", "csv", "json"] as ExportFormat[]).map(f => (
                      <button key={f} type="button" className="core-btn" onClick={() => void handleExport(report.session.session_id, f)}>
                        <Download /> {f.toUpperCase()}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="bench-table-wrap">
                  <table className="bench-table">
                    <thead>
                      <tr>
                        <th>#</th>
                        <th>Modello</th>
                        <th>Score</th>
                        <th>IC 95%</th>
                        <th>Auto</th>
                        <th>★</th>
                        <th>tok/s</th>
                        <th>TTFT</th>
                        <th>VRAM</th>
                        <th>Score/GiB</th>
                        {report.pillars.map(p => <th key={p.id}>{lang === "it" ? p.short_it : p.short_en}</th>)}
                      </tr>
                    </thead>
                    <tbody>
                      {report.leaderboard.map(m => (
                        <tr key={m.model_key}>
                          <td><b>#{m.rank}</b></td>
                          <td>
                            <b>{m.display_name}</b>
                            {(m.error_count ?? 0) > 0 && (
                              <span className="bench-warn-pill" style={{ marginLeft: ".45em" }} title="Task interrotti da errore tecnico (contati come 0%)">
                                <AlertTriangle size={11} /> {m.error_count} err
                              </span>
                            )}
                          </td>
                          <td className="green"><b>{m.overall_score.toFixed(1)}%</b></td>
                          <td>[{m.ci_low.toFixed(0)}–{m.ci_high.toFixed(0)}]</td>
                          <td>{m.auto_score.toFixed(1)}%</td>
                          <td style={{ color: "#f2c14e" }}>{m.mean_stars != null ? m.mean_stars.toFixed(1) : "—"}</td>
                          <td>{m.mean_tps != null ? m.mean_tps.toFixed(1) : "—"}</td>
                          <td>{m.median_ttft_ms != null ? `${Math.round(m.median_ttft_ms)}ms` : "—"}</td>
                          <td>{m.kind === "cloud" ? "0 (Cloud)" : m.peak_vram_mib ? `${(m.peak_vram_mib / 1024).toFixed(1)}G` : "—"}</td>
                          <td>{m.score_per_gib != null ? m.score_per_gib.toFixed(1) : "—"}</td>
                          {report.pillars.map(p => {
                            const val = m.pillar_scores[p.id];
                            return <td key={p.id}>{val != null ? `${val.toFixed(0)}%` : "—"}</td>;
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </>
          )}
        </>
      )}

      {/* ===================================================================== */}
      {/* TAB 4: SIDE-BY-SIDE 3D / VISUAL / AGENT GALLERY & INSPECTOR           */}
      {/* ===================================================================== */}
      {tab === "gallery" && (
        <>
          {!report ? (
            <div className="hw-idle-hint"><Eye /><span>Nessuna sessione selezionata.</span></div>
          ) : (
            <>
              <div className="bench-gallery-bar">
                <div className="bench-pillar-chips">
                  <button type="button" className="bench-pillar-chip" aria-pressed={galleryPillar === "all"} onClick={() => setGalleryPillar("all")}>Tutti</button>
                  {report.pillars.map(p => (
                    <button key={p.id} type="button" className="bench-pillar-chip" aria-pressed={galleryPillar === p.id} onClick={() => setGalleryPillar(p.id)}>
                      {lang === "it" ? p.label_it : p.label_en}
                    </button>
                  ))}
                </div>
                <div className="core-chip-group">
                  {([
                    ["all", "Tutti"],
                    ["3d", "3D & Visuali"],
                    ["diff", "Dove differiscono"],
                    ["errors", "Solo errori"],
                  ] as const).map(([fId, fLbl]) => (
                    <button key={fId} type="button" className="core-chip" aria-pressed={galleryFilter === fId} onClick={() => setGalleryFilter(fId)}>
                      {fLbl}
                    </button>
                  ))}
                </div>
              </div>

              <div className="bench-task-strip">
                {galleryTasks.map(t => (
                  <button
                    key={t.task_id}
                    type="button"
                    className="bench-task-pill"
                    aria-pressed={currentGalleryTask?.task_id === t.task_id}
                    onClick={() => setSelectedGalleryTask(t.task_id)}
                  >
                    [{t.pillar}] {t.title_it}
                  </button>
                ))}
              </div>

              {currentGalleryTask ? (
                <>
                  <div className="core-budget-banner">
                    <strong>[{currentGalleryTask.pillar.toUpperCase()}] {currentGalleryTask.title_it}</strong>
                    <p>{currentGalleryTask.reference_hint}</p>
                  </div>
                  <div className="bench-gallery-grid">
                    {report.leaderboard.map(m => (
                      <GalleryArtifactCard
                        key={`${m.model_key}:${currentGalleryTask.task_id}`}
                        sessionId={report.session.session_id}
                        modelKey={m.model_key}
                        displayName={m.display_name}
                        taskId={currentGalleryTask.task_id}
                        taskKind={currentGalleryTask.kind}
                        cell={report.matrix[currentGalleryTask.task_id]?.[m.model_key]}
                        onVote={stars => void handleVote(m.model_key, currentGalleryTask.task_id, stars)}
                        onZoom={(url, label) => setLightbox({ url, label })}
                        onOpenBlender={() => void openBenchBlender(report.session.session_id, m.model_key, currentGalleryTask.task_id).catch(e => setError(String(e)))}
                        onSaveThreeHtml={(fn, htmlStr) => void handleSaveThreeHtml(fn, htmlStr)}
                      />
                    ))}
                  </div>
                </>
              ) : (
                <div className="hw-idle-hint"><span>Nessun task corrisponde ai filtri selezionati.</span></div>
              )}
            </>
          )}
        </>
      )}

      {/* ===================================================================== */}
      {/* TAB 5: 1v1 DUEL & QUANTIZATION STATISTICAL LAB (McNemar + Holm)       */}
      {/* ===================================================================== */}
      {tab === "duel" && (
        <>
          {!report || report.leaderboard.length < 2 ? (
            <div className="hw-idle-hint"><Swords /><span>Servono almeno 2 modelli testati sullo stesso tipo di prova per attivare il Duello 1v1 e l'Analisi Quantizzazioni.</span></div>
          ) : (
            <>
              <div className="bench-section">
                <div className="bench-section-head">
                  <h3>Duello Testa a Testa 1v1</h3>
                  <div className="core-inline-controls">
                    <select className="settings-select" value={duelA} onChange={e => setDuelA(e.target.value)}>
                      {report.leaderboard.map(m => <option key={m.model_key} value={m.model_key}>A: {m.display_name}</option>)}
                    </select>
                    <span className="pink">VS</span>
                    <select className="settings-select" value={duelB} onChange={e => setDuelB(e.target.value)}>
                      {report.leaderboard.map(m => <option key={m.model_key} value={m.model_key}>B: {m.display_name}</option>)}
                    </select>
                  </div>
                </div>
                {duelReport && (
                  <>
                    <div className="core-meta">
                      <span>Delta Score: <b className={duelReport.score_delta >= 0 ? "green" : "pink"}>{duelReport.score_delta > 0 ? "+" : ""}{duelReport.score_delta.toFixed(1)} pt</b></span>
                      <span>Vittorie A: <b>{duelReport.wins_a}</b></span>
                      <span>Vittorie B: <b>{duelReport.wins_b}</b></span>
                      <span>Pareggi: <b>{duelReport.ties}</b></span>
                      <span>Sign-test p = <b>{duelReport.sign_test_p.toFixed(4)}</b> {duelReport.significant ? "(Significativo p<0.05)" : "(Non significativo)"}</span>
                    </div>
                    <div className="bench-charts-grid">
                      <BenchRadarChart pillars={report.pillars} models={[duelReport.model_a, duelReport.model_b]} size={250} lang={lang} />
                      <PillarDeltaBars duel={duelReport} />
                    </div>
                    {duelReport.divergent_tasks.length > 0 && (
                      <div className="bench-table-wrap">
                        <table className="bench-table">
                          <thead><tr><th>Task divergente</th><th>Pilastro</th><th>A</th><th>B</th><th>Vincitore</th></tr></thead>
                          <tbody>
                            {duelReport.divergent_tasks.map(dt => (
                              <tr key={dt.task_id} style={{ cursor: "pointer" }} onClick={() => { setSelectedGalleryTask(dt.task_id); setTab("gallery"); }}>
                                <td><b>{dt.title_it}</b></td>
                                <td>{dt.pillar}</td>
                                <td>{dt.score_a.toFixed(0)}%</td>
                                <td>{dt.score_b.toFixed(0)}%</td>
                                <td className={dt.winner === "a" ? "green" : "pink"}><b>{dt.winner === "a" ? duelReport.model_a.display_name : duelReport.model_b.display_name}</b></td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </>
                )}
              </div>

              {/* Quantization Statistical Comparison */}
              <div className="bench-section">
                <div className="bench-section-head">
                  <h3>Laboratorio Quantizzazioni (Bootstrap 95% IC · McNemar · Holm)</h3>
                  <select className="settings-select" value={quantRef || quantReport?.reference?.model_key || ""} onChange={e => setQuantRef(e.target.value)}>
                    {report.leaderboard.filter(m => m.kind === "local").map(m => (
                      <option key={m.model_key} value={m.model_key}>Riferimento: {m.display_name}</option>
                    ))}
                  </select>
                </div>
                {quantReport?.available && quantReport.reference ? (
                  <div className="bench-table-wrap">
                    <p className="core-subline">
                      Riferimento: <b>{quantReport.reference.display_name}</b> ({quantReport.reference.quant || "—"} · {quantReport.reference.bpw.toFixed(2)} bpw · Score <b>{quantReport.reference.score.toFixed(1)}%</b>)
                    </p>
                    <table className="bench-table">
                      <thead>
                        <tr><th>Modello / Quant</th><th>BPW</th><th>VRAM</th><th>tok/s</th><th>Score</th><th>Delta (IC95)</th><th>W/L</th><th>p-Holm</th><th>Soglia min</th><th>Verdetto</th></tr>
                      </thead>
                      <tbody>
                        {quantReport.rows.map(r => (
                          <tr key={r.model_key}>
                            <td><b>{r.display_name}</b></td>
                            <td>{r.bpw.toFixed(2)}</td>
                            <td>{r.vram_mib ? `${(r.vram_mib / 1024).toFixed(1)}G` : "—"}</td>
                            <td>{r.mean_tps != null ? r.mean_tps.toFixed(1) : "—"}</td>
                            <td>{r.score.toFixed(1)}%</td>
                            <td>{r.diff_pct > 0 ? "+" : ""}{r.diff_pct.toFixed(1)} [{r.diff_ci_low.toFixed(1)}, {r.diff_ci_high.toFixed(1)}]</td>
                            <td>+{r.wins_vs_ref}/-{r.losses_vs_ref}</td>
                            <td>{r.p_holm.toFixed(4)}</td>
                            <td>{r.min_detectable_gap != null ? `±${r.min_detectable_gap}pt` : "—"}</td>
                            <td>
                              <span className={`bench-verdict-pill ${r.verdict}`}>
                                {r.verdict === "real_loss" ? "PERDITA REALE" : r.verdict === "real_gain" ? "GUADAGNO REALE" : "RUMORE"}
                              </span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <p className="core-subline">Servono almeno 2 modelli locali completati per il confronto statistico tra quantizzazioni.</p>
                )}
              </div>
            </>
          )}
        </>
      )}

      {/* ===================================================================== */}
      {/* TAB 6: CLEAN PER-MODEL SCAN HISTORY (NO SYNTHETIC COMPARISONS!)       */}
      {/* ===================================================================== */}
      {tab === "history" && (
        <div className="bench-section">
          <div className="bench-section-head">
            <h3>Storico Scansioni Modelli ({sessions.length})</h3>
            <div className="core-inline-controls">
              <button type="button" className="core-btn green" onClick={() => { void handleSelectGlobalProfile("auto"); setTab("ranking"); }}>
                <Award /> Classifica Automatica
              </button>
              <button type="button" className="core-btn" onClick={() => void refreshData()}>
                <RefreshCw /> Aggiorna
              </button>
            </div>
          </div>
          <p className="core-subline">
            Qui trovi solo le scansioni reali eseguite sui singoli modelli. Ogni prova completata entra automaticamente nella classifica confrontata su <b>Classifica &amp; Radar</b>.
          </p>
          {sessions.length === 0 ? (
            <p className="core-subline">Nessuna scansione salvata. Avvia la tua prima prova da <b>+ Nuova prova</b>.</p>
          ) : (
            <div className="core-cards">
              {sessions.map(s => {
                const incomplete = s.completed_cells < s.total_cells;
                const modelHeadline = s.models && s.models.length > 0 ? s.models.join(" · ") : s.title;
                return (
                  <div key={s.session_id} className="core-card">
                    <div className="core-card-head">
                      <div className="core-card-title">
                        <strong>{modelHeadline}</strong>
                        <small>{s.title !== modelHeadline ? `${s.title} · ` : ""}{formatShortDate(s.created_at)} · ctx {formatContextLabel(s.ctx_size)} · seed {s.seed}</small>
                      </div>
                      <div className="core-badges">
                        <span className="core-pill fit-perfect">{formatSuiteProfileLabel(s.pack, s.task_count, s.pillars)}</span>
                        <span className={`core-pill ${s.status === "completed" ? "fit-perfect" : "fit-tight"}`}>{s.status.toUpperCase()}</span>
                        <span className="core-pill">{s.completed_cells}/{s.total_cells}</span>
                        {s.top_score != null && <span className="core-pill fit-good">Score: {s.top_score}%</span>}
                      </div>
                    </div>
                    <div className="core-card-actions">
                      <button type="button" className="core-btn green" onClick={() => void handleOpenSession(s.session_id, "ranking")}>
                        <Award /> Apri scansione
                      </button>
                      {incomplete && !running && (
                        <button type="button" className="core-btn" onClick={async () => {
                          const rep = await getBenchReport(s.session_id);
                          setReport(rep);
                          await runSessionQueue(rep);
                        }}>
                          <Play /> Riprendi
                        </button>
                      )}
                      <button type="button" className="core-btn" onClick={() => void handleExport(s.session_id, "html")}><Download /> HTML</button>
                      <button type="button" className="core-btn" onClick={() => void handleExport(s.session_id, "md")}><Download /> MD</button>
                      <button type="button" className="core-btn" onClick={() => void handleExport(s.session_id, "csv")}><Download /> CSV</button>
                      <button type="button" className="core-btn" onClick={() => void handleExport(s.session_id, "json")}><Download /> JSON</button>
                      <button type="button" className="core-btn" style={{ marginLeft: "auto", color: "var(--pink)" }} disabled={running && report?.session.session_id === s.session_id} onClick={() => void handleDeleteSession(s.session_id)}>
                        <Trash2 /> Elimina
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* FULLSCREEN LIGHTBOX FOR BLENDER RENDERS */}
      {lightbox && (
        <div className="bench-lightbox" role="dialog" aria-modal="true" onClick={() => setLightbox(null)}>
          <div className="bench-lightbox-bar" onClick={e => e.stopPropagation()}>
            <b>{lightbox.label}</b>
            <button type="button" className="core-btn" onClick={() => setLightbox(null)}><X /> Chiudi</button>
          </div>
          <img src={lightbox.url} alt={lightbox.label} onClick={e => e.stopPropagation()} />
        </div>
      )}
    </div>
  );
}
