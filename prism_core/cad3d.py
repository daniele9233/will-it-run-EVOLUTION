"""Prism Studio 3D request orchestration. Mounted only on the authenticated core router."""

from __future__ import annotations

import json
import re
import shutil
import threading
import time
from tempfile import NamedTemporaryFile
from contextlib import contextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import freecad_engine as cad, photoreal_stage as photo
from .blender_looks import ArtDirection, CameraMatch, Frame, Look, PhotoComposition, PhotoDirection, look_prompt
from .facade_plan import FacadePlan, compile_plan, skill_prompt
from .paths import redact_text

# Each stage briefly acquires this lock. Blender and FreeCAD never contend with each other.
_jobs: dict[UUID, threading.Event] = {}
_lock = threading.Lock()
_work = threading.Lock()


class Options(BaseModel):
    operation: UUID
    light: photo.Light = "honey"
    ground: photo.Ground = "piazza_cobble"
    style: Look = "cycles"
    frame: Frame = "landscape"
    direction: ArtDirection | None = None
    camera_match: CameraMatch | None = None
    composition: PhotoComposition | None = None
    photo_aspect: float | None = Field(default=None, ge=.2, le=5)


class Build(Options):
    code: str = Field(min_length=1, max_length=42_000)


class Rerender(Options):
    scene: UUID
    basis_revision: UUID | None = None


class Artifact(BaseModel):
    scene: UUID
    revision: UUID
    kind: Literal["blend", "glb", "folder"]


class Export(BaseModel):
    scene: UUID
    revision: UUID
    destination: str


class Runtime(BaseModel):
    endpoint: str
    token: str = ""
    model: str
    vision: bool = False


class Generate(BaseModel):
    operation: UUID
    runtime: Runtime
    prompt: str = Field(min_length=1, max_length=20_000)
    reference: str | None = Field(default=None, max_length=5_000_000)
    code: str | None = Field(default=None, max_length=42_000)
    feedback: str | None = Field(default=None, max_length=5000)
    scene: UUID | None = None
    revision: UUID | None = None
    candidate_scene: UUID | None = None
    candidate_revision: UUID | None = None
    profile: Literal["freecad", "architectural-facade"] = "freecad"
    style: Look = "cycles"
    phase: Literal["geometry", "look", "compare"] = "geometry"


class GeometryEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    match: str = Field(min_length=1, max_length=2800)
    replacement: str = Field(max_length=4000)


class GeometryReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    defects: list[str] = Field(max_length=5)
    edits: list[GeometryEdit] = Field(max_length=8)

    def apply_to(self, source: str) -> str:
        for edit in self.edits:
            if source.count(edit.match) != 1:
                raise ValueError("Every match must be copied verbatim from a unique location in the previous script.")
            source = source.replace(edit.match, edit.replacement, 1)
        cad.checked_script(source)
        return source


class ScenePreference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preferred: Literal["original", "candidate"]
    reason: str = Field(max_length=350)


@contextmanager
def operation(key: UUID):
    with _lock:
        if not _work.acquire(blocking=False):
            raise HTTPException(409, "Prism Studio 3D sta già elaborando un'operazione.")
        cancel = _jobs[key] = threading.Event()
    try:
        yield cancel
    except cad.Cancelled as exc:
        raise HTTPException(409, str(exc)) from exc
    finally:
        with _lock:
            _jobs.pop(key, None)
            _work.release()


def render_dir(scene: UUID, revision: UUID) -> Path:
    return photo.output_root() / scene.hex / "renders" / revision.hex


def checked_render(scene: UUID, revision: UUID) -> Path:
    directory = render_dir(scene, revision)
    if not (directory / "result.json").is_file():
        raise HTTPException(404, "Render Prism Studio 3D non trovato.")
    return directory


def prepare_geometry(code: str, cancel: threading.Event) -> tuple[UUID, dict]:
    scene = uuid4()
    directory = photo.output_root() / scene.hex
    try:
        manifest = cad.build_geometry(code, directory / "geometry", cancel=cancel)
        return scene, manifest
    except Exception:
        if directory.is_dir():
            shutil.rmtree(directory, ignore_errors=True)
        raise


def do_render(scene: UUID, req: Options, cancel: threading.Event) -> dict:
    revision = uuid4()
    directory = render_dir(scene, revision)
    try:
        result = photo.render(photo.output_root() / scene.hex / "geometry", directory,
                              light=req.light, ground=req.ground, style=req.style, frame=req.frame,
                              direction=req.direction, camera_match=req.camera_match,
                              composition=req.composition, photo_aspect=req.photo_aspect, cancel=cancel)
        if cancel.is_set():
            raise cad.Cancelled("Operazione annullata.")
        result.update(scene=str(scene), revision=str(revision))
        (directory / "result.json").write_text(json.dumps(result), encoding="utf-8")
        return result
    except BaseException:
        if directory.is_dir():
            shutil.rmtree(directory, ignore_errors=True)
        raise


