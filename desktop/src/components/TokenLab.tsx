import { useEffect, useEffectEvent, useMemo, useRef, useState, type CSSProperties } from "react";
import { ArrowRight, BookOpen, Check } from "lucide-react";
import { getLang, t } from "../lib/i18n";
import { cap, two } from "../lib/backbone";
import { chatWorking, formatContextLabel, nativeChat, type TokenEvent } from "../lib/chat";
import { simulate, type Candidate, type Step, type Token } from "../lib/decoder";
import { createFlow, tokenLabel } from "../lib/flow";
import { Lab, SaveImage } from "./Lab";
import type { PanelProps } from "./Terminal";
import "./token.css";

function explanations() {
  return [
    [t("Tokens"), t("The tokenizer splits the prompt into pieces. Each piece gets an ID. A leading dot marks a space.")],
    [t("Embedding"), t("The ID points to a vector. Here we show eight numbers per token. Select a piece to compare its values.")],
    [t("Attention"), t("Each token can use earlier tokens. Attention weights how much they contribute to its representation at each layer.")],
    [t("Probability"), t("The last position gives a score for every possible next token. Softmax turns these scores into probabilities.")],
    [t("Choice"), t("Here the most likely token wins unless you pick another one. It joins the context and the cycle begins again.")],
  ] as const;
}

function vectorFromId(id: number): number[] {
  let state = (id ^ 2166136261) >>> 0;
  return Array.from({ length: 8 }, () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return ((state % 201) - 100) / 100;
  });
}

function tokenFromLive(id: number, text: string): Token {
  return { text: text || "·", id: id % 1000000, vector: vectorFromId(id) };
}

function stepFromLive(event: TokenEvent): Step {
  const chosen = tokenFromLive(event.id, event.text);
  const candidates: Candidate[] = event.candidates.length
    ? event.candidates.slice(0, 4).map((c, idx) => ({
      token: idx === 0 && c.id === event.id ? chosen : tokenFromLive(c.id, c.text),
      probability: cap(c.prob, 0.005, 1),
    }))
    : [{ token: chosen, probability: cap(event.prob, 0.01, 1) }];
  if (!candidates.some(c => c.token === chosen)) {
    candidates[0] = { token: chosen, probability: cap(event.prob, 0.01, 1) };
  }
  return { candidates, chosen };
}

