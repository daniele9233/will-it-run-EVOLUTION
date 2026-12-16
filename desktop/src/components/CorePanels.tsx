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
  Sparkles,
  Square,
  Trash2,
  X,
  Zap,
} from "lucide-react";

import { CONTEXT_SIZES, formatContextLabel, nativeChat } from "../lib/chat";
import {
  deleteCloudKey,
  downloadAction,
  ensureLocalRuntime,
  formatEta,
  getCloudStatus,
  inspectModelFiles,
  installEccGuides,
  listDownloads,
  listEccCatalog,
  listMeasuredBenchmarks,
  planDownload,
  runLiveBenchmark,
  saveCloudKey,
  scanHardwareRecommendations,
  searchModels,
  startDownload,
  testCloudKey,
  verdictBadgeClass,
  type CloudProviderId,
  type CloudProviderStatus,
  type DiskPlan,
  type DownloadRecord,
  type EccGuideInfo,
  type HardwareRecommendation,
  type MeasuredBenchmark,
  type ModelCard,
  type ModelFileEntry,
} from "../lib/core";
import { getLang, t } from "../lib/i18n";
import type { PanelProps } from "./Terminal";

function Switch({ label, options, active, select }: { label: string; options: string[]; active: number; select: (n: number) => void }) {
  return <div className="switch" role="group" aria-label={label}>{options.map((name, i) =>
    <button key={name} type="button" onClick={() => select(i)} aria-pressed={i === active}>{name}</button>)}</div>;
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
  const isQ4 = opts.backendHint === "qwen4_fast" || targetName.includes("qwen4_fast") || targetId.includes("qwen4");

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
  const { hardware, setHardware } = w.activity;
  const result = hardware.result;
  const scanning = hardware.scanning;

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
      const rt = await ensureLocalRuntime(w.chat.catalog?.directory, local.id, Math.min(ctxSize, 16384));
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
        {result.recommendations.map(rec => (
          <div key={`${rec.rank}-${rec.name}`} className={`core-card hw-rec-card${rec.rank === 1 ? " top-pick" : ""}`}>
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
              </div>
            </div>

            <div className="core-meta">
              <span>Quant ottimale: <b className="green">{rec.best_quant}</b> ({rec.quality_pct.toFixed(1)}% · {rec.quality_label})</span>
              <span>Engine: <b className={rec.engine_required ? "pink" : "green"}>{rec.best_engine}</b></span>
              <span>VRAM+KV: <b>{rec.vram_gb.toFixed(1)} GiB</b> · ctx <b>{formatContextLabel(rec.recommended_ctx)}</b></span>
            </div>

            <p className="core-subline">{rec.engine_note}</p>

            <div className="core-card-actions">
              {rec.installed ? <>
                <button type="button" className="core-btn green" onClick={() => openRecommendedInChat(rec)}>
                  Usa in Chat <ArrowUpRight/>
                </button>
                <button type="button" className="core-btn" disabled={!!measuringName} onClick={() => void measureRecommended(rec)}>
                  <GaugeIcon className={measuringName === rec.name ? "spin" : undefined}/>
                  {measuringName === rec.name ? "Misurazione reale…" : rec.measured ? "Ricalcola tok/s" : "Misura tok/s reali"}
                </button>
              </> : (
                <button type="button" className="core-btn" onClick={() => w.go("models")}>
                  <Download/> Trova &amp; Scarica in Modelli <ArrowUpRight/>
                </button>
              )}
            </div>
          </div>
        ))}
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
  const [budgetSummary, setBudgetSummary] = useState("");
  const [qwen4Fast, setQwen4Fast] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [expandedRepo, setExpandedRepo] = useState<string | null>(null);
  const [repoFiles, setRepoFiles] = useState<Record<string, ModelFileEntry[]>>({});
  const [loadingRepo, setLoadingRepo] = useState<string | null>(null);
  const [downloadNotice, setDownloadNotice] = useState<{ ok: boolean; text: string } | null>(null);
  const [diskGate, setDiskGate] = useState<{ file: ModelFileEntry; repo: string; plan: DiskPlan } | null>(null);
  const [batchRunning, setBatchRunning] = useState(false);
  const cancelBatchRef = useRef(false);

  const { models: modelsAct, setModels: setModelsAct } = w.activity;

  const syncActivityStats = useCallback((cards: ModelCard[], benches: MeasuredBenchmark[]) => {
    const installedCards = cards.filter(c => c.installed);
    const map: Record<string, MeasuredBenchmark> = {};
    for (const b of benches) {
      map[b.model_id.toLowerCase()] = b;
      map[b.model_name.toLowerCase()] = b;
    }
    setMeasuredMap(map);

    let measuredCount = 0;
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
    }
    setModelsAct(prev => ({
      ...prev,
      installedCount: installedCards.length,
      measuredCount,
      topMeasuredTps: topTps,
      topMeasuredName: topName,
      measuredList: benches,
    }));
  }, [setModelsAct]);

  const runSearch = useCallback(async (q: string) => {
    if (!nativeChat) return;
    setLoading(true);
    setError("");
    try {
      const [res, benches] = await Promise.all([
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
      ]);
      setModels(res.models);
      setBudgetSummary(res.budget?.summary || "");
      setQwen4Fast(!!res.qwen4_fast_available);
      syncActivityStats(res.models, benches);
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
      return { tps: rec.measured_tps, ttftMs: rec.ttft_ms, source: rec.source === "benchmark" ? "Benchmark" : "Chat" };
    }
    if (card.measured_tps != null && card.measured_tps > 0) {
      return { tps: card.measured_tps, ttftMs: card.measured_ttft_ms ?? null, source: card.measured_source === "benchmark" ? "Benchmark" : "Chat" };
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
      const rt = await ensureLocalRuntime(w.chat.catalog?.directory, local.id, benchCtx);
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

  async function benchmarkAllInstalled() {
    if (batchRunning || !!modelsAct.benchmarkingId) return;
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
        size_bytes: file.size_bytes,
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
      await startDownload({
        repo,
        filename: file.filename,
        url: file.download_url,
        size_bytes: file.size_bytes,
        quant: file.quant,
        sha256: file.sha256,
        target_dir: w.chat.catalog?.directory || undefined,
      });
      setDiskGate(null);
      setDownloadNotice({ ok: true, text: `Download avviato: ${file.filename} (${file.size_gb.toFixed(2)} GiB)` });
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
  const isBenchBusy = !!modelsAct.benchmarkingId;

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
        File: <b>{diskGate.file.filename}</b> ({diskGate.plan.size_gb.toFixed(2)} GiB) ·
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
        const isThisBenching = modelsAct.benchmarkingId === card.id;
        return <div key={card.id} className="core-card">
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

          <div className="core-card-actions">
            {card.installed ? <>
              <button type="button" className="core-btn green" onClick={() => openInstalledInChat(card)}>
                Usa in Chat <ArrowUpRight/>
              </button>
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
                <span>{f.size_gb.toFixed(2)} GiB</span>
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
// 4. CLOUD DPAPI VAULT + CURATED ECC GUIDES (INSIDE SETTINGS)
// ---------------------------------------------------------------------------
export function CloudEccSettings({ onCloudChanged, activeEccIds, setActiveEccIds }: {
  onCloudChanged: () => Promise<void>;
  activeEccIds: string[];
  setActiveEccIds: (ids: string[]) => void;
}) {
  const [providers, setProviders] = useState<CloudProviderStatus[]>([]);
  const [draftKeys, setDraftKeys] = useState<Record<string, string>>({});
  const [statusMsg, setStatusMsg] = useState<Record<string, string>>({});
  const [busyProvider, setBusyProvider] = useState<string | null>(null);

  const [eccItems, setEccItems] = useState<EccGuideInfo[]>([]);
  const [eccChecked, setEccChecked] = useState<Set<string>>(new Set());
  const [eccBusy, setEccBusy] = useState(false);
  const [eccMsg, setEccMsg] = useState("");

  const loadVaultAndEcc = useCallback(async () => {
    if (!nativeChat) return;
    const [cloud, ecc] = await Promise.all([getCloudStatus(), listEccCatalog(getLang())]);
    if (cloud) setProviders(cloud.providers);
    if (ecc) setEccItems(ecc.items);
  }, []);

  useEffect(() => {
    void loadVaultAndEcc();
  }, [loadVaultAndEcc]);

  async function handleSaveKey(pid: CloudProviderId) {
    const val = (draftKeys[pid] || "").trim();
    if (!val) return;
    setBusyProvider(pid);
    setStatusMsg(prev => ({ ...prev, [pid]: "" }));
    try {
      const res = await saveCloudKey(pid, val);
      setDraftKeys(prev => ({ ...prev, [pid]: "" }));
      setStatusMsg(prev => ({ ...prev, [pid]: `Salvata con Windows DPAPI (${res.hint})` }));
      await loadVaultAndEcc();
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
      await loadVaultAndEcc();
      await onCloudChanged();
    } finally {
      setBusyProvider(null);
    }
  }

  async function handleInstallEcc() {
    const ids = [...eccChecked];
    if (!ids.length) return;
    setEccBusy(true);
    setEccMsg("");
    try {
      const res = await installEccGuides(ids, getLang());
      setEccItems(res.items);
      setActiveEccIds([...new Set([...activeEccIds, ...ids])]);
      setEccChecked(new Set());
      setEccMsg(`Installate e attivate ${ids.length} guide ECC.`);
    } catch (e) {
      setEccMsg(`Errore installazione ECC: ${String(e)}`);
    } finally {
      setEccBusy(false);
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

    <h3>Guide ECC (Engineering Context Curated)</h3>
    <p className="muted">Installa guide ingegneristiche curate (pinned commit) da iniettare selettivamente nei turni dell&apos;Agente.</p>
    <div className="core-ecc-grid">
      {eccItems.map(item => {
        const isActive = activeEccIds.includes(item.id);
        const isChecked = eccChecked.has(item.id);
        const isLit = item.installed ? isActive : isChecked;
        const stateLabel = item.installed
          ? (isActive ? "ATTIVA" : "Installata · OFF")
          : (isChecked ? "SELEZIONATA" : "OFF");
        return <label key={item.id} className={`core-ecc-item ${isLit ? "ecc-lit" : "ecc-dim"}${item.installed ? " installed" : ""}`}>
          <input type="checkbox" checked={isLit}
            onChange={() => {
              if (item.installed) {
                setActiveEccIds(isActive ? activeEccIds.filter(x => x !== item.id) : [...activeEccIds, item.id]);
              } else {
                setEccChecked(prev => {
                  const next = new Set(prev);
                  if (next.has(item.id)) next.delete(item.id);
                  else next.add(item.id);
                  return next;
                });
              }
            }}/>
          <span>
            <b>{item.name}</b>
            <small className={isLit ? "green" : "muted"}>[{item.category}] · {stateLabel}</small>
            <em>{item.description}</em>
          </span>
        </label>;
      })}
    </div>
    <div className="core-card-actions">
      <button type="button" className="core-btn green" disabled={eccBusy || eccChecked.size === 0} onClick={() => void handleInstallEcc()}>
        <Download/> {eccBusy ? "Installazione via git archive…" : `Installa selezionate (${eccChecked.size})`}
      </button>
      {eccMsg && <span className="muted">{eccMsg}</span>}
    </div>
  </>;
}
