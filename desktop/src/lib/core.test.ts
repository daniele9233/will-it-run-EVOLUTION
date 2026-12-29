import { describe, expect, it } from "vitest";
import { updateSignature } from "../components/RuntimeUpdateNotice";
import { formatEta, isCloudModelId, parseCloudModelId, verdictBadgeClass } from "./core";

describe("core.ts helpers", () => {
  it("identifies and parses cloud DPAPI model IDs cleanly", () => {
    expect(isCloudModelId("cloud:claude:claude-sonnet-4-5")).toBe(true);
    expect(isCloudModelId("Qwen3-14B-Q4_K_M.gguf")).toBe(false);
    expect(isCloudModelId("")).toBe(false);
    expect(isCloudModelId(null)).toBe(false);

    expect(parseCloudModelId("cloud:claude:claude-sonnet-4-5")).toEqual({
      provider: "claude",
      modelId: "claude-sonnet-4-5",
    });
    expect(parseCloudModelId("cloud:gemini:gemini-2.5-pro")).toEqual({
      provider: "gemini",
      modelId: "gemini-2.5-pro",
    });
    expect(parseCloudModelId("cloud:invalid:foo")).toBeNull();
    expect(parseCloudModelId("local-model")).toBeNull();
  });

  it("maps fit verdicts to badge classes", () => {
    expect(verdictBadgeClass("PERFECT")).toBe("fit-perfect");
    expect(verdictBadgeClass("EXCELLENT")).toBe("fit-perfect");
    expect(verdictBadgeClass("GOOD")).toBe("fit-good");
    expect(verdictBadgeClass("USABLE")).toBe("fit-good");
    expect(verdictBadgeClass("TIGHT")).toBe("fit-tight");
    expect(verdictBadgeClass("PARTIAL_OFFLOAD")).toBe("fit-tight");
    expect(verdictBadgeClass("CPU_ONLY")).toBe("fit-bad");
    expect(verdictBadgeClass("IMPOSSIBLE")).toBe("fit-bad");
  });

  it("formats download ETAs cleanly", () => {
    expect(formatEta(null)).toBe("—");
    expect(formatEta(-5)).toBe("—");
    expect(formatEta(42)).toBe("42s");
    expect(formatEta(125)).toBe("2m 5s");
    expect(formatEta(3720)).toBe("1h 2m");
  });

  it("builds a stable runtime update signature independent of item order", () => {
    const a = {
      id: "llama.cpp",
      name: "llama.cpp",
      repo: "ggml-org/llama.cpp",
      installed: true,
      installed_version: "b13799",
      latest_version: "b13801",
      update_available: true,
      release_url: "https://github.com/ggml-org/llama.cpp/releases/tag/b13801",
      published_at: null,
    };
    const b = {
      id: "basalt",
      name: "Basalt-RTX40",
      repo: "FahadAlAlawi/Basalt-RTX40",
      installed: true,
      installed_version: "v0.3.19",
      latest_version: "v0.3.20",
      update_available: true,
      release_url: "https://github.com/FahadAlAlawi/Basalt-RTX40/releases/tag/Basalt-RTX40-v0.3.20",
      published_at: null,
    };
    expect(updateSignature([a, b])).toBe(updateSignature([b, a]));
    expect(updateSignature([a, b])).toBe("basalt:v0.3.19->v0.3.20|llama.cpp:b13799->b13801");
  });
});
