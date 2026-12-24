import { describe, expect, it } from "vitest";
import { wantsPdfDocument } from "./chat";

describe("wantsPdfDocument", () => {
  it("detects Italian enterprise PDF document prompt", () => {
    expect(
      wantsPdfDocument(
        "scrivi un documento enterprise in pdf \nsu come installare rancher su un cluster a 3 nodi ubuntu",
      ),
    ).toBe(true);
    expect(wantsPdfDocument("genera una guida in PDF per Kubernetes")).toBe(true);
    expect(wantsPdfDocument("export report.pdf with metrics")).toBe(true);
  });

  it("ignores normal chat prompts without PDF creation intent", () => {
    expect(wantsPdfDocument("ciao come stai")).toBe(false);
    expect(wantsPdfDocument("spiegami cos'è Rancher")).toBe(false);
  });
});
