import { useEffect, useMemo, useRef, useState, type CSSProperties, type PointerEvent } from "react";
import { ArrowUpRight, Crosshair, Focus, Minus, Pause, Play, Plus, RotateCcw, Route, Search, X } from "lucide-react";
import { createAtlas, shortestPath, type Atlas, type Vertex } from "../lib/atlas";
import { createMap, type GraphView } from "../lib/constellation";
import { t } from "../lib/i18n";
import { graphEventToAtlas, projectName, relationLabel, type ConvertedMemoryGraph } from "../lib/memory";
import { nativeChat } from "../lib/chat";
import { Lab, SaveImage } from "./Lab";
import type { PanelProps } from "./Terminal";
import "./graph.css";

type Drag = { x: number; y: number; id: number; moved: boolean };
const colorVar = (ink: string) => ({ "--tone": ink } as CSSProperties);

/** In the app: the real links of the project. In the web preview, which has no memory: a sample. */
export function GraphLab(w: PanelProps) {
  const refresh = w.chat.refreshMemoryState;
  const event = w.chat.liveGraphEvent;
  useEffect(() => { void refresh(); }, [refresh]);
  const converted = useMemo(() => event ? graphEventToAtlas(event) : null, [event]);
  const sample = useMemo(() => nativeChat ? null : createAtlas(), []);
  const data = converted?.atlas ?? sample;
  if (data) return <GraphMap key={w.chat.graphProjectKey} w={w} data={data} converted={converted}/>;
  return <Lab w={w} edition={t("Graph")} stageTitle={t("Project graph")} controls={null} inspector={<section>
    <p>{t("Prism draws this map by itself: it links what you decide in chat with the files of the project.")}</p>
    <button type="button" className="green" onClick={() => w.go("chat")}>{t("Open chat")} <ArrowUpRight/></button>
  </section>}>
    <p className="graph-empty">{t("Nothing to show yet. Open a project folder in chat and its map appears here.")}</p>
  </Lab>;
}

