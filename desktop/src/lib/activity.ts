/** What Prism is doing right now, in words. Every prompt has such a line, from Enter to the last word. */
import { getLang, t } from "./i18n";

export type Phase = "preparing" | "starting" | "loading" | "generating" | "stopping";

export interface Activity {
  /** "reading", "thinking", "writing", "calling" (it is writing an action) or "running" (the action is being done). */
  stage: string;
  tool: string;
  target: string;
  /** How much of the request it has read, from 0 to 1. */
  read: number | null;
  /** Seconds since the model's last sign of life. Null while it is not its turn. */
  quiet: number | null;
  /** When the last news came. */
  heardAt: number;
  steps: number;
  loops: number;
  restarts: number;
}

export const QUIET_AFTER = 10;

export const idle = (): Activity => ({ stage: "", tool: "", target: "", read: null, quiet: 0, heardAt: performance.now(), steps: 0, loops: 0, restarts: 0 });

export function duration(ms: number): string {
  const seconds = Math.max(0, Math.floor(ms / 1000)), minutes = Math.floor(seconds / 60);
  return minutes >= 60 ? `${Math.floor(minutes / 60)} h ${minutes % 60} min` : minutes ? `${minutes} min ${seconds % 60} s` : `${seconds} s`;
}

function action(tool: string, target: string): string {
  if (/^(?:write_file|export_)/.test(tool)) return t("Writing {name}", { name: target || t("a file") });
  if (tool === "edit_file" || tool === "restore_file") return t("Changing {name}", { name: target || t("a file") });
  if (tool === "delete_file") return t("Deleting {name}", { name: target || t("a file") });
  if (tool === "read_file") return t("Reading {name}", { name: target || t("a file") });
  if (/^(?:list_dir|grep|find_code)$/.test(tool)) return t("Looking through the project: {name}", { name: target || tool });
  if (tool === "powershell" || tool === "git") return t("Running {name}", { name: tool === "git" ? `git ${target}`.trim() : target || t("a command") });
  if (tool === "run_python") return t("Running a Python program");
  if (tool === "run_tests") return t("Running the tests");
  if (tool === "project_check") return t("Checking the project for errors ({name})", { name: target });
  if (tool === "todo") return t("Updating the list of things to do");
  if (tool === "web_search") return t("Searching the web: {name}", { name: target || "…" });
  if (tool === "web_fetch") return t("Reading the page {name}", { name: target || "…" });
  if (tool === "ask_user") return t("Preparing a question for you");
  if (tool === "use_skill") return t("Opening the guide {name}", { name: target || "…" });
  if (tool === "open_on_pc") return t("Opening {name}", { name: target || "…" });
  if (/^browser_/.test(tool)) return t("Using the browser: {name}", { name: target || tool });
  if (/^desktop_/.test(tool)) return t("Using the computer: {name}", { name: target || tool });
  if (/^(?:blender_|bob_|sculta_|photoreal_)/.test(tool)) return t("Working on the 3D scene");
  if (/^memory_/.test(tool)) return t("Using its memory");
  return t("Using {name}", { name: tool });
}

function label(phase: Phase, activity: Activity): string {
  if (phase === "preparing") return t("Preparing the request");
  if (phase === "starting") return t("Starting local chat…");
  if (phase === "loading") return t("Loading the model into memory");
  if (phase === "stopping") return t("Stopping…");
  if ((activity.stage === "calling" || activity.stage === "running") && activity.tool) return action(activity.tool, activity.target);
  if (activity.stage === "thinking") return t("Thinking it over");
  if (activity.stage === "writing") return t("Writing the answer");
  const read = activity.read !== null && activity.read < 1 ? `: ${Math.round(activity.read * 100)}%` : "";
  return (activity.steps ? t("Choosing the next step") : t("Reading the request")) + read;
}

/** What the model was saved from, for the line while it works and for the answer that remains. */
export function savedFrom({ loops, restarts }: Pick<Activity, "loops" | "restarts">): string {
  return restarts ? t("The model was stuck or closed: it has been started again.") : loops ? t("The model was repeating itself: put back on track.") : "";
}

export interface WorkingView { label: string; facts: string[]; quiet: number; saved: string }

export function workingOn({ phase, activity, tokens, decode, startedAt, now }: {
  phase: Phase | null; activity: Activity; tokens: number | null; decode: number | null; startedAt: number; now: number;
}): WorkingView | null {
  if (!phase) return null;
  const quiet = phase === "generating" ? Math.floor((activity.quiet ?? 0) + Math.max(0, now - activity.heardAt) / 1000) : 0;
  return {
    label: label(phase, activity),
    facts: [
      duration(now - startedAt),
      activity.steps ? t("step {n}", { n: activity.steps + 1 }) : "",
      tokens ? t("{n} tokens", { n: tokens }) : "",
      tokens && decode ? `${decode.toLocaleString(getLang(), { maximumFractionDigits: 1 })} tok/s` : "",
    ].filter(Boolean),
    quiet: quiet >= QUIET_AFTER ? quiet : 0,
    saved: savedFrom(activity),
  };
}
