import { Channel, invoke } from "@tauri-apps/api/core";
import { open } from "@tauri-apps/plugin-dialog";
import { Camera, ExternalLink, FileText, FolderOpen, FolderSearch, GitFork, Globe, Lock, Monitor, OctagonAlert, Play, Plus, RefreshCw, ShieldCheck, Sparkles, Square, Terminal as TerminalIcon, Unlock, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { chatError, nativeChat, type LocalChatState, type ProjectSnapshot, type ProjectSource } from "../lib/chat";
import { runEgmDriftAudit, type EgmDriftReport } from "../lib/core";
import { validAttachment, visualKind } from "../lib/chat-attachments";
import {
  formatFocusLockLabel,
  getComputerUseStatus,
  listDesktopWindows,
  parseDomainList,
  runBrowserCdpAction,
  runDesktopAction,
  startIsolatedBrowser,
  stopIsolatedBrowser,
  toggleComputerKillSwitch,
  updateComputerUsePolicy,
  type ComputerUseMode,
  type ComputerUseStatus,
  type FocusLockWindow,
} from "../lib/computerUse";
import { t } from "../lib/i18n";

interface Repository {
  full_name: string;
  private: boolean;
}

export function ChatProject({ chat }: { chat: LocalChatState }) {
  const [selected, setSelected] = useState("");
  const [panel, setPanel] = useState<"github" | "blender" | "computer" | "egm" | null>(null);
  const [blenderEndpoint, setBlenderEndpoint] = useState("");
  const [egmDrift, setEgmDrift] = useState<EgmDriftReport | null>(null);
  const [cuStatus, setCuStatus] = useState<ComputerUseStatus | null>(null);
  const [cuWindows, setCuWindows] = useState<FocusLockWindow[]>([]);
  const [cuDomains, setCuDomains] = useState("localhost, 127.0.0.1");
  const [cuPreviewUrl, setCuPreviewUrl] = useState("");
  const [cuTreePreview, setCuTreePreview] = useState("");
  const [repositories, setRepositories] = useState<Repository[] | null>(null);
  const [repository, setRepository] = useState("");
  const [githubFilter, setGithubFilter] = useState("");
  const [deviceCode, setDeviceCode] = useState("");
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const [webFiles, setWebFiles] = useState<Record<string, File>>({});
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
  const blenderScript = [...response.matchAll(/^[ \t]*```(?:python|py)[ \t]*\r?\n([\s\S]+?)^[ \t]*```[ \t]*$/gim)]
    .map(match => match[1]?.trim() ?? "").find(code => /\bimport bpy\b/.test(code));
  async function refreshComputerUse() {
    if (!nativeChat) return;
    const [st, winRes] = await Promise.all([
      getComputerUseStatus(),
      listDesktopWindows().catch(() => ({ windows: [] as FocusLockWindow[], cursor: [0, 0] as [number, number] })),
    ]);
    if (st) {
      setCuStatus(st);
      setCuDomains(st.policy.allowed_domains.join(", "));
    }
    setCuWindows(winRes.windows ?? []);
  }

  useEffect(() => {
    if (panel === "computer" && nativeChat) {
      void refreshComputerUse();
    }
  }, [panel]);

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
        <button type="button" disabled={busy} aria-expanded={panel === "blender"}
          aria-pressed={chat.blender !== null} onClick={() => setPanel(panel === "blender" ? null : "blender")}>
          Blender MCP
        </button>
        <button
          type="button"
          className={`cu-toggle-btn ${chat.computerUseEnabled ? "is-on" : "is-off"}${cuStatus?.policy.kill_switch_active ? " is-killed" : ""}`}
          aria-expanded={panel === "computer"}
          aria-pressed={chat.computerUseEnabled}
          onClick={() => setPanel(panel === "computer" ? null : "computer")}
        >
          <Monitor aria-hidden="true"/>
          {t("Computer Use 2.0")}
          <span className="cu-pill">{cuStatus?.policy.kill_switch_active ? "STOP" : chat.computerUseEnabled ? "ON" : "OFF"}</span>
        </button>
        {chat.computerUseEnabled && (
          <button
            type="button"
            className={`cu-kill-btn ${cuStatus?.policy.kill_switch_active ? "is-active" : ""}`}
            title={t("Kill-Switch")}
            onClick={() => {
              const active = !(cuStatus?.policy.kill_switch_active ?? false);
              if (active) void chat.stop();
              void toggleComputerKillSwitch(active, active ? "Kill-Switch attivato dall'utente" : "")
                .then(() => refreshComputerUse())
                .then(() => setStatus(active ? t("Kill-Switch active: interactive actions frozen.") : t("Computer Use resumed.")))
                .catch(failure => setError(String(failure)));
            }}
          >
            <OctagonAlert aria-hidden="true"/>
            {cuStatus?.policy.kill_switch_active ? t("Resume agent") : "STOP"}
          </button>
        )}
        <button
          type="button"
          className={`cu-toggle-btn ${chat.egmEnabled ? "is-on" : "is-off"}`}
          disabled={busy}
          aria-expanded={panel === "egm"}
          aria-pressed={chat.egmEnabled}
          onClick={() => setPanel(panel === "egm" ? null : "egm")}
        >
          <Sparkles aria-hidden="true"/>
          {t("Goldfish EGM")}
          <span className="cu-pill">{chat.egmEnabled ? `ON · ×${chat.egmPasses}` : "OFF"}</span>
        </button>
      </>}
    </div>
    {panel === "egm" && nativeChat && <div className="chat-source-controls cu-drawer">
      <div className="cu-header-row">
        <button
          type="button"
          className={`cu-power-card ${chat.egmEnabled ? "is-on" : "is-off"}`}
          disabled={busy}
          aria-pressed={chat.egmEnabled}
          onClick={() => chat.setEgmEnabled(!chat.egmEnabled)}
        >
          <Sparkles aria-hidden="true"/>
          <span>{chat.egmEnabled ? t("Elephant-Goldfish Mode: ON") : t("Elephant-Goldfish Mode: OFF")}</span>
        </button>
        <select
          aria-label={t("Goldfish review passes")}
          value={String(chat.egmPasses)}
          disabled={busy}
          onChange={event => chat.setEgmPasses(event.target.value === "2" ? 2 : 1)}
        >
          <option value="1">{t("1 Goldfish pass (Spec Audit)")}</option>
          <option value="2">{t("2 Goldfish passes (Spec + Security/Edge)")}</option>
        </select>
        {project?.source.kind === "folder" && (
          <button
            type="button"
            disabled={busy}
            onClick={() => void perform(async () => {
              const rep = await runEgmDriftAudit(project.source.location);
              setEgmDrift(rep);
              setStatus(rep.drift_count ? t("Drift detected: {count} findings.", { count: rep.drift_count }) : t("No doc-vs-code drift detected."));
            })}
          >
            <ShieldCheck aria-hidden="true"/>{t("Audit Doc/Code Drift")}
          </button>
        )}
      </div>
      <div className="cu-badges">
        <span>0 MB VRAM extra</span>
        <span>Elephant (Sistema D+) → Spec</span>
        <span>Goldfish (Zero Memory) → Audit</span>
        <span>Apache-2.0</span>
      </div>
      {egmDrift && (
        <div className="chat-blender-script">
          <p className="muted">
            {egmDrift.status === "clean"
              ? t("Workspace aligned: {routes} routes, {ipc} IPC commands.", { routes: egmDrift.route_count ?? 0, ipc: egmDrift.ipc_count ?? 0 })
              : t("Drift detected: {count} findings.", { count: egmDrift.drift_count ?? egmDrift.findings.length })}
          </p>
          {egmDrift.findings.length > 0 && (
            <pre>{egmDrift.findings.map(f => `[${f.severity.toUpperCase()}] ${f.kind}: ${f.detail}`).join("\n")}</pre>
          )}
        </div>
      )}
    </div>}
    {panel === "computer" && nativeChat && <div className="chat-source-controls cu-drawer">
      <div className="cu-header-row">
        <button
          type="button"
          className={`cu-power-card ${chat.computerUseEnabled ? "is-on" : "is-off"}`}
          disabled={busy}
          aria-pressed={chat.computerUseEnabled}
          onClick={() => chat.setComputerUseEnabled(!chat.computerUseEnabled)}
        >
          <ShieldCheck aria-hidden="true"/>
          <span>{chat.computerUseEnabled ? t("Agent Computer Use: ON") : t("Agent Computer Use: OFF")}</span>
        </button>
        <button
          type="button"
          className={`cu-kill-btn ${cuStatus?.policy.kill_switch_active ? "is-active" : ""}`}
          onClick={() => {
            const active = !(cuStatus?.policy.kill_switch_active ?? false);
            if (active) void chat.stop();
            void toggleComputerKillSwitch(active, active ? "Kill-Switch attivato dall'utente" : "")
              .then(() => refreshComputerUse())
              .then(() => setStatus(active ? t("Kill-Switch active: interactive actions frozen.") : t("Computer Use resumed.")))
              .catch(failure => setError(String(failure)));
          }}
        >
          <OctagonAlert aria-hidden="true"/>
          {cuStatus?.policy.kill_switch_active ? t("Resume agent") : t("Kill-Switch")}
        </button>
        <button type="button" disabled={busy} title={t("Refresh status")} onClick={() => void perform(refreshComputerUse)}>
          <RefreshCw aria-hidden="true"/>
        </button>
      </div>
      <div className="cu-badges">
        <span>0 MB VRAM</span>
        <span>{cuStatus?.browser.browser_available ? `CDP · ${cuStatus.browser.browser_name}` : t("No Chromium browser")}</span>
        <span>{cuStatus?.desktop.available ? cuStatus.desktop.backend.split(" ")[0] + " UIA/AX" : "Desktop N/A"}</span>
        <span>{cuStatus?.browser.session_active ? `${t("Isolated browser")}: ${cuStatus.browser.headless ? "Headless" : t("Visible")}` : t("Browser standby")}</span>
      </div>
      <div className="cu-grid">
        <label className="cu-field">
          <span>{t("Security mode")}</span>
          <select
            value={cuStatus?.policy.mode ?? "assisted"}
            disabled={busy}
            onChange={event => void perform(async () => {
              await updateComputerUsePolicy({ mode: event.target.value as ComputerUseMode });
              await refreshComputerUse();
            })}
          >
            <option value="read_only">{t("Read-only (observe only)")}</option>
            <option value="assisted">{t("Assisted (Approval Gate)")}</option>
            <option value="trusted_session">{t("Trusted session (HIGH still gated)")}</option>
          </select>
        </label>
        <label className="cu-field">
          <span>{t("Focus Lock (window)")}</span>
          <div className="cu-inline-group">
            <select
              value={String(cuStatus?.policy.focus_lock_window?.hwnd ?? "")}
              disabled={busy}
              onChange={event => void perform(async () => {
                const raw = event.target.value;
                if (!raw) {
                  await runDesktopAction({ action: "clear_focus_lock" });
                } else {
                  await runDesktopAction({ action: "set_focus_lock", hwnd: Number(raw) });
                }
                await refreshComputerUse();
              })}
            >
              <option value="">{t("No window lock")}</option>
              {cuWindows.map(w => (
                <option key={w.hwnd} value={String(w.hwnd)}>{formatFocusLockLabel(w)}</option>
              ))}
            </select>
            {cuStatus?.policy.focus_lock_window && (
              <button type="button" disabled={busy} title={t("Clear Focus Lock")} onClick={() => void perform(async () => {
                await runDesktopAction({ action: "clear_focus_lock" });
                await refreshComputerUse();
              })}><Unlock aria-hidden="true"/></button>
            )}
          </div>
        </label>
      </div>
      <div className="cu-domain-row">
        <input
          aria-label={t("Allowed domains")}
          placeholder="localhost, 127.0.0.1, docs.example.com"
          value={cuDomains}
          disabled={busy}
          onChange={event => setCuDomains(event.target.value)}
        />
        <button type="button" disabled={busy} onClick={() => void perform(async () => {
          const domains = parseDomainList(cuDomains);
          await updateComputerUsePolicy({ allowed_domains: domains.length ? domains : ["localhost", "127.0.0.1"] });
          await refreshComputerUse();
          setStatus(t("Domain allowlist updated."));
        })}><Lock aria-hidden="true"/>{t("Save allowlist")}</button>
      </div>
      <div className="cu-actions-row">
        {!cuStatus?.browser.session_active ? (
          <>
            <button type="button" disabled={busy} onClick={() => void perform(async () => {
              await startIsolatedBrowser(true);
              await refreshComputerUse();
              setStatus(t("Isolated CDP browser started in background."));
            })}><Globe aria-hidden="true"/>{t("Start CDP (background)")}</button>
            <button type="button" disabled={busy} onClick={() => void perform(async () => {
              await startIsolatedBrowser(false);
              await refreshComputerUse();
              setStatus(t("Isolated CDP browser started (visible)."));
            })}><ExternalLink aria-hidden="true"/>{t("Start CDP (visible)")}</button>
          </>
        ) : (
          <>
            <button type="button" disabled={busy} onClick={() => void perform(async () => {
              const snap = await runBrowserCdpAction({ action: "snapshot" });
              setCuTreePreview(snap.compact_tree ?? "");
              const shot = await runBrowserCdpAction({ action: "som", with_som: true });
              if (shot.data_url) setCuPreviewUrl(shot.data_url);
              await refreshComputerUse();
            })}><Camera aria-hidden="true"/>{t("Browser SoM snapshot")}</button>
            <button type="button" disabled={busy} onClick={() => void perform(async () => {
              await stopIsolatedBrowser();
              setCuPreviewUrl("");
              setCuTreePreview("");
              await refreshComputerUse();
              setStatus(t("Isolated CDP browser stopped."));
            })}><Square aria-hidden="true"/>{t("Stop browser")}</button>
          </>
        )}
        <button type="button" disabled={busy} onClick={() => void perform(async () => {
          const hwnd = cuStatus?.policy.focus_lock_window?.hwnd;
          const snap = await runDesktopAction({ action: "snapshot", hwnd });
          setCuTreePreview(snap.compact_tree ?? "");
          const shot = await runDesktopAction({ action: "som", hwnd, with_som: true });
          if (shot.data_url) setCuPreviewUrl(shot.data_url);
          await refreshComputerUse();
        })}><Monitor aria-hidden="true"/>{t("Desktop UIA snapshot")}</button>
      </div>
      {cuPreviewUrl && (
        <div className="cu-preview-box">
          <img src={cuPreviewUrl} alt="Set-of-Mark Preview"/>
        </div>
      )}
      {cuTreePreview && (
        <details className="chat-blender-script">
          <summary>{t("Compact Action Tree (0 VRAM)")}</summary>
          <pre>{cuTreePreview}</pre>
        </details>
      )}
    </div>}
    {panel === "blender" && <div className="chat-source-controls">
      <form onSubmit={event => {
        event.preventDefault();
        void perform(async () => {
          if (chat.blender !== null) {
            chat.setBlender(null);
            return;
          }
          const endpoint = blenderEndpoint.trim();
          await invoke("blender_scene", { endpoint: endpoint || null });
          chat.setBlender(endpoint);
          setPanel(null);
        });
      }}>
        <input aria-label="Blender MCP URL" value={blenderEndpoint} placeholder="BlenderMCP · 127.0.0.1:9876"
          disabled={busy || chat.blender !== null} onChange={event => setBlenderEndpoint(event.target.value)}/>
        <button type="submit" disabled={busy}>{t(chat.blender === null ? "Connect" : "Disconnect")}</button>
      </form>
    </div>}
    {nativeChat && chat.blender !== null && blenderScript && <div className="chat-blender-ready">
      <details className="chat-blender-script">
        <summary>Python · Blender MCP</summary>
        <pre>{blenderScript}</pre>
      </details>
      <div className="chat-blender-actions">
        <button type="button" className="chat-blender-run" disabled={busy} onClick={() => void perform(async () => {
          const result = await invoke<string>("blender_execute", { endpoint: chat.blender || null, code: blenderScript });
          setStatus(result ? t("Blender returned: {result}", { result }) : t("Script executed in Blender."));
        })}><Play/>{t("Run script in Blender")}</button>
      </div>
    </div>}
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
    {pending && !deviceCode && <p role="status" className="chat-status">{t("Reading context.")}</p>}
    {status && <p role="status" className="chat-status">{status}</p>}
    {error && <p role="alert" className="chat-error">{chatError(error)}</p>}
  </div>;
}
