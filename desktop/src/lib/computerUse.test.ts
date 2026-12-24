import { describe, expect, it } from "vitest";
import { wantsBlenderTools, wantsComputerUseTools } from "./chat";
import { approvalScope, formatFocusLockLabel, isSingleShotOnly, parseDomainList } from "./computerUse";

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
    // a site approved once is covered for the rest of the request, but it never becomes trusted for the session
    expect(approvalScope({ risk: "high", never_bypass: true, once_per_target: true })).toBe("RICHIESTA");
    expect(approvalScope({ risk: "high", never_bypass: true })).toBe("SINGLE-SHOT");
    expect(approvalScope({ risk: "medium", once_per_target: true })).toBe("");
  });

  it("routes always-active Computer Use and Blender tools automatically by intent", () => {
    expect(wantsComputerUseTools("Apri il sito https://example.com e fai uno screenshot")).toBe(true);
    expect(wantsComputerUseTools("Scrivi un documento enterprise su Rancher RKE2")).toBe(false);
    for (const request of [
      "vai sul browser e cerca tutti i voli per la Grecia fra 1 settimana i più economici",
      "cerca online il prezzo della RTX 5090", "Cerca sul web le novità di Python 3.14", "cerca su Google voli Milano Atene",
      "vai su www.trenitalia.com e guarda gli orari", "trova i voli più economici per Atene", "open the browser and check the news",
    ]) expect(wantsComputerUseTools(request), request).toBe(true);
    for (const request of [
      "crea un gioco per browser in un file index.html", "Correggi il web server in server.py", "clona https://github.com/a/b",
      "cerca nel codice dove si apre la connessione", "scrivi una pagina web per il mio ristorante", "aggiungi il supporto ai browser vecchi",
    ]) expect(wantsComputerUseTools(request), request).toBe(false);
    expect(wantsBlenderTools("Crea una scena 3D su Blender con materiale Cycles", false)).toBe(true);
    expect(wantsBlenderTools("Rendi la luce più calda", true)).toBe(true);
    expect(wantsBlenderTools("Spiega cos'è Let's Encrypt", false)).toBe(false);
  });
});
