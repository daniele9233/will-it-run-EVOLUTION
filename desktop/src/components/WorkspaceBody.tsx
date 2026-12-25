import { useEffect, useState } from "react";
import { ArrowUpRight, Eye, Film, ImagePlus, OctagonAlert, Paperclip, Pencil, Power, RefreshCw, Search, ShieldCheck, Trash2, X } from "lucide-react";
import { getLang,t } from "../lib/i18n";
import { sections } from "../lib/nav";
import { CONTEXT_SIZES, IDLE_UNLOAD_OPTIONS, formatContextLabel, nativeChat, type BackendId } from "../lib/chat";
import {
  getComputerUseStatus,
  listDesktopWindows,
  parseDomainList,
  runDesktopAction,
  toggleComputerKillSwitch,
  updateComputerUsePolicy,
  type ComputerUseMode,
  type ComputerUseStatus,
  type FocusLockWindow,
} from "../lib/computerUse";
import { projectName, type MemoryProject } from "../lib/memory";
import { ZoomControl, type PanelProps } from "./Terminal";
import { BenchmarkSuitePanel } from "./BenchmarkSuitePanel";
import { ExternalTools } from "./ExternalTools";
import { CloudSettings, DownloadsPanel, HardwarePanel, ModelsPanel } from "./CorePanels";
import { MediaStrip } from "./Media";
import { LocalChat } from "./LocalChat";
import { Studio3DWorkspace } from "./Studio3DWorkspace";

function toMillis(timestamp: number): number {
  return timestamp > 1e11 ? timestamp : Math.round(timestamp * 1000);
}

