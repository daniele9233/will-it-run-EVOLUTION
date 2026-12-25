/** An answer without tools, looked after while it arrives: cut when it only repeats itself, started again when the model closes or freezes. */
import { Repetition } from "./repetition";

export const MOST_LOOPS = 2; // times it is put back on track in one request

/** How to go on: what is already written, what to say to the model, and how it must answer now. */
export interface Again { kept: string; ask: string; vary: boolean; think: boolean }
export type Hear = (kind: "text" | "thought", piece: string) => void;

export function wantsRepetition(request: string): boolean {
  return /(?<![\p{L}\d])(?:ripet\p{L}+|repeat\p{L}*|(?:\d+|cento|mille|dieci|venti|cinquanta)\s+(?:volte|times))(?![\p{L}\d])/iu.test(request);
}

/** Put together an answer that came in parts, without the lines the model repeats to pick up the thread. */
export function joined(before: string, after: string): string {
  if (!before) return after;
  if (!after.trim()) return before;
  const old = before.trimEnd().split("\n").map(line => line.trim());
  let fresh = after.replace(/^\s*\n/, "").split("\n");
  for (let count = Math.min(old.length, fresh.length, 60); count > 0; count--) {
    const lines = fresh.slice(0, count).map(line => line.trim());
    if (lines.some(line => /[\p{L}\d]{2}/u.test(line)) && lines.join("\n") === old.slice(-count).join("\n")) {
      fresh = fresh.slice(count);
      break;
    }
  }
  if (!fresh.length) return before;
  const seam = before.endsWith("\n") ? "" : before.split("```").length % 2 === 0 ? "\n" : "\n\n";
  return before + seam + fresh.join("\n");
}

const broken = (failure: unknown) => /^(?:model_stuck|stream_closed)$/.test(failure instanceof Error ? failure.message : String(failure));

export async function rescued({ send, hangUp, show, note, patient, canRestart, stopped }: {
  /** One request to the model. False when somebody hung up. */
  send: (again: Again | null, hear: Hear) => Promise<boolean>;
  hangUp: () => void;
  show: (answer: string) => void;
  note: (why: "loop" | "restart") => void;
  /** The person asked for repetition. */
  patient: boolean;
  canRestart: boolean;
  stopped: () => boolean;
}): Promise<{ complete: boolean; answer: string; loops: number }> {
  let before = "", loops = 0, restarted = false;
  let again: Again | null = null;
  for (;;) {
    const words = new Repetition(patient), thoughts = new Repetition();
    let caught: "text" | "thought" | null = null, kept = "", over = false;
    const hear: Hear = (kind, piece) => {
      if (over || caught || stopped()) return;
      const found = (kind === "text" ? words : thoughts).add(piece);
      if (kind === "text" && found === null) show(joined(before, words.text));
      if (found === null) return;
      caught = kind;
      kept = found;
      hangUp();
    };
    let complete: boolean;
    try {
      complete = await send(again, hear);
    } catch (failure) {
      if (!broken(failure) || restarted || !canRestart || stopped()) throw failure;
      restarted = over = true;
      note("restart");
      const whole = words.text.slice(0, words.text.lastIndexOf("\n") + 1);
      before = joined(before, whole);
      show(before);
      if (before) {
        again = {
          kept: before, vary: false, think: true,
          ask: "[PRISM] La risposta si è interrotta. Scrivi solo il seguito, dalla riga successiva fino alla fine, senza ripetere il testo già scritto e senza introduzioni.",
        };
      }
      continue;
    }
    if (!caught || stopped()) return { complete, answer: joined(before, words.text), loops };
    loops++;
    note("loop");
    if (caught === "text") before = joined(before, kept.split("<think>")[0]!.trimEnd());
    show(before);
    if (loops > MOST_LOOPS) return { complete: true, answer: before, loops };
    again = caught === "text" ? {
      kept: before || "(risposta interrotta)", vary: true, think: true,
      ask: "[PRISM] Ti stavi ripetendo: ho tolto le ripetizioni. Vai avanti da dove il testo smette, senza ripetere ciò che c'è già, e arriva alla fine.",
    } : {
      kept: before || "Stavo ragionando in tondo.", vary: true, think: false,
      ask: "[PRISM] Il ragionamento si ripeteva: ti ho fermato. Basta ragionare: rispondi adesso.",
    };
  }
}