def generate(req: Generate, cancel: threading.Event) -> dict:
    runtime = req.runtime
    url = urlsplit(runtime.endpoint)
    if (url.scheme != "http" or url.hostname not in {"127.0.0.1", "::1", "localhost"}
            or url.username or url.password or url.query or url.fragment or url.path.rstrip("/") not in {"", "/v1"}
            or not url.port):
        raise ValueError("È richiesto un runtime Prism locale.")
    if req.reference and not re.fullmatch(r"data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+", req.reference):
        raise ValueError("Formato immagine di riferimento non valido.")
    image_list = [req.reference] if req.reference else []
    directing = req.phase == "look"
    composing = directing and bool(req.reference)
    comparing = req.phase == "compare"
    reviewing = req.phase == "geometry" and req.scene is not None and req.revision is not None
    if comparing:
        if not (req.reference and req.scene and req.revision and req.candidate_scene and req.candidate_revision):
            raise ValueError("Il confronto richiede la foto e due render.")
        image_list.extend([
            photo.preview(checked_render(req.scene, req.revision), "hero"),
            photo.preview(checked_render(req.candidate_scene, req.candidate_revision), "hero"),
        ])
    elif reviewing:
        if not req.code:
            raise ValueError("Script precedente richiesto per la revisione.")
        image_list.insert(0, photo.preview(checked_render(req.scene, req.revision), "hero"))
    if image_list and not runtime.vision:
        raise ValueError("Il modello locale selezionato non ha un proiettore visivo.")
    facade = req.phase == "geometry" and req.profile == "architectural-facade"
    task = req.prompt
    if comparing:
        system = ("Judge which of two editable Blender renders better reconstructs a reference photo. "
                  "Image 1 is the photo, image 2 the original and image 3 the candidate. "
                  "Prioritize the subject's silhouette, depth, real openings, visible structural details "
                  "and absence of misplaced objects. Treat the requested style separately from fidelity. "
                  "Select the candidate only for a material improvement without a major new defect. "
                  "In a tie prefer the original. Return the preferred option and a short reason.")
    else:
        system = look_prompt(req.style) if directing else (skill_prompt() if facade else cad.PROMPT)
    if directing:
        task += ("\nReturn one JSON object with the keys warmth, saturation, contrast, wetness and exposure. "
                 "Use the image and brief to choose the values.")
        if composing:
            task += ("\nAlso include a composition object with exactly these eight numeric keys: "
                     "left, top, right, bottom, yaw, pitch, eye_level, lens. Measure the visible subject's "
                     "bounds as fractions from the top left. Include the main structure as a whole, "
                     "including attached wings or domes. Exclude sky, foreground pavement, people and separate "
                     "buildings. If the subject is cropped by the photo, use 0 or 1 for that edge. Estimate "
                     "yaw from the predominant frontal face as azimuth divided by 80 degrees (left is negative). "
                     "Set pitch as the angle divided by 65 degrees (up is positive). Both range from -1 to 1. "
                     "For example a 12 degree left view has yaw=-0.15. Estimate eye_level relative to subject "
                     "height and lens in mm. A low street-level view of a large building typically has "
                     "eye_level below 0.12. Frontal perspective is yaw near 0.")
    elif req.reference and not comparing:
        task += ("\nUse the photo as the source for geometry and materials. Reproduce the main silhouette, "
                 "visible depth, count and spacing of repeated structural elements and genuinely open voids. "
                 "Keep the subject editable in 3D. Keep neighboring buildings outside the visible silhouette "
                 "unless they visibly occlude it in the photo. Keep "
                 "the pavement on a separate COBBLE role so it does not determine the subject framing.")
    if reviewing:
        task += ("\nThe first image is the current Blender render. The second, if present, is the target photo."
                 " Identify up to 5 concrete geometry or material mismatches and correct the most visible ones."
                 " Preserve correct parts and depth relationships. Focus on the silhouette, structural spacing, "
                 "openings, material roles and geometry the first render missed. Work from visible evidence for "
                 "each edit. If a body is changed by a cut, register the resulting solid after the last cut."
                 + (' Return a JSON object with "defects" and the full revised "plan".' if facade else
                    ' Return a JSON object with "defects" and "edits". For each edit, copy a short exact, '
                    'unique span of the previous script into "match" and supply valid Python for that '
                    'span in "replacement". Keep the edits focused. If no correction is warranted, '
                    'return empty defects and edits arrays.'))
    elif req.feedback:
        task += "\nFix the previous script after this FreeCAD error:\n" + req.feedback
    if req.code and not directing:
        task += "\nPrevious facade plan or geometry:\n" + req.code
    content = [{"type": "text", "text": task}]
    content.extend({"type": "image_url", "image_url": {"url": image}} for image in image_list)
    started = time.perf_counter()
    if cancel.is_set():
        raise cad.Cancelled("Operazione annullata.")
    payload = {
        "model": runtime.model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
        "max_tokens": 500 if comparing else 800 if directing else 3000 if facade or reviewing else 8192,
        "temperature": .15, "stream": True,
        "stream_options": {"include_usage": True},
    }
    if reviewing or facade or directing or comparing:
        payload["response_format"] = {"type": "json_object"}
    if directing:
        payload["json_schema"] = (PhotoDirection if composing else ArtDirection).model_json_schema()
    if facade:
        schema = FacadePlan.model_json_schema()
        if reviewing:
            definitions = schema.pop("$defs")
            schema = {
                "$defs": definitions, "type": "object", "additionalProperties": False,
                "properties": {"defects": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
                               "plan": schema},
                "required": ["defects", "plan"],
            }
        payload["json_schema"] = schema
    elif reviewing:
        payload["json_schema"] = GeometryReview.model_json_schema()
    elif comparing:
        payload["json_schema"] = ScenePreference.model_json_schema()
    endpoint = runtime.endpoint.rstrip("/")
    endpoint += "/chat/completions" if endpoint.endswith("/v1") else "/v1/chat/completions"
    headers = {"Authorization": f"Bearer {runtime.token}"} if runtime.token else {}
    def completion() -> tuple[str, dict, dict]:
        chunks = []
        timings = {}
        usage = {}
        with httpx.Client(timeout=httpx.Timeout(60, connect=5), trust_env=False) as client, \
                client.stream("POST", endpoint, headers=headers, json=payload) as response:
            if response.is_error:
                raise RuntimeError(f"Runtime locale HTTP {response.status_code}: {redact_text(response.read().decode(errors='replace'))[:1200]}")
            for line in response.iter_lines():
                if cancel.is_set():
                    raise cad.Cancelled("Operazione annullata.")
                if time.perf_counter() - started > 420:
                    raise TimeoutError("Il modello ha superato il tempo disponibile per la geometria.")
                if not line.startswith("data: ") or line == "data: [DONE]":
                    continue
                chunk = json.loads(line[6:])
                if chunk.get("error"):
                    raise RuntimeError(str(chunk["error"])[:1000])
                for choice in chunk.get("choices", []):
                    chunks.append(choice.get("delta", {}).get("content") or "")
                timings = chunk.get("timings") or timings
                usage = chunk.get("usage") or usage
        return "".join(chunks), timings, usage

    raw, timings, usage = completion()
    previous_tokens = 0
    for attempt in range(2 if facade or directing or reviewing else 1):
        defects = []
        plan = None
        try:
            if reviewing or facade or directing or comparing:
                report = json.loads(re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", raw, flags=re.IGNORECASE))
                if comparing:
                    return ScenePreference.model_validate(report).model_dump()
                if directing:
                    result = (PhotoDirection if composing else ArtDirection).model_validate(report).model_dump()
                    composition = result.pop("composition", None)
                    return {"direction": result, "composition": composition,
                            "generation_seconds": round(time.perf_counter() - started, 2),
                            "decode_tps": timings.get("predicted_per_second")}
                if reviewing and facade:
                    defects = report["defects"]
                    if not isinstance(defects, list) or not all(isinstance(item, str) for item in defects):
                        raise ValueError("Risposta del critic non valida.")
                if facade:
                    raw, plan = compile_plan(report["plan"] if reviewing else report)
                else:
                    review = GeometryReview.model_validate(report)
                    defects = review.defects
                    raw = review.apply_to(cad.clean_script(req.code or ""))
            break
        except (ValidationError, ValueError, TypeError, KeyError, SyntaxError) as exc:
            if not (facade or directing or reviewing) or attempt:
                raise
            previous_tokens = usage.get("completion_tokens") or 0
            correction = (
                "Correct the following JSON. Preserve valid choices. "
                "Correct or remove only invalid entries. Return the complete "
                + ("art direction JSON." if directing else
                   "critic JSON with defects and plan." if reviewing and facade else
                   "critic JSON with defects and exact edits." if reviewing else "facade plan as JSON.")
                + "\nValidation: " + str(exc)[:1800] + "\nPrevious response:\n" + raw[:18000]
            )
            retry_content = [{"type": "text", "text": task + "\n\n" + correction}, *content[1:]]
            payload["messages"][1] = {"role": "user", "content": retry_content}
            raw, timings, usage = completion()
    return {
        "code": cad.clean_script(raw), "defects": defects[:5],
        "generation_seconds": round(time.perf_counter() - started, 2),
        "decode_tps": timings.get("predicted_per_second"),
        "output_tokens": previous_tokens + (usage.get("completion_tokens") or 0) or None,
        **({"plan": plan} if plan is not None else {}),
    }


def mount(router: APIRouter) -> None:
    @router.get("/v1/cad3d/status")
    def status() -> dict:
        return photo.status()

    @router.post("/v1/cad3d/generate")
    def generate_geometry(req: Generate) -> dict:
        with operation(req.operation) as cancel:
            try:
                return generate(req, cancel)
            except (ValueError, KeyError, TypeError, RuntimeError, httpx.HTTPError, TimeoutError) as exc:
                if isinstance(exc, cad.Cancelled):
                    raise
                raise HTTPException(422, redact_text(str(exc))) from exc

    @router.post("/v1/cad3d/build")
    def build(req: Build) -> dict:
        with operation(req.operation) as cancel:
            started = time.perf_counter()
            try:
                scene, _ = prepare_geometry(req.code, cancel)
            except Exception as exc:
                if isinstance(exc, cad.Cancelled):
                    raise
                raise HTTPException(422, {"stage": "freecad", "error": redact_text(str(exc))}) from exc
            elapsed = round(time.perf_counter() - started, 2)
            try:
                return {**do_render(scene, req, cancel), "geometry_seconds": elapsed}
            except Exception as exc:
                directory = photo.output_root() / scene.hex
                if directory.is_dir():
                    shutil.rmtree(directory, ignore_errors=True)
                if isinstance(exc, cad.Cancelled):
                    raise
                raise HTTPException(422, {"stage": "cycles", "error": redact_text(str(exc))}) from exc

    @router.get("/v1/cad3d/geometry")
    def geometry_script(scene: UUID) -> dict:
        path = photo.output_root() / scene.hex / "geometry" / "geometry.py"
        if not path.is_file():
            raise HTTPException(404, "Geometria Prism Studio 3D non trovata.")
        return {"code": path.read_text(encoding="utf-8")}

    @router.post("/v1/cad3d/rerender")
    def rerender(req: Rerender) -> dict:
        with operation(req.operation) as cancel:
            if not (photo.output_root() / req.scene.hex / "geometry" / "manifest.json").is_file():
                raise HTTPException(404, "Geometria Prism Studio 3D non trovata.")
            try:
                if req.basis_revision is not None:
                    basis = checked_render(req.scene, req.basis_revision)
                    prior = json.loads((basis / "result.json").read_text(encoding="utf-8"))
                    config = basis / "render.json"
                    if "direction" not in prior and config.is_file():
                        prior["direction"] = json.loads(config.read_text(encoding="utf-8")).get("direction")
                    req = Rerender.model_validate({**req.model_dump(), **{
                        key: prior[key] for key in ("light", "ground", "style", "frame", "direction") if key in prior
                    }})
                return do_render(req.scene, req, cancel)
            except (ValueError, OSError, RuntimeError) as exc:
                if isinstance(exc, cad.Cancelled):
                    raise
                raise HTTPException(422, redact_text(str(exc))) from exc

    @router.post("/v1/cad3d/cancel/{key}")
    def cancel_job(key: UUID) -> dict:
        with _lock:
            running = _jobs.get(key)
            if running is not None:
                running.set()
        return {"cancelled": running is not None}

    @router.get("/v1/cad3d/preview")
    def preview(scene: UUID, revision: UUID, kind: Literal["hero", "quad", "glb"] = "hero") -> dict:
        try:
            return {"image": photo.preview(checked_render(scene, revision), kind)}
        except (OSError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.post("/v1/cad3d/open")
    def open_file(req: Artifact) -> dict:
        try:
            photo.open_artifact(checked_render(req.scene, req.revision), req.kind)
        except OSError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"ok": True}

    @router.post("/v1/cad3d/export")
    def export_glb(req: Export) -> dict:
        source = checked_render(req.scene, req.revision) / photo.ARTIFACTS["glb"]
        target = Path(req.destination)
        if not target.is_absolute() or target.suffix.lower() != ".glb":
            raise HTTPException(422, "Seleziona un file di destinazione .glb.")
        temporary = None
        try:
            with NamedTemporaryFile(dir=target.parent, delete=False) as handle:
                temporary = Path(handle.name)
                with source.open("rb") as stream:
                    shutil.copyfileobj(stream, handle)
            temporary.replace(target)
        except OSError as exc:
            raise HTTPException(422, str(exc)) from exc
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return {"ok": True}
