import {
  AlertTriangle, Archive, Check, Cpu, ExternalLink, FolderOpen, History, Link2,
  Maximize2, Minimize2, Paperclip, Plus, Power, ScanLine, Send, ShieldAlert, Square, Trash2, Unlink2, Wrench, X,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { open } from "@tauri-apps/plugin-dialog";
import { invoke } from "@tauri-apps/api/core";

import {
  CONTEXT_SIZES, IDLE_UNLOAD_OPTIONS, chatError, chatWorking, formatContextLabel, nativeChat,
  type BackendId, type ContextStrategy, type LocalChatState, type ServerModel,
} from "../lib/chat";
import { approvalScope, isSingleShotOnly } from "../lib/computerUse";
import { MEMORY_ENGINES, type MemoryEngineChoice } from "../lib/memory";
import { t } from "../lib/i18n";
import { visualKind } from "../lib/chat-attachments";
import { ChatProject } from "./ChatProject";
import type { PanelProps } from "./Terminal";
import "./local-chat.css";

const MIN_DRAFT_HEIGHT = 36;
const MAX_DRAFT_HEIGHT = 180;

function ChatRuntime({ chat }: { chat: LocalChatState }) {
  const selectedBackend = chat.backends.find(entry => entry.id === chat.backend) ?? chat.backends[0]!;
  const [url, setUrl] = useState(chat.external?.url ?? selectedBackend.defaultUrl);
  const [options, setOptions] = useState<ServerModel[]>([]);
  const [model, setModel] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const busy = pending || chat.phase !== null || chat.scanning;

  async function listModels() {
    setPending(true);
    setError("");
    try {
      const models = await invoke<ServerModel[]>("chat_external_models", { url });
      setOptions(models);
      setModel(models[0]?.id ?? "");
      if (!models.length) setError(t("No models were listed by the server."));
    } catch (failure) { setError(chatError(String(failure))); }
    finally { setPending(false); }
  }

  return <details className="chat-folder">
    <summary><Link2 aria-hidden="true"/>{t("Model runtime")} · {chat.external?.backend ?? chat.backend} · {formatContextLabel(chat.contextSize)} {chat.external && <span className="green">· {t("Connected")}</span>}</summary>
    <div className="chat-source-controls">
      <div className="chat-runtime-grid">
        <label>
          <span>{t("Backend")}</span>
          <select aria-label={t("Backend")} disabled={busy} value={chat.backend} onChange={event => {
            const nextId = event.target.value as BackendId;
            chat.setBackend(nextId);
            const info = chat.backends.find(entry => entry.id === nextId);
            if (info) setUrl(info.defaultUrl);
            setOptions([]);
            setError("");
          }}>
            {chat.backends.map(entry => <option key={entry.id} value={entry.id}>
              {entry.label}{entry.available ? "" : ` · ${t("External server")}`}
            </option>)}
          </select>
        </label>
        <label>
          <span>{t("Context window")}</span>
          <select aria-label={t("Context window")} disabled={busy} value={chat.contextSize}
            onChange={event => chat.setContextSize(Number(event.target.value))}>
            {CONTEXT_SIZES.map(size => <option key={size} value={size}>{formatContextLabel(size)}</option>)}
          </select>
        </label>
        <label>
          <span>{t("Long context")}</span>
          <select aria-label={t("Long context")} disabled={busy} value={chat.contextStrategy}
            onChange={event => chat.setContextStrategy(event.target.value as ContextStrategy)}>
            <option value="truncate">{t("Truncation")}</option>
            <option value="sliding">{t("Sliding window")}</option>
            <option value="summarize">{t("Auto-summarize")}</option>
          </select>
        </label>
        <label>
          <span>{t("Auto-unload VRAM")}</span>
          <select aria-label={t("Auto-unload VRAM")} disabled={busy} value={chat.idleUnloadMinutes}
            onChange={event => void chat.setIdleUnloadMinutes(Number(event.target.value))}>
            {IDLE_UNLOAD_OPTIONS.map(mins => <option key={mins} value={mins}>
              {mins === 0 ? t("Off") : `${mins} min`}
            </option>)}
          </select>
        </label>
        <label>
          <span>{t("Memory engine")}</span>
          <select aria-label={t("Memory engine")} disabled={busy || chat.memoryBusy} value={chat.memoryEngine}
            onChange={event => void chat.setMemoryEngine(event.target.value as MemoryEngineChoice)}>
            {MEMORY_ENGINES.map(eng => <option key={eng.id} value={eng.id}>{eng.label}</option>)}
          </select>
        </label>
      </div>
      {chat.runtimeStatus.loaded && <div className="chat-source-select">
        <span className="chat-path">
          {t("Loaded in VRAM")}: {chat.runtimeStatus.model} · {formatContextLabel(chat.runtimeStatus.ctxSize ?? chat.contextSize)}
          {chat.runtimeStatus.autotuneActive && chat.runtimeStatus.launchSummary && (
            <> · <b className="green">Auto-Tune ✓ ({chat.runtimeStatus.launchSummary})</b></>
          )}
        </span>
        <button type="button" disabled={busy} onClick={() => void chat.unloadModel()}><Power/>{t("Unload VRAM")}</button>
      </div>}
      {chat.external ? <div className="chat-source-select">
        <p className="chat-path" title={chat.external.url}>{chat.external.model} · {chat.external.url}</p>
        <button type="button" disabled={busy} onClick={() => chat.bindRuntime()}><Unlink2/>{t("Disconnect")}</button>
      </div> : ((chat.backend !== "llama.cpp" && chat.backend !== "strata" && chat.backend !== "qwen4_fast") || chat.model?.needsExternal) && <>
        <form onSubmit={event => { event.preventDefault(); void listModels(); }}>
          <input aria-label={t("Local OpenAI-compatible server")} disabled={busy} value={url}
            placeholder={selectedBackend.defaultUrl} onChange={event => { setUrl(event.target.value); setOptions([]); setError(""); }}/>
          <button type="submit" disabled={busy || !url.trim()}><ScanLine/>{t("List server models")}</button>
        </form>
        {!!options.length && <div className="chat-source-select">
          <select aria-label={t("Server model")} disabled={busy} value={model} onChange={event => setModel(event.target.value)}>
            {options.map(entry => <option key={entry.id} value={entry.id}>{entry.id} · {entry.vision ? t("Vision") : t("Text only")}</option>)}
          </select>
          <button type="button" disabled={busy || !model} onClick={() => {
            const selected = options.find(entry => entry.id === model);
            if (selected) chat.bindRuntime({ url, model: selected.id, vision: selected.vision, backend: chat.backend });
          }}><Link2/>{t("Connect")}</button>
        </div>}
      </>}
      {error && <p className="chat-error" role="alert">{error}</p>}
    </div>
  </details>;
}

export function LocalChat({ chat, draft, write, go }: PanelProps) {
  const [folderError, setFolderError] = useState("");
  const [showHistory, setShowHistory] = useState(false);
  const [historyQuery, setHistoryQuery] = useState("");
  const [historyWide, setHistoryWide] = useState(false);
  const [historySize, setHistorySize] = useState<{ w: number | null; h: number }>(() => {
    try {
      const savedH = Number(localStorage.getItem("prism.chat.historyHeight"));
      const savedW = Number(localStorage.getItem("prism.chat.historyWidth"));
      return {
        w: Number.isFinite(savedW) && savedW >= 320 ? Math.round(savedW) : null,
        h: Number.isFinite(savedH) && savedH >= 220 && savedH <= 900 ? Math.round(savedH) : 420,
      };
    } catch {
      return { w: null, h: 420 };
    }
  });
  const historyDrawerRef = useRef<HTMLDivElement>(null);
  const historyDrag = useRef<{ x: number; y: number; w: number; h: number } | null>(null);
  const transcript = useRef<HTMLDivElement>(null);
  const picker = useRef<HTMLInputElement>(null);
  const editor = useRef<HTMLTextAreaElement>(null);
  const editorDrag = useRef<{ y: number; height: number } | null>(null);
  const [draftHeight, setDraftHeight] = useState(46);
  const follow = useRef(true);
  const dragDepth = useRef(0);
  const [dragging, setDragging] = useState(false);
  const busy = chat.phase !== null;
  function resizeDraft(height: number) {
    setDraftHeight(Math.round(Math.min(MAX_DRAFT_HEIGHT, Math.max(MIN_DRAFT_HEIGHT, height))));
  }
  const canSend = chat.runtimeReady && !!chat.model && !chat.scanning && !busy && !chat.visualBlocked
    && (!!draft.trim() || !!chat.files.length || !!chat.context.length || !!chat.project);
  const visible = chat.pending ? [...chat.messages, { role: "user" as const, content: chat.pending.prompt },
    { role: "assistant" as const, content: chat.pending.answer }] : chat.messages;
  const hasModels = !!(chat.catalog?.models.length || chat.cloudModels.length);
  const status = chat.phase === "loading" ? t("Loading model…") : chat.phase === "generating" ? t("Generating response…")
    : chat.phase === "stopping" ? t("Stopping…") : chat.phase === "preparing" ? t("Preparing attachments.") : chat.phase ? t("Starting local chat…")
    : chat.stopped ? t("Response stopped.") : null;

  useEffect(() => {
    if (follow.current && transcript.current) transcript.current.scrollTop = transcript.current.scrollHeight;
  }, [chat.messages, chat.pending]);

  async function submit() {
    if (!canSend) return;
    const text = draft;
    follow.current = true;
    write("");
    if (!(await chat.send(text))) write(text);
  }

  return <section className={`composer local-chat${dragging ? " chat-drop-active" : ""}`} aria-label={t("Local chat")}
    onDragEnter={event => {
      if (!event.dataTransfer.types.includes("Files")) return;
      event.preventDefault(); event.stopPropagation();
      dragDepth.current++;
      if (!busy) setDragging(true);
    }}
    onDragOver={event => {
      if (!event.dataTransfer.types.includes("Files")) return;
      event.preventDefault(); event.stopPropagation();
      event.dataTransfer.dropEffect = busy ? "none" : "copy";
    }}
    onDragLeave={event => {
      if (!dragDepth.current) return;
      event.stopPropagation();
      dragDepth.current--;
      if (!dragDepth.current) setDragging(false);
    }}
    onDrop={event => {
      if (!event.dataTransfer.files.length) return;
      event.preventDefault(); event.stopPropagation();
      dragDepth.current = 0;
      setDragging(false);
      if (!busy) chat.attach(event.dataTransfer.files);
    }}>
    <div className="chat-controls">
      <div className="chat-model-bar">
        <label htmlFor="chat-model">{t("Model")}</label>
        <select id="chat-model" value={chat.model?.id ?? ""} disabled={busy || chat.scanning || !hasModels}
          onChange={event => chat.select(event.target.value)}>
          {!hasModels && <option value="">{t("No model selected")}</option>}
          {!!chat.catalog?.models.length && <optgroup label={t("On this computer")}>
            {chat.catalog.models.map(model => {
              const rate = chat.speedFor(model);
              return <option key={model.id} value={model.id}>
                {model.name} · {(model.size / 1024 ** 3).toFixed(1)} GiB · {chat.visionFor(model) ? t("Vision") : t("Text only")}
                {model.needsExternal && ` · ${t("External runtime")}`}
                {rate && ` · ${rate.approximate ? "≈ " : ""}${rate.value} tok/s (${rate.label})`}
              </option>;
            })}
          </optgroup>}
          {!!chat.cloudModels.length && <optgroup label="Cloud (DPAPI · 0 VRAM)">
            {chat.cloudModels.map(cm => (
              <option key={cm.key} value={cm.key}>
                ☁ {cm.label} · {cm.provider.toUpperCase()} · {formatContextLabel(cm.context_length)} · {cm.vision ? t("Vision") : t("Text only")}
              </option>
            ))}
          </optgroup>}
        </select>
        {nativeChat && <button type="button" aria-label={t("Choose model folder")} title={t("Choose model folder")} disabled={busy || chat.scanning} onClick={async () => {
          setFolderError("");
          try {
            const path = await open({ directory: true, multiple: false, title: t("Choose model folder") });
            if (path) await chat.scan(path);
          } catch (failure) { setFolderError(String(failure)); }
        }}><FolderOpen/></button>}
        <button type="button" title={t("Chat history")} aria-label={t("Chat history")} aria-expanded={showHistory}
          disabled={busy} onClick={() => setShowHistory(open => !open)} className="chat-history-toggle">
          <History/>{chat.sessions.length > 0 && <span>{chat.sessions.length}</span>}
        </button>
        <button type="button" title={t("New chat")} aria-label={t("New chat")} disabled={busy || !chat.messages.length} onClick={() => { chat.reset(); setShowHistory(false); }}><Plus/></button>
      </div>
      {chat.model && <div className="chat-model-facts">
        <span>{chat.visionFor(chat.model) ? t("Vision") : t("Text only")}</span>
        <span title={chat.catalog?.gpu ?? undefined}>
          {chat.metrics?.decode != null
            ? <><b>{chat.metrics.decode.toFixed(1)} tok/s</b> {chatWorking(chat.phase) ? t("Live decode") : t("Last generation")}</>
            : chatWorking(chat.phase) ? t("Measuring decode speed…")
              : chat.speed ? <><b>{chat.speed.value} tok/s</b> {chat.speed.label}</>
                : t("Speed available after a response")}
        </span>
      </div>}
      {chat.model && (() => {
        const ctx = chat.contextUsage;
        const limit = Math.max(1, ctx.limit);
        const sysPct = Math.min(100, (ctx.system / limit) * 100);
        const histPct = Math.min(100 - sysPct, (ctx.history / limit) * 100);
        const attPct = Math.min(100 - sysPct - histPct, (ctx.attachments / limit) * 100);
        const usedPct = (ctx.total / limit) * 100;
        const pctText = usedPct > 0 && usedPct < 1 ? usedPct.toFixed(1) : String(Math.min(100, Math.round(usedPct)));
        return <div className="chat-ctx-widget" aria-label={t("Context window")}>
          <div className="chat-ctx-top">
            <span className="chat-ctx-title">{t("Context window")}</span>
            <span className="chat-ctx-stats">{ctx.total.toLocaleString()} / {formatContextLabel(ctx.limit)} ({pctText}%)</span>
            <select className="chat-ctx-select" aria-label={t("Context window")} disabled={busy} value={chat.contextSize}
              onChange={event => chat.setContextSize(Number(event.target.value))}>
              {CONTEXT_SIZES.map(size => <option key={size} value={size}>{formatContextLabel(size)}</option>)}
            </select>
          </div>
          <div className="ctx-bar chat-ctx-bar" role="img" aria-label={`${ctx.total} / ${ctx.limit}`}>
            {ctx.system > 0 && <i className="ctx-sys" style={{ width: `${sysPct}%` }} title={`${t("System prompt")}: ${ctx.system} tok`}/>}
            {ctx.history > 0 && <i className="ctx-hist" style={{ width: `${histPct}%` }} title={`${t("History")}: ${ctx.history} tok`}/>}
            {ctx.attachments > 0 && <i className="ctx-att" style={{ width: `${attPct}%` }} title={`${t("Attached files")}: ${ctx.attachments} tok`}/>}
          </div>
          <div className="chat-ctx-legend">
            <span><i className="ctx-sys"/>{t("System prompt")}: <b>{ctx.system}</b></span>
            <span><i className="ctx-hist"/>{t("History")}: <b>{ctx.history}</b></span>
            <span><i className="ctx-att"/>{t("Attached files")}: <b>{ctx.attachments}</b></span>
            {nativeChat && chat.memoryEngine !== "off" && <button type="button" className="chat-mem-chip"
              onClick={() => go("graph")} title={t("Active memory graph")}>
              {MEMORY_ENGINES.find(m => m.id === chat.memoryEngine)?.short ?? "C · Graph"}
              {chat.lastMemoryBundle ? ` · ${chat.lastMemoryBundle.tokens_used}t · ${chat.lastMemoryBundle.latency_ms.toFixed(1)}ms` : ""}
            </button>}
          </div>
        </div>;
      })()}
      {nativeChat && chat.model && !chat.selectedCloudModel && <ChatRuntime key={chat.model.id} chat={chat}/>}
      <ChatProject chat={chat}/>
      {chat.spillAlert && <div className="chat-spill-banner" role="alert">
        <span><AlertTriangle aria-hidden="true"/> {chat.spillAlert.message}</span>
        <div>
          <button type="button" className="green" onClick={() => void chat.applyRecommendedCtx(chat.spillAlert!.recommended_ctx)}>
            <Cpu aria-hidden="true"/> Riduci a {formatContextLabel(chat.spillAlert.recommended_ctx)}
          </button>
          <button type="button" onClick={chat.dismissSpillAlert} title={t("Clear")}><X/></button>
        </div>
      </div>}
    </div>
    {showHistory && <div
      ref={historyDrawerRef}
      className={`chat-history-drawer${historyWide ? " is-wide" : ""}`}
      aria-label={t("Chat history")}
      style={historyWide ? undefined : {
        height: `${historySize.h}px`,
        ...(historySize.w ? { width: `${historySize.w}px` } : {}),
      }}
    >
      <div className="chat-history-head">
        <span><History aria-hidden="true"/> {t("Saved chats")} ({chat.sessions.length})</span>
        <div className="chat-history-head-ops">
          <button type="button" onClick={() => { setShowHistory(false); go("brain"); }}>{t("Memory")} ↗</button>
          <button type="button" title={historyWide ? t("Restore size") : t("Expand history")} aria-label={historyWide ? t("Restore size") : t("Expand history")}
            onClick={() => setHistoryWide(v => !v)}>
            {historyWide ? <Minimize2/> : <Maximize2/>}
          </button>
          <button type="button" title={t("Close")} aria-label={t("Close")} onClick={() => setShowHistory(false)}><X/></button>
        </div>
      </div>
      {chat.sessions.length > 0 && <input type="search" className="chat-history-search" aria-label={t("Search chats, tags and messages")}
        placeholder={t("Search chats, tags and messages")} value={historyQuery} onChange={event => setHistoryQuery(event.target.value)}/>}
      <div className="chat-history-body">
        {!chat.sessions.length ? <p className="muted">{t("No sessions to display.")}</p>
          : (() => {
            const q = historyQuery.trim().toLowerCase();
            const filtered = q ? chat.sessions.filter(session =>
              session.title.toLowerCase().includes(q)
              || session.folder.toLowerCase().includes(q)
              || session.tags.some(tag => tag.includes(q))
              || session.messages.some(msg => msg.content.toLowerCase().includes(q))
            ) : chat.sessions;
            const grouped = new Map<string, typeof filtered>();
            for (const session of filtered) {
              const group = session.folder || "Generale";
              grouped.set(group, [...(grouped.get(group) ?? []), session]);
            }
            if (!filtered.length) return <p className="muted">{t("No matches.")}</p>;
            return <div className="chat-history-groups">
              {[...grouped.entries()].map(([folderName, list]) => <div key={folderName} className="chat-history-group">
                <div className="chat-history-folder"><FolderOpen aria-hidden="true"/><span>{folderName}</span><small>{list.length}</small></div>
                <ul className="chat-history-list">
                  {list.map(session => {
                    const lastMsg = session.messages.at(-1)?.content.replace(/\s+/g, " ").trim() ?? "";
                    return <li key={session.id} className={session.id === chat.sessionId ? "active" : undefined}>
                      <button type="button" className="chat-history-open" disabled={busy} onClick={() => { chat.openSession(session.id); setShowHistory(false); }}>
                        <strong>{session.title}</strong>
                        {lastMsg && lastMsg !== session.title && <span className="chat-history-snippet">{lastMsg.slice(0, 180)}</span>}
                        <small>
                          {session.modelName || t("Local chat")} · {session.messages.length} msg · {new Date(session.updatedAt).toLocaleString()}
                          {session.tags.length > 0 && ` · ${session.tags.map(tag => `#${tag}`).join(" ")}`}
                        </small>
                      </button>
                      <button type="button" title={session.archived ? t("Restore") : t("Archive")} aria-label={session.archived ? t("Restore") : t("Archive")}
                        disabled={busy} onClick={() => chat.archiveSession(session.id)}><Archive/></button>
                      <button type="button" title={t("Delete")} aria-label={t("Delete")}
                        disabled={busy} onClick={() => chat.deleteSession(session.id)}><Trash2/></button>
                    </li>;
                  })}
                </ul>
              </div>)}
            </div>;
          })()}
      </div>
      {!historyWide && <div
        className="chat-history-resize"
        role="separator"
        tabIndex={0}
        aria-label={t("Resize chat history window")}
        title={t("Drag to resize (double-click to reset)")}
        onDoubleClick={() => {
          setHistorySize({ w: null, h: 420 });
          try { localStorage.removeItem("prism.chat.historyWidth"); localStorage.removeItem("prism.chat.historyHeight"); } catch { /* ignore */ }
        }}
        onPointerDown={event => {
          if (event.button !== 0 || !historyDrawerRef.current) return;
          const rect = historyDrawerRef.current.getBoundingClientRect();
          historyDrag.current = { x: event.clientX, y: event.clientY, w: rect.width, h: rect.height };
          event.currentTarget.setPointerCapture(event.pointerId);
        }}
        onPointerMove={event => {
          const drag = historyDrag.current;
          if (!drag || !event.currentTarget.hasPointerCapture(event.pointerId)) return;
          const maxW = Math.max(360, window.innerWidth - 64);
          const maxH = Math.max(260, window.innerHeight - 160);
          const nextW = Math.round(Math.min(maxW, Math.max(320, drag.w + (event.clientX - drag.x))));
          const nextH = Math.round(Math.min(maxH, Math.max(220, drag.h + (event.clientY - drag.y))));
          setHistorySize({ w: nextW, h: nextH });
          try {
            localStorage.setItem("prism.chat.historyWidth", String(nextW));
            localStorage.setItem("prism.chat.historyHeight", String(nextH));
          } catch { /* ignore */ }
        }}
        onLostPointerCapture={() => { historyDrag.current = null; }}
      />}
    </div>}
    <div className="chat-transcript" ref={transcript} aria-label={t("Conversation")}
      onScroll={event => {
        const area = event.currentTarget;
        follow.current = area.scrollHeight - area.clientHeight - area.scrollTop < 36;
      }}>
      {!visible.length && <p className="muted">{!nativeChat ? t("Open Prism Desktop to run local models, GitHub and Blender MCP.")
        : chat.scanning || (!chat.catalog && !chat.scanError) ? t("Scanning models…")
        : chat.model?.needsExternal && !chat.external ? chatError("model_needs_external")
        : chat.catalog && !chat.runtimeReady ? chatError("runtime_missing")
        : !hasModels ? t("No GGUF models found. Use the folder icon to find your models.")
        : t("Select a model and write a message.")}</p>}
      {visible.map((message, index) => <div key={index} className="command-row chat-message">
        <b className={message.role === "user" ? "pink" : "green"}>{message.role === "user" ? t("You") : "ENGINE"}</b>
        <div className="chat-msg-body">
          {message.agentSteps && message.agentSteps.length > 0 && (
            <details className="chat-agent-steps">
              <summary><Wrench aria-hidden="true"/> {message.agentSteps.length} tool step{message.agentSteps.length > 1 ? "s" : ""}</summary>
              <div className="chat-agent-steps-list">
                {message.agentSteps.map((st, idx) => (
                  <div key={`${st.step}-${idx}`} className={`chat-step-item risk-${st.risk}`}>
                    <div className="chat-step-head">
                      <b>#{st.step} {st.tool}</b>
                      <span className={`risk-badge risk-${st.risk}`}>{st.risk.toUpperCase()}</span>
                      <span>{st.status} · {Math.round(st.duration_ms)}ms</span>
                    </div>
                    {st.output && <pre>{st.output.slice(0, 700)}</pre>}
                  </div>
                ))}
              </div>
            </details>
          )}
          <p>{message.content || (chatWorking(chat.phase) && <i className="cursor" aria-hidden="true"/>)}</p>
          {message.previewDataUrl && (
            <div className="chat-blender-preview">
              <img src={message.previewDataUrl} alt="Blender Headless Preview"/>
              <div className="chat-blender-preview-bar">
                <span>Blender Headless{message.visualReviewPasses ? ` · Visual Review ×${message.visualReviewPasses}` : ""}</span>
                <button type="button" onClick={() => void chat.openHeadlessBlender()}>
                  <ExternalLink aria-hidden="true"/> Apri in Blender
                </button>
              </div>
            </div>
          )}
          {message.costUsd != null && message.costUsd > 0 && (
            <span className="chat-cost-tag">Cloud DPAPI · ${message.costUsd.toFixed(4)}</span>
          )}
        </div>
      </div>)}
      {chat.agentSteps.length > 0 && <ul className="chat-agent-steps-list" aria-live="polite">
        {chat.agentSteps.map((step, index) => <li key={index}>
          <code>{step.tool}</code> {step.saved_file || step.status}
        </li>)}
      </ul>}
      {chat.pendingApproval && <div className={`chat-approval-card risk-${chat.pendingApproval.approval.risk}`} role="alert">
        <div className="chat-approval-head">
          <strong><ShieldAlert aria-hidden="true"/> Approval Gate · {chat.pendingApproval.approval.tool}</strong>
          <span className={`risk-badge risk-${chat.pendingApproval.approval.risk}`}>
            {chat.pendingApproval.approval.risk.toUpperCase()}
            {approvalScope(chat.pendingApproval.approval) && ` · ${approvalScope(chat.pendingApproval.approval)}`}
          </span>
        </div>
        <p>{chat.pendingApproval.approval.reason}</p>
        {chat.pendingApproval.approval.preview_data_url && (
          <div className="chat-approval-preview">
            <img src={chat.pendingApproval.approval.preview_data_url} alt="Target element preview"/>
          </div>
        )}
        <pre>{JSON.stringify(chat.pendingApproval.approval.arguments, null, 2)}</pre>
        <div className="chat-approval-actions">
          <button type="button" className="approve-once" disabled={busy} onClick={() => void chat.decideApproval("approved")}>
            <Check aria-hidden="true"/> Approva una volta
          </button>
          {!isSingleShotOnly(chat.pendingApproval.approval) && (
            <button type="button" className="approve-session" disabled={busy} onClick={() => void chat.decideApproval("approved_session")}>
              Approva sessione
            </button>
          )}
          <button type="button" className="deny" disabled={busy} onClick={() => void chat.decideApproval("denied")}>
            <X aria-hidden="true"/> Nega
          </button>
        </div>
      </div>}
    </div>
    <div className="chat-footer">
      <div className="chat-input-notices">
        {(chat.error || chat.scanError || folderError) && <p role="alert" className="chat-error">{chatError(chat.error || chat.scanError || folderError)}</p>}
        {(chat.visualBlocked || chat.fileIssue) && <p role="alert" className="chat-error">{chat.visualBlocked ? chatError("vision_required") : chat.fileIssue}</p>}
        {status && <p role="status" className="chat-status">{status}</p>}
        {(chat.files.length > 0 || chat.context.length > 0) && <div className="chat-files" aria-label={t("Attachments and context")}>
          {chat.files.map((file, index) => <button key={`${file.name}:${index}`} type="button" disabled={busy}
            title={`${t("Remove")} ${file.name}`} onClick={() => chat.removeFile(index)}><span>{file.name}</span><X/></button>)}
          {chat.context.map(item => <button key={item.label} type="button" disabled={busy}
            title={`${t("Remove")} ${item.label}`} onClick={() => chat.removeContext(item.label)}><span>{item.label}</span><X/></button>)}
        </div>}
        {chat.files.some(file => visualKind(file) === "video") && <p className="muted">{t("Videos are sent as three sampled frames, without audio.")}</p>}
      </div>
      <form className="chat-input" onSubmit={event => { event.preventDefault(); void submit(); }}>
        <div className="chat-input-resize" role="separator" tabIndex={0} aria-orientation="horizontal"
          title={t("Resize the message field")}
          aria-label={t("Resize the message field")} aria-controls="chat-draft"
          aria-valuemin={MIN_DRAFT_HEIGHT} aria-valuemax={MAX_DRAFT_HEIGHT} aria-valuenow={draftHeight}
          onPointerDown={event => {
            if (event.button !== 0 || !editor.current) return;
            editorDrag.current = { y: event.clientY, height: editor.current.getBoundingClientRect().height };
            event.currentTarget.focus();
            event.currentTarget.setPointerCapture(event.pointerId);
          }}
          onPointerMove={event => {
            const drag = editorDrag.current;
            if (drag && event.currentTarget.hasPointerCapture(event.pointerId)) resizeDraft(drag.height + drag.y - event.clientY);
          }}
          onLostPointerCapture={() => { editorDrag.current = null; }}
          onKeyDown={event => {
            const height = editor.current?.getBoundingClientRect().height ?? draftHeight;
            if (event.key === "ArrowUp") resizeDraft(height + 16);
            else if (event.key === "ArrowDown") resizeDraft(height - 16);
            else if (event.key === "Home") resizeDraft(MIN_DRAFT_HEIGHT);
            else if (event.key === "End") resizeDraft(MAX_DRAFT_HEIGHT);
            else return;
            event.preventDefault();
          }}/>
        <textarea id="chat-draft" ref={editor} aria-label={t("Write a message.")} style={{ height: draftHeight }}
          value={draft} maxLength={20000} disabled={busy}
          placeholder={t("Write a message.")} onChange={event => write(event.target.value)}
          onKeyDown={event => {
            if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
              event.preventDefault();
              void submit();
            }
          }}/>
        <div className="action-row">
          <input ref={picker} type="file" hidden multiple
            onChange={event => { if (event.currentTarget.files) chat.attach(event.currentTarget.files); event.currentTarget.value = ""; }}/>
          <button type="button" title={t("Drop files here to attach them.")} disabled={busy} onClick={() => picker.current?.click()}><Paperclip/>{t("Attach")}</button>
          {busy ? <button className="review" type="button" disabled={chat.phase === "stopping" || chat.phase === "preparing"} onClick={() => void chat.stop()}><Square/>{t("Stop response")}</button>
            : <button className="review" type="submit" disabled={!canSend}><Send/>{t("Send message")}</button>}
        </div>
      </form>
    </div>
  </section>;
}
