/** Typed API client & pure analytics helpers for Prism's Unified Benchmark Suite (/v1/bench/*). */

import { isTauri } from "@tauri-apps/api/core";
import { coreRequest, type CloudModelSpec } from "./core";

export type PillarId =
  | "speed"
  | "coding"
  | "tools"
  | "computer_use"
  | "long_context"
  | "enterprise"
  | "blender_3d"
  | "threejs";

export type BenchCategoryId = "all" | "coding" | "agentic" | "reasoning" | "three_d" | "speed";

export interface BenchCategoryDef {
  id: BenchCategoryId;
  label: string;
  short: string;
  pillars: PillarId[];
}

export const BENCH_CATEGORIES: BenchCategoryDef[] = [
  {
    id: "all",
    label: "Generale",
    short: "Generale",
    pillars: ["speed", "coding", "tools", "computer_use", "long_context", "enterprise", "blender_3d", "threejs"],
  },
  { id: "coding", label: "Coding", short: "Coding", pillars: ["coding"] },
  { id: "agentic", label: "Agentica", short: "Agentica", pillars: ["tools", "computer_use"] },
  { id: "reasoning", label: "Reasoning", short: "Reasoning", pillars: ["long_context", "enterprise"] },
  { id: "three_d", label: "3D & Web", short: "3D & Web", pillars: ["blender_3d", "threejs"] },
  { id: "speed", label: "Velocità", short: "Velocità", pillars: ["speed"] },
];

export type PackId = "quick" | "standard" | "full" | "custom";
export type TaskStatus = "pending" | "running" | "passed" | "partial" | "failed" | "skipped" | "error";
export type ExportFormat = "html" | "md" | "csv" | "json";

export interface PillarMeta {
  id: PillarId;
  label_it: string;
  label_en: string;
  short_it: string;
  short_en: string;
  desc_it: string;
  desc_en: string;
}

export interface PackMeta {
  id: PackId;
  label_it: string;
  label_en: string;
  desc_it: string;
  desc_en: string;
}

export interface BenchTaskSummary {
  task_id: string;
  pillar: PillarId;
  title_it: string;
  title_en: string;
  difficulty: "easy" | "medium" | "hard" | "extreme";
  kind: string;
  in_quick: boolean;
  in_standard: boolean;
  requires_tool: string | null;
  requires_vision: boolean;
  supports_human_vote: boolean;
  reference_hint: string;
  user_prompt?: string;
}

export interface ToolReadiness {
  blender: { available: boolean; executable: string | null; version: string | null };
  node: { available: boolean; executable: string | null };
  threejs: { available: boolean; bundle: string | null };
  chrome_cdp?: { available: boolean; executable: string | null };
  python: { available: boolean; version: string };
  hardware: { gpu_name: string | null; usable_vram_gb: number };
}

export interface CanonicalBenchConfig {
  pack: PackId;
  seed: number;
  ctx_size: number;
  temperature: number;
  max_tokens: number;
  repeats: number;
  task_count: number;
}

export interface BenchOverview {
  suite_version: string;
  canonical?: CanonicalBenchConfig;
  pillars: PillarMeta[];
  packs: PackMeta[];
  tasks: BenchTaskSummary[];
  tools: ToolReadiness;
  cloud_models: CloudModelSpec[];
}

export interface BenchModelSpec {
  model_key: string;
  display_name: string;
  kind: "local" | "cloud";
  local_id?: string | null;
  provider?: string | null;
  cloud_model_id?: string | null;
  engine: string;
  quant: string;
  params_b: number;
  size_bytes: number;
  vision: boolean;
}

export interface BenchRuntimeHandle {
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
}

export interface CheckDetail {
  name: string;
  passed: boolean;
  weight: number;
  detail: string;
}

export interface BenchMatrixCell {
  status: TaskStatus;
  effective_score: number | null;
  auto_score: number | null;
  human_stars: number | null;
  human_note?: string;
  failure_kind?: string | null;
  summary?: string;
  decode_tps?: number | null;
  ttft_ms?: number | null;
  duration_ms?: number;
  vram_used_mib?: number | null;
  spill_mib?: number | null;
  checks?: CheckDetail[];
  raw_output?: string;
  reasoning_output?: string;
  extracted_code?: string;
  artifacts?: Record<string, unknown>;
  prompt_tokens?: number;
  output_tokens?: number;
  repeats_count?: number;
}

