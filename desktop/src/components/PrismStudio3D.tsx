import { save } from "@tauri-apps/plugin-dialog";
import { Box, Camera, FolderOpen, Play, RotateCw, Square } from "lucide-react";
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import {
  studioBuild, studioCancel, studioCompare, studioDirectLook, studioError, studioExport, studioGenerate, studioGeometry, studioOpen,
  studioPreview, studioRerender, studioStatus,
  type StudioGeneration, type StudioGround, type StudioLight, type StudioProfile, type StudioRender,
  type StudioFrame, type StudioOptions, type StudioStyle,
} from "../lib/cad3d";
import { prepareAttachments } from "../lib/chat-attachments";
import { nativeChat, type LocalChatState, type Model } from "../lib/chat";
import { t } from "../lib/i18n";
import { WorkingNote } from "./WorkingLine";
import "./PrismStudio3D.css";

const Viewport = lazy(() => import("./PrismStudioViewport"));

interface Trial {
  name: string;
  result?: StudioRender;
  generation?: Pick<StudioGeneration, "generation_seconds" | "decode_tps">;
  defects?: string[];
  error?: string;
}

interface Operation {
  id: string;
  cancelled: boolean;
}

async function requestCancellation(run: Operation, current: () => Operation | null) {
  run.cancelled = true;
  while (current() === run) {
    const state = await studioCancel(run.id);
    if (state.cancelled) return;
    // Rust can be loading the local model before Python registers the request.
    await new Promise(resolve => setTimeout(resolve, 750));
  }
}

function restoreTrials(key: string): Trial[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(key) ?? "[]");
    return Array.isArray(value) ? value.filter(row => row?.result?.revision && row?.result?.scene) : [];
  } catch {
    return [];
  }
}

