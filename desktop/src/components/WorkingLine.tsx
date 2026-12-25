import { useEffect, useState } from "react";

import { duration, workingOn } from "../lib/activity";
import type { LocalChatState } from "../lib/chat";
import { t } from "../lib/i18n";
import "./working-line.css";

function useNow() {
  const [now, setNow] = useState(() => performance.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(performance.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  return now;
}

const Bars = () => <span className="chat-working-bars" aria-hidden="true"><i/><i/><i/></span>;

/** For the work that has its own words: moving bars, and how long it has been going on. Shown only while it works. */
export function WorkingNote({ label }: { label: string }) {
  const now = useNow();
  const [since] = useState(now);
  return <span className="chat-working">
    <Bars/><b role="status">{label}</b><small aria-hidden="true">{duration(now - since)}</small>
  </span>;
}

/** Always there while Prism works in the chat, for any prompt: what it is doing, for how long, and whether the model is still alive. */
export function WorkingLine({ chat }: { chat: LocalChatState }) {
  const now = useNow();
  const view = workingOn({
    phase: chat.phase, activity: chat.activity, tokens: chat.metrics?.tokens ?? null, decode: chat.metrics?.decode ?? null,
    startedAt: chat.startedAt, now,
  });
  if (!view) return null;
  return <div className={`chat-working${view.quiet ? " quiet" : ""}`}>
    <Bars/>
    <b role="status">{view.label}</b>
    <small aria-hidden="true">{view.facts.join(" · ")}</small>
    {view.quiet > 0 && <p role="alert">{t("No sign from the model for {n} s: checking whether it is alive.", { n: view.quiet })} {
      chat.external || chat.selectedCloudModel ? t("If it stays silent, Prism stops and tells you.") : t("If it is stuck, Prism starts it again by itself.")}</p>}
    {view.saved && <p>{view.saved}</p>}
    {chat.unheard > 0 && <p>{t("It reads your message at the next step.")}</p>}
  </div>;
}
