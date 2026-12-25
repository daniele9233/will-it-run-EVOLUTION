import { describe, expect, it } from "vitest";
import { folderNameFromSource, wantsFiles } from "./chat";
import { downloadBytes, type ModelFileEntry } from "./core";
import { isChatWorkspace, newChatProject, projectName } from "./memory";

describe("wantsFiles", () => {
  it.each([
    "crea un documento Word con il preventivo",
    "scrivi un file di appunti sulla riunione",
    "Fammi un documento con le regole della casa",
    "vorrei un documento Word per il condominio",
    "scrivi la relazione in Word",
    "salvala in un file",
    "converti questo file in Word",
    "esporta la tabella in csv",
    "scrivimi note.md con i punti principali",
    "write a Word document about our plan",
    "save it as a markdown file",
    "crea un sito per la mia pizzeria",
    "genera uno script che rinomina le foto",
    "scrivi il file README.md del progetto",
    "fai un riassunto in un file",
    "vorrei la relazione in Word",
    "mi serve un file con gli orari",
  ])("gives the chat a folder: %s", message => expect(wantsFiles(message)).toBe(true));

  it.each([
    "ciao come stai",
    "spiegami cos'è Rancher",
    "fammi il riassunto del documento",
    "fammi un riassunto di questo file",
    "cosa c'è scritto in questo documento?",
    "come si scrive un documento Word?",
    "how do I write a Word document?",
    "scrivi una poesia sul mare",
    "scrivi in una parola cosa ne pensi",
    "write me a word about hope",
    "write it in a word or two",
    "voglio leggere il documento",
    "fammi vedere il file",
    "fammi capire cosa c'è in un documento Word",
    "mi serve capire il documento",
    `Riassumi questo testo: ${"il comitato scrive una nota. ".repeat(40)}Fine della nota, conservata in un documento.`,
  ])("answers in the chat: %s", message => expect(wantsFiles(message)).toBe(false));
});

describe("the folder a chat makes for itself", () => {
  const own = { kind: "folder" as const, location: "C:\\Users\\me\\AppData\\Local\\com.kikkoderiso.prism\\workspaces\\0b9f7d1e-6c1f-4a55-9a53-0d6a3f1f2c11" };

  it("is not a project with an unreadable name", () => {
    expect(isChatWorkspace(own)).toBe(true);
    expect(folderNameFromSource(own, false)).toBe("Generale");
    expect(folderNameFromSource(own, true)).toBe("Blender");
    expect(projectName(`folder:${own.location}`)).toBe("");
  });

  it("does not change the folders the person chose", () => {
    const chosen = { kind: "folder" as const, location: "D:\\workspaces\\sito" };
    expect(isChatWorkspace(chosen)).toBe(false);
    expect(folderNameFromSource(chosen, false)).toBe("sito");
    expect(isChatWorkspace(null)).toBe(false);
  });
});

describe("downloadBytes", () => {
  it("counts the vision file with the model", () => {
    const model = { size_bytes: 7_000, vision: { size_bytes: 900 } } as ModelFileEntry;
    expect(downloadBytes(model)).toBe(7_900);
    expect(downloadBytes({ ...model, vision: null })).toBe(7_000);
  });
});

describe("the folder of a new chat", () => {
  const at = (kind: "folder" | "github", location: string) => ({ source: { kind, location } });

  it("a project chosen by the person stays", () => {
    expect(newChatProject(at("folder", "C:\\lavori\\sito"))).toEqual(at("folder", "C:\\lavori\\sito"));
    expect(newChatProject(at("github", "io/sito"))).toEqual(at("github", "io/sito"));
  });

  it("the private folder of another chat does not follow", () => {
    expect(newChatProject(at("folder", "C:\\dati\\workspaces\\33f70aca-d020-4cc0-a747-4ba571c7edff"))).toBeNull();
    expect(newChatProject(null)).toBeNull();
  });
});
