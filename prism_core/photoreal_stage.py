"""Run Prism's Blender look-dev worker against a validated FreeCAD scene."""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import time
from functools import lru_cache
from pathlib import Path
from threading import Event
from typing import Literal

from . import blender_headless, freecad_engine
from .blender_looks import ArtDirection, CameraMatch, Frame, FRAMES, Look, PhotoComposition

Light = Literal["honey", "sea", "blue", "studio"]
Ground = Literal["piazza_cobble", "studio_cyclorama", "marble_plinth", "nature_ground", "none"]
ARTIFACTS = {
    "hero": "hero.png", "quad": "quad_views.png",
    "blend": "scene_photoreal.blend", "glb": "preview_pbr.glb",
}
WORKER = Path(__file__).with_name("photoreal_blender.py")


def find_kit() -> Path | None:
    override = os.environ.get("PRISM_CINEMATIC_KIT")
    roots = [Path(override).expanduser()] if override else [
        Path(__file__).with_name("assets") / "cinematic_kit",
        *(root / "cinematic-kikkoderiso-skills-blender" for root in freecad_engine.tools_roots()),
    ]
    for root in roots:
        if all((root / file).is_file() for file in (
            "assets/materials.json", "assets/light.json", "scripts/stage.py", "scripts/olw/mats.py",
        )) and (root / "assets" / "maps").is_dir():
            return root.resolve()
    return None


def output_root() -> Path:
    return freecad_engine.cad_data_dir() / "cad3d"


@lru_cache(maxsize=4)
def cycle_devices(blender: Path, binary_mtime: int) -> tuple[str, ...]:
    try:
        process = subprocess.run(
            [str(blender), "-b", "--factory-startup", "--disable-autoexec", "--python",
             str(WORKER.resolve()), "--", "--devices"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=12, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        marker = "PRISM_CYCLES_DEVICES="
        for line in process.stdout.splitlines():
            if line.startswith(marker):
                return tuple(json.loads(line.removeprefix(marker)))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return ()


def status() -> dict:
    cad = freecad_engine.find_freecad()
    blender = blender_headless.find_blender_executable()
    kit = find_kit()
    version = blender_headless.blender_version(blender)
    compatible = supports_blender(version)
    return {
        "available": bool(cad and blender and kit and compatible),
        "freecad": str(cad) if cad else None,
        "blender": str(blender) if blender else None,
        "kit": str(kit) if kit else None,
        "blender_version": version,
        "cycles_devices": cycle_devices(blender, blender.stat().st_mtime_ns) if blender and compatible else (),
    }


def supports_blender(version: str | None) -> bool:
    parsed = re.match(r"(\d+)\.(\d+)", version or "")
    return bool(parsed and tuple(map(int, parsed.groups())) >= (5, 3))


def render(geometry: Path, directory: Path, *, light: Light = "honey",
           ground: Ground = "piazza_cobble", cancel: Event | None = None,
           style: Look = "cycles", frame: Frame = "landscape", direction: ArtDirection | None = None,
           camera_match: CameraMatch | None = None,
           composition: PhotoComposition | None = None, photo_aspect: float | None = None,
           width: int | None = None, height: int | None = None, samples: int = 48) -> dict:
    kit = find_kit()
    blender = blender_headless.find_blender_executable()
    if not kit or not blender:
        raise RuntimeError("Blender o kit Cinematic PBR non rilevato. Verifica PRISM_BLENDER e PRISM_CINEMATIC_KIT.")
    if not supports_blender(blender_headless.blender_version(blender)):
        raise RuntimeError("Il rendering Prism Studio richiede Blender 5.3 o successivo.")
    manifest = freecad_engine.load_manifest(geometry)
    directory.mkdir(parents=True, exist_ok=False)
    config = directory / "render.json"
    frame_width, frame_height = FRAMES[frame]
    if frame == "reference" and photo_aspect:
        frame_width = round(1280 * min(1., photo_aspect))
        frame_height = round(1280 / max(1., photo_aspect))
    camera_input = camera_match.model_dump() if camera_match else None
    framing = composition.model_dump() if composition else None
    art_direction = direction.model_dump() if direction else None
    config.write_text(json.dumps({
        "kit": str(kit), "geometry": str(geometry.resolve()), "parts": manifest["parts"],
        "details": manifest.get("details", []),
        "light": light, "ground": ground, "out": str(directory.resolve()),
        "width": width or frame_width, "height": height or frame_height, "samples": samples,
        "style": style, "direction": art_direction, "camera_match": camera_input, "composition": framing,
    }), encoding="utf-8")
    start = time.perf_counter()
    try:
        output = freecad_engine.run_headless(
            [str(blender), "-b", "--factory-startup", "--disable-autoexec", "--python-exit-code", "1",
             "--python", str(WORKER.resolve()), "--", str(config.resolve())],
            directory, "blender.log", timeout=600, cancel=cancel,
        )
    except RuntimeError as exc:
        error = directory / "camera-error.txt"
        if not isinstance(exc, freecad_engine.Cancelled) and error.is_file():
            raise ValueError(error.read_text(encoding="utf-8")) from exc
        raise
    paths = {key: directory / file for key, file in ARTIFACTS.items()}
    if not all(path.is_file() and path.stat().st_size > 100 for path in paths.values()):
        raise RuntimeError(f"Artefatti Blender incompleti: {output[-1800:]}")
    metrics = json.loads((directory / "metrics.json").read_text(encoding="utf-8"))
    return {**metrics, "render_seconds": round(time.perf_counter() - start, 2),
            "light": light, "ground": ground, "style": style, "frame": frame, "parts": len(manifest["parts"]),
            "direction": art_direction, "camera_match": camera_input, "composition": framing, "photo_aspect": photo_aspect,
            "details": len(manifest.get("details", [])),
            "faces": sum(part["faces"] for part in manifest["parts"]),
            "vertices": sum(part["vertices"] for part in manifest["parts"])}


def preview(directory: Path, kind: Literal["hero", "quad", "glb"]) -> str:
    path = directory / ARTIFACTS[kind]
    if not path.is_file():
        raise FileNotFoundError(path.name)
    if path.stat().st_size > 32_000_000:
        raise ValueError("File troppo grande per l'anteprima. Usa Esporta .glb.")
    content_type = "model/gltf-binary" if kind == "glb" else "image/png"
    return f"data:{content_type};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def open_artifact(directory: Path, kind: Literal["blend", "glb", "folder"]) -> None:
    path = directory if kind == "folder" else directory / ARTIFACTS[kind]
    if not path.exists():
        raise FileNotFoundError(path.name)
    if kind == "blend" and (exe := blender_headless.find_blender_executable()):
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen([str(exe), str(path)], creationflags=flags)
    elif kind == "glb":
        subprocess.Popen(["explorer.exe", f"/select,{path}"] if os.name == "nt" else
                         (["open", "-R", str(path)] if sys.platform == "darwin" else ["xdg-open", str(directory)]))
    elif os.name == "nt":
        os.startfile(str(path))
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
