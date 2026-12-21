import { useEffect, useState } from "react";
import { ArrowUpRight, Eye, Film, ImagePlus, OctagonAlert, Paperclip, Pencil, Plus, Power, RefreshCw, Search, ShieldCheck, X } from "lucide-react";
import { getLang,t } from "../lib/i18n";
import { sections } from "../lib/nav";
import { CONTEXT_SIZES, IDLE_UNLOAD_OPTIONS, formatContextLabel, nativeChat, type BackendId, type ChatSession, type ContextStrategy } from "../lib/chat";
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
import { MEMORY_ENGINES, type MemoryEngineChoice } from "../lib/memory";
import { ZoomControl, type PanelProps } from "./Terminal";
import { BenchmarkSuitePanel } from "./BenchmarkSuitePanel";
import { CloudSettings, DownloadsPanel, HardwarePanel, ModelsPanel } from "./CorePanels";
import { MediaStrip } from "./Media";
import { LocalChat } from "./LocalChat";
import { Studio3DWorkspace } from "./Studio3DWorkspace";

function shortProject(session: ChatSession): string {
  if (session.folder) return session.folder;
  if (session.project) {
    const parts = session.project.location.replace(/\\/g, "/").split("/").filter(Boolean);
    return session.project.kind === "github" ? session.project.location : (parts.at(-1) ?? session.project.location);
  }
  if (session.blenderUsed) return "Blender";
  return session.modelName || "—";
}

function formatProjectKey(projectKey: string): string {
  if (!projectKey || projectKey === "default") return t("Local chat");
  if (projectKey.startsWith("github:")) return projectKey.slice("github:".length);
  const raw = projectKey.startsWith("folder:") ? projectKey.slice("folder:".length) : projectKey;
  const parts = raw.replace(/\\/g, "/").split("/").filter(Boolean);
  return parts.at(-1) ?? raw;
}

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
  const strategies: ContextStrategy[] = ["truncate", "sliding", "summarize"];
  const strategyLabels = [t("Truncation"), t("Sliding window"), t("Auto-summarize")];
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
    <CloudSettings
      onCloudChanged={w.chat.refreshCloudModels}
    />
    <h3>{t("Local files")}</h3>
    <p>{t("Files and drafts stay in memory until you reload or close this window.")}</p>
    <MediaStrip media={w.media}/>
    <button className="green" onClick={()=>w.media.openPicker()}><Paperclip/>{t("Select photos and videos")}</button>
  </div>
}

