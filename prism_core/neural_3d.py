"""Neural 3D Reconstruction (`MapAnything` Apache-2.0) & Swappable 2-Stage MeshGen (`Hunyuan3D-2.1`).

Enforces Milestone 3 invariants from `STUDIO3D_SKILL.md`:
  - **MapAnything (Apache-2.0 only):** enforces `facebook/map-anything-apache`, blocks CC-BY-NC-4.0,
    supports Windows CUDA & macOS Apple Silicon MPS (`PYTORCH_ENABLE_MPS_FALLBACK=1`), and performs
    exact deterministic OpenCV → glTF Y-up → Blender Z-up camera matrix conversion (`det = +1`).
  - **Swappable `MeshGenAdapter` + `Hunyuan3DAdapter` (2-Stage Process Isolation):**
    - Stage 1 (Process A): `Hunyuan3D-DiT` Shape (~10 GiB) → atomic `steps/001_hunyuan_shape.glb` → process exits (OS reclaims 100% VRAM).
    - Stage 2 (Process B): `Hunyuan3D-Paint` PBR (auto `--low-vram` / CPU offload on GPUs < 22 GiB such as RTX 4080 SUPER 16 GiB!) → atomic `steps/002_hunyuan_paint.glb` → process exits (OS reclaims 100% VRAM).
  - **NDJSON `stdout` worker IPC** + full process-tree reaping (`taskkill /F /T` / `killpg`) in `finally`.
"""

from __future__ import annotations

import base64
import json
import math
import os
import platform
import re
import signal
import subprocess
import tempfile
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from .paths import redact_text
from .studio3d_runtimes import (
    MAPANYTHING_ALLOWED_CHECKPOINT,
    MAPANYTHING_FORBIDDEN_CHECKPOINTS,
    resolve_pack_python,
)

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
WORKERS_DIR = Path(__file__).resolve().parent / "workers"
_DATA_URL_RE = re.compile(r"^data:image/(png|jpeg|jpg|webp);base64,([A-Za-z0-9+/=\s]+)$", re.IGNORECASE)


class NeuralLicenseError(ValueError):
    """Raised when a forbidden non-commercial checkpoint is requested."""


# ---------------------------------------------------------------------------
# Mathematical Coordinate Transforms: OpenCV Camera -> glTF Y-Up -> Blender Z-Up
# ---------------------------------------------------------------------------

def _mat4_mul(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    return [
        [sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)]
        for r in range(4)
    ]


def _mat3_det(m: list[list[float]]) -> float:
    return (
        m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
        - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
        + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
    )


# Similarity flip OpenCV (+X right, +Y down, +Z forward) <-> OpenGL/glTF (+X right, +Y up, -Z forward)
_C_CV2GL: list[list[float]] = [
    [1.0, 0.0, 0.0, 0.0],
    [0.0, -1.0, 0.0, 0.0],
    [0.0, 0.0, -1.0, 0.0],
    [0.0, 0.0, 0.0, 1.0],
]

# Right-handed glTF Y-up (+Y up, +Z toward viewer) -> Blender Z-up (+Z up, -Y toward viewer)
# Matches Blender's `bpy.ops.import_scene.gltf` exact basis change: (x, y, z)_glTF -> (x, -z, y)_Blender.
_R_YUP2ZUP: list[list[float]] = [
    [1.0, 0.0, 0.0, 0.0],
    [0.0, 0.0, -1.0, 0.0],
    [0.0, 1.0, 0.0, 0.0],
    [0.0, 0.0, 0.0, 1.0],
]


def opencv_c2w_to_gltf_matrix(c2w_cv: list[list[float]]) -> list[list[float]]:
    """Convert an OpenCV 4x4 camera-to-world matrix into glTF/Three.js Y-up camera-to-world."""
    if len(c2w_cv) != 4 or any(len(row) != 4 for row in c2w_cv):
        raise ValueError("La matrice c2w OpenCV deve essere 4x4.")
    mat = [[float(v) for v in row] for row in c2w_cv]
    return _mat4_mul(_mat4_mul(_C_CV2GL, mat), _C_CV2GL)


