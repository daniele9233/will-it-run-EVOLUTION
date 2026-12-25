import { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowUpRight,
  Check,
  ChevronDown,
  ChevronRight,
  Cloud,
  Download,
  Gauge as GaugeIcon,
  HardDrive,
  KeyRound,
  Pause,
  Play,
  Radar,
  RotateCcw,
  Search,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Square,
  Trash2,
  X,
  Zap,
} from "lucide-react";

import { CONTEXT_SIZES, formatContextLabel, nativeChat } from "../lib/chat";
import {
  commitAutoTune,
  deleteAutoTuneProfile,
  downloadBytes,
  deleteCloudKey,
  downloadAction,
  ensureLocalRuntime,
  formatEta,
  getCloudStatus,
  inspectModelFiles,
  listAutoTuneProfiles,
  listDownloads,
  listDraftCandidates,
  listMeasuredBenchmarks,
  measureAutoTuneTrial,
  planAutoTune,
  planDownload,
  runLiveBenchmark,
  saveCloudKey,
  scanHardwareRecommendations,
  searchModels,
  startDownload,
  testCloudKey,
  verdictBadgeClass,
  type AutoTuneProfile,
  type AutoTuneTrial,
  type CloudProviderId,
  type CloudProviderStatus,
  type DiskPlan,
  type DownloadRecord,
  type HardwareRecommendation,
  type MeasuredBenchmark,
  type ModelCard,
  type ModelFileEntry,
} from "../lib/core";
import { t } from "../lib/i18n";
import type { PanelProps } from "./Terminal";

function Switch({ label, options, active, select }: { label: string; options: string[]; active: number; select: (n: number) => void }) {
  return <div className="switch" role="group" aria-label={label}>{options.map((name, i) =>
    <button key={name} type="button" onClick={() => select(i)} aria-pressed={i === active}>{name}</button>)}</div>;
}

function normTuneKey(value: string): string {
  return value.replace(/\\/g, "/").trim().toLowerCase();
}

function indexTuneProfiles(profiles: AutoTuneProfile[]): Record<string, AutoTuneProfile> {
  const map: Record<string, AutoTuneProfile> = {};
  for (const p of profiles) {
    const idKey = normTuneKey(p.model_id);
    map[idKey] = p;
    const stem = idKey.split("/").pop()?.replace(/\.gguf$/i, "") ?? "";
    if (stem && !map[stem]) map[stem] = p;
    const nameKey = normTuneKey(p.model_name);
    if (nameKey && !map[nameKey]) map[nameKey] = p;
  }
  return map;
}

function lookupTuneProfile(
  map: Record<string, AutoTuneProfile>,
  opts: { id?: string | null; name: string; installedPath?: string | null; fallback?: AutoTuneProfile | null },
): AutoTuneProfile | null {
  if (opts.id) {
    const k = normTuneKey(opts.id);
    if (map[k]) return map[k]!;
    const stem = k.split("/").pop()?.replace(/\.gguf$/i, "") ?? "";
    if (stem && map[stem]) return map[stem]!;
  }
  const n = normTuneKey(opts.name);
  if (map[n]) return map[n]!;
  if (opts.installedPath) {
    const stem = normTuneKey(opts.installedPath).split("/").pop()?.replace(/\.gguf$/i, "") ?? "";
    if (stem && map[stem]) return map[stem]!;
  }
  return opts.fallback ?? null;
}

function shortTrialError(err: unknown): string {
  const txt = String(err || "Errore").replace(/^Error:\s*/i, "").trim();
  if (/timeout/i.test(txt)) return "Timeout avvio";
  if (/stopped while loading/i.test(txt)) return "Avvio fallito (VRAM/flag)";
  return txt.length > 48 ? `${txt.slice(0, 45)}…` : txt;
}

function AutoTuneTrialsTable({ trials }: { trials: AutoTuneTrial[] }) {
  if (!trials.length) return null;
  return <div className="autotune-table-wrap">
    <table className="autotune-table">
      <thead>
        <tr>
          <th>Configurazione</th>
          <th>GPU</th>
          <th>KV</th>
          <th>FA</th>
          <th>Ctx</th>
          <th>Draft</th>
          <th>tok/s</th>
          <th>TTFT</th>
          <th>Esito</th>
        </tr>
      </thead>
      <tbody>
        {trials.map((tr, idx) => {
          const c = tr.candidate;
          const gpuLabel = c.gpu_layers === "auto" ? "auto" : c.gpu_layers === "all" ? "100%" : `${c.gpu_layers}L`;
          const draftLabel = c.spec_type && c.spec_type !== "none"
            ? (c.draft_name || c.spec_type)
            : "—";
          return <tr key={`${c.id}-${idx}`} className={tr.winner ? "autotune-winner" : !tr.ok ? "autotune-failed" : undefined}>
            <td title={c.label}>{c.label}</td>
            <td>{gpuLabel}</td>
            <td>{c.kv_cache}</td>
            <td>{c.flash_attn}</td>
            <td>{formatContextLabel(tr.actual_ctx ?? c.ctx_size)}</td>
            <td title={draftLabel}>{draftLabel.length > 16 ? `${draftLabel.slice(0, 14)}…` : draftLabel}</td>
            <td>{tr.ok ? <b>{tr.measured_tps.toFixed(1)}</b> : "—"}</td>
            <td>{tr.ok && tr.ttft_ms != null ? `${Math.round(tr.ttft_ms)}ms` : "—"}</td>
            <td>
              {tr.winner ? (
                <span className="green">★ Vincente</span>
              ) : tr.ok ? (
                tr.spill_mib != null && tr.spill_mib >= 300
                  ? <span className="pink">Spill {Math.round(tr.spill_mib)} MiB</span>
                  : <span className="muted">OK ({tr.score.toFixed(0)})</span>
              ) : (
                <span className="pink" title={tr.error ?? undefined}>{tr.error || "Fallita"}</span>
              )}
            </td>
          </tr>;
        })}
      </tbody>
    </table>
  </div>;
}

function findCatalogModel<T extends { id: string; name: string; recommendedBackend?: string; needsExternal?: boolean }>(
  catalogModels: T[] | undefined,
  opts: { id?: string | null; name: string; installedPath?: string | null; backendHint?: string | null },
): T | undefined {
  if (!catalogModels?.length) return undefined;
  const norm = (s: string) => s.replace(/\\/g, "/").toLowerCase();
  const targetName = opts.name.toLowerCase();
  const targetId = (opts.id || "").toLowerCase();
  const targetPath = opts.installedPath ? norm(opts.installedPath) : "";
  const isQ4 = opts.backendHint === "qwen4_fast" || targetName.includes("qwen4_fast") || targetId.includes("qwen4_fast") || targetId === "qwen4-35b-a3b-fast";

  return catalogModels.find(m => {
    const mid = norm(m.id);
    const mname = m.name.toLowerCase();
    if (targetId && (m.id.toLowerCase() === targetId || mid === norm(targetId))) return true;
    if (mname === targetName) return true;
    if (targetPath && (targetPath.endsWith(`/${mid}`) || targetPath.endsWith(mid))) return true;
    if (isQ4 && m.recommendedBackend === "qwen4_fast") return true;
    return false;
  });
}

