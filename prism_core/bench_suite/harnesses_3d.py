"""Specialized 3D & Visual Benchmark Harnesses (Blender 5.x/4.x, Three.js Node Sandbox, Procedural UI PNG).

1. `run_blender_benchmark`: runs model `bpy` scripts inside headless Blender with a Python
   audit hook blocking subprocess/socket/external writes, saves `Scene.blend`, renders
   3 fast crisp angles (`hero.png`, `top.png`, `wireframe.png`), verifies pixel luminance
   contrast (rejects blank renders), and evaluates geometric/material/lighting checks.
2. `run_threejs_benchmark`: runs model `buildScene(THREE, scene, camera)` inside a real
   Node.js `vm` sandbox backed by the workspace's bundled `three`, tests `animate(t)` over
   4 timestamps for real motion & zero NaNs, measures meshes/triangles/lights/materials/bounds,
   and serializes `scene.toJSON()` + keyframe tracks for 100% CSP-safe live WebGL rendering
   in the Benchmark Gallery!
3. `generate_ui_grounding_fixture`: pure-Python PNG encoder (zero Pillow dependency) drawing
   a crisp 800x500 desktop window with exact seeded bounding boxes for Computer-Use UI Grounding.
"""

from __future__ import annotations

import base64
import json
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import time
import zlib
from pathlib import Path
from typing import Any

from .. import blender_headless
from .models import CheckDetail

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_JSON_MARKER = "__PRISM_BENCH_3D_JSON__:"

_CODE_FENCE_RE = re.compile(
    r"```(?:python|py|javascript|js|typescript|ts|html)?\s*\r?\n(.*?)\r?\n```",
    re.DOTALL | re.IGNORECASE,
)


def extract_code_block(text: str, *, prefer_langs: tuple[str, ...] = ()) -> str:
    """Extract the longest matching fenced code block, or return cleaned text."""
    if not text:
        return ""
    blocks = list(re.finditer(r"```([a-zA-Z0-9_-]*)[ \t]*\r?\n(.*?)[ \t]*\r?\n?[ \t]*```", text, re.DOTALL))
    if blocks:
        if prefer_langs:
            preferred = [m.group(2).strip() for m in blocks if m.group(1).strip().lower() in prefer_langs]
            if preferred:
                return max(preferred, key=len)
        return max((m.group(2).strip() for m in blocks), key=len)
    # Fallback: unclosed opening fence (even if preceded by brief prose)
    unclosed = list(re.finditer(r"```([a-zA-Z0-9_-]*)[ \t]*\r?\n", text))
    if unclosed:
        pick = None
        if prefer_langs:
            for m in reversed(unclosed):
                if m.group(1).strip().lower() in prefer_langs:
                    pick = m
                    break
        pick = pick or unclosed[-1]
        tail = text[pick.end() :]
        tail = re.sub(r"\r?\n?[ \t]*```\s*$", "", tail)
        return tail.strip()
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\s*\r?\n?", "", cleaned)
        cleaned = re.sub(r"\r?\n?```\s*$", "", cleaned)
    return cleaned.strip()


