import { describe, expect, it, vi } from "vitest";
import {
  formatStudio3DError,
  studio3dArtifactUrl,
  studio3dFetchBinary,
} from "./studio3d";

vi.mock("@tauri-apps/api/core", () => ({
  invoke: vi.fn(),
  isTauri: () => false,
}));

import { invoke } from "@tauri-apps/api/core";

describe("studio3d client helpers", () => {
  it("builds safe encoded artifact URLs for GLB, STEP, STL and FBX", () => {
    expect(studio3dArtifactUrl("proj_01", "steps/001_blockout.glb"))
      .toBe("/v1/studio3d/projects/proj_01/artifact?path=steps%2F001_blockout.glb");
    expect(studio3dArtifactUrl("proj_01", "master/part.step"))
      .toBe("/v1/studio3d/projects/proj_01/artifact?path=master%2Fpart.step");
    expect(studio3dArtifactUrl("proj_01", "master/part.stl"))
      .toBe("/v1/studio3d/projects/proj_01/artifact?path=master%2Fpart.stl");
    expect(studio3dArtifactUrl("proj_01", "master/rigged.fbx"))
      .toBe("/v1/studio3d/projects/proj_01/artifact?path=master%2Frigged.fbx");
  });

  it("normalizes raw binary responses from core_binary without Base64", async () => {
    const mockInvoke = vi.mocked(invoke);
    mockInvoke.mockResolvedValueOnce(new Uint8Array([0x67, 0x6c, 0x54, 0x46]).buffer);
    const buf = await studio3dFetchBinary("abc123", "steps/001_blockout.glb");
    expect(buf).toBeInstanceOf(ArrayBuffer);
    expect(new Uint8Array(buf)).toEqual(new Uint8Array([0x67, 0x6c, 0x54, 0x46]));
    expect(mockInvoke).toHaveBeenCalledWith("core_binary", {
      path: "/v1/studio3d/projects/abc123/artifact?path=steps%2F001_blockout.glb",
    });

    mockInvoke.mockResolvedValueOnce([1, 2, 3, 4]);
    const bufFromArray = await studio3dFetchBinary("abc123", "renders/hero.png");
    expect(Array.from(new Uint8Array(bufFromArray))).toEqual([1, 2, 3, 4]);
  });

  it("extracts readable FastAPI detail messages from Core HTTP errors", () => {
    expect(formatStudio3DError(new Error('Core HTTP 409 Conflict: {"detail":"GPU Lease occupato"}')))
      .toBe("GPU Lease occupato");
    expect(
      formatStudio3DError(
        new Error(
          'Core HTTP 422 Unprocessable Entity: {"detail":[{"type":"missing","loc":["body","prompt"],"msg":"Field required","input":null}]}',
        ),
      ),
    ).toBe("body.prompt: Field required");
    expect(formatStudio3DError(new Error('Core HTTP 500: {"detail":{"message":"Errore interno"}}')))
      .toBe("Errore interno");
    expect(formatStudio3DError("Plain error")).toBe("Plain error");
  });
});