function GraphMap({ w, data, converted }: { w: PanelProps; data: Atlas; converted: ConvertedMemoryGraph | null }) {
  const memoryOverlay = converted?.overlay ?? null;
  const { groups, nodes, edges } = data;

  const canvas = useRef<HTMLCanvasElement>(null);
  const engine = useRef<ReturnType<typeof createMap> | null>(null);
  const pointer = useRef<Drag | null>(null);
  const [zoom, setZoom] = useState(1);
  // Kept by entity, so the same dot stays selected when the map is refreshed.
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const select = (index: number) => setSelectedId(converted ? converted.nodeByIdx[index]!.id : index);
  const [hover, point] = useState(-1);
  const [query, filter] = useState("");
  const [hidden, hide] = useState<Set<number>>(() => new Set());
  const [labels, setLabels] = useState(true);
  const [links, setLinks] = useState(true);
  const [focus, setFocus] = useState(false);
  const [origin, mark] = useState<number | null>(null);
  const [destination, end] = useState<number | null>(null);
  const [limit, more] = useState(6);
  const clock = useRef(0);

  const safeSelected = (converted ? converted.idxByEntityId.get(selectedId ?? NaN) : selectedId) ?? 0;
  const safeHover = hover >= 0 && hover < nodes.length ? hover : -1;

  const stats = useMemo(() => groups.map((_, g) => nodes.filter(n => n.group === g).length), [groups, nodes]);
  const shown = useMemo(() => nodes.filter(n => !hidden.has(n.group)), [hidden, nodes]);
  const chosen = nodes[safeSelected]!;
  const chosenMeta = converted?.nodeByIdx[safeSelected] ?? null;
  const related = chosen.neighbors.filter(id => !hidden.has(nodes[id]!.group));
  const chosenRelations = useMemo(() => {
    if (!converted || !chosenMeta) return [];
    return converted.edgesByIdx.filter(
      e => e.source_id === chosenMeta.id || e.target_id === chosenMeta.id,
    );
  }, [converted, chosenMeta]);

  const result = useMemo(() => {
    const key = query.toLowerCase().trim();
    if (!key) return null;
    return shown.filter(n => {
      const meta = converted?.nodeByIdx[n.id];
      const aliasHit = !!meta && [meta.canonical_name, meta.summary, ...meta.aliases].some(a => a.toLowerCase().includes(key));
      return n.label.toLowerCase().includes(key) || groups[n.group]!.label.toLowerCase().includes(key) || aliasHit;
    })
      .sort((a, b) => Number(b.label.toLowerCase().startsWith(key)) - Number(a.label.toLowerCase().startsWith(key)) || a.level - b.level);
  }, [query, shown, groups, converted]);

  const path = useMemo(() => origin !== null && destination !== null && origin < nodes.length && destination < nodes.length
    ? shortestPath(data, origin, destination, hidden) : [], [data, origin, destination, hidden, nodes.length]);
  const visible = useMemo(() => {
    const allowed = focus ? new Set([safeSelected, ...chosen.neighbors]) : null;
    return new Set(shown.filter(n => !allowed || allowed.has(n.id)).map(n => n.id));
  }, [shown, focus, chosen, safeSelected]);
  const edgeCount = useMemo(() => edges.filter(([a, b]) => visible.has(a) && visible.has(b)).length, [edges, visible]);
  const view: GraphView = useMemo(() => ({
    selected: safeSelected,
    hover: safeHover,
    visible,
    labels,
    edges: links,
    path,
    matches: result ? new Set(result.map(n => n.id)) : null,
    memory: memoryOverlay,
  }), [safeSelected, safeHover, visible, labels, links, path, result, memoryOverlay]);
  const current = useRef(view);

  useEffect(() => {
    const el = canvas.current!;
    const graph = createMap(el, data);
    engine.current = graph;
    const watch = new ResizeObserver(([entry]) => {
      if (!entry) return;
      graph.size(entry.contentRect.width, entry.contentRect.height);
      graph.render(current.current, clock.current);
    });
    function wheel(e: WheelEvent) {
      if (e.ctrlKey || innerWidth < 740) return;
      e.preventDefault();
      setZoom(graph.magnify(graph.zoom() * Math.exp(-e.deltaY * 0.0015), e.offsetX, e.offsetY));
      graph.render(current.current, clock.current);
    }
    watch.observe(el);
    el.addEventListener("wheel", wheel, { passive: false });
    return () => { watch.disconnect(); el.removeEventListener("wheel", wheel); engine.current = null; };
  }, [data]);

  useEffect(() => {
    current.current = view;
    engine.current?.render(view, clock.current);
  }, [view, zoom]);

  useEffect(() => {
    const graph = engine.current;
    if (focus && graph) {
      setZoom(graph.frame(visible));
      graph.render(current.current, clock.current);
    }
  }, [focus, visible]);

  useEffect(() => {
    if (!w.playing) return;
    let id = 0, last = 0;
    function frame(ms: number) {
      if (ms - last > 31) {
        clock.current += last ? Math.min(0.1, (ms - last) / 1000) : 0;
        engine.current?.render(current.current, clock.current);
        last = ms;
      }
      id = requestAnimationFrame(frame);
    }
    id = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(id);
  }, [w.playing]);

  function recenter(id: number, z = Math.max(1.75, zoom)) {
    engine.current?.center(id, z);
    setZoom(z);
    engine.current?.render(current.current, clock.current);
  }
  function changeZoom(multiplier: number) {
    const graph = engine.current;
    if (graph) setZoom(graph.magnify(graph.zoom() * multiplier));
  }
  function fit() {
    engine.current?.reset(); setZoom(1);
    engine.current?.render(current.current, clock.current);
  }
  function reset() {
    engine.current?.reset(true); setZoom(1); select(0); mark(null); end(null); filter(""); point(-1);
    hide(new Set()); setFocus(false); setLinks(true); setLabels(true); more(6);
  }
  function pick(id: number, move = false) {
    if (id < 0 || id >= nodes.length) return;
    select(id); filter(""); point(-1); more(6);
    if (origin !== null && destination === null) {
      end(id); fit();
    } else {
      mark(null); end(null);
      if (move && !focus) recenter(id);
    }
  }
  function startPath() {
    if (origin !== null) { mark(null); end(null); return; }
    setFocus(false); mark(safeSelected); filter(""); fit();
  }
  function toggleGroup(group: number) {
    const next = new Set(hidden);
    if (next.has(group)) next.delete(group); else next.add(group);
    if (next.size === groups.length) return;
    if (next.has(chosen.group)) select(nodes.find(n => !next.has(n.group))!.id);
    if (next.has(chosen.group) || focus) fit();
    hide(next); mark(null); end(null); more(6); setFocus(false); point(-1);
  }
  function handleDown(e: PointerEvent<HTMLCanvasElement>) {
    const { offsetX: x, offsetY: y } = e.nativeEvent;
    const id = engine.current!.hit({ x, y }, visible);
    pointer.current = { x, y, id, moved: false };
    e.currentTarget.setPointerCapture(e.pointerId);
  }
  function handleMove(e: PointerEvent<HTMLCanvasElement>) {
    const { offsetX: x, offsetY: y } = e.nativeEvent;
    const drag = pointer.current;
    const map = engine.current!;
    if (!drag) {
      const id = map.hit({ x, y }, visible); point(id);
      e.currentTarget.style.cursor = id >= 0 ? "pointer" : "grab";
      return;
    }
    const dx = x - drag.x, dy = y - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < 3) return;
    drag.moved = true; drag.x = x; drag.y = y;
    if (drag.id >= 0) map.drag(drag.id, dx, dy); else map.pan(dx, dy);
    map.render(view, clock.current);
  }
  function handleUp() {
    const d = pointer.current;
    if (d && !d.moved) pick(d.id);
    pointer.current = null;
  }
  function item(n: Vertex) {
    return <button key={n.id} type="button" style={colorVar(groups[n.group]!.color)} onClick={() => pick(n.id, true)}
      onMouseEnter={() => point(n.id)} onMouseLeave={() => point(-1)}>
      <i/><span>{n.label}</span><small>{n.neighbors.length}</small>
    </button>;
  }

  const tone = groups[chosen.group]!;
  const isCode = !!chosenMeta?.area;
  const usedNow = memoryOverlay ? memoryOverlay.anchors.size + memoryOverlay.retrieved.size : 0;
  const title = converted ? projectName(w.chat.graphProjectKey) || t("Chat without a project") : t("Sample project");
  const inspector = <>
    <section className="graph-search">
      <label><Search size={15}/><input type="search" value={query} placeholder={t("Search nodes…")} aria-label={t("Search nodes…")}
        onChange={e => { filter(e.target.value); setFocus(false); point(-1); if (destination !== null) { mark(null); end(null); } }}
        onKeyDown={e => {
          if (e.key === "Enter" && result?.length) pick(result[0]!.id, true);
          if (e.key === "Escape") { e.stopPropagation(); filter(""); point(-1); }
        }}/>
        {query && <button type="button" title={t("Clear")} onClick={() => filter("")}><X/></button>}
      </label>
      {result && <div className="graph-results">
        <div className="pair tiny">{t("Matches")}<em>{result.length}</em></div>
        <div className="node-list">{result.map(item)}</div>
        {!result.length && <p className="muted">{t("No matches.")}</p>}
      </div>}
    </section>
    <section className="graph-info" style={colorVar(tone.color)}>
      <div className="pair tiny">{t("Selected node")}<em>{isCode ? t("File") : tone.label}</em></div>
      <button type="button" className="node-name" onClick={() => recenter(safeSelected)} title={t("Center node")}>
        <i/><span>{chosen.label}</span><Crosshair/>
      </button>
      <div className="node-sub">
        <span>{tone.label}</span>
        <span>{related.length === 1 ? t("1 link") : t("{n} links", { n: related.length })}</span>
      </div>
      {chosenMeta && (isCode || chosenMeta.summary) && <div className="graph-meta-details">
        {isCode && chosenMeta.canonical_name !== chosen.label && <p className="muted tiny-line">{chosenMeta.canonical_name}</p>}
        {chosenMeta.summary && <p className="tiny-line">{isCode ? `${t("Contains")}: ` : ""}{chosenMeta.summary}</p>}
      </div>}
      <div className="graph-actions">
        <button type="button" aria-pressed={focus} onClick={() => {
          setFocus(!focus); mark(null); end(null); filter("");
          if (focus) fit();
        }}><Focus/>{t("Neighbors")}</button>
        <button type="button" aria-pressed={origin !== null} onClick={startPath}><Route/>{t("Path")}</button>
      </div>
    </section>
    {origin !== null ? <section className="route-list">
      <div className="tiny pair">{t("Shortest path")}<em>{path.length ? t("{n} hops", { n: path.length - 1 }) : ""}</em></div>
      {destination === null ? <p>{t("Select another node on the map or search for it above.")}</p> : path.length ?
        path.map(id => <button key={id} type="button" onClick={() => recenter(id, 2)} style={colorVar(groups[nodes[id]!.group]!.color)}>
          <i/>{nodes[id]!.label}
        </button>) : <p>{t("No path in the visible groups.")}</p>}
    </section> : converted && chosenRelations.length > 0 ? <section>
      <div className="tiny pair">{t("Links")}<em>{chosenRelations.length}</em></div>
      <div className="node-list">
        {chosenRelations.slice(0, limit === 6 ? 10 : chosenRelations.length).map(rel => {
          const isOut = chosenMeta && rel.source_id === chosenMeta.id;
          const otherId = isOut ? rel.target_id : rel.source_id;
          const otherIdx = converted?.idxByEntityId.get(otherId);
          const other = otherIdx === undefined ? "" : nodes[otherIdx]!.label;
          const verb = relationLabel(rel.relation_type);
          return <button key={rel.id} type="button" title={rel.evidence_text || undefined}
            className={rel.traversed ? "rel-traversed" : undefined} style={colorVar(rel.traversed ? "#63d297" : tone.color)}
            onClick={() => { if (otherIdx !== undefined) pick(otherIdx, true); }}>
            <i/><span>{isOut ? `${verb} → ${other}` : `${other} → ${verb}`}</span>
          </button>;
        })}
      </div>
      {chosenRelations.length > 10 && <button type="button" className="expand-nodes" onClick={() => more(limit === 6 ? 7 : 6)}>{limit === 6 ? t("Show all") : t("Show less")} <ArrowUpRight/></button>}
    </section> : <section>
      <div className="tiny pair">{t("Connected nodes")}<em>{related.length}</em></div>
      <div className="node-list">{related.slice(0, limit).map(id => item(nodes[id]!))}</div>
      {related.length > 6 && <button type="button" className="expand-nodes" onClick={() => more(limit === 6 ? related.length : 6)}>{limit === 6 ? t("Show all") : t("Show less")} <ArrowUpRight/></button>}
    </section>}
    <section>
      <div className="pair tiny">{t("Groups")}<button type="button" className="restore" disabled={!hidden.size} onClick={() => hide(new Set())}>{t("Show all")}</button></div>
      <div className="communities">{groups.map((group, i) =>
        <button key={group.label} type="button" style={colorVar(group.color)} aria-pressed={!hidden.has(i)}
          disabled={!hidden.has(i) && hidden.size === groups.length - 1} onClick={() => toggleGroup(i)}>
          <i/>{group.label}<b/><span>{stats[i]}</span>
        </button>)}</div>
    </section>
  </>;

  const zoomLabel = Math.round(zoom * 100) + "%";
  const controls = <>
    <button type="button" title={w.playing ? t("Pause") : t("Play")} onClick={w.toggle}>{w.playing ? <Pause/> : <Play/>}</button>
    <div className="stage-group">
      <button type="button" onClick={() => setLinks(!links)} aria-pressed={links}>{t("Links")}</button>
      <button type="button" onClick={() => setLabels(!labels)} aria-pressed={labels}>{t("Labels")}</button>
      <button type="button" onClick={startPath} aria-pressed={origin !== null}><Route/>{origin === null ? t("Trace path") : t("Close path")}</button>
    </div>
    <div className="stage-end">
      <div className="map-zoom">
        <button type="button" title={t("Zoom out")} onClick={() => changeZoom(0.8)}><Minus/></button>
        <button type="button" title={t("Fit map")} onClick={fit}>{zoomLabel}</button>
        <button type="button" title={t("Zoom in")} onClick={() => changeZoom(1.25)}><Plus/></button>
      </div>
      <button type="button" title={t("Reset view")} onClick={reset}><RotateCcw/></button>
      <SaveImage canvas={canvas} name="graph"/>
    </div>
  </>;

  return <Lab w={w} edition={t("Graph")} stageTitle={t("Project graph")} stageStatus={title}
    inspector={inspector} controls={controls}>
    <canvas ref={canvas} aria-label={t("Interactive project graph")} onPointerDown={handleDown} onPointerMove={handleMove} onPointerUp={handleUp}
      onLostPointerCapture={() => { pointer.current = null; }} onPointerLeave={() => point(-1)}/>
    <div className="stage-hud">
      <span><i className="live-dot"/><b>{converted ? title : t("Demo")}</b></span>
      <span>{t("Nodes")}: <b>{visible.size}</b></span>
      <span>{t("Links")}: <b>{edgeCount}</b></span>
      {usedNow > 0 && <span className="rel-traversed">{t("Used in the last answer")}: <b>{usedNow}</b></span>}
      <button type="button" title={t("Fit map")} onClick={fit}><Focus/></button>
    </div>
  </Lab>;
}
