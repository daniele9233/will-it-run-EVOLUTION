import { describe, expect, it } from "vitest";
import { wantsBlenderTools, wantsComputerUseTools } from "./chat";
import { formatFocusLockLabel, isSingleShotOnly, parseDomainList } from "./computerUse";

describe("computerUse helpers", () => {
  it("normalizes and deduplicates domain allowlists", () => {
    expect(parseDomainList("localhost, https://127.0.0.1/test, *.Example.COM ; localhost")).toEqual([
      "localhost",
      "127.0.0.1",
      "example.com",
    ]);
    expect(parseDomainList("   ")).toEqual([]);
  });

  it("formats Focus Lock window labels cleanly", () => {
    expect(formatFocusLockLabel(null)).toBe("Nessun blocco finestra");
    expect(
      formatFocusLockLabel({
        hwnd: 123,
        pid: 456,
        title: "Blocco note - progetto.txt",
        process: "notepad",
        bbox: [0, 0, 800, 600],
      }),
    ).toBe("notepad · Blocco note - progetto.txt");
  });

  it("enforces single-shot approval UI when never_bypass is set", () => {
    expect(isSingleShotOnly({ risk: "high", never_bypass: true })).toBe(true);
    expect(isSingleShotOnly({ risk: "medium", never_bypass: false })).toBe(false);
    expect(isSingleShotOnly(null)).toBe(false);
  });

  it("routes always-active Computer Use and Blender tools automatically by intent", () => {
    expect(wantsComputerUseTools("Apri il sito https://example.com e fai uno screenshot")).toBe(true);
    expect(wantsComputerUseTools("Scrivi un documento enterprise su Rancher RKE2")).toBe(false);
    expect(wantsBlenderTools("Crea una scena 3D su Blender con materiale Cycles", false)).toBe(true);
    expect(wantsBlenderTools("Rendi la luce più calda", true)).toBe(true);
    expect(wantsBlenderTools("Spiega cos'è Let's Encrypt", false)).toBe(false);
  });
});
