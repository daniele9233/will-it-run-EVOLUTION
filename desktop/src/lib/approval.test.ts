import { describe, expect, it } from "vitest";

import { answerParts, choices, details, questionOf } from "./approval";

const asked = (some: Partial<Parameters<typeof choices>[0]> = {}) => ({ tool: "powershell", arguments: { command: "npm test" }, covers: "", remember: "", once_per_target: false, never_bypass: false, ...some });
const labels = (some: Parameters<typeof asked>[0]) => choices(asked(some)).map(choice => choice.label);

describe("the ways to answer a request of Prism", () => {
  it("offers to remember only what can be remembered, and says exactly what", () => {
    expect(labels({ remember: "npm test …" })).toEqual(["Solo questa volta", "Sempre: npm test …", "Tutto in questa chat", "No"]);
    expect(labels({})).toEqual(["Solo questa volta", "Tutto in questa chat", "No"]);
  });

  it("names a folder, the web and an external tool for what they are", () => {
    expect(labels({ tool: "read_file", covers: "read:C:\\Dati", remember: "C:\\Dati", once_per_target: true })).toEqual(["Solo per questa richiesta", "Sempre in questa cartella", "Tutto in questa chat", "No"]);
    expect(labels({ tool: "web_search", covers: "web", remember: "web", once_per_target: true })).toEqual(["Solo per questa richiesta", "Consenti sempre il web", "No"]);
    expect(labels({ tool: "mcp__github__create_issue", remember: "github · create_issue", once_per_target: true })[1]).toBe("Sempre questo strumento");
  });

  it("leaves one yes and one no for what must be asked every time", () => {
    expect(labels({ tool: "delete_file", never_bypass: true })).toEqual(["Solo questa volta", "No"]);
  });

  it("shows commands, scripts and files as they are", () => {
    expect(details(asked())).toBe("npm test");
    expect(details(asked({ tool: "git", arguments: { args: "commit -m prova" } }))).toBe("git commit -m prova");
    expect(details(asked({ tool: "run_python", arguments: { code: "print(1)\nprint(2)" } }))).toBe("print(1)\nprint(2)");
    expect(details(asked({ tool: "read_file", arguments: { path: "a.txt" } }))).toBe("a.txt");
    expect(details(asked({ tool: "write_file", arguments: { content: "uno\ndue", path: "a.txt" } }))).toBe("a.txt\n\nuno\ndue");
    expect(JSON.parse(details(asked({ tool: "edit_file", arguments: { path: "a.txt", old: "x", new: "y" } })))).toEqual({ path: "a.txt", old: "x", new: "y" });
  });

  it("reads the questions of the model", () => {
    expect(questionOf(asked())).toBeNull();
    expect(questionOf(null)).toBeNull();
    expect(questionOf(asked({ tool: "ask_user", arguments: { question: "Quale?", options: ["A — il primo", "B"] } }))).toEqual({ question: "Quale?", options: ["A — il primo", "B"], multiple: false });
    expect(answerParts("A — il primo")).toEqual(["A", "il primo"]);
    expect(answerParts("B")).toEqual(["B", ""]);
  });
});
