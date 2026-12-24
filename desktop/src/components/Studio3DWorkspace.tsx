import { save } from "@tauri-apps/plugin-dialog";
import {
  Bone,
  Box,
  Camera,
  Download,
  FolderOpen,
  ImagePlus,
  Layers,
  LayoutGrid,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  RotateCw,
  Sparkles,
  Square,
  X,
} from "lucide-react";
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { prepareAttachments } from "../lib/chat-attachments";
import { nativeChat } from "../lib/chat";
import { t } from "../lib/i18n";
import {
  formatStudio3DError,
  studio3dApplyPatch,
  studio3dCancel,
  studio3dCritique,
  studio3dExport,
  studio3dFetchBinary,
  studio3dJob,
  studio3dOpen,
  studio3dPlan,
  studio3dRender,
  studio3dRun,
  studio3dRuntimeCancel,
  studio3dRuntimeInstall,
  studio3dRuntimeJob,
  studio3dRuntimeUninstall,
  studio3dStatus,
  studio3dSyncLive,
  type Studio3DCritiqueResult,
  type Studio3DEngine,
  type Studio3DJob,
  type Studio3DMode,
  type Studio3DPlan,
  type Studio3DRuntimeInstallJob,
  type Studio3DRuntimePack,
  type Studio3DStatus,
  type Studio3DStyle,
  type Studio3DTransport,
  type ViewportCameraPose,
} from "../lib/studio3d";
import type { ViewportBuildProgress, ViewportMeshStats, ViewportShading, ViewportViewMode } from "./PrismStudioViewport";
import type { PanelProps } from "./Terminal";
import "./Studio3DWorkspace.css";

const Viewport = lazy(() => import("./PrismStudioViewport"));

const DEFAULT_SKILLS = [
  { id: "full-asset", name: "Asset 3D Completo", description: "Blockout, dettagli, PBR, luci da studio e render finale.", recommended_mode: "auto" as Studio3DMode, recommended_style: "cycles" as Studio3DStyle },
  { id: "sculpt-organic", name: "Scultura Organica", description: "Forme morbide con suddivisione e displacement scultoreo.", recommended_mode: "sculpt" as Studio3DMode, recommended_style: "cycles" as Studio3DStyle },
  { id: "box-hardsurface", name: "Box Modeling & Prodotto", description: "Hard-surface con bevel, normali pesate e cyclorama.", recommended_mode: "box" as Studio3DMode, recommended_style: "cad" as Studio3DStyle, recommended_engine: "auto" as Studio3DEngine },
  { id: "cad-engineering", name: "Oggetto CAD / Stampa 3D", description: "CAD parametrico B-Rep (SolidCraft · 0 VRAM) con export .STEP/.STL + look-dev Blender.", recommended_mode: "box" as Studio3DMode, recommended_style: "cad" as Studio3DStyle, recommended_engine: "solidcraft" as Studio3DEngine },
  { id: "photo-reconstruct", name: "Ricostruzione da Foto · MapAnything", description: "1..N foto → mesh metrica 3D + pose camera OpenCV→Blender (Apache-2.0 · CUDA & macOS MPS).", recommended_mode: "box" as Studio3DMode, recommended_style: "cycles" as Studio3DStyle, recommended_engine: "mapanything" as Studio3DEngine },
  { id: "neural-sculpt", name: "Generazione Neurale · Hunyuan3D", description: "Pack opzionale CUDA 2-Stage (Shape ~10 GiB → Paint PBR low-VRAM) → look-dev Blender.", recommended_mode: "sculpt" as Studio3DMode, recommended_style: "cycles" as Studio3DStyle, recommended_engine: "hunyuan3d" as Studio3DEngine },
  { id: "character-rig", name: "Personaggio Animabile · Auto-Rig", description: "Personaggio + scheletro/skin weights (UniRig o Blender Auto-Rig) + clip test + FBX.", recommended_mode: "sculpt" as Studio3DMode, recommended_style: "animation" as Studio3DStyle, recommended_engine: "blender" as Studio3DEngine, auto_rig: true },
  { id: "blender-cycles", name: "Fotorealismo Cycles", description: "Cycles AgX con materiali fisici e luce naturale.", recommended_mode: "auto" as Studio3DMode, recommended_style: "cycles" as Studio3DStyle },
  { id: "blender-animation", name: "Animazione 3D Stilizzata", description: "Silhouette leggibile da film 3D e rim light.", recommended_mode: "sculpt" as Studio3DMode, recommended_style: "animation" as Studio3DStyle },
  { id: "blender-anime", name: "Anime / Cel Shading", description: "Stile anime grafico con colori vibranti e ombre nette.", recommended_mode: "sculpt" as Studio3DMode, recommended_style: "anime" as Studio3DStyle },
  { id: "blender-low-poly", name: "Low-Poly Game Ready", description: "Mesh sfaccettata leggera con flat shading pulito.", recommended_mode: "box" as Studio3DMode, recommended_style: "low-poly" as Studio3DStyle },
  { id: "architectural-facade", name: "Architettura & Facciate", description: "Archi, colonne, nicchie profonde e luce solare radente.", recommended_mode: "box" as Studio3DMode, recommended_style: "cycles" as Studio3DStyle },
];

