import { useEffect, useEffectEvent, useMemo, useRef, useState, type PointerEvent } from "react";
import { RotateCcw, SlidersHorizontal } from "lucide-react";
import { cameraFor, cap, createScene, isRose, N, two, type LiveBackboneDrive, type Show, type View } from "../lib/backbone";
import { chatWorking, formatContextLabel, type TokenEvent } from "../lib/chat";
import { t } from "../lib/i18n";
import { Lab, SaveImage } from "./Lab";
import type { PanelProps } from "./Terminal";
import "./prism.css";

const range = (n: number) => Array.from({ length: n }, (_, i) => i);
const layerName = (i: number) => (isRose(i) ? "QSA" : "GDN");
const value = (n: number) => "L" + two(n + 1);

function hashWord(text: string): number {
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619);
  return h >>> 0;
}

const stage = (seed: number, id: number) =>
  Array.from({ length: 8 }, (_, j) => (([1, 74, 185, 208, 37, 110, 162, 94][j] ?? 0) + id * 43 + (seed % 997) * 13) % 256);

const bandLevel = (i: number, seed: number, entropy: number, active: boolean) => {
  if (!active) return 0.14 + 0.16 * (0.5 + 0.5 * Math.sin(i * 0.45 + seed * 0.03));
  return 0.2 + 0.8 * Math.pow(0.5 + 0.5 * Math.sin(i * (1.1 + entropy) + Math.sin(i * 0.27 + seed * 0.19) * 3 + seed * 0.41), 0.45);
};

function BackboneInspector({
  id, seed, pick, opts, active, modelName, totalLayers, lastToken, recentTokens, decode,
}: {
  id: number;
  seed: number;
  pick: (n: number) => void;
  opts: Show;
  active: boolean;
  modelName: string;
  totalLayers: number;
  lastToken: TokenEvent | null;
  recentTokens: TokenEvent[];
  decode: number | null;
}) {
  const cells = stage(seed, id);
  const title = layerName(id);
  const entropy = lastToken?.entropy ?? 0.25;
  const mappedLayer = Math.min(totalLayers, Math.max(1, Math.round(((id + 1) / N) * totalLayers)));
  return <>
    <section className="detail">
      <div className="tiny pair">
        {t("Selected layer")}
        <em>{active ? t("Live") : modelName || t("Idle")}</em>
      </div>
      <div className="pair active-layer">
        <strong>{value(id)} · {title}</strong>
        <small>{two(mappedLayer)} / {totalLayers}</small>
      </div>
      <div className="pair tiny">
        {t("Signal")}
        <span>{decode != null ? `${decode.toFixed(1)} tok/s` : t("64 bands")}</span>
      </div>
      <div className="signal" aria-hidden>
        {range(64).map(i => (
          <i key={i} style={{
            height: (12 + 88 * bandLevel(i, seed, entropy, active || recentTokens.length > 0)) + "%",
            background: lastToken?.reasoning && i % 2 === 0
              ? "var(--pink)"
              : ["var(--pink)", "var(--green)", "var(--ink)"][(i * 11 + Math.ceil(i * 0.25) + seed) % 3],
          }}/>
        ))}
      </div>
    </section>
    <section className="spine">
      <div className="pair tiny">{t("Layer spine")}<em>{value(id)} · {title} ↗</em></div>
      <div className="ticks">{range(N).map(i =>
        <button key={i} type="button" aria-label={value(i)} title={value(i) + " · " + layerName(i)} onClick={() => pick(i)} className={isRose(i) ? "rose" : ""} aria-pressed={i === id}><i/></button>)}</div>
      <div className="pair tiny"><span>01</span>30 GDN · 10 QSA<span>40</span></div>
    </section>
    <section className="routes">
      <div className="pair tiny">{t("Light matrix")}<em>{lastToken ? `${Math.round(lastToken.prob * 100)}% · H=${entropy.toFixed(2)}` : "8 / 256"}</em></div>
      <div className="matrix-wrap">
        <svg viewBox="0 0 160 160" aria-hidden>{range(256).map(i => (
          <rect key={i} x={i % 16 * 10 + 1} y={Math.floor(i / 16) * 10 + 1} width={8} height={8} rx={1}
            fill={cells.includes(i) ? (lastToken?.reasoning ? "#ffaccd" : "#bbec8c") : "#515c49"}
            opacity={cells.includes(i) ? 1 : 0.45 + bandLevel(i, seed, entropy, active) * 0.28}/>
        ))}</svg>
        <div>{cells.map((i, n) => (
          <div key={n}>
            <span>{"E" + String(i).padStart(3, "0")}</span>
            <b><i style={{ width: Math.round(bandLevel(n * 7, seed, entropy, active || !!lastToken) * 72 + 12) + "%" }}/></b>
            <span>{two(Math.floor(i / 16))}·{two(i % 16)}</span>
          </div>
        ))}</div>
      </div>
    </section>
    <section className="trace-box">
      <div className="pair tiny">{t("Live token trace")}<em>{recentTokens.length ? `${recentTokens.length} tok` : t("Idle")}</em></div>
      <div className="bb-trace-list">
        {recentTokens.length
          ? [...recentTokens].reverse().slice(0, 10).map((tok, j) => (
            <div key={`${tok.id}-${j}`}>
              #{String(tok.id % 100000).padStart(5, "0")} <span>{JSON.stringify(tok.text.slice(0, 14))}</span>  {Math.round(tok.prob * 100)}%
            </div>
          ))
          : <p className="muted">{t("Write a message to drive the Backbone.")}</p>}
      </div>
      <div className="pair tiny bb-paths">{t("Paths")}<em><span className={opts.fibers ? "" : "muted"}>{t("Fibers")}</span> · <b className={opts.tree ? "" : "muted"}>{t("Tree")}</b></em></div>
    </section>
  </>;
}

