import { useLayoutEffect, useRef, useState } from "react";
import { ArrowRight, Home, LayoutGrid, Maximize, RotateCcw, Search, Upload, X } from "lucide-react";
import { t } from "../lib/i18n";
import { sections,pages,primary,type Workspace } from "../lib/nav";
import { PixelLogo, Mountains } from "./PixelLogo";

export function smallTitle(page:Workspace["page"]){
  return page==="home" ? "Prism" : page==="chat" ? t("Terminal") : sections()[page];
}

export function Header({go,menu,replay,media,page}:Workspace) {
  function fullscreen(){
    if (document.fullscreenElement) void document.exitFullscreen();
    else void document.documentElement.requestFullscreen().catch(()=>{});
  }
  return <header className="top">
    <button className="p-brand" title={t("Replay intro")} onClick={replay}>
      <Mountains/><PixelLogo/><i>/</i> Prism
    </button>
    <div className="segment primary">
      {primary.map(key=><button key={key} aria-current={key===page?"page":undefined} onClick={()=>go(key)}>{key==="home"?t("Home"):smallTitle(key)}</button>)}
    </div>
    <div className="top-tools">
      <button className="chunk" onClick={()=>media.openPicker()} title={t("Select photos and videos")}><Upload/><span>{t("Import files")}</span></button>
      <div className="segment utilities">
        <button onClick={menu} title={t("Sections")}><LayoutGrid/><span>{t("Sections")}</span></button>
        <button onClick={replay} title={t("Replay intro")}><RotateCcw/></button>
      </div>
      {document.fullscreenEnabled && <button className="chunk full" onClick={fullscreen} title={t("Full screen")}><Maximize/></button>}
    </div>
  </header>
}

export function SectionTape({page,go}:Workspace) {
  const names = sections();
  return <nav className="tape" aria-label={t("Sections")}>
    {pages.map(key => <button key={key} onClick={() => go(key)} aria-current={key===page ? "page" : undefined}>{names[key]}</button>)}
  </nav>;
}

export function Palette({workspace:w,close}:{workspace:Workspace;close:()=>void}) {
  const ref=useRef<HTMLDialogElement>(null);
  const [query,filter]=useState("");
  const names=sections();
  const matches=pages.filter(key=>[names[key],smallTitle(key),key].join(" ").toLowerCase().includes(query.trim().toLowerCase()));
  useLayoutEffect(()=>{const dialog=ref.current!;dialog.showModal();return ()=>dialog.close()},[]);
  return <dialog className="palette" ref={ref} aria-label={t("Sections")} onCancel={close}
    onClick={e=>{if(e.target===ref.current)close()}}>
    <div>
      <div className="p-search"><Search size={17}/><input autoFocus aria-label={t("Find a section")} placeholder={t("Find a section")} value={query} onChange={e=>filter(e.target.value)}
        onKeyDown={e=>{if(e.key==="Enter"&&matches[0])w.go(matches[0])}}/>
      <button onClick={close} title={t("Close")}><X size={17}/></button></div>
      <nav>{matches.map(key=><button key={key} onClick={()=>w.go(key)} aria-current={key===w.page?"page":undefined}>
        <span>{names[key]}{key==="chat"?" / "+smallTitle(key):key==="home"?" / Prism":""}</span><ArrowRight size={14}/>
      </button>)}{!matches.length&&<p>{t("No sections found.")}</p>}</nav>
      <div className="p-hint"><button onClick={w.replay}><Home size={14}/>{t("Home")}</button><kbd>Ctrl K</kbd></div>
    </div>
  </dialog>
}