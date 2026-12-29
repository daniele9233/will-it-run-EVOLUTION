import { Component, useEffect, useRef, useState, type ErrorInfo, type ReactNode } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { Boot } from "./components/Boot";
import { useMedia } from "./components/Media";
import { Palette } from "./components/Navigation";
import { TokenLab } from "./components/TokenLab";
import { GraphLab } from "./components/GraphLab";
import { Prism } from "./components/Prism";
import { usePanelActivity } from "./components/RightPanel";
import { RuntimeUpdateNotice } from "./components/RuntimeUpdateNotice";
import { Terminal } from "./components/Terminal";
import { useChat } from "./lib/chat";
import { setLang, getLang, t, type Lang } from "./lib/i18n";
import { mediaKind } from "./lib/media";
import { isPage, type Page, type Workspace } from "./lib/nav";

interface ViewErrorBoundaryProps {
  resetKey: string;
  onGoHome: () => void;
  children: ReactNode;
}

interface ViewErrorBoundaryState {
  error: Error | null;
}

class ViewErrorBoundary extends Component<ViewErrorBoundaryProps, ViewErrorBoundaryState> {
  state: ViewErrorBoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): ViewErrorBoundaryState {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("Prism view render error:", error, info.componentStack);
  }

  componentDidUpdate(prevProps: ViewErrorBoundaryProps) {
    if (prevProps.resetKey !== this.props.resetKey && this.state.error) {
      this.setState({ error: null });
    }
  }

  render() {
    if (this.state.error) {
      const msg = this.state.error.message || String(this.state.error);
      return (
        <div
          role="alert"
          style={{
            display: "grid",
            placeItems: "center",
            minHeight: "100vh",
            padding: "2rem",
            background: "#0a0a0a",
            color: "#eae6df",
          }}
        >
          <div
            style={{
              display: "grid",
              gap: "0.75rem",
              maxWidth: "34rem",
              padding: "1.2rem 1.4rem",
              borderRadius: "6px",
              border: "1px solid rgba(224, 155, 182, 0.55)",
              background: "#131312",
            }}
          >
            <strong style={{ color: "#e09bb6" }}>{t("Unexpected view error")}</strong>
            <pre
              style={{
                margin: 0,
                padding: "0.6rem",
                borderRadius: "4px",
                background: "#090909",
                color: "#c8c3bc",
                fontSize: "0.78rem",
                whiteSpace: "pre-wrap",
                wordBreak: "break-word",
              }}
            >
              {msg}
            </pre>
            <div style={{ display: "flex", gap: "0.6rem", flexWrap: "wrap" }}>
              <button
                type="button"
                onClick={() => this.setState({ error: null })}
                style={{
                  padding: "0.45rem 0.85rem",
                  borderRadius: "4px",
                  border: "1px solid #a6d17c",
                  background: "rgba(166, 209, 124, 0.18)",
                  color: "#f3ffe7",
                  cursor: "pointer",
                }}
              >
                {t("Reload view")}
              </button>
              <button
                type="button"
                onClick={() => {
                  this.setState({ error: null });
                  this.props.onGoHome();
                }}
                style={{
                  padding: "0.45rem 0.85rem",
                  borderRadius: "4px",
                  border: "1px solid #3a3834",
                  background: "#181816",
                  color: "#eae6df",
                  cursor: "pointer",
                }}
              >
                {t("Back to Home")}
              </button>
            </div>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

const zoomKey = "prism.ui.zoom";
export const ZOOM_MIN = 70;
export const ZOOM_MAX = 150;
export const ZOOM_STEP = 10;

function clampZoom(value: number): number {
  return Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, Math.round(value / 5) * 5));
}

function loadZoom(): number {
  try {
    const raw = localStorage.getItem(zoomKey);
    if (raw) {
      const parsed = Number(raw);
      if (Number.isFinite(parsed)) return clampZoom(parsed);
    }
  } catch { /* ignore */ }
  return 100;
}

function current(): Page {
  const id = location.hash.slice(1);
  return isPage(id) ? id : "home";
}

export function App() {
  const [page, setPage] = useState<Page>(current);
  const [boot, setBoot] = useState(!location.hash);
  const [zoom, setZoomState] = useState<number>(loadZoom);
  const chat = useChat(!boot);
  const media = useMedia((dropped) => {
    if (boot) return false;
    // On Images / Video / Studio 3D tabs, let pure photo/video drops stay in-section;
    // route ANY other file (PDF, DOCX, code, text, ZIP, etc.) or any drop on Chat/Home/LLM straight to Chat.
    if ((page === "images" || page === "videos" || page === "studio3d") && dropped.every(file => !!mediaKind(file))) {
      return false;
    }
    chat.attach(dropped);
    if (page !== "chat" && page !== "home" && page !== "llm") {
      location.hash = "chat";
      setPage("chat");
    }
    return true;
  });
  const [open, setOpen] = useState(false);
  const [playing, setPlaying] = useState(!matchMedia("(prefers-reduced-motion: reduce)").matches);
  const [lang, change] = useState(getLang);
  const [drafts, setDrafts] = useState<Partial<Record<Page, string>>>({});
  const toggle = () => setPlaying(p => !p);
  const language = (l: Lang) => { setLang(l); change(l); };

  function setZoom(next: number) {
    const clamped = clampZoom(next);
    setZoomState(clamped);
    try { localStorage.setItem(zoomKey, String(clamped)); } catch { /* ignore */ }
  }

  function go(p: Page) {
    setOpen(false);
    if (page !== p) location.hash = p;
    setPage(p);
  }

  useEffect(() => {
    document.documentElement.style.setProperty("--ui-zoom", String(zoom / 100));
  }, [zoom]);

  const stopChat = useRef<(() => void) | null>(null);
  useEffect(() => { stopChat.current = chat.phase === null ? null : () => void chat.stop(); });

  useEffect(() => {
    function navigate() { setPage(current()); setOpen(false); setBoot(false); }
    function hotkey(e: KeyboardEvent) {
      // Reloading the window would lose sight of the work in progress.
      if (stopChat.current && (e.key === "F5" || (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "r")) { e.preventDefault(); return; }
      if (e.ctrlKey || e.metaKey) {
        if (e.key === "+" || e.key === "=" || e.code === "NumpadAdd") {
          e.preventDefault();
          setZoomState(prev => {
            const next = clampZoom(prev + ZOOM_STEP);
            try { localStorage.setItem(zoomKey, String(next)); } catch { /* ignore */ }
            return next;
          });
          return;
        }
        if (e.key === "-" || e.key === "_" || e.code === "NumpadSubtract") {
          e.preventDefault();
          setZoomState(prev => {
            const next = clampZoom(prev - ZOOM_STEP);
            try { localStorage.setItem(zoomKey, String(next)); } catch { /* ignore */ }
            return next;
          });
          return;
        }
        if (e.key === "0" || e.code === "Numpad0") {
          e.preventDefault();
          setZoomState(100);
          try { localStorage.setItem(zoomKey, "100"); } catch { /* ignore */ }
          return;
        }
      }
      if (boot || document.querySelector("dialog[open]")) return;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setOpen(true); return; }
      if (e.key === "Escape" && stopChat.current && (page === "chat" || page === "home" || page === "llm")) { e.preventDefault(); stopChat.current(); return; }
      // In the chat Esc only stops: pressed a moment late, it must not leave the page.
      if (e.key === "Escape" && page !== "home" && page !== "chat") { location.hash = "home"; return; }
      if (e.target instanceof HTMLElement && e.target.closest("button, input, textarea, select, [contenteditable]")) return;
      if (e.code === "Space" && page !== "llm") { e.preventDefault(); toggle(); }
    }
    function onWheel(e: WheelEvent) {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      const delta = e.deltaY < 0 ? ZOOM_STEP : -ZOOM_STEP;
      setZoomState(prev => {
        const next = clampZoom(prev + delta);
        try { localStorage.setItem(zoomKey, String(next)); } catch { /* ignore */ }
        return next;
      });
    }
    window.addEventListener("hashchange", navigate);
    window.addEventListener("keydown", hotkey);
    window.addEventListener("wheel", onWheel, { passive: false });
    return () => {
      window.removeEventListener("hashchange", navigate);
      window.removeEventListener("keydown", hotkey);
      window.removeEventListener("wheel", onWheel);
    };
  }, [boot, page]);

  const activity = usePanelActivity();

  useEffect(() => {
    if (!isTauri()) return;
    void invoke<string | null>("app_take_bench_autorun")
      .then(spec => {
        if (!spec) return;
        activity.setBench(prev => ({ ...prev, autorunSpec: spec }));
        setBoot(false);
        location.hash = "benchmarks";
        setPage("benchmarks");
      })
      .catch(() => {});
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const w: Workspace = { page, go, media, playing, toggle, menu: () => setOpen(true), replay: () => { setOpen(false); setBoot(true); } };
  const draftKey: Page = page === "home" || page === "llm" ? "chat" : page;
  const panel = {
    ...w,
    language,
    chat,
    zoom,
    setZoom,
    activity,
    draft: drafts[draftKey] ?? "",
    write: (val: string) => setDrafts(d => ({ ...d, [draftKey]: val })),
  };
  return <div className="app" lang={lang} {...media.dropProps}>
    <ViewErrorBoundary resetKey={`${boot ? "boot" : page}`} onGoHome={() => go("home")}>
      {boot ? <Boot onDone={() => setBoot(false)} /> : page === "home" ? <Prism {...panel} /> : page === "llm" ?
        <TokenLab {...panel} /> : page === "graph" ?
          <GraphLab {...panel} /> : <Terminal {...panel} />}
    </ViewErrorBoundary>
    {open && <Palette workspace={w} close={() => setOpen(false)} />}
    <RuntimeUpdateNotice active={!boot} />
    {media.overlays}
  </div>;
}