def opencv_c2w_to_blender_matrix(c2w_cv: list[list[float]]) -> list[list[float]]:
    """Convert an OpenCV 4x4 camera-to-world pose into the exact matching Blender Z-up camera matrix_world.

    Preserves handedness (`det(R) = +1`) and matches Blender's native `import_scene.gltf` mesh orientation.
    """
    gltf_m = opencv_c2w_to_gltf_matrix(c2w_cv)
    bl_m = _mat4_mul(_R_YUP2ZUP, gltf_m)
    det = _mat3_det(bl_m)
    if not math.isclose(det, 1.0, abs_tol=1e-2):
        raise ValueError(f"Matrice camera Blender non ortogonale/destrorsa (det={det:.4f}).")
    return [[round(v, 7) for v in row] for row in bl_m]


def validate_mapanything_checkpoint(checkpoint: str | None) -> str:
    """Strictly enforce Apache-2.0 checkpoint (`facebook/map-anything-apache`) and block CC-BY-NC."""
    clean = (checkpoint or MAPANYTHING_ALLOWED_CHECKPOINT).strip()
    if clean.lower() in MAPANYTHING_FORBIDDEN_CHECKPOINTS:
        raise NeuralLicenseError(
            "Checkpoint `facebook/map-anything` (CC-BY-NC-4.0 non commerciale) bloccato dalle policy di Prism. "
            f"Usa esclusivamente `{MAPANYTHING_ALLOWED_CHECKPOINT}` (Apache-2.0)."
        )
    if clean != MAPANYTHING_ALLOWED_CHECKPOINT and not Path(clean).is_dir():
        raise NeuralLicenseError(
            f"Checkpoint MapAnything non autorizzato: '{clean}'. Consentito: '{MAPANYTHING_ALLOWED_CHECKPOINT}'."
        )
    return clean


# ---------------------------------------------------------------------------
# Reference Photo Materialization & Subprocess NDJSON Runner
# ---------------------------------------------------------------------------

def materialize_reference_images(references: list[str], inputs_dir: Path) -> list[Path]:
    """Decode base64 data URLs (or copy verified files) into `<project>/inputs/`."""
    inputs_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for idx, ref in enumerate(references[:12]):
        raw = (ref or "").strip()
        if not raw:
            continue
        m = _DATA_URL_RE.match(raw)
        if m:
            ext = "jpg" if m.group(1).lower() in ("jpeg", "jpg") else m.group(1).lower()
            blob = base64.b64decode(m.group(2))
            out = inputs_dir / f"ref_{idx + 1:02d}.{ext}"
            out.write_bytes(blob)
            written.append(out)
        else:
            p = Path(raw)
            if p.is_file():
                out = inputs_dir / f"ref_{idx + 1:02d}{p.suffix or '.png'}"
                out.write_bytes(p.read_bytes())
                written.append(out)
    return written


def _kill_and_reap(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is None:
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=6,
                    creationflags=NO_WINDOW,
                    check=False,
                )
            else:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                    proc.wait(timeout=2.0)
                except Exception:
                    try:
                        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                    except Exception:
                        proc.kill()
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    try:
        proc.wait(timeout=2.0)
    except Exception:
        pass