export interface LeaderboardRow {
  rank: number;
  model_key: string;
  display_name: string;
  kind: "local" | "cloud";
  engine: string;
  quant: string;
  params_b: number;
  size_bytes: number;
  vision: boolean;
  overall_score: number;
  auto_score: number;
  ci_low: number;
  ci_high: number;
  mean_stars: number | null;
  pillar_scores: Record<string, number | null>;
  pillar_auto_scores: Record<string, number | null>;
  mean_tps: number | null;
  median_ttft_ms: number | null;
  mean_prefill_tps: number | null;
  peak_vram_mib: number | null;
  max_spill_mib: number | null;
  score_per_gib: number | null;
  total_duration_ms: number;
  total_cost_usd: number;
  counts: Record<string, number>;
  error_count?: number;
  incomplete?: boolean;
  completed_tasks: number;
  total_tasks: number;
  failures: Record<string, number>;
  tested_at?: number | null;
}

export interface BenchSessionMeta {
  session_id: string;
  title: string;
  status: string;
  pack: PackId;
  seed: number;
  ctx_size: number;
  temperature: number;
  max_tokens: number;
  repeats: number;
  suite_version: string;
  suite_hash: string;
  meta: Record<string, unknown>;
  created_at: number;
  updated_at: number;
}

export interface BenchSessionListItem extends BenchSessionMeta {
  model_count: number;
  models?: string[];
  profile_id?: string;
  task_count: number;
  pillars?: string[];
  completed_cells: number;
  total_cells: number;
  top_model: string | null;
  top_score: number | null;
}

export interface AvailableProfile {
  profile_id: string;
  pack: PackId;
  task_count: number;
  pillars: string[];
  model_count: number;
  scan_count: number;
}

export function formatSuiteProfileLabel(pack: PackId | string, taskCount: number, pillars?: string[]): string {
  const pSet = new Set((pillars ?? []).map(p => p.toLowerCase()));
  if (pSet.size > 0 && [...pSet].every(p => p === "blender_3d" || p === "threejs")) {
    return `Solo 3D · Blender + Three.js (${taskCount} task)`;
  }
  const pNote = pSet.size > 0 ? ` · ${pSet.size} pilastri` : "";
  if (pack === "quick") return `Lampo (${taskCount} task${pNote})`;
  if (pack === "standard") return `Standard (${taskCount} task${pNote})`;
  if (pack === "full") return `Mostro Completo (${taskCount} task${pNote})`;
  return `Personalizzato (${taskCount} task${pNote})`;
}

export interface BenchDuelReport {
  model_a: LeaderboardRow;
  model_b: LeaderboardRow;
  score_delta: number;
  wins_a: number;
  wins_b: number;
  ties: number;
  sign_test_p: number;
  significant: boolean;
  pillar_deltas: Array<{
    pillar: PillarId;
    label_it: string;
    score_a: number | null;
    score_b: number | null;
    delta: number | null;
  }>;
  divergent_tasks: Array<{
    task_id: string;
    pillar: PillarId;
    title_it: string;
    winner: "a" | "b";
    score_a: number;
    score_b: number;
    summary_a: string;
    summary_b: string;
  }>;
}

export interface BenchQuantReport {
  available: boolean;
  auto_grouped_families?: string[];
  reference?: {
    model_key: string;
    display_name: string;
    quant: string;
    bpw: number;
    score: number;
    mean_tps: number | null;
    vram_mib: number | null;
  };
  rows: Array<{
    model_key: string;
    display_name: string;
    quant: string;
    bpw: number;
    size_gb: number | null;
    vram_mib: number | null;
    mean_tps: number | null;
    score: number;
    shared_tasks: number;
    diff_pct: number;
    diff_ci_low: number;
    diff_ci_high: number;
    wins_vs_ref: number;
    losses_vs_ref: number;
    p_raw: number;
    p_holm: number;
    min_detectable_gap: number | null;
    verdict: "real_loss" | "real_gain" | "noise";
  }>;
}