function shortDate(timestamp: number): string {
  const ms = toMillis(timestamp);
  if (!Number.isFinite(ms) || ms <= 0) return "—";
  return new Date(ms).toLocaleString(undefined, { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function Switch({label,options,active,select}:{label:string;options:string[];active:number;select:(n:number)=>void}){
  return <div className="switch" role="group" aria-label={label}>{options.map((name,i)=>
    <button key={name} onClick={()=>select(i)} aria-pressed={i===active}>{name}</button>)}</div>
}

function Prompt(w:PanelProps){
  const [aspect,setAspect]=useState(0);
  const [mode,setMode]=useState(0);
  const [view,setView]=useState(false);
  const [url,setUrl]=useState("");
  const names=sections();
  const video=w.page==="videos",clone=w.page==="clone",photo=w.page==="images";
  const hint=video?t("Describe the shot and the camera movement…"):photo?t("Describe the subject, lighting and composition…"):t("Describe the layout and interactions…");
  const title=clone?t("Source"):video?t("Video prompt"):t("Image prompt");
  const files=w.media.items;
  const reference=files.find(item=>item.kind===(video&&mode!==1?"video":"image"))??files[0];
  const options=video?[t("Text"),t("Keyframes"),t("Reference")]:photo?[t("Text"),t("Reference")]:[t("Address"),t("Screenshot")];
  const accept=video&&mode!==1?"video":"image";
  const canView=!!(w.draft.trim()||files.length||url.trim());
  return <div className={"composer "+w.page}>
    <div className="command-row">
      <b className="pink">{names[w.page]}</b>
      <div>
        <div className="prompt-mode"><span>{title}</span> <i>·</i>
          <Switch label={title} options={options} active={mode} select={setMode}/>
        </div>
        {clone&&mode===0&&<input className="address" type="text" aria-label={t("Site address")} value={url} placeholder="https://" onChange={e=>setUrl(e.target.value)}/>}
        {view?<pre className="prompt-text">{w.draft||"—"}</pre>:
          <textarea rows={3} aria-label={title} placeholder={hint} value={w.draft} onChange={e=>w.write(e.target.value)}
            onKeyDown={e=>{if(e.ctrlKey&&e.key==="Enter"&&canView)setView(true)}}/>}
      </div>
    </div>
      {!clone&&<div className="command-row ratio"><b>{t("Format")}</b>
        <Switch label={t("Format")} options={video?["16:9","9:16","1:1"]:["1:1","16:9","9:16","4:3"]} active={aspect} select={setAspect}/>
      </div>}
      <div className="visual-space">
        {reference?<button className="visual-preview" onClick={()=>w.media.preview(reference.id)} title={reference.name}>
          {reference.kind==="image"?<img src={reference.url} alt={reference.name}/>:<video muted playsInline src={reference.url} preload="metadata"/>}
          <span><Eye/>{t("Open preview")}</span>
        </button>:<button className="attach-target" onClick={()=>w.media.openPicker(accept)}>
          {accept==="video"?<Film/>:<ImagePlus/>}
          <span>{accept==="video"?t("Import video"):video?t("Add keyframes"):t("Import photo")}</span>
          <small>{t("Or drop photos and videos here")}</small>
        </button>}
      </div>
    <div className="composer-end">
      <MediaStrip media={w.media}/>
      <div className="action-row">
        <button onClick={()=>w.media.openPicker()}><Paperclip/>{t("Attach")}</button>
        <button onClick={()=>w.media.openPicker("image")}><ImagePlus/>{t("Photo")}</button>
        <button onClick={()=>w.media.openPicker("video")}><Film/>{t("Video")}</button>
        <button className="review" onClick={()=>setView(!view)} disabled={!canView&&!view}>{view?<Pencil/>:<Eye/>}{view?t("Edit"):t("Preview")}</button>
      </div>
    </div>
  </div>
}

function Row({name,detail}:{name:string;detail:React.ReactNode}){
 return <div className="config-row"><span>{name}</span><div>{detail}</div></div>
}

function Settings(w:PanelProps){
  const ctxIdx = Math.max(0, CONTEXT_SIZES.indexOf(w.chat.contextSize as typeof CONTEXT_SIZES[number]));
  const idleIdx = Math.max(0, IDLE_UNLOAD_OPTIONS.indexOf(w.chat.idleUnloadMinutes as typeof IDLE_UNLOAD_OPTIONS[number]));
  const [cuStatus, setCuStatus] = useState<ComputerUseStatus | null>(null);
  const [cuDomains, setCuDomains] = useState("");
  const [cuWindows, setCuWindows] = useState<FocusLockWindow[]>([]);
  const [cuBusy, setCuBusy] = useState(false);
  const [cuNotice, setCuNotice] = useState("");

  async function loadComputerUse() {
    if (!nativeChat) return;
    const st = await getComputerUseStatus();
    if (st) {
      setCuStatus(st);
      setCuDomains((st.policy.allowed_domains ?? []).join(", "));
    }
  }

  async function refreshWindows() {
    if (!nativeChat) return;
    setCuBusy(true);
    try {
      const res = await listDesktopWindows();
      setCuWindows(res.windows ?? []);
    } catch { /* ignore */ }
    finally { setCuBusy(false); }
  }

  useEffect(() => {
    if (nativeChat) {
      void loadComputerUse();
    }
  }, []);

  return <div className="terminal-list">
    <h3>{t("Interface")}</h3>
    <Row name={t("Language")} detail={<Switch label={t("Language")} options={["Italiano","English"]} active={getLang()==="it"?0:1} select={n=>w.language(n===0?"it":"en")}/>}/>
    <Row name={t("Zoom")} detail={<ZoomControl zoom={w.zoom} setZoom={w.setZoom}/>}/>
    <Row name={t("Animation")} detail={<Switch label={t("Animation")} options={[t("On"),t("Off")]} active={w.playing?0:1} select={i=>{if((i===0)!==w.playing)w.toggle()}}/>}/>
    <Row name={t("Startup")} detail={<button className="green" onClick={w.replay}>{t("Replay intro")} ↗</button>}/>
    <h3>{t("Model runtime")}</h3>
    <Row name={t("Backend")} detail={<select className="settings-select" aria-label={t("Backend")} value={w.chat.backend}
      onChange={e=>w.chat.setBackend(e.target.value as BackendId)}>
      {w.chat.backends.map(b=><option key={b.id} value={b.id}>{b.label}</option>)}
    </select>}/>
    <Row name={t("Context window")} detail={<Switch label={t("Context window")} options={CONTEXT_SIZES.map(formatContextLabel)}
      active={ctxIdx} select={i=>w.chat.setContextSize(CONTEXT_SIZES[i]!)}/>}/>
    <Row name={t("Auto-unload VRAM")} detail={<Switch label={t("Auto-unload VRAM")}
      options={IDLE_UNLOAD_OPTIONS.map(m=>m===0?t("Off"):`${m}m`)}
      active={idleIdx} select={i=>void w.chat.setIdleUnloadMinutes(IDLE_UNLOAD_OPTIONS[i]!)}/>}/>
    {nativeChat && <Row name="VRAM" detail={w.chat.runtimeStatus.loaded
      ? <button className="green" onClick={()=>void w.chat.unloadModel()}><Power/>{t("Unload VRAM")} ({w.chat.runtimeStatus.model})</button>
      : <span>{t("VRAM idle")}</span>}/>}
    {nativeChat && <>
      <h3>Computer Use</h3>
      <Row
        name={t("Status")}
        detail={<div className="core-inline-controls">
          <span className="autotune-inline-note active"><ShieldCheck size={14}/>{t("Always active (Computer Use & Blender MCP)")}</span>
          <button
            type="button"
            className="core-btn"
            disabled={cuBusy}
            onClick={() => {
              const next = !(cuStatus?.policy.kill_switch_active ?? false);
              setCuBusy(true);
              void toggleComputerKillSwitch(next, next ? "Kill-Switch attivato da Impostazioni" : "")
                .then(() => loadComputerUse())
                .then(() => setCuNotice(next ? t("Kill-Switch active: interactive actions frozen.") : t("Computer Use resumed.")))
                .finally(() => setCuBusy(false));
            }}
          >
            <OctagonAlert size={14}/>
            {cuStatus?.policy.kill_switch_active ? t("Resume agent") : t("Kill-Switch")}
          </button>
        </div>}
      />
      <Row
        name={t("Security mode")}
        detail={<select
          className="settings-select"
          aria-label={t("Security mode")}
          value={cuStatus?.policy.mode ?? "assisted"}
          disabled={cuBusy}
          onChange={event => {
            const mode = event.target.value as ComputerUseMode;
            setCuBusy(true);
            void updateComputerUsePolicy({ enabled: true, mode })
              .then(() => loadComputerUse())
              .then(() => setCuNotice(""))
              .finally(() => setCuBusy(false));
          }}
        >
          <option value="read_only">{t("Read-only (snapshot only)")}</option>
          <option value="assisted">{t("Assisted (approvals)")}</option>
          <option value="trusted_session">{t("Trusted session")}</option>
        </select>}
      />
      <Row
        name={t("Allowed domains")}
        detail={<div className="core-inline-controls">
          <input
            className="settings-select"
            type="text"
            aria-label={t("Allowed domains")}
            placeholder="github.com, localhost"
            value={cuDomains}
            onChange={event => setCuDomains(event.target.value)}
          />
          <button
            type="button"
            className="core-btn green"
            disabled={cuBusy}
            onClick={() => {
              const domains = parseDomainList(cuDomains);
              setCuBusy(true);
              void updateComputerUsePolicy({ enabled: true, allowed_domains: domains })
                .then(() => loadComputerUse())
                .then(() => setCuNotice(t("Allowed domains updated.")))
                .finally(() => setCuBusy(false));
            }}
          >{t("Save")}</button>
        </div>}
      />
      <Row
        name={t("Focus Lock")}
        detail={<div className="core-inline-controls">
          <select
            className="settings-select"
            aria-label={t("Focus Lock")}
            value={cuStatus?.policy.focus_lock_window ? String(cuStatus.policy.focus_lock_window.hwnd) : ""}
            disabled={cuBusy}
            onChange={event => {
              const raw = event.target.value;
              setCuBusy(true);
              if (!raw) {
                void runDesktopAction({ action: "clear_focus_lock" })
                  .then(() => loadComputerUse())
                  .finally(() => setCuBusy(false));
                return;
              }
              const hwnd = Number(raw);
              const win = cuWindows.find(item => item.hwnd === hwnd);
              void runDesktopAction({ action: "set_focus_lock", hwnd, title: win?.title, process: win?.process })
                .then(() => loadComputerUse())
                .finally(() => setCuBusy(false));
            }}
          >
            <option value="">{t("No window lock")}</option>
            {cuStatus?.policy.focus_lock_window && !cuWindows.some(item => item.hwnd === cuStatus.policy.focus_lock_window?.hwnd) && (
              <option value={String(cuStatus.policy.focus_lock_window.hwnd)}>
                {cuStatus.policy.focus_lock_window.title}
              </option>
            )}
            {cuWindows.map(win => (
              <option key={win.hwnd} value={String(win.hwnd)}>
                {(win.process ? `${win.process} · ` : "") + win.title.slice(0, 48)}
              </option>
            ))}
          </select>
          <button type="button" className="core-btn" disabled={cuBusy} onClick={() => void refreshWindows()}>
            <RefreshCw size={14}/>{t("Refresh windows")}
          </button>
        </div>}
      />
      {cuNotice && <p className="muted">{cuNotice}</p>}
    </>}
    {nativeChat && <ExternalTools servers={w.chat.toolServers} show={w.chat.setToolServers}/>}
    <CloudSettings
      onCloudChanged={w.chat.refreshCloudModels}
    />
    <h3>{t("Local files")}</h3>
    <p>{t("Files and drafts stay in memory until you reload or close this window.")}</p>
    <MediaStrip media={w.media}/>
    <button className="green" onClick={()=>w.media.openPicker()}><Paperclip/>{t("Select photos and videos")}</button>
  </div>
}

const REMEMBERED_PREVIEW = 3;

function RememberedProject({project,name,forget}:{project:MemoryProject;name:string;forget:()=>Promise<void>}){
  const [all,showAll]=useState(false);
  const [asking,ask]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const lines=all?project.remembered:project.remembered.slice(0,REMEMBERED_PREVIEW);
  const older=project.remembered_count-project.remembered.length;
  async function remove(){
    setBusy(true);setError("");
    try{ await forget(); }catch{ setBusy(false);setError(t("The memory was not deleted. Try again.")); }
  }
  return <article className="memory-project">
    <header>
      <h3 title={projectName(project.project_key)?project.project_key.replace(/^(folder|github):/,""):undefined}>{name}</h3>
      <small>{project.chats===1?t("1 chat"):t("{n} chats",{n:project.chats})} · {shortDate(project.updated_at)}</small>
      {!asking&&<button type="button" className="memory-forget" onClick={()=>ask(true)}><Trash2 size={14}/>{t("Delete memory")}</button>}
    </header>
    {asking&&<div className="sidebar-confirm-delete" role="alert">
      <span>{t("Prism will forget what it learned here. Chats and files stay.")}</span>
      <div>
        <button type="button" className="danger" disabled={busy} onClick={()=>void remove()}>{t("Delete memory")}</button>
        <button type="button" disabled={busy} onClick={()=>ask(false)}>{t("Cancel")}</button>
      </div>
    </div>}
    {error&&<p role="alert">{error}</p>}
    {project.goal&&<p className="memory-goal"><b>{t("Goal")}:</b> {project.goal}</p>}
    {!!lines.length&&<ul>{lines.map((line,i)=><li key={`${line.at}-${i}`}>{line.text}</li>)}</ul>}
    {project.remembered.length>REMEMBERED_PREVIEW&&<button type="button" className="memory-more" aria-expanded={all} onClick={()=>showAll(!all)}>
      {all?t("Show less"):t("Show all ({n})",{n:project.remembered.length})}</button>}
    {all&&older>0&&<p className="muted">{t("And {n} older ones.",{n:older})}</p>}
  </article>
}

function BrainMemory(w:PanelProps){
  const [filter, search] = useState("");
  const refreshMemory = w.chat.refreshMemoryState;
  useEffect(() => { void refreshMemory(); }, [refreshMemory]);

  const projects = w.chat.rememberedProjects;
  const nameOf = (project: MemoryProject) => projectName(project.project_key)
    || w.chat.sessions.find(session => session.id === project.scope_id || project.project_key.endsWith(session.id))?.title || t("Chat without a project");
  const query = filter.trim().toLowerCase();
  const found = (projects ?? []).filter(project => !query || nameOf(project).toLowerCase().includes(query)
    || project.goal.toLowerCase().includes(query) || project.remembered.some(line => line.text.toLowerCase().includes(query)));

  return <div className="terminal-list">
    <p>{t("Prism remembers by itself what matters in each project and uses it when you need it. There is nothing to set up.")}</p>
    {(projects?.length ?? 0) > 3 && <div className="finder"><Search/><input type="text" placeholder={t("Search…")} aria-label={t("Search…")} value={filter} onChange={e=>search(e.target.value)}/>
      {filter&&<button title={t("Clear")} onClick={()=>search("")}><X/></button>}</div>}
    {found.map(project => <RememberedProject key={project.scope_id} project={project} name={nameOf(project)}
      forget={() => w.chat.forgetProject(project.scope_id)}/>)}
    {!found.length && <p className="list-end">○ {query ? t("No matches.") : nativeChat && !projects ? t("Reading the memory…") : t("Nothing yet. Start a chat: what matters will appear here.")}</p>}
    {!!projects?.length && <div className="session-footer">
      <button type="button" onClick={()=>w.go("graph")}>{t("See the links")} <ArrowUpRight/></button>
    </div>}
  </div>;
}

function Library(w:PanelProps){
  const [index,select]=useState(0);
  const [filter,search]=useState("");
  const names=sections();
  const all=t("All");
  const list={
    models:{tabs:[all,t("Local"),t("Installed")],columns:[t("Model"),t("Size"),t("Context"),t("Fit")],empty:t("The catalog is offline.")},
    downloads:{tabs:[t("Queue"),t("Completed")],columns:[t("File"),t("Size"),t("Speed"),t("Progress")],empty:t("No downloads to display.")},
    logs:{tabs:[all,t("Warnings"),t("Errors")],columns:[t("Time"),t("Source"),t("Level"),t("Event")],empty:t("No events to display.")},
  };
  if(w.page==="settings")return <Settings {...w}/>;
  if(w.page==="hardware")return <HardwarePanel {...w}/>;
  if(w.page==="models")return <ModelsPanel {...w}/>;
  if(w.page==="downloads")return <DownloadsPanel {...w}/>;
  if(w.page==="benchmarks")return <BenchmarkSuitePanel {...w}/>;
  if(w.page==="brain")return <BrainMemory {...w}/>;
  const description=list[w.page as keyof typeof list];
  return <div className="terminal-list">
    <Switch label={names[w.page]} active={index} select={select} options={description.tabs}/>
    <div className="finder"><Search/><input type="text" placeholder={t("Search…")} aria-label={t("Search…")} value={filter} onChange={e=>search(e.target.value)}/>
      {filter&&<button title={t("Clear")} onClick={()=>search("")}><X/></button>}</div>
    <div className="columns">{description.columns.map(name=><span key={name}>{name}</span>)}</div>
    <p className="list-end">○ {filter?t("No matches."):description.empty}</p>
  </div>
}
export function WorkspaceBody(w:PanelProps){
  if (w.page === "chat") return <LocalChat {...w}/>;
  if (w.page === "studio3d") return <Studio3DWorkspace {...w}/>;
  return ["images","videos","clone"].includes(w.page)?<Prompt {...w}/>:<Library {...w}/>
}