def run_isolated_ndjson_worker(
    python_bin: Path,
    worker_script: Path,
    args: list[str],
    *,
    extra_env: dict[str, str] | None = None,
    timeout_s: float = 420.0,
    cancel_event: threading.Event | None = None,
    register_proc: Any = None,
    on_event: Any = None,
) -> dict[str, Any]:
    """Spawn an isolated ephemeral Python worker, stream NDJSON stdout events, and guarantee OS VRAM release on exit."""
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    if extra_env:
        env.update(extra_env)

    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "env": env,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = NO_WINDOW
    else:
        popen_kwargs["start_new_session"] = True

    cmd = [str(python_bin), str(worker_script), *args]
    t0 = time.perf_counter()
    proc = subprocess.Popen(cmd, **popen_kwargs)
    worker_pid = proc.pid
    if register_proc:
        register_proc(proc)

    events: list[dict[str, Any]] = []
    done_payload: dict[str, Any] = {}
    error_payload: dict[str, Any] | None = None

    def _reader() -> None:
        nonlocal done_payload, error_payload
        assert proc.stdout is not None
        for line in proc.stdout:
            s = line.strip()
            if not s.startswith("{"):
                continue
            try:
                evt = json.loads(s)
            except json.JSONDecodeError:
                continue
            if not isinstance(evt, dict):
                continue
            events.append(evt)
            if on_event:
                try:
                    on_event(evt)
                except Exception:
                    pass
            kind = evt.get("event")
            if kind == "done":
                done_payload = evt
            elif kind == "error":
                error_payload = evt

    stderr_chunks: list[str] = []

    def _drain_stderr() -> None:
        if proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                stderr_chunks.append(line)
        except Exception:
            pass

    reader_thread = threading.Thread(target=_reader, daemon=True)
    stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
    reader_thread.start()
    stderr_thread.start()
    try:
        deadline = time.monotonic() + timeout_s
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                _kill_and_reap(proc)
                raise InterruptedError("Worker neurale Studio 3D annullato dall'utente.")
            if time.monotonic() > deadline:
                _kill_and_reap(proc)
                raise TimeoutError(f"Timeout esecuzione worker neurale ({worker_script.name}).")
            time.sleep(0.08)
        reader_thread.join(timeout=5.0)
        stderr_thread.join(timeout=5.0)
        stderr_txt = "".join(stderr_chunks)
        rc = proc.returncode
    finally:
        _kill_and_reap(proc)
        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except Exception:
                    pass
        if register_proc:
            register_proc(None)

    duration_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    if error_payload is not None:
        raise RuntimeError(redact_text(str(error_payload.get("message") or "Errore nel worker neurale.")))
    if rc != 0:
        tail = redact_text((stderr_txt or "").strip()[-1500:])
        raise RuntimeError(f"Worker {worker_script.name} terminato con codice {rc}: {tail}")
    return {
        "ok": True,
        "worker_pid": worker_pid,
        "duration_ms": duration_ms,
        "done": done_payload,
        "events": events,
    }


# ---------------------------------------------------------------------------
# 3A. MapAnything Adapter (Apache-2.0, Windows CUDA + macOS MPS)
# ---------------------------------------------------------------------------