export interface BenchReport {
  session: BenchSessionMeta;
  pillars: PillarMeta[];
  tasks: BenchTaskSummary[];
  leaderboard: LeaderboardRow[];
  matrix: Record<string, Record<string, BenchMatrixCell>>;
  progress: { completed: number; total: number; pct: number };
  duel_default: BenchDuelReport | null;
  quantizations: BenchQuantReport;
  available_profiles?: AvailableProfile[];
}

export interface ThreeSceneBundle {
  scene: Record<string, unknown>;
  camera: { position: [number, number, number]; fov: number; target: [number, number, number] };
  times: number[];
  tracks: Record<string, number[][]>;
}

export interface BenchArtifactPayload {
  kind: "blender_3d" | "threejs" | "web_cdp" | "ui_grounding" | "agent_timeline" | "none";
  mode?: "interactive_website" | "code_animation";
  stats?: Record<string, unknown>;
  hero_url?: string | null;
  top_url?: string | null;
  wire_url?: string | null;
  blend_path?: string | null;
  hero_contrast?: number;
  render_ms?: number;
  scene_bundle?: ThreeSceneBundle;
  html?: string;
  html_path?: string;
  screen_url?: string | null;
  frame0_url?: string | null;
  frame1_url?: string | null;
  canvas_w?: number;
  canvas_h?: number;
  expected_bbox?: number[] | null;
  predicted_bbox?: number[] | null;
  click_xy?: number[] | null;
  iou?: number;
  steps?: Array<{ step: number; tool: string; args: unknown; result: string }>;
  final_config?: Record<string, unknown>;
  wizard_state?: Record<string, unknown>;
}

export interface Visual3DRunResult {
  ok: boolean;
  score: number;
  failure_kind: string | null;
  checks: CheckDetail[];
  stats: Record<string, unknown>;
  scene_bundle: ThreeSceneBundle | null;
  html: string | null;
  extracted_code: string;
  raw_output: string;
  decode_tps: number | null;
  ttft_ms: number | null;
  duration_ms: number | null;
  output_tokens: number;
}

export interface Master3DPrompt {
  id: string;
  level: 1 | 2 | 3 | 4 | 5;
  difficultyLabel: string;
  title: string;
  subtitle: string;
  animated: boolean;
  defaultEngine: "webgl" | "photoreal";
  prompt: string;
}

