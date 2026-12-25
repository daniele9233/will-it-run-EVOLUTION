import { coreRequest } from "./core";
import { CoreError, readableError } from "./errors";

const root = "/v1/cad3d";

export type StudioLight = "honey" | "sea" | "blue" | "studio";
export type StudioGround = "piazza_cobble" | "studio_cyclorama" | "marble_plinth" | "nature_ground" | "none";
export type StudioProfile = "freecad" | "architectural-facade";
export type StudioStyle = "cycles" | "animation" | "anime" | "low-poly";
export type StudioFrame = "landscape" | "portrait" | "square" | "reference";
export type StudioDirection = Record<"warmth" | "saturation" | "contrast" | "wetness" | "exposure", number>;
export type StudioComposition = Record<"left" | "top" | "right" | "bottom" | "yaw" | "pitch" | "eye_level" | "lens", number>;
interface StudioCameraMatch {
  width: number;
  height: number;
  landmarks: { photo: [number, number]; world: [number, number, number] }[];
}
export interface StudioRender {
  scene: string;
  revision: string;
  light: StudioLight;
  ground: StudioGround;
  device: string;
  style?: StudioStyle;
  frame?: StudioFrame;
  camera_match?: StudioCameraMatch | null;
  composition?: StudioComposition | null;
  photo_aspect?: number | null;
  mesh_faces?: number;
  faces: number;
  parts: number;
  details?: number;
  geometry_seconds?: number;
  render_seconds: number;
  hero_seconds: number;
}
export interface StudioOptions {
  light: StudioLight;
  ground: StudioGround;
  operation: string;
  style?: StudioStyle;
  frame?: StudioFrame;
  direction?: StudioDirection;
  camera_match?: StudioCameraMatch;
  composition?: StudioComposition;
  photo_aspect?: number;
}
export interface StudioGeneration {
  code: string;
  defects: string[];
  generation_seconds: number;
  decode_tps?: number | null;
  plan?: object;
}

export function studioStatus() {
  return coreRequest<{ available: boolean; freecad: string | null; blender: string | null; kit: string | null;
    blender_version: string | null; cycles_devices: string[] }>("GET", root + "/status");
}

export function studioGenerate(data: {
  operation: string;
  model_id: string;
  models_dir?: string;
  prompt: string;
  reference?: string;
  code?: string;
  feedback?: string;
  scene?: string;
  revision?: string;
  profile?: StudioProfile;
}) {
  return coreRequest<StudioGeneration>("POST", root + "/generate", data);
}

export function studioDirectLook(data: {
  operation: string;
  model_id: string;
  models_dir?: string;
  prompt: string;
  reference?: string;
  style: StudioStyle;
}) {
  return coreRequest<{ direction: StudioDirection; composition: StudioComposition | null }>("POST", root + "/generate", { ...data, phase: "look" });
}

export function studioCompare(data: {
  operation: string;
  model_id: string;
  models_dir?: string;
  prompt: string;
  reference: string;
  scene: string;
  revision: string;
  candidate_scene: string;
  candidate_revision: string;
}) {
  return coreRequest<{ preferred: "original" | "candidate"; reason: string }>("POST", root + "/generate", { ...data, phase: "compare" });
}

export function studioBuild(options: StudioOptions, code: string) {
  return coreRequest<StudioRender>("POST", root + "/build", { ...options, code });
}

export function studioRerender(options: StudioOptions, scene: string, basisRevision?: string) {
  return coreRequest<StudioRender>("POST", root + "/rerender", { ...options, scene, basis_revision: basisRevision });
}

export function studioGeometry(scene: string) {
  const params = new URLSearchParams({ scene });
  return coreRequest<{ code: string }>("GET", root + "/geometry?" + params);
}

export function studioCancel(operation: string) {
  return coreRequest<{ cancelled: boolean }>("POST", root + "/cancel/" + operation);
}

export function studioPreview(render: StudioRender, kind: "hero" | "quad" | "glb") {
  const params = new URLSearchParams({ scene: render.scene, revision: render.revision, kind });
  return coreRequest<{ image: string }>("GET", root + "/preview?" + params);
}

export function studioOpen(render: StudioRender, kind: "blend" | "glb" | "folder") {
  return coreRequest("POST", root + "/open", { scene: render.scene, revision: render.revision, kind });
}

export function studioExport(render: StudioRender, destination: string) {
  return coreRequest("POST", root + "/export", { scene: render.scene, revision: render.revision, destination });
}

export function studioError(failure: unknown) {
  const raw = failure instanceof CoreError ? failure.raw : String(failure);
  const message = readableError(raw);
  const match = /^Core HTTP \d+[^:]*: ([\s\S]*)$/.exec(raw);
  if (!match?.[1]) return { stage: "", error: message };
  try {
    const { detail } = JSON.parse(match[1]);
    return typeof detail === "string" ? { stage: "", error: detail }
      : { stage: String(detail?.stage ?? ""), error: String(detail?.error ?? message) };
  } catch {
    return { stage: "", error: message };
  }
}
