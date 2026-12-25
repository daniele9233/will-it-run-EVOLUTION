import { invoke, isTauri } from "@tauri-apps/api/core";

/**
 * The chats on disk: one file each, written by the native side. The list of the older versions lived in the storage of
 * the web view, which has a small limit: it moves to files the first time Prism opens.
 */
const oldListKey = "prism.chat.sessions";

interface Chat { id: string }

let stored: unknown[] = [];
let written = new Map<string, Chat>();
let queue: Promise<unknown> = Promise.resolve();
let failed: (code: string) => void = () => undefined;
let lost = 0;

function oldList(raw: string): Chat[] {
  try {
    const list: unknown = JSON.parse(raw);
    return Array.isArray(list) ? list.filter((item): item is Chat => typeof item?.id === "string") : [];
  } catch { return []; }
}

/** Read the chats before the interface starts. */
export async function openChats(): Promise<void> {
  const raw = localStorage.getItem(oldListKey);
  stored = raw ? oldList(raw) : [];
  if (!isTauri()) return;
  const found = await invoke<{ chats: Chat[]; lost: number }>("chats_load");
  const known = new Set(found.chats.map(chat => chat.id));
  const older = (stored as Chat[]).filter(chat => !known.has(chat.id));
  stored = [...found.chats, ...older];
  lost = found.lost;
  if (raw) {
    await invoke("chats_keep_old", { raw });
    if (older.length) await invoke("chats_save", { chats: older, removed: [] });
    localStorage.removeItem(oldListKey);
  }
}

export function storedChats(): unknown[] { return stored; }

/** How many chats could not be read when Prism opened. */
export function lostChats(): number { return lost; }

/** Called when a chat could not be written: the person must know before closing Prism. */
export function onChatNotSaved(tell: (code: string) => void) { failed = tell; }

/** What is on disk already, as the interface holds it. */
export function chatsAreWritten(list: readonly Chat[]) { written = new Map(list.map(chat => [chat.id, chat])); }

/** Write the chats that changed since the last time and remove the ones that are gone. */
export function writeChats<T extends Chat>(list: readonly T[], clean: (chat: T) => unknown): Promise<unknown> {
  const before = written;
  written = new Map(list.map(chat => [chat.id, chat]));
  const changed = list.filter(chat => before.get(chat.id) !== chat);
  const removed = [...before.keys()].filter(id => !written.has(id));
  if (!changed.length && !removed.length) return queue;
  if (!isTauri()) {
    try { localStorage.setItem(oldListKey, JSON.stringify(list.map(clean))); } catch { failed("disk_full"); }
    return queue;
  }
  const chats = changed.map(clean);
  queue = queue.then(() => invoke("chats_save", { chats, removed })).catch(failure => {
    // Not on disk: the next change of any chat tries again with these too.
    for (const chat of changed) if (written.get(chat.id) === chat) written.delete(chat.id);
    failed(String(failure));
  });
  return queue;
}
