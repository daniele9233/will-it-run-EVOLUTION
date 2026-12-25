import { ExternalLink, FileText, Pencil, Play, RotateCcw, Wrench } from "lucide-react";
import { useEffect, useState } from "react";

import { savedFrom } from "../lib/activity";
import type { LocalChatState } from "../lib/chat";
import { visualKind } from "../lib/chat-attachments";
import { enterSends, type Message } from "../lib/chat-turns";
import { t } from "../lib/i18n";
import { AnswerChanges, TodoList } from "./AnswerWork";

export function FileThumb({ file }: { file: File }) {
  const kind = visualKind(file);
  const [url, setUrl] = useState("");
  useEffect(() => {
    if (!kind) return;
    const made = URL.createObjectURL(file);
    setUrl(made);
    return () => URL.revokeObjectURL(made);
  }, [file, kind]);
  if (!kind || !url) return <FileText aria-hidden="true"/>;
  return kind === "image" ? <img src={url} alt=""/> : <video src={url} muted playsInline preload="metadata"/>;
}

function whyStopped(reason: NonNullable<Message["stopped"]>): string {
  return reason === "user" ? t("Stopped by you.") : reason === "error" ? t("Stopped by an error.") : t("Prism was closed before this answer was finished.");
}

function EditMessage({ text, close, send }: { text: string; close: () => void; send: (text: string) => void }) {
  const [draft, setDraft] = useState(text);
  return <form className="chat-msg-edit" onSubmit={event => { event.preventDefault(); if (draft.trim()) send(draft); }}>
    <textarea autoFocus aria-label={t("Edit message")} value={draft} rows={Math.min(8, Math.max(2, draft.split("\n").length))}
      onChange={event => setDraft(event.target.value)}
      onKeyDown={event => {
        if (event.key === "Escape") { event.stopPropagation(); close(); }
        else if (enterSends(event.nativeEvent)) { event.preventDefault(); if (draft.trim()) send(draft); }
      }}/>
    <small>{t("The chat starts again from here: what follows is removed. Files already written stay.")}</small>
    <div className="chat-msg-tools">
      <button type="submit" className="green" disabled={!draft.trim()}>{t("Send again")}</button>
      <button type="button" onClick={close}>{t("Cancel")}</button>
    </div>
  </form>;
}

export function ChatMessage({ chat, message, index, last }: { chat: LocalChatState; message: Message; index: number; last: boolean }) {
  const [editing, setEditing] = useState(false);
  const busy = chat.phase !== null;
  const mine = message.role === "user";
  const files = message.files ?? [];
  const words = [message.content, ...message.additions ?? []].join("\n\n");
  return <div className="command-row chat-message">
    <b className={mine ? "pink" : "green"}>{mine ? t("You") : "ENGINE"}</b>
    <div className="chat-msg-body">
      {message.agentSteps && message.agentSteps.length > 0 && (
        <details className="chat-agent-steps">
          <summary><Wrench aria-hidden="true"/> {t("Steps with tools: {n}", { n: message.agentSteps.length })}</summary>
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
      {editing && !busy ? <EditMessage text={words} close={() => setEditing(false)} send={text => { setEditing(false); chat.edit(index, text); }}/>
        : (message.content || !message.stopped) && <p>{message.content}</p>}
      {!editing && message.additions?.map((words, position) => <p key={position} className="chat-msg-added"><small>{t("Added meanwhile")}</small>{words}</p>)}
      {(files.length > 0 || !!message.attachments?.length) && <div className="chat-msg-files">
        {files.length ? files.map((file, position) => <span key={`${file.name}:${position}`} title={file.name}><FileThumb file={file}/>{!visualKind(file) && file.name}</span>)
          : message.attachments!.map(name => <span key={name}><FileText aria-hidden="true"/>{name}</span>)}
      </div>}
      {message.todo?.some(item => !item.done) && <TodoList items={message.todo}/>}
      {message.changes && <AnswerChanges key={message.changes.id} sessionId={chat.sessionId} changes={message.changes} busy={busy} onChange={chat.refreshFiles}/>}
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
      {message.rescued && <p className="chat-msg-rescued">{savedFrom(message.rescued)}</p>}
      {message.stopped && <p className="chat-msg-stopped">{whyStopped(message.stopped)}{last && message.runId && ` ${t("What was done is safe: you can go on from here.")}`}</p>}
      {!busy && last && message.plan && <div className="chat-msg-tools">
        <button type="button" className="green" onClick={chat.runPlan}><Play/>{t("Carry out the plan")}</button>
        <small>{t("Or write what to change in the plan.")}</small>
      </div>}
      {!busy && !editing && (mine || last) && <div className={`chat-msg-tools${message.stopped ? "" : " on-hover"}`}>
        {mine ? <button type="button" onClick={() => setEditing(true)}><Pencil/>{t("Edit")}</button> : <>
          {message.runId && <button type="button" className="green" onClick={() => void chat.continueWork(message.runId!)}><Play/>{t("Go on")}</button>}
          <button type="button" onClick={chat.regenerate}><RotateCcw/>{message.stopped ? t("Start over") : t("Answer again")}</button>
        </>}
      </div>}
    </div>
  </div>;
}
