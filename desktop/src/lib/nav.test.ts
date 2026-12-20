import { describe, expect, it } from "vitest";
import { isPage, pages, primary } from "./nav";
import { cameraFor, cap, isRose, N } from "./backbone";

describe("offline interface", () => {
  it("only exposes the requested sections", () => {
    expect(pages).toHaveLength(15);
    expect(primary).toEqual(["home", "llm", "graph", "chat", "studio3d", "images", "videos"]);
    for (const id of ["teams", "workflows", "3d", "guide", "sessions", "arena", "unknown", "__proto__"]) {
      expect(isPage(id)).toBe(false);
    }
    for (const id of pages) expect(isPage(id)).toBe(true);
  });

  it("keeps the layer legend in sync with the graphic", () => {
    expect(N).toBe(40);
    expect(Array.from({ length: N }, (_, i) => i).filter(isRose)).toHaveLength(10);
  });

  it("spaces out exploded layers and keeps the axial camera shallow", () => {
    const iso = cameraFor("iso");
    expect(cameraFor("open").span).toBeGreaterThan(iso.span);
    expect(cameraFor("axial").pitch).toBeLessThan(iso.pitch);
    expect(cap(3, 0.55, 1.85)).toBe(1.85);
  });
});