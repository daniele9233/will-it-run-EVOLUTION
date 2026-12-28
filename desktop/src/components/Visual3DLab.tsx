/** Unified Visual 3D Lab — Single 3D visual playground inside Benchmarks:
 *  - Dropdown of 5 progressive Master Prompts (Lv. 1 Easy -> Lv. 5 Extreme) for 3D models & animated scenes
 *  - Reference photo upload (Image -> 3D) supporting both animated WebGL (Three.js) and Photoreal Cycles/FreeCAD/GLB
 *  - Auto-discovers ALL installed local models (GGUF, .basalt, Strata, qwen4_fast) with guaranteed VRAM cleanup
 */

import { save as saveDialog } from "@tauri-apps/plugin-dialog";
import {
  Box,
  Camera,
  Code2,
  Download,
  FolderOpen,
  ImagePlus,
  KeyRound,
  Layers,
  Play,
  RefreshCw,
  Square,
  X,
} from "lucide-react";
import { lazy, Suspense, useEffect, useMemo, useRef, useState } from "react";

import {
  MASTER_3D_PROMPTS,
  runBenchVisual3D,
  saveBenchText,
  type Visual3DRunResult,
} from "../lib/bench";
import {
  studioBuild,
  studioCancel,
  studioDirectLook,
  studioError,
  studioExport,
  studioGenerate,
  studioOpen,
  studioPreview,
  studioStatus,
  type StudioProfile,
  type StudioRender,
  type StudioStyle,
} from "../lib/cad3d";
import { nativeChat, type LocalChatState, type Model } from "../lib/chat";
import { prepareAttachments } from "../lib/chat-attachments";
import { ensureLocalRuntime, type CloudModelSpec } from "../lib/core";
import { ThreeBenchPreview } from "./ThreeBenchPreview";
import { WorkingNote } from "./WorkingLine";

const Viewport = lazy(() => import("./PrismStudioViewport"));

type Visual3DEngine = "webgl" | "photoreal";

interface WebglTrial {
  modelId: string;
  modelName: string;
  result?: Visual3DRunResult;
  error?: string;
}

interface PhotorealTrial {
  modelId: string;
  modelName: string;
  render?: StudioRender;
  generationSeconds?: number;
  decodeTps?: number | null;
  code?: string;
  error?: string;
}

interface LabModelChoice {
  id: string;
  name: string;
  kind: "local" | "cloud";
  vision: boolean;
  engine: string;
  provider?: string;
  cloudModelId?: string;
}