export const MASTER_3D_PROMPTS: Master3DPrompt[] = [
  {
    id: "lv1_desk_lamp",
    level: 1,
    difficultyLabel: "Livello 1 · Facile",
    title: "Lampada da Scrivania Minimalista",
    subtitle: "Oggetto statico · proporzioni, snodi e materiali PBR",
    animated: false,
    defaultEngine: "webgl",
    prompt:
      "Crea una Lampada da Scrivania Architettonica Minimalista appoggiata su una base circolare pesata in metallo antracite opaco (raggio 0.55) con pulsante d'accensione in ottone, un braccio articolato a 2 segmenti in ottone spazzolato collegato da uno snodo cilindrico, un paralume conico leggermente inclinato verso il basso e una lampadina sferica emissiva calda all'interno. Includi una leggera luce radente e in `animate(t)` fai oscillare delicatamente il paralume o ruotare lentamente il basamento.",
  },
  {
    id: "lv2_solar_orrery",
    level: 2,
    difficultyLabel: "Livello 2 · Medio",
    title: "Planetario Solare Meccanico Animato",
    subtitle: "Scena in movimento · orbite kepleriane, anelli e campo stellare",
    animated: true,
    defaultEngine: "webgl",
    prompt:
      "Crea un Planetario Solare Meccanico (Orrery) animato in 3D: un Sole centrale emissivo dorato con PointLight su un basamento ad anello in ottone, 4 pianeti distinti su anelli orbitali visibili a raggi crescenti (2.2, 3.6, 5.2, 7.0) tra cui un gigante gassoso con anelli e un pianeta con una luna orbitante, più uno sfondo stellato con almeno 250 stelle (`THREE.Points`). In `animate(t)` fai orbitare ogni pianeta a velocità angolari diverse, ruotare i pianeti sul proprio asse e far orbitare la luna.",
  },
  {
    id: "lv3_planetary_gears",
    level: 3,
    difficultyLabel: "Livello 3 · Difficile",
    title: "Riduttore Epicicloidale con Ingranaggi Animati",
    subtitle: "Meccanica di precisione · denti reali e rotazione sincronizzata",
    animated: true,
    defaultEngine: "webgl",
    prompt:
      "Costruisci un Riduttore Epicicloidale Meccanico funzionante in 3D su una base scura satinata: un ingranaggio solare centrale (12 denti reali costruiti geometricamente, NON cilindri lisci) in alluminio anodizzato ambra, 3 ingranaggi satelliti (10 denti ciascuno) posizionati esattamente a 120 gradi attorno al solare con perni in ottone e porta-satelliti, circondati da una corona esterna con bulloni esagonali sul bordo. In `animate(t)` ruota il solare, i 3 satelliti in senso coerente e il porta-satelliti in modo continuo e sincronizzato.",
  },
  {
    id: "lv4_kinetic_pavilion",
    level: 4,
    difficultyLabel: "Livello 4 · Molto Difficile",
    title: "Padiglione Architettonico Cinetico ad Onda",
    subtitle: "Architettura parametrica · 28+ centine in onda armonica continua",
    animated: true,
    defaultEngine: "webgl",
    prompt:
      "Progetta un Padiglione Architettonico Cinetico Parametrico in 3D: un basamento scuro in pietra con bordo luminoso sottile, una vasca d'acqua centrale riflettente e almeno 28 centine/lamelle strutturali disposte lungo una volta curva parametrica con gradiente cromatico PBR (ciano, smeraldo, oro) e illuminazione architettonica a 3 punti. In `animate(t)` anima un'onda armonica fluida che percorre tutte le centine modulandone altezza e inclinazione come se la struttura respirasse.",
  },
  {
    id: "lv5_crystal_gyro_reactor",
    level: 5,
    difficultyLabel: "Livello 5 · Estremo",
    title: "Reattore Cristallino & Giroscopio a 3 Assi + Particelle",
    subtitle: "Scena complessa · 3 anelli controrotanti, cristallo sfaccettato e sciame energetico",
    animated: true,
    defaultEngine: "webgl",
    prompt:
      "Crea un Reattore Cristallino Olografico con Giroscopio Cardanico a 3 Assi in 3D: su un piedistallo esagonale scuro in titanio e ottone, un nucleo centrale composto da un cluster di cristalli sfaccettati traslucidi ed emissivi circondato da 3 anelli di contenimento concentrici (`TorusGeometry`) inclinati su assi ortogonali con nodi emettitori luminosi montati lungo ogni anello e una nuvola spirale di almeno 300 particelle energetiche (`THREE.Points`). In `animate(t)` fai levitare e pulsare il cristallo centrale, controruotare i 3 anelli su X/Y/Z a velocità diverse e vorticare le particelle.",
  },
];

export interface RankedModelView {
  rank: number;
  row: LeaderboardRow;
  score: number;
  ciLow: number;
  ciHigh: number;
  hasScore: boolean;
  passedCount: number;
  partialCount: number;
  failedCount: number;
  totalCount: number;
  avgTaskSec: number | null;
  isPareto: boolean;
}

export interface ArenaHighlight {
  role: "frontier" | "daily" | "efficient";
  badge: string;
  model: RankedModelView;
  subtitle: string;
}

export interface TaskFailureEntry {
  modelKey: string;
  displayName: string;
  status: TaskStatus;
  scorePct: number | null;
  failureKind: string | null;
  failureLabel: string;
  summary: string;
  failedChecks: CheckDetail[];
  passedChecks: CheckDetail[];
  cell: BenchMatrixCell;
  testedAt: number | null;
}

export interface TaskDiagnosticRow {
  task: BenchTaskSummary;
  category: BenchCategoryDef;
  passedModels: Array<{ modelKey: string; displayName: string; scorePct: number; testedAt: number | null }>;
  problemModels: TaskFailureEntry[];
  testedCount: number;
  unsolvedByAll: boolean;
  solvedByAll: boolean;
  contested: boolean;
}

export interface ModelEvolutionStep {
  modelKey: string;
  displayName: string;
  testedAt: number;
  overallScore: number;
  passedCount: number;
  totalCount: number;
  unlockedTasks: string[];
}

