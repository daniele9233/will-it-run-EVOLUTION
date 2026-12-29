import { describe, expect, it } from "vitest";
import {
  BENCH_CATEGORIES,
  buildFailureAnalysis,
  computeCategoryRanking,
  failureKindLabel,
  formatSuiteProfileLabel,
  MASTER_3D_PROMPTS,
  MODEL_COLORS,
  modelColor,
  pickHighlights,
  type BenchReport,
} from "./bench";

function makeSampleReport(): BenchReport {
  return {
    session: {
      session_id: "global:full",
      title: "Classifica Unificata",
      status: "completed",
      pack: "full",
      seed: 42,
      ctx_size: 32768,
      temperature: 0,
      max_tokens: 6144,
      repeats: 1,
      suite_version: "2.0.0",
      suite_hash: "abc123",
      meta: {},
      created_at: 1700000000,
      updated_at: 1700001000,
    },
    pillars: [
      { id: "coding", label_it: "Coding", label_en: "Coding", short_it: "COD", short_en: "COD", desc_it: "", desc_en: "" },
      { id: "tools", label_it: "Tool Calling", label_en: "Tools", short_it: "TOOL", short_en: "TOOL", desc_it: "", desc_en: "" },
      { id: "blender_3d", label_it: "Blender 3D", label_en: "Blender 3D", short_it: "3D", short_en: "3D", desc_it: "", desc_en: "" },
    ],
    tasks: [
      {
        task_id: "code_py_bugfix",
        pillar: "coding",
        title_it: "Bug-Fix Limiter",
        title_en: "Bug-Fix Limiter",
        difficulty: "hard",
        kind: "code_python",
        in_quick: false,
        in_standard: true,
        requires_tool: null,
        requires_vision: false,
        supports_human_vote: true,
        reference_hint: "Exact boundary and retry_after",
      },
      {
        task_id: "tool_agent_incident",
        pillar: "tools",
        title_it: "Agente Incident",
        title_en: "Agent Incident",
        difficulty: "extreme",
        kind: "tool_agent",
        in_quick: true,
        in_standard: true,
        requires_tool: null,
        requires_vision: false,
        supports_human_vote: true,
        reference_hint: "Patch port in service_config.json",
      },
      {
        task_id: "blender_spiral_stair",
        pillar: "blender_3d",
        title_it: "Scala Elicoidale",
        title_en: "Spiral Stair",
        difficulty: "extreme",
        kind: "blender_3d",
        in_quick: false,
        in_standard: true,
        requires_tool: "blender",
        requires_vision: false,
        supports_human_vote: true,
        reference_hint: "18 helical treads + handrail",
      },
    ],
    leaderboard: [
      {
        rank: 1,
        model_key: "local:qwen4",
        display_name: "Qwen4-35B-A3B",
        kind: "local",
        engine: "basalt",
        quant: "Q3_K_XXS",
        params_b: 35,
        size_bytes: 13_000_000_000,
        vision: true,
        overall_score: 66.7,
        auto_score: 66.7,
        ci_low: 50,
        ci_high: 85,
        mean_stars: null,
        pillar_scores: { coding: 100, tools: 100, blender_3d: 0 },
        pillar_auto_scores: { coding: 100, tools: 100, blender_3d: 0 },
        mean_tps: 280,
        median_ttft_ms: 320,
        mean_prefill_tps: 4000,
        peak_vram_mib: 14000,
        max_spill_mib: 0,
        score_per_gib: 4.8,
        total_duration_ms: 30000,
        total_cost_usd: 0,
        counts: { passed: 2, partial: 0, failed: 1, skipped: 0, error: 0, pending: 0 },
        error_count: 0,
        incomplete: false,
        completed_tasks: 3,
        total_tasks: 3,
        failures: { runtime_error: 1 },
        tested_at: 1700002000,
      },
      {
        rank: 2,
        model_key: "local:qwen38",
        display_name: "Qwen3.8-27B",
        kind: "local",
        engine: "llama.cpp",
        quant: "IQ3_S",
        params_b: 27,
        size_bytes: 11_000_000_000,
        vision: true,
        overall_score: 53.3,
        auto_score: 53.3,
        ci_low: 30,
        ci_high: 75,
        mean_stars: null,
        pillar_scores: { coding: 80, tools: 100, blender_3d: 0 },
        pillar_auto_scores: { coding: 80, tools: 100, blender_3d: 0 },
        mean_tps: 80,
        median_ttft_ms: 520,
        mean_prefill_tps: 1200,
        peak_vram_mib: 13000,
        max_spill_mib: 0,
        score_per_gib: 4.1,
        total_duration_ms: 90000,
        total_cost_usd: 0,
        counts: { passed: 1, partial: 1, failed: 1, skipped: 0, error: 0, pending: 0 },
        error_count: 0,
        incomplete: false,
        completed_tasks: 3,
        total_tasks: 3,
        failures: { wrong_answer: 1, cutoff: 1 },
        tested_at: 1700001000,
      },
    ],
    matrix: {
      code_py_bugfix: {
        "local:qwen4": {
          status: "passed",
          effective_score: 1.0,
          auto_score: 1.0,
          human_stars: null,
          duration_ms: 9000,
          checks: [{ name: "retry_after_exact", passed: true, weight: 1, detail: "OK" }],
        },
        "local:qwen38": {
          status: "partial",
          effective_score: 0.8,
          auto_score: 0.8,
          human_stars: null,
          failure_kind: "wrong_answer",
          summary: "4/5 controlli superati",
          duration_ms: 25000,
          checks: [
            { name: "per_key_isolation", passed: true, weight: 1, detail: "OK" },
            { name: "retry_after_exact", passed: false, weight: 1, detail: "Expected 6.0 got 5.0" },
          ],
        },
      },
      tool_agent_incident: {
        "local:qwen4": { status: "passed", effective_score: 1.0, auto_score: 1.0, human_stars: null, duration_ms: 8000 },
        "local:qwen38": { status: "passed", effective_score: 1.0, auto_score: 1.0, human_stars: null, duration_ms: 20000 },
      },
      blender_spiral_stair: {
        "local:qwen4": {
          status: "failed",
          effective_score: 0.0,
          auto_score: 0.0,
          human_stars: null,
          failure_kind: "runtime_error",
          summary: "Crash Blender",
          duration_ms: 13000,
          checks: [{ name: "blender_exec", passed: false, weight: 2, detail: "NameError: math not defined" }],
        },
        "local:qwen38": {
          status: "failed",
          effective_score: 0.0,
          auto_score: 0.0,
          human_stars: null,
          failure_kind: "cutoff",
          summary: "Output troncato",
          duration_ms: 45000,
          checks: [{ name: "blender_exec", passed: false, weight: 2, detail: "SyntaxError: EOF" }],
        },
      },
    },
    progress: { completed: 6, total: 6, pct: 100 },
    duel_default: null,
    quantizations: { available: false, rows: [] },
  };
}