export function Prism(w: PanelProps) {
  const { chat, draft } = w;
  const ref = useRef<HTMLCanvasElement>(null);
  const scene = useRef<ReturnType<typeof createScene> | null>(null);
  const drag = useRef<{ x: number; y: number; yaw: number; pitch: number; moved: boolean } | null>(null);
  const phaseRef = useRef(0);
  const typingRef = useRef(0);
  const lastEventCountRef = useRef(0);
  const prevDraftRef = useRef(draft);

  const [layer, pick] = useState(17);
  const [hover, touch] = useState<{ n: number; x: number; y: number } | null>(null);
  const [opts, setOpts] = useState<Show>({ fibers: true, tree: true, labels: true });
  const [view, setView] = useState<View>("iso");
  const [cam, move] = useState(cameraFor("iso"));
  const [adjust, setAdjust] = useState(false);
  const [energy, setEnergy] = useState(1);
  const [manual, setManual] = useState(false);
  const [renderTick, setRenderTick] = useState(0);

  const activeLayer = hover?.n ?? layer;
  const isRunning = chatWorking(chat.phase) || chat.phase === "starting" || chat.phase === "preparing";
  const events = chat.liveTrace.events;
  const lastToken = events.length ? events[events.length - 1]! : null;
  const totalLayers = chat.model?.layers ?? N;

  const lastTypedWord = useMemo(() => {
    const trimmed = draft.trim();
    if (!trimmed) return chat.liveTrace.prompt.split(/\s+/).at(-1) ?? "";
    return trimmed.split(/\s+/).at(-1) ?? "";
  }, [draft, chat.liveTrace.prompt]);

  const tokenSeed = lastToken ? lastToken.id : hashWord(draft || "prism");

  // React immediately whenever the user types in the shared LocalChat textarea!
  useEffect(() => {
    if (draft !== prevDraftRef.current) {
      prevDraftRef.current = draft;
      typingRef.current = 1;
      phaseRef.current = (phaseRef.current + 0.14) % 240;
      if (!manual && draft.trim()) {
        pick(cap(draft.length % 12, 0, 11));
      }
      setRenderTick(hashWord(draft));
    }
  }, [draft, manual]);

  // React deterministically to each real token streamed from the model!
  useEffect(() => {
    if (events.length !== lastEventCountRef.current) {
      const added = Math.max(1, events.length - lastEventCountRef.current);
      lastEventCountRef.current = events.length;
      const latest = events[events.length - 1];
      if (latest) {
        phaseRef.current = (phaseRef.current + added * (0.28 + latest.entropy * 0.85 + (1 - latest.prob) * 0.55)) % 240;
        if (!manual) {
          pick((events.length * 3 + (latest.id % 7)) % N);
        }
        setRenderTick(n => n + 1);
      }
    }
  }, [events, manual]);

  // Sweep layers during prefill
  useEffect(() => {
    const prefill = chat.metrics?.prefillProgress;
    if (isRunning && prefill != null && prefill > 0 && events.length === 0 && !manual) {
      pick(cap(Math.floor(prefill * (N - 1)), 0, N - 1));
    }
  }, [isRunning, chat.metrics?.prefillProgress, events.length, manual]);

  function viewpoint(v: View) { setView(v); move(cameraFor(v)); }

  function pointerDown(e: PointerEvent<HTMLCanvasElement>) {
    e.currentTarget.setPointerCapture(e.pointerId);
    drag.current = { x: e.clientX, y: e.clientY, yaw: cam.yaw, pitch: cam.pitch, moved: false };
    touch(null);
  }
  function pointerMove(e: PointerEvent<HTMLCanvasElement>) {
    const d = drag.current;
    if (d) {
      const dx = e.clientX - d.x, dy = e.clientY - d.y;
      if (Math.hypot(dx, dy) > 3) d.moved = true;
      if (d.moved) move(old => ({ ...old, yaw: cap(d.yaw + dx * 0.004, 0.02, 1.52), pitch: cap(d.pitch + dy * 0.004, -0.64, 1.12) }));
    } else if (!manual) {
      const { offsetX: x, offsetY: y } = e.nativeEvent;
      const n = scene.current?.pick(x, y) ?? -1;
      touch(n >= 0 ? { n, x, y } : null);
    }
  }
  function pointerUp(e: PointerEvent<HTMLCanvasElement>) {
    if (drag.current && !drag.current.moved) {
      const n = scene.current?.pick(e.nativeEvent.offsetX, e.nativeEvent.offsetY) ?? -1;
      if (n >= 0) { pick(n); setManual(true); }
    }
    drag.current = null;
  }

  const paint = useEffectEvent((delta: number) => {
    if (!scene.current) return;
    if (typingRef.current > 0 && delta > 0) {
      typingRef.current = Math.max(0, typingRef.current - delta * 1.8);
    }
    if (isRunning && delta > 0) {
      const decodeNorm = cap((chat.metrics?.decode ?? 45) / 120, 0.25, 1.4);
      phaseRef.current = (phaseRef.current + delta * (2.6 + decodeNorm * 4.2)) % 240;
    }
    const drive: LiveBackboneDrive = {
      active: isRunning,
      typing: typingRef.current,
      prefill: chat.metrics?.prefillProgress ?? 0,
      tokenId: tokenSeed,
      prob: lastToken?.prob ?? 0.78,
      entropy: lastToken?.entropy ?? (typingRef.current > 0 ? 0.35 : 0.2),
      reasoning: lastToken?.reasoning ?? false,
      decodeNorm: cap((chat.metrics?.decode ?? 45) / 120, 0, 1),
      tokenText: lastToken?.text ?? "",
      promptText: lastTypedWord,
      totalLayers,
    };
    scene.current.render(cam, opts, activeLayer, phaseRef.current, energy, drive);
  });

  useEffect(() => {
    const el = ref.current!;
    const graph = createScene(el);
    scene.current = graph;
    const watch = new ResizeObserver(([entry]) => {
      if (!entry) return;
      graph.resize(entry.contentRect.width, entry.contentRect.height);
      paint(0);
    });
    watch.observe(el);
    const zoom = (e: WheelEvent) => {
      if (e.ctrlKey || innerWidth < 740) return;
      e.preventDefault();
      move(c => ({ ...c, zoom: cap(c.zoom * Math.exp(e.deltaY * -0.001), 0.55, 1.85) }));
    };
    el.addEventListener("wheel", zoom, { passive: false });
    return () => { watch.disconnect(); el.removeEventListener("wheel", zoom); scene.current = null; };
  }, []);

  // Animate ONLY while real model is generating or typing impulse decays!
  useEffect(() => {
    let raf = 0, last = 0;
    function draw(now: number) {
      if (now - last > 28) {
        paint(last ? Math.min(0.1, (now - last) / 1000) : 0);
        last = now;
      }
      if (isRunning || typingRef.current > 0.01) {
        raf = requestAnimationFrame(draw);
      }
    }
    if (isRunning || typingRef.current > 0.01) {
      raf = requestAnimationFrame(draw);
    } else {
      paint(0);
    }
    return () => cancelAnimationFrame(raf);
  }, [isRunning, renderTick]);

  useEffect(() => { paint(0); }, [cam, opts, activeLayer, energy, lastToken]);

  const views: Record<View, string> = { iso: "Iso", axial: t("Axial"), open: t("Exploded") };
  const flags: Record<keyof Show, string> = { fibers: t("Fibers"), tree: t("Tree"), labels: t("Labels") };
  const stageStatus = `${chat.model?.name ?? "Prism"} · ${totalLayers}L · ${formatContextLabel(chat.contextUsage.limit)}`;

  const controls = <>
    <div className="stage-key"><span>GDN</span><span>QSA</span><span>{t("Active paths")}</span></div>
    <div className="stage-group">
      {(Object.keys(views) as View[]).map(v => <button key={v} type="button" onClick={() => viewpoint(v)} aria-pressed={v === view}>{views[v]}</button>)}
    </div>
    <div className="stage-group">
      {(Object.keys(flags) as (keyof Show)[]).map(key =>
        <button key={key} type="button" aria-pressed={opts[key]} onClick={() => setOpts({ ...opts, [key]: !opts[key] })}>{flags[key]}</button>)}
    </div>
    <div className="stage-end">
      <button type="button" aria-pressed={adjust} title={t("Adjust view")} onClick={() => setAdjust(!adjust)}><SlidersHorizontal/></button>
      <SaveImage canvas={ref} name="prism"/>
    </div>
  </>;

  const inspector = <BackboneInspector
    id={activeLayer} seed={tokenSeed} pick={n => { pick(n); setManual(true); }} opts={opts}
    active={isRunning} modelName={chat.model?.name ?? ""} totalLayers={totalLayers}
    lastToken={lastToken} recentTokens={events} decode={chat.metrics?.decode ?? null}
  />;

  return <Lab w={w} edition="Backbone" stageTitle="Backbone" stageStatus={stageStatus} withChat inspector={inspector} controls={controls}>
    <canvas ref={ref} aria-label={t("Interactive network. Drag to rotate and scroll to zoom.")} onPointerDown={pointerDown} onPointerMove={pointerMove} onPointerUp={pointerUp}
      onLostPointerCapture={() => { drag.current = null; }} onPointerLeave={() => { touch(null); }}/>
    <div className="stage-hud">
      <span><i className={isRunning ? "live-dot" : "idle-dot"}/><b>{isRunning ? t("Live") : t("Ready")}</b></span>
      <span>{value(activeLayer)} · {layerName(activeLayer)}</span>
      <span>{t("Tokens")}: <b>{chat.metrics?.tokens ?? events.length}</b></span>
      <span>{t("Speed")}: <b>{chat.metrics?.decode != null ? `${chat.metrics.decode.toFixed(1)} tok/s` : "—"}</b></span>
      {lastToken && <span>{JSON.stringify(lastToken.text.slice(0, 10))} <b>{Math.round(lastToken.prob * 100)}%</b></span>}
    </div>
    {hover && <div className="stage-bubble" style={{ left: "min(calc(100% - 13rem), " + (hover.x + 15) + "px)", top: hover.y + 16 }}>
      {value(activeLayer)} · {isRose(activeLayer) ? "QSA" : "Gated DeltaNet"}<small>{t("Click to select")}</small>
    </div>}
    {adjust && <div className="stage-adjust">
      <label>{t("Zoom")} <input type="range" min=".55" max="1.85" step=".01" value={cam.zoom} onChange={e => move({ ...cam, zoom: +e.target.value })}/></label>
      <label>{t("Brightness")} <input type="range" min=".25" max="1.4" step=".01" value={energy} onChange={e => setEnergy(+e.target.value)}/></label>
      <button type="button" onClick={() => { viewpoint("iso"); setEnergy(1); setAdjust(false); setManual(false); }}><RotateCcw/>{t("Reset view")}</button>
    </div>}
  </Lab>;
}
