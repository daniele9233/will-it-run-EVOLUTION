import { useEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { Download, Home, LayoutGrid, PanelLeft } from "lucide-react";
import { chatWorking, nativeChat } from "../lib/chat";
import { t } from "../lib/i18n";
import { pages, sections } from "../lib/nav";
import { ChatSidebar } from "./ChatSidebar";
import { AppVersion } from "./AppVersion";
import { LocalChat } from "./LocalChat";
import { MediaStrip } from "./Media";
import { PixelLogo } from "./PixelLogo";
import { ZoomControl, type PanelProps } from "./Terminal";
import "./terminal.css";
import "./labs.css";

type LabProps = {
  w: PanelProps;
  edition: string;
  stageTitle: string;
  stageStatus?: ReactNode;
  children: ReactNode;
  inspector: ReactNode;
  controls: ReactNode;
  withChat?: boolean;
};

export function Lab({ w, edition, stageTitle, stageStatus, children, inspector, controls, withChat = false }: LabProps) {
  const [sideMode, setSideMode] = useState<"chat" | "inspector">("chat");
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [sidebarWidth, setSidebarWidth] = useState<number>(() => {
    try {
      const saved = Number(localStorage.getItem("prism.chat.sidebarWidth"));
      if (Number.isFinite(saved) && saved >= 195 && saved <= 580) return Math.round(saved);
    } catch { /* ignore */ }
    return 275;
  });
  const dragRef = useRef<{ startX: number; startW: number } | null>(null);
  const nav = useRef<HTMLElement>(null);
  const labels = sections();
  const running = withChat ? chatWorking(w.chat.phase) : w.playing;
  const engineLabel = nativeChat && w.chat.runtimeReady
    ? (w.chat.external ? (w.chat.external.backend ?? t("Local API")) : w.chat.backend)
    : t("Offline");

  function updateSidebarWidth(next: number) {
    const clamped = Math.round(Math.min(580, Math.max(195, next)));
    setSidebarWidth(clamped);
    try { localStorage.setItem("prism.chat.sidebarWidth", String(clamped)); } catch { /* ignore */ }
  }

  useEffect(() => {
    const el = nav.current?.querySelector<HTMLElement>("[aria-current]");
    if (el && nav.current) nav.current.scrollLeft = el.offsetLeft - nav.current.offsetWidth / 2 + el.offsetWidth / 2;
  }, [w.page]);

  return <main className={`terminal terminal-stage lab ${w.page}-lab${!running ? " stopped" : ""}`}>
    <header className="console-head">
      <button className="console-brand" onClick={() => w.go("home")} title={t("Home")}><PixelLogo/></button>
      <div className="console-edition">ENGINE · <span className="pink">{edition}</span></div>
      <div className="console-tools">
        <ZoomControl zoom={w.zoom} setZoom={w.setZoom}/>
        {withChat && <button type="button" aria-pressed={sidebarOpen} onClick={() => setSidebarOpen(v => !v)} title={t("Projects")}>
          <PanelLeft/>{t("Projects")}
        </button>}
        <b className="green">● {engineLabel}</b>
        <button onClick={w.menu} title="Ctrl K"><LayoutGrid/>{t("Sections")}</button>
      </div>
    </header>
    <div
      className={`stage-grid${withChat && sidebarOpen ? " with-sidebar" : ""}`}
      style={withChat && sidebarOpen ? ({ "--sidebar-w": `${sidebarWidth}px` } as React.CSSProperties) : undefined}
    >
      {withChat && sidebarOpen && <>
        <section className="panel sidebar-panel">
          <div className="legend">
            <h2>{t("Projects")}</h2><i/>
            <span><button type="button" title={t("Hide sidebar")} onClick={() => setSidebarOpen(false)}><PanelLeft/></button></span>
          </div>
          <ChatSidebar chat={w.chat} onSelect={() => setSideMode("chat")}/>
        </section>
        <div
          className="panel-splitter"
          role="separator"
          tabIndex={0}
          aria-orientation="vertical"
          aria-label={t("Resize chat history sidebar")}
          title={t("Drag to resize (double-click to reset)")}
          onDoubleClick={() => updateSidebarWidth(275)}
          onPointerDown={event => {
            if (event.button !== 0) return;
            dragRef.current = { startX: event.clientX, startW: sidebarWidth };
            event.currentTarget.setPointerCapture(event.pointerId);
          }}
          onPointerMove={event => {
            const drag = dragRef.current;
            if (drag && event.currentTarget.hasPointerCapture(event.pointerId)) {
              updateSidebarWidth(drag.startW + (event.clientX - drag.startX));
            }
          }}
          onLostPointerCapture={() => { dragRef.current = null; }}
        />
      </>}
      <section className="panel stage-panel">
        <div className="legend"><h2>{stageTitle}</h2><i/>{stageStatus && <span>{stageStatus}</span>}</div>
        <div className="stage-canvas-wrap">
          {children}
          {w.media.items.length > 0 && <div className="stage-files"><MediaStrip media={w.media}/></div>}
        </div>
        <div className="stage-bar">{controls}</div>
      </section>
      <section className="panel side-panel">
        <div className="legend">
          <h2>{withChat && sideMode === "chat" ? t("Session") : t("Inspector")}</h2>
          <i/>
          <span>
            {withChat ? <div className="switch" role="group" aria-label={t("Session")}>
              <button type="button" aria-pressed={sideMode === "chat"} onClick={() => setSideMode("chat")}>{t("Chat")}</button>
              <button type="button" aria-pressed={sideMode === "inspector"} onClick={() => setSideMode("inspector")}>{t("Inspector")}</button>
            </div> : edition}
          </span>
        </div>
        {withChat && sideMode === "chat"
          ? <LocalChat {...w}/>
          : <div className="stage-inspect">{inspector}</div>}
      </section>
    </div>
    <div className="terminal-foot">
      <button type="button" className="terminal-home-btn" onClick={w.replay} title={t("Home")} aria-label={t("Home")}>
        <Home/>
      </button>
      <nav className="terminal-nav" ref={nav}>
        {pages.map(p => <button key={p} aria-current={p === w.page ? "page" : undefined} onClick={() => w.go(p)}>{labels[p]}</button>)}
      </nav>
      <AppVersion/>
    </div>
  </main>;
}

export function SaveImage({ canvas, name }: { canvas: RefObject<HTMLCanvasElement | null>; name: string }) {
  const save = () => {
    if (!canvas.current) return;
    const link = document.createElement("a");
    link.download = "kikkoderiso-" + name + ".png";
    link.href = canvas.current.toDataURL();
    link.click();
  };
  return <button type="button" title={t("Export PNG")} onClick={save}><Download/><span>{t("Export PNG")}</span></button>;
}
