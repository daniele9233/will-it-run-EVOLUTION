import { describe, expect, it } from "vitest";
import {
  answersApproval, enterSends, forModel, frameTimes, framesPerVideo, imageEdge, onDisk, pastedName, repaired, together, unfinishedRun, usesAttachments, withAdditions, withoutReply, withRun,
  type Message,
} from "./chat-turns";

const user = (content: string, more: Partial<Message> = {}): Message => ({ role: "user", content, ...more });
const engine = (content: string, more: Partial<Message> = {}): Message => ({ role: "assistant", content, ...more });

describe("what the model reads of a chat", () => {
  it("includes what was added while it worked and what was attached", () => {
    const [first] = forModel([user("fai il sito", { additions: ["in verde"], sources: "--- a.txt ---\nciao" }), engine("Fatto."), user("ora il titolo")]);
    expect(first!.content).toContain("--- a.txt ---\nciao");
    expect(first!.content).toMatch(/fai il sito[\s\S]*in verde/);
  });

  it("leaves the newest message as it is: its attachments travel apart", () => {
    expect(forModel([user("leggi", { sources: "testo" })]).at(-1)!.content).toBe("leggi");
  });

  it("never holds an empty reply or two people speaking in a row", () => {
    const seen = forModel([user("uno"), engine("", { stopped: "user" }), user("due"), user("tre")]);
    expect(seen.map(m => m.role)).toEqual(["user", "assistant", "user"]);
    expect(seen[1]!.content).not.toBe("");
    expect(seen[2]!.content).toBe("due\n\ntre");
  });
});

describe("a chat closed in the middle", () => {
  it("gets a reply that says so, and keeps the question", () => {
    expect(repaired([user("ciao")])).toEqual([user("ciao"), engine("", { stopped: "closed" })]);
    expect(repaired([user("ciao"), engine("Eccomi")])).toHaveLength(2);
    expect(repaired([])).toEqual([]);
  });

  it("knows which work can go on", () => {
    expect(unfinishedRun([user("a"), engine("b", { stopped: "user", runId: "r1" })])).toBe("r1");
    expect(unfinishedRun([user("a"), engine("b", { runId: "r1", stopped: "user" }), user("c"), engine("d")])).toBeUndefined();
  });

  it("puts the finished reply in the place of the unfinished one", () => {
    expect(withoutReply([user("a"), engine("metà", { stopped: "error" })])).toEqual([user("a")]);
    expect(withoutReply([user("a"), engine("intera")])).toHaveLength(2);
  });

  it("saves the words, not the heavy parts", () => {
    const saved = onDisk([user("a", { images: ["data:x"], sources: "y", files: [], attachments: ["foto.png"], additions: ["b"] }),
      engine("c", { agentSteps: [], previewDataUrl: "data:z", runId: "r", stopped: "user" })]);
    expect(saved).toEqual([user("a", { attachments: ["foto.png"], additions: ["b"] }), engine("c", { runId: "r", stopped: "user" })]);
  });
});

describe("writing while Prism works", () => {
  it("keeps the words with the request they belong to", () => {
    const talk = [user("a"), engine("b"), user("c", { additions: ["d"] })];
    expect(withAdditions(talk, ["e"])).toEqual([user("a"), engine("b"), user("c", { additions: ["d", "e"] })]);
    expect(withAdditions(talk, [])).toBe(talk);
    expect(withAdditions([user("a"), engine("b")], ["e"])).toEqual([user("a"), engine("b")]);
  });

  it("sends what waited as one message", () => {
    const photo = new File(["x"], "foto.png");
    expect(together([{ id: "1", text: "uno", files: [] }, { id: "2", text: "", files: [photo] }, { id: "3", text: "due", files: [] }]))
      .toEqual({ text: "uno\n\ndue", files: [photo] });
  });
});

describe("work found again after a restart", () => {
  it("is tied to the reply that was cut short", () => {
    expect(withRun([user("a"), engine("", { stopped: "closed" })], "r1").at(-1)!.runId).toBe("r1");
  });

  it("never touches a finished chat", () => {
    const done = [user("a"), engine("b")];
    expect(withRun(done, "r1")).toBe(done);
  });
});

describe("attachments", () => {
  it("shows few pictures in detail and many in small", () => {
    expect(imageEdge(1)).toBeGreaterThan(imageEdge(3));
    expect(imageEdge(3)).toBeGreaterThan(imageEdge(8));
  });

  it("shares the room between the videos", () => {
    expect(framesPerVideo(1, 0)).toBe(8);
    expect(framesPerVideo(2, 0)).toBe(4);
    expect(framesPerVideo(1, 5)).toBe(3);
    expect(framesPerVideo(4, 4)).toBe(1);
  });

  it("takes the frames along the whole video", () => {
    const times = frameTimes(10, 4);
    expect(times).toHaveLength(4);
    expect(times[0]).toBeGreaterThan(0);
    expect(times.at(-1)!).toBeLessThan(10);
    expect(times).toEqual([...times].sort((a, b) => a - b));
  });

  it("gives a name to a pasted picture", () => {
    expect(pastedName({ name: "image.png", type: "image/png" }, 2)).toBe("incollata-2.png");
    expect(pastedName({ name: "vacanze.jpg", type: "image/jpeg" }, 1)).toBe("vacanze.jpg");
  });

  it.each(["usa questo logo nel sito", "compila questo modulo", "converti in PDF", "aggiungi una colonna al foglio", "unisci i due file", "use this picture as the header"])(
    "are needed as files: %s", text => expect(usesAttachments(text)).toBe(true));
  it.each(["cosa vedi in questa foto?", "riassumi il documento", "perché mi dà questo errore?", "what is wrong here?"])(
    "are only looked at: %s", text => expect(usesAttachments(text)).toBe(false));
});

describe("answering a question of the agent by writing", () => {
  it.each(["sì", "Si", "ok", "va bene", "procedi!", "approvo", "ok procedi", "yes"])("%s approves", text => expect(answersApproval(text)).toBe("approved"));
  it.each(["no", "ok ma prima fai una copia", "sì però solo il primo", "usa un altro file"])("%s does not", text => expect(answersApproval(text)).toBe("denied"));
});

describe("the Enter key", () => {
  const key = (more: object) => ({ key: "Enter", shiftKey: false, ctrlKey: false, metaKey: false, isComposing: false, ...more });
  it("sends, and Shift+Enter makes a new line", () => {
    expect(enterSends(key({}))).toBe(true);
    expect(enterSends(key({ ctrlKey: true }))).toBe(true);
    expect(enterSends(key({ shiftKey: true }))).toBe(false);
    expect(enterSends(key({ isComposing: true }))).toBe(false);
    expect(enterSends(key({ key: "a" }))).toBe(false);
  });
});