# ---------------------------------------------------------------------------
# 1. HEADLESS BLENDER 3-ANGLE BENCHMARK HARNESS
# ---------------------------------------------------------------------------
_BLENDER_BENCH_WRAPPER = r'''
import json
import math
import os
import sys
from pathlib import Path

_ALLOWED_ROOT = Path(__ALLOWED_DIR__).resolve()

def _prism_audit_hook(event, args):
    if event in ("subprocess.Popen", "os.system", "os.posix_spawn", "os.spawn", "winreg.SetValue"):
        raise PermissionError(f"Blocked by Prism Benchmark sandbox: {event}")
    if event in ("socket.connect", "socket.bind"):
        raise PermissionError(f"Network blocked by Prism Benchmark sandbox: {event}")
    if event == "open" and len(args) >= 2:
        path_arg, mode = args[0], str(args[1] or "r")
        if any(ch in mode for ch in ("w", "a", "x", "+")) and isinstance(path_arg, (str, bytes, os.PathLike)):
            try:
                p = Path(os.fsdecode(path_arg)).resolve()
                if not str(p).lower().startswith(str(_ALLOWED_ROOT).lower()):
                    # Allow Blender's own temp files inside temp dir
                    tmp = Path(os.environ.get("TEMP", "/tmp")).resolve()
                    if not str(p).lower().startswith(str(tmp).lower()):
                        raise PermissionError(f"Write outside benchmark folder blocked: {p}")
            except PermissionError:
                raise
            except Exception:
                pass

import bpy
import bmesh
from mathutils import Vector

# Clean factory scene before user code runs
for _o in list(bpy.data.objects):
    bpy.data.objects.remove(_o, do_unlink=True)
for _m in list(bpy.data.meshes):
    bpy.data.meshes.remove(_m, do_unlink=True)
for _mat in list(bpy.data.materials):
    bpy.data.materials.remove(_mat, do_unlink=True)

__WIR_HELPERS__

sys.addaudithook(_prism_audit_hook)

# --- MODEL SCRIPT ---
__MODEL_CODE__
# --- END MODEL SCRIPT ---

def _prism_scene_bounds():
    all_pts = []
    hero_pts = []
    mesh_centers = []
    depsgraph = bpy.context.evaluated_depsgraph_get()
    total_verts = 0
    total_faces = 0
    mesh_count = 0
    curve_count = 0
    modifier_count = 0
    used_materials = set()
    pbr_materials = 0

    def _is_studio_backdrop(obj, corners):
        if not corners:
            return False
        nm = (obj.name or "").lower()
        xs = [p.x for p in corners]
        ys = [p.y for p in corners]
        zs = [p.z for p in corners]
        dx, dy, dz = max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)
        xy = max(dx, dy)
        is_flat_huge = xy >= 6.0 and dz <= 0.25 and (xy / max(0.01, dz)) >= 25.0
        is_named_bg = any(k in nm for k in ("floor", "ground", "backdrop", "cyclorama", "studio_bg", "stage_floor", "plinth_floor")) and xy >= 5.0
        return is_flat_huge or is_named_bg

    for obj in bpy.data.objects:
        if obj.type == "MESH":
            mesh_count += 1
            modifier_count += len(obj.modifiers)
            eval_obj = obj.evaluated_get(depsgraph)
            me = None
            try:
                me = eval_obj.to_mesh()
                if me is not None:
                    total_verts += len(me.vertices)
                    total_faces += len(me.polygons)
            except Exception:
                total_verts += len(obj.data.vertices)
                total_faces += len(obj.data.polygons)
            finally:
                if me is not None:
                    try:
                        eval_obj.to_mesh_clear()
                    except Exception:
                        pass
            corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
            all_pts.extend(corners)
            if not _is_studio_backdrop(obj, corners):
                hero_pts.extend(corners)
            if corners:
                c_avg = sum(corners, Vector((0, 0, 0))) / len(corners)
                mesh_centers.append((float(c_avg.x), float(c_avg.y), float(c_avg.z)))
            for mat in obj.data.materials:
                if mat is not None:
                    used_materials.add(mat.name)
        elif obj.type in ("CURVE", "SURFACE"):
            curve_count += 1
            modifier_count += len(obj.modifiers)
            corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
            all_pts.extend(corners)
            hero_pts.extend(corners)
            for mat in getattr(obj.data, "materials", []):
                if mat is not None:
                    used_materials.add(mat.name)

    pts = hero_pts if hero_pts else all_pts

    for mat in bpy.data.materials:
        if mat.use_nodes and mat.node_tree:
            for node in mat.node_tree.nodes:
                if node.type == "BSDF_PRINCIPLED":
                    pbr_materials += 1
                    break

    bbox = None
    radial_quadrants = 0
    if pts:
        mn = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
        mx = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
        size = mx - mn
        center = (mn + mx) * 0.5
        dims = sorted([max(1e-4, float(size.x)), max(1e-4, float(size.y)), max(1e-4, float(size.z))])
        aspect = round(dims[2] / max(0.05, dims[0]), 2)
        quads = set()
        for p in pts:
            dx = p.x - center.x
            dy = p.y - center.y
            if abs(dx) > 0.05 or abs(dy) > 0.05:
                quads.add((dx >= 0, dy >= 0))
        radial_quadrants = len(quads)
        bbox = {
            "min": [round(float(mn.x), 3), round(float(mn.y), 3), round(float(mn.z), 3)],
            "max": [round(float(mx.x), 3), round(float(mx.y), 3), round(float(mx.z), 3)],
            "size": [round(float(size.x), 3), round(float(size.y), 3), round(float(size.z), 3)],
            "center": [round(float(center.x), 3), round(float(center.y), 3), round(float(center.z), 3)],
            "diag": round(float(size.length), 3),
            "aspect_ratio": aspect,
        }

    cameras = [o.name for o in bpy.data.objects if o.type == "CAMERA"]
    lights = [o.name for o in bpy.data.objects if o.type == "LIGHT"]
    return {
        "blender_version": bpy.app.version_string,
        "mesh_count": mesh_count,
        "curve_count": curve_count,
        "object_count": len(bpy.data.objects),
        "total_verts": total_verts,
        "total_faces": total_faces,
        "material_count": len(used_materials) or len(bpy.data.materials),
        "pbr_materials": pbr_materials,
        "modifier_count": modifier_count,
        "camera_count": len(cameras),
        "light_count": len(lights),
        "radial_quadrants": radial_quadrants,
        "bbox": bbox,
    }

_stats = _prism_scene_bounds()

# Save original model scene BEFORE adding helper inspection cameras
bpy.ops.wm.save_as_mainfile(filepath=__BLEND_PATH__)

# Ensure clean world & fallback light for studio inspection
_sc = bpy.context.scene
_sc.render.image_settings.file_format = "PNG"
_sc.render.resolution_x = 640
_sc.render.resolution_y = 420
_sc.render.resolution_percentage = 100

if _sc.world is None:
    _sc.world = bpy.data.worlds.new("BenchWorld")
_sc.world.use_nodes = True
_bg = _sc.world.node_tree.nodes.get("Background")
if _bg is not None and _bg.inputs["Strength"].default_value < 0.05:
    _bg.inputs["Color"].default_value = (0.045, 0.05, 0.055, 1.0)
    _bg.inputs["Strength"].default_value = 0.45

_bbox = _stats.get("bbox")
if _bbox:
    _center = Vector(_bbox["center"])
    _diag = max(1.8, float(_bbox["diag"]))
    _mx_z = float(_bbox["max"][2])
else:
    _center = Vector((0.0, 0.0, 0.5))
    _diag = 4.0
    _mx_z = 1.5

def _make_cam(name, pos, target, ortho=False, ortho_scale=6.0, lens=42.0):
    cd = bpy.data.cameras.new(name)
    if ortho:
        cd.type = "ORTHO"
        cd.ortho_scale = ortho_scale
    else:
        cd.lens = lens
    co = bpy.data.objects.new(name, cd)
    bpy.context.collection.objects.link(co)
    co.location = pos
    co.rotation_euler = (target - pos).to_track_quat("-Z", "Y").to_euler()
    return co

# Fallback light if model forgot lights (already recorded as light_count=0 in _stats!)
if _stats["light_count"] == 0:
    _ld = bpy.data.lights.new("_BenchFallbackKey", "AREA")
    _ld.energy = 280.0
    _ld.size = max(2.0, _diag * 0.6)
    _lo = bpy.data.objects.new("_BenchFallbackKey", _ld)
    bpy.context.collection.objects.link(_lo)
    _lo.location = _center + Vector((_diag * 0.9, -_diag * 1.1, _diag * 1.2))
    _lo.rotation_euler = (_center - _lo.location).to_track_quat("-Z", "Y").to_euler()

# Pick Hero camera: use model camera if present, else auto 3/4 hero camera
_hero_cam = _sc.camera
if _hero_cam is None:
    _cams = [o for o in bpy.data.objects if o.type == "CAMERA"]
    if _cams:
        _hero_cam = _cams[0]
if _hero_cam is None:
    _hero_cam = _make_cam(
        "_BenchHeroCam",
        _center + Vector((_diag * 0.95, -_diag * 1.15, _diag * 0.72)),
        _center,
        lens=42.0,
    )

# 1. Hero studio render (fast Cycles CPU 12 samples -> crisp PBR + shadows in ~4-10s)
_sc.camera = _hero_cam
try:
    _sc.render.engine = "CYCLES"
    _sc.cycles.device = "CPU"
    _sc.cycles.samples = 12
    _sc.cycles.use_adaptive_sampling = True
    _sc.cycles.use_denoising = False
    _sc.cycles.max_bounces = 4
    _sc.cycles.diffuse_bounces = 2
    _sc.cycles.glossy_bounces = 2
except Exception:
    _sc.render.engine = "BLENDER_WORKBENCH"
_sc.render.filepath = __HERO_PATH__
bpy.ops.render.render(write_still=True)

# 2. Top-down orthographic CAD render (fast Workbench Studio + Cavity)
_top_cam = _make_cam(
    "_BenchTopCam",
    Vector((_center.x, _center.y, _mx_z + _diag * 1.5)),
    _center,
    ortho=True,
    ortho_scale=max(2.2, _diag * 1.15),
)
_sc.camera = _top_cam
_sc.render.engine = "BLENDER_WORKBENCH"
try:
    _sc.display.shading.light = "STUDIO"
    _sc.display.shading.color_type = "MATERIAL"
    _sc.display.shading.show_cavity = True
    _sc.display.shading.show_object_outline = True
except Exception:
    pass
_sc.render.filepath = __TOP_PATH__
bpy.ops.render.render(write_still=True)

# 3. Technical 3/4 Wireframe / Clay Blueprint render (< 1s)
_wire_cam = _make_cam(
    "_BenchWireCam",
    _center + Vector((-_diag * 0.95, -_diag * 1.05, _diag * 0.65)),
    _center,
    lens=45.0,
)
_sc.camera = _wire_cam
try:
    _sc.display.shading.light = "MATCAP"
    _sc.display.shading.color_type = "SINGLE"
    _sc.display.shading.single_color = (0.76, 0.84, 0.72)
    _sc.display.shading.show_cavity = True
    _sc.display.shading.show_xray = True
    _sc.display.shading.xray_alpha = 0.68
except Exception:
    pass
_sc.render.filepath = __WIRE_PATH__
bpy.ops.render.render(write_still=True)

print("__JSON_MARKER__" + json.dumps(_stats))
'''


