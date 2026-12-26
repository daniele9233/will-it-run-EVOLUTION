/** What Prism asks the person while the agent works: a permission, or a question of the model. */
import type { PendingApproval } from "./core";
import { t } from "./i18n";

export type ApprovalDecision = "approved" | "approved_session" | "approved_always" | "denied";

type Asked = Pick<PendingApproval, "tool" | "arguments" | "covers" | "remember" | "once_per_target" | "never_bypass">;

export interface Choice { decision: ApprovalDecision; label: string; look: "once" | "always" | "session" | "deny" }

/** The ways to answer, from the narrowest yes to the widest. */
export function choices(asked: Asked): Choice[] {
  const folder = /^(?:read|write):/.test(asked.covers ?? "");
  const always = !asked.remember ? "" : asked.covers === "web" ? t("Always allow the web")
    : folder ? t("Always in this folder") : asked.tool.startsWith("mcp__") ? t("Always this tool") : t("Always: {name}", { name: asked.remember });
  return [
    { decision: "approved", label: asked.covers || asked.once_per_target ? t("Only for this request") : t("Just this once"), look: "once" },
    ...(always ? [{ decision: "approved_always", label: always, look: "always" } as const] : []),
    ...(asked.never_bypass || asked.covers === "web" ? [] : [{ decision: "approved_session", label: t("Everything in this chat"), look: "session" } as const]),
    { decision: "denied", label: t("No"), look: "deny" },
  ];
}

/** What is about to be done, the way a person would write it. */
export function details({ tool, arguments: args }: Asked): string {
  const line = tool === "git" ? args.args && `git ${String(args.args)}` : tool === "run_python" ? args.code : args.command;
  if (typeof line === "string" && line) return line;
  const { path, content, ...rest } = args;
  if (typeof path === "string" && !Object.keys(rest).length) return typeof content === "string" ? `${path}\n\n${content}` : path;
  return JSON.stringify(args, null, 2);
}

export interface Question { question: string; options: string[]; multiple: boolean }

export function questionOf(asked: Asked | null | undefined): Question | null {
  if (asked?.tool !== "ask_user") return null;
  const { question, options, multiple } = asked.arguments;
  return { question: String(question ?? ""), options: Array.isArray(options) ? options.map(String) : [], multiple: multiple === true };
}

/** An answer such as "SQLite — one file": the choice, and why one would take it. */
export function answerParts(option: string): [string, string] {
  const at = option.indexOf(" — ");
  return at > 0 ? [option.slice(0, at), option.slice(at + 3)] : [option, ""];
}
