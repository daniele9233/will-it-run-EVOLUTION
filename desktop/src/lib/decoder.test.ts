import { describe, expect, it } from "vitest";
import { simulate, type Trace } from "./decoder";

const suffix = (trace: Trace) => trace.steps.map(step => step.chosen.text).join("");

const prompts = [
  ["Il cielo è", "it"],
  ["La capitale d’Italia è", "it"],
  ["Nel silenzio della notte", "it"],
  ["The sky is", "en"],
  ["The capital of Italy is", "en"],
  ["In the silence of the night", "en"],
  ["Riassumi", "it"],
  ["Summarize:", "en"],
  ["def somma(a, b):", "it"],
  ["JavaScript", "en"],
  ["Un nuovo progetto!", "it"],
  ["Where next?", "en"],
] as const;

describe("illustrative decoder", () => {
  it("preserves spaces, combining marks, punctuation and composed emoji", () => {
    const prompt = " \tL’estate e\u0300 qui, 👩🏽‍💻!  \n";
    const { input } = simulate(prompt, "it");
    expect(input.map(x => x.text).join("")).toBe(prompt);
    expect(input.some(x => x.text.trim() === "👩🏽‍💻")).toBe(true);
    expect(simulate("", "en").input).toEqual([]);
  });

  it("gives identical tokens identical codes and bounded vectors across runs", () => {
    const trace = simulate("Il cielo è", "it");
    expect(trace).toEqual(simulate("Il cielo è", "it"));
    const output = trace.steps[0]!.chosen;
    const appended = simulate("Il cielo è blu", "it").input.at(-1);
    expect(appended).toEqual(output);
    expect(output.vector).toHaveLength(8);
    expect(output.vector.every(x => Number.isFinite(x) && Math.abs(x) <= 1)).toBe(true);
    expect(new Set(trace.input.map(x => x.id))).toHaveLength(trace.input.length);
  });

  it("produces the selected examples and changes the fallback with the prompt", () => {
    expect(suffix(simulate("Il cielo è", "it"))).toBe(" blu sopra le montagne innevate.");
    expect(suffix(simulate("Il cielo è ", "it"))).toBe("blu sopra le montagne innevate.");
    expect(suffix(simulate("The sky is", "it"))).toBe(" blue above the snowy mountains.");
    expect(suffix(simulate("La capitale d'Italia è", "it"))).toBe(" Roma, la città eterna.");
    expect(suffix(simulate("def somma(a, b):", "it"))).toBe("\n    return a + b\n");
    expect(suffix(simulate("Ciao", "it"))).not.toEqual(suffix(simulate("Buongiorno", "it")));
  });

  it("keeps the previous steps when choosing a different branch", () => {
    const prompt = "Il cielo è";
    const base = simulate(prompt, "it");
    const alt = simulate(prompt, "it", [" blu", " sopra", " la"]);
    expect(alt.steps.slice(0, 2)).toEqual(base.steps.slice(0, 2));
    expect(alt.steps[2]!.chosen.text).toBe(" la");
    expect(alt.steps[3]!.chosen).not.toEqual(base.steps[3]!.chosen);
    expect(simulate(prompt, "it", ["unknown"])).toEqual(base);
  });

  it.each(prompts)("ranks four normalized alternatives at each step of %s", (prompt, lang) => {
    const { steps } = simulate(prompt, lang);
    expect(steps.length).toBeGreaterThanOrEqual(5);
    expect(steps.length).toBeLessThanOrEqual(12);
    const prefix: string[] = [];
    for (const [i, step] of steps.entries()) {
      const { candidates, chosen } = step;
      expect(candidates).toHaveLength(4);
      expect(new Set(candidates.map(c => c.token.text))).toHaveLength(4);
      expect(chosen).toEqual(candidates[0]!.token);
      const scores = candidates.map(c => c.probability);
      expect(scores.reduce((sum, p) => sum + p, 0)).toBeCloseTo(1);
      expect(scores.every(p => p > 0 && p < 1)).toBe(true);
      expect(scores).toEqual([...scores].sort((a, b) => b - a));
      for (const { token } of candidates) {
        const branch = simulate(prompt, lang, [...prefix, token.text]);
        expect(branch.steps[i]!.chosen).toEqual(token);
      }
      prefix.push(chosen.text);
    }
  });
});