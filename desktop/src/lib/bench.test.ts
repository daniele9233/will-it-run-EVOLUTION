import { describe, expect, it } from "vitest";
import { formatSuiteProfileLabel, MODEL_COLORS, modelColor } from "./bench";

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
});