class MapAnythingAdapter:
    """Runs isolated `facebook/map-anything-apache` metric 3D reconstruction."""

    def __init__(self, *, worker_script: Path | None = None) -> None:
        self.worker_script = worker_script or (WORKERS_DIR / "mapanything_runner.py")

    def reconstruct(
        self,
        *,
        image_paths: list[Path],
        glb_path: Path,
        poses_path: Path,
        checkpoint: str = MAPANYTHING_ALLOWED_CHECKPOINT,
        stride: int = 2,
        cancel_event: threading.Event | None = None,
        register_proc: Any = None,
        on_event: Any = None,
    ) -> dict[str, Any]:
        safe_ckpt = validate_mapanything_checkpoint(checkpoint)
        if not image_paths:
            raise ValueError("MapAnything richiede almeno una foto di riferimento.")
        py_bin = resolve_pack_python("mapanything")
        if py_bin is None:
            raise RuntimeError(
                "Runtime isolato `MapAnything` (Python 3.12 · Apache-2.0) non installato. "
                "Apri 'Runtime AI Isolati' in Studio 3D per installarlo (riserva disco 15 GiB verificata)."
            )

        glb_path.parent.mkdir(parents=True, exist_ok=True)
        poses_path.parent.mkdir(parents=True, exist_ok=True)

        extra_env = {
            "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",
            "PYTORCH_ENABLE_MPS_FALLBACK": "1",
        }
        args = [
            "--checkpoint", safe_ckpt,
            "--output-glb", str(glb_path.resolve()),
            "--output-poses", str(poses_path.resolve()),
            "--stride", str(max(1, int(stride))),
            "--images", *[str(p.resolve()) for p in image_paths],
        ]
        res = run_isolated_ndjson_worker(
            py_bin,
            self.worker_script,
            args,
            extra_env=extra_env,
            timeout_s=420.0,
            cancel_event=cancel_event,
            register_proc=register_proc,
            on_event=on_event,
        )
        if not glb_path.is_file():
            raise RuntimeError("MapAnything non ha prodotto il file metrico preview .glb.")

        # Normalize & ensure Blender-converted camera poses exist in cameras/poses.json
        cameras_data: dict[str, Any] = {"cameras": []}
        if poses_path.is_file():
            try:
                cameras_data = json.loads(poses_path.read_text(encoding="utf-8"))
            except Exception:
                cameras_data = {"cameras": []}
        for cam in cameras_data.get("cameras", []):
            if isinstance(cam, dict) and "c2w_opencv" in cam and "matrix_blender" not in cam:
                cam["matrix_blender"] = opencv_c2w_to_blender_matrix(cam["c2w_opencv"])
        poses_path.write_text(json.dumps(cameras_data, indent=2), encoding="utf-8")

        done = res.get("done") or {}
        return {
            "ok": True,
            "worker_pid": res["worker_pid"],
            "device": done.get("device") or "auto",
            "checkpoint": safe_ckpt,
            "glb_path": str(glb_path),
            "poses_path": str(poses_path),
            "camera_count": len(cameras_data.get("cameras") or []),
            "triangles": int(done.get("triangles") or 0),
            "bounds_m": done.get("bounds_m") or [0.0, 0.0, 0.0],
            "duration_ms": res["duration_ms"],
        }


def build_mapanything_blender_handoff_steps(
    *,
    recon_glb_rel_path: str,
    poses_rel_path: str,
    style: str = "cycles",
) -> list[dict[str, Any]]:
    """Build Blender 5.3 Look-Dev handoff steps that import MapAnything's metric GLB + exact converted camera pose."""
    step2_code = f"""
# Import MapAnything metric Y-up GLB into Blender 5.3 (glTF handles Y-up -> Z-up natively!)
studio_clear_scene()
bpy.ops.import_scene.gltf(filepath=__studio_cad_glb_path)

imported = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
for obj in imported:
    studio_link(obj)
    studio_smooth(obj, {str(style != "low-poly")})

# Apply metric camera pose converted from OpenCV -> Blender Z-up (`cameras/poses.json`)
__poses_path = os.path.join(os.path.dirname(os.path.dirname(__studio_cad_glb_path)), {json.dumps(poses_rel_path)})
if os.path.isfile(__poses_path):
    from mathutils import Matrix
    with open(__poses_path, "r", encoding="utf-8") as _fh:
        _pdata = json.load(_fh)
    _cams = _pdata.get("cameras") or []
    if _cams and isinstance(_cams[0], dict) and _cams[0].get("matrix_blender"):
        _c0 = _cams[0]
        _cdata = bpy.data.cameras.new("MapAnything_MetricCam")
        if _c0.get("fov_deg"):
            _cdata.lens_unit = "FOV"
            _cdata.angle = math.radians(max(18.0, min(110.0, float(_c0["fov_deg"]))))
        _cobj = bpy.data.objects.new("MapAnything_MetricCam", _cdata)
        studio_link(_cobj)
        _cobj.matrix_world = Matrix(_c0["matrix_blender"])
        bpy.context.scene.camera = _cobj
"""

    step3_code = """
# Studio lighting & AgX world matched to reconstructed metric scene scale
stats = studio_scene_stats()
cx, cy, cz = stats["center_m"]
bx, by, bz = stats["bounds_m"]
span = max(0.5, math.sqrt(bx * bx + by * by + bz * bz))

scene = bpy.context.scene
scene.world = bpy.data.worlds.get("Studio3D_World") or bpy.data.worlds.new("Studio3D_World")
scene.world.use_nodes = True
bg = scene.world.node_tree.nodes.get("Background")
if bg is not None:
    bg.inputs["Color"].default_value = (0.12, 0.14, 0.17, 1.0)
    bg.inputs["Strength"].default_value = 0.85

def _env_light(name, offset, power_scale, color):
    ldata = bpy.data.lights.new(name=name, type="AREA")
    ldata.energy = power_scale * max(0.4, span * span)
    ldata.size = max(0.6, span * 0.9)
    ldata.color = color
    lobj = bpy.data.objects.new(name=name, object_data=ldata)
    studio_link(lobj)
    target = Vector((cx, cy, cz))
    lobj.location = target + Vector((offset[0] * span, offset[1] * span, offset[2] * span))
    lobj.rotation_euler = (target - lobj.location).to_track_quat("-Z", "Y").to_euler()

_env_light("Metric_Key", (1.4, -1.6, 1.8), 220.0, (1.0, 0.96, 0.91))
_env_light("Metric_Fill", (-1.6, -1.1, 1.2), 120.0, (0.78, 0.88, 1.0))

if bpy.context.scene.camera is None:
    studio_ensure_camera()
"""
    return [
        {
            "id": "camera_match",
            "kind": "blender",
            "title": "Allineamento Camera Metrica & Materiali",
            "description": f"Import mesh metrica ({recon_glb_rel_path}) + matrice camera OpenCV→Blender.",
            "cad_glb_rel_path": recon_glb_rel_path,
            "code": step2_code.strip(),
        },
        {
            "id": "lighting",
            "kind": "blender",
            "title": "Illuminazione & Render Cycles",
            "description": "Luci bilanciate sulla scala metrica reale + render Cycles AgX.",
            "code": step3_code.strip(),
        },
    ]


