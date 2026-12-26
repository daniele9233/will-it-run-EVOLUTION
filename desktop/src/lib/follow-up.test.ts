import { describe, expect, it } from "vitest";
import { managedAgentSpec, MIN_TOOLS_WINDOW, savedMessages, worksWithTools } from "./chat";
import { followedAnswer, forModel, type Message } from "./chat-turns";

const user = (content: string, more: Partial<Message> = {}): Message => ({ role: "user", content, ...more });
const engine = (content: string, more: Partial<Message> = {}): Message => ({ role: "assistant", content, ...more });

describe("the work of the messages before", () => {
  it("is picked up from the last answer of the agent", () => {
    expect(followedAnswer(forModel([user("a"), engine("b", { answerId: "r1" }), user("c")]))).toEqual({ follows: "r1", newer: 1 });
    expect(followedAnswer(forModel([user("a"), engine("b", { answerId: "r1" }), user("c"), engine("d", { answerId: "r2" }), user("e")]))).toEqual({ follows: "r2", newer: 1 });
  });

  it("counts what was said since, also when an answer was stopped", () => {
    expect(followedAnswer(forModel([user("a"), engine("b", { answerId: "r1" }), user("c"), engine("", { stopped: "user" }), user("d")]))).toEqual({ follows: "r1", newer: 3 });
  });

  it("is still there when Prism opens again", () => {
    const onDisk = JSON.parse(JSON.stringify([user("a"), engine("b", { answerId: "r1" })])) as unknown[];
    expect(followedAnswer(forModel([...savedMessages(onDisk), user("c")]))).toEqual({ follows: "r1", newer: 1 });
  });

  it("does not exist in a chat the agent never answered", () => {
    expect(followedAnswer(forModel([user("a"), engine("b"), user("c")]))).toBeUndefined();
    expect(followedAnswer([])).toBeUndefined();
  });
});

describe("tools in every local chat", () => {
  const chat = { cloud: false, window: 32_768, blenderByHand: false };
  it("are there without choosing a project", () => expect(worksWithTools(chat)).toBe(true));
  it("stay away from small windows, cloud models and a Blender driven by hand", () => {
    expect(worksWithTools({ ...chat, window: MIN_TOOLS_WINDOW - 1 })).toBe(false);
    expect(worksWithTools({ ...chat, cloud: true })).toBe(false);
    expect(worksWithTools({ ...chat, blenderByHand: true })).toBe(false);
  });

  it("leave an everyday chat its own way of talking", () => {
    const base = { modelId: "m", modelsDir: undefined, ctxSize: 0, backend: "llama.cpp" as const };
    expect(managedAgentSpec({ ...base, reasoning: false, everyday: true })).toMatchObject({ temperature: 0.6, trace: true, enable_thinking: "auto" });
    expect(managedAgentSpec({ ...base, reasoning: true, everyday: true }).enable_thinking).toBe(true);
    expect(managedAgentSpec({ ...base, reasoning: false })).not.toHaveProperty("trace");
  });
});
