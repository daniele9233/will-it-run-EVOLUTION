import { useState } from "react";
import { ArrowUpRight, Eye, Film, ImagePlus, Paperclip, Pencil, Power, Search, X } from "lucide-react";
import { getLang,t } from "../lib/i18n";
import { sections } from "../lib/nav";
import { CONTEXT_SIZES, IDLE_UNLOAD_OPTIONS, formatContextLabel, nativeChat, type BackendId, type ChatSession, type ContextStrategy } from "../lib/chat";
import { MEMORY_ENGINES, type MemoryEngineChoice } from "../lib/memory";
import { ZoomControl, type PanelProps } from "./Terminal";
import { CloudEccSettings, DownloadsPanel, HardwarePanel, ModelsPanel } from "./CorePanels";
import { MediaStrip } from "./Media";
import { LocalChat } from "./LocalChat";

function shortProject(session: ChatSession): string {
  if (session.folder) return session.folder;
  if (session.project) {
    const parts = session.project.location.replace(/\\/g, "/").split("/").filter(Boolean);
    return session.project.kind === "github" ? session.project.location : (parts.at(-1) ?? session.project.location);
  }
  if (session.blenderUsed) return "Blender";
  return session.modelName || "—";
}

function shortDate(timestamp: number): string {
  return new Date(timestamp).toLocaleString(undefined, { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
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
  const strategies: ContextStrategy[] = ["truncate", "sliding", "summarize"];
  const strategyLabels = [t("Truncation"), t("Sliding window"), t("Auto-summarize")];
  const ctxIdx = Math.max(0, CONTEXT_SIZES.indexOf(w.chat.contextSize as typeof CONTEXT_SIZES[number]));
  const idleIdx = Math.max(0, IDLE_UNLOAD_OPTIONS.indexOf(w.chat.idleUnloadMinutes as typeof IDLE_UNLOAD_OPTIONS[number]));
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
    <Row name={t("Long context")} detail={<Switch label={t("Long context")} options={strategyLabels}
      active={Math.max(0, strategies.indexOf(w.chat.contextStrategy))} select={i=>w.chat.setContextStrategy(strategies[i]!)}/>}/>
    <Row name={t("Auto-unload VRAM")} detail={<Switch label={t("Auto-unload VRAM")}
      options={IDLE_UNLOAD_OPTIONS.map(m=>m===0?t("Off"):`${m}m`)}
      active={idleIdx} select={i=>void w.chat.setIdleUnloadMinutes(IDLE_UNLOAD_OPTIONS[i]!)}/>}/>
    <Row name={t("Memory engine")} detail={<Switch label={t("Memory engine")}
      options={MEMORY_ENGINES.map(m=>m.short)}
      active={Math.max(0, MEMORY_ENGINES.findIndex(m=>m.id===w.chat.memoryEngine))}
      select={i=>void w.chat.setMemoryEngine(MEMORY_ENGINES[i]!.id as MemoryEngineChoice)}/>}/>
    {nativeChat && <Row name="VRAM" detail={w.chat.runtimeStatus.loaded
      ? <button className="green" onClick={()=>void w.chat.unloadModel()}><Power/>{t("Unload VRAM")} ({w.chat.runtimeStatus.model})</button>
      : <span>{t("VRAM idle")}</span>}/>}
    <CloudEccSettings
      onCloudChanged={w.chat.refreshCloudModels}
      activeEccIds={w.chat.activeEccIds}
      setActiveEccIds={w.chat.setActiveEccIds}
    />
    <h3>{t("Local files")}</h3>
    <p>{t("Files and drafts stay in memory until you reload or close this window.")}</p>
    <MediaStrip media={w.media}/>
    <button className="green" onClick={()=>w.media.openPicker()}><Paperclip/>{t("Select photos and videos")}</button>
  </div>
}
function Library(w:PanelProps){
  const [index,select]=useState(0);
  const [filter,search]=useState("");
  const [mode,choose]=useState(0);
  const [length,steps]=useState(1);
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
  if(w.page==="benchmarks"||w.page==="arena"){
    const arena=w.page==="arena", tabs=arena?[t("New challenge"),t("Ranking"),t("Comparison")]:[t("New test"),t("History")];
    return <div className="terminal-list">
      <Switch label={names[w.page]} options={tabs} active={index} select={select}/>
      {index===0?<>
        <h3>{arena?t("Participants"):t("Model")}</h3>
        {(arena?["A","B"]:[""]).map(k=><Row key={k} name={t("Model")+" "+k} detail={<button onClick={()=>w.go("models")}>{t("Catalog")} <ArrowUpRight/></button>}/>)}
        <h3>{t("Test setup")}</h3>
        <Row name={arena?t("Test"):t("Mode")} detail={<Switch label={t("Mode")} active={mode} select={choose}
          options={arena?[t("Quick"),t("Standard"),t("Full")]:[t("Text"),t("Code")]}/>}/>
        <Row name={t("Context")} detail={<Switch label={t("Context")} options={["4K","8K","16K","32K"]} active={length} select={steps}/>}/>
      </>:<><h3>{tabs[index]}</h3><p>○ {t("No results to display.")}</p></>}
    </div>
  }
  if(w.page==="brain"){
    const query=filter.trim().toLowerCase();
    type MemoryItem = { id: string; sessionId: string; name: string; project: string; kind: string; updated: number };
    const items: MemoryItem[] = index===0
      ? (() => {
          const map = new Map<string, MemoryItem & { count: number }>();
          for (const session of w.chat.sessions) {
            const key = session.project ? `${session.project.kind}:${session.project.location}` : session.blenderUsed ? "blender" : `model:${session.modelName || "chat"}`;
            const name = shortProject(session);
            const project = session.project ? session.project.location : session.blenderUsed ? "Blender" : (session.modelName || t("Local chat"));
            const existing = map.get(key);
            if (!existing) {
              map.set(key, { id: key, sessionId: session.id, name, project, kind: "1 chat", updated: session.updatedAt, count: 1 });
            } else {
              existing.count++;
              existing.kind = `${existing.count} chat`;
              if (session.updatedAt > existing.updated) {
                existing.updated = session.updatedAt;
                existing.sessionId = session.id;
              }
            }
          }
          return [...map.values()];
        })()
      : index===1
        ? w.chat.sessions.flatMap(session => session.messages
            .filter(msg => msg.role === "user")
            .map((msg, idx) => ({
              id: `${session.id}:${idx}`,
              sessionId: session.id,
              name: msg.content.replace(/\s+/g, " ").trim().slice(0, 72),
              project: shortProject(session),
              kind: session.modelName || t("Local chat"),
              updated: session.updatedAt,
            })))
        : w.chat.sessions.map(session => ({
            id: session.id,
            sessionId: session.id,
            name: session.title,
            project: shortProject(session),
            kind: `${session.messages.length} msg`,
            updated: session.updatedAt,
          }));
    const filtered = query ? items.filter(item =>
      item.name.toLowerCase().includes(query) || item.project.toLowerCase().includes(query) || item.kind.toLowerCase().includes(query)
    ) : items;
    const task = w.chat.memoryInspectState?.task_state;
    const activeDecisions = task?.decisions.filter(d => d.status === "active") ?? [];
    const supersededDecisions = task?.decisions.filter(d => d.status === "superseded") ?? [];
    const activeConstraints = task?.active_constraints.filter(c => c.status === "active") ?? [];
    return <div className="terminal-list">
      {nativeChat && <>
        <Row name={t("Memory engine")} detail={<Switch label={t("Memory engine")}
          options={MEMORY_ENGINES.map(m => m.short)}
          active={Math.max(0, MEMORY_ENGINES.findIndex(m => m.id === w.chat.memoryEngine))}
          select={i => void w.chat.setMemoryEngine(MEMORY_ENGINES[i]!.id as MemoryEngineChoice)}/>}/>
        {task && <div className="memory-anchor-card">
          <div className="pair tiny">
            <strong>ACTIVE_TASK_STATE</strong>
            <em>
              epoch #{task.state_epoch} · T{task.last_turn_id}
              {w.chat.memoryInspectState?.is_project_scoped && ` · ${w.chat.memoryInspectState.linked_sessions_count ?? 1} chat`}
              {w.chat.memoryInspectState?.neural_embedder_active && " · ONNX"}
            </em>
          </div>
          {task.current_goal && <p><b>{t("Current goal")}:</b> {task.current_goal}</p>}
          {activeConstraints.length > 0 && <p><b>{t("Constraints")}:</b> {activeConstraints.map(c => c.text).join(" · ")}</p>}
          {activeDecisions.length > 0 && <p><b>{t("Decisions")}:</b> {activeDecisions.map(d => `${d.key}=${d.value}`).join(" · ")}</p>}
          {supersededDecisions.length > 0 && <p className="muted"><b>{t("Superseded")}:</b> {supersededDecisions.map(d => `${d.key}=${d.value}`).join(" · ")}</p>}
        </div>}
      </>}
      <Switch label={names.brain} active={index} select={select} options={[t("Projects"),t("Notes"),t("Decisions")]}/>
      <div className="finder"><Search/><input type="text" placeholder={t("Search…")} aria-label={t("Search…")} value={filter} onChange={e=>search(e.target.value)}/>
        {filter&&<button title={t("Clear")} onClick={()=>search("")}><X/></button>}</div>
      <div className="columns">{[t("Name"),t("Project"),t("Type"),t("Updated")].map(name=><span key={name}>{name}</span>)}</div>
      {filtered.length ? <div className="session-rows">
        {filtered.map(item=><div key={item.id} className="session-row">
          <button type="button" className="session-main" onClick={()=>{w.chat.openSession(item.sessionId);w.go("chat");}}>
            <span className="session-title" title={item.name}>{item.name}</span>
            <span className="session-meta" title={item.project}>{item.project}</span>
            <span className="session-meta">{item.kind}</span>
            <span className="session-status">{shortDate(item.updated)}</span>
          </button>
        </div>)}
      </div> : <p className="list-end">○ {filter?t("No matches."):t("No project memory is connected.")}</p>}
      <div className="session-footer">
        {nativeChat && <button type="button" className="green" disabled={w.chat.memoryBusy || w.chat.memoryEngine === "off"} onClick={()=>void w.chat.consolidateMemory()}>{t("Consolidate memory")}</button>}
        <button type="button" onClick={()=>w.go("graph")}>{t("Active memory graph")} <ArrowUpRight/></button>
        <button type="button" onClick={()=>w.go("chat")}>{t("Open chat")} <ArrowUpRight/></button>
      </div>
    </div>;
  }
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
  return ["images","videos","clone"].includes(w.page)?<Prompt {...w}/>:<Library {...w}/>
}
