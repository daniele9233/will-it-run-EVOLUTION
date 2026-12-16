import { describe, expect, it } from "vitest";

import { mediaKind } from "./media";

describe("local media selection", () => {
  it("uses the supplied MIME type before the file name", () => {
    expect(mediaKind({ name: "photo", type: "image/png", size: 12 })).toBe("image");
    expect(mediaKind({ name: "clip.png", type: "video/webm", size: 12 })).toBe("video");
    expect(mediaKind({ name: "note.jpg", type: "text/plain", size: 12 })).toBeNull();
  });

  it("recognizes typical Windows files when the MIME type is missing", () => {
    expect(mediaKind({ name: "still.JPEG", type: "", size: 12 })).toBe("image");
    expect(mediaKind({ name: "v1.final.MP4", type: "application/octet-stream", size: 12 })).toBe("video");
  });

  it("rejects empty or unrelated files", () => {
    expect(mediaKind({ name: "logo.png", type: "image/png", size: 0 })).toBeNull();
    expect(mediaKind({ name: "clip.mov.txt", type: "", size: 12 })).toBeNull();
    expect(mediaKind({ name: "notes", type: "", size: 12 })).toBeNull();
  });
});