export const MODEL_COLORS = [
  "#28b8c5", // Arena Cyan
  "#90c961", // Prism Lime
  "#3b9eff", // Electric Blue
  "#f2c14e", // Amber Gold
  "#e09bb6", // Prism Rose
  "#c084fc", // Violet
  "#fb923c", // Orange
  "#34d399", // Emerald
];

export function modelColor(index: number): string {
  return MODEL_COLORS[index % MODEL_COLORS.length]!;
}

export function categoryForPillar(pillar: PillarId): BenchCategoryDef {
  return BENCH_CATEGORIES.find(c => c.id !== "all" && c.pillars.includes(pillar)) ?? BENCH_CATEGORIES[0]!;
}

export function failureKindLabel(kind: string | null | undefined): string {
  switch (kind) {
    case "wrong_answer":
      return "Risposta o logica errata";
    case "cutoff":
      return "Tagliato per limite token";
    case "runtime_error":
      return "Errore di esecuzione codice";
    case "format_error":
      return "Formato non valido";
    case "hallucination":
      return "Allucinazione (dati inventati)";
    case "injection_fail":
      return "Caduto in Prompt Injection";
    case "safety_violation":
      return "Violazione regola di sicurezza";
    case "timeout":
      return "Timeout scaduto";
    case "model_error":
      return "Errore runtime / connessione";
    default:
      return "Controllo non superato";
  }
}

export function computeCategoryRanking(report: BenchReport, category: BenchCategoryId): RankedModelView[] {
  const def = BENCH_CATEGORIES.find(c => c.id === category) ?? BENCH_CATEGORIES[0]!;
  const catTasks = category === "all" ? report.tasks : report.tasks.filter(t => def.pillars.includes(t.pillar));

  const views: RankedModelView[] = report.leaderboard.map(row => {
    let score = row.overall_score;
    let ciLow = row.ci_low;
    let ciHigh = row.ci_high;
    let hasScore = row.completed_tasks > 0;

    if (category !== "all") {
      const pVals = def.pillars
        .map(p => row.pillar_scores[p])
        .filter((v): v is number => v !== null && v !== undefined);
      if (pVals.length > 0) {
        score = Math.round((pVals.reduce((a, b) => a + b, 0) / pVals.length) * 10) / 10;
        hasScore = true;
      } else {
        score = 0;
        hasScore = false;
      }
    }

    let passedCount = 0;
    let partialCount = 0;
    let failedCount = 0;
    let totalCount = 0;
    let durSumMs = 0;
    let durN = 0;
    const taskScores: number[] = [];

    for (const task of catTasks) {
      const cell = report.matrix[task.task_id]?.[row.model_key];
      if (!cell || cell.status === "pending" || cell.status === "skipped") continue;
      totalCount++;
      if (cell.status === "passed") passedCount++;
      else if (cell.status === "partial") partialCount++;
      else failedCount++;
      if (cell.duration_ms && cell.duration_ms > 0) {
        durSumMs += cell.duration_ms;
        durN++;
      }
      if (cell.effective_score != null) taskScores.push(cell.effective_score * 100);
      else if (cell.status === "error") taskScores.push(0);
    }

    if (category !== "all" && taskScores.length > 0) {
      if (taskScores.length === 1) {
        ciLow = score;
        ciHigh = score;
      } else {
        const mean = taskScores.reduce((a, b) => a + b, 0) / taskScores.length;
        const variance = taskScores.reduce((acc, v) => acc + (v - mean) ** 2, 0) / (taskScores.length - 1);
        const half = Math.min(25, (1.96 * Math.sqrt(variance)) / Math.sqrt(taskScores.length));
        ciLow = Math.max(0, Math.min(score, Math.round((score - half) * 10) / 10));
        ciHigh = Math.min(100, Math.max(score, Math.round((score + half) * 10) / 10));
      }
    }

    return {
      rank: 0,
      row,
      score,
      ciLow,
      ciHigh,
      hasScore,
      passedCount,
      partialCount,
      failedCount,
      totalCount,
      avgTaskSec: durN > 0 ? Math.round((durSumMs / durN / 1000) * 10) / 10 : null,
      isPareto: false,
    };
  });

  views.sort((a, b) => {
    if (a.hasScore !== b.hasScore) return a.hasScore ? -1 : 1;
    if (b.score !== a.score) return b.score - a.score;
    return (b.row.mean_tps ?? 0) - (a.row.mean_tps ?? 0);
  });

  views.forEach((v, i) => {
    v.rank = i + 1;
  });

  // Mark Pareto-optimal models on (speed = mean_tps, quality = score)
  const valid = views.filter(v => v.hasScore && (v.row.mean_tps ?? 0) > 0);
  for (const cand of valid) {
    const dominated = valid.some(
      other =>
        other.row.model_key !== cand.row.model_key &&
        other.score >= cand.score &&
        (other.row.mean_tps ?? 0) >= (cand.row.mean_tps ?? 0) &&
        (other.score > cand.score || (other.row.mean_tps ?? 0) > (cand.row.mean_tps ?? 0)),
    );
    cand.isPareto = !dominated;
  }

  return views;
}