function BrainMemory(w:PanelProps){
  const [index, select] = useState(0);
  const [filter, search] = useState("");
  const [noteDraft, setNoteDraft] = useState("");
  const names = sections();
  const refreshMemory = w.chat.refreshMemoryState;

  useEffect(() => {
    if (nativeChat) {
      void refreshMemory();
    }
  }, [refreshMemory]);

  const query = filter.trim().toLowerCase();
  const overview = w.chat.memoryOverviewState;
  type MemoryRow = { id: string; sessionId: string; name: string; project: string; kind: string; updated: number };

  const notesRows: MemoryRow[] = (() => {
    const rows: MemoryRow[] = [];
    const seen = new Set<string>();
    const addUnique = (row: MemoryRow, dedupeKey: string) => {
      if (!row.name.trim() || seen.has(dedupeKey)) return;
      seen.add(dedupeKey);
      rows.push(row);
    };
    for (const item of overview?.memories ?? []) {
      const clean = item.content.replace(/\s+/g, " ").trim();
      addUnique({
        id: `mem:${item.id}`,
        sessionId: item.session_id,
        name: clean,
        project: formatProjectKey(item.project_key),
        kind: item.fact_key ? `fact:${item.fact_key}` : item.memory_type,
        updated: toMillis(item.created_at),
      }, `mem:${clean.toLowerCase().slice(0, 96)}`);
    }
    for (const turn of overview?.recent_turns ?? []) {
      if (turn.role !== "user") continue;
      const clean = turn.content.replace(/\s+/g, " ").trim();
      addUnique({
        id: `turn:${turn.id}`,
        sessionId: turn.origin_session_id || turn.session_id,
        name: clean,
        project: formatProjectKey(turn.project_key),
        kind: t("Chat"),
        updated: toMillis(turn.created_at),
      }, `turn:${clean.toLowerCase().slice(0, 96)}`);
    }
    for (const session of w.chat.sessions) {
      session.messages
        .filter(msg => msg.role === "user")
        .forEach((msg, idx) => {
          const clean = msg.content.replace(/\s+/g, " ").trim();
          addUnique({
            id: `local:${session.id}:${idx}`,
            sessionId: session.id,
            name: clean,
            project: shortProject(session),
            kind: session.modelName || t("Local chat"),
            updated: session.updatedAt,
          }, `turn:${clean.toLowerCase().slice(0, 96)}`);
        });
    }
    return rows.sort((a, b) => b.updated - a.updated);
  })();

  const projectRows: MemoryRow[] = (() => {
    const map = new Map<string, MemoryRow & { count: number; memCount: number }>();
    for (const session of w.chat.sessions) {
      const key = session.project ? `${session.project.kind}:${session.project.location}` : session.blenderUsed ? "blender" : `model:${session.modelName || "chat"}`;
      const name = shortProject(session);
      const project = session.project ? session.project.location : session.blenderUsed ? "Blender" : (session.modelName || t("Local chat"));
      const existing = map.get(key);
      if (!existing) {
        map.set(key, { id: key, sessionId: session.id, name, project, kind: "1 chat", updated: session.updatedAt, count: 1, memCount: 0 });
      } else {
        existing.count++;
        existing.kind = `${existing.count} chat`;
        if (session.updatedAt > existing.updated) {
          existing.updated = session.updatedAt;
          existing.sessionId = session.id;
        }
      }
    }
    for (const ms of overview?.sessions ?? []) {
      const key = ms.project_key || ms.session_id;
      const updated = toMillis(ms.updated_at);
      const existing = map.get(key);
      const statsLabel = `${ms.turn_count} msg · ${ms.active_memories} mem`;
      if (!existing) {
        map.set(key, {
          id: `sql:${ms.session_id}`,
          sessionId: ms.session_id,
          name: formatProjectKey(ms.project_key),
          project: ms.project_key === "default" ? t("Local chat") : ms.project_key,
          kind: statsLabel,
          updated,
          count: 1,
          memCount: ms.active_memories,
        });
      } else {
        existing.memCount += ms.active_memories;
        existing.kind = `${existing.count} chat · ${existing.memCount} mem`;
        if (updated > existing.updated) existing.updated = updated;
      }
    }
    return [...map.values()].sort((a, b) => b.updated - a.updated);
  })();

  const decisionRows: MemoryRow[] = (() => {
    const rows: MemoryRow[] = [];
    const seen = new Set<string>();
    const states = overview?.task_states ?? [];
    for (const st of states) {
      const proj = formatProjectKey(st.project_key);
      const ts = toMillis(st.updated_at);
      for (const d of st.decisions) {
        const key = `dec:${st.project_key}:${d.key}:${d.value}:${d.status}`;
        if (seen.has(key)) continue;
        seen.add(key);
        rows.push({
          id: key,
          sessionId: st.session_id,
          name: `${d.key} = ${d.value}`,
          project: proj,
          kind: d.status === "superseded" ? t("Superseded") : t("Decisions"),
          updated: ts,
        });
      }
      for (const c of st.active_constraints) {
        const key = `con:${st.project_key}:${c.text}`;
        if (seen.has(key)) continue;
        seen.add(key);
        rows.push({
          id: key,
          sessionId: st.session_id,
          name: c.text,
          project: proj,
          kind: t("Constraints"),
          updated: ts,
        });
      }
      if (st.current_goal) {
        const key = `goal:${st.project_key}:${st.current_goal}`;
        if (!seen.has(key)) {
          seen.add(key);
          rows.push({
            id: key,
            sessionId: st.session_id,
            name: st.current_goal,
            project: proj,
            kind: t("Current goal"),
            updated: ts,
          });
        }
      }
    }
    for (const session of w.chat.sessions) {
      rows.push({
        id: `sess:${session.id}`,
        sessionId: session.id,
        name: session.title,
        project: shortProject(session),
        kind: `${session.messages.length} msg`,
        updated: session.updatedAt,
      });
    }
    return rows.sort((a, b) => b.updated - a.updated);
  })();

  const items = index === 0 ? notesRows : index === 1 ? projectRows : decisionRows;
  const filtered = query ? items.filter(item =>
    item.name.toLowerCase().includes(query) || item.project.toLowerCase().includes(query) || item.kind.toLowerCase().includes(query)
  ) : items;

  const inspectTask = w.chat.memoryInspectState?.task_state;
  const hasInspectContent = !!(inspectTask && (
    inspectTask.current_goal || inspectTask.active_constraints.length || inspectTask.decisions.length
  ));
  const fallbackOverviewTask = overview?.task_states.find(st =>
    st.current_goal || st.active_constraints.length || st.decisions.length
  ) ?? null;
  const task = hasInspectContent ? inspectTask : fallbackOverviewTask;
  const activeDecisions = task?.decisions.filter(d => d.status === "active") ?? [];
  const supersededDecisions = task?.decisions.filter(d => d.status === "superseded") ?? [];
  const activeConstraints = task?.active_constraints.filter(c => c.status === "active") ?? [];

  return <div className="terminal-list">
    {nativeChat && <>
      <Row name={t("Memory engine")} detail={<Switch label={t("Memory engine")}
        options={MEMORY_ENGINES.map(m => m.short)}
        active={Math.max(0, MEMORY_ENGINES.findIndex(m => m.id === w.chat.memoryEngine))}
        select={i => void w.chat.setMemoryEngine(MEMORY_ENGINES[i]!.id as MemoryEngineChoice)}/>}/>
      <form
        className="project-create-form memory-note-form"
        onSubmit={event => {
          event.preventDefault();
          const clean = noteDraft.trim();
          if (!clean) return;
          void w.chat.saveMemoryNote(clean).then(ok => {
            if (ok) setNoteDraft("");
          });
        }}
      >
        <input
          type="text"
          value={noteDraft}
          disabled={w.chat.memoryBusy || w.chat.memoryEngine === "off"}
          placeholder={t("Save a persistent note to memory…")}
          aria-label={t("Save a persistent note to memory…")}
          onChange={event => setNoteDraft(event.target.value)}
        />
        <button type="submit" disabled={w.chat.memoryBusy || w.chat.memoryEngine === "off" || !noteDraft.trim()}>
          <Plus size={14}/>{t("Save note")}
        </button>
      </form>
      {task && <div className="memory-anchor-card">
        <div className="pair tiny">
          <strong>ACTIVE_TASK_STATE</strong>
          <em>
            epoch #{task.state_epoch} · T{task.last_turn_id}
            {!hasInspectContent && fallbackOverviewTask ? ` · ${formatProjectKey(fallbackOverviewTask.project_key)}` : ""}
            {hasInspectContent && w.chat.memoryInspectState?.is_project_scoped && ` · ${w.chat.memoryInspectState.linked_sessions_count ?? 1} chat`}
            {w.chat.memoryInspectState?.neural_embedder_active && " · ONNX"}
          </em>
        </div>
        {task.current_goal && <p><b>{t("Current goal")}:</b> {task.current_goal}</p>}
        {activeConstraints.length > 0 && <p><b>{t("Constraints")}:</b> {activeConstraints.map(c => c.text).join(" · ")}</p>}
        {activeDecisions.length > 0 && <p><b>{t("Decisions")}:</b> {activeDecisions.map(d => `${d.key}=${d.value}`).join(" · ")}</p>}
        {supersededDecisions.length > 0 && <p className="muted"><b>{t("Superseded")}:</b> {supersededDecisions.map(d => `${d.key}=${d.value}`).join(" · ")}</p>}
      </div>}
    </>}
    <Switch label={names.brain} active={index} select={select} options={[t("Notes"), t("Projects"), t("Decisions")]}/>
    <div className="finder"><Search/><input type="text" placeholder={t("Search…")} aria-label={t("Search…")} value={filter} onChange={e=>search(e.target.value)}/>
      {filter&&<button title={t("Clear")} onClick={()=>search("")}><X/></button>}</div>
    <div className="columns">{[t("Name"),t("Project"),t("Type"),t("Updated")].map(name=><span key={name}>{name}</span>)}</div>
    {filtered.length ? <div className="session-rows">
      {filtered.map(item=><div key={item.id} className="session-row">
        <button type="button" className="session-main" onClick={()=>{ if (item.sessionId) w.chat.openSession(item.sessionId); w.go("chat"); }}>
          <span className="session-title memory-item-title" title={item.name}>{item.name}</span>
          <span className="session-meta" title={item.project}>{item.project}</span>
          <span className="session-meta">{item.kind}</span>
          <span className="session-status">{shortDate(item.updated)}</span>
        </button>
      </div>)}
    </div> : <p className="list-end">○ {filter?t("No matches."):t("No project memory is connected.")}</p>}
    <div className="session-footer">
      {nativeChat && <button type="button" className="green" disabled={w.chat.memoryBusy || w.chat.memoryEngine === "off"} onClick={()=>void w.chat.consolidateMemory()}>{t("Consolidate memory")}</button>}
      {nativeChat && <button type="button" disabled={w.chat.memoryBusy} onClick={()=>void w.chat.refreshMemoryState()}><RefreshCw size={14}/>{t("Refresh")}</button>}
      <button type="button" onClick={()=>w.go("graph")}>{t("Active memory graph")} <ArrowUpRight/></button>
      <button type="button" onClick={()=>w.go("chat")}>{t("Open chat")} <ArrowUpRight/></button>
    </div>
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
