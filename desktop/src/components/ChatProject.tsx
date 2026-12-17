import { Channel, invoke } from "@tauri-apps/api/core";
import { open } from "@tauri-apps/plugin-dialog";
import { Box, ExternalLink, FileText, FolderOpen, FolderSearch, GitFork, Link2, Monitor, Play, Plus, RotateCcw, Terminal as TerminalIcon, Unlink2, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { chatError, nativeChat, type LocalChatState, type ProjectSnapshot, type ProjectSource } from "../lib/chat";
import { validAttachment, visualKind } from "../lib/chat-attachments";
import { evalScultaScene, getScultaStatus, openScultaOutput, type ScultaExecResult, type ScultaStatus } from "../lib/core";
import { t } from "../lib/i18n";

function extractScultaScript(response: string): string {
  const blocks = [...response.matchAll(/^[ \t]*```(sculta|pipe)[ \t]*\r?\n([\s\S]+?)^[ \t]*```[ \t]*$/gim)]
    .map(match => (match[2] ?? "").trim())
    .filter(code => code.length > 0);
  if (!blocks.length) return "";
  return blocks.sort((a, b) => b.length - a.length)[0]!;
}

interface Repository {
  full_name: string;
  private: boolean;
}

function extractBlenderScript(response: string): string {
  const blocks = [...response.matchAll(/^[ \t]*```([a-zA-Z0-9_-]*)[ \t]*\r?\n([\s\S]+?)^[ \t]*```[ \t]*$/gim)]
    .map(match => ({ lang: (match[1] ?? "").toLowerCase(), code: (match[2] ?? "").trim() }))
    .filter(item => item.code.length > 0);
  if (!blocks.length) return "";
  const bpyBlocks = blocks.filter(item => /\bbpy\b/.test(item.code));
  if (bpyBlocks.length) {
    return bpyBlocks.sort((a, b) => b.code.length - a.code.length)[0]!.code;
  }
  const pyBlocks = blocks.filter(item => item.lang === "python" || item.lang === "py");
  if (pyBlocks.length) {
    return pyBlocks.sort((a, b) => b.code.length - a.code.length)[0]!.code;
  }
  return "";
}

function extractFolderPython(response: string): string {
  const blocks = [...response.matchAll(/^[ \t]*```(?:python|py)[ \t]*\r?\n([\s\S]+?)^[ \t]*```[ \t]*$/gim)]
    .map(match => (match[1] ?? "").trim())
    .filter(code => code.length > 0 && !/\bbpy\b/.test(code));
  if (!blocks.length) return "";
  return blocks.sort((a, b) => b.length - a.length)[0]!;
}

function formatBlenderError(raw: string): string {
  const text = raw.trim();
  if (text.startsWith("{")) {
    try {
      const parsed = JSON.parse(text) as { exception_type?: string; message?: string };
      if (parsed.exception_type || parsed.message) {
        return [parsed.exception_type, parsed.message].filter(Boolean).join(": ");
      }
    } catch { /* fallback to raw */ }
  }
  return chatError(text);
}

function BlenderIcon() {
  // Blender brand mark from Simple Icons.
  return <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
    <path d="M12.51 13.214c.046-.8.438-1.506 1.03-2.006a3.424 3.424 0 0 1 2.212-.79c.85 0 1.631.3 2.211.79.592.5.983 1.206 1.028 2.005.045.823-.285 1.586-.865 2.153a3.389 3.389 0 0 1-2.374.938 3.393 3.393 0 0 1-2.376-.938c-.58-.567-.91-1.33-.865-2.152M7.35 14.831c.006.314.106.922.256 1.398a7.372 7.372 0 0 0 1.593 2.757 8.227 8.227 0 0 0 2.787 2.001 8.947 8.947 0 0 0 3.66.76 8.964 8.964 0 0 0 3.657-.772 8.285 8.285 0 0 0 2.785-2.01 7.428 7.428 0 0 0 1.592-2.762 6.964 6.964 0 0 0 .25-3.074 7.123 7.123 0 0 0-1.016-2.779 7.764 7.764 0 0 0-1.852-2.043h.002L13.566 2.55l-.02-.015c-.492-.378-1.319-.376-1.86.002-.547.382-.609 1.015-.123 1.415l-.001.001 3.126 2.543-9.53.01h-.013c-.788.001-1.545.518-1.695 1.172-.154.665.38 1.217 1.2 1.22V8.9l4.83-.01-8.62 6.617-.034.025c-.813.622-1.075 1.658-.563 2.313.52.667 1.625.668 2.447.004L7.414 14s-.069.52-.063.831zm12.09 1.741c-.97.988-2.326 1.548-3.795 1.55-1.47.004-2.827-.552-3.797-1.538a4.51 4.51 0 0 1-1.036-1.622 4.282 4.282 0 0 1 .282-3.519 4.702 4.702 0 0 1 1.153-1.371c.942-.768 2.141-1.183 3.396-1.185 1.256-.002 2.455.41 3.398 1.175.48.391.87.854 1.152 1.367a4.28 4.28 0 0 1 .522 1.706 4.236 4.236 0 0 1-.239 1.811 4.54 4.54 0 0 1-1.035 1.626"/>
  </svg>;
}

export function ChatProject({ chat }: { chat: LocalChatState }) {
  const [selected, setSelected] = useState("");
  const [endpoint, setEndpoint] = useState("");
  const [panel, setPanel] = useState<"github" | "blender" | "sculta" | null>(null);
  const [scultaStatus, setScultaStatus] = useState<ScultaStatus | null>(null);
  const [scultaDraft, setScultaDraft] = useState<{ response: string; code: string } | null>(null);
  const [scultaView, setScultaView] = useState<"quad" | "iso" | "front" | "top">("quad");
  const [scultaResult, setScultaResult] = useState<ScultaExecResult | null>(null);
  const [repositories, setRepositories] = useState<Repository[] | null>(null);
  const [repository, setRepository] = useState("");
  const [githubFilter, setGithubFilter] = useState("");
  const [deviceCode, setDeviceCode] = useState("");
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const [webFiles, setWebFiles] = useState<Record<string, File>>({});
  const [applied, setApplied] = useState("");
  const [blenderError, setBlenderError] = useState("");
  const [pyError, setPyError] = useState("");
  const [scriptDraft, setScriptDraft] = useState<{ response: string; code: string } | null>(null);
  const folderInput = useRef<HTMLInputElement>(null);
  const authenticating = useRef(false);
  const busy = pending || chat.phase !== null;
  const project = chat.project;
  const entries = project?.snapshot.files ?? [];
  const activeFile = entries.includes(selected) ? selected : entries[0] ?? "";
  const visibleRepos = repositories?.filter(item => item.full_name.toLowerCase().includes(githubFilter.trim().toLowerCase())) ?? [];
  const activeRepo = visibleRepos.some(item => item.full_name === repository) ? repository : visibleRepos[0]?.full_name ?? "";
  const last = chat.messages.at(-1);
  const response = last?.role === "assistant" ? last.content : "";
  const suggested = extractBlenderScript(response);
  const suggestedSculta = extractScultaScript(response);
  const scultaScript = scultaDraft?.response === response ? scultaDraft.code : suggestedSculta;
  const folderPython = project?.source.kind === "folder" && chat.blender === null ? extractFolderPython(response) : "";
  const script = scriptDraft?.response === response ? scriptDraft.code : suggested;
  const hasBpyScript = /\bbpy\b/.test(script);
  const blenderTitle = chat.blender === null ? "Blender" : t("Blender connected");

  useEffect(() => {
    if (!nativeChat) return;
    const ws = project?.source.kind === "folder" ? project.source.location : "";
    void getScultaStatus(chat.sessionId || "default", ws).then(setScultaStatus).catch(() => {});
  }, [chat.sessionId, project?.source.kind, project?.source.location]);

  async function runScultaCode(overrideCode?: string, overrideView?: "quad" | "iso" | "front" | "top") {
    const codeToRun = (overrideCode ?? scultaScript).trim();
    if (!codeToRun) return;
    const viewToUse = overrideView ?? scultaView;
    const ws = project?.source.kind === "folder" ? project.source.location : "";
    setPending(true);
    setStatus("");
    setError("");
    try {
      const res = await evalScultaScene({
        code: codeToRun,
        session_id: chat.sessionId || "default",
        workspace: ws,
        view: viewToUse,
        size: 768,
      });
      setScultaResult(res);
      if (res.ok) {
        setStatus(`Sculta 3D OK (${res.duration_ms.toFixed(0)} ms) → ${res.glb_path}`);
      } else {
        setError(res.error || "Errore esecuzione Sculta.");
      }
    } catch (failure) {
      setError(String(failure));
    } finally {
      setPending(false);
    }
  }

  useEffect(() => () => {
    if (authenticating.current) void invoke("github_cancel_login").catch(() => undefined);
  }, []);

  async function perform(task: () => Promise<void>) {
    setPending(true);
    setStatus("");
    setError("");
    try { await task(); }
    catch (failure) { setError(String(failure)); }
    finally { setPending(false); }
  }

  async function choose(next: ProjectSource) {
    const snapshot = await invoke<ProjectSnapshot>("project_snapshot", { source: next });
    chat.chooseProject({ source: next, snapshot });
    setSelected("");
  }

  function showGithub() {
    if (panel === "github") {
      setPanel(null);
      return;
    }
    setPanel("github");
    void perform(async () => {
      let available: Repository[];
      try {
        available = await invoke<Repository[]>("github_repositories");
      } catch (failure) {
        if (String(failure) !== "github_login_required") throw failure;
        const events = new Channel<string>(code => setDeviceCode(code));
        authenticating.current = true;
        try {
          await invoke("github_login", { events });
        } catch (failure) {
          if (String(failure) === "github_login_cancelled") return;
          throw failure;
        } finally {
          authenticating.current = false;
          setDeviceCode("");
        }
        available = await invoke<Repository[]>("github_repositories");
      }
      setRepositories(available);
      setRepository(project?.source.kind === "github" ? project.source.location : "");
    });
  }

  async function runBlenderScript() {
    setPending(true);
    setStatus("");
    setError("");
    setBlenderError("");
    try {
      const result = await invoke<string>("blender_execute", { endpoint: chat.blender || null, code: script });
      setApplied(script);
      setStatus(result ? t("Blender returned: {result}", { result }) : t("Script executed in Blender."));
    } catch (failure) {
      const message = String(failure);
      setBlenderError(message);
      setError(message);
    } finally {
      setPending(false);
    }
  }

  async function connectBlender(address: string) {
    await invoke<string>("blender_scene", { endpoint: address || null });
    chat.setBlender(address);
    setPanel(null);
  }

  return <div className="chat-source-tools">
    <div className="chat-project-bar">
      {!nativeChat && <input type="file" hidden multiple ref={node => {
        folderInput.current = node;
        if (node) node.webkitdirectory = true;
      }} onChange={event => {
        const files = Array.from(event.currentTarget.files ?? []);
        const location = files[0]?.webkitRelativePath.split("/")[0];
        if (!location) return;
        const paths = new Set<string>();
        const rows: Record<string, File> = {};
        for (const file of files) {
          if (paths.size >= 400) break;
          const relative = file.webkitRelativePath.slice(location.length + 1);
          const pieces = relative.split("/");
          for (let depth = 1; depth < pieces.length; depth++) paths.add(`${pieces.slice(0, depth).join("/")}/`);
          paths.add(relative);
          if (validAttachment(file) && !visualKind(file) && !pieces.some(part => part.startsWith("."))) rows[relative] = file;
        }
        setWebFiles(rows);
        setSelected("");
        const listed = [...paths].sort((a, b) => a.split("/").length - b.split("/").length || a.localeCompare(b));
        chat.chooseProject({ source: { kind: "folder", location },
          snapshot: { entries: listed.slice(0, 400), files: Object.keys(rows).sort(), partial: paths.size >= 400 } });
        event.currentTarget.value = "";
      }}/>}
      <button type="button" disabled={busy} onClick={() => {
        if (!nativeChat) { folderInput.current?.click(); return; }
        void perform(async () => {
          const location = await open({ directory: true, multiple: false, title: t("Choose project folder") });
          if (location) {
            await choose({ kind: "folder", location });
            setPanel(null);
          }
        });
      }}><FolderOpen/>{t("Choose project folder")}</button>
      {nativeChat && <>
        <button type="button" disabled={busy} onClick={showGithub} aria-expanded={panel === "github"}><GitFork/>GitHub</button>
        <button className={`chat-blender-icon${chat.blender === null ? "" : " connected"}`}
          type="button" aria-label={blenderTitle} title={blenderTitle} aria-expanded={panel === "blender"} disabled={busy}
          onClick={() => { setError(""); setStatus(""); setPanel(panel === "blender" ? null : "blender"); }}><BlenderIcon/></button>
        <button className={scultaStatus?.available ? "chat-explorer-btn" : undefined}
          type="button" title={scultaStatus?.available ? `Sculta 3D (${scultaStatus.version || "pronto"})` : "Sculta 3D"}
          aria-expanded={panel === "sculta"} disabled={busy}
          onClick={() => { setError(""); setStatus(""); setPanel(panel === "sculta" ? null : "sculta"); }}>
          <Box/>Sculta 3D
        </button>
      </>}
    </div>
    {panel === "github" && <div className="chat-source-controls">
      {deviceCode && <div className="chat-github-code">
        <label htmlFor="github-device-code">{t("Enter this code on GitHub in the browser")}</label>
        <input id="github-device-code" readOnly value={deviceCode} onFocus={event => event.currentTarget.select()}/>
        <button type="button" onClick={() => void invoke("github_cancel_login").catch(failure => setError(String(failure)))}>{t("Cancel sign-in")}</button>
      </div>}
      {repositories !== null && <>
        <input type="search" aria-label={t("Search GitHub repositories")} placeholder={t("Search GitHub repositories")}
          value={githubFilter} disabled={busy} onChange={event => setGithubFilter(event.target.value)}/>
        {visibleRepos.length ? <div className="chat-source-select">
          <select aria-label={t("GitHub repository")} value={activeRepo} onChange={event => setRepository(event.target.value)} disabled={busy}>
            {visibleRepos.map(item => <option key={item.full_name} value={item.full_name}>
              {item.full_name}{item.private ? ` · ${t("Private")}` : ""}
            </option>)}
          </select>
          <button type="button" disabled={!activeRepo || busy} onClick={() => void perform(async () => {
            await choose({ kind: "github", location: activeRepo });
            setPanel(null);
          })}><Plus/>{t("Use repository")}</button>
        </div> : <p className="muted">{t("No repositories found.")}</p>}
      </>}
      {error && !pending && <button type="button" disabled={chat.phase !== null}
        onClick={() => { setPanel(null); }}>{t("Close")}</button>}
    </div>}
    {project && <div className="chat-project-current">
      <span className="chat-path" title={project.source.location}>
        {project.source.kind === "folder" ? <FolderOpen aria-hidden="true"/> : <GitFork aria-hidden="true"/>}
        <span>{project.source.location}</span>
      </span>
      <span>{t("{count} entries in context", { count: project.snapshot.entries.length })}
        {project.snapshot.partial && ` · ${t("partial list")}`}</span>
      {nativeChat && project.source.kind === "folder" && <button type="button" className="chat-explorer-btn" disabled={busy}
        title={t("Show in Explorer")} aria-label={t("Show in Explorer")}
        onClick={() => void perform(() => chat.revealInExplorer(project.source))}>
        <FolderSearch/>Explorer
      </button>}
      {nativeChat && project.source.kind === "folder" && !!response.trim() && <button type="button" className="chat-pdf-btn" disabled={busy}
        title={t("Save as PDF")} onClick={() => void perform(async () => { await chat.exportLastAsPdf(); })}>
        <FileText/>PDF
      </button>}
      <button type="button" title={t("Remove project context")} aria-label={t("Remove project context")} disabled={busy}
        onClick={() => chat.chooseProject(null)}><X/></button>
    </div>}
    {nativeChat && chat.computerResults.length > 0 && <div className="chat-saved-list">
      {chat.computerResults.map((res, idx) => <div key={`${res.action}:${res.target}:${idx}`} className="chat-saved-artifact" role="status">
        <span title={res.output || res.summary}>
          <Monitor aria-hidden="true"/>
          {t("PC action: {summary}", { summary: res.summary })}
        </span>
        {res.action !== "run_command" && <button type="button" disabled={busy} onClick={() => void perform(async () => {
          await chat.runComputerAction({ action: res.action as "open_app" | "open_url" | "search_web" | "open_path", target: res.target });
        })}><Play/>{t("Run again")}</button>}
      </div>)}
    </div>}
    {nativeChat && chat.pendingPcCommand && <div className="chat-blender-ready">
      <div className="chat-blender-actions">
        <button className="chat-blender-run" type="button" disabled={busy} onClick={() => void perform(async () => {
          const res = await chat.runComputerAction({ action: "run_command", target: chat.pendingPcCommand });
          if (res.success) {
            setStatus(res.output ? `${res.summary}: ${res.output}` : res.summary);
          } else {
            setError(res.output || res.summary);
          }
        })}><TerminalIcon/>{t("Run PC command")}</button>
        <code className="chat-path" title={chat.pendingPcCommand}>{chat.pendingPcCommand}</code>
      </div>
    </div>}
    {nativeChat && chat.savedArtifacts.length > 0 && project?.source.kind === "folder" && <div className="chat-saved-list">
      {chat.savedArtifacts.map(art => <div key={art.path} className="chat-saved-artifact" role="status">
        <span title={art.fullPath}>
          <FileText aria-hidden="true"/>
          {art.pages > 0
            ? t("PDF saved: {file} ({pages} pages)", { file: art.path, pages: art.pages })
            : t("File saved: {file}", { file: art.path })}
        </span>
        <div className="chat-artifact-actions">
          <button type="button" disabled={busy} onClick={() => void perform(() => chat.openSavedFile(art.path))}>
            <ExternalLink/>{t("Open file")}
          </button>
          <button type="button" disabled={busy} title={t("Show in Explorer")} onClick={() => void perform(() => chat.revealInExplorer(project.source, art.path))}>
            <FolderSearch/>{t("Show in Explorer")}
          </button>
        </div>
      </div>)}
    </div>}
    {nativeChat && folderPython && <div className="chat-blender-ready">
      <div className="chat-blender-actions">
        <button className="chat-blender-run" type="button" disabled={busy} onClick={() => void perform(async () => {
          setPyError("");
          const res = await chat.runFolderPython(folderPython);
          if (res.success) {
            setStatus(res.stdout ? t("Python output: {output}", { output: res.stdout }) : t("Python script executed in folder."));
          } else {
            const msg = res.stderr || res.stdout || t("Python script failed.");
            setPyError(msg);
            setError(msg);
          }
        })}><Play/>{t("Run Python in folder")}</button>
        {pyError && <button type="button" disabled={busy} onClick={() => {
          const detail = pyError;
          setPyError("");
          setError("");
          void chat.send(`Lo script Python eseguito nella cartella ha dato questo errore:\n${detail}\nCorreggi lo script e restituisci un unico blocco \`\`\`python funzionante.`);
        }}><RotateCcw/>{t("Ask model to fix")}</button>}
      </div>
    </div>}
    {!!entries.length && project && <div className="chat-source-select">
      <select aria-label={t("Project file")} value={activeFile} onChange={event => setSelected(event.target.value)} disabled={busy}>
        {entries.map(file => <option key={file} value={file}>{file}</option>)}
      </select>
      <button type="button" disabled={!activeFile || busy} onClick={() => void perform(async () => {
        const file = webFiles[activeFile];
        if (!nativeChat && !file) throw new Error(t("The selected project file is unavailable or is not a supported text file."));
        const text = nativeChat ? await invoke<string>("project_read", { source: project.source, path: activeFile })
          : await file!.slice(0, 6000).text();
        chat.addContext(activeFile, text);
      })}><Plus/>{t("Add to chat")}</button>
      {nativeChat && project.source.kind === "folder" && <button type="button" disabled={!activeFile || busy}
        title={t("Show in Explorer")} aria-label={t("Show in Explorer")}
        onClick={() => void perform(() => chat.revealInExplorer(project.source, activeFile))}>
        <FolderSearch/>
      </button>}
    </div>}
    {panel === "sculta" && nativeChat && <div className="chat-source-controls chat-blender-panel">
      <div className="chat-blender-actions" style={{ justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: ".45em" }}>
        <span style={{ fontSize: ".85em", color: scultaStatus?.available ? "var(--green)" : "var(--pink)" }}>
          {scultaStatus?.available ? `● ${scultaStatus.version || "Sculta 3D"} pronto (~15ms · GLB + Studio PNG)` : "Sculta 3D non rilevato"}
        </span>
        <div style={{ display: "inline-flex", gap: ".35em", alignItems: "center" }}>
          {(["quad", "iso", "front", "top"] as const).map(v => (
            <button key={v} type="button" disabled={busy} aria-pressed={scultaView === v}
              onClick={() => { setScultaView(v); if (scultaScript.trim()) void runScultaCode(scultaScript, v); }}>
              {v.toUpperCase()}
            </button>
          ))}
        </div>
      </div>
      <textarea
        aria-label="Script Sculta-Pipe 3D"
        value={scultaScript}
        placeholder="Scrivi codice Sculta-Pipe (es. `base = box(4, 3, 0.4) | bevel(0.05)`) oppure chiedi al modello di generare un blocco ```sculta"
        rows={5}
        disabled={busy}
        onChange={event => setScultaDraft({ response, code: event.target.value })}
      />
      <div className="chat-blender-actions">
        <button className="chat-blender-run" type="button" disabled={busy || !scultaStatus?.available || !scultaScript.trim()}
          onClick={() => void runScultaCode()}>
          <Play/> Esegui in Sculta 3D
        </button>
        {scultaResult?.ok && <>
          <button type="button" disabled={busy} onClick={() => void openScultaOutput(chat.sessionId || "default", project?.source.kind === "folder" ? project.source.location : "", false)}>
            <ExternalLink/> Apri .glb
          </button>
          <button type="button" disabled={busy} onClick={() => void openScultaOutput(chat.sessionId || "default", project?.source.kind === "folder" ? project.source.location : "", true)}>
            <FolderSearch/> Explorer
          </button>
        </>}
        {scultaResult && !scultaResult.ok && <button type="button" disabled={busy} onClick={() => {
          const detail = scultaResult.error;
          setError("");
          void chat.send(`Lo script Sculta-Pipe ha dato questo errore:\n${detail}\nCorreggilo e restituisci un unico blocco \`\`\`sculta funzionante.`);
        }}>
          <RotateCcw/> Chiedi fix al modello
        </button>}
      </div>
      {scultaResult?.preview_data_url && (
        <div style={{ border: "1px solid var(--line)", background: "#0b0c0a", padding: ".35em", borderRadius: "2px" }}>
          <img src={scultaResult.preview_data_url} alt="Sculta 3D Studio Preview" style={{ width: "100%", maxHeight: "340px", objectFit: "contain", display: "block" }} />
        </div>
      )}
    </div>}
    {nativeChat && !!suggestedSculta && panel !== "sculta" && <div className="chat-blender-ready">
      <div className="chat-blender-actions">
        <button className="chat-blender-run" type="button" disabled={busy || !scultaStatus?.available} onClick={() => {
          setPanel("sculta");
          void runScultaCode(suggestedSculta);
        }}>
          <Box/> Renderizza blocco Sculta 3D (~15ms)
        </button>
      </div>
    </div>}
    {panel === "blender" && nativeChat && <div className="chat-source-controls chat-blender-panel">
      <form onSubmit={event => {
        event.preventDefault();
        void perform(async () => {
          if (chat.blender !== null) {
            chat.setBlender(null);
            setApplied("");
            setBlenderError("");
            setScriptDraft(null);
            return;
          }
          await connectBlender(endpoint.trim());
        });
      }}>
        <input aria-label={t("Local MCP endpoint, or leave empty for the Blender add-on")}
          title={t("Local MCP endpoint, or leave empty for the Blender add-on")}
          placeholder="http://127.0.0.1:8000/mcp" value={chat.blender ?? endpoint}
          onChange={event => setEndpoint(event.target.value)} disabled={busy || chat.blender !== null}/>
        <button type="submit" disabled={busy}>{chat.blender === null ? <><Link2/>{t("Connect")}</> : <><Unlink2/>{t("Disconnect")}</>}</button>
      </form>
      {chat.blender !== null && !script.trim() && <details className="chat-blender-script">
        <summary>{t("Review Blender script")}</summary>
        <textarea aria-label={t("Blender Python script")} value={script}
          placeholder={t("Paste Blender Python here or ask the model to write a script.")}
          rows={5} disabled={busy} onChange={event => setScriptDraft({ response, code: event.target.value })}/>
        <button type="button" disabled={busy || !script.trim() || applied === script} onClick={() => void runBlenderScript()}><Box/>{t("Run script in Blender")}</button>
      </details>}
    </div>}
    {nativeChat && ((chat.blender !== null && !!script.trim()) || hasBpyScript) && <div className="chat-blender-ready">
      <div className="chat-blender-actions">
        {chat.blender !== null ? <>
          <button className="chat-blender-run" type="button" disabled={busy || !script.trim()} onClick={() => void runBlenderScript()}>
            <Box/>{applied === script ? t("Run again in Blender") : t("Run script in Blender")}
          </button>
          {blenderError && <button type="button" disabled={busy} onClick={() => {
            const detail = formatBlenderError(blenderError);
            setBlenderError("");
            setError("");
            void chat.send(`Lo script Blender ha restituito questo errore:\n${detail}\nCorreggi lo script e restituisci un unico blocco \`\`\`python completo e compatibile con Blender 5.`);
          }}><RotateCcw/>{t("Ask model to fix")}</button>}
        </> : <button className="chat-blender-run" type="button" disabled={busy} onClick={() => void perform(() => connectBlender(endpoint.trim()))}>
          <Link2/>{t("Connect Blender to run script")}
        </button>}
      </div>
      <details className="chat-blender-script">
        <summary>{t("Review Blender script")}</summary>
        <textarea aria-label={t("Blender Python script")} value={script}
          placeholder={t("Paste Blender Python here or ask the model to write a script.")}
          rows={6} disabled={busy} onChange={event => setScriptDraft({ response, code: event.target.value })}/>
      </details>
    </div>}
    {pending && !deviceCode && <p role="status" className="chat-status">{t("Reading context.")}</p>}
    {status && <p role="status" className="chat-status">{status}</p>}
    {error && <p role="alert" className="chat-error">{formatBlenderError(error)}</p>}
  </div>;
}
