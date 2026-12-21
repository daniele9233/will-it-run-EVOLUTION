import { useState, useEffect, useRef, type ReactNode } from "react";
import { Home, LayoutGrid, PanelLeft, Upload, ZoomIn, ZoomOut } from "lucide-react";
import { pages, sections, type Workspace } from "../lib/nav";
import { type Lang, t } from "../lib/i18n";
import { chatWorking, formatContextLabel, nativeChat, type LocalChatState } from "../lib/chat";
import { AppVersion } from "./AppVersion";
import { getHardwareLive, type LiveTelemetry } from "../lib/core";
import { ChatSidebar } from "./ChatSidebar";
import { PixelLogo } from "./PixelLogo";
import {
  RightPanel,
  type PanelActivityState,
} from "./RightPanel";
import { WorkspaceBody } from "./WorkspaceBody";
import "./terminal.css";

export type PanelProps = Workspace & {
  language: (lang: Lang) => void;
  draft: string;
  write: (text: string) => void;
  chat: LocalChatState;
  zoom: number;
  setZoom: (next: number) => void;
  activity: PanelActivityState;
};

export function ZoomControl({ zoom, setZoom }: { zoom: number; setZoom: (next: number) => void }) {
  return <div className="zoom-control" role="group" aria-label={t("Zoom")}>
    <button type="button" title={`${t("Zoom out")} (Ctrl -)`} aria-label={t("Zoom out")} disabled={zoom <= 70}
      onClick={() => setZoom(zoom - 10)}><ZoomOut/></button>
    <button type="button" className="zoom-reset" title={`${t("Reset zoom")} (Ctrl 0)`} aria-label={t("Reset zoom")}
      onClick={() => setZoom(100)}>{zoom}%</button>
    <button type="button" title={`${t("Zoom in")} (Ctrl +)`} aria-label={t("Zoom in")} disabled={zoom >= 150}
      onClick={() => setZoom(zoom + 10)}><ZoomIn/></button>
  </div>;
}
function Clock(){
 const [now,setNow]=useState(new Date());
 useEffect(()=>{const timer=setInterval(()=>setNow(new Date()),1000);return ()=>clearInterval(timer)},[]);
 return <time>{now.toISOString().slice(11,19)} UTC</time>
}
function ConsoleHeader(w:PanelProps) {
 const chat=w.page==="chat"&&nativeChat;
 const engineLabel = chat && w.chat.runtimeReady
   ? (w.chat.external ? (w.chat.external.backend ?? t("Local API")) : w.chat.backend)
   : t("Offline");
 return <header className="console-head">
  <button className="console-brand" onClick={()=>w.go("home")} title={t("Home")}><PixelLogo/></button>
  <div className="console-edition">ENGINE · <span className="pink">{chat?t("Local chat"):t("Preview")}</span></div>
  <div className="console-tools">
    <ZoomControl zoom={w.zoom} setZoom={w.setZoom}/>
    <b className="green">● {engineLabel}</b>{w.page!=="chat"&&<Clock/>}
    {!chat&&<button onClick={()=>w.media.openPicker()} title={t("Select photos and videos")}><Upload/>{t("Import files")}</button>}
    <button onClick={w.menu} title="Ctrl K"><LayoutGrid/>{t("Sections")}</button>
  </div>
 </header>
}
function Panel({title,status,children,name=""}:{title:string;status?:ReactNode;children:ReactNode;name?:string}){
 return <section className={"panel "+name}>
    <div className="legend"><h2>{title}</h2><i/>{status&&<span>{status}</span>}</div>
    {children}
  </section>
}

function Gauge({ label, unit, value, max, display, warn }: {
  label: string;
  unit: string;
  value?: number | null;
  max?: number | null;
  display?: string;
  warn?: boolean;
}) {
  const hasLive = value != null && max != null && max > 0;
  const pct = hasLive ? Math.max(0, Math.min(100, (value / max) * 100)) : null;
  return <div className={`gauge${hasLive ? " live" : ""}${warn ? " warn" : ""}`}>
    <span>{label}</span>
    <div aria-hidden>{pct != null && <i style={{ width: `${pct.toFixed(1)}%` }}/>}</div>
    <span>{display ?? (hasLive ? `${value.toFixed(1)} ${unit}` : `— ${unit}`)}</span>
  </div>;
}

