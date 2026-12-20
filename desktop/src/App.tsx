import { useEffect, useState } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { Boot } from "./components/Boot";
import { useMedia } from "./components/Media";
import { Palette } from "./components/Navigation";
import { TokenLab } from "./components/TokenLab";
import { GraphLab } from "./components/GraphLab";
import { Prism } from "./components/Prism";
import { usePanelActivity } from "./components/RightPanel";
import { Terminal } from "./components/Terminal";
import { useChat } from "./lib/chat";
import { setLang, getLang, type Lang } from "./lib/i18n";
import { mediaKind } from "./lib/media";
import { isPage, type Page, type Workspace } from "./lib/nav";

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

  useEffect(() => {
    function navigate() { setPage(current()); setOpen(false); setBoot(false); }
    function hotkey(e: KeyboardEvent) {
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
      if (e.key === "Escape" && page !== "home") { location.hash = "home"; return; }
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
    {boot ? <Boot onDone={() => setBoot(false)} /> : page === "home" ? <Prism {...panel} /> : page === "llm" ?
      <TokenLab {...panel} /> : page === "graph" ?
        <GraphLab {...panel} /> : <Terminal {...panel} />}
    {open && <Palette workspace={w} close={() => setOpen(false)} />}
    {media.overlays}
  </div>;
}