def _png_luminance_stddev(png_path: Path) -> float:
    """Pure-Python PNG contrast probe (checks image is not blank/solid black)."""
    try:
        raw = png_path.read_bytes()
        if len(raw) < 33 or raw[:8] != b"\x89PNG\r\n\x1a\n":
            return 0.0
        pos = 8
        width = height = 0
        bit_depth = color_type = 0
        idat = bytearray()
        while pos + 8 <= len(raw):
            length = struct.unpack(">I", raw[pos : pos + 4])[0]
            ctype = raw[pos + 4 : pos + 8]
            cdata = raw[pos + 8 : pos + 8 + length]
            pos += 12 + length
            if ctype == b"IHDR" and len(cdata) >= 13:
                width, height, bit_depth, color_type = struct.unpack(">IIBB", cdata[:10])
            elif ctype == b"IDAT":
                idat.extend(cdata)
            elif ctype == b"IEND":
                break
        if width <= 0 or height <= 0 or bit_depth != 8:
            return 0.0
        channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(color_type, 0)
        if channels == 0:
            return 0.0
        decompressed = zlib.decompress(bytes(idat))
        stride = width * channels
        samples: list[float] = []
        # Sub-sample every 8th row/col for speed
        prev_row = bytearray(stride)
        for y in range(height):
            offset = y * (stride + 1)
            if offset + 1 + stride > len(decompressed):
                break
            ftype = decompressed[offset]
            row = bytearray(decompressed[offset + 1 : offset + 1 + stride])
            if ftype == 1:  # Sub
                for i in range(channels, stride):
                    row[i] = (row[i] + row[i - channels]) & 0xFF
            elif ftype == 2:  # Up
                for i in range(stride):
                    row[i] = (row[i] + prev_row[i]) & 0xFF
            elif ftype == 3:  # Average
                for i in range(stride):
                    left = row[i - channels] if i >= channels else 0
                    row[i] = (row[i] + ((left + prev_row[i]) >> 1)) & 0xFF
            elif ftype == 4:  # Paeth
                for i in range(stride):
                    a = row[i - channels] if i >= channels else 0
                    b = prev_row[i]
                    c = prev_row[i - channels] if i >= channels else 0
                    p = a + b - c
                    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                    pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                    row[i] = (row[i] + pr) & 0xFF
            prev_row = row
            if y % 8 == 0:
                for x in range(0, width, 8):
                    idx = x * channels
                    if channels >= 3:
                        lum = 0.299 * row[idx] + 0.587 * row[idx + 1] + 0.114 * row[idx + 2]
                    else:
                        lum = float(row[idx])
                    samples.append(lum)
        if len(samples) < 10:
            return 0.0
        mean = sum(samples) / len(samples)
        var = sum((s - mean) ** 2 for s in samples) / len(samples)
        return round(math.sqrt(var), 2)
    except Exception:
        return 0.0