# ---------------------------------------------------------------------------
# 3B. Swappable `MeshGenAdapter` Interface & `Hunyuan3DAdapter` (2-Stage Safe!)
# ---------------------------------------------------------------------------

class MeshGenAdapter(ABC):
    """Abstract swappable interface for neural 3D generators (Hunyuan3D-2.1 or Apache-2.0/MIT drop-ins)."""

    provider_id: str = "generic"

    @abstractmethod
    def run_shape_stage(
        self,
        *,
        prompt: str,
        image_path: Path | None,
        output_glb: Path,
        low_vram: bool,
        cancel_event: threading.Event | None = None,
        register_proc: Any = None,
        on_event: Any = None,
    ) -> dict[str, Any]:
        """Stage 1: Generate untextured shape mesh in an isolated process that exits upon completion."""

    @abstractmethod
    def run_paint_stage(
        self,
        *,
        input_mesh_glb: Path,
        image_path: Path | None,
        prompt: str,
        output_glb: Path,
        low_vram: bool,
        cancel_event: threading.Event | None = None,
        register_proc: Any = None,
        on_event: Any = None,
    ) -> dict[str, Any]:
        """Stage 2: Synthesize PBR textures in a fresh isolated process (after Stage 1 VRAM is 100% freed)."""


class Hunyuan3DAdapter(MeshGenAdapter):
    """Optional CUDA-only Hunyuan3D-2.1 adapter enforcing strict 2-Stage sequential execution for 16 GiB GPUs."""

    provider_id = "hunyuan3d"

    def __init__(self, *, worker_script: Path | None = None) -> None:
        self.worker_script = worker_script or (WORKERS_DIR / "hunyuan3d_runner.py")

    def _require_python(self, *, cuda_available: bool) -> Path:
        if not cuda_available and not os.environ.get("PRISM_STUDIO3D_HUNYUAN3D_ALLOW_NON_CUDA"):
            raise RuntimeError(
                "Hunyuan3D-2.1 Paint richiede NVIDIA CUDA (`custom_rasterizer` / `nvcc`) e non è supportato su macOS MPS o CPU. "
                "Usa la modalità Sculpting Organico di Blender oppure un generatore compatibile."
            )
        py_bin = resolve_pack_python("hunyuan3d")
        if py_bin is None:
            raise RuntimeError(
                "Pack opzionale `Hunyuan3D-2.1` (Python 3.10 · CUDA) non installato. "
                "Apri 'Runtime AI Isolati' in Studio 3D (richiede consenso licenza e 15 GiB riserva disco)."
            )
        return py_bin

    def run_shape_stage(
        self,
        *,
        prompt: str,
        image_path: Path | None,
        output_glb: Path,
        low_vram: bool = True,
        cuda_available: bool = True,
        cancel_event: threading.Event | None = None,
        register_proc: Any = None,
        on_event: Any = None,
    ) -> dict[str, Any]:
        py_bin = self._require_python(cuda_available=cuda_available)
        output_glb.parent.mkdir(parents=True, exist_ok=True)
        args = [
            "--stage", "shape",
            "--prompt", prompt,
            "--output-glb", str(output_glb.resolve()),
        ]
        if image_path and image_path.is_file():
            args.extend(["--image", str(image_path.resolve())])
        if low_vram:
            args.append("--low-vram")

        res = run_isolated_ndjson_worker(
            py_bin,
            self.worker_script,
            args,
            extra_env={"PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True"},
            timeout_s=480.0,
            cancel_event=cancel_event,
            register_proc=register_proc,
            on_event=on_event,
        )
        if not output_glb.is_file():
            raise RuntimeError("Hunyuan3D Stage 1 (Shape) non ha prodotto la mesh .glb.")
        done = res.get("done") or {}
        return {
            "ok": True,
            "stage": "shape",
            "worker_pid": res["worker_pid"],
            "low_vram": low_vram,
            "glb_path": str(output_glb),
            "triangles": int(done.get("triangles") or 0),
            "bounds_m": done.get("bounds_m") or [0.0, 0.0, 0.0],
            "duration_ms": res["duration_ms"],
        }

    def run_paint_stage(
        self,
        *,
        input_mesh_glb: Path,
        image_path: Path | None,
        prompt: str,
        output_glb: Path,
        low_vram: bool = True,
        cuda_available: bool = True,
        cancel_event: threading.Event | None = None,
        register_proc: Any = None,
        on_event: Any = None,
    ) -> dict[str, Any]:
        py_bin = self._require_python(cuda_available=cuda_available)
        if not input_mesh_glb.is_file():
            raise FileNotFoundError(f"Mesh intermedia Stage 1 non trovata: {input_mesh_glb}")
        output_glb.parent.mkdir(parents=True, exist_ok=True)
        args = [
            "--stage", "paint",
            "--input-mesh", str(input_mesh_glb.resolve()),
            "--prompt", prompt,
            "--output-glb", str(output_glb.resolve()),
        ]
        if image_path and image_path.is_file():
            args.extend(["--image", str(image_path.resolve())])
        if low_vram:
            args.append("--low-vram")

        res = run_isolated_ndjson_worker(
            py_bin,
            self.worker_script,
            args,
            extra_env={"PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True"},
            timeout_s=600.0,
            cancel_event=cancel_event,
            register_proc=register_proc,
            on_event=on_event,
        )
        if not output_glb.is_file():
            raise RuntimeError("Hunyuan3D Stage 2 (Paint PBR) non ha prodotto il file .glb texturizzato.")
        done = res.get("done") or {}
        return {
            "ok": True,
            "stage": "paint",
            "worker_pid": res["worker_pid"],
            "low_vram": low_vram,
            "glb_path": str(output_glb),
            "triangles": int(done.get("triangles") or 0),
            "bounds_m": done.get("bounds_m") or [0.0, 0.0, 0.0],
            "duration_ms": res["duration_ms"],
        }