function SystemBar(w: PanelProps) {
  const [live, setLive] = useState<LiveTelemetry | null>(null);
  const modelsDir = w.chat.catalog?.directory;
  const loaded = w.chat.runtimeStatus.loaded;
  const pid = w.chat.runtimeStatus.pid ?? null;

  useEffect(() => {
    if (!nativeChat) return;
    let cancelled = false;
    const poll = () => {
      if (document.hidden) return;
      void getHardwareLive({ modelsDir, includeSpill: loaded, targetPid: pid }).then(tel => {
        if (!cancelled && tel) setLive(tel);
      });
    };
    poll();
    const timer = window.setInterval(poll, 3000);
    return () => { cancelled = true; clearInterval(timer); };
  }, [modelsDir, loaded, pid]);

  const model = nativeChat ? w.chat.model : undefined;
  const ctxLabel = model ? formatContextLabel(w.chat.contextUsage.limit) : "-";
  const isCloud = !!w.chat.selectedCloudModel;
  const formatTag = model
    ? (isCloud ? "CLOUD DPAPI · 0 VRAM" : [model.format?.toUpperCase() || "GGUF", model.layers ? `${model.layers}L` : null].filter(Boolean).join(" · "))
    : t("Local preview");

  const gpuName = live?.gpu_name || w.chat.catalog?.gpu || "GPU -";
  const powerLabel = live?.gpu_power_w != null ? `${Math.round(live.gpu_power_w)} W` : "- W";
  const tempLabel = live?.gpu_temp_c != null ? `${Math.round(live.gpu_temp_c)} °C` : "- °C";
  const vramUsedGb = live && live.vram_total_mb > 0 ? live.vram_used_mb / 1024 : null;
  const vramTotalGb = live && live.vram_total_mb > 0 ? live.vram_total_mb / 1024 : null;
  const gpuUtil = live?.gpu_util_pct ?? null;
  const spillMib = live?.spill_mib ?? 0;
  const isSpilling = spillMib >= 300;
  const ramUsedGb = live && live.ram_total_gb > 0 ? live.ram_used_gb : null;
  const ramTotalGb = live && live.ram_total_gb > 0 ? live.ram_total_gb : null;
  const cpuStatus = live?.cpu_load_pct != null ? `CPU ${Math.round(live.cpu_load_pct)}%` : "CPU —";
  const nvmeText = live?.nvme_free_gb != null ? `${live.nvme_free_gb.toFixed(0)} GiB${live.nvme_mount ? ` (${live.nvme_mount})` : ""}` : "—";

  return <div className="system-bar">
    <Panel title={t("Model")} status={<button onClick={() => w.go("models")}>{t("Catalog")} ↗</button>}>
      <strong className={model ? "chat-model-name" : undefined} title={model?.name}>{model?.name ?? t("No model selected")}</strong>
      <p>{t("Architecture")} <span>{model?.architecture ?? "—"}</span> · {t("Backend")} <span>{model ? (isCloud ? "Cloud DPAPI" : (w.chat.external?.backend ?? w.chat.backend)) : "—"}</span></p>
      <p>{t("Context")} <span>{ctxLabel}</span></p>
      <p className="sys-last"><span className="green">●</span> {formatTag}</p>
    </Panel>
    <Panel title="GPU" status={<button onClick={() => w.go("hardware")}>{t("Hardware")} ↗</button>}>
      <div className="pair"><strong className="chat-model-name" title={gpuName}>{gpuName}</strong><span>{powerLabel} &nbsp; {tempLabel}</span></div>
      <Gauge
        label="VRAM"
        unit="GiB"
        value={vramUsedGb}
        max={vramTotalGb}
        display={vramUsedGb != null && vramTotalGb != null ? `${vramUsedGb.toFixed(1)}/${vramTotalGb.toFixed(0)} GiB` : undefined}
        warn={isSpilling || (vramUsedGb != null && vramTotalGb != null && vramUsedGb / vramTotalGb > 0.92)}
      />
      <Gauge
        label={t("Load")}
        unit="%"
        value={gpuUtil}
        max={100}
        display={gpuUtil != null ? `${Math.round(gpuUtil)} %` : undefined}
      />
      <p className="sys-last">
        {isSpilling ? (
          <span className="pink">▲ Spill +{Math.round(spillMib)} MiB RAM</span>
        ) : nativeChat ? (w.chat.runtimeStatus.loaded
          ? <><span className="green">●</span> {t("Loaded in VRAM")} · {w.chat.idleUnloadMinutes > 0 ? `${t("Auto-unload")} ${w.chat.idleUnloadMinutes}m` : t("Auto-unload off")}</>
          : <>○ {t("VRAM idle")}</>)
        : <>○ ○ ○ &nbsp; {t("Not measured")}</>}
      </p>
    </Panel>
    <Panel title="Host" status={cpuStatus}>
      <Gauge
        label="RAM"
        unit="GiB"
        value={ramUsedGb}
        max={ramTotalGb}
        display={ramUsedGb != null && ramTotalGb != null ? `${ramUsedGb.toFixed(1)}/${ramTotalGb.toFixed(0)} GiB` : undefined}
      />
      <div className="pair sys-last">
        <span>{t("Available")} <b>{live ? `${live.ram_available_gb.toFixed(1)} GiB` : "—"}</b></span>
        <span>{t("Reserved")} <b>{live ? `${Math.max(0, live.ram_total_gb - live.ram_available_gb).toFixed(1)} GiB` : "— GiB"}</b></span>
      </div>
      <div className="pair"><span>NVMe <b>{nvmeText}</b></span><button onClick={() => w.go("downloads")}>{t("Downloads")} ↗</button></div>
    </Panel>
  </div>;
}

