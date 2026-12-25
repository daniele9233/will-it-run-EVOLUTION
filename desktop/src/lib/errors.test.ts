import { beforeEach, describe, expect, it, vi } from "vitest";

const invoke = vi.fn();
vi.mock("@tauri-apps/api/core", () => ({ invoke: (...args: unknown[]) => invoke(...args), isTauri: () => true }));

import { studioError } from "./cad3d";
import { readableText } from "./chat-attachments";
import { coreRequest } from "./core";
import { engineNotice, readableError } from "./errors";
import { setLang } from "./i18n";
import { formatStudio3DError } from "./studio3d";

vi.stubGlobal("document", { documentElement: {} });
beforeEach(() => setLang("it"));

describe("readableError", () => {
  it.each([
    ['Core HTTP 400 Bad Request: {"detail":"File non trovato: a.txt"}', "File non trovato: a.txt"],
    ['Core HTTP 422 Unprocessable Entity: {"detail":[{"loc":["body","name"],"msg":"Field required"}]}', "body.name: Field required"],
    ["Core HTTP 500 Internal Server Error: Internal Server Error", "Il motore interno di Prism ha avuto un problema (500). Riprova: se succede ancora, riavvia Prism."],
    ["error sending request for url (http://127.0.0.1:5000/v1/x)", "La connessione si è interrotta. Riprova."],
    ["engine_unreachable", "Il motore interno di Prism non risponde. Riprova tra qualche secondo: si riavvia da solo."],
    ["engine_timeout", "Il motore interno di Prism ci ha messo troppo tempo. Riprova."],
    ["engine_failed: ModuleNotFoundError: No module named 'x'", "Il motore interno di Prism non parte. Riavvia Prism; se succede ancora, l'ultima riga del suo registro è: ModuleNotFoundError: No module named 'x'"],
    ["Error: una frase già chiara", "una frase già chiara"],
    ["", ""],
  ])("%s", (raw, shown) => expect(readableError(raw)).toBe(shown));
});

describe("coreRequest", () => {
  const raw = 'Core HTTP 400 Bad Request: {"detail":{"stage":"mesh","error":"Forma aperta"}}';

  it("fails with the reason, also when it is turned into text", async () => {
    invoke.mockRejectedValueOnce(raw);
    const failure = await coreRequest("GET", "/v1/x").catch((error: unknown) => error);
    expect(String(failure)).toBe("Forma aperta");
    expect((failure as Error).message).toBe("Forma aperta");
    expect(studioError(failure)).toEqual({ stage: "mesh", error: "Forma aperta" });
    expect(formatStudio3DError(failure)).toBe("Forma aperta");
  });
});

describe("engineNotice", () => {
  it.each([
    [{ repairs: [] }, ""],
    [{ repairs: [{ database: "memory", restored: true, copy_made_at: "2026-12-24T10:00:00" }] }, "La memoria era rovinata: ho rimesso la copia del 24/12/2026. Quello che è venuto dopo è perso."],
    [{ repairs: [{ database: "prism_core", restored: false, copy_made_at: null }] }, "L'archivio di modelli, misure e download era rovinato e non c'era una copia: riparte vuoto. Il file vecchio è conservato."],
    [{ repairs: [], core_error: "ImportError: x" }, "Una parte di Prism non è partita: modelli, download e strumenti non funzionano. Motivo: ImportError: x"],
  ])("%j", (health, shown) => expect(engineNotice(health)).toBe(shown));
});

describe("readableText", () => {
  const bytes = (...values: number[]) => new Uint8Array(values);
  it.each([
    [bytes(0x63, 0x69, 0x74, 0x74, 0xe0, 0x20, 0x80), "città €"],
    [new TextEncoder().encode("città €"), "città €"],
    [bytes(0xef, 0xbb, 0xbf, 0x61), "a"],
    [bytes(0xff, 0xfe, 0x61, 0, 0xe0, 0), "aà"],
    [new TextEncoder().encode("così è").slice(0, -1), "così "],
    [new Uint8Array([...new TextEncoder().encode("è già così "), 0xff]), "è già così \ufffd"],
  ])("%j", (data, text) => expect(readableText(data)).toBe(text));
});