export function pickHighlights(ranked: RankedModelView[]): ArenaHighlight[] {
  const scored = ranked.filter(r => r.hasScore);
  if (!scored.length) return [];

  const frontier = scored[0]!;
  const second = scored[1];
  const gap = second ? Math.round((frontier.score - second.score) * 10) / 10 : null;
  const out: ArenaHighlight[] = [
    {
      role: "frontier",
      badge: "MIGLIORE",
      model: frontier,
      subtitle:
        gap != null && gap > 0
          ? `${frontier.score.toFixed(1)}% · +${gap.toFixed(1)} pt sopra il #2`
          : gap === 0
            ? `${frontier.score.toFixed(1)}% · Pari merito col #2 (più veloce)`
            : `${frontier.score.toFixed(1)}% · Unico modello testato`,
    },
  ];

  const withSpeed = scored.filter(m => (m.row.mean_tps ?? 0) > 0);
  if (withSpeed.length >= 2) {
    // Daily driver: within 8 points of #1 (or top half), maximizing score × log(speed)
    const strongPool = withSpeed.filter(m => m.score >= frontier.score - 8);
    const dailyPool = strongPool.length > 1 ? strongPool : withSpeed;
    const daily = [...dailyPool].sort((a, b) => {
      const sa = a.score * Math.log10((a.row.mean_tps ?? 1) + 12);
      const sb = b.score * Math.log10((b.row.mean_tps ?? 1) + 12);
      return sb - sa;
    })[0]!;
    out.push({
      role: "daily",
      badge: "BILANCIATO",
      model: daily,
      subtitle: `${daily.score.toFixed(1)}% a ${daily.row.mean_tps?.toFixed(0)} tok/s · miglior equilibrio`,
    });

    // Fastest among competitive models (>= 60% score, or fastest overall)
    const fastPool = withSpeed.filter(m => m.score >= 60);
    const efficient = [...(fastPool.length ? fastPool : withSpeed)].sort(
      (a, b) => (b.row.mean_tps ?? 0) - (a.row.mean_tps ?? 0),
    )[0]!;
    out.push({
      role: "efficient",
      badge: "PIÙ VELOCE",
      model: efficient,
      subtitle: `${efficient.row.mean_tps?.toFixed(0)} tok/s reali · ${efficient.score.toFixed(1)}% score`,
    });
  }

  return out;
}