function clampNumber(value: number, min: number, max: number): number {
  return Math.round(Math.min(max, Math.max(min, value)));
}

function loadSavedWidth(key: string, fallback: number, min: number, max: number): number {
  try {
    const raw = Number(localStorage.getItem(key));
    if (Number.isFinite(raw) && raw >= min && raw <= max) return Math.round(raw);
  } catch { /* ignore */ }
  return fallback;
}

export function Terminal(w: PanelProps) {
 const labels=sections();
 const isChat=w.page==="chat";
 const running = isChat
   ? chatWorking(w.chat.phase)
   : w.page === "hardware"
     ? w.activity.hardware.scanning
     : w.page === "downloads"
       ? w.activity.downloads.activeCount > 0
       : w.page === "benchmarks"
         ? w.activity.bench.running
         : w.playing;
 const [sidebarOpen, setSidebarOpen] = useState(true);
 const [sidebarWidth, setSidebarWidth] = useState(() => loadSavedWidth("prism.chat.sidebarWidth", 275, 195, 580));
 const [rightWidth, setRightWidth] = useState(() => loadSavedWidth("prism.chat.rightWidth", 320, 220, 560));
 const dragRef = useRef<{ side: "left" | "right"; startX: number; startW: number } | null>(null);
 const nav=useRef<HTMLElement>(null);
 useEffect(()=>{
   const el=nav.current?.querySelector<HTMLElement>("[aria-current]");
   if(el&&nav.current)nav.current.scrollLeft=el.offsetLeft-nav.current.offsetWidth/2+el.offsetWidth/2;
   if(w.page==="brain" && nativeChat && w.chat.memoryEngine!=="off") {
     void w.chat.refreshMemoryState();
   }
 // eslint-disable-next-line react-hooks/exhaustive-deps
 },[w.page]);

 function updateSidebarWidth(next: number) {
   const clamped = clampNumber(next, 195, 580);
   setSidebarWidth(clamped);
   try { localStorage.setItem("prism.chat.sidebarWidth", String(clamped)); } catch { /* ignore */ }
 }

 function updateRightWidth(next: number) {
   const clamped = clampNumber(next, 220, 560);
   setRightWidth(clamped);
   try { localStorage.setItem("prism.chat.rightWidth", String(clamped)); } catch { /* ignore */ }
 }

 const gridStyle = isChat
   ? ({
       "--sidebar-w": `${sidebarWidth}px`,
       "--right-w": `${rightWidth}px`,
     } as React.CSSProperties)
   : undefined;

 return <main className={"terminal"+(isChat?" terminal-chat":"")+(!running?" stopped":"")}>
  <ConsoleHeader {...w}/>
  <SystemBar {...w}/>
  <div className={`console-grid${isChat ? " resizable-chat-grid" : ""}${isChat && sidebarOpen ? " with-sidebar" : ""}`} style={gridStyle} key={w.page}>
    {isChat && sidebarOpen && <>
      <Panel name="sidebar-panel" title={t("Projects")} status={<button type="button" title={t("Hide sidebar")} onClick={()=>setSidebarOpen(false)}><PanelLeft/></button>}>
        <ChatSidebar chat={w.chat}/>
      </Panel>
      <div
        className="panel-splitter"
        role="separator"
        tabIndex={0}
        aria-orientation="vertical"
        aria-label={t("Resize chat history sidebar")}
        title={t("Drag to resize (double-click to reset)")}
        aria-valuemin={195}
        aria-valuemax={580}
        aria-valuenow={sidebarWidth}
        onDoubleClick={() => updateSidebarWidth(275)}
        onPointerDown={event => {
          if (event.button !== 0) return;
          dragRef.current = { side: "left", startX: event.clientX, startW: sidebarWidth };
          event.currentTarget.setPointerCapture(event.pointerId);
        }}
        onPointerMove={event => {
          const drag = dragRef.current;
          if (drag && drag.side === "left" && event.currentTarget.hasPointerCapture(event.pointerId)) {
            updateSidebarWidth(drag.startW + (event.clientX - drag.startX));
          }
        }}
        onLostPointerCapture={() => { dragRef.current = null; }}
        onKeyDown={event => {
          if (event.key === "ArrowRight") { event.preventDefault(); updateSidebarWidth(sidebarWidth + 24); }
          else if (event.key === "ArrowLeft") { event.preventDefault(); updateSidebarWidth(sidebarWidth - 24); }
          else if (event.key === "Home") { event.preventDefault(); updateSidebarWidth(275); }
        }}
      />
    </>}
    <Panel name="work-panel" title={w.page==="chat"?t("Session"):labels[w.page]} status={w.page==="chat" ? (
      <span className="panel-status-inline">
        {!sidebarOpen && <button type="button" title={t("Show projects")} onClick={()=>setSidebarOpen(true)}><PanelLeft/>{t("Projects")}</button>}
        {t("Chat")}
      </span>
    ) : w.page==="benchmarks" ? (
      w.activity.bench.running ? `LIVE · ${Math.round(w.activity.bench.pct)}%` : "Suite 8 Pilastri"
    ) : t("Local preview")}>
      <WorkspaceBody {...w}/>
    </Panel>
    {isChat && (
      <div
        className="panel-splitter"
        role="separator"
        tabIndex={0}
        aria-orientation="vertical"
        aria-label={t("Resize telemetry panel")}
        title={t("Drag to resize (double-click to reset)")}
        aria-valuemin={220}
        aria-valuemax={560}
        aria-valuenow={rightWidth}
        onDoubleClick={() => updateRightWidth(320)}
        onPointerDown={event => {
          if (event.button !== 0) return;
          dragRef.current = { side: "right", startX: event.clientX, startW: rightWidth };
          event.currentTarget.setPointerCapture(event.pointerId);
        }}
        onPointerMove={event => {
          const drag = dragRef.current;
          if (drag && drag.side === "right" && event.currentTarget.hasPointerCapture(event.pointerId)) {
            updateRightWidth(drag.startW - (event.clientX - drag.startX));
          }
        }}
        onLostPointerCapture={() => { dragRef.current = null; }}
        onKeyDown={event => {
          if (event.key === "ArrowLeft") { event.preventDefault(); updateRightWidth(rightWidth + 24); }
          else if (event.key === "ArrowRight") { event.preventDefault(); updateRightWidth(rightWidth - 24); }
          else if (event.key === "Home") { event.preventDefault(); updateRightWidth(320); }
        }}
      />
    )}
    <RightPanel workspace={w} chat={w.chat} activity={w.activity}/>
  </div>
  <div className="terminal-foot">
    <button type="button" className="terminal-home-btn" onClick={w.replay} title={t("Home")} aria-label={t("Home")}>
      <Home/>
    </button>
    <nav className="terminal-nav" ref={nav}>{pages.map(p=>
      <button key={p} aria-current={p===w.page?"page":undefined} onClick={()=>w.go(p)}>{labels[p]}</button>)}
    </nav>
    <AppVersion/>
  </div>
 </main>
}