export function Studio3DWorkspace(w: PanelProps) {
  const [status, setStatus] = useState<Studio3DStatus | null>(null);
  const [prompt, setPrompt] = useState(w.draft || "");
  const [references, setReferences] = useState<string[]>([]);
  const [style, setStyle] = useState<Studio3DStyle>("cycles");
  const [mode, setMode] = useState<Studio3DMode>("auto");
  const [skillId, setSkillId] = useState<string>("full-asset");
  const [engine, setEngine] = useState<Studio3DEngine>("auto");
  const [cadHandoff, setCadHandoff] = useState<boolean>(true);
  const [autoRig, setAutoRig] = useState<boolean>(false);
  const [useMemory, setUseMemory] = useState<boolean>(true);
  const [transport, setTransport] = useState<Studio3DTransport>("auto");
  const [plannerModelId, setPlannerModelId] = useState<string>("__procedural__");
  const plannerAutoSelectedRef = useRef(false);
  const [licenseConsent, setLicenseConsent] = useState<Record<string, boolean>>({});
  const [installJobs, setInstallJobs] = useState<Record<string, Studio3DRuntimeInstallJob>>({});
  const [critique, setCritique] = useState<Studio3DCritiqueResult | null>(null);
  const [criticPassesDone, setCriticPassesDone] = useState<number>(0);

  const [plan, setPlan] = useState<Studio3DPlan | null>(null);
  const [job, setJob] = useState<Studio3DJob | null>(null);
  const [selectedStepIdx, setSelectedStepIdx] = useState<number>(0);
  const [busyPhase, setBusyPhase] = useState<string>("");
  const [error, setError] = useState<string>("");

  const [glbBuffer, setGlbBuffer] = useState<ArrayBuffer | null>(null);
  const [loadedGlbKey, setLoadedGlbKey] = useState<string>("");
  const [renderUrl, setRenderUrl] = useState<string | null>(null);
  const [loadedRenderKey, setLoadedRenderKey] = useState<string>("");
  const [shading, setShading] = useState<ViewportShading>("pbr");
  const [viewMode, setViewMode] = useState<ViewportViewMode>("3d");
  const [multiView, setMultiView] = useState<boolean>(true);
  const [replayTick, setReplayTick] = useState<number>(0);
  const [focusedObj, setFocusedObj] = useState<string | null>(null);
  const [buildProgress, setBuildProgress] = useState<ViewportBuildProgress | null>(null);
  const [elapsedSec, setElapsedSec] = useState<number>(0);
  const [showSkeleton, setShowSkeleton] = useState<boolean>(false);
  const [activeAnim, setActiveAnim] = useState<string | null>(null);
  const [animPlaying, setAnimPlaying] = useState<boolean>(false);
  const [turntable, setTurntable] = useState(false);
  const [resetCamTick, setResetCamTick] = useState(0);
  const [meshStats, setMeshStats] = useState<ViewportMeshStats | null>(null);

  const cameraPoseRef = useRef<ViewportCameraPose | null>(null);
  const renderBlobRef = useRef<string | null>(null);
  const activeJobIdRef = useRef<string | null>(null);
  const pollTimerRef = useRef<number | null>(null);
  const installPollRef = useRef<number | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const localModels = (w.chat.catalog?.models ?? []).filter(
    m => !m.needsExternal && (!m.format || m.format.toLowerCase() === "gguf"),
  );
  const selectedPlannerModel = localModels.find(m => m.id === plannerModelId);
  const visionModels = localModels.filter(m => m.vision);
  const criticModel = selectedPlannerModel?.vision ? selectedPlannerModel : visionModels[0];

  // Auto-select an installed local GGUF model once catalog loads so text prompts
  // (e.g. "tempio cinese") actually generate the user's subject instead of the generic 0-VRAM demo template.
  const preferredPlannerModelId =
    localModels.find(m => m.id === w.chat.model?.id)?.id ?? localModels[0]?.id ?? "";
  useEffect(() => {
    if (plannerAutoSelectedRef.current || !preferredPlannerModelId) return;
    plannerAutoSelectedRef.current = true;
    setPlannerModelId(preferredPlannerModelId);
  }, [preferredPlannerModelId]);
  const skills = status?.skills?.length ? status.skills : DEFAULT_SKILLS;
  const isRunning = Boolean(busyPhase) || job?.status === "running" || job?.status === "queued";
  const boneCount = meshStats?.boneCount || job?.bone_count || 0;
  const animClips = (meshStats?.animationNames?.length ? meshStats.animationNames : job?.animation_names) ?? [];

  // Live elapsed-second heartbeat ONLY while a build/plan is active (zero timer in standby!)
  useEffect(() => {
    if (!isRunning) {
      setElapsedSec(0);
      return;
    }
    const startedAt = Date.now();
    const timer = window.setInterval(() => {
      setElapsedSec(Math.max(1, Math.floor((Date.now() - startedAt) / 1000)));
    }, 500);
    return () => window.clearInterval(timer);
  }, [isRunning]);

  const styleOptions: { id: Studio3DStyle; label: string }[] = [
    { id: "cycles", label: t("Photorealistic") },
    { id: "animation", label: t("3D Animation") },
    { id: "anime", label: t("Anime") },
    { id: "low-poly", label: t("Low-Poly") },
    { id: "cad", label: t("Technical CAD") },
  ];

  const modeOptions: { id: Studio3DMode; label: string }[] = [
    { id: "auto", label: t("Auto") },
    { id: "sculpt", label: t("Organic Sculpting") },
    { id: "box", label: t("Box Modeling") },
  ];

  // Fetch initial Blender / MCP bridge status
  const refreshStatus = async () => {
    if (!nativeChat) return;
    try {
      const next = await studio3dStatus();
      setStatus(next);
    } catch (err) {
      setError(formatStudio3DError(err));
    }
  };

  useEffect(() => {
    void refreshStatus();
    return () => {
      if (pollTimerRef.current !== null) window.clearInterval(pollTimerRef.current);
      if (installPollRef.current !== null) window.clearInterval(installPollRef.current);
      if (renderBlobRef.current) URL.revokeObjectURL(renderBlobRef.current);
    };
  }, []);

  // Push live state into Right Panel (`Regia 3D`)
  const setStudio3dActivity = w.activity.setStudio3d;
  useEffect(() => {
    setStudio3dActivity({
      running: isRunning,
      phase: busyPhase || job?.active_label || (status?.available ? t("Ready") : t("Blender required")),
      transport: job?.transport ?? status?.default_transport ?? "headless",
      engine: job?.engine ?? (engine === "auto" ? "blender" : engine),
      solidcraftAvailable: Boolean(status?.solidcraft?.available),
      solidcraftVersion: status?.solidcraft?.version ?? null,
      mapanythingAvailable: Boolean(status?.capabilities?.mapanything),
      hunyuanAvailable: Boolean(status?.capabilities?.hunyuan3d),
      unirigAvailable: Boolean(status?.capabilities?.unirig),
      memoryConnected: Boolean(status?.memory_connected),
      hasStep: Boolean(job?.step_rel_path),
      hasStl: Boolean(job?.stl_rel_path),
      hasFbx: Boolean(job?.fbx_rel_path),
      hasPoses: Boolean(job?.poses_rel_path),
      boneCount,
      animationCount: animClips.length,
      rigEngine: job?.rig_engine ?? null,
      criticPasses: criticPassesDone || job?.critic_passes || 0,
      criticScore: critique?.score_10 ?? null,
      cadVolumeCm3: job?.cad_metrics?.volume_cm3 ?? null,
      mode: job?.mode ?? (mode === "auto" ? "box" : mode),
      style: job?.style ?? style,
      skill: skills.find(s => s.id === skillId)?.name ?? skillId,
      stepIndex: job?.current_step ?? 0,
      totalSteps: job?.total_steps ?? 4,
      steps: (job?.steps ?? []).map(s => ({
        id: s.id,
        title: s.title,
        status: s.status,
        triangles: s.triangles,
        durationMs: s.duration_ms,
      })),
      triangles: meshStats?.triangles ?? job?.triangles ?? 0,
      vramUsedMb: status?.capabilities?.vram_total_mb
        ? Math.max(0, status.capabilities.vram_total_mb - status.capabilities.vram_free_mb)
        : null,
      vramTotalMb: status?.capabilities?.vram_total_mb ?? null,
      gpuLease: isRunning ? (job?.gpu_lease || busyPhase || "Studio 3D") : t("VRAM idle"),
      blenderVersion: status?.blender_version ?? null,
      mcpConnected: Boolean(status?.mcp_live?.connected),
      renderDevice: job?.render_device ?? null,
      lastDurationMs: job?.duration_ms ?? null,
    });
  }, [
    setStudio3dActivity,
    isRunning,
    busyPhase,
    job,
    status,
    mode,
    style,
    engine,
    skillId,
    skills,
    meshStats,
    boneCount,
    animClips.length,
    criticPassesDone,
    critique,
  ]);

  // Fetch binary GLB (zero-Base64!) whenever selected step or latest step updates
  const displayedStep = job?.steps[selectedStepIdx] ?? null;
  const activeGlbRel = displayedStep?.glb_path ?? job?.latest_glb ?? null;
  const activeProjectId = job?.project_id ?? null;

  useEffect(() => {
    if (!nativeChat || !activeProjectId || !activeGlbRel) return;
    const key = `${activeProjectId}:${activeGlbRel}`;
    if (key === loadedGlbKey) return;
    let cancelled = false;
    void studio3dFetchBinary(activeProjectId, activeGlbRel)
      .then(buf => {
        if (cancelled) return;
        setGlbBuffer(buf);
        setLoadedGlbKey(key);
      })
      .catch(err => {
        if (!cancelled) setError(formatStudio3DError(err));
      });
    return () => {
      cancelled = true;
    };
  }, [activeProjectId, activeGlbRel, loadedGlbKey]);

  // Fetch binary PNG render when available
  const activeRenderRel = job?.latest_render ?? null;
  useEffect(() => {
    if (!nativeChat || !activeProjectId || !activeRenderRel) return;
    const key = `${activeProjectId}:${activeRenderRel}`;
    if (key === loadedRenderKey) return;
    let cancelled = false;
    void studio3dFetchBinary(activeProjectId, activeRenderRel)
      .then(buf => {
        if (cancelled) return;
        const blobUrl = URL.createObjectURL(new Blob([buf], { type: "image/png" }));
        if (renderBlobRef.current) URL.revokeObjectURL(renderBlobRef.current);
        renderBlobRef.current = blobUrl;
        setRenderUrl(blobUrl);
        setLoadedRenderKey(key);
      })
      .catch(err => {
        if (!cancelled) setError(formatStudio3DError(err));
      });
    return () => {
      cancelled = true;
    };
  }, [activeProjectId, activeRenderRel, loadedRenderKey]);

  function stopPolling() {
    if (pollTimerRef.current !== null) {
      window.clearInterval(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }

  function startPolling(jobId: string) {
    stopPolling();
    activeJobIdRef.current = jobId;
    pollTimerRef.current = window.setInterval(() => {
      void studio3dJob(jobId)
        .then(snapshot => {
          setJob(snapshot);
          // Automatically follow the latest completed step as the system builds it!
          let latestDone = -1;
          for (let i = 0; i < snapshot.steps.length; i++) {
            if (snapshot.steps[i]!.status === "done" && snapshot.steps[i]!.glb_path) {
              latestDone = i;
            }
          }
          if (latestDone >= 0) setSelectedStepIdx(latestDone);

          if (snapshot.status === "completed" || snapshot.status === "failed" || snapshot.status === "cancelled") {
            stopPolling();
            activeJobIdRef.current = null;
            setBusyPhase("");
            if (snapshot.error) setError(snapshot.error);
            void refreshStatus();
          }
        })
        .catch(err => {
          stopPolling();
          activeJobIdRef.current = null;
          setBusyPhase("");
          setError(formatStudio3DError(err));
        });
    }, 260);
  }

  async function handlePickReferences(fileList?: FileList | null) {
    if (!fileList || fileList.length === 0) return;
    try {
      const files = Array.from(fileList).slice(0, 8);
      const prepared = await prepareAttachments(files);
      if (prepared.images.length) {
        setReferences(prev => [...prev, ...prepared.images].slice(0, 8));
      }
    } catch (err) {
      setError(formatStudio3DError(err));
    }
  }

  function handleSelectSkill(id: string) {
    setSkillId(id);
    const chosen = skills.find(s => s.id === id);
    if (chosen) {
      if (chosen.recommended_style) setStyle(chosen.recommended_style);
      if (chosen.recommended_mode && mode === "auto") setMode(chosen.recommended_mode);
      if (chosen.id === "character-rig") setAutoRig(true);
      if (chosen.recommended_engine === "solidcraft" && status?.solidcraft?.available) {
        setEngine("solidcraft");
      } else if (chosen.recommended_engine === "mapanything" && status?.capabilities?.mapanything) {
        setEngine("mapanything");
      } else if (chosen.recommended_engine === "hunyuan3d" && status?.capabilities?.hunyuan3d) {
        setEngine("hunyuan3d");
      }
    }
  }

  async function handleInstallPack(pack: Studio3DRuntimePack) {
    if (!nativeChat) return;
    setError("");
    try {
      const accepted = Boolean(licenseConsent[pack.id] || !pack.requires_license_consent);
      const started = await studio3dRuntimeInstall(pack.id, accepted);
      setInstallJobs(prev => ({ ...prev, [pack.id]: started }));
      if (installPollRef.current !== null) window.clearInterval(installPollRef.current);
      installPollRef.current = window.setInterval(() => {
        void studio3dRuntimeJob(started.job_id)
          .then(snap => {
            setInstallJobs(prev => ({ ...prev, [pack.id]: snap }));
            if (snap.status !== "running") {
              if (installPollRef.current !== null) {
                window.clearInterval(installPollRef.current);
                installPollRef.current = null;
              }
              if (snap.error) setError(snap.error);
              void refreshStatus();
            }
          })
          .catch(() => {
            if (installPollRef.current !== null) {
              window.clearInterval(installPollRef.current);
              installPollRef.current = null;
            }
          });
      }, 600);
    } catch (err) {
      setError(formatStudio3DError(err));
    }
  }

  async function handleCancelInstall(packId: string) {
    const active = installJobs[packId];
    if (!active) return;
    try {
      await studio3dRuntimeCancel(active.job_id);
      void refreshStatus();
    } catch (err) {
      setError(formatStudio3DError(err));
    }
  }

  async function handleUninstallPack(packId: string) {
    try {
      await studio3dRuntimeUninstall(packId);
      void refreshStatus();
    } catch (err) {
      setError(formatStudio3DError(err));
    }
  }

  async function handleBuild() {
    if (!nativeChat || isRunning) return;
    const text = prompt.trim();
    if (!text) return;
    setError("");
    setCritique(null);
    setCriticPassesDone(0);
    setAnimPlaying(false);
    setActiveAnim(null);
    setViewMode("3d");
    setRenderUrl(null);
    setLoadedRenderKey("");
    setFocusedObj(null);
    setBuildProgress(null);
    w.write(text);
    const useLlm = plannerModelId !== "__procedural__";
    try {
      setBusyPhase(useLlm ? t("Planning 3D pipeline with local model") : t("Preparing procedural 3D pipeline"));
      const generatedPlan = await studio3dPlan({
        prompt: text,
        style,
        mode,
        skill_id: skillId,
        engine,
        include_blender_lookdev: cadHandoff,
        auto_rig: autoRig || skillId === "character-rig",
        use_memory: useMemory,
        reference: references[0],
        references: references.length > 0 ? references.slice(0, 5) : undefined,
        model_id: useLlm ? plannerModelId : undefined,
        models_dir: useLlm ? w.chat.catalog?.directory : undefined,
      });
      setPlan(generatedPlan);

      const needsGpu = generatedPlan.uses_gpu !== false;
      if (needsGpu) {
        // Guarantee zero LLM VRAM residue before Blender/Neural GPU execution starts
        setBusyPhase(t("Releasing VRAM and launching pipeline"));
        await w.chat.unloadModel();
      } else {
        setBusyPhase(t("Running SolidCraft B-Rep (0 VRAM)"));
      }

      const startedJob = await studio3dRun({
        prompt: text,
        style,
        mode,
        skill_id: skillId,
        engine: generatedPlan.resolved_engine ?? engine,
        transport,
        uses_gpu: needsGpu,
        references,
        steps: generatedPlan.steps,
        render_final: needsGpu,
        render_samples: 28,
      });
      setJob(startedJob);
      setSelectedStepIdx(0);
      setLoadedGlbKey("");
      setGlbBuffer(null);
      setBusyPhase(startedJob.active_label);
      startPolling(startedJob.job_id);
    } catch (err) {
      setBusyPhase("");
      setError(formatStudio3DError(err));
      try {
        await w.chat.unloadModel();
      } catch {
        /* ignore cleanup error */
      }
    }
  }

  async function handleCancel() {
    const id = activeJobIdRef.current ?? job?.job_id;
    if (!id) return;
    setBusyPhase(t("Cancelling 3D operation"));
    try {
      await studio3dCancel(id);
    } catch (err) {
      setError(formatStudio3DError(err));
    } finally {
      try {
        await w.chat.unloadModel();
      } catch {
        /* ignore */
      }
    }
  }

  async function handleRenderFromCamera() {
    if (!job || isRunning) return;
    setError("");
    setBusyPhase(t("Rendering Cycles from current camera"));
    try {
      await w.chat.unloadModel();
      const out = await studio3dRender(job.project_id, {
        style,
        samples: 36,
        camera_pose: cameraPoseRef.current,
      });
      setJob(prev => (prev ? { ...prev, latest_render: out.render_path, render_device: out.render_device } : prev));
      setViewMode("render");
    } catch (err) {
      setError(formatStudio3DError(err));
    } finally {
      setBusyPhase("");
    }
  }

  async function handleSyncLive() {
    if (!nativeChat || isRunning) return;
    setError("");
    setBusyPhase(t("Syncing live Blender scene"));
    try {
      const pid = job?.project_id ?? "live_session";
      const out = await studio3dSyncLive(pid);
      const buf = await studio3dFetchBinary(out.project_id, out.glb_path);
      setGlbBuffer(buf);
      setLoadedGlbKey(`${out.project_id}:${out.glb_path}`);
      setViewMode("3d");
    } catch (err) {
      setError(formatStudio3DError(err));
    } finally {
      setBusyPhase("");
    }
  }

  async function handleVisionCriticPass() {
    if (!job || !criticModel || isRunning || criticPassesDone >= 2) return;
    const nextPass = criticPassesDone + 1;
    setError("");
    try {
      setBusyPhase(`${t("Vision Critic review")} (${nextPass}/2)`);
      const res = await studio3dCritique(job.project_id, {
        prompt: job.prompt,
        pass_number: nextPass,
        reference: references[0],
        model_id: criticModel.id,
        models_dir: w.chat.catalog?.directory,
      });
      setCritique(res);
      setCriticPassesDone(nextPass);
      if (res.needs_refinement && res.patch_code) {
        setBusyPhase(`${t("Applying Vision Critic fix")} (${nextPass}/2)`);
        await w.chat.unloadModel();
        const applied = await studio3dApplyPatch(job.project_id, {
          patch_code: res.patch_code,
          pass_number: nextPass,
          style,
          samples: 32,
        });
        setJob(prev =>
          prev
            ? {
                ...prev,
                latest_glb: applied.glb_path,
                latest_render: applied.render_path,
                triangles: applied.triangles || prev.triangles,
                critic_passes: nextPass,
              }
            : prev,
        );
        setLoadedGlbKey("");
        setLoadedRenderKey("");
        setViewMode("split");
      }
    } catch (err) {
      setError(formatStudio3DError(err));
    } finally {
      setBusyPhase("");
      try {
        await w.chat.unloadModel();
      } catch {
        /* ignore */
      }
    }
  }

  async function handleExportArtifact(relPath: string | null | undefined, ext: "glb" | "step" | "stl" | "fbx", label: string) {
    if (!job || !relPath) return;
    try {
      const dest = await save({
        defaultPath: `studio3d_${job.project_id}.${ext}`,
        filters: [{ name: label, extensions: [ext] }],
      });
      if (dest) await studio3dExport(job.project_id, relPath, dest);
    } catch (err) {
      setError(formatStudio3DError(err));
    }
  }

  async function handleOpen(kind: "blend" | "step" | "stl" | "fbx" | "mp4" | "web_scroll_mp4" | "storyboard" | "camera_json" | "folder") {
    if (!job) return;
    try {
      await studio3dOpen(job.project_id, kind);
    } catch (err) {
      setError(formatStudio3DError(err));
    }
  }

  const mcpConnected = Boolean(status?.mcp_live?.connected);
  const solidcraftReady = Boolean(status?.solidcraft?.available);
  const mapanythingReady = Boolean(status?.capabilities?.mapanything);
  const hunyuanReady = Boolean(status?.capabilities?.hunyuan3d);
  const bridgeReady = Boolean(status?.available);
  const bridgeLabel = !nativeChat
    ? t("Desktop runtime required")
    : mcpConnected
      ? `Blender MCP Live · :${status?.mcp_live?.port ?? 9876}`
      : status?.blender_path
        ? `Blender ${status.blender_version ?? ""} · Headless Zero-Setup`.trim()
        : t("Blender not detected");
  const cadBadgeLabel = solidcraftReady
    ? `SolidCraft B-Rep · 0 VRAM`
    : t("SolidCraft B-Rep · Optional");

  const activeSkillName = skills.find(s => s.id === skillId)?.name ?? skillId;
  const liveEvents = job?.live_events ?? [];
  const outlinerNames = buildProgress?.meshNames?.length ? buildProgress.meshNames : (meshStats?.meshNames ?? []);
  const livePhaseDisplay = busyPhase || job?.active_label || "";

  return (
    <section className="studio3d-root" aria-label={t("Studio 3D")}>
      <header className="studio3d-head">
        <div className="studio3d-title">
          <Box size={18} className="green" />
          <strong>{t("Studio 3D")}</strong>
          <span>{t("Automated 3D Pipeline · Blender + SolidCraft B-Rep")}</span>
        </div>
        <div className="studio3d-pills">
          <span
            className="studio3d-bridge-pill"
            data-live={solidcraftReady}
            data-ready={solidcraftReady}
            title={status?.solidcraft?.binary_path ?? status?.solidcraft?.install_dir ?? "solidcraft-cli"}
          >
            <span className="studio3d-dot" aria-hidden="true" />
            {cadBadgeLabel}
          </span>
          <button
            type="button"
            className="studio3d-bridge-pill"
            data-live={mcpConnected}
            data-ready={bridgeReady}
            title={t("Refresh Blender bridge status")}
            onClick={() => void refreshStatus()}
          >
            <span className="studio3d-dot" aria-hidden="true" />
            {bridgeLabel}
            <RefreshCw size={12} />
          </button>
        </div>
      </header>

      {/* Compact Prompt + Immediate Build Bar */}
      <div className="studio3d-prompt-box">
        <div className="studio3d-guide-strip">
          <span>{t("How it works: 1) Describe your 3D subject, 2) Keep a local AI model in Director Brain to generate your custom subject (or Procedural Demo for an instant 0-VRAM test), 3) Click Build 3D scene and drag in the viewport to orbit.")}</span>
        </div>
        <div className="studio3d-prompt-row">
          <textarea
            aria-label={t("Describe the 3D object or scene")}
            placeholder={t("Describe what you want to build in 3D (e.g. 'Minimalist espresso machine in brushed aluminum' or 'Organic marble sculpture')…")}
            value={prompt}
            disabled={isRunning}
            onChange={e => setPrompt(e.target.value)}
            onKeyDown={e => {
              if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && prompt.trim() && !isRunning) {
                void handleBuild();
              }
            }}
          />
          <div
            className="studio3d-ref-card"
            role="button"
            tabIndex={0}
            aria-label={t("Reference photo")}
            onClick={() => fileInputRef.current?.click()}
            onKeyDown={e => {
              if (e.key === "Enter" || e.key === " ") fileInputRef.current?.click();
            }}
          >
            <input
              ref={fileInputRef}
              type="file"
              accept="image/*"
              multiple
              hidden
              disabled={isRunning}
              onChange={e => void handlePickReferences(e.target.files)}
            />
            {references.length > 0 ? (
              <>
                <img src={references[0]} alt={t("Reference photo")} />
                <span>{references.length > 1 ? `${references.length} foto` : "1 foto"}</span>
                <button
                  type="button"
                  className="studio3d-ref-clear"
                  aria-label={t("Remove photo")}
                  onClick={e => {
                    e.stopPropagation();
                    setReferences([]);
                  }}
                >
                  <X size={12} />
                </button>
              </>
            ) : (
              <>
                <ImagePlus size={16} />
                <span>{t("Reference photos (1..N)")}</span>
              </>
            )}
          </div>
        </div>
        {references.length > 1 && (
          <div className="studio3d-refs-strip">
            {references.map((img, idx) => (
              <div key={idx} className="studio3d-ref-thumb">
                <img src={img} alt={`${t("Reference photo")} ${idx + 1}`} />
                <button
                  type="button"
                  className="studio3d-ref-clear"
                  aria-label={t("Remove photo")}
                  onClick={() => setReferences(prev => prev.filter((_, i) => i !== idx))}
                >
                  <X size={10} />
                </button>
              </div>
            ))}
          </div>
        )}

        <div className="studio3d-launch-row">
          <button
            type="button"
            className="studio3d-btn primary"
            disabled={!nativeChat || !bridgeReady || isRunning || !prompt.trim()}
            onClick={() => void handleBuild()}
          >
            <Play size={15} /> {t("Build 3D scene")}
          </button>
          {isRunning && (
            <button type="button" className="studio3d-btn danger" onClick={() => void handleCancel()}>
              <Square size={14} /> {t("Cancel")}
            </button>
          )}
          <div className="studio3d-launch-meta">
            {isRunning ? (
              <span className="studio3d-live-status">
                <span className="studio3d-pulse-dot" aria-hidden="true" />
                {livePhaseDisplay}
                {elapsedSec > 0 ? ` · ${elapsedSec}s` : ""}
              </span>
            ) : (
              <span>
                {selectedPlannerModel ? selectedPlannerModel.name : t("Instant procedural blueprint · 0 VRAM")} · {activeSkillName}
              </span>
            )}
          </div>
        </div>
      </div>

      {error && (
        <div className="studio3d-alert" role="alert">
          {error}
        </div>
      )}

      {/* HERO Central Real-Time 3-View Hybrid Stage */}
      <div className="studio3d-stage-card">
        <div className="studio3d-stage-toolbar">
          <div className="studio3d-pills" role="group" aria-label={t("Viewport shading")}>
            <button
              type="button"
              className="studio3d-pill"
              aria-pressed={viewMode === "3d" && shading === "pbr"}
              onClick={() => {
                setViewMode("3d");
                setShading("pbr");
              }}
            >
              {t("PBR Live")}
            </button>
            <button
              type="button"
              className="studio3d-pill"
              aria-pressed={viewMode === "3d" && shading === "clay"}
              onClick={() => {
                setViewMode("3d");
                setShading("clay");
              }}
            >
              {t("Clay")}
            </button>
            <button
              type="button"
              className="studio3d-pill"
              aria-pressed={viewMode === "3d" && shading === "wireframe"}
              onClick={() => {
                setViewMode("3d");
                setShading("wireframe");
              }}
            >
              {t("Wireframe")}
            </button>
            <button
              type="button"
              className="studio3d-pill"
              disabled={!renderUrl}
              aria-pressed={viewMode === "render"}
              onClick={() => setViewMode("render")}
            >
              <Camera size={13} /> {t("Final render")}
            </button>
            <button
              type="button"
              className="studio3d-pill"
              disabled={!renderUrl || !glbBuffer}
              aria-pressed={viewMode === "split"}
              onClick={() => setViewMode("split")}
            >
              <Layers size={13} /> {t("Split compare")}
            </button>
          </div>

          <div className="studio3d-pills">
            <button
              type="button"
              className="studio3d-pill"
              aria-pressed={multiView}
              disabled={viewMode !== "3d"}
              onClick={() => setMultiView(v => !v)}
              title={multiView ? t("3 Views Live") : t("Single view")}
            >
              <LayoutGrid size={13} /> {multiView ? t("3 Views Live") : t("Single view")}
            </button>
            <button
              type="button"
              className="studio3d-pill"
              disabled={!glbBuffer || viewMode !== "3d"}
              onClick={() => {
                setViewMode("3d");
                setReplayTick(n => n + 1);
              }}
            >
              <Play size={13} /> {t("Replay build")}
            </button>
            {boneCount > 0 && (
              <button
                type="button"
                className="studio3d-pill"
                aria-pressed={showSkeleton}
                disabled={viewMode === "render"}
                onClick={() => setShowSkeleton(v => !v)}
                title={t("Toggle skeleton bone overlay")}
              >
                <Bone size={13} /> {t("Skeleton")} ({boneCount})
              </button>
            )}
            {animClips.length > 0 && (
              <>
                <select
                  className="studio3d-select studio3d-select-inline"
                  aria-label={t("Animation clip")}
                  value={activeAnim ?? animClips[0] ?? ""}
                  onChange={e => setActiveAnim(e.target.value)}
                >
                  {animClips.map(name => (
                    <option key={name} value={name}>
                      {name}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  className="studio3d-pill"
                  aria-pressed={animPlaying}
                  disabled={viewMode === "render"}
                  onClick={() => setAnimPlaying(v => !v)}
                >
                  {animPlaying ? <Pause size={13} /> : <Play size={13} />} {animPlaying ? t("Pause pose") : t("Play pose")}
                </button>
              </>
            )}
            <button
              type="button"
              className="studio3d-pill"
              disabled={!glbBuffer}
              onClick={() => {
                setFocusedObj(null);
                setResetCamTick(n => n + 1);
              }}
              title={t("Center camera")}
            >
              <RotateCcw size={13} /> {t("Center camera")}
            </button>
            <button
              type="button"
              className="studio3d-pill"
              disabled={!glbBuffer || viewMode === "render"}
              aria-pressed={turntable}
              onClick={() => setTurntable(v => !v)}
            >
              <RotateCw size={13} /> {t("Turntable")}
            </button>
          </div>
        </div>

        <div className="studio3d-viewport-wrap">
          <Suspense fallback={<div className="prism-studio-viewport-fallback">{t("Loading 3D preview")}</div>}>
            <Viewport
              buffer={glbBuffer}
              sceneKey={activeProjectId ?? "empty"}
              shading={shading}
              viewMode={viewMode}
              renderUrl={renderUrl}
              multiView={multiView}
              animateBuild
              replayTick={replayTick}
              focusObjectName={focusedObj}
              showSkeleton={showSkeleton}
              activeAnimation={activeAnim}
              animationPlaying={animPlaying}
              turntable={turntable}
              resetCameraTick={resetCamTick}
              cameraRef={cameraPoseRef}
              onStats={setMeshStats}
              onBuildProgress={setBuildProgress}
            />
          </Suspense>

          {!glbBuffer && !renderUrl && (
            <div className="studio3d-empty-overlay" data-multi={multiView && viewMode === "3d"}>
              <div className="studio3d-empty-box" data-busy={isRunning}>
                <strong>{isRunning ? t("Building 3D scene in progress…") : t("Real-time 3D viewport ready")}</strong>
                <span>
                  {isRunning
                    ? `${livePhaseDisplay || t("Building…")}${elapsedSec > 0 ? ` (${elapsedSec}s)` : ""}`
                    : t("Describe your subject above and launch Studio 3D to watch every modeling, material and lighting step live.")}
                </span>
              </div>
            </div>
          )}

          {(meshStats || displayedStep) && (
            <div className="studio3d-hud">
              {displayedStep && (
                <span>
                  Step {displayedStep.index}/{job?.total_steps ?? 4} · {displayedStep.title}
                </span>
              )}
              {meshStats && <span>{meshStats.triangles.toLocaleString()} {t("Triangles")}</span>}
              {meshStats && (
                <span>
                  {meshStats.sizeM[0]}×{meshStats.sizeM[1]}×{meshStats.sizeM[2]} m
                </span>
              )}
              {job?.render_device && <span>{job.render_device}</span>}
            </div>
          )}
        </div>

        {/* Live Scene Outliner & Real-Time Blender Stream */}
        {(outlinerNames.length > 0 || liveEvents.length > 0) && (
          <div className="studio3d-outliner">
            <div className="studio3d-outliner-head">
              <strong>
                {isRunning ? t("Live build stream") : t("Scene Outliner")} ·{" "}
                {outlinerNames.length > 0 ? `${outlinerNames.length} mesh` : `${liveEvents.length} eventi`}
              </strong>
              <span>{t("Click an object to focus Live detail")}</span>
            </div>
            <div className="studio3d-outliner-chips">
              {outlinerNames.length > 0
                ? outlinerNames.slice(0, 48).map((name, idx) => {
                    const isBuilt = !buildProgress?.building || idx < buildProgress.builtCount;
                    const isActive = buildProgress?.activeName === name || focusedObj === name;
                    return (
                      <button
                        key={`${name}_${idx}`}
                        type="button"
                        className="studio3d-outliner-chip"
                        data-built={isBuilt}
                        data-active={isActive}
                        onClick={() => setFocusedObj(prev => (prev === name ? null : name))}
                      >
                        {name}
                      </button>
                    );
                  })
                : liveEvents.slice(-18).map((ev, idx) => (
                    <span key={`${ev.name}_${idx}`} className="studio3d-outliner-chip" data-built="true">
                      {ev.kind === "material" ? `mat:${ev.name}` : ev.name}
                    </span>
                  ))}
            </div>
          </div>
        )}

        {/* Step-by-Step Timeline Scrubber */}
        <div className="studio3d-timeline" role="group" aria-label={t("Pipeline timeline")}>
          {(job?.steps.length
            ? job.steps
            : [
                { index: 1, id: "blockout", title: t("Blockout"), status: "pending" as const, glb_path: null, triangles: 0, duration_ms: null },
                { index: 2, id: "detail", title: t("Sculpt / Detail"), status: "pending" as const, glb_path: null, triangles: 0, duration_ms: null },
                { index: 3, id: "materials", title: t("PBR Materials"), status: "pending" as const, glb_path: null, triangles: 0, duration_ms: null },
                { index: 4, id: "lighting", title: t("Lighting & Render"), status: "pending" as const, glb_path: null, triangles: 0, duration_ms: null },
              ]
          ).map((st, idx) => (
            <button
              key={st.id + st.index}
              type="button"
              className="studio3d-step-btn"
              data-status={st.status}
              aria-pressed={Boolean(job) && selectedStepIdx === idx && Boolean(st.glb_path)}
              disabled={!st.glb_path}
              onClick={() => {
                setSelectedStepIdx(idx);
                setViewMode("3d");
              }}
            >
              <strong>
                {st.index}. {st.title}
              </strong>
              <small>
                {st.status === "done" && st.duration_ms != null
                  ? `${(st.duration_ms / 1000).toFixed(1)}s · ${st.triangles.toLocaleString()} tri`
                  : st.status === "running"
                    ? t("Building…")
                    : st.status === "failed"
                      ? t("Error")
                      : t("Pending")}
              </small>
            </button>
          ))}
        </div>
      </div>

      {/* Output & Export Action Bar */}
      <div className="studio3d-actions">
        <button
          type="button"
          className="studio3d-btn"
          disabled={!job?.blend_rel_path || isRunning}
          onClick={() => void handleRenderFromCamera()}
        >
          <Sparkles size={14} /> {t("Render from this view")}
        </button>

        {criticModel && job?.latest_render && job.blend_rel_path && (
          <button
            type="button"
            className="studio3d-btn"
            disabled={isRunning || criticPassesDone >= 2}
            onClick={() => void handleVisionCriticPass()}
          >
            <Sparkles size={14} /> {t("Vision Critic refine")} ({criticPassesDone}/2)
          </button>
        )}

        {mcpConnected && (
          <button type="button" className="studio3d-btn" disabled={isRunning} onClick={() => void handleSyncLive()}>
            <RefreshCw size={14} /> {t("Pull from Blender Live")}
          </button>
        )}

        <button
          type="button"
          className="studio3d-btn"
          disabled={!job || !activeGlbRel || isRunning}
          onClick={() => void handleExportArtifact(activeGlbRel, "glb", "glTF 2.0 Binary")}
        >
          <Download size={14} /> {t("Export .glb")}
        </button>

        {job?.step_rel_path && (
          <button
            type="button"
            className="studio3d-btn"
            disabled={isRunning}
            onClick={() => void handleExportArtifact(job.step_rel_path, "step", "STEP AP214 CAD")}
          >
            <Download size={14} /> {t("Export .step")}
          </button>
        )}

        {job?.stl_rel_path && (
          <button
            type="button"
            className="studio3d-btn"
            disabled={isRunning}
            onClick={() => void handleExportArtifact(job.stl_rel_path, "stl", "STL 3D Print")}
          >
            <Download size={14} /> {t("Export .stl")}
          </button>
        )}

        {job?.fbx_rel_path && (
          <button
            type="button"
            className="studio3d-btn"
            disabled={isRunning}
            onClick={() => void handleExportArtifact(job.fbx_rel_path, "fbx", "Autodesk FBX Rigged")}
          >
            <Download size={14} /> {t("Export .fbx")}
          </button>
        )}

        {job?.previs_artifacts?.video_mp4 && (
          <button
            type="button"
            className="studio3d-btn primary"
            disabled={isRunning}
            onClick={() => void handleOpen("mp4")}
          >
            <Play size={14} /> {t("Open previs .mp4")} ({job.previs_artifacts.duration_s}s)
          </button>
        )}

        {job?.previs_artifacts?.storyboard_png && (
          <button
            type="button"
            className="studio3d-btn"
            disabled={isRunning}
            onClick={() => void handleOpen("storyboard")}
          >
            <LayoutGrid size={14} /> {t("Open storyboard")}
          </button>
        )}

        {job?.previs_artifacts?.camera_json && (
          <button
            type="button"
            className="studio3d-btn"
            disabled={isRunning}
            onClick={() => void handleOpen("camera_json")}
          >
            <Camera size={14} /> {t("Camera .json")}
          </button>
        )}

        <button
          type="button"
          className="studio3d-btn"
          disabled={!job?.blend_rel_path || isRunning}
          onClick={() => void handleOpen("blend")}
        >
          <Box size={14} /> {t("Open .blend")}
        </button>

        <button
          type="button"
          className="studio3d-btn"
          disabled={!job || isRunning}
          onClick={() => void handleOpen("folder")}
        >
          <FolderOpen size={14} /> {t("Open output folder")}
        </button>
      </div>

      {(busyPhase || job) && (
        <div className="studio3d-status-bar" role="status">
          <span>{busyPhase || job?.active_label}</span>
          <span>
            {job
              ? `${job.mode === "sculpt" ? "Sculpt" : "Box"} · ${job.transport === "live" ? "MCP Live" : "Headless"} · ${(job.duration_ms / 1000).toFixed(1)}s`
              : ""}
          </span>
        </div>
      )}

      {critique && (
        <div className="studio3d-status-bar" role="status">
          <span>
            Vision Critic ({critique.pass_number}/{critique.max_passes}) · <strong>{critique.score_10}/10</strong> — {critique.summary}
          </span>
          {critique.defects.length > 0 && <span>{critique.defects.join(" · ")}</span>}
        </div>
      )}

      {/* Clean Non-Overlapping Controls & Skills Section */}
      <div className="studio3d-settings-box">
        <div className="studio3d-controls-grid">
          <div className="studio3d-field">
            <span className="studio3d-field-label">{t("Modeling style")}</span>
            <div className="studio3d-pills" role="group" aria-label={t("Modeling style")}>
              {styleOptions.map(opt => (
                <button
                  key={opt.id}
                  type="button"
                  className="studio3d-pill"
                  aria-pressed={style === opt.id}
                  disabled={isRunning}
                  onClick={() => setStyle(opt.id)}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>

          <div className="studio3d-field">
            <span className="studio3d-field-label">{t("Modeling mode")}</span>
            <div className="studio3d-pills" role="group" aria-label={t("Modeling mode")}>
              {modeOptions.map(opt => (
                <button
                  key={opt.id}
                  type="button"
                  className="studio3d-pill"
                  aria-pressed={mode === opt.id}
                  disabled={isRunning}
                  onClick={() => setMode(opt.id)}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>

          <div className="studio3d-field">
            <label className="studio3d-field-label" htmlFor="studio3d-planner">
              {t("Director brain")}
            </label>
            <select
              id="studio3d-planner"
              className="studio3d-select"
              value={plannerModelId}
              disabled={isRunning}
              onChange={e => {
                plannerAutoSelectedRef.current = true;
                setPlannerModelId(e.target.value);
              }}
            >
              <option value="__procedural__">{t("Instant procedural blueprint · 0 VRAM")}</option>
              {localModels.map(m => (
                <option key={m.id} value={m.id}>
                  {m.name} {m.vision ? "· Vision" : ""}
                </option>
              ))}
            </select>
          </div>

          <div className="studio3d-field">
            <label className="studio3d-field-label" htmlFor="studio3d-engine">
              {t("Geometry engine")}
            </label>
            <select
              id="studio3d-engine"
              className="studio3d-select"
              value={engine}
              disabled={isRunning}
              onChange={e => setEngine(e.target.value as Studio3DEngine)}
            >
              <option value="auto">{t("Auto (SolidCraft B-Rep for CAD, else Blender)")}</option>
              <option value="blender">{t("Blender 5.3 (Sculpt & Box Modeling)")}</option>
              <option value="solidcraft" disabled={!solidcraftReady}>
                {solidcraftReady ? t("SolidCraft B-Rep (0 VRAM · STEP/STL)") : t("SolidCraft B-Rep (not installed)")}
              </option>
              <option value="mapanything" disabled={!mapanythingReady}>
                {mapanythingReady ? t("MapAnything · Metric Photo 3D (Apache-2.0)") : t("MapAnything (not installed)")}
              </option>
              <option value="hunyuan3d" disabled={!hunyuanReady}>
                {hunyuanReady ? t("Hunyuan3D-2.1 · 2-Stage Neural PBR (CUDA)") : t("Hunyuan3D-2.1 (optional pack)")}
              </option>
            </select>
          </div>

          <div className="studio3d-field">
            <label className="studio3d-field-label" htmlFor="studio3d-transport">
              {t("Blender bridge")}
            </label>
            <select
              id="studio3d-transport"
              className="studio3d-select"
              value={transport}
              disabled={isRunning}
              onChange={e => setTransport(e.target.value as Studio3DTransport)}
            >
              <option value="auto">{t("Auto (Live MCP if open, else Headless)")}</option>
              <option value="headless">{t("Headless Zero-Setup (background)")}</option>
              <option value="live">{t("Live mcp-for-blender (:9876)")}</option>
            </select>
          </div>

          <div className="studio3d-field">
            <span className="studio3d-field-label">{t("Rigging & Memory")}</span>
            <div className="studio3d-pills">
              <button
                type="button"
                className="studio3d-pill"
                aria-pressed={autoRig || skillId === "character-rig"}
                disabled={isRunning}
                onClick={() => setAutoRig(v => !v)}
              >
                <Bone size={13} /> {t("Auto-Rig + FBX")}
              </button>
              <button
                type="button"
                className="studio3d-pill"
                aria-pressed={useMemory}
                disabled={isRunning}
                onClick={() => setUseMemory(v => !v)}
              >
                {t("Sistema D+ Memory")}
              </button>
            </div>
          </div>

          {solidcraftReady && (engine === "solidcraft" || skillId === "cad-engineering" || style === "cad") && (
            <div className="studio3d-field">
              <span className="studio3d-field-label">{t("CAD Look-Dev")}</span>
              <button
                type="button"
                className="studio3d-pill"
                aria-pressed={cadHandoff}
                disabled={isRunning}
                onClick={() => setCadHandoff(v => !v)}
              >
                {cadHandoff ? t("Blender Cycles handoff: ON") : t("Pure SolidCraft · 0 VRAM only")}
              </button>
            </div>
          )}
        </div>

        <details className="studio3d-inspector">
          <summary>
            {t("Pipeline & skill")} — <strong className="green">{activeSkillName}</strong>
          </summary>
          <div className="studio3d-skills-grid" role="group" aria-label={t("Pipeline & skill")}>
            {skills.map(sk => {
              const active = skillId === sk.id;
              return (
                <button
                  key={sk.id}
                  type="button"
                  className="studio3d-skill-card"
                  data-active={active}
                  aria-pressed={active}
                  disabled={isRunning}
                  onClick={() => handleSelectSkill(sk.id)}
                >
                  <strong>
                    <span>{sk.name}</span>
                    <span className="studio3d-skill-badge">{active ? "ON" : "OFF"}</span>
                  </strong>
                  <small>{sk.description}</small>
                </button>
              );
            })}
          </div>
        </details>
      </div>

      {status?.runtimes && (
        <details className="studio3d-inspector">
          <summary>
            {t("Isolated AI Runtimes (uv · 15 GiB Disk-Safety Gate)")} — {status.runtimes.disk_free_gb.toFixed(1)} GiB {t("free")}
          </summary>
          <div className="studio3d-runtimes-grid">
            {status.runtimes.packs.map(pack => {
              const activeInst = installJobs[pack.id] ?? pack.active_install;
              const installing = activeInst?.status === "running";
              const consented = Boolean(licenseConsent[pack.id] || !pack.requires_license_consent);
              const canInstall =
                pack.available_to_install &&
                !pack.installed &&
                !installing &&
                pack.hardware.supported &&
                pack.disk_gate.allowed &&
                status.runtimes!.uv_available &&
                consented;
              return (
                <div key={pack.id} className="studio3d-runtime-card" data-installed={pack.installed}>
                  <div className="studio3d-runtime-head">
                    <strong>{pack.name}</strong>
                    <span className="studio3d-runtime-meta">
                      Python {pack.python_version} · ~{pack.estimated_disk_gb} GiB · {pack.license_id}
                    </span>
                  </div>
                  <div className="studio3d-runtime-meta">
                    {pack.hardware.reason} · {pack.disk_gate.reason}
                  </div>
                  {!pack.license_commercial_safe && (
                    <div className="studio3d-license-note">{pack.license_notice}</div>
                  )}
                  {pack.requires_license_consent && !pack.installed && (
                    <label className="studio3d-consent-label">
                      <input
                        type="checkbox"
                        checked={Boolean(licenseConsent[pack.id])}
                        onChange={e => setLicenseConsent(prev => ({ ...prev, [pack.id]: e.target.checked }))}
                      />
                      {t("I understand the license terms (optional user-installed pack)")}
                    </label>
                  )}
                  <div className="studio3d-actions">
                    {pack.installed ? (
                      <button
                        type="button"
                        className="studio3d-btn"
                        onClick={() => void handleUninstallPack(pack.id)}
                      >
                        {t("Remove isolated runtime")}
                      </button>
                    ) : installing ? (
                      <>
                        <span className="studio3d-runtime-meta">
                          {activeInst.stage} ({activeInst.progress_pct}%)
                        </span>
                        <button
                          type="button"
                          className="studio3d-btn danger"
                          onClick={() => void handleCancelInstall(pack.id)}
                        >
                          {t("Cancel")}
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        className="studio3d-btn primary"
                        disabled={!canInstall}
                        onClick={() => void handleInstallPack(pack)}
                      >
                        {pack.available_to_install ? t("Install isolated runtime") : t("Coming in Milestone 4")}
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </details>
      )}

      {plan && (
        <details className="studio3d-inspector">
          <summary>{t("Inspect generated pipeline steps (advanced)")}</summary>
          <pre>
            {plan.steps
              .map((s, i) => `# === STEP ${i + 1}: ${s.title} (${s.id}) ===\n${s.code}`)
              .join("\n\n")}
          </pre>
        </details>
      )}
    </section>
  );
}
