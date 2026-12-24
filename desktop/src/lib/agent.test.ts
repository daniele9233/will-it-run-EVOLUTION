import { describe, expect, it } from "vitest";
import { grantedContext, managedAgentSpec, supportsAgentReasoning, wantsProjectImages } from "./chat";

const base = { modelId: "m.gguf", modelsDir: "models", ctxSize: 32768 };

describe("local agent settings", () => {
  it("sends the reasoning choice to llama.cpp models", () => {
    expect(managedAgentSpec({ ...base, backend: "llama.cpp", reasoning: true })).toEqual({
      mode: "managed", model_id: "m.gguf", models_dir: "models", ctx_size: 32768,
      native_timings: true, enable_thinking: true,
    });
    expect(managedAgentSpec({ ...base, backend: "llama.cpp", reasoning: false }).enable_thinking).toBe(false);
  });

  it("does not promise reasoning on engines that ignore the setting", () => {
    expect(managedAgentSpec({ ...base, backend: "qwen4_fast", reasoning: true }).enable_thinking).toBe(false);
    expect(supportsAgentReasoning("llama.cpp", false, false)).toBe(true);
    expect(supportsAgentReasoning("strata", false, false)).toBe(false);
    expect(supportsAgentReasoning("llama.cpp", true, false)).toBe(false);
    expect(supportsAgentReasoning("llama.cpp", false, true)).toBe(false);
  });
});

describe("images inside the project folder", () => {
  it.each([
    "Guarda la foto dello scontrino in scansioni/scontrino.png",
    "rinomina le immagini in base a cosa mostrano",
    "La pagina deve essere uguale alla schermata",
    "Compare mockup.JPG with the page",
    "what is in these screenshots?",
  ])("starts the model with its vision part: %s", message => {
    expect(wantsProjectImages(message)).toBe(true);
  });

  it.each([
    "Correggi il bug in app.py", "Fai passare i test", "Usa un linguaggio immaginifico", "fotovoltaico: calcola il costo",
  ])("keeps the lighter model for text work: %s", message => {
    expect(wantsProjectImages(message)).toBe(false);
  });
});

describe("context really granted by the local model", () => {
  const status = { loaded: true, model: "qwen-00001-of-00002", ctxSize: 16384, requestedCtx: 65536, idleSeconds: 0, idleUnloadMinutes: 10 };
  const id = "vendor\\pack/qwen-00001-of-00002.gguf";

  it("shows the smaller window the running model has", () => {
    expect(grantedContext(status, 65536, id)).toBe(16384);
    expect(grantedContext({ ...status, ctxSize: 65536 }, 65536, id)).toBe(65536);
  });

  it("ignores a runtime that will be reloaded or belongs to another model", () => {
    expect(grantedContext(status, 131072, id)).toBe(131072);
    expect(grantedContext(status, 65536, "vendor/other.gguf")).toBe(65536);
    expect(grantedContext({ ...status, loaded: false }, 65536, id)).toBe(65536);
    expect(grantedContext({ ...status, ctxSize: null }, 65536, id)).toBe(65536);
    expect(grantedContext(status, 65536, undefined)).toBe(65536);
  });
});