def build_hunyuan_blender_handoff_steps(
    *,
    textured_glb_rel_path: str,
    style: str = "cycles",
) -> list[dict[str, Any]]:
    """Import Hunyuan3D textured GLB into Blender 5.3, ground to Z=0, preserve PBR maps, and render Cycles AgX."""
    step3_code = f"""
# Import Hunyuan3D 2-Stage PBR GLB into Blender 5.3 (preserves baked PBR textures!)
studio_clear_scene()
bpy.ops.import_scene.gltf(filepath=__studio_cad_glb_path)

imported = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
for obj in imported:
    studio_link(obj)
    studio_smooth(obj, {str(style != "low-poly")})

# Ground asset cleanly on Z=0 centered around X=0, Y=0
if imported:
    min_x = min_y = min_z = 1e9
    max_x = max_y = max_z = -1e9
    for obj in imported:
        for corner in obj.bound_box:
            wc = obj.matrix_world @ Vector(corner)
            min_x, max_x = min(min_x, wc.x), max(max_x, wc.x)
            min_y, max_y = min(min_y, wc.y), max(max_y, wc.y)
            min_z, max_z = min(min_z, wc.z), max(max_z, wc.z)
    cx = (min_x + max_x) * 0.5
    cy = (min_y + max_y) * 0.5
    for root in [o for o in bpy.context.scene.objects if o.parent is None]:
        root.location.x -= cx
        root.location.y -= cy
        root.location.z -= min_z
"""

    step4_code = """
# Studio 3-point lighting, subtle pedestal floor & AgX framing for neural PBR asset
stats = studio_scene_stats()
bx, by, bz = stats["bounds_m"]
span = max(0.5, math.sqrt(bx * bx + by * by + bz * bz))

bpy.ops.mesh.primitive_cylinder_add(vertices=64, radius=max(2.5, span * 4.0), depth=0.02, location=(0.0, 0.0, -0.01))
floor = studio_link(bpy.context.active_object)
floor.name = "Neural_Studio_Floor"
studio_assign_material(floor, studio_material("Neural_Floor_Mat", (0.11, 0.12, 0.13), roughness=0.72, metallic=0.05))

scene = bpy.context.scene
scene.world = bpy.data.worlds.get("Studio3D_World") or bpy.data.worlds.new("Studio3D_World")
scene.world.use_nodes = True
bg = scene.world.node_tree.nodes.get("Background")
if bg is not None:
    bg.inputs["Color"].default_value = (0.05, 0.055, 0.065, 1.0)
    bg.inputs["Strength"].default_value = 0.65

def _n_light(name, offset, power_scale, color):
    ldata = bpy.data.lights.new(name=name, type="AREA")
    ldata.energy = power_scale * max(0.4, span * span)
    ldata.size = max(0.5, span * 1.1)
    ldata.color = color
    lobj = bpy.data.objects.new(name=name, object_data=ldata)
    studio_link(lobj)
    target = Vector((0.0, 0.0, max(0.1, bz * 0.45)))
    lobj.location = target + Vector((offset[0] * span, offset[1] * span, offset[2] * span))
    lobj.rotation_euler = (target - lobj.location).to_track_quat("-Z", "Y").to_euler()

_n_light("Neural_Key", (1.6, -1.9, 1.8), 260.0, (1.0, 0.95, 0.88))
_n_light("Neural_Fill", (-1.8, -1.2, 1.3), 135.0, (0.76, 0.86, 1.0))
_n_light("Neural_Rim", (-0.9, 2.0, 1.6), 210.0, (0.95, 0.90, 1.0))

studio_ensure_camera()
"""
    return [
        {
            "id": "materials",
            "kind": "blender",
            "title": "Handoff Blender & Rifinitura PBR",
            "description": f"Import mesh PBR Hunyuan3D ({textured_glb_rel_path}) e grounding metrico Z=0.",
            "cad_glb_rel_path": textured_glb_rel_path,
            "code": step3_code.strip(),
        },
        {
            "id": "lighting",
            "kind": "blender",
            "title": "Illuminazione Studio & Render Cycles",
            "description": "Luci 3-point da studio + Cycles AgX.",
            "code": step4_code.strip(),
        },
    ]
