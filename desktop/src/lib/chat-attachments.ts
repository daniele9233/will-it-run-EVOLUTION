import { invoke, isTauri } from "@tauri-apps/api/core";
import { mediaKind } from "./media";

const MAX_EDGE = 768;
const MAX_FILE_BYTES = 50 * 1024 * 1024;
const MAX_NATIVE_EXTRACT_BYTES = 20 * 1024 * 1024;
const MAX_TEXT_CHARS = 24_000;

export const MAX_ATTACHMENTS = 8;
export const visualKind = mediaKind;

const PLAIN_TEXT_RE = /\.(md|markdown|txt|log|csv|tsv|json|jsonc|ya?ml|toml|ini|cfg|conf|env|xml|svg|html?|css|scss|less|js|mjs|cjs|tsx?|jsx|py|pyw|rs|go|java|kt|cs|c|cc|cpp|cxx|h|hpp|swift|php|rb|lua|sh|bash|zsh|ps1|bat|cmd|sql|r|tex|bib|diff|patch|dockerfile|makefile)$/i;

/** Accept any non-empty local file (images, videos, PDFs, Office docs, archives, code, text, binaries). */
export function validAttachment(file: File) {
  return file.size > 0 && file.size <= MAX_FILE_BYTES;
}

function jpeg(source: CanvasImageSource, width: number, height: number) {
  const scale = Math.min(1, MAX_EDGE / Math.max(width, height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  const context = canvas.getContext("2d", { alpha: false });
  if (!context) throw new Error("attachment_decode");
  context.drawImage(source, 0, 0, canvas.width, canvas.height);
  return canvas.toDataURL("image/jpeg", 0.85);
}

function videoReady(video: HTMLVideoElement, name: string) {
  return new Promise<void>((resolve, reject) => {
    function clean() {
      clearTimeout(timer);
      video.removeEventListener(name, loaded);
      video.removeEventListener("error", failed);
    }
    function loaded() { clean(); resolve(); }
    function failed() { clean(); reject(new Error("attachment_decode")); }
    const timer = setTimeout(failed, 7000);
    video.addEventListener(name, loaded, { once: true });
    video.addEventListener("error", failed, { once: true });
  });
}

async function videoFrames(file: File) {
  const url = URL.createObjectURL(file);
  const video = document.createElement("video");
  video.muted = true;
  video.preload = "auto";
  try {
    const ready = videoReady(video, "loadeddata");
    video.src = url;
    await ready;
    if (!Number.isFinite(video.duration) || !video.videoWidth || !video.videoHeight || video.duration <= 0) {
      throw new Error("attachment_decode");
    }
    const frames: string[] = [];
    for (const fraction of [0.12, 0.5, 0.88]) {
      const sought = videoReady(video, "seeked");
      video.currentTime = video.duration * fraction;
      await sought;
      frames.push(jpeg(video, video.videoWidth, video.videoHeight));
    }
    return frames;
  } finally {
    video.removeAttribute("src");
    video.load();
    URL.revokeObjectURL(url);
  }
}

function isPlainTextFile(file: File): boolean {
  if (file.type.startsWith("text/") || file.type === "application/json" || file.type === "application/xml") {
    return true;
  }
  return PLAIN_TEXT_RE.test(file.name);
}

async function extractNonVisualFile(file: File): Promise<string> {
  if (isPlainTextFile(file)) {
    const slice = file.slice(0, MAX_TEXT_CHARS * 2);
    const text = await slice.text();
    const trimmed = text.slice(0, MAX_TEXT_CHARS);
    return `${trimmed}${file.size > trimmed.length ? "\n[contenuto troncato]" : ""}`;
  }
  if (isTauri()) {
    try {
      const buf = await file.slice(0, MAX_NATIVE_EXTRACT_BYTES).arrayBuffer();
      const bytes = Array.from(new Uint8Array(buf));
      const extracted = await invoke<string>("chat_extract_attachment", { name: file.name, bytes });
      if (extracted.trim()) return extracted;
    } catch { /* fall back to JS heuristic below */ }
  }
  const head = new Uint8Array(await file.slice(0, 65536).arrayBuffer());
  let nonPrintable = 0;
  for (let i = 0; i < Math.min(head.length, 4096); i++) {
    const b = head[i]!;
    if (b === 0 || (b < 9 || (b > 13 && b < 32))) nonPrintable++;
  }
  if (head.length > 0 && nonPrintable * 20 <= Math.min(head.length, 4096)) {
    const text = new TextDecoder("utf-8", { fatal: false }).decode(head).slice(0, MAX_TEXT_CHARS);
    return `${text}${file.size > head.length ? "\n[contenuto troncato]" : ""}`;
  }
  const kib = (file.size / 1024).toFixed(1);
  return `File allegato: ${file.name} (${kib} KiB, tipo: ${file.type || "binario"}).`;
}

export async function prepareAttachments(files: readonly File[]) {
  const images: string[] = [];
  const context: string[] = [];
  for (const file of files) {
    const kind = mediaKind(file);
    if (kind === "video") {
      images.push(...await videoFrames(file));
    } else if (kind === "image") {
      const bitmap = await createImageBitmap(file).catch(() => { throw new Error("attachment_decode"); });
      try { images.push(jpeg(bitmap, bitmap.width, bitmap.height)); }
      finally { bitmap.close(); }
    } else {
      const extracted = await extractNonVisualFile(file);
      context.push(`--- ${file.name} ---\n${extracted}`);
    }
  }
  return { images, context };
}