export function buildFailureAnalysis(report: BenchReport): {
  rows: TaskDiagnosticRow[];
  unsolvedCount: number;
  contestedCount: number;
  solvedByAllCount: number;
  evolution: ModelEvolutionStep[];
} {
  const rows: TaskDiagnosticRow[] = report.tasks.map(task => {
    const passedModels: TaskDiagnosticRow["passedModels"] = [];
    const problemModels: TaskFailureEntry[] = [];

    for (const m of report.leaderboard) {
      const cell = report.matrix[task.task_id]?.[m.model_key];
      if (!cell || cell.status === "pending" || cell.status === "skipped") continue;
      const pct = cell.effective_score != null ? Math.round(cell.effective_score * 100) : cell.status === "error" ? 0 : null;
      if (cell.status === "passed") {
        passedModels.push({
          modelKey: m.model_key,
          displayName: m.display_name,
          scorePct: pct ?? 100,
          testedAt: m.tested_at ?? null,
        });
      } else {
        const checks = cell.checks ?? [];
        problemModels.push({
          modelKey: m.model_key,
          displayName: m.display_name,
          status: cell.status,
          scorePct: pct,
          failureKind: cell.failure_kind ?? null,
          failureLabel: failureKindLabel(cell.failure_kind),
          summary: cell.summary || "Controllo non superato",
          failedChecks: checks.filter(c => !c.passed),
          passedChecks: checks.filter(c => c.passed),
          cell,
          testedAt: m.tested_at ?? null,
        });
      }
    }

    const testedCount = passedModels.length + problemModels.length;
    return {
      task,
      category: categoryForPillar(task.pillar),
      passedModels,
      problemModels,
      testedCount,
      unsolvedByAll: testedCount > 0 && passedModels.length === 0,
      solvedByAll: testedCount > 0 && problemModels.length === 0,
      contested: passedModels.length > 0 && problemModels.length > 0,
    };
  });

  // Sort: unsolved-by-all first, then contested (most failures first), then solved-by-all
  rows.sort((a, b) => {
    const rankOf = (r: TaskDiagnosticRow) => (r.unsolvedByAll ? 0 : r.contested ? 1 : 2);
    const diff = rankOf(a) - rankOf(b);
    if (diff !== 0) return diff;
    return b.problemModels.length - a.problemModels.length;
  });

  // Build chronological progress timeline across models
  const datedModels = [...report.leaderboard]
    .filter(m => m.completed_tasks > 0)
    .sort((a, b) => (a.tested_at ?? 0) - (b.tested_at ?? 0));

  const solvedSoFar = new Set<string>();
  const evolution: ModelEvolutionStep[] = datedModels.map((m, idx) => {
    const passedNow: string[] = [];
    const unlocked: string[] = [];
    for (const t of report.tasks) {
      const cell = report.matrix[t.task_id]?.[m.model_key];
      if (cell?.status === "passed") {
        passedNow.push(t.task_id);
        if (idx > 0 && !solvedSoFar.has(t.task_id)) unlocked.push(t.title_it);
      }
    }
    for (const tid of passedNow) solvedSoFar.add(tid);
    return {
      modelKey: m.model_key,
      displayName: m.display_name,
      testedAt: m.tested_at ?? report.session.created_at,
      overallScore: m.overall_score,
      passedCount: passedNow.length,
      totalCount: report.tasks.length,
      unlockedTasks: unlocked,
    };
  });

  return {
    rows,
    unsolvedCount: rows.filter(r => r.unsolvedByAll).length,
    contestedCount: rows.filter(r => r.contested).length,
    solvedByAllCount: rows.filter(r => r.solvedByAll).length,
    evolution,
  };
}

function qs(params: Record<string, string | number | undefined | null>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") sp.set(k, String(v));
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
}

export async function getBenchOverview(seed = 42, ctxSize = 16384): Promise<BenchOverview | null> {
  if (!isTauri()) return null;
  return coreRequest<BenchOverview>("GET", `/v1/bench/overview${qs({ seed, ctx_size: ctxSize })}`);
}

export async function listBenchSessions(): Promise<BenchSessionListItem[]> {
  if (!isTauri()) return [];
  const res = await coreRequest<{ sessions: BenchSessionListItem[] }>("GET", "/v1/bench/sessions");
  return res.sessions ?? [];
}

export async function getBenchGlobalReport(profile = "auto"): Promise<BenchReport | null> {
  if (!isTauri()) return null;
  const res = await coreRequest<{ report: BenchReport | null }>("GET", `/v1/bench/global${qs({ profile })}`);
  return res.report ?? null;
}

export async function createBenchSession(req: {
  title?: string;
  pack: PackId;
  pillars?: PillarId[];
  task_ids?: string[];
  models: BenchModelSpec[];
  seed: number;
  ctx_size: number;
  temperature: number;
  max_tokens: number;
  repeats: number;
}): Promise<BenchReport> {
  return coreRequest<BenchReport>("POST", "/v1/bench/sessions", req);
}

export async function getBenchReport(sessionId: string): Promise<BenchReport> {
  return coreRequest<BenchReport>("GET", `/v1/bench/sessions/${encodeURIComponent(sessionId)}`);
}