export function Visual3DLab({
  chat,
  disabled,
  canonicalCtx,
  cloudModels = [],
  onOpenApiKeys,
}: {
  chat: LocalChatState;
  disabled: boolean;
  canonicalCtx: number;
  cloudModels?: CloudModelSpec[];
  onOpenApiKeys?: () => void;
}) {
  const [presetId, setPresetId] = useState<string>(MASTER_3D_PROMPTS[1]!.id);
  const [prompt, setPrompt] = useState<string>(MASTER_3D_PROMPTS[1]!.prompt);
  const [engine, setEngine] = useState<Visual3DEngine>("webgl");
  const [photorealProfile, setPhotorealProfile] = useState<StudioProfile>("freecad");
  const [photorealStyle, setPhotorealStyle] = useState<StudioStyle>("cycles");
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [reference, setReference] = useState<string | undefined>();
  const [photoAspect, setPhotoAspect] = useState<number | undefined>();

  const [cadCap, setCadCap] = useState<Awaited<ReturnType<typeof studioStatus>> | null>(null);
  const [busyStage, setBusyStage] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const [webglTrials, setWebglTrials] = useState<WebglTrial[]>([]);
  const [photorealTrials, setPhotorealTrials] = useState<PhotorealTrial[]>([]);
  const [activePhotoAngle, setActivePhotoAngle] = useState<"hero" | "quad" | "glb">("hero");
  const [photoPreviews, setPhotoPreviews] = useState<Record<string, string>>({});

  const cancelRef = useRef(false);
  const runLockRef = useRef(false);
  const activeOpIdRef = useRef<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const localModels = useMemo<Model[]>(
    () => (chat.catalog?.models ?? []).filter(m => !m.needsExternal),
    [chat.catalog?.models],
  );

  const allModels = useMemo<LabModelChoice[]>(() => {
    const out: LabModelChoice[] = localModels.map(m => ({
      id: m.id,
      name: m.name,
      kind: "local",
      vision: !!m.vision,
      engine: m.recommendedBackend || "llama.cpp",
    }));
    for (const cm of cloudModels) {
      out.push({
        id: cm.key,
        name: cm.label,
        kind: "cloud",
        vision: !!cm.vision,
        engine: `cloud:${cm.provider}`,
        provider: cm.provider,
        cloudModelId: cm.model_id,
      });
    }
    return out;
  }, [localModels, cloudModels]);

  // Auto-select first installed local model once catalog loads
  useEffect(() => {
    if (allModels.length === 0) return;
    setSelectedIds(prev => {
      const stillValid = prev.filter(id => allModels.some(m => m.id === id));
      if (stillValid.length > 0) return stillValid;
      const preferred = allModels.find(m => m.id === chat.model?.id) ?? allModels[0]!;
      return [preferred.id];
    });
  }, [allModels, chat.model?.id]);

  // Probe FreeCAD + Blender Cycles readiness once
  useEffect(() => {
    if (!nativeChat) return;
    let alive = true;
    void studioStatus()
      .then(st => { if (alive) setCadCap(st); })
      .catch(() => { if (alive) setCadCap(null); });
    return () => { alive = false; };
  }, []);

  // Load previews for photoreal renders whenever angle or trials change
  useEffect(() => {
    let alive = true;
    for (const tr of photorealTrials) {
      if (!tr.render) continue;
      const key = `${tr.render.revision}:${activePhotoAngle}`;
      if (photoPreviews[key]) continue;
      void studioPreview(tr.render, activePhotoAngle)
        .then(out => {
          if (alive) setPhotoPreviews(prev => ({ ...prev, [key]: out.image }));
        })
        .catch(() => {});
    }
    return () => { alive = false; };
  }, [photorealTrials, activePhotoAngle, photoPreviews]);

  const selectedModels = useMemo(
    () => allModels.filter(m => selectedIds.includes(m.id)),
    [allModels, selectedIds],
  );
  const allSelectedHaveVision = selectedModels.length > 0 && selectedModels.every(m => m.vision);
  const hasSelectedCloud = selectedModels.some(m => m.kind === "cloud");
  const busy = Boolean(busyStage);
  const blocked = busy || disabled || !nativeChat;

  function handlePresetChange(nextId: string) {
    setPresetId(nextId);
    const found = MASTER_3D_PROMPTS.find(p => p.id === nextId);
    if (found) {
      setPrompt(found.prompt);
      if (!reference) setEngine(found.defaultEngine);
    }
  }

  async function handlePickPhoto(file?: File) {
    if (!file) return;
    setError("");
    try {
      const prepared = await prepareAttachments([file]);
      const img = prepared.images[0];
      if (!img) {
        setError("Immagine non riconosciuta. Usa PNG, JPEG o WebP.");
        return;
      }
      setReference(img);
      setPhotoAspect(undefined);
      if (cadCap?.available) setEngine("photoreal");
    } catch (e) {
      setError(String(e));
    }
  }

  async function handleStop() {
    cancelRef.current = true;
    if (activeOpIdRef.current) {
      void studioCancel(activeOpIdRef.current).catch(() => {});
    }
    setBusyStage("Arresto e rilascio VRAM…");
  }

  async function handleRun() {
    if (blocked || runLockRef.current || selectedModels.length === 0) return;
    const cleanPrompt = prompt.trim() || (reference ? "Ricostruisci fedelmente in 3D il soggetto nella foto di riferimento." : "");
    if (!cleanPrompt) {
      setError("Scegli un Master Prompt 3D, scrivi una descrizione oppure allega una foto.");
      return;
    }
    if (reference && !allSelectedHaveVision) {
      setError("Hai allegato una foto di riferimento: seleziona solo modelli con Visione attiva.");
      return;
    }

    runLockRef.current = true;
    cancelRef.current = false;
    setError("");
    setNotice("");
    const activePreset = MASTER_3D_PROMPTS.find(p => p.id === presetId);
    const title = activePreset ? activePreset.title : "Scena 3D Personalizzata";
    const modelsDir = chat.catalog?.directory || "";

    try {
      if (engine === "webgl") {
        setWebglTrials([]);
        try {
          for (const model of selectedModels) {
            if (cancelRef.current) break;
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
              if (model.kind === "cloud") {
                setBusyStage(`${model.name} (API): generazione scena 3D in corso…`);
                runtimeHandle = {
                  kind: "cloud",
                  provider: model.provider ?? "",
                  cloud_model_id: model.cloudModelId ?? "",
                  engine: model.engine,
                  ctx_size: canonicalCtx,
                  vision: model.vision,
                };
              } else {
                setBusyStage(`Avvio ${model.name} (scena 3D WebGL)…`);
                const rt = await ensureLocalRuntime(modelsDir, model.id, canonicalCtx, Boolean(reference), null, true);
                if (cancelRef.current) break;
                setBusyStage(`${model.name}: generazione scena 3D in corso…`);
                runtimeHandle = {
                  kind: "local",
                  endpoint: rt.endpoint,
                  token: rt.token,
                  served_model: rt.model,
                  engine: model.engine,
                  ctx_size: rt.ctxSize,
                  target_pid: rt.pid,
                  vision: rt.vision,
                };
              }
              const res = await runBenchVisual3D({
                prompt: cleanPrompt,
                title,
                reference_image: reference ?? null,
                runtime: runtimeHandle,
                temperature: 0.1,
                max_tokens: 5120,
                seed: 42,
              });
              setWebglTrials(prev => [...prev, { modelId: model.id, modelName: model.name, result: res }]);
            } catch (e) {
              setWebglTrials(prev => [...prev, { modelId: model.id, modelName: model.name, error: String(e) }]);
            } finally {
              if (model.kind === "local") await chat.unloadModel();
            }
          }
        } finally {
          if (selectedModels.some(m => m.kind === "local")) await chat.unloadModel();
          setBusyStage("");
        }
        return;
      }

      // Photoreal Blender Cycles + FreeCAD + GLB (ideal for Reference Photo -> 3D)
      if (!cadCap?.available) {
        setError("Modalità Fotorealistica richiede FreeCAD, Blender 5.3 e Cinematic Kit. Passa a 'Scena 3D in Movimento (WebGL)' per un'anteprima immediata.");
        return;
      }
      if (hasSelectedCloud) {
        setError("La modalità Fotorealistica Cycles utilizza modelli locali. Per testare i modelli API Cloud (Claude, ChatGPT, DeepSeek, Gemini) seleziona 'Scena 3D Animata (WebGL)'.");
        return;
      }

      setPhotorealTrials([]);
      setActivePhotoAngle("hero");
      try {
        for (const model of selectedModels) {
          if (cancelRef.current) break;
          const opId = crypto.randomUUID();
          activeOpIdRef.current = opId;
          try {
            setBusyStage(`${model.name}: generazione geometria 3D…`);
            const gen = await studioGenerate({
              operation: opId,
              model_id: model.id,
              models_dir: modelsDir || undefined,
              prompt: cleanPrompt,
              reference,
              profile: photorealProfile,
            });
            if (cancelRef.current) break;

            setBusyStage(`${model.name}: definizione materiali e inquadratura…`);
            const { direction, composition } = await studioDirectLook({
              operation: opId,
              model_id: model.id,
              models_dir: modelsDir || undefined,
              prompt: cleanPrompt,
              reference: model.vision ? reference : undefined,
              style: photorealStyle,
            });
            if (cancelRef.current) break;

            await chat.unloadModel();
            setBusyStage(`${model.name}: rendering Cycles AgX + esportazione GLB…`);
            const opts = {
              operation: opId,
              light: "studio" as const,
              ground: reference ? ("piazza_cobble" as const) : ("studio_cyclorama" as const),
              style: photorealStyle,
              frame: reference ? ("reference" as const) : ("landscape" as const),
              photo_aspect: photoAspect,
              direction,
              composition: composition ?? undefined,
            };

            let render: StudioRender;
            let finalCode = gen.code;
            let totalGenSec = gen.generation_seconds;
            try {
              render = await studioBuild(opts, finalCode);
            } catch (buildErr) {
              const detail = studioError(buildErr);
              if (detail.stage !== "freecad") throw buildErr;
              setBusyStage(`${model.name}: correzione automatica geometria…`);
              const retry = await studioGenerate({
                operation: opId,
                model_id: model.id,
                models_dir: modelsDir || undefined,
                prompt: cleanPrompt,
                reference,
                profile: photorealProfile,
                code: finalCode,
                feedback: detail.error.slice(-4000),
              });
              finalCode = retry.code;
              totalGenSec += retry.generation_seconds;
              await chat.unloadModel();
              setBusyStage(`${model.name}: nuovo rendering Cycles AgX…`);
              render = await studioBuild(opts, finalCode);
            }

            setPhotorealTrials(prev => [
              ...prev,
              {
                modelId: model.id,
                modelName: model.name,
                render,
                generationSeconds: Math.round(totalGenSec * 10) / 10,
                decodeTps: gen.decode_tps,
                code: finalCode,
              },
            ]);
          } catch (e) {
            setPhotorealTrials(prev => [
              ...prev,
              { modelId: model.id, modelName: model.name, error: studioError(e).error },
            ]);
          } finally {
            activeOpIdRef.current = null;
            await chat.unloadModel();
          }
        }
      } finally {
        activeOpIdRef.current = null;
        await chat.unloadModel();
        setBusyStage("");
      }
    } finally {
      runLockRef.current = false;
    }
  }

  async function handleSaveHtml(modelName: string, html: string) {
    const slug = modelName.replace(/[^a-zA-Z0-9_-]+/g, "_").slice(0, 36);
    const defaultName = `prism_3d_${slug}_${presetId}.html`;
    try {
      let dest: string | null = null;
      try {
        const picked = await saveDialog({
          title: "Esporta scena 3D interattiva HTML",
          defaultPath: defaultName,
          filters: [{ name: "Scena HTML Three.js", extensions: ["html"] }],
        });
        if (picked === null) return;
        if (typeof picked === "string" && picked.trim()) dest = picked;
      } catch {
        dest = null;
      }
      const saved = await saveBenchText(defaultName, html, dest);
      setNotice(`Scena 3D salvata in ${saved.path}`);
    } catch (e) {
      setError(String(e));
    }
  }

  async function handleExportGlb(render: StudioRender) {
    try {
      const dest = await saveDialog({
        title: "Esporta modello 3D (.glb)",
        defaultPath: "prism_3d_model.glb",
        filters: [{ name: "glTF Binary", extensions: ["glb"] }],
      });
      if (!dest || typeof dest !== "string") return;
      await studioExport(render, dest);
      setNotice(`Modello GLB esportato in ${dest}`);
    } catch (e) {
      setError(studioError(e).error);
    }
  }

  return (
    <div className="v3d-lab">
      {/* Compact control panel */}
      <div className="arena-card v3d-controls">
        <div className="arena-card-head">
          <div>
            <h3>Laboratorio Visivo 3D</h3>
            <p className="arena-sub">
              Prova i modelli dal vivo con 5 Master Prompt in ordine di difficoltà oppure allega una foto per ricrearla in 3D.
            </p>
          </div>
          <div className="arena-btn-group">
            {onOpenApiKeys && (
              <button type="button" className="arena-btn" disabled={busy} onClick={onOpenApiKeys}>
                <KeyRound size={13} /> API Frontiera
              </button>
            )}
            <button
              type="button"
              className="arena-btn"
              disabled={busy || chat.scanning}
              onClick={() => void chat.scan(chat.catalog?.directory)}
            >
              <RefreshCw size={13} /> Aggiorna modelli
            </button>
          </div>
        </div>

        {/* 1. Model chips */}
        <div className="v3d-row">
          <span className="v3d-label">Modelli da provare ({selectedModels.length})</span>
          {allModels.length === 0 ? (
            <p className="arena-sub">Nessun modello trovato. Scarica un modello locale oppure inserisci una API key in API Frontiera.</p>
          ) : (
            <div className="v3d-model-chips">
              {allModels.map(m => {
                const on = selectedIds.includes(m.id);
                return (
                  <button
                    key={m.id}
                    type="button"
                    className={`v3d-model-chip${on ? " on" : ""}`}
                    aria-pressed={on}
                    disabled={busy}
                    onClick={() =>
                      setSelectedIds(prev =>
                        prev.includes(m.id) ? prev.filter(id => id !== m.id) : [...prev, m.id],
                      )
                    }
                  >
                    <span className="v3d-dot" aria-hidden="true" />
                    <span className="v3d-model-name" title={m.name}>{m.name}</span>
                    {m.kind === "cloud" && <span className="arena-api-badge">API</span>}
                    {m.vision && <small>Vision</small>}
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {/* 2. Master Prompt dropdown + Output Engine */}
        <div className="v3d-grid">
          <label className="v3d-field">
            <span>Master Prompt 3D (dal più facile al più difficile)</span>
            <select
              className="v3d-select"
              value={presetId}
              disabled={busy}
              onChange={e => handlePresetChange(e.target.value)}
            >
              {MASTER_3D_PROMPTS.map(p => (
                <option key={p.id} value={p.id}>
                  {p.difficultyLabel} — {p.title}
                </option>
              ))}
              <option value="custom">Prompt personalizzato…</option>
            </select>
          </label>

          <div className="v3d-field">
            <span>Motore di rendering</span>
            <div className="arena-seg" role="group" aria-label="Motore 3D">
              <button
                type="button"
                aria-pressed={engine === "webgl"}
                disabled={busy}
                onClick={() => setEngine("webgl")}
              >
                <Layers size={13} /> Scena 3D Animata (WebGL)
              </button>
              <button
                type="button"
                aria-pressed={engine === "photoreal"}
                disabled={busy || !cadCap?.available}
                title={cadCap?.available ? "FreeCAD + Blender Cycles AgX + GLB" : "Richiede FreeCAD + Blender + Cinematic Kit"}
                onClick={() => setEngine("photoreal")}
              >
                <Camera size={13} /> Fotorealistico / da Foto (Cycles)
              </button>
            </div>
          </div>
        </div>

        {/* 3. Prompt + Reference Photo drop */}
        <div className="v3d-prompt-row">
          <label className="v3d-field v3d-prompt-field">
            <span>Descrizione 3D {reference ? "(opzionale con foto allegata)" : ""}</span>
            <textarea
              className="v3d-textarea"
              rows={3}
              disabled={busy}
              value={prompt}
              placeholder="Descrivi il modello o la scena 3D in movimento, oppure allega una foto a destra…"
              onChange={e => {
                setPrompt(e.target.value);
                if (presetId !== "custom") setPresetId("custom");
              }}
            />
          </label>

          <div className="v3d-photo-box">
            <input
              ref={fileInputRef}
              type="file"
              accept="image/*"
              hidden
              disabled={busy}
              onChange={e => void handlePickPhoto(e.target.files?.[0])}
            />
            {reference ? (
              <div className="v3d-photo-preview">
                <img
                  src={reference}
                  alt="Foto di riferimento 3D"
                  onLoad={e => {
                    const { naturalWidth, naturalHeight } = e.currentTarget;
                    if (naturalWidth > 0 && naturalHeight > 0) {
                      setPhotoAspect(Math.min(5, Math.max(0.2, naturalWidth / naturalHeight)));
                    }
                  }}
                />
                <div className="v3d-photo-actions">
                  <span>Foto allegata</span>
                  <button
                    type="button"
                    className="arena-btn"
                    disabled={busy}
                    onClick={() => {
                      setReference(undefined);
                      setPhotoAspect(undefined);
                      if (fileInputRef.current) fileInputRef.current.value = "";
                    }}
                  >
                    <X size={12} /> Rimuovi
                  </button>
                </div>
              </div>
            ) : (
              <button
                type="button"
                className="v3d-photo-drop"
                disabled={busy}
                onClick={() => fileInputRef.current?.click()}
              >
                <ImagePlus size={18} />
                <strong>Allega foto riferimento</strong>
                <small>Il modello ricrea il soggetto in 3D</small>
              </button>
            )}
          </div>
        </div>

        {engine === "photoreal" && cadCap?.available && (
          <div className="v3d-inline-opts">
            <label>
              <span>Workflow</span>
              <select
                className="v3d-select-sm"
                value={photorealProfile}
                disabled={busy}
                onChange={e => setPhotorealProfile(e.target.value as StudioProfile)}
              >
                <option value="freecad">Oggetto / Scena FreeCAD</option>
                <option value="architectural-facade">Facciata architettonica da foto</option>
              </select>
            </label>
            <label>
              <span>Stile</span>
              <select
                className="v3d-select-sm"
                value={photorealStyle}
                disabled={busy}
                onChange={e => setPhotorealStyle(e.target.value as StudioStyle)}
              >
                <option value="cycles">Fotorealistico Cycles</option>
                <option value="animation">Animazione 3D</option>
                <option value="anime">Anime Cel Shading</option>
                <option value="low-poly">Low Poly</option>
              </select>
            </label>
          </div>
        )}

        {reference && !allSelectedHaveVision && selectedModels.length > 0 && (
          <div className="core-banner warn">
            <span>Almeno uno dei modelli selezionati non ha la Visione attiva: deselezionalo per generare 3D da foto.</span>
          </div>
        )}

        <div className="v3d-launch">
          <div className="arena-sub">
            {engine === "webgl"
              ? "Renderizza una scena Three.js interattiva a 60 fps (trascina per ruotare, zoom e animazione live)."
              : "Genera geometria CAD + render Cycles AgX e modello .GLB interattivo."}
          </div>
          <div className="arena-btn-group">
            {busy ? (
              <button type="button" className="arena-btn danger" onClick={() => void handleStop()}>
                <Square size={13} /> Ferma &amp; Libera VRAM
              </button>
            ) : (
              <button
                type="button"
                className="arena-btn primary"
                disabled={blocked || selectedModels.length === 0 || (Boolean(reference) && !allSelectedHaveVision)}
                onClick={() => void handleRun()}
              >
                <Play size={14} /> Genera &amp; Guarda in 3D ({selectedModels.length})
              </button>
            )}
          </div>
        </div>

        {busyStage && <WorkingNote label={busyStage} />}
        {error && (
          <div className="core-banner warn">
            <span>{error}</span>
            <button type="button" onClick={() => setError("")}><X size={13} /></button>
          </div>
        )}
        {notice && (
          <div className="core-banner ok">
            <span>{notice}</span>
            <button type="button" onClick={() => setNotice("")}><X size={13} /></button>
          </div>
        )}
      </div>

      {/* Live WebGL Results */}
      {webglTrials.length > 0 && (
        <div className="v3d-results-grid">
          {webglTrials.map((tr, i) => (
            <div key={`${tr.modelId}:${i}`} className="arena-card v3d-result-card">
              <div className="arena-card-head">
                <strong title={tr.modelName}>{tr.modelName}</strong>
                {tr.result && (
                  <div className="arena-pills">
                    <span className={`arena-pill ${tr.result.ok ? "ok" : "bad"}`}>
                      {tr.result.ok ? `${tr.result.score.toFixed(0)}%` : "FALLITO"}
                    </span>
                    {tr.result.decode_tps != null && (
                      <span className="arena-pill">{tr.result.decode_tps.toFixed(1)} tok/s</span>
                    )}
                    {tr.result.duration_ms != null && (
                      <span className="arena-pill">{(tr.result.duration_ms / 1000).toFixed(1)}s</span>
                    )}
                  </div>
                )}
              </div>

              {tr.error && <div className="core-banner warn"><span>{tr.error}</span></div>}

              {tr.result?.scene_bundle ? (
                <ThreeBenchPreview bundle={tr.result.scene_bundle} stats={tr.result.stats} height={310} />
              ) : tr.result ? (
                <div className="bench-render-empty">
                  Il modello non ha prodotto una scena Three.js valida. Controlla gli errori sotto.
                </div>
              ) : null}

              {tr.result && (
                <>
                  <div className="bench-checks">
                    {tr.result.checks.map((ck, idx) => (
                      <div key={idx} className={`bench-check-row ${ck.passed ? "ok" : "fail"}`}>
                        <b>{ck.passed ? "✓" : "✗"}</b>
                        <span><b>{ck.name}:</b> {ck.detail}</span>
                      </div>
                    ))}
                  </div>
                  <div className="v3d-card-foot">
                    {tr.result.html && (
                      <button
                        type="button"
                        className="arena-btn"
                        onClick={() => void handleSaveHtml(tr.modelName, tr.result!.html!)}
                      >
                        <Download size={13} /> Esporta HTML interattivo
                      </button>
                    )}
                    {tr.result.extracted_code && (
                      <details className="bench-code-details v3d-code">
                        <summary><Code2 size={13} /> Codice Three.js ({tr.result.extracted_code.length} char)</summary>
                        <pre>{tr.result.extracted_code}</pre>
                      </details>
                    )}
                  </div>
                </>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Photoreal Cycles / FreeCAD / GLB Results */}
      {photorealTrials.length > 0 && (
        <div className="v3d-results-grid">
          {photorealTrials.map((tr, i) => {
            const key = tr.render ? `${tr.render.revision}:${activePhotoAngle}` : "";
            const previewUrl = key ? photoPreviews[key] : undefined;
            return (
              <div key={`${tr.modelId}:${i}`} className="arena-card v3d-result-card">
                <div className="arena-card-head">
                  <strong title={tr.modelName}>{tr.modelName}</strong>
                  <div className="arena-pills">
                    {tr.render && (
                      <>
                        <span className="arena-pill ok">{tr.render.parts} parti · {tr.render.faces.toLocaleString()} tri</span>
                        {tr.decodeTps != null && <span className="arena-pill">{tr.decodeTps.toFixed(1)} tok/s</span>}
                      </>
                    )}
                  </div>
                </div>

                {tr.error && <div className="core-banner warn"><span>{tr.error}</span></div>}

                {tr.render && (
                  <>
                    <div className="arena-seg" role="group" aria-label="Vista render">
                      {(["hero", "quad", "glb"] as const).map(ang => (
                        <button
                          key={ang}
                          type="button"
                          aria-pressed={activePhotoAngle === ang}
                          onClick={() => setActivePhotoAngle(ang)}
                        >
                          {ang === "hero" ? "Render Hero" : ang === "quad" ? "4 Viste" : "3D Interattivo"}
                        </button>
                      ))}
                    </div>

                    <div className="v3d-photo-stage">
                      {previewUrl ? (
                        activePhotoAngle === "glb" ? (
                          <Suspense fallback={<div className="bench-render-empty">Caricamento viewport 3D…</div>}>
                            <Viewport data={previewUrl} />
                          </Suspense>
                        ) : (
                          <img src={previewUrl} alt={`${tr.modelName} ${activePhotoAngle}`} />
                        )
                      ) : (
                        <div className="bench-render-empty">Caricamento anteprima…</div>
                      )}
                    </div>

                    <div className="arena-btn-group">
                      <button type="button" className="arena-btn" onClick={() => void studioOpen(tr.render!, "blend")}>
                        <Box size={13} /> Apri in Blender
                      </button>
                      <button type="button" className="arena-btn" onClick={() => void handleExportGlb(tr.render!)}>
                        <Download size={13} /> Esporta .glb
                      </button>
                      <button type="button" className="arena-btn" onClick={() => void studioOpen(tr.render!, "folder")}>
                        <FolderOpen size={13} /> Apri cartella
                      </button>
                    </div>
                  </>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
