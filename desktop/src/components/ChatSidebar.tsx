import { invoke } from "@tauri-apps/api/core";
import { open } from "@tauri-apps/plugin-dialog";
import {
  Archive, Check, ChevronDown, ChevronRight, FolderOpen, FolderPlus, FolderSearch,
  Palette, Plus, Search, Tag, Trash2, X,
} from "lucide-react";
import { useState } from "react";
import {
  PROJECT_COLORS, folderNameFromSource, nativeChat,
  type ChatSession, type LocalChatState, type ProjectSnapshot, type ProjectSource,
} from "../lib/chat";
import { t } from "../lib/i18n";
import { isChatWorkspace } from "../lib/memory";

/** Chats of a folder shown at once: hundreds of them would slow the page down. */
const FIRST_CHATS = 40;

function projectLabel(session: ChatSession): string {
  return session.folder || folderNameFromSource(session.project, session.blenderUsed);
}

function shortTime(ts: number): string {
  return new Date(ts).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}

export function ChatSidebar({ chat, onSelect }: { chat: LocalChatState; onSelect?: () => void }) {
  const [query, setQuery] = useState("");
  const [selectedTag, setSelectedTag] = useState("");
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const [shown, setShown] = useState<Record<string, number>>({});
  const [taggingId, setTaggingId] = useState<string | null>(null);
  const [tagInput, setTagInput] = useState("");
  const [coloringFolder, setColoringFolder] = useState<string | null>(null);
  const [confirmDeleteFolder, setConfirmDeleteFolder] = useState<string | null>(null);
  const busy = chat.phase !== null;

  const q = query.trim().toLowerCase();
  const activeSessions = chat.sessions.filter(s => !s.archived);
  const allTags = [...new Set(activeSessions.flatMap(s => s.tags))].sort();

  const sourceByName = new Map<string, ProjectSource | null>();
  for (const p of chat.projects) {
    sourceByName.set(p.name, p.source);
  }
  for (const s of activeSessions) {
    const name = projectLabel(s);
    // The folder of one chat is not the folder of its group: a new chat must not start inside it.
    const source = isChatWorkspace(s.project) ? null : s.project;
    if (!sourceByName.has(name) || (!sourceByName.get(name) && source)) {
      sourceByName.set(name, source);
    }
  }
  if (chat.project && !isChatWorkspace(chat.project.source)) {
    const activeName = folderNameFromSource(chat.project.source, chat.blender !== null);
    sourceByName.set(activeName, chat.project.source);
  }

  const filtered = activeSessions.filter(session => {
    if (selectedTag && !session.tags.includes(selectedTag)) return false;
    if (!q) return true;
    return session.title.toLowerCase().includes(q)
      || projectLabel(session).toLowerCase().includes(q)
      || session.modelName.toLowerCase().includes(q)
      || session.tags.some(tag => tag.includes(q))
      || session.messages.some(msg => msg.content.toLowerCase().includes(q));
  });

  const groups = new Map<string, ChatSession[]>();
  if (!q && !selectedTag) {
    for (const name of sourceByName.keys()) {
      groups.set(name, []);
    }
  }
  for (const session of filtered) {
    const name = projectLabel(session);
    groups.set(name, [...(groups.get(name) ?? []), session]);
  }
  const orderedGroups = [...groups.entries()].sort((a, b) => {
    const aLatest = a[1][0]?.updatedAt ?? 0;
    const bLatest = b[1][0]?.updatedAt ?? 0;
    if (a[0] === chat.activeFolder) return -1;
    if (b[0] === chat.activeFolder) return 1;
    return bLatest - aLatest || a[0].localeCompare(b[0]);
  });

  async function addFolderProject() {
    if (busy) return;
    if (!nativeChat) {
      const name = `Progetto-${chat.projects.length + 1}`;
      chat.createProject(name, null);
      chat.reset(name, null);
      onSelect?.();
      return;
    }
    try {
      const location = await open({ directory: true, multiple: false, title: t("Choose project folder") });
      if (!location) return;
      const source: ProjectSource = { kind: "folder", location };
      const snapshot = await invoke<ProjectSnapshot>("project_snapshot", { source });
      chat.chooseProject({ source, snapshot });
      onSelect?.();
    } catch { /* user cancelled or invalid folder */ }
  }

  return <aside className="chat-sidebar" aria-label={t("Projects")}>
    <div className="sidebar-actions">
      <button type="button" className="sidebar-new-btn" disabled={busy} onClick={() => { chat.reset(); onSelect?.(); }}>
        <Plus/>{t("New chat")}
      </button>
      <button type="button" title={t("Choose project folder")} aria-label={t("Choose project folder")} disabled={busy}
        onClick={() => void addFolderProject()}>
        <FolderPlus/>
      </button>
    </div>
    <div className="sidebar-search">
      <Search aria-hidden="true"/>
      <input type="search" aria-label={t("Search chats, tags and messages")} placeholder={t("Search…")}
        value={query} onChange={e => setQuery(e.target.value)}/>
      {query && <button type="button" title={t("Clear")} onClick={() => setQuery("")}><X/></button>}
    </div>
    {allTags.length > 0 && <div className="sidebar-tags">
      {allTags.map(tag => <button key={tag} type="button" aria-pressed={selectedTag === tag}
        onClick={() => setSelectedTag(selectedTag === tag ? "" : tag)}>#{tag}</button>)}
    </div>}
    <div className="sidebar-tree">
      {!orderedGroups.length ? <p className="muted sidebar-empty">{q ? t("No matches.") : t("No sessions to display.")}</p>
        : orderedGroups.map(([folderName, list]) => {
          const isCollapsed = !!collapsed[folderName];
          const most = shown[folderName] ?? FIRST_CHATS;
          const source = sourceByName.get(folderName) ?? null;
          const color = chat.projectColor(folderName);
          const isCurrentFolder = folderName === chat.activeFolder || (chat.project && folderNameFromSource(chat.project.source, false) === folderName);
          const canReveal = nativeChat && source?.kind === "folder";
          return <div key={folderName} className={`sidebar-project${isCurrentFolder ? " current" : ""}`}
            style={{ borderLeftColor: color }}>
            <div className="sidebar-project-head">
              <button type="button" className="sidebar-project-toggle" style={{ color }}
                onClick={() => setCollapsed(c => ({ ...c, [folderName]: !c[folderName] }))}>
                {isCollapsed ? <ChevronRight/> : <ChevronDown/>}
                <FolderOpen/>
                <span title={source?.location ?? folderName}>{folderName}</span>
                <small>{list.length}</small>
              </button>
              <div className="sidebar-project-ops">
                <button type="button" className="sidebar-color-btn" title={t("Folder color")} aria-label={`${t("Folder color")} · ${folderName}`}
                  onClick={() => { setColoringFolder(coloringFolder === folderName ? null : folderName); setConfirmDeleteFolder(null); }}>
                  <Palette style={{ color }}/>
                </button>
                {canReveal && <button type="button" title={t("Show in Explorer")} aria-label={`${t("Show in Explorer")} · ${folderName}`}
                  onClick={() => void chat.revealInExplorer(source)}>
                  <FolderSearch/>
                </button>}
                <button type="button" className="sidebar-project-add" title={t("New chat")} aria-label={`${t("New chat")} · ${folderName}`}
                  disabled={busy} onClick={() => { chat.reset(folderName, source); onSelect?.(); }}>
                  <Plus/>
                </button>
                <button type="button" className="sidebar-project-del" title={t("Delete project")} aria-label={`${t("Delete project")} · ${folderName}`}
                  disabled={busy} onClick={() => { setConfirmDeleteFolder(confirmDeleteFolder === folderName ? null : folderName); setColoringFolder(null); }}>
                  <Trash2/>
                </button>
              </div>
            </div>
            {coloringFolder === folderName && <div className="sidebar-color-palette" role="group" aria-label={t("Folder color")}>
              {PROJECT_COLORS.map(swatch => <button key={swatch} type="button"
                className={swatch === color ? "selected" : undefined}
                style={{ backgroundColor: swatch }}
                title={swatch}
                aria-label={swatch}
                onClick={() => { chat.setProjectColor(folderName, swatch); setColoringFolder(null); }}/>)}
            </div>}
            {confirmDeleteFolder === folderName && <div className="sidebar-confirm-delete" role="alert">
              <span>{t("Remove project from Prism?")}</span>
              <div>
                <button type="button" className="danger" onClick={() => { chat.deleteProject(folderName); setConfirmDeleteFolder(null); }}>
                  <Check/>{t("Delete")}
                </button>
                <button type="button" onClick={() => setConfirmDeleteFolder(null)}><X/></button>
              </div>
            </div>}
            {!isCollapsed && <ul className="sidebar-chat-list">
              {!list.length ? <li className="sidebar-chat-empty">{t("No sessions in this project.")}</li>
                : list.slice(0, most).map(session => <li key={session.id} className={session.id === chat.sessionId ? "active" : undefined}>
                  <button type="button" className="sidebar-chat-item" disabled={busy}
                    onClick={() => { chat.openSession(session.id); onSelect?.(); }}>
                    <strong title={session.title}>{session.title}</strong>
                    {(() => {
                      const lastMsg = session.messages.at(-1)?.content.replace(/\s+/g, " ").trim();
                      return lastMsg && lastMsg !== session.title
                        ? <span className="sidebar-chat-snippet" title={lastMsg}>{lastMsg.slice(0, 96)}</span>
                        : null;
                    })()}
                    <small>
                      {session.messages.at(-1)?.stopped && <b className="amber">{t("Unfinished")} · </b>}
                      {session.modelName.split("-")[0] || "Chat"} · {session.messages.length} msg · {shortTime(session.updatedAt)}
                      {session.tags.length > 0 && ` · ${session.tags.map(tg => `#${tg}`).join(" ")}`}
                    </small>
                  </button>
                  <div className="sidebar-chat-ops">
                    <button type="button" title={t("Add tag")} aria-label={t("Add tag")} disabled={busy}
                      onClick={() => { setTaggingId(taggingId === session.id ? null : session.id); setTagInput(""); }}><Tag/></button>
                    <button type="button" title={t("Archive")} aria-label={t("Archive")} disabled={busy}
                      onClick={() => chat.archiveSession(session.id)}><Archive/></button>
                    <button type="button" title={t("Delete")} aria-label={t("Delete")} disabled={busy}
                      onClick={() => chat.deleteSession(session.id)}><Trash2/></button>
                  </div>
                  {taggingId === session.id && <form className="sidebar-tag-form" onSubmit={e => {
                    e.preventDefault();
                    if (tagInput.trim()) chat.addSessionTag(session.id, tagInput);
                    setTagInput("");
                    setTaggingId(null);
                  }}>
                    <input autoFocus placeholder="#tag" value={tagInput} onChange={e => setTagInput(e.target.value)}/>
                    <button type="submit">+</button>
                  </form>}
                </li>)}
              {list.length > most && <li><button type="button" className="sidebar-chat-more"
                onClick={() => setShown(s => ({ ...s, [folderName]: most + FIRST_CHATS * 2 }))}>{t("{n} older chats", { n: list.length - most })}</button></li>}
            </ul>}
          </div>;
        })}
    </div>
  </aside>;
}
