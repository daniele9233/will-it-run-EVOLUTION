import { describe, expect, it } from "vitest";

import { QUIET_AFTER, duration, workingOn, type Activity } from "./activity";

const now = 100_000;
const activity = (some: Partial<Activity> = {}): Activity => ({ stage: "", tool: "", target: "", read: null, quiet: 0, heardAt: now, steps: 0, loops: 0, restarts: 0, ...some });
const view = (some: Partial<Activity>, more: Partial<Parameters<typeof workingOn>[0]> = {}) =>
  workingOn({ phase: "generating", activity: activity(some), tokens: null, decode: null, startedAt: now - 12_000, now, ...more })!;

describe("what the model is doing", () => {
  it("says nothing when nothing is going on", () => {
    expect(workingOn({ phase: null, activity: activity(), tokens: null, decode: null, startedAt: 0, now })).toBeNull();
  });

  it("has words for every moment, from Enter to the last word", () => {
    for (const phase of ["preparing", "starting", "loading", "generating", "stopping"] as const) {
      expect(view({}, { phase }).label.length).toBeGreaterThan(5);
    }
    expect(view({ stage: "reading" }).label).toBe("Legge la richiesta");
    expect(view({ stage: "reading", read: 0.43 }).label).toBe("Legge la richiesta: 43%");
    expect(view({ stage: "reading", steps: 3 }).label).toBe("Decide il prossimo passo");
    expect(view({ stage: "thinking" }).label).toBe("Ragiona");
    expect(view({ stage: "writing" }).label).toBe("Scrive la risposta");
  });

  it("names the action and the file", () => {
    expect(view({ stage: "calling", tool: "write_file", target: "sito/index.html" }).label).toBe("Scrive sito/index.html");
    expect(view({ stage: "running", tool: "powershell", target: "npm test" }).label).toBe("Esegue npm test");
    expect(view({ stage: "running", tool: "project_check", target: "TypeScript" }).label).toBe("Controlla gli errori del progetto (TypeScript)");
    expect(view({ stage: "running", tool: "mcp__meteo__oggi" }).label).toBe("Usa mcp__meteo__oggi");
    expect(view({ stage: "calling", tool: "read_file" }).label).toBe("Legge un file");
  });

  it("counts time, steps, words and speed", () => {
    expect(view({ stage: "writing", steps: 4 }, { tokens: 340, decode: 28.13 }).facts).toEqual(["12 s", "passo 5", "340 token", "28,1 tok/s"]);
    expect(view({}).facts).toEqual(["12 s"]);
    expect([duration(59_900), duration(72_000), duration(3_725_000)]).toEqual(["59 s", "1 min 12 s", "1 h 2 min"]);
  });

  it("says so when the model is silent, but not while a command runs", () => {
    expect(view({ stage: "writing", quiet: QUIET_AFTER - 1 }).quiet).toBe(0);
    expect(view({ stage: "writing", quiet: 24 }).quiet).toBe(24);
    expect(view({ stage: "writing", heardAt: now - 30_000 }).quiet).toBe(30);
    expect(view({ stage: "running", tool: "run_tests", quiet: null, heardAt: now - 2_000 }).quiet).toBe(0);
    expect(view({}, { phase: "loading", activity: activity({ heardAt: now - 60_000 }) }).quiet).toBe(0);
  });

  it("tells what it was saved from", () => {
    expect(view({ loops: 1 }).saved).toContain("si ripeteva");
    expect(view({ restarts: 1 }).saved).toContain("bloccato");
    expect(view({}).saved).toBe("");
  });
});