describe("benchmark client helpers", () => {
  it("cycles distinct model colors cleanly", () => {
    expect(MODEL_COLORS.length).toBeGreaterThanOrEqual(6);
    expect(modelColor(0)).toBe(MODEL_COLORS[0]);
    expect(modelColor(MODEL_COLORS.length)).toBe(MODEL_COLORS[0]);
  });

  it("formats pack profiles clearly including 3D-only mode", () => {
    expect(formatSuiteProfileLabel("quick", 8, ["speed", "coding", "tools", "computer_use", "long_context", "enterprise", "blender_3d", "threejs"])).toBe("Lampo (8 task · 8 pilastri)");
    expect(formatSuiteProfileLabel("standard", 16, ["speed", "coding"])).toContain("Standard (16 task");
    expect(formatSuiteProfileLabel("full", 26, ["speed", "blender_3d"])).toContain("Mostro Completo (26 task");
    expect(formatSuiteProfileLabel("full", 7, ["blender_3d", "threejs"])).toBe("Solo 3D · Blender + Three.js (7 task)");
  });

  it("ships 5 progressive 3D master prompts ordered from level 1 to level 5", () => {
    expect(MASTER_3D_PROMPTS).toHaveLength(5);
    expect(MASTER_3D_PROMPTS.map(p => p.level)).toEqual([1, 2, 3, 4, 5]);
    expect(MASTER_3D_PROMPTS.every(p => p.prompt.length > 80)).toBe(true);
  });

  it("covers every pillar across user-facing category filters", () => {
    const allPillars = new Set(BENCH_CATEGORIES.find(c => c.id === "all")!.pillars);
    const covered = new Set(BENCH_CATEGORIES.filter(c => c.id !== "all").flatMap(c => c.pillars));
    expect(covered).toEqual(allPillars);
  });

  it("computes category rankings, highlights and Pareto membership", () => {
    const rep = makeSampleReport();
    const codingRank = computeCategoryRanking(rep, "coding");
    expect(codingRank[0]!.row.model_key).toBe("local:qwen4");
    expect(codingRank[0]!.score).toBe(100);
    expect(codingRank[0]!.isPareto).toBe(true);
    expect(codingRank[1]!.score).toBe(80);
    expect(codingRank[1]!.isPareto).toBe(false);

    const hl = pickHighlights(codingRank);
    expect(hl.map(h => h.role)).toEqual(["frontier", "daily", "efficient"]);
    expect(hl[0]!.model.row.model_key).toBe("local:qwen4");

    // Category CI always brackets category score cleanly
    for (const v of codingRank) {
      expect(v.ciLow).toBeLessThanOrEqual(v.score);
      expect(v.ciHigh).toBeGreaterThanOrEqual(v.score);
    }
  });

  it("identifies unsolved tasks, exact failed checks, and chronological progress", () => {
    const rep = makeSampleReport();
    const analysis = buildFailureAnalysis(rep);
    expect(analysis.unsolvedCount).toBe(1);
    expect(analysis.contestedCount).toBe(1);
    expect(analysis.solvedByAllCount).toBe(1);

    // Unsolved task is sorted first
    expect(analysis.rows[0]!.task.task_id).toBe("blender_spiral_stair");
    expect(analysis.rows[0]!.unsolvedByAll).toBe(true);
    expect(analysis.rows[0]!.problemModels[0]!.failedChecks[0]!.detail).toContain("NameError");
    expect(failureKindLabel("cutoff")).toContain("Tagliato");

    // Chronological evolution detects that Qwen4 (tested later) unlocked Bug-Fix Limiter!
    expect(analysis.evolution).toHaveLength(2);
    expect(analysis.evolution[1]!.modelKey).toBe("local:qwen4");
    expect(analysis.evolution[1]!.unlockedTasks).toEqual(["Bug-Fix Limiter"]);
  });
});