export function PrismStudio3D({ chat, mode, disabled, initialPrompt = "", initialCode = "", initialReference, initialScene }: {
  chat: LocalChatState;
  mode: "chat" | "benchmark";
  disabled: boolean;
  initialPrompt?: string;
  initialCode?: string;
  initialReference?: string;
  initialScene?: string;
}) {
  const benchmark = mode === "benchmark";
  const [capability, setCapability] = useState<Awaited<ReturnType<typeof studioStatus>>>();
  const [prompt, setPrompt] = useState(initialPrompt);
  const [source, setSource] = useState(initialCode);
  const [profile, setProfile] = useState<StudioProfile>("freecad");
  const [executedSource, setExecutedSource] = useState<{ scene: string; code: string }>();
  const [reference, setReference] = useState(initialReference);
  const [photoAspect, setPhotoAspect] = useState<number>();
  const storageKey = benchmark ? "prism.studio3d.benchmark" : `prism.studio3d.chat.${chat.sessionId}`;
  const [trials, setTrials] = useState<Trial[]>(() => restoreTrials(storageKey));
  const [light, setLight] = useState<StudioLight>("honey");
  const [style, setStyle] = useState<StudioStyle>("cycles");
  const [frame, setFrame] = useState<StudioFrame>(initialReference ? "reference" : trials[0]?.result?.frame ?? "landscape");
  const [ground, setGround] = useState<StudioGround>("piazza_cobble");
  const [critic, setCritic] = useState<boolean>();
  const [choices, setChoices] = useState<string[]>(() => chat.model ? [chat.model.id] : []);
  const [selectedTrial, selectTrial] = useState(0);
  const [stage, setStage] = useState("");
  const [error, setError] = useState("");
  const [angle, setAngle] = useState<"hero" | "quad" | "glb">("hero");
  const [preview, setPreview] = useState<{ key: string; url: string }>();
  const [previewError, setPreviewError] = useState<{ key: string; message: string }>();
  const pending = useRef<Operation | null>(null);
  const trial = trials[selectedTrial];
  const result = trial?.result;
  const models = (chat.catalog?.models ?? []).filter(model => !model.needsExternal && (!model.format || model.format.toLowerCase() === "gguf"));
  const selected = benchmark ? models.filter(model => choices.includes(model.id))
    : models.filter(model => model.id === chat.model?.id);
  const vision = selected.length > 0 && selected.every(model => model.vision);
  const refine = critic ?? (!benchmark && !source.trim() && !initialScene);
  const busy = Boolean(stage);
  const blocked = busy || disabled;
  const previewKey = result ? result.revision + angle : "";
  const lights = {
    honey: t("Honey · Warm sun"), sea: t("Sea · Clear daylight"),
    blue: t("Blue · Blue hour"), studio: t("Studio · Product"),
  };
  const styles = {
    cycles: t("Cycles photorealism"), animation: t("3D feature animation"),
    anime: t("Anime cel shading"), "low-poly": t("Low poly"),
  };
  const frames = {
    reference: t("Reference photo framing"), landscape: t("Landscape frame"),
    portrait: t("Portrait frame"), square: t("Square frame"),
  };
  const grounds = {
    piazza_cobble: t("3D cobblestones"), studio_cyclorama: t("Studio cyclorama"),
    marble_plinth: t("Marble plinth"), nature_ground: t("Natural ground"), none: t("None"),
  };
  const angles = { hero: t("Hero render"), quad: t("Four views"), glb: t("Interactive 3D") };

  useEffect(() => {
    if (!nativeChat) return;
    let live = true;
    void studioStatus().then(value => { if (live) setCapability(value); })
      .catch(failure => { if (live) setError(studioError(failure).error); });
    return () => {
      live = false;
      if (pending.current) {
        void requestCancellation(pending.current, () => pending.current).catch(() => {});
      }
    };
  }, []);

  useEffect(() => {
    if (!result) return;
    let live = true;
    void studioPreview(result, angle).then(output => {
      if (live) setPreview({ key: result.revision + angle, url: output.image });
    }).catch(failure => {
      if (live) setPreviewError({ key: result.revision + angle, message: studioError(failure).error });
    });
    return () => { live = false; };
  }, [result, angle]);

  useEffect(() => {
    if (!trials.some(row => row.result)) return;
    try { localStorage.setItem(storageKey, JSON.stringify(trials)); } catch { /* outputs remain on disk */ }
  }, [storageKey, trials]);

  function check(run: { cancelled: boolean }) {
    if (run.cancelled) throw new Error(t("Operation cancelled"));
  }

  async function pickImage(file?: File) {
    if (!file) return;
    try {
      const prepared = await prepareAttachments([file]);
      setReference(prepared.images[0]);
      if (prepared.images[0] !== reference) setPhotoAspect(undefined);
      setFrame("reference");
    } catch (failure) {
      setError(studioError(failure).error);
    }
  }

  async function renderOptions(run: Operation, model?: Model): Promise<StudioOptions> {
    const options = { light, ground, style, frame, photo_aspect: photoAspect, operation: run.id };
    if (!model) return options;
    check(run);
    setStage(reference ? t("Analyzing framing and materials from the photo") : t("Designing the Blender look"));
    const { direction, composition } = await studioDirectLook({
      operation: run.id, model_id: model.id, models_dir: chat.catalog?.directory, style,
      prompt: prompt.trim() || t("Match the Blender look to the reference."),
      reference: model.vision ? reference : undefined,
    });
    check(run);
    return { ...options, direction, composition: composition ?? undefined };
  }

  async function buildOne(model: Model | undefined, run: Operation,
    publish: (result: Trial) => void) {
    const name = model?.name ?? "FreeCAD";
    const generate = (extras?: { code: string; feedback?: string; scene?: string; revision?: string }) => {
      check(run);
      if (!model) throw new Error(t("Select a local GGUF model"));
      return studioGenerate({
        operation: run.id, model_id: model.id, models_dir: chat.catalog?.directory,
        prompt: prompt.trim() || t("Build an editable 3D scene from the reference photo."),
        reference, profile, ...extras,
      });
    };
    let code = source.trim();
    let generated: StudioGeneration | undefined;
    const preparedScene = !code ? initialScene : undefined;
    if (!code && !preparedScene) {
      setStage(t("Generating FreeCAD geometry"));
      generated = await generate();
      code = generated.code;
    }
    const options = await renderOptions(run, model);
    check(run);
    await chat.unloadModel();
    setStage(t("FreeCAD and Blender rendering"));
    let first: StudioRender;
    try {
      first = preparedScene ? await studioRerender(options, preparedScene) : await studioBuild(options, code);
    } catch (failure) {
      const detail = studioError(failure);
      if (!generated || detail.stage !== "freecad") throw failure;
      setStage(t("Correcting the FreeCAD script"));
      const retry = await generate({ code, feedback: detail.error.slice(-4500) });
      generated = { ...retry, generation_seconds: generated.generation_seconds + retry.generation_seconds };
      code = retry.code;
      check(run);
      await chat.unloadModel();
      setStage(t("FreeCAD and Blender rendering"));
      first = await studioBuild(options, code);
    }
    check(run);
    const generation = generated && { generation_seconds: generated.generation_seconds, decode_tps: generated.decode_tps };
    const base = { name, result: first, generation };
    publish(base);
    if (!refine || !model?.vision) return;
    try {
      setStage(t("Reviewing render with local vision"));
      if (preparedScene) code = (await studioGeometry(preparedScene)).code;
      const previous = generated?.plan ? JSON.stringify(generated.plan) : code;
      const review = await generate({ code: previous, scene: first.scene, revision: first.revision });
      check(run);
      if (!review.defects.length || review.code === code) return;
      await chat.unloadModel();
      setStage(t("Rendering revised geometry"));
      const revised = await studioBuild(options, review.code);
      check(run);
      if (reference) {
        setStage(t("Comparing both renders with the photo"));
        const choice = await studioCompare({
          operation: run.id, model_id: model.id, models_dir: chat.catalog?.directory,
          prompt: prompt.trim() || t("Build an editable 3D scene from the reference photo."), reference,
          scene: first.scene, revision: first.revision, candidate_scene: revised.scene, candidate_revision: revised.revision,
        });
        check(run);
        if (choice.preferred !== "candidate") return;
      }
      publish({ ...base, result: revised, defects: review.defects });
    } catch (failure) {
      if (!run.cancelled) publish({ ...base, error: studioError(failure).error });
    }
  }

  async function execute(rerender: boolean) {
    if (pending.current) return;
    const run = { id: crypto.randomUUID(), cancelled: false };
    pending.current = run;
    setError("");
    try {
      if (rerender && result && trial) {
        setStage(t("Updating the Blender render"));
        const options = await renderOptions(run, selected.find(model => model.name === trial.name) ?? selected[0]);
        options.composition ??= result.composition ?? undefined;
        options.photo_aspect ??= result.photo_aspect ?? undefined;
        if (!options.composition) options.camera_match = result.camera_match ?? undefined;
        check(run);
        await chat.unloadModel();
        check(run);
        setStage(t("Updating the Blender render"));
        const rendered = await studioRerender(options, result.scene);
        check(run);
        setTrials(rows => rows.map((row, i) => i === selectedTrial
          ? { ...trial, result: { ...rendered, geometry_seconds: result.geometry_seconds } } : row));
      } else {
        const queue = source.trim() || initialScene ? [selected[0]] : selected;
        setTrials([]);
        setAngle("hero");
        for (const [index, model] of queue.entries()) {
          check(run);
          const publish = (row: Trial) => {
            setTrials(rows => {
              const next = [...rows];
              next[index] = row;
              return next;
            });
            selectTrial(index);
          };
          try {
            await buildOne(model, run, publish);
          } catch (failure) {
            publish({ name: model?.name ?? "FreeCAD", error: studioError(failure).error });
          } finally {
            await chat.unloadModel();
          }
        }
      }
    } catch (failure) {
      setError(studioError(failure).error);
    } finally {
      try {
        await chat.unloadModel();
      } finally {
        pending.current = null;
        setStage("");
      }
    }
  }

  async function cancel() {
    const run = pending.current;
    if (!run) return;
    setStage(t("Cancelling 3D operation"));
    try {
      await requestCancellation(run, () => pending.current);
    } catch {
      if (pending.current === run) setError(t("Cancellation request failed"));
    }
  }

  async function artifact(kind: "blend" | "glb" | "folder") {
    if (!result) return;
    try {
      if (kind === "glb") {
        const path = await save({ defaultPath: "preview_pbr.glb", filters: [{ name: "glTF", extensions: ["glb"] }] });
        if (path) await studioExport(result, path);
      } else {
        await studioOpen(result, kind);
      }
    } catch (failure) { setError(studioError(failure).error); }
  }

  const canRun = capability?.available && !blocked && (source.trim() || initialScene
    || ((prompt.trim() || reference) && selected.length > 0 && (!reference || vision)));

  return <section className="prism-studio" aria-label="Prism Studio 3D">
    <div className="prism-studio-heading">
      <strong><Camera size={17}/> {benchmark ? t("Photoreal 3D benchmark") : "Prism Studio 3D"}</strong>
      <span>{capability?.available
        ? ["FreeCAD", "Cycles AgX", capability.cycles_devices[0]].filter(Boolean).join(" · ")
        : t("FreeCAD, Blender 5.3 and Cinematic Kit required")}</span>
    </div>
    {capability && !capability.available && <small>{[
      !capability.freecad && "PRISM_FREECAD_BIN", !capability.blender && "PRISM_BLENDER",
      !capability.kit && "PRISM_CINEMATIC_KIT",
    ].filter(Boolean).join(" · ")}</small>}
    {benchmark && <fieldset disabled={blocked}>
      <legend>{t("Local benchmark models")}</legend>
      {models.map(model => <label key={model.id} className="prism-studio-model">
        <input type="checkbox" checked={choices.includes(model.id)}
          onChange={event => setChoices(previous => event.target.checked
            ? [...previous, model.id] : previous.filter(id => id !== model.id))}/>
        {model.name}
      </label>)}
    </fieldset>}
    <label>{t("3D scene prompt")}
      <textarea value={prompt} disabled={blocked} rows={3} onChange={event => setPrompt(event.target.value)} />
    </label>
    <div className="prism-studio-grid">
      <label>{t("Geometry workflow")}
        <select value={profile} disabled={blocked}
          onChange={event => setProfile(event.target.value as StudioProfile)}>
          <option value="freecad">{t("FreeCAD script")}</option>
          <option value="architectural-facade">{t("Architectural facade from reference")}</option>
        </select>
      </label>
      <label>{t("Lighting preset")}
        <select value={light} disabled={blocked} onChange={event => setLight(event.target.value as StudioLight)}>
          {Object.entries(lights).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select>
      </label>
      <label>{t("Blender style")}
        <select value={style} disabled={blocked} onChange={event => setStyle(event.target.value as StudioStyle)}>
          {Object.entries(styles).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select>
      </label>
      <label>{t("Image framing")}
        <select value={frame} disabled={blocked} onChange={event => setFrame(event.target.value as StudioFrame)}>
          {Object.entries(frames).filter(([id]) => id !== "reference" || reference || result?.photo_aspect)
            .map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select>
      </label>
      <label>{t("Scene ground")}
        <select value={ground} disabled={blocked} onChange={event => setGround(event.target.value as StudioGround)}>
          {Object.entries(grounds).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select>
      </label>
      <label>{t("Reference photo")}
        <input type="file" accept="image/*" disabled={blocked} onChange={event => void pickImage(event.target.files?.[0])}/>
      </label>
      {reference && <div className="prism-studio-reference">
        <img src={reference} alt={t("Reference photo")} onLoad={event => {
          const { naturalWidth, naturalHeight } = event.currentTarget;
          setPhotoAspect(Math.min(5, Math.max(.2, naturalWidth / naturalHeight)));
        }}/>
        <button type="button" disabled={blocked} onClick={() => {
          setReference(undefined);
          setPhotoAspect(undefined);
          setFrame(current => current === "reference" ? "landscape" : current);
        }}>{t("Remove photo")}</button>
      </div>}
    </div>
    {reference && !vision && !source.trim() && <small>{t("Select a local model with vision for the reference photo")}</small>}
    <label className="prism-studio-toggle" data-on={refine && vision}>
      <input type="checkbox" checked={refine && vision} disabled={blocked || !vision}
        onChange={event => setCritic(event.target.checked)}/>{t("Vision refinement · 1 pass")}
    </label>
    <details open={initialCode ? true : undefined}>
      <summary>{t("Existing FreeCAD script")}</summary>
      <textarea aria-label={t("Existing FreeCAD script")} value={source} disabled={blocked}
        rows={6} onChange={event => setSource(event.target.value)}/>
    </details>
    <div className="prism-studio-actions">
      <button className="chat-blender-run" disabled={!canRun} type="button" onClick={() => void execute(false)}>
        <Play size={16}/> {benchmark ? t("Run 3D benchmark") : t("Build and render")}
      </button>
      {result && <button type="button" disabled={blocked || (!reference && light === result.light && ground === result.ground
        && style === (result.style ?? "cycles") && frame === (result.frame ?? "landscape"))}
        onClick={() => void execute(true)}><RotateCw size={16}/> {t("Re-render scene")}</button>}
      {busy && <button type="button" onClick={() => void cancel()}><Square size={16}/> {t("Cancel")}</button>}
    </div>
    {stage && <WorkingNote label={stage}/>}
    {error && <div role="alert">{error}</div>}
    {benchmark && trials.length > 0 && <div className="prism-studio-actions">
      {trials.map((row, i) => <button key={row.name + i} type="button" aria-pressed={i === selectedTrial}
        disabled={busy} onClick={() => selectTrial(i)}>{row.name} {row.result ? "✓" : "!"}</button>)}
    </div>}
    {trial?.error && <div role="alert">{trial.error}</div>}
    {result && <>
      <div className="prism-studio-results">
        <span>{styles[result.style ?? "cycles"]} · {result.device} · {result.parts} {t("CAD parts")} · {
          result.style === "low-poly" && result.mesh_faces !== undefined
            ? <>{result.mesh_faces.toLocaleString()} {t("Mesh faces")}</>
            : <>{result.faces.toLocaleString()} {t("Triangles")}</>
        }</span>
        {result.geometry_seconds != null && <span>FreeCAD {result.geometry_seconds} s</span>}
        <span>{t("Hero render")} {result.hero_seconds} s · {t("All outputs")} {result.render_seconds} s</span>
        {result.details ? <span>{result.details} {t("Scene details")}</span> : null}
        {result.composition && <span>{t("Automatic framing from photo")}</span>}
        {trial.generation && <span>{trial.name} · {t("Model generation")} {trial.generation.generation_seconds} s
          {trial.generation.decode_tps != null && ` · ${trial.generation.decode_tps.toFixed(1)} tok/s`}</span>}
      </div>
      {trial.defects && <ul>{trial.defects.map((defect, i) => <li key={i}>{defect}</li>)}</ul>}
      <div className="prism-studio-actions">
        {(["hero", "quad", "glb"] as const).map(id => <button key={id} type="button" aria-pressed={angle === id}
          onClick={() => setAngle(id)}>{angles[id]}</button>)}
      </div>
      {previewError?.key === previewKey && <div role="alert">{previewError.message}</div>}
      {preview?.key === previewKey && (angle === "glb"
        ? <Suspense fallback={<div role="status">{t("Loading 3D preview")}</div>}><Viewport data={preview.url}/></Suspense>
        : <img className="prism-studio-preview" src={preview.url} alt={angles[angle]}/>)}
      <div className="prism-studio-actions">
        <button type="button" disabled={blocked} onClick={() => void artifact("blend")}><Box size={16}/> {t("Open .blend")}</button>
        <button type="button" disabled={blocked} onClick={() => void artifact("glb")}>{t("Export .glb")}</button>
        <button type="button" disabled={blocked} onClick={() => void artifact("folder")}><FolderOpen size={16}/> {t("Open output folder")}</button>
        <button type="button" disabled={blocked} aria-expanded={executedSource?.scene === result.scene}
          onClick={() => {
            if (executedSource?.scene === result.scene) {
              setExecutedSource(undefined);
            } else {
              void studioGeometry(result.scene)
                .then(({ code }) => setExecutedSource({ scene: result.scene, code }))
                .catch(failure => setError(studioError(failure).error));
            }
          }}>{t("View executed FreeCAD script")}</button>
      </div>
      {executedSource?.scene === result.scene &&
        <textarea readOnly rows={12} value={executedSource.code} aria-label={t("View executed FreeCAD script")}/>}
    </>}
  </section>;
}