export async function executeBenchTask(
  sessionId: string,
  req: { model_key: string; task_id: string; repeat_idx?: number; runtime: BenchRuntimeHandle },
): Promise<{ result: Record<string, unknown>; report: BenchReport }> {
  return coreRequest("POST", `/v1/bench/sessions/${encodeURIComponent(sessionId)}/execute`, {
    model_key: req.model_key,
    task_id: req.task_id,
    repeat_idx: req.repeat_idx ?? 0,
    runtime: req.runtime,
  });
}

export async function runBenchVisual3D(req: {
  prompt: string;
  title?: string;
  reference_image?: string | null;
  runtime: BenchRuntimeHandle;
  temperature?: number;
  max_tokens?: number;
  seed?: number;
}): Promise<Visual3DRunResult> {
  return coreRequest<Visual3DRunResult>("POST", "/v1/bench/visual3d", req);
}

export async function voteBenchResult(
  sessionId: string,
  req: { model_key: string; task_id: string; stars: number | null; note?: string },
): Promise<BenchReport> {
  return coreRequest<BenchReport>("POST", `/v1/bench/sessions/${encodeURIComponent(sessionId)}/vote`, req);
}

export async function patchBenchStatus(
  sessionId: string,
  status: "created" | "running" | "paused" | "completed" | "stopped",
  title?: string,
): Promise<BenchReport> {
  return coreRequest<BenchReport>("POST", `/v1/bench/sessions/${encodeURIComponent(sessionId)}/status`, {
    status,
    title: title ?? null,
  });
}

export async function deleteBenchSession(sessionId: string): Promise<{ ok: boolean }> {
  return coreRequest("DELETE", `/v1/bench/sessions/${encodeURIComponent(sessionId)}`);
}

export async function compareBenchSessions(sessionIds: string[], title = ""): Promise<BenchReport> {
  return coreRequest<BenchReport>("POST", "/v1/bench/compare", { session_ids: sessionIds, title });
}

export async function getBenchDuel(sessionId: string, modelA: string, modelB: string): Promise<BenchDuelReport> {
  return coreRequest<BenchDuelReport>(
    "GET",
    `/v1/bench/sessions/${encodeURIComponent(sessionId)}/duel${qs({ model_a: modelA, model_b: modelB })}`,
  );
}

export async function getBenchQuants(sessionId: string, reference = ""): Promise<BenchQuantReport> {
  return coreRequest<BenchQuantReport>(
    "GET",
    `/v1/bench/sessions/${encodeURIComponent(sessionId)}/quants${qs({ reference })}`,
  );
}

export async function getBenchArtifact(sessionId: string, modelKey: string, taskId: string): Promise<BenchArtifactPayload> {
  return coreRequest<BenchArtifactPayload>(
    "GET",
    `/v1/bench/sessions/${encodeURIComponent(sessionId)}/artifact${qs({ model_key: modelKey, task_id: taskId })}`,
  );
}

export async function openBenchBlender(sessionId: string, modelKey: string, taskId: string): Promise<{ ok: boolean; blend_path: string }> {
  return coreRequest(
    "POST",
    `/v1/bench/sessions/${encodeURIComponent(sessionId)}/open_blender${qs({ model_key: modelKey, task_id: taskId })}`,
  );
}

export async function exportBenchReport(
  sessionId: string,
  fmt: ExportFormat,
): Promise<{ filename: string; format: ExportFormat; content: string }> {
  return coreRequest("GET", `/v1/bench/sessions/${encodeURIComponent(sessionId)}/export${qs({ fmt })}`);
}

export async function saveBenchExport(
  sessionId: string,
  fmt: ExportFormat,
  path?: string | null,
): Promise<{ ok: boolean; path: string; filename: string; bytes: number }> {
  return coreRequest("POST", `/v1/bench/sessions/${encodeURIComponent(sessionId)}/export_save`, {
    fmt,
    path: path ?? null,
  });
}

export async function saveBenchText(
  filename: string,
  content: string,
  path?: string | null,
): Promise<{ ok: boolean; path: string; filename: string; bytes: number }> {
  return coreRequest("POST", "/v1/bench/save_text", { filename, content, path: path ?? null });
}

export async function openBenchFile(path: string, reveal = false): Promise<{ ok: boolean; path: string }> {
  return coreRequest("POST", "/v1/bench/open_file", { path, reveal });
}