// ---------------------------------------------------------------------------
// 1. HARDWARE SCANNER & BEST-MODEL / ENGINE / QUANT ADVISOR (NO DRY SPEC SHEETS)
// ---------------------------------------------------------------------------
export function HardwarePanel(w: PanelProps) {
  const [ctxSize, setCtxSize] = useState(32768);
  const [error, setError] = useState("");
  const [measuringName, setMeasuringName] = useState<string | null>(null);
  const [tuneMap, setTuneMap] = useState<Record<string, AutoTuneProfile>>({});
  const [tuningName, setTuningName] = useState<string | null>(null);
  const [tuningProgress, setTuningProgress] = useState<string>("");
  const { hardware, setHardware } = w.activity;
  const result = hardware.result;
  const scanning = hardware.scanning;

  useEffect(() => {
    if (!nativeChat) return;
    void listAutoTuneProfiles().then(list => setTuneMap(indexTuneProfiles(list)));
  }, [result]);

  async function runHardwareScan() {
    if (!nativeChat || scanning) return;
    setError("");
    setHardware(prev => ({ ...prev, scanning: true, progress: 8 }));

    let pct = 8;
    const progressTimer = window.setInterval(() => {
      pct = Math.min(92, pct + 7);
      setHardware(prev => ({ ...prev, progress: pct }));
    }, 130);

    try {
      const started = performance.now();
      const res = await scanHardwareRecommendations({
        ctx_size: ctxSize,
        models_dir: w.chat.catalog?.directory || "",
        force_scan: true,
      });
      const remaining = Math.max(0, 1500 - (performance.now() - started));
      if (remaining > 0) {
        await new Promise(resolve => window.setTimeout(resolve, remaining));
      }
      window.clearInterval(progressTimer);
      setHardware({ scanning: false, progress: 100, result: res });
    } catch (e) {
      window.clearInterval(progressTimer);
      setError(String(e));
      setHardware(prev => ({ ...prev, scanning: false, progress: 0 }));
    }
  }

  async function measureRecommended(rec: HardwareRecommendation) {
    if (!nativeChat || measuringName) return;
    const local = findCatalogModel(w.chat.catalog?.models, {
      id: rec.installed_id,
      name: rec.name,
      backendHint: rec.best_engine.toLowerCase().includes("qwen4_fast") ? "qwen4_fast" : null,
    });
    if (!local) {
      setError(`Modello '${rec.name}' non trovato nel catalogo locale.`);
      return;
    }
    setError("");
    setMeasuringName(rec.name);
    try {
      const rt = await ensureLocalRuntime(w.chat.catalog?.directory, local.id, Math.min(ctxSize, 16384), false);
      await runLiveBenchmark({
        endpoint: rt.endpoint,
        token: rt.token,
        served_model: rt.model,
        model_id: rec.installed_id || local.id,
        model_name: rec.name,
        ctx_size: rt.ctxSize,
        engine: local.recommendedBackend || "llama.cpp",
        target_pid: rt.pid,
        max_tokens: 64,
      });
      const refreshed = await scanHardwareRecommendations({
        ctx_size: ctxSize,
        models_dir: w.chat.catalog?.directory || "",
        force_scan: false,
      });
      setHardware({ scanning: false, progress: 100, result: refreshed });
    } catch (e) {
      setError(`Errore misurazione '${rec.name}': ${String(e)}`);
    } finally {
      setMeasuringName(null);
      await w.chat.unloadModel();
    }
  }

  async function optimizeRecommended(rec: HardwareRecommendation) {
    if (!nativeChat || measuringName || tuningName) return;
    const local = findCatalogModel(w.chat.catalog?.models, {
      id: rec.installed_id,
      name: rec.name,
      backendHint: rec.best_engine.toLowerCase().includes("qwen4_fast") ? "qwen4_fast" : null,
    });
    if (!local) {
      setError(`Modello '${rec.name}' non trovato nel catalogo locale.`);
      return;
    }
    setError("");
    setTuningName(rec.name);
    setTuningProgress("Pianificazione combinazioni…");
    try {
      const dir = w.chat.catalog?.directory;
      const engine = local.recommendedBackend || "llama.cpp";
      const drafts = engine === "llama.cpp" ? await listDraftCandidates(dir, local.id) : [];
      const plan = await planAutoTune({
        model_id: rec.installed_id || local.id,
        model_name: rec.name,
        engine,
        size_bytes: local.size,
        layers: local.layers ?? null,
        max_context: local.maxContext ?? null,
        draft_candidates: drafts,
      });
      const trials: AutoTuneTrial[] = [];
      for (let i = 0; i < plan.candidates.length; i++) {
        const cand = plan.candidates[i]!;
        setTuningProgress(`Prova ${i + 1}/${plan.candidates.length}: ${cand.label}`);
        try {
          const rt = await ensureLocalRuntime(dir, local.id, cand.ctx_size, false, {
            gpuLayers: cand.gpu_layers,
            kvCache: cand.kv_cache,
            flashAttn: cand.flash_attn,
            ctxSize: cand.ctx_size,
            draftModel: cand.draft_model ?? null,
            specType: cand.spec_type,
            specDraftNMax: cand.spec_draft_n_max,
          });
          const measured = await measureAutoTuneTrial({
            endpoint: rt.endpoint,
            token: rt.token,
            served_model: rt.model,
            candidate: cand,
            actual_ctx: rt.ctxSize,
            target_pid: rt.pid,
            max_tokens: 56,
          });
          trials.push(measured);
        } catch (trialErr) {
          trials.push({
            candidate: cand,
            ok: false,
            error: shortTrialError(trialErr),
            measured_tps: 0,
            output_tokens: 0,
            score: 0,
            winner: false,
          });
        }
      }
      if (!trials.some(t => t.ok)) {
        throw new Error("Nessuna configurazione avviata con successo su questo hardware.");
      }
      await commitAutoTune({
        model_id: rec.installed_id || local.id,
        model_name: rec.name,
        engine: plan.engine,
        trials,
        gpu_name: plan.gpu_name,
      });
      const [refreshed, profiles] = await Promise.all([
        scanHardwareRecommendations({
          ctx_size: ctxSize,
          models_dir: dir || "",
          force_scan: false,
        }),
        listAutoTuneProfiles(),
      ]);
      setTuneMap(indexTuneProfiles(profiles));
      setHardware({ scanning: false, progress: 100, result: refreshed });
    } catch (e) {
      setError(`Errore Auto-Tune '${rec.name}': ${String(e)}`);
    } finally {
      setTuningName(null);
      setTuningProgress("");
      await w.chat.unloadModel();
    }
  }

  function openRecommendedInChat(rec: HardwareRecommendation) {
    const match = findCatalogModel(w.chat.catalog?.models, {
      id: rec.installed_id,
      name: rec.name,
      backendHint: rec.best_engine.toLowerCase().includes("qwen4_fast") ? "qwen4_fast" : null,
    });
    if (match) w.chat.select(match.id);
    w.go("chat");
  }

  return <div className="terminal-list core-panel">
    <div className="hw-scan-hero">
      <div className="hw-scan-copy">
        <strong><Radar aria-hidden="true"/> Scansione Intelligente Hardware</strong>
        <p className="muted">
          Scansiona la tua GPU e RAM per trovare automaticamente i migliori modelli, la quantizzazione ottimale, l&apos;engine consigliato e i token/s ottenibili su questo PC.
        </p>
      </div>
      <div className="hw-scan-controls">
        <label className="core-mini-select">
          <span>Contesto target</span>
          <select value={ctxSize} disabled={scanning} onChange={e => setCtxSize(Number(e.target.value))}>
            {CONTEXT_SIZES.map(c => <option key={c} value={c}>{formatContextLabel(c)}</option>)}
          </select>
        </label>
        <button type="button" className="hw-scan-btn" disabled={!nativeChat || scanning} onClick={() => void runHardwareScan()}>
          <Radar className={scanning ? "spin" : undefined}/>
          {scanning ? `Scansione in corso (${Math.round(hardware.progress)}%)…` : result ? "Ripeti scansione" : "Avvia scansione"}
        </button>
      </div>
    </div>

    {!nativeChat && <p className="list-end">○ {t("Open Prism Desktop for live hardware detection.")}</p>}
    {error && <p className="chat-error" role="alert">{error}</p>}

    {!result && !scanning && nativeChat && (
      <div className="hw-idle-hint">
        <Sparkles aria-hidden="true"/>
        <span>Premi <b>Avvia scansione</b> per attivare lo scanner e ottenere classifica modelli, quantizzazione migliore, engine ottimale e velocità in tok/s.</span>
      </div>
    )}

    {result && <>
      <div className="core-budget-banner hw-engine-banner">
        <div className="pair">
          <strong><Zap aria-hidden="true"/> Miglior Engine: {result.best_overall_engine}</strong>
          <span className="green">
            {result.gpu_name} · {result.usable_vram_gb.toFixed(1)} GiB VRAM usabili
          </span>
        </div>
        <p className="muted">{result.best_overall_reason}</p>
      </div>

      <h3>Migliori modelli consigliati ({result.recommendations.length})</h3>
      <div className="core-cards">
        {result.recommendations.map(rec => {
          const tuned = rec.installed ? lookupTuneProfile(tuneMap, { id: rec.installed_id, name: rec.name }) : null;
          const isThisTuning = tuningName === rec.name;
          return <div key={`${rec.rank}-${rec.name}`} className={`core-card hw-rec-card${rec.rank === 1 ? " top-pick" : ""}`}>
            <div className="core-card-head">
              <div className="core-card-title">
                <strong>
                  <span className="hw-rank">#{rec.rank}</span> {rec.name}
                </strong>
                <small>{rec.tier} · {rec.active_params_b !== rec.params_b ? `${rec.params_b}B (A${rec.active_params_b}B MoE)` : `${rec.params_b}B`}</small>
              </div>
              <div className="core-badges">
                <span className={`core-pill ${verdictBadgeClass(rec.verdict)}`}>
                  {rec.verdict} · {rec.score}
                </span>
                {rec.measured ? (
                  <span className="core-pill fit-perfect">{rec.tokens_per_sec.toFixed(1)} tok/s reali</span>
                ) : rec.installed ? (
                  <span className="core-pill">Da misurare</span>
                ) : (
                  <span className="core-pill fit-good">~{rec.tokens_per_sec.toFixed(1)} tok/s attesi</span>
                )}
                {rec.installed && <span className="core-pill fit-good">Installato</span>}
                {tuned && <span className="core-pill fit-perfect">Auto-Tune ✓</span>}
              </div>
            </div>

            <div className="core-meta">
              <span>Quant ottimale: <b className="green">{rec.best_quant}</b> ({rec.quality_pct.toFixed(1)}% · {rec.quality_label})</span>
              <span>Engine: <b className={rec.engine_required ? "pink" : "green"}>{rec.best_engine}</b></span>
              <span>VRAM+KV: <b>{rec.vram_gb.toFixed(1)} GiB</b> · ctx <b>{formatContextLabel(rec.recommended_ctx)}</b></span>
            </div>

            <p className="core-subline">{rec.engine_note}</p>
            {tuned && !isThisTuning && (
              <p className="core-subline autotune-inline-note">
                <SlidersHorizontal aria-hidden="true"/> Config Auto-Tune salvata: <b>{tuned.summary}</b>
                {tuned.ttft_ms != null ? ` · TTFT ${Math.round(tuned.ttft_ms)} ms` : ""}
              </p>
            )}
            {isThisTuning && (
              <p className="core-subline autotune-inline-note active">
                <SlidersHorizontal className="spin" aria-hidden="true"/> {tuningProgress}
              </p>
            )}

            <div className="core-card-actions">
              {rec.installed ? <>
                <button type="button" className="core-btn green" onClick={() => openRecommendedInChat(rec)}>
                  Usa in Chat <ArrowUpRight/>
                </button>
                <button type="button" className="core-btn autotune-btn" disabled={!!measuringName || !!tuningName} onClick={() => void optimizeRecommended(rec)}>
                  <SlidersHorizontal className={isThisTuning ? "spin" : undefined}/>
                  {isThisTuning ? "Ottimizzazione…" : tuned ? "Ri-ottimizza" : "Ottimizza"}
                </button>
                <button type="button" className="core-btn" disabled={!!measuringName || !!tuningName} onClick={() => void measureRecommended(rec)}>
                  <GaugeIcon className={measuringName === rec.name ? "spin" : undefined}/>
                  {measuringName === rec.name ? "Misurazione reale…" : rec.measured ? "Ricalcola tok/s" : "Misura tok/s reali"}
                </button>
              </> : (
                <button type="button" className="core-btn" onClick={() => w.go("models")}>
                  <Download/> Trova &amp; Scarica in Modelli <ArrowUpRight/>
                </button>
              )}
            </div>
          </div>;
        })}
      </div>
    </>}
  </div>;
}

