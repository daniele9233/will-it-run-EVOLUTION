import { describe, expect, it } from "vitest";

import cases from "./repetition-cases.json";
import { loopStart } from "./repetition";
import { MOST_LOOPS, joined, rescued, wantsRepetition, type Again, type Hear } from "./rescue";

interface Case { name: string; before: string; pieces: string[]; times?: number; order?: number[]; code?: boolean; loop: boolean }
const textOf = (one: Case) => one.before + (one.order ?? Array<number>(one.times ?? 1).fill(0))
  .map((which, n) => one.pieces[which]!.replaceAll("#", String(n + 1))).join("");

describe("repetition, with the same cases as the Python engine", () => {
  for (const one of cases as Case[]) {
    it(one.name, () => {
      const text = textOf(one);
      const keep = loopStart(text, one.code);
      expect(keep !== null).toBe(one.loop);
      if (keep === null) return;
      expect(keep).toBeGreaterThanOrEqual(one.before.length);
      expect(keep).toBeLessThan(text.length / 2);
    });
  }
});

/** A model that says each script in turn, the last one again and again, until somebody hangs up. */
function chat(scripts: ((hear: Hear) => void)[], options: Partial<Parameters<typeof rescued>[0]> = {}) {
  const asked: (Again | null)[] = [], shown: string[] = [], notes: string[] = [];
  let hungUp = false, times = 0;
  const work = rescued({
    send: async (again, hear) => {
      hungUp = false;
      asked.push(again);
      scripts[Math.min(times++, scripts.length - 1)]!((kind, piece) => { if (!hungUp) hear(kind, piece); });
      return !hungUp;
    },
    hangUp: () => { hungUp = true; },
    show: answer => shown.push(answer),
    note: why => notes.push(why),
    patient: false, canRestart: true, stopped: () => false,
    ...options,
  });
  return { work, asked, shown, notes, hungUp: () => hungUp };
}
const endless = (kind: "text" | "thought", piece: string) => (hear: Hear) => { for (let n = 0; n < 4000; n++) hear(kind, piece); };

it("keeps the whole sentence that was repeated", () => {
  expect(loopStart("Ecco. " + "Riprovo ancora una volta. ".repeat(40))).toBe("Ecco. Riprovo ancora una volta.".length);
});

describe("an answer without tools", () => {
  it("is left alone when all goes well", async () => {
    const { work, asked } = chat([hear => { hear("thought", "Vediamo."); hear("text", "Ciao, "); hear("text", "eccomi."); }]);
    expect(await work).toEqual({ complete: true, answer: "Ciao, eccomi.", loops: 0 });
    expect(asked).toEqual([null]);
  });

  it("is cut when it repeats itself, and goes on", async () => {
    const { work, asked, notes } = chat([
      hear => { hear("text", "Il file ha tre errori. "); endless("text", "Bisogna controllare di nuovo il file. ")(hear); },
      hear => hear("text", "Li ho corretti."),
    ]);
    const { answer, loops } = await work;
    expect(answer.match(/Bisogna controllare/g)).toHaveLength(1);
    expect(answer.startsWith("Il file ha tre errori.") && answer.endsWith("Li ho corretti.")).toBe(true);
    expect(loops).toBe(1);
    expect(asked[1]).toMatchObject({ vary: true, think: true });
    expect(asked[1]!.kept).toContain("Bisogna controllare");
    expect(asked[1]!.ask).toContain("ripet");
    expect(notes).toEqual(["loop"]);
  });

  it("is stopped when it only repeats itself", async () => {
    const { work, asked } = chat([endless("text", "ancora la stessa cosa ")]);
    const { answer, loops } = await work;
    expect(asked).toHaveLength(MOST_LOOPS + 1);
    expect(loops).toBe(MOST_LOOPS + 1);
    expect(answer.length).toBeLessThan(400);
  });

  it("stops thinking in circles and answers", async () => {
    const { work, asked } = chat([endless("thought", "Aspetta, forse no. Ricontrollo tutto. "), hear => hear("text", "Fa 4.")]);
    expect((await work).answer).toBe("Fa 4.");
    expect(asked[1]).toMatchObject({ think: false });
  });

  it("may repeat what the person asked to repeat", async () => {
    const { work, asked } = chat([hear => { for (let n = 0; n < 100; n++) hear("text", "Non devo parlare. "); }], { patient: wantsRepetition("Scrivi 100 volte: non devo parlare.") });
    expect((await work).answer.match(/parlare/g)).toHaveLength(100);
    expect(asked).toHaveLength(1);
  });

  it("starts a frozen or closed model again, once, and keeps what was written", async () => {
    const dies = (hear: Hear) => { hear("text", "Prima riga.\nSeconda ri"); throw new Error("model_stuck"); };
    const { work, asked, notes, shown } = chat([dies, hear => hear("text", "Seconda riga.\nFine.")]);
    expect((await work).answer).toBe("Prima riga.\nSeconda riga.\nFine.");
    expect(asked[1]).toMatchObject({ kept: "Prima riga.\n", vary: false });
    expect(notes).toEqual(["restart"]);
    expect(shown).toContain("Prima riga.\nSeconda ri");
    await expect(chat([dies]).work).rejects.toThrow("model_stuck");
    await expect(chat([dies], { canRestart: false }).work).rejects.toThrow("model_stuck");
  });

  it("asks the same question again when nothing was written yet", async () => {
    let times = 0;
    const { work, asked } = chat([hear => { if (!times++) throw "stream_closed"; hear("text", "Eccomi."); }]);
    expect((await work).answer).toBe("Eccomi.");
    expect(asked).toEqual([null, null]);
  });

  it("does not try again what cannot get better, nor what the person stopped", async () => {
    await expect(chat([() => { throw "vision_required"; }]).work).rejects.toBe("vision_required");
    const { work, asked } = chat([() => { throw "stream_closed"; }], { stopped: () => true });
    await expect(work).rejects.toBe("stream_closed");
    expect(asked).toHaveLength(1);
  });

  it("joins the parts without saying twice the line it starts from", () => {
    expect(joined("Uno.\nDue.\n", "Due.\nTre.")).toBe("Uno.\nDue.\nTre.");
    expect(joined("```js\nlet a;\n", "let b;\n```")).toBe("```js\nlet a;\nlet b;\n```");
    expect(joined("Una frase.", "Un'altra.")).toBe("Una frase.\n\nUn'altra.");
    expect(joined("", "Tutto.")).toBe("Tutto.");
  });
});