def run_blender_benchmark(
    raw_output: str,
    check_spec: dict[str, Any],
    attempt_dir: Path,
    *,
    timeout_s: float = 160.0,
) -> tuple[float, list[CheckDetail], dict[str, Any], str, str | None]:
    """Execute model `bpy` script in headless Blender, render 3 angles, and grade deterministically.

    Returns: `(auto_score, checks, artifacts, extracted_code, failure_kind)`.
    """
    exe = blender_headless.find_blender_executable()
    attempt_dir.mkdir(parents=True, exist_ok=True)
    code = extract_code_block(raw_output, prefer_langs=("python", "py"))

    if exe is None:
        return (
            0.0,
            [CheckDetail(name="blender_available", passed=False, detail="Blender non trovato sul PC")],
            {"skipped_reason": "Blender non installato"},
            code,
            None,
        )
    if not code or ("bpy" not in code and "wir_" not in code):
        return (
            0.0,
            [CheckDetail(name="valid_bpy_script", passed=False, detail="Nessuno script Blender `bpy` trovato nella risposta")],
            {},
            code,
            "format_error",
        )

    blend_path = attempt_dir / "Scene.blend"
    hero_path = attempt_dir / "hero.png"
    top_path = attempt_dir / "top.png"
    wire_path = attempt_dir / "wireframe.png"
    script_path = attempt_dir / "model_script.py"
    script_path.write_text(code, encoding="utf-8")

    # Strip any read_factory_settings calls defensively if a model disobeyed, and
    # normalize Blender 4.x `'BLENDER_EEVEE_NEXT'` -> `'BLENDER_EEVEE'` on Blender 5.x+
    safe_code = re.sub(r"bpy\.ops\.wm\.read_factory_settings\([^)]*\)", "pass  # skipped by harness", code)
    bl_ver = blender_headless.blender_version(exe) or ""
    if bl_ver.startswith("5."):
        safe_code = safe_code.replace("'BLENDER_EEVEE_NEXT'", "'BLENDER_EEVEE'").replace(
            '"BLENDER_EEVEE_NEXT"', '"BLENDER_EEVEE"'
        )

    wrapped = (
        _BLENDER_BENCH_WRAPPER.replace("__ALLOWED_DIR__", repr(str(attempt_dir)))
        .replace("__WIR_HELPERS__", blender_headless.WIR_HELPERS_SOURCE)
        .replace("__MODEL_CODE__", safe_code)
        .replace("__BLEND_PATH__", repr(str(blend_path)))
        .replace("__HERO_PATH__", repr(str(hero_path)))
        .replace("__TOP_PATH__", repr(str(top_path)))
        .replace("__WIRE_PATH__", repr(str(wire_path)))
        .replace("__JSON_MARKER__", _JSON_MARKER)
    )

    runner_py = attempt_dir / "_harness_run.py"
    runner_py.write_text(wrapped, encoding="utf-8")

    t0 = time.perf_counter()
    timed_out = False
    rc = -1
    stdout = ""
    stderr = ""
    stats: dict[str, Any] = {}
    try:
        proc = subprocess.run(
            [str(exe), "--background", "--factory-startup", "--python-exit-code", "1", "--python", str(runner_py)],
            cwd=str(attempt_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            creationflags=NO_WINDOW,
            stdin=subprocess.DEVNULL,
            check=False,
        )
        rc = proc.returncode
        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
        for line in stdout.splitlines():
            if line.startswith(_JSON_MARKER):
                try:
                    stats = json.loads(line[len(_JSON_MARKER) :])
                except Exception:
                    pass
    except subprocess.TimeoutExpired:
        timed_out = True
    finally:
        runner_py.unlink(missing_ok=True)

    render_ms = round((time.perf_counter() - t0) * 1000.0, 1)

    if timed_out:
        return (
            0.0,
            [CheckDetail(name="blender_exec", passed=False, weight=2.0, detail=f"Timeout dopo {timeout_s:.0f}s")],
            {"render_ms": render_ms},
            code,
            "timeout",
        )

    checks: list[CheckDetail] = []
    exec_ok = rc == 0 and bool(stats)
    err_tail = (stderr.strip() or stdout.strip())[-420:] if not exec_ok else "OK"
    checks.append(
        CheckDetail(
            name="blender_exec",
            passed=exec_ok,
            weight=2.0,
            detail=f"Blender {stats.get('blender_version', '?')} · {render_ms / 1000:.1f}s" if exec_ok else f"Exit {rc}: {err_tail}",
        )
    )

    if not exec_ok:
        return (
            0.0,
            checks,
            {"render_ms": render_ms, "stderr": stderr[-1200:], "stdout": stdout[-1200:]},
            code,
            "runtime_error",
        )

    mesh_total = int(stats.get("mesh_count", 0)) + int(stats.get("curve_count", 0))
    verts = int(stats.get("total_verts", 0))
    faces = int(stats.get("total_faces", 0))
    mats = int(stats.get("material_count", 0))
    pbr = int(stats.get("pbr_materials", 0))
    lights = int(stats.get("light_count", 0))
    cams = int(stats.get("camera_count", 0))
    bbox = stats.get("bbox") or {}
    min_z = float((bbox.get("min") or [0, 0, 999])[2]) if bbox else 999.0
    size_z = float((bbox.get("size") or [0, 0, 0])[2]) if bbox else 0.0
    aspect = float(bbox.get("aspect_ratio", 99.0)) if bbox else 99.0
    quads = int(stats.get("radial_quadrants", 0))

    min_objs = int(check_spec.get("min_mesh_objects", 4))
    min_verts = int(check_spec.get("min_vertices", 300))
    min_faces = int(check_spec.get("min_faces", 200))
    min_mats = int(check_spec.get("min_materials", 2))
    min_lights = int(check_spec.get("min_lights", 1))
    max_aspect = float(check_spec.get("max_aspect_ratio", 8.0))

    checks.append(
        CheckDetail(
            name="geometry_objects",
            passed=mesh_total >= min_objs,
            weight=1.5,
            detail=f"{mesh_total} oggetti 3D (min {min_objs})",
        )
    )
    checks.append(
        CheckDetail(
            name="mesh_complexity",
            passed=verts >= min_verts and faces >= min_faces,
            weight=1.5,
            detail=f"{verts:,} vertici · {faces:,} facce (min {min_verts}/{min_faces})",
        )
    )
    checks.append(
        CheckDetail(
            name="pbr_materials",
            passed=mats >= min_mats and pbr >= max(1, min_mats - 1),
            weight=1.2,
            detail=f"{mats} materiali ({pbr} Principled BSDF, min {min_mats})",
        )
    )
    checks.append(
        CheckDetail(
            name="camera_and_lights",
            passed=(cams >= 1) and (lights >= min_lights),
            weight=1.0,
            detail=f"{cams} camere · {lights} luci (min 1 cam / {min_lights} luci)",
        )
    )
    grounded = bool(bbox) and (-0.5 <= min_z <= 0.45) and (aspect <= max_aspect)
    checks.append(
        CheckDetail(
            name="proportions_grounding",
            passed=grounded,
            weight=1.2,
            detail=f"min_z={min_z:.2f}m · aspect={aspect:.1f}x · size={bbox.get('size', [])}",
        )
    )

    if check_spec.get("require_radial_spread"):
        checks.append(
            CheckDetail(
                name="radial_symmetry",
                passed=quads >= 4,
                weight=1.0,
                detail=f"{quads}/4 quadranti XY coperti",
            )
        )
    if check_spec.get("min_height_z"):
        req_h = float(check_spec["min_height_z"])
        checks.append(
            CheckDetail(
                name="vertical_elevation",
                passed=size_z >= req_h,
                weight=1.0,
                detail=f"altezza Z={size_z:.2f}m (min {req_h:.1f}m)",
            )
        )
    if check_spec.get("require_curve_or_high_poly"):
        has_detail = int(stats.get("curve_count", 0)) >= 1 or int(stats.get("modifier_count", 0)) >= 2 or verts >= 1400
        checks.append(
            CheckDetail(
                name="curves_or_detail",
                passed=has_detail,
                weight=1.0,
                detail=f"curve={stats.get('curve_count', 0)} · mod={stats.get('modifier_count', 0)} · verts={verts}",
            )
        )

    hero_std = _png_luminance_stddev(hero_path) if hero_path.is_file() else 0.0
    render_valid = hero_path.is_file() and hero_std >= 4.0
    checks.append(
        CheckDetail(
            name="visual_render_contrast",
            passed=render_valid,
            weight=1.5,
            detail=f"Contrasto hero.png σ={hero_std:.1f}" if hero_path.is_file() else "hero.png mancante",
        )
    )

    total_w = sum(c.weight for c in checks)
    got_w = sum(c.weight for c in checks if c.passed)
    score = round(got_w / total_w, 4) if total_w > 0 else 0.0

    artifacts = {
        "kind": "blender_3d",
        "blend_path": str(blend_path) if blend_path.is_file() else None,
        "hero_png": str(hero_path) if hero_path.is_file() else None,
        "top_png": str(top_path) if top_path.is_file() else None,
        "wire_png": str(wire_path) if wire_path.is_file() else None,
        "hero_contrast": hero_std,
        "stats": stats,
        "render_ms": render_ms,
    }
    fail_kind = None if score >= 0.7 else "wrong_answer"
    return score, checks, artifacts, code, fail_kind


# ---------------------------------------------------------------------------
# 2. REAL NODE.JS THREE.JS SANDBOX HARNESS (+ scene.toJSON() FOR LIVE WEBGL)
# ---------------------------------------------------------------------------
def find_node_executable() -> Path | None:
    w = shutil.which("node")
    return Path(w).resolve() if w else None


def find_three_cjs_path() -> Path | None:
    """Locate bundled `three` inside desktop/node_modules for 100% offline Node execution."""
    here = Path(__file__).resolve()
    candidates = [
        here.parents[2] / "desktop" / "node_modules" / "three" / "build" / "three.cjs",
        Path.cwd() / "desktop" / "node_modules" / "three" / "build" / "three.cjs",
        Path(r"D:\Kikkoderiso-Preview\desktop\node_modules\three\build\three.cjs"),
    ]
    for c in candidates:
        if c.is_file():
            return c.resolve()
    return None


_THREE_NODE_RUNNER = r"""
const fs = require('fs');
const vm = require('vm');
const threePath = process.argv[2];
const userCodePath = process.argv[3];
const outScenePath = process.argv[4];
const outMetaPath = process.argv[5];

const THREE = require(threePath);
const userCode = fs.readFileSync(userCodePath, 'utf8');

const logs = [];
const safeConsole = {
  log: (...a) => logs.push(a.map(String).join(' ').slice(0, 200)),
  warn: (...a) => logs.push('WARN: ' + a.map(String).join(' ').slice(0, 200)),
  error: (...a) => logs.push('ERR: ' + a.map(String).join(' ').slice(0, 200)),
};

const scene = new THREE.Scene();
scene.background = new THREE.Color(0x0b0c0a);
const camera = new THREE.PerspectiveCamera(45, 16 / 10, 0.1, 500);
camera.position.set(8, 6, 10);
camera.lookAt(0, 0, 0);

// Minimal dummy renderer in case model touches renderer.setSize / shadowMap
const dummyRenderer = {
  shadowMap: { enabled: true, type: THREE.PCFSoftShadowMap },
  setSize() {},
  setPixelRatio() {},
  render() {},
  toneMapping: THREE.ACESFilmicToneMapping,
  toneMappingExposure: 1.0,
};

const sandbox = {
  THREE,
  scene,
  camera,
  renderer: dummyRenderer,
  Math,
  Number,
  String,
  Boolean,
  Array,
  Object,
  JSON,
  Map,
  Set,
  Date,
  Float32Array,
  Uint16Array,
  Uint32Array,
  Int32Array,
  Error,
  TypeError,
  RangeError,
  console: safeConsole,
  __result_animate: null,
};
vm.createContext(sandbox);

const wrapped = `
"use strict";
${userCode}
if (typeof buildScene === 'function') {
  __result_animate = buildScene(THREE, scene, camera, renderer);
} else if (typeof animate === 'function') {
  __result_animate = animate;
}
`;

let errorMsg = null;
try {
  vm.runInContext(wrapped, sandbox, { timeout: 6000 });
} catch (err) {
  errorMsg = String(err && err.stack ? err.stack : err);
}

if (errorMsg) {
  fs.writeFileSync(outMetaPath, JSON.stringify({ ok: false, error: errorMsg, logs }));
  process.exit(0);
}

scene.updateMatrixWorld(true);

let meshCount = 0;
let triangles = 0;
let lightCount = 0;
let pointsCount = 0;
let pointsVertices = 0;
let lineCount = 0;
let groupCount = 0;
const materialIds = new Set();
let pbrOrShaderMaterials = 0;
const animTrackObjects = [];

scene.traverse((obj) => {
  if (obj.isMesh) {
    const instCount = obj.isInstancedMesh ? Math.max(1, Number(obj.count || 1)) : 1;
    meshCount += instCount;
    const geom = obj.geometry;
    if (geom) {
      let baseTris = 0;
      if (geom.index) baseTris = Math.floor(geom.index.count / 3);
      else if (geom.attributes && geom.attributes.position) baseTris = Math.floor(geom.attributes.position.count / 3);
      triangles += baseTris * instCount;
    }
    const mats = Array.isArray(obj.material) ? obj.material : (obj.material ? [obj.material] : []);
    for (const m of mats) {
      if (!m) continue;
      if (!materialIds.has(m.uuid)) {
        materialIds.add(m.uuid);
        if (m.isMeshStandardMaterial || m.isMeshPhysicalMaterial || m.isShaderMaterial || m.isMeshPhongMaterial) {
          pbrOrShaderMaterials++;
        }
      }
    }
    animTrackObjects.push(obj);
  } else if (obj.isLight) {
    lightCount++;
  } else if (obj.isPoints) {
    pointsCount++;
    if (obj.geometry && obj.geometry.attributes && obj.geometry.attributes.position) {
      pointsVertices += obj.geometry.attributes.position.count;
    }
    animTrackObjects.push(obj);
  } else if (obj.isLine) {
    lineCount++;
  } else if (obj.isGroup && obj !== scene) {
    groupCount++;
    animTrackObjects.push(obj);
  }
});

// Bounding box check
const box = new THREE.Box3().setFromObject(scene);
const sizeVec = new THREE.Vector3();
const centerVec = new THREE.Vector3();
let bboxOk = false;
let bboxData = null;
if (!box.isEmpty()) {
  box.getSize(sizeVec);
  box.getCenter(centerVec);
  const vals = [sizeVec.x, sizeVec.y, sizeVec.z, centerVec.x, centerVec.y, centerVec.z];
  if (vals.every((v) => Number.isFinite(v)) && sizeVec.length() > 0.05) {
    bboxOk = true;
    bboxData = {
      min: [Number(box.min.x.toFixed(3)), Number(box.min.y.toFixed(3)), Number(box.min.z.toFixed(3))],
      max: [Number(box.max.x.toFixed(3)), Number(box.max.y.toFixed(3)), Number(box.max.z.toFixed(3))],
      size: [Number(sizeVec.x.toFixed(3)), Number(sizeVec.y.toFixed(3)), Number(sizeVec.z.toFixed(3))],
      center: [Number(centerVec.x.toFixed(3)), Number(centerVec.y.toFixed(3)), Number(centerVec.z.toFixed(3))],
      diag: Number(sizeVec.length().toFixed(3)),
    };
  }
}

// Evaluate animation across 16 sample frames (t = 0 .. 4.5s) to verify zero NaNs AND capture smooth playback tracks!
const hasAnimate = typeof sandbox.__result_animate === 'function';
let animateOk = false;
let animateErr = null;
const movedUuids = new Set();
let instancedMovedCount = 0;
const tracks = {};
const sampleTimes = [0.0, 0.3, 0.6, 0.9, 1.2, 1.5, 1.8, 2.1, 2.4, 2.7, 3.0, 3.3, 3.6, 3.9, 4.2, 4.5];
const snap = (o) => [
  Number(o.position.x.toFixed(4)), Number(o.position.y.toFixed(4)), Number(o.position.z.toFixed(4)),
  Number(o.rotation.x.toFixed(4)), Number(o.rotation.y.toFixed(4)), Number(o.rotation.z.toFixed(4)),
  Number(o.scale.x.toFixed(4)), Number(o.scale.y.toFixed(4)), Number(o.scale.z.toFixed(4)),
];
const snapInst = (o) => (o.isInstancedMesh && o.instanceMatrix && o.instanceMatrix.array)
  ? Float32Array.from(o.instanceMatrix.array)
  : null;
const snapPts = (o) => (o.isPoints && o.geometry && o.geometry.attributes && o.geometry.attributes.position && o.geometry.attributes.position.array)
  ? Float32Array.from(o.geometry.attributes.position.array.slice(0, 90))
  : null;

if (hasAnimate) {
  try {
    const initial = new Map();
    const initialInst = new Map();
    const movedInstPerObj = new Map();
    const initialPts = new Map();
    for (const o of animTrackObjects) {
      initial.set(o.uuid, snap(o));
      const im = snapInst(o);
      if (im) { initialInst.set(o.uuid, im); movedInstPerObj.set(o.uuid, new Set()); }
      const pm = snapPts(o);
      if (pm) initialPts.set(o.uuid, pm);
    }
    for (const t of sampleTimes) {
      sandbox.__result_animate(t);
      scene.updateMatrixWorld(true);
      for (const o of animTrackObjects) {
        const cur = snap(o);
        if (!cur.every(Number.isFinite)) {
          throw new Error('NaN/Infinity transform during animate(' + t + ') on ' + (o.name || o.uuid));
        }
        const init = initial.get(o.uuid);
        let diff = 0;
        for (let k = 0; k < 9; k++) diff += Math.abs(cur[k] - init[k]);
        if (diff > 1e-3) movedUuids.add(o.uuid);
        if (!tracks[o.uuid]) tracks[o.uuid] = [];
        tracks[o.uuid].push(cur);

        if (initialInst.has(o.uuid) && o.instanceMatrix && o.instanceMatrix.array) {
          const baseArr = initialInst.get(o.uuid);
          const curArr = o.instanceMatrix.array;
          const cnt = Math.min(Number(o.count || 0), Math.floor(curArr.length / 16));
          const movedSet = movedInstPerObj.get(o.uuid);
          for (let ii = 0; ii < cnt; ii++) {
            const off = ii * 16;
            let idiff = 0;
            for (let j = 0; j < 16; j++) {
              const v = curArr[off + j];
              if (!Number.isFinite(v)) throw new Error('NaN/Infinity instanceMatrix during animate(' + t + ')');
              idiff += Math.abs(v - baseArr[off + j]);
            }
            if (idiff > 1e-3) movedSet.add(ii);
          }
        }
        if (initialPts.has(o.uuid) && o.geometry && o.geometry.attributes && o.geometry.attributes.position) {
          const basePts = initialPts.get(o.uuid);
          const curPts = o.geometry.attributes.position.array;
          let pdiff = 0;
          for (let j = 0; j < Math.min(basePts.length, curPts.length); j++) {
            if (!Number.isFinite(curPts[j])) throw new Error('NaN/Infinity Points position during animate(' + t + ')');
            pdiff += Math.abs(curPts[j] - basePts[j]);
          }
          if (pdiff > 1e-3) movedUuids.add(o.uuid);
        }
      }
    }
    for (const s of movedInstPerObj.values()) instancedMovedCount += s.size;
    // Reset to t=0 before serializing base scene
    sandbox.__result_animate(0.0);
    scene.updateMatrixWorld(true);
    animateOk = true;
  } catch (err) {
    animateErr = String(err && err.message ? err.message : err);
  }
}

// Keep only actually animated tracks (keeps payload super compact!)
const compactTracks = {};
for (const uuid of movedUuids) {
  if (tracks[uuid]) compactTracks[uuid] = tracks[uuid];
}

// Serialize scene.toJSON() for zero-eval CSP-safe WebGL preview inside Prism!
let sceneJsonOk = false;
try {
  const serialized = scene.toJSON();
  const payload = {
    scene: serialized,
    camera: {
      position: [Number(camera.position.x.toFixed(3)), Number(camera.position.y.toFixed(3)), Number(camera.position.z.toFixed(3))],
      fov: camera.fov,
      target: bboxData ? bboxData.center : [0, 0, 0],
    },
    times: sampleTimes,
    tracks: compactTracks,
  };
  const str = JSON.stringify(payload);
  // Protect against pathological multi-megabyte scenes
  if (str.length <= 2_500_000) {
    fs.writeFileSync(outScenePath, str, 'utf8');
    sceneJsonOk = true;
  }
} catch (err) {
  logs.push('SERIALIZE_ERR: ' + String(err));
}

fs.writeFileSync(outMetaPath, JSON.stringify({
  ok: true,
  meshCount,
  triangles,
  lightCount,
  pointsCount,
  pointsVertices,
  lineCount,
  groupCount,
  materialCount: materialIds.size,
  pbrOrShaderMaterials,
  bboxOk,
  bbox: bboxData,
  hasAnimate,
  animateOk,
  animateErr,
  animatedObjectCount: movedUuids.size + instancedMovedCount,
  sceneJsonOk,
  logs: logs.slice(0, 20),
}));
"""


def _build_standalone_three_html(code: str, title: str) -> str:
    safe_title = title.replace("<", "&lt;").replace(">", "&gt;")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>{safe_title} — Kikkoderiso Three.js Benchmark</title>
<style>html,body{{margin:0;height:100%;background:#0a0b09;overflow:hidden;font-family:monospace;color:#eae6df}}#hud{{position:fixed;left:12px;top:12px;background:#0a0b09cc;border:1px solid #333;padding:6px 10px;font-size:12px}}</style>
</head>
<body>
<div id="hud">{safe_title} · Drag to orbit · Scroll to zoom</div>
<script type="module">
import * as THREE from 'https://unpkg.com/three@0.187.0/build/three.module.js';
import {{ OrbitControls }} from 'https://unpkg.com/three@0.187.0/examples/jsm/controls/OrbitControls.js';
const renderer = new THREE.WebGLRenderer({{ antialias: true }});
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.setSize(window.innerWidth, window.innerHeight);
document.body.appendChild(renderer.domElement);
const scene = new THREE.Scene();
scene.background = new THREE.Color(0x0b0c0a);
const camera = new THREE.PerspectiveCamera(45, window.innerWidth / window.innerHeight, 0.1, 500);
camera.position.set(8, 6, 10);
const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
{code}
const anim = typeof buildScene === 'function' ? buildScene(THREE, scene, camera, renderer) : (typeof animate === 'function' ? animate : null);
const clock = new THREE.Clock();
window.addEventListener('resize', () => {{
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight);
}});
function loop() {{
  requestAnimationFrame(loop);
  if (typeof anim === 'function') anim(clock.getElapsedTime());
  controls.update();
  renderer.render(scene, camera);
}}
loop();
</script>
</body>
</html>
"""


def run_threejs_benchmark(
    raw_output: str,
    check_spec: dict[str, Any],
    attempt_dir: Path,
    *,
    title: str = "Three.js Scene",
    timeout_s: float = 25.0,
) -> tuple[float, list[CheckDetail], dict[str, Any], str, str | None]:
    """Execute model's Three.js code in real Node.js + bundled `three`, grade & serialize for live WebGL preview."""
    node = find_node_executable()
    three_cjs = find_three_cjs_path()
    attempt_dir.mkdir(parents=True, exist_ok=True)
    code = extract_code_block(raw_output, prefer_langs=("javascript", "js", "typescript", "ts"))

    if node is None or three_cjs is None:
        missing = "Node.js" if node is None else "three.cjs"
        return (
            0.0,
            [CheckDetail(name="three_runtime", passed=False, detail=f"{missing} non disponibile")],
            {"skipped_reason": f"{missing} non trovato"},
            code,
            None,
        )

    if not code or ("THREE" not in code and "buildScene" not in code):
        return (
            0.0,
            [CheckDetail(name="valid_three_code", passed=False, detail="Nessun codice Three.js (`buildScene` / `THREE`) trovato")],
            {},
            code,
            "format_error",
        )

    code_path = attempt_dir / "scene_code.js"
    runner_path = attempt_dir / "_three_runner.cjs"
    scene_json_path = attempt_dir / "scene.json"
    meta_path = attempt_dir / "meta.json"
    html_path = attempt_dir / "preview.html"

    code_path.write_text(code, encoding="utf-8")
    html_path.write_text(_build_standalone_three_html(code, title), encoding="utf-8")
    runner_path.write_text(_THREE_NODE_RUNNER, encoding="utf-8")

    try:
        proc = subprocess.run(
            [str(node), "--max-old-space-size=512", str(runner_path), str(three_cjs), str(code_path), str(scene_json_path), str(meta_path)],
            cwd=str(attempt_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            creationflags=NO_WINDOW,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return (
            0.0,
            [CheckDetail(name="three_exec", passed=False, weight=2.0, detail=f"Timeout esecuzione Node.js ({timeout_s}s)")],
            {},
            code,
            "timeout",
        )
    finally:
        runner_path.unlink(missing_ok=True)

    if not meta_path.is_file():
        err = (proc.stderr or proc.stdout or f"exit {proc.returncode}")[-450:]
        return (
            0.0,
            [CheckDetail(name="three_exec", passed=False, weight=2.0, detail=f"Node crash: {err}")],
            {"stderr": err},
            code,
            "runtime_error",
        )

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if not meta.get("ok"):
        return (
            0.0,
            [CheckDetail(name="three_exec", passed=False, weight=2.0, detail=str(meta.get("error", "Errore JS"))[:420])],
            {"error": str(meta.get("error", ""))[:1000]},
            code,
            "runtime_error",
        )

    checks: list[CheckDetail] = [
        CheckDetail(name="three_exec", passed=True, weight=1.5, detail="Eseguito in sandbox Node.js + Three.js r187"),
    ]
    min_meshes = int(check_spec.get("min_meshes", 6))
    min_tris = int(check_spec.get("min_triangles", 600))
    min_lights = int(check_spec.get("min_lights", 2))
    min_mats = int(check_spec.get("min_materials", 3))
    min_anim = int(check_spec.get("min_animated_objects", 2))

    meshes = int(meta.get("meshCount", 0))
    tris = int(meta.get("triangles", 0))
    lights = int(meta.get("lightCount", 0))
    mats = int(meta.get("materialCount", 0))
    pbr = int(meta.get("pbrOrShaderMaterials", 0))
    pts_v = int(meta.get("pointsVertices", 0))
    anim_n = int(meta.get("animatedObjectCount", 0))

    checks.append(CheckDetail(name="mesh_count", passed=meshes >= min_meshes, weight=1.5, detail=f"{meshes} mesh (min {min_meshes})"))
    checks.append(CheckDetail(name="triangle_budget", passed=tris >= min_tris, weight=1.2, detail=f"{tris:,} triangoli (min {min_tris:,})"))
    checks.append(CheckDetail(name="pbr_materials", passed=mats >= min_mats and pbr >= 1, weight=1.2, detail=f"{mats} materiali ({pbr} PBR/Shader, min {min_mats})"))
    checks.append(CheckDetail(name="scene_lights", passed=lights >= min_lights, weight=1.0, detail=f"{lights} luci (min {min_lights})"))
    checks.append(CheckDetail(name="bounding_box", passed=bool(meta.get("bboxOk")), weight=1.0, detail=f"bbox={meta.get('bbox', {}).get('size', []) if meta.get('bbox') else 'empty'}"))

    if check_spec.get("require_points"):
        checks.append(CheckDetail(name="particle_system", passed=pts_v >= 100, weight=1.0, detail=f"{pts_v} particelle THREE.Points (min 100)"))

    if check_spec.get("require_motion"):
        motion_ok = bool(meta.get("animateOk")) and anim_n >= min_anim
        detail = (
            f"animate(t) OK · {anim_n} oggetti animati (min {min_anim})"
            if meta.get("animateOk")
            else f"animate(t) fallita: {meta.get('animateErr') or 'mancante'}"
        )
        checks.append(CheckDetail(name="live_animation", passed=motion_ok, weight=1.6, detail=detail))

    total_w = sum(c.weight for c in checks)
    got_w = sum(c.weight for c in checks if c.passed)
    score = round(got_w / total_w, 4) if total_w > 0 else 0.0

    artifacts = {
        "kind": "threejs",
        "scene_json_path": str(scene_json_path) if scene_json_path.is_file() else None,
        "html_path": str(html_path) if html_path.is_file() else None,
        "stats": {
            "meshes": meshes,
            "triangles": tris,
            "lights": lights,
            "materials": mats,
            "points_vertices": pts_v,
            "animated_objects": anim_n,
            "bbox": meta.get("bbox"),
        },
    }
    fail_kind = None if score >= 0.7 else "wrong_answer"
    return score, checks, artifacts, code, fail_kind


# ---------------------------------------------------------------------------
# 3. PROCEDURAL PURE-PYTHON PNG GENERATOR FOR COMPUTER-USE UI GROUNDING
# ---------------------------------------------------------------------------
def _encode_rgb_png(width: int, height: int, rgb_buf: bytearray) -> bytes:
    """Zero-dependency pure-Python PNG writer for crisp procedural UI screenshots."""
    def chunk(ctype: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)

    raw_rows = bytearray()
    stride = width * 3
    for y in range(height):
        raw_rows.append(0)  # Filter None
        start = y * stride
        raw_rows.extend(rgb_buf[start : start + stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw_rows), 6)) + chunk(b"IEND", b"")


def _fill_rect(buf: bytearray, w: int, h: int, x1: int, y1: int, x2: int, y2: int, color: tuple[int, int, int]) -> None:
    r, g, b = color
    x1c, y1c = max(0, x1), max(0, y1)
    x2c, y2c = min(w, x2), min(h, y2)
    row_bytes = bytes([r, g, b]) * max(0, x2c - x1c)
    if not row_bytes:
        return
    for y in range(y1c, y2c):
        off = (y * w + x1c) * 3
        buf[off : off + len(row_bytes)] = row_bytes


def _stroke_rect(buf: bytearray, w: int, h: int, x1: int, y1: int, x2: int, y2: int, color: tuple[int, int, int], t: int = 2) -> None:
    _fill_rect(buf, w, h, x1, y1, x2, y1 + t, color)
    _fill_rect(buf, w, h, x1, y2 - t, x2, y2, color)
    _fill_rect(buf, w, h, x1, y1, x1 + t, y2, color)
    _fill_rect(buf, w, h, x2 - t, y1, x2, y2, color)


def generate_ui_grounding_fixture(check_spec: dict[str, Any], out_dir: Path) -> tuple[Path, str, list[dict[str, Any]]]:
    """Generate a dense 800x500 dark-UI screenshot PNG + 12-element nested accessibility tree with 3 decoys."""
    w = int(check_spec.get("canvas_w", 800))
    h = int(check_spec.get("canvas_h", 500))
    tx1, ty1, tx2, ty2 = [int(v) for v in check_spec["target_bbox"]]
    scroll_y = int(check_spec.get("scroll_y", 36))

    buf = bytearray([14, 15, 13] * (w * h))
    # Window chrome & topbar (contains Decoy #1: disabled header "Deploy Release")
    _fill_rect(buf, w, h, 0, 0, w, 46, (24, 24, 22))
    _stroke_rect(buf, w, h, 0, 0, w, h, (56, 55, 50), 2)
    header_decoy = [612, 8, 766, 38]
    _fill_rect(buf, w, h, *header_decoy, (36, 36, 34))
    _stroke_rect(buf, w, h, *header_decoy, (78, 78, 74), 1)
    # Left sidebar
    _fill_rect(buf, w, h, 2, 46, 180, h - 2, (19, 19, 17))
    for i in range(5):
        _fill_rect(buf, w, h, 18, 66 + i * 44, 160, 96 + i * 44, (32, 33, 30) if i != 2 else (40, 58, 34))
    # Main card panel: Staging panel (top) + Production Rollout panel (bottom)
    _fill_rect(buf, w, h, 206, 62, 774, 212, (21, 21, 24))
    _stroke_rect(buf, w, h, 206, 62, 774, 212, (62, 66, 82), 2)
    _fill_rect(buf, w, h, 206, 228, 774, 476, (21, 21, 19))
    _stroke_rect(buf, w, h, 206, 228, 774, 476, (66, 65, 58), 2)

    # Decoy #2: Staging blue button inside Staging panel
    staging_box = [232, 148, 388, 188]
    _fill_rect(buf, w, h, *staging_box, (30, 56, 92))
    _stroke_rect(buf, w, h, *staging_box, (84, 148, 226), 2)
    # Decoy #3: Canary amber button inside Staging panel
    canary_box = [410, 148, 608, 188]
    _fill_rect(buf, w, h, *canary_box, (86, 62, 22))
    _stroke_rect(buf, w, h, *canary_box, (224, 172, 68), 2)
    # Secondary buttons in Production Rollout panel
    cancel_box = [232, ty1, 342, ty2]
    export_box = [232, 256, 378, 294]
    rollback_box = [398, 256, 548, 294]
    _fill_rect(buf, w, h, *cancel_box, (48, 26, 28))
    _stroke_rect(buf, w, h, *cancel_box, (140, 70, 78), 2)
    _fill_rect(buf, w, h, *export_box, (34, 36, 44))
    _stroke_rect(buf, w, h, *export_box, (92, 98, 118), 2)
    _fill_rect(buf, w, h, *rollback_box, (52, 38, 32))
    _stroke_rect(buf, w, h, *rollback_box, (158, 108, 84), 2)
    # TRUE TARGET: Green Primary CTA "Deploy Release" in Production Rollout panel
    _fill_rect(buf, w, h, tx1, ty1, tx2, ty2, (46, 98, 42))
    _stroke_rect(buf, w, h, tx1, ty1, tx2, ty2, (144, 201, 97), 3)
    _fill_rect(buf, w, h, tx1 + 16, ty1 + 17, tx2 - 16, ty2 - 17, (224, 245, 206))

    png_bytes = _encode_rgb_png(w, h, buf)
    out_dir.mkdir(parents=True, exist_ok=True)
    png_path = out_dir / "ui_screen.png"
    png_path.write_bytes(png_bytes)

    a11y_tree = [
        {"id": "btn_deploy_header_disabled", "ref": "e1", "role": "button", "panel": "Topbar", "label": "Deploy Release", "name": "Deploy Release", "enabled": False, "disabled": True, "style": "muted_disabled", "bbox": header_decoy},
        {"id": "nav_dashboard", "ref": "e2", "role": "button", "panel": "Sidebar", "label": "Dashboard", "name": "Dashboard", "enabled": True, "style": "muted", "bbox": [18, 66, 160, 96]},
        {"id": "nav_builds", "ref": "e3", "role": "button", "panel": "Sidebar", "label": "Build Queue", "name": "Build Queue", "enabled": True, "style": "muted", "bbox": [18, 110, 160, 140]},
        {"id": "nav_releases", "ref": "e4", "role": "button", "panel": "Sidebar", "label": "Releases (Active)", "name": "Releases (Active)", "enabled": True, "style": "active", "bbox": [18, 154, 160, 184]},
        {"id": "nav_audit", "ref": "e5", "role": "button", "panel": "Sidebar", "label": "Audit Trail", "name": "Audit Trail", "enabled": True, "style": "muted", "bbox": [18, 198, 160, 228]},
        {"id": "btn_deploy_staging", "ref": "e6", "role": "button", "panel": "Staging Preview", "label": "Deploy Staging", "name": "Deploy Staging", "enabled": True, "style": "secondary_blue", "bbox": staging_box},
        {"id": "btn_deploy_canary", "ref": "e7", "role": "button", "panel": "Staging Preview", "label": "Deploy Release (Canary)", "name": "Deploy Release (Canary)", "enabled": True, "style": "warning_amber", "bbox": canary_box},
        {"id": "btn_export_logs", "ref": "e8", "role": "button", "panel": "Production Rollout", "label": "Export Audit Logs", "name": "Export Audit Logs", "enabled": True, "style": "secondary", "bbox": export_box},
        {"id": "btn_rollback_prev", "ref": "e9", "role": "button", "panel": "Production Rollout", "label": "Rollback Previous", "name": "Rollback Previous", "enabled": True, "style": "warning", "bbox": rollback_box},
        {"id": "btn_cancel", "ref": "e10", "role": "button", "panel": "Production Rollout", "label": "Cancel", "name": "Cancel", "enabled": False, "disabled": True, "style": "danger_disabled", "bbox": cancel_box},
        {
            "id": str(check_spec["target_id"]),
            "ref": "e11",
            "role": "button",
            "panel": "Production Rollout",
            "label": str(check_spec["target_label"]),
            "name": str(check_spec["target_label"]),
            "enabled": True,
            "risk": "low",
            "style": "primary_green",
            "bbox": [tx1, ty1, tx2, ty2],
            "scroll_y": scroll_y,
        },
    ]

    # Render Computer Use 2.0 Set-of-Mark (SoM) numbered overlay for VLM grounding!
    try:
        from ..computer_use_som import png_to_data_url, render_som_overlay

        som_bytes = render_som_overlay(png_bytes, a11y_tree)
        (out_dir / "ui_screen_som.png").write_bytes(som_bytes)
        data_url = png_to_data_url(som_bytes)
    except Exception:
        data_url = f"data:image/png;base64,{base64.b64encode(png_bytes).decode('ascii')}"

    return png_path, data_url, a11y_tree
