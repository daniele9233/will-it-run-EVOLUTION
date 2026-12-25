import { getLang, t } from "./i18n";

/** The reason inside an answer of Prism's engine. */
function reasonOf(value: unknown): string {
  if (typeof value === "string") return value.trim();
  if (Array.isArray(value)) return value.map(item => {
    const place = Array.isArray(item?.loc) ? `${item.loc.join(".")}: ` : "";
    return place + reasonOf(item?.msg ?? item);
  }).filter(Boolean).join(" · ");
  if (value && typeof value === "object") {
    const { detail, error, message } = value as Record<string, unknown>;
    return reasonOf(detail ?? error ?? message);
  }
  return "";
}

/** What went wrong, in words the person can use. A sentence that is already clear stays as it is. */
export function readableError(raw: string): string {
  const text = raw.replace(/^(Error|TypeError): /, "").trim();
  const answer = /^Core HTTP (\d+)[^:]*: ([\s\S]*)$/.exec(text);
  if (answer) {
    let reason = "";
    try { reason = reasonOf(JSON.parse(answer[2]!)); } catch { /* not an answer of ours */ }
    return reason || t("Prism's internal engine ran into a problem ({code}). Try again: if it happens again, restart Prism.", { code: answer[1]! });
  }
  if (text.startsWith("engine_failed")) {
    return t("Prism's internal engine does not start. Restart Prism; if it happens again, the last line of its log is: {line}", { line: text.slice("engine_failed:".length).trim() || "—" });
  }
  if (text === "engine_unreachable") return t("Prism's internal engine is not answering. Try again in a few seconds: it restarts by itself.");
  if (text === "engine_timeout") return t("Prism's internal engine took too long. Try again.");
  if (/error sending request|connection (closed|reset|refused|error)|os error 10\d{3}|error decoding response body|operation timed out/i.test(text)) return t("The connection broke. Try again.");
  return text;
}

/** A failure of Prism's engine: it reads well wherever it is shown, and keeps the whole answer. */
export class CoreError extends Error {
  readonly raw: string;
  constructor(raw: string) {
    super(readableError(raw));
    this.name = "CoreError";
    this.raw = raw;
  }
  override toString() { return this.message; }
}

export interface EngineHealth {
  repairs?: { database: string; restored: boolean; copy_made_at: string | null }[];
  core_error?: string | null;
}

/** What the person has to know about how the engine started. Empty when all is well. */
export function engineNotice(health: EngineHealth): string {
  const day = (when: string | null) => when ? new Date(when).toLocaleDateString(getLang() === "it" ? "it-IT" : "en-GB", { day: "2-digit", month: "2-digit", year: "numeric" }) : "—";
  const lines = (health.repairs ?? []).map(({ database, restored, copy_made_at }) => {
    const memory = database === "memory";
    if (restored) return memory
      ? t("The memory was damaged: the copy of {day} is back in place. What came later is lost.", { day: day(copy_made_at) })
      : t("The store of models, measures and downloads was damaged: the copy of {day} is back in place. What came later is lost.", { day: day(copy_made_at) });
    return memory
      ? t("The memory was damaged and there was no copy: it starts again empty. The old file is kept.")
      : t("The store of models, measures and downloads was damaged and there was no copy: it starts again empty. The old file is kept.");
  });
  if (health.core_error) lines.push(t("A part of Prism did not start: models, downloads and tools do not work. Reason: {reason}", { reason: health.core_error }));
  return lines.join(" ");
}
