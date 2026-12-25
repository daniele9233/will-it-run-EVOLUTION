import { beforeEach, describe, expect, it, vi } from "vitest";

const disk = new Map<string, Record<string, unknown>>();
let full = false;
const calls: string[] = [];
vi.mock("@tauri-apps/api/core", () => ({
  isTauri: () => true,
  invoke: async (command: string, args: { chats?: { id: string }[]; removed?: string[]; raw?: string }) => {
    calls.push(command);
    if (command === "chats_load") return { chats: [...disk.values()], lost: 0 };
    if (command === "chats_save") {
      if (full) throw "disk_full";
      for (const chat of args.chats!) disk.set(chat.id, chat);
      for (const id of args.removed!) disk.delete(id);
    }
  },
}));

const storage = new Map<string, string>();
vi.stubGlobal("localStorage", {
  getItem: (key: string) => storage.get(key) ?? null,
  setItem: (key: string, value: string) => storage.set(key, value),
  removeItem: (key: string) => storage.delete(key),
});

const chat = (id: string, title = id) => ({ id, title });
const same = (value: { id: string }) => value;

describe("chats on disk", () => {
  beforeEach(() => { disk.clear(); storage.clear(); calls.length = 0; full = false; vi.resetModules(); });

  it("moves the list of the older versions to files, once, and keeps a copy of it", async () => {
    storage.set("prism.chat.sessions", JSON.stringify([chat("a"), chat("b")]));
    disk.set("b", chat("b", "newer"));
    const store = await import("./chat-store");
    await store.openChats();
    expect(store.storedChats()).toEqual([chat("b", "newer"), chat("a")]);
    expect(calls).toEqual(["chats_load", "chats_keep_old", "chats_save"]);
    expect(storage.has("prism.chat.sessions")).toBe(false);
  });

  it("keeps the copy of a damaged list instead of throwing it away", async () => {
    storage.set("prism.chat.sessions", '[{"id":"a"');
    const store = await import("./chat-store");
    await store.openChats();
    expect(calls).toContain("chats_keep_old");
  });

  it("keeps the old list where it is when the files cannot be written", async () => {
    storage.set("prism.chat.sessions", JSON.stringify([chat("a")]));
    full = true;
    const store = await import("./chat-store");
    await expect(store.openChats()).rejects.toBe("disk_full");
    expect(storage.has("prism.chat.sessions")).toBe(true);
    expect(store.storedChats()).toEqual([chat("a")]);
  });

  it("holds more than eighty chats and writes only the one that changed", async () => {
    const store = await import("./chat-store");
    const list = Array.from({ length: 300 }, (_, n) => chat(`c${n}`));
    await store.writeChats(list, same);
    expect(disk.size).toBe(300);
    const wrote = vi.fn(same);
    await store.writeChats([chat("c0", "changed"), ...list.slice(1, 299)], wrote);
    expect(wrote).toHaveBeenCalledTimes(1);
    expect([disk.size, disk.get("c0")!.title, disk.has("c299")]).toEqual([299, "changed", false]);
  });

  it("says when a chat is not saved and tries again with the next change", async () => {
    const store = await import("./chat-store");
    const told = vi.fn();
    store.onChatNotSaved(told);
    const first = chat("a");
    full = true;
    await store.writeChats([first], same);
    expect(told).toHaveBeenCalledWith("disk_full");
    full = false;
    await store.writeChats([chat("b"), first], same);
    expect([...disk.keys()].sort()).toEqual(["a", "b"]);
  });
});