export function TokenLab(w: PanelProps) {
  const { chat, draft } = w;
  const language = getLang();
  const [inspectIdx, setInspectIdx] = useState<number | null>(null);
  const [selectedStep, setSelectedStep] = useState<number | null>(null);
  const [learn, explain] = useState(false);

  const dialog = useRef<HTMLDialogElement>(null);
  const board = useRef<HTMLCanvasElement>(null);
  const player = useRef<ReturnType<typeof createFlow> | null>(null);
  const track = useRef<HTMLDivElement>(null);
  const pulseProgress = useRef(1);

  const isRunning = chatWorking(chat.phase) || chat.phase === "starting" || chat.phase === "preparing";
  const liveEvents = useMemo(
    () => chat.liveTrace.events.filter(ev => ev.text.length > 0 && !ev.text.startsWith("<|")),
    [chat.liveTrace.events],
  );
  const hasLiveData = nativeChat && (liveEvents.length > 0 || isRunning);

  const promptForDisplay = draft.trim()
    || chat.liveTrace.prompt
    || chat.messages.filter(m => m.role === "user").at(-1)?.content
    || (language === "it" ? "Scrivi un messaggio nella chat per vedere i token reali" : "Write a message in chat to inspect real tokens");

  const fallbackTrace = useMemo(() => simulate(promptForDisplay, language, []), [promptForDisplay, language]);
  const liveSteps = useMemo(() => liveEvents.map(stepFromLive), [liveEvents]);
  const activeSteps = hasLiveData ? liveSteps : fallbackTrace.steps;
  const promptTokens = fallbackTrace.input;

  const latestStepIdx = Math.max(0, activeSteps.length - 1);
  const shownStepIdx = hasLiveData
    ? (selectedStep != null && selectedStep < activeSteps.length ? selectedStep : latestStepIdx)
    : 0;

  const phase = useMemo(() => {
    if (hasLiveData) {
      if (isRunning && liveSteps.length === 0) {
        return chat.phase === "loading" || (chat.metrics?.prefillProgress ?? 0) > 0 ? 2 : 1;
      }
      if (isRunning) return 3 + (liveSteps.length % 2);
      return selectedStep != null ? 3 : 4;
    }
    return draft.trim().length > 0 ? 1 : 0;
  }, [hasLiveData, isRunning, liveSteps.length, chat.phase, chat.metrics?.prefillProgress, selectedStep, draft]);

  const shownStep: Step = activeSteps[shownStepIdx] ?? fallbackTrace.steps[0]!;
  const generatedTokens = useMemo(
    () => (hasLiveData ? liveSteps.slice(0, shownStepIdx + 1).map(s => s.chosen) : []),
    [hasLiveData, liveSteps, shownStepIdx],
  );
  const tokens = useMemo(() => [...promptTokens, ...generatedTokens], [promptTokens, generatedTokens]);
  const focus = cap(inspectIdx ?? tokens.length - 1, 0, Math.max(0, tokens.length - 1));
  const token = tokens[focus] ?? promptTokens[0]!;
  const phases = explanations();
  const explanation = phases[phase]!;
  const percent = (n: number) => Math.round(n * 100) + "%";

  useEffect(() => {
    if (hasLiveData && isRunning) {
      pulseProgress.current = 0;
      setSelectedStep(null);
      setInspectIdx(null);
    }
  }, [hasLiveData, isRunning, liveSteps.length]);

  const paint = useEffectEvent(() => {
    if (!tokens.length || !shownStep) return;
    const prog = isRunning && liveSteps.length === 0
      ? cap(chat.metrics?.prefillProgress ?? 0.35, 0.1, 0.99)
      : pulseProgress.current;
    player.current?.draw({ tokens, focus, step: shownStep, phase, progress: prog });
  });

  useEffect(() => {
    const canvas = board.current!;
    const scene = createFlow(canvas);
    player.current = scene;
    const watch = new ResizeObserver(([entry]) => {
      if (!entry) return;
      scene.size(entry.contentRect.width, entry.contentRect.height);
      paint();
    });
    watch.observe(canvas);
    return () => { watch.disconnect(); player.current = null; };
  }, []);

  useEffect(() => {
    if (!isRunning && pulseProgress.current >= 1) {
      paint();
      return;
    }
    let id = 0, last = 0;
    function frame(ms: number) {
      if (ms - last > 28) {
        const dt = last ? Math.min(0.1, (ms - last) / 1000) : 0;
        last = ms;
        pulseProgress.current = isRunning && liveSteps.length === 0
          ? (pulseProgress.current + dt * 0.8) % 1
          : Math.min(1, pulseProgress.current + dt * 3.2);
        paint();
      }
      if (isRunning || pulseProgress.current < 1) {
        id = requestAnimationFrame(frame);
      }
    }
    id = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(id);
  }, [isRunning, liveSteps.length, phase, focus, tokens, shownStep]);

  useEffect(() => { paint(); }, [tokens, focus, shownStep, phase]);

  useEffect(() => {
    const active = track.current?.querySelector<HTMLElement>('[aria-pressed="true"]');
    if (active && track.current) track.current.scrollLeft = active.offsetLeft - track.current.offsetWidth * 0.5 + active.offsetWidth * 0.5;
  }, [focus, tokens.length]);

  useEffect(() => { if (learn) dialog.current?.showModal(); }, [learn]);

  function inspectToken(i: number) {
    setInspectIdx(i);
    if (i >= promptTokens.length && hasLiveData) {
      setSelectedStep(i - promptTokens.length);
    }
    pulseProgress.current = 1;
  }

  function hover(x: number, y: number) { return player.current?.hit(x, y); }

  const inspector = <>
    <section className="lesson">
      <div className="pair tiny">{t("How it works")}<em>{two(phase + 1)} / 05</em></div>
      <h3>{isRunning ? t("Generating response…") : explanation[0]}</h3>
      <p>{explanation[1]}</p>
      <button type="button" className="lesson-more" onClick={() => explain(true)}><BookOpen/>{t("About the simulation")}</button>
    </section>
    <section className="token-inspector">
      <div className="pair tiny">{t("Selected token")}<em>{focus + 1} / {tokens.length}</em></div>
      <div className="token-meta"><b title={token.text}>{tokenLabel(token.text)}</b><span>ID {String(token.id).padStart(6, "0")}</span></div>
      <div className="vector-bars" aria-label={t("Vector")}>
        {token.vector.map((n, i) => <div key={i} style={{ "--ink-v": n < 0 ? "var(--pink)" : "var(--green)" } as CSSProperties}>
          <div><i style={{ height: Math.abs(n) * 50 + 1 + "%", bottom: n < 0 ? "auto" : "50%", top: n < 0 ? "50%" : "auto" }}/></div>
          <span>{n.toFixed(2)}</span>
        </div>)}
      </div>
    </section>
    <section className="candidates">
      <div className="pair tiny">{t("Next token")}<em>{hasLiveData ? t("Live") : t("Ready")}</em></div>
      {shownStep.candidates.map((c, ci) => <button key={`${c.token.id}-${ci}`} type="button" aria-pressed={c.token === shownStep.chosen}>
        <span>{tokenLabel(c.token.text)}</span>
        <b><i style={{ width: percent(c.probability) }}/></b>
        <span>{percent(c.probability)}</span>
        {shownStep.chosen === c.token ? <Check/> : <ArrowRight/>}
      </button>)}
      <p>{hasLiveData ? t("Real top-4 token probabilities streamed from the active model.") : t("Write a prompt to stream real tokens from the model.")}</p>
    </section>
  </>;

  const controls = <>
    <div className="flow-phases">{phases.map(([label], i) =>
      <button key={label} type="button" aria-pressed={phase === i}
        onClick={() => { if (hasLiveData && liveSteps.length) setSelectedStep(latestStepIdx); }}>
        <i>{two(i + 1)}</i>{label}
      </button>)}
    </div>
    <div className="stage-end">
      <button type="button" title={t("About the simulation")} onClick={() => explain(true)}><BookOpen/></button>
      <SaveImage canvas={board} name="llm"/>
    </div>
  </>;

  const stageStatus = `${chat.model?.name ?? t("Local chat")} · ${formatContextLabel(chat.contextUsage.limit)}`;

  return <Lab w={w} edition={t("Inside an LLM")} stageTitle={t("Inside an LLM")} stageStatus={stageStatus} withChat inspector={inspector} controls={controls}>
    <div className="stage-hud">
      <span><i className={isRunning ? "live-dot" : "idle-dot"}/><b>{hasLiveData ? t("Live") : t("Ready")}</b></span>
      <span>{t("Context")}: <b>{tokens.length} tok</b></span>
      <span>{t("Speed")}: <b>{chat.metrics?.decode != null ? `${chat.metrics.decode.toFixed(1)} tok/s` : "—"}</b></span>
      <span>{t("Phase")}: <b>{two(phase + 1)}/05</b></span>
    </div>
    <div className="flow-stage-body">
      <div className="flow-area">
        <canvas ref={board} aria-label={t("From tokens to the next prediction")}
          onPointerMove={e => { e.currentTarget.style.cursor = hover(e.nativeEvent.offsetX, e.nativeEvent.offsetY) ? "pointer" : "default"; }}
          onClick={e => {
            const hit = hover(e.nativeEvent.offsetX, e.nativeEvent.offsetY);
            if (hit?.kind === "token") inspectToken(hit.index);
          }}/>
      </div>
      <div className="token-track" ref={track}>
        {tokens.map((part, i) => <button key={`${part.id}-${i}`} type="button" aria-pressed={i === focus}
          className={i >= promptTokens.length ? "predicted" : ""} onClick={() => inspectToken(i)}>{tokenLabel(part.text)}</button>)}
        {isRunning && <span>▌</span>}
      </div>
    </div>
    <dialog className="lesson-dialog" ref={dialog} onClose={() => explain(false)} onClick={e => { if (e.target === dialog.current) dialog.current.close(); }}>
      <div>
        <h2>{t("About the simulation")}</h2>
        <p>{t("A real LLM learns from text. It uses its vocabulary, learned vectors and attention layers to estimate probabilities for the next token.")}</p>
        <p>{t("In Prism Desktop, this visualization connects directly to the active local model and renders its real streamed tokens and top-4 probabilities.")}</p>
        <p>{t("Choosing the highest probability is greedy decoding. Sampling can produce a different token. Try choosing one manually.")}</p>
        <button type="button" onClick={() => dialog.current?.close()}>{t("Close")}</button>
      </div>
    </dialog>
  </Lab>;
}