// ---------------------------------------------------------------------------
// 2. MODEL EXPLORER (REAL MEASURED TOK/S ON INSTALLED MODELS + LIVE BENCHMARK)
// ---------------------------------------------------------------------------
export function ModelsPanel(w: PanelProps) {
  const [scopeIdx, setScopeIdx] = useState(0);
  const scopes: Array<"all" | "installed" | "hf"> = ["all", "installed", "hf"];
  const [query, setQuery] = useState("");
  const [task, setTask] = useState("all");
  const [alignment, setAlignment] = useState<"all" | "standard" | "uncensored">("all");
  const [ctxSize, setCtxSize] = useState(16384);
  const [models, setModels] = useState<ModelCard[]>([]);
  const [measuredMap, setMeasuredMap] = useState<Record<string, MeasuredBenchmark>>({});
  const [tuneMap, setTuneMap] = useState<Record<string, AutoTuneProfile>>({});
  const [budgetSummary, setBudgetSummary] = useState("");
  const [qwen4Fast, setQwen4Fast] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [expandedRepo, setExpandedRepo] = useState<string | null>(null);
  const [expandedTuneId, setExpandedTuneId] = useState<string | null>(null);
  const [repoFiles, setRepoFiles] = useState<Record<string, ModelFileEntry[]>>({});
  const [loadingRepo, setLoadingRepo] = useState<string | null>(null);
  const [downloadNotice, setDownloadNotice] = useState<{ ok: boolean; text: string } | null>(null);
  const [diskGate, setDiskGate] = useState<{ file: ModelFileEntry; repo: string; plan: DiskPlan } | null>(null);
  const [batchRunning, setBatchRunning] = useState(false);
  const [tuningState, setTuningState] = useState<{
    modelId: string;
    modelName: string;
    step: number;
    total: number;
    currentLabel: string;
    gpuName: string;
    draftCount: number;
    trials: AutoTuneTrial[];
  } | null>(null);
  const cancelBatchRef = useRef(false);
  const cancelTuneRef = useRef(false);

  const { models: modelsAct, setModels: setModelsAct } = w.activity;

  const syncActivityStats = useCallback((cards: ModelCard[], benches: MeasuredBenchmark[], tunes?: AutoTuneProfile[]) => {
    const installedCards = cards.filter(c => c.installed);
    const map: Record<string, MeasuredBenchmark> = {};
    for (const b of benches) {
      map[b.model_id.toLowerCase()] = b;
      map[b.model_name.toLowerCase()] = b;
    }
    setMeasuredMap(map);

    let activeTuneMap = tuneMap;
    if (tunes) {
      activeTuneMap = indexTuneProfiles(tunes);
      setTuneMap(activeTuneMap);
    }

    let measuredCount = 0;
    let tunedCount = 0;
    let topTps: number | null = null;
    let topName: string | null = null;
    for (const c of installedCards) {
      const m = map[c.id.toLowerCase()] ?? map[c.name.toLowerCase()];
      const tps = m?.measured_tps ?? c.measured_tps ?? null;
      if (tps != null && tps > 0) {
        measuredCount++;
        if (topTps == null || tps > topTps) {
          topTps = tps;
          topName = c.name;
        }
      }
      if (lookupTuneProfile(activeTuneMap, { id: c.id, name: c.name, installedPath: c.installed_path, fallback: c.autotune_profile })) {
        tunedCount++;
      }
    }
    setModelsAct(prev => ({
      ...prev,
      installedCount: installedCards.length,
      measuredCount,
      tunedCount,
      topMeasuredTps: topTps,
      topMeasuredName: topName,
      measuredList: benches,
    }));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [setModelsAct]);

  const runSearch = useCallback(async (q: string) => {
    if (!nativeChat) return;
    setLoading(true);
    setError("");
    try {
      const [res, benches, tunes] = await Promise.all([
        searchModels({
          query: q,
          scope: scopes[scopeIdx]!,
          task,
          alignment,
          ctxSize,
          liveHf: scopes[scopeIdx] !== "installed",
          modelsDir: w.chat.catalog?.directory || "",
        }),
        listMeasuredBenchmarks(),
        listAutoTuneProfiles(),
      ]);
      setModels(res.models);
      setBudgetSummary(res.budget?.summary || "");
      setQwen4Fast(!!res.qwen4_fast_available);
      syncActivityStats(res.models, benches, tunes);
    } catch (e) {
      setError(String(e));
    } finally {
      setLoading(false);
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scopeIdx, task, alignment, ctxSize, w.chat.catalog?.directory, syncActivityStats]);

  useEffect(() => {
    const timer = window.setTimeout(() => { void runSearch(query); }, query ? 320 : 0);
    return () => clearTimeout(timer);
  }, [query, runSearch]);

  function findRealSpeed(card: ModelCard): { tps: number; ttftMs: number | null; source: string } | null {
    const rec = measuredMap[card.id.toLowerCase()] ?? measuredMap[card.name.toLowerCase()];
    if (rec && rec.measured_tps > 0) {
      const src = rec.source === "autotune" ? "Auto-Tune" : rec.source === "benchmark" ? "Benchmark" : "Chat";
      return { tps: rec.measured_tps, ttftMs: rec.ttft_ms, source: src };
    }
    if (card.measured_tps != null && card.measured_tps > 0) {
      const src = card.measured_source === "autotune" ? "Auto-Tune" : card.measured_source === "benchmark" ? "Benchmark" : "Chat";
      return { tps: card.measured_tps, ttftMs: card.measured_ttft_ms ?? null, source: src };
    }
    const local = findCatalogModel(w.chat.catalog?.models, {
      id: card.id,
      name: card.name,
      installedPath: card.installed_path,
      backendHint: card.backend_hint,
    });
    if (local) {
      const rate = w.chat.speedFor(local);
      if (rate && !rate.approximate) {
        const val = Number(rate.value);
        if (Number.isFinite(val) && val > 0) return { tps: val, ttftMs: null, source: "Chat" };
      }
    }
    return null;
  }

  async function benchmarkOneModel(card: ModelCard, unloadAfter = true): Promise<MeasuredBenchmark | null> {
    if (!nativeChat || !card.installed) return null;
    const local = findCatalogModel(w.chat.catalog?.models, {
      id: card.id,
      name: card.name,
      installedPath: card.installed_path,
      backendHint: card.backend_hint,
    });
    if (!local) {
      setError(`Modello '${card.name}' non trovato nella cartella runtime corrente.`);
      return null;
    }
    if (local.needsExternal) {
      setError(`'${card.name}' richiede un server esterno connesso.`);
      return null;
    }
    setError("");
    setModelsAct(prev => ({ ...prev, benchmarkingId: card.id, benchmarkingName: card.name }));
    try {
      const benchCtx = Math.min(ctxSize, 16384);
      const rt = await ensureLocalRuntime(w.chat.catalog?.directory, local.id, benchCtx, false);
      const saved = await runLiveBenchmark({
        endpoint: rt.endpoint,
        token: rt.token,
        served_model: rt.model,
        model_id: card.id,
        model_name: card.name,
        ctx_size: rt.ctxSize,
        engine: card.backend_hint || local.recommendedBackend || "llama.cpp",
        target_pid: rt.pid,
        max_tokens: 64,
      });
      const allBenches = await listMeasuredBenchmarks();
      setModelsAct(prev => ({ ...prev, lastResult: saved }));
      syncActivityStats(models, allBenches);
      return saved;
    } catch (e) {
      setError(`Errore misurazione '${card.name}': ${String(e)}`);
      return null;
    } finally {
      setModelsAct(prev => ({ ...prev, benchmarkingId: null, benchmarkingName: null }));
      if (unloadAfter) {
        await w.chat.unloadModel();
      }
    }
  }

  async function autoTuneModel(card: ModelCard) {
    if (!nativeChat || !card.installed || !!modelsAct.benchmarkingId || !!modelsAct.tuningId) return;
    const local = findCatalogModel(w.chat.catalog?.models, {
      id: card.id,
      name: card.name,
      installedPath: card.installed_path,
      backendHint: card.backend_hint,
    });
    if (!local) {
      setError(`Modello '${card.name}' non trovato nella cartella runtime corrente.`);
      return;
    }
    if (local.needsExternal) {
      setError(`'${card.name}' richiede un server esterno connesso e non supporta Auto-Tune locale.`);
      return;
    }
    setError("");
    cancelTuneRef.current = false;
    const dir = w.chat.catalog?.directory;
    const engine = card.backend_hint || local.recommendedBackend || "llama.cpp";
    setTuningState({
      modelId: card.id,
      modelName: card.name,
      step: 0,
      total: 1,
      currentLabel: "Analisi hardware e combinazioni ottimali…",
      gpuName: "",
      draftCount: 0,
      trials: [],
    });
    setModelsAct(prev => ({
      ...prev,
      tuningId: card.id,
      tuningName: card.name,
      tuningStep: 0,
      tuningTotal: 1,
      tuningLabel: "Pianificazione…",
      tuningBestTps: null,
    }));

    try {
      const drafts = engine === "llama.cpp" ? await listDraftCandidates(dir, local.id) : [];
      const plan = await planAutoTune({
        model_id: card.id,
        model_name: card.name,
        engine,
        size_bytes: local.size,
        layers: local.layers ?? null,
        max_context: local.maxContext ?? null,
        draft_candidates: drafts,
      });
      const total = plan.candidates.length;
      const completed: AutoTuneTrial[] = [];
      let bestLiveTps: number | null = null;

      setTuningState({
        modelId: card.id,
        modelName: card.name,
        step: 0,
        total,
        currentLabel: plan.candidates[0]?.label ?? "Avvio…",
        gpuName: plan.gpu_name,
        draftCount: plan.draft_candidates.length,
        trials: [],
      });
      setModelsAct(prev => ({ ...prev, tuningTotal: total }));

      for (let i = 0; i < total; i++) {
        if (cancelTuneRef.current) break;
        const cand = plan.candidates[i]!;
        setTuningState(prev => prev ? {
          ...prev,
          step: i + 1,
          currentLabel: cand.label,
        } : prev);
        setModelsAct(prev => ({
          ...prev,
          tuningStep: i + 1,
          tuningLabel: cand.label,
        }));

        let trial: AutoTuneTrial;
        try {
          const rt = await ensureLocalRuntime(dir, local.id, cand.ctx_size, false, {
            gpuLayers: cand.gpu_layers,
            kvCache: cand.kv_cache,
            flashAttn: cand.flash_attn,
            ctxSize: cand.ctx_size,
            draftModel: cand.draft_model ?? null,
            specType: cand.spec_type,
            specDraftNMax: cand.spec_draft_n_max,
          });
          if (cancelTuneRef.current) break;
          trial = await measureAutoTuneTrial({
            endpoint: rt.endpoint,
            token: rt.token,
            served_model: rt.model,
            candidate: cand,
            actual_ctx: rt.ctxSize,
            target_pid: rt.pid,
            max_tokens: 56,
          });
          if (trial.ok && (bestLiveTps == null || trial.measured_tps > bestLiveTps)) {
            bestLiveTps = trial.measured_tps;
          }
        } catch (trialErr) {
          trial = {
            candidate: cand,
            ok: false,
            error: shortTrialError(trialErr),
            measured_tps: 0,
            output_tokens: 0,
            score: 0,
            winner: false,
          };
        }
        completed.push(trial);
        setTuningState(prev => prev ? { ...prev, trials: [...completed] } : prev);
        setModelsAct(prev => ({
          ...prev,
          tuningBestTps: bestLiveTps,
        }));
      }

      if (completed.some(t => t.ok)) {
        const saved = await commitAutoTune({
          model_id: card.id,
          model_name: card.name,
          engine: plan.engine,
          trials: completed,
          gpu_name: plan.gpu_name,
        });
        const [allBenches, allTunes] = await Promise.all([
          listMeasuredBenchmarks(),
          listAutoTuneProfiles(),
        ]);
        const benchMatch = allBenches.find(b => b.model_id.toLowerCase() === saved.model_id.toLowerCase()) ?? null;
        setModelsAct(prev => ({ ...prev, lastResult: benchMatch ?? prev.lastResult }));
        syncActivityStats(models, allBenches, allTunes);
        setExpandedTuneId(card.id);
      } else if (!cancelTuneRef.current) {
        setError(`Auto-Tune su '${card.name}' non ha completato alcuna configurazione valida.`);
      }
    } catch (e) {
      setError(`Errore Auto-Tune '${card.name}': ${String(e)}`);
    } finally {
      setTuningState(null);
      setModelsAct(prev => ({
        ...prev,
        tuningId: null,
        tuningName: null,
        tuningStep: 0,
        tuningTotal: 0,
        tuningLabel: null,
        tuningBestTps: null,
      }));
      // ALWAYS free GPU VRAM completely when Auto-Tune finishes, fails, or is cancelled!
      await w.chat.unloadModel();
    }
  }

  async function resetAutoTune(card: ModelCard) {
    if (!nativeChat) return;
    setError("");
    try {
      await deleteAutoTuneProfile({ model_id: card.id, model_name: card.name });
      const [allBenches, allTunes] = await Promise.all([
        listMeasuredBenchmarks(),
        listAutoTuneProfiles(),
      ]);
      syncActivityStats(models, allBenches, allTunes);
      if (expandedTuneId === card.id) setExpandedTuneId(null);
    } catch (e) {
      setError(`Impossibile ripristinare Auto-Tune: ${String(e)}`);
    }
  }

  async function benchmarkAllInstalled() {
    if (batchRunning || !!modelsAct.benchmarkingId || !!modelsAct.tuningId) return;
    const targets = models.filter(m => m.installed && !findRealSpeed(m));
    const list = targets.length ? targets : models.filter(m => m.installed);
    if (!list.length) return;
    cancelBatchRef.current = false;
    setBatchRunning(true);
    try {
      for (const card of list) {
        if (cancelBatchRef.current) break;
        await benchmarkOneModel(card, false);
      }
    } finally {
      setBatchRunning(false);
      // ALWAYS free GPU VRAM completely when batch benchmarking completes or stops!
      await w.chat.unloadModel();
    }
  }

  async function toggleFiles(card: ModelCard) {
    if (expandedRepo === card.repo) {
      setExpandedRepo(null);
      return;
    }
    setExpandedRepo(card.repo);
    setDiskGate(null);
    if (card.files.length) {
      setRepoFiles(prev => ({ ...prev, [card.repo]: card.files }));
      return;
    }
    if (repoFiles[card.repo]?.length) return;
    setLoadingRepo(card.repo);
    try {
      const res = await inspectModelFiles(card.repo, ctxSize);
      setRepoFiles(prev => ({ ...prev, [card.repo]: res.files }));
    } catch (e) {
      setError(String(e));
    } finally {
      setLoadingRepo(null);
    }
  }

  async function requestDownload(repo: string, file: ModelFileEntry) {
    setDownloadNotice(null);
    setError("");
    try {
      const plan = await planDownload({
        target_dir: w.chat.catalog?.directory || undefined,
        size_bytes: downloadBytes(file),
      });
      setDiskGate({ file, repo, plan });
      if (!plan.allowed) {
        setDownloadNotice({ ok: false, text: `Disk-Safety Gate bloccato: ${plan.reason}` });
      }
    } catch (e) {
      setError(String(e));
    }
  }

  async function confirmDownload() {
    if (!diskGate || !diskGate.plan.allowed) return;
    const { repo, file } = diskGate;
    setError("");
    try {
      const { downloads } = await startDownload({
        repo,
        filename: file.filename,
        url: file.download_url,
        size_bytes: file.size_bytes,
        quant: file.quant,
        sha256: file.sha256,
        vision: file.vision,
        target_dir: w.chat.catalog?.directory || undefined,
      });
      setDiskGate(null);
      setDownloadNotice({ ok: true, text: `Download avviato: ${downloads.map(d => `${d.filename} (${(d.size_bytes / 1024 ** 3).toFixed(2)} GiB)`).join(" + ")}` });
    } catch (e) {
      setError(String(e));
    }
  }

  function openInstalledInChat(card: ModelCard) {
    const match = findCatalogModel(w.chat.catalog?.models, {
      id: card.id,
      name: card.name,
      installedPath: card.installed_path,
      backendHint: card.backend_hint,
    });
    if (match) w.chat.select(match.id);
    w.go("chat");
  }

  const taskOptions = ["all", "coding", "vision", "reasoning", "fast"];
  const alignOptions: Array<"all" | "standard" | "uncensored"> = ["all", "standard", "uncensored"];
  const isBenchBusy = !!modelsAct.benchmarkingId || !!modelsAct.tuningId;

  return <div className="terminal-list core-panel">
    <div className="core-toolbar">
      <Switch label={t("Models")} options={[t("All"), t("Installed"), "Hugging Face"]} active={scopeIdx} select={setScopeIdx}/>
      <div className="core-inline-controls">
        <label className="core-mini-select">
          <span>{t("Context")}</span>
          <select value={ctxSize} onChange={e => setCtxSize(Number(e.target.value))}>
            {CONTEXT_SIZES.map(c => <option key={c} value={c}>{formatContextLabel(c)}</option>)}
          </select>
        </label>
        {batchRunning ? (
          <button type="button" className="core-btn" onClick={() => { cancelBatchRef.current = true; }}>
            <Square/> Ferma test
          </button>
        ) : (
          <button type="button" className="core-btn green" disabled={isBenchBusy || !models.some(m => m.installed)}
            onClick={() => void benchmarkAllInstalled()}>
            <GaugeIcon/> Misura installati
          </button>
        )}
        <button type="button" className="core-btn" onClick={() => w.go("downloads")}><Download/> {t("Downloads")} ↗</button>
      </div>
    </div>

    <div className="finder">
      <Search/>
      <input type="text" placeholder="Cerca GGUF su locale o Hugging Face (es. Qwen3, Gemma, DeepSeek, Llama)…"
        aria-label={t("Search…")} value={query} onChange={e => setQuery(e.target.value)}
        onKeyDown={e => { if (e.key === "Enter") void runSearch(query); }}/>
      {query && <button type="button" title={t("Clear")} onClick={() => setQuery("")}><X/></button>}
    </div>

    <div className="core-filter-row">
      <div className="core-chip-group">
        {taskOptions.map(tk => (
          <button key={tk} type="button" className="core-chip" aria-pressed={task === tk} onClick={() => setTask(tk)}>
            {tk === "all" ? t("All") : tk}
          </button>
        ))}
      </div>
      <div className="core-chip-group">
        {alignOptions.map(al => (
          <button key={al} type="button" className="core-chip" aria-pressed={alignment === al} onClick={() => setAlignment(al)}>
            {al === "all" ? t("All") : al}
          </button>
        ))}
      </div>
    </div>

    {budgetSummary && <p className="muted core-subline">
      Modelli installati: velocità <b>solo reali misurate</b> (nessuna stima) · {budgetSummary}{qwen4Fast ? " · qwen4_fast 128K ✓" : ""}
    </p>}

    {downloadNotice && <div className={`core-banner ${downloadNotice.ok ? "ok" : "warn"}`}>
      <span>{downloadNotice.text}</span>
      {downloadNotice.ok && <button type="button" className="green" onClick={() => w.go("downloads")}>{t("Downloads")} ↗</button>}
    </div>}

    {diskGate && <div className={`core-gate-box ${diskGate.plan.allowed ? "ok" : "warn"}`}>
      <strong><HardDrive aria-hidden="true"/> Disk-Safety Gate ({diskGate.plan.drive})</strong>
      <p>
        File: <b>{diskGate.file.filename}</b>{diskGate.file.vision && <> + <b>visione</b></>} ({diskGate.plan.size_gb.toFixed(2)} GiB) ·
        Libero ora: <b>{diskGate.plan.free_gb.toFixed(1)} GiB</b> ·
        Dopo download: <b>{diskGate.plan.free_after_gb.toFixed(1)} GiB</b> (riserva minima {diskGate.plan.reserve_gb.toFixed(0)} GiB).
      </p>
      <p className="muted">{diskGate.plan.reason}</p>
      <div className="core-gate-actions">
        {diskGate.plan.allowed && (
          <button type="button" className="core-btn green" onClick={() => void confirmDownload()}>
            <Download/> Conferma e scarica in Prism
          </button>
        )}
        <button type="button" className="core-btn" onClick={() => setDiskGate(null)}>{t("Cancel")}</button>
      </div>
    </div>}

    {error && <p className="chat-error" role="alert">{error}</p>}
    {loading && <p className="muted">Caricamento catalogo locale &amp; Hugging Face…</p>}

    <div className="core-cards">
      {models.map(card => {
        const isOpen = expandedRepo === card.repo;
        const files = repoFiles[card.repo] ?? card.files;
        const realSpeed = card.installed ? findRealSpeed(card) : null;
        const tuned = card.installed
          ? lookupTuneProfile(tuneMap, { id: card.id, name: card.name, installedPath: card.installed_path, fallback: card.autotune_profile })
          : null;
        const isThisBenching = modelsAct.benchmarkingId === card.id;
        const isThisTuning = tuningState?.modelId === card.id;
        const tuneExpanded = expandedTuneId === card.id;
        return <div key={card.id} className={`core-card${tuned ? " autotune-card" : ""}`}>
          <div className="core-card-head">
            <div className="core-card-title">
              <strong>{card.name}</strong>
              <small>{card.repo}</small>
            </div>
            <div className="core-badges">
              <span className={`core-pill ${verdictBadgeClass(card.fit.verdict)}`}>
                {card.fit.verdict} · {card.fit.score}
              </span>
              {card.installed && <span className="core-pill fit-perfect">Installato</span>}
              {tuned && (
                <span className="core-pill fit-perfect" title={`Configurazione vincente salvata in SQLite: ${tuned.summary}`}>
                  Auto-Tune ✓{tuned.gain_pct != null && tuned.gain_pct > 0.5 ? ` +${tuned.gain_pct.toFixed(0)}%` : ""}
                </span>
              )}
              {card.vision && <span className="core-pill">Vision</span>}
              {card.reasoning && <span className="core-pill">Reasoning</span>}
              {card.alignment === "uncensored" && <span className="core-pill fit-tight">Uncensored</span>}
            </div>
          </div>

          <div className="core-meta">
            <span>Parametri: <b>{card.active_params_b !== card.params_b ? `${card.params_b}B (A${card.active_params_b}B MoE)` : `${card.params_b}B`}</b></span>
            <span>Quant: <b>{card.fit.quant}</b> ({card.fit.quality_pct.toFixed(1)}%)</span>
            <span>VRAM+KV: <b>{card.fit.total_gb.toFixed(1)} GiB</b> ({card.fit.placement})</span>
            {card.installed ? (
              realSpeed ? (
                <span>
                  Velocità reale: <b className="green">{realSpeed.tps.toFixed(1)} tok/s</b>
                  {realSpeed.ttftMs != null ? ` · TTFT ${Math.round(realSpeed.ttftMs)}ms` : ""} ({realSpeed.source})
                </span>
              ) : (
                <span>Velocità reale: <b>Non ancora misurato</b></span>
              )
            ) : (
              <span>Stima HF: <b>~{card.fit.estimated_tps.toFixed(0)} tok/s</b></span>
            )}
          </div>

          {isThisTuning && tuningState && (
            <div className="autotune-box autotune-live">
              <div className="autotune-head">
                <div>
                  <strong><SlidersHorizontal className="spin" aria-hidden="true"/> Auto-Tune: &ldquo;la configurazione migliore per il tuo PC, misurata&rdquo;</strong>
                  <p className="muted">
                    Prova {tuningState.step}/{tuningState.total}: <b>{tuningState.currentLabel}</b>
                    {tuningState.draftCount > 0 ? ` · ${tuningState.draftCount} draft compatibili` : ""}
                  </p>
                </div>
                <button type="button" className="core-btn" onClick={() => { cancelTuneRef.current = true; }}>
                  <Square/> Ferma
                </button>
              </div>
              <progress className="chat-progress" max={Math.max(1, tuningState.total)} value={Math.max(0.15, tuningState.step)}/>
              <AutoTuneTrialsTable trials={tuningState.trials}/>
            </div>
          )}

          {tuned && !isThisTuning && (
            <div className="autotune-box">
              <div className="autotune-summary-row">
                <span className="autotune-summary">
                  <SlidersHorizontal aria-hidden="true"/>
                  <span>Config salvata: <b className="green">{tuned.summary}</b></span>
                  <span className="muted">
                    · {tuned.measured_tps.toFixed(1)} tok/s
                    {tuned.ttft_ms != null ? ` · TTFT ${Math.round(tuned.ttft_ms)} ms` : ""}
                    {tuned.vram_used_mib != null ? ` · ${(tuned.vram_used_mib / 1024).toFixed(1)} GiB VRAM` : ""}
                  </span>
                </span>
                <div className="autotune-mini-actions">
                  {tuned.trials.length > 0 && (
                    <button type="button" className="core-btn" onClick={() => setExpandedTuneId(tuneExpanded ? null : card.id)}>
                      {tuneExpanded ? <ChevronDown/> : <ChevronRight/>} Prove ({tuned.trials.length})
                    </button>
                  )}
                  <button type="button" className="core-btn" disabled={isBenchBusy} title="Ripristina caricamento predefinito" onClick={() => void resetAutoTune(card)}>
                    <RotateCcw/> Ripristina
                  </button>
                </div>
              </div>
              {tuneExpanded && <AutoTuneTrialsTable trials={tuned.trials}/>}
            </div>
          )}

          <div className="core-card-actions">
            {card.installed ? <>
              <button type="button" className="core-btn green" onClick={() => openInstalledInChat(card)}>
                Usa in Chat <ArrowUpRight/>
              </button>
              {isThisTuning ? (
                <button type="button" className="core-btn" onClick={() => { cancelTuneRef.current = true; }}>
                  <Square/> Ferma Auto-Tune
                </button>
              ) : (
                <button
                  type="button"
                  className="core-btn autotune-btn"
                  disabled={isBenchBusy}
                  title="Prova combinazioni reali (GPU layers, KV q8_0/q4_0, Flash Attention, contesto, draft) e salva la vincente in SQLite"
                  onClick={() => void autoTuneModel(card)}
                >
                  <SlidersHorizontal/>
                  {tuned ? "Ri-ottimizza" : "Ottimizza"}
                </button>
              )}
              <button type="button" className="core-btn" disabled={isBenchBusy} onClick={() => void benchmarkOneModel(card)}>
                <GaugeIcon className={isThisBenching ? "spin" : undefined}/>
                {isThisBenching ? "Misurazione reale in corso…" : realSpeed ? "Ricalcola tok/s" : "Misura tok/s reali"}
              </button>
            </> : (
              <button type="button" className="core-btn" onClick={() => void toggleFiles(card)}>
                {isOpen ? <ChevronDown/> : <ChevronRight/>} File GGUF &amp; Download
              </button>
            )}
            {card.installed && card.repo.includes("/") && (
              <button type="button" className="core-btn" onClick={() => void toggleFiles(card)}>
                {isOpen ? <ChevronDown/> : <ChevronRight/>} Altre quantizzazioni
              </button>
            )}
          </div>

          {isOpen && <div className="core-files-list">
            {loadingRepo === card.repo && <p className="muted">Lettura file GGUF da Hugging Face…</p>}
            {loadingRepo !== card.repo && !files.length && <p className="muted">Nessun file .gguf disponibile in questo repository.</p>}
            {files.map(f => (
              <div key={f.filename} className="core-file-row">
                <span className="core-file-name" title={f.filename}>{f.filename}</span>
                <span className="core-pill">{f.quant} · {f.fit.quality_pct.toFixed(0)}%</span>
                <span>{f.size_gb.toFixed(2)} GiB{f.vision && <small title={`${f.vision.filename}: il file che permette al modello di leggere le immagini`}> + visione {f.vision.size_gb.toFixed(2)}</small>}</span>
                <span className={`core-pill ${verdictBadgeClass(f.fit.verdict)}`}>{f.fit.verdict}</span>
                {f.installed_path ? (
                  <span className="green"><Check/> Locale</span>
                ) : (
                  <button type="button" className="core-btn green" onClick={() => void requestDownload(card.repo, f)}>
                    <Download/> Scarica
                  </button>
                )}
              </div>
            ))}
          </div>}
        </div>;
      })}
    </div>

    {!loading && !models.length && <p className="list-end">○ {t("No matches.")}</p>}
  </div>;
}

// ---------------------------------------------------------------------------
// 3. RESUMABLE DOWNLOAD MANAGER WITH DISK-SAFETY GATE & SHA-256
// ---------------------------------------------------------------------------
export function DownloadsPanel(w: PanelProps) {
  const [tab, setTab] = useState(0);
  const [downloads, setDownloads] = useState<DownloadRecord[]>([]);
  const [modelsDir, setModelsDir] = useState("");
  const [reserveGb, setReserveGb] = useState(15);
  const [error, setError] = useState("");
  const completedIds = useRef<Set<string>>(new Set());
  const { setDownloads: setDownloadsAct } = w.activity;

  const refresh = useCallback(async () => {
    if (!nativeChat) return;
    try {
      const res = await listDownloads();
      setDownloads(res.downloads);
      setModelsDir(res.models_dir);
      setReserveGb(res.reserve_gb);

      const activeList = res.downloads.filter(d => d.status === "downloading" || d.status === "queued" || d.status === "verifying");
      const completedList = res.downloads.filter(d => d.status === "completed");
      const totalSpeed = activeList.reduce((acc, d) => acc + (d.speed_mbps || 0), 0);
      const totalBytes = activeList.reduce((acc, d) => acc + Math.max(1, d.size_bytes), 0);
      const doneBytes = activeList.reduce((acc, d) => acc + d.downloaded_bytes, 0);
      const overallPct = totalBytes > 0 ? Math.min(100, (doneBytes / totalBytes) * 100) : 0;
      setDownloadsAct(prev => ({
        ...prev,
        activeCount: activeList.length,
        completedCount: completedList.length,
        totalSpeedMbps: totalSpeed,
        overallPct,
        activeName: activeList[0]?.filename ?? null,
      }));

      let newlyCompleted = false;
      for (const d of completedList) {
        if (!completedIds.current.has(d.id)) {
          completedIds.current.add(d.id);
          newlyCompleted = true;
        }
      }
      if (newlyCompleted && completedIds.current.size > 0) {
        void w.chat.scan(w.chat.catalog?.directory);
      }
    } catch (e) {
      setError(String(e));
    }
  }, [w.chat, setDownloadsAct]);

  useEffect(() => {
    void refresh();
    if (!nativeChat) return;
    const id = window.setInterval(() => { if (!document.hidden) void refresh(); }, 1500);
    return () => clearInterval(id);
  }, [refresh]);

  async function runAction(id: string, action: "pause" | "resume" | "cancel" | "retry" | "delete") {
    setError("");
    try {
      await downloadAction(id, action);
      await refresh();
    } catch (e) {
      setError(String(e));
    }
  }

  const visible = downloads.filter(d => (tab === 0 ? d.status !== "completed" : d.status === "completed"));

  return <div className="terminal-list core-panel">
    <div className="core-toolbar">
      <Switch label={t("Downloads")} options={[`${t("Queue")} (${downloads.filter(d => d.status !== "completed").length})`, `${t("Completed")} (${downloads.filter(d => d.status === "completed").length})`]}
        active={tab} select={setTab}/>
      <button type="button" className="core-btn green" onClick={() => w.go("models")}>
        {t("Catalog")} <ArrowUpRight/>
      </button>
    </div>

    {modelsDir && <p className="muted core-subline">
      Destinazione diretta Prism: <b>{modelsDir}</b> · Disk-Safety Gate: riserva minima <b>{reserveGb} GiB</b> (zero LM Studio)
    </p>}

    {error && <p className="chat-error" role="alert">{error}</p>}

    {visible.length ? <div className="core-cards">
      {visible.map(d => {
        const doneGb = (d.downloaded_bytes / 1024 ** 3).toFixed(2);
        const totalGb = (d.size_bytes / 1024 ** 3).toFixed(2);
        return <div key={d.id} className="core-card">
          <div className="core-card-head">
            <div className="core-card-title">
              <strong>{d.filename}</strong>
              <small>{d.repo} · {d.quant}</small>
            </div>
            <span className={`core-pill ${d.status === "completed" ? "fit-perfect" : d.status === "failed" ? "fit-bad" : "fit-good"}`}>
              {d.status}
            </span>
          </div>
          <progress className="chat-progress core-dl-progress" max={100} value={d.progress_pct}/>
          <div className="core-meta">
            <span><b>{d.progress_pct.toFixed(1)}%</b> ({doneGb} / {totalGb} GiB)</span>
            <span>Velocità: <b>{d.speed_mbps > 0 ? `${d.speed_mbps.toFixed(1)} MB/s` : "—"}</b></span>
            <span>ETA: <b>{formatEta(d.eta_seconds)}</b></span>
            {d.sha256_actual && <span className="green"><ShieldCheck aria-hidden="true"/> SHA-256 verificato</span>}
          </div>
          {d.error && <p className="chat-error">{d.error}</p>}
          <div className="core-card-actions">
            {(d.status === "downloading" || d.status === "queued") && (
              <button type="button" className="core-btn" onClick={() => void runAction(d.id, "pause")}><Pause/> Pausa</button>
            )}
            {d.status === "paused" && (
              <button type="button" className="core-btn green" onClick={() => void runAction(d.id, "resume")}><Play/> Riprendi</button>
            )}
            {(d.status === "failed" || d.status === "cancelled") && (
              <button type="button" className="core-btn green" onClick={() => void runAction(d.id, "retry")}><RotateCcw/> Riprova</button>
            )}
            {d.status !== "completed" && d.status !== "cancelled" && (
              <button type="button" className="core-btn" onClick={() => void runAction(d.id, "cancel")}><X/> Annulla</button>
            )}
            <button type="button" className="core-btn" onClick={() => void runAction(d.id, "delete")}><Trash2/> Rimuovi</button>
          </div>
        </div>;
      })}
    </div> : <p className="list-end">○ {t("No downloads to display.")}</p>}
  </div>;
}

// ---------------------------------------------------------------------------
// 4. CLOUD DPAPI VAULT (INSIDE SETTINGS)
// ---------------------------------------------------------------------------
export function CloudSettings({ onCloudChanged }: {
  onCloudChanged: () => Promise<void>;
}) {
  const [providers, setProviders] = useState<CloudProviderStatus[]>([]);
  const [draftKeys, setDraftKeys] = useState<Record<string, string>>({});
  const [statusMsg, setStatusMsg] = useState<Record<string, string>>({});
  const [busyProvider, setBusyProvider] = useState<string | null>(null);

  const loadVault = useCallback(async () => {
    if (!nativeChat) return;
    const cloud = await getCloudStatus();
    if (cloud) setProviders(cloud.providers);
  }, []);

  useEffect(() => {
    void loadVault();
  }, [loadVault]);

  async function handleSaveKey(pid: CloudProviderId) {
    const val = (draftKeys[pid] || "").trim();
    if (!val) return;
    setBusyProvider(pid);
    setStatusMsg(prev => ({ ...prev, [pid]: "" }));
    try {
      const res = await saveCloudKey(pid, val);
      setDraftKeys(prev => ({ ...prev, [pid]: "" }));
      setStatusMsg(prev => ({ ...prev, [pid]: `Salvata con Windows DPAPI (${res.hint})` }));
      await loadVault();
      await onCloudChanged();
    } catch (e) {
      setStatusMsg(prev => ({ ...prev, [pid]: `Errore: ${String(e)}` }));
    } finally {
      setBusyProvider(null);
    }
  }

  async function handleTestKey(pid: CloudProviderId) {
    setBusyProvider(pid);
    setStatusMsg(prev => ({ ...prev, [pid]: "Verifica in corso…" }));
    try {
      const res = await testCloudKey(pid);
      setStatusMsg(prev => ({
        ...prev,
        [pid]: res.ok ? "Connessione OK ✓" : `Test fallito: ${res.error || res.status || "errore"}`,
      }));
    } catch (e) {
      setStatusMsg(prev => ({ ...prev, [pid]: `Errore: ${String(e)}` }));
    } finally {
      setBusyProvider(null);
    }
  }

  async function handleDeleteKey(pid: CloudProviderId) {
    setBusyProvider(pid);
    try {
      await deleteCloudKey(pid);
      setStatusMsg(prev => ({ ...prev, [pid]: "Chiave rimossa." }));
      await loadVault();
      await onCloudChanged();
    } finally {
      setBusyProvider(null);
    }
  }

  if (!nativeChat) return null;

  return <>
    <h3><Cloud aria-hidden="true"/> Modelli Cloud (Windows DPAPI · 0 VRAM)</h3>
    <p className="muted">Le API key sono cifrate sul disco con Windows DPAPI (account corrente), mai salvate in chiaro. Quando usi un modello Cloud la VRAM locale resta 100% libera.</p>
    <div className="core-cards">
      {providers.map(p => (
        <div key={p.id} className="core-card">
          <div className="core-card-head">
            <strong><KeyRound aria-hidden="true"/> {p.name}</strong>
            <span className={`core-pill ${p.configured ? "fit-perfect" : ""}`}>
              {p.configured ? `Attivo (${p.hint}) · DPAPI` : "Non configurato"}
            </span>
          </div>
          <div className="core-key-row">
            <input type="password" placeholder={`Inserisci API key ${p.name}…`} value={draftKeys[p.id] || ""}
              onChange={e => setDraftKeys(prev => ({ ...prev, [p.id]: e.target.value }))}/>
            <button type="button" className="core-btn green" disabled={busyProvider === p.id || !(draftKeys[p.id] || "").trim()}
              onClick={() => void handleSaveKey(p.id)}>Salva</button>
            {p.configured && <>
              <button type="button" className="core-btn" disabled={busyProvider === p.id} onClick={() => void handleTestKey(p.id)}>Testa</button>
              <button type="button" className="core-btn" disabled={busyProvider === p.id} onClick={() => void handleDeleteKey(p.id)}><Trash2/></button>
            </>}
          </div>
          {statusMsg[p.id] && <p className="core-subline">{statusMsg[p.id]}</p>}
        </div>
      ))}
    </div>

  </>;
}
