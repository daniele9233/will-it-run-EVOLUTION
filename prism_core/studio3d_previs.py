"""Studio 3D Cinematic Previs & Multi-Pass Animation Deliverables Exporter.

Runs inside the Exclusive GPU Lease after Blender modeling/camera steps finish when
the user prompt requests a cinematic FPV flythrough, animated previsualization,
RGB/Depth/Normal sequences, camera trajectory JSON, storyboard, or web-scroll MP4.

Cross-platform (Windows, macOS Apple Silicon, Linux) and Blender 5.3+ / 4.x compatible:
  - Handles Blender 5.0+ Layered Actions (`action.layers -> strips -> channelbags`) and
    Blender 5.0+ `scene.compositing_node_group` + `format.media_type = 'IMAGE'`.
  - Runs automatic 3D BVHTree collision & clearance QA across all frames with smooth
    Gaussian clearance correction when a trajectory clips solid geometry.
  - Renders RGB PNG, Normalized 16-bit Depth PNG (consistent global range), and
    16-bit OpenEXR Normal sequences in ONE fast GPU EEVEE pass.
  - Encodes standard MP4, All-Intra Web-Scroll MP4 (`-g 1 +faststart`), Web-Scroll
    manifest JSON, Camera Trajectory JSON, and a labeled 4x3 Storyboard contact sheet.
"""

from __future__ import annotations

import json
import math
import os
import platform
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PREVIS_MARKER = "__PRISM_PREVIS_JSON__:"

_CINEMATIC_KEYWORDS = (
    "fpv",
    "piano sequenza",
    "previsualizz",
    "previs",
    "flythrough",
    "fly-through",
    "speed ramp",
    "storyboard",
    "depth map",
    "normal map",
    "camera path",
    "camera system",
    "traiettoria",
    "sequenza png",
    "scrolling web",
    "kling",
    "higgsfield",
    "video mp4",
    "renderizza il video",
    "360 fotogrammi",
    "animazione camera",
    "camera crane",
    "drone fpv",
)

_DURATION_RE = re.compile(
    r"(?:durata[^\d]{0,40}|massima[^\d]{0,30}|di\s+)?(\d+(?:[.,]\d+)?)\s*(?:secondi|secondo|seconds|sec\b|s\b)",
    re.IGNORECASE,
)
_FPS_RE = re.compile(r"(\d{2})\s*fps\b", re.IGNORECASE)
_FRAMES_RE = re.compile(r"(?:fotogrammi|frames?)\s*[:=]?\s*(\d{2,4})\b|\b(\d{2,4})\s*(?:fotogrammi|frames?)\b", re.IGNORECASE)
_RES_RE = re.compile(r"\b(1920|1280|3840|960|854|640)\s*[×xX]\s*(1080|720|2160|540|480|360)\b")
_LENS_RANGE_RE = re.compile(r"(\d{2})\s*(?:e|-|–|to|a)\s*(\d{2})\s*mm\b", re.IGNORECASE)
_LENS_SINGLE_RE = re.compile(r"\b(\d{2})\s*mm\b", re.IGNORECASE)
_FRAME_PROGRESS_RE = re.compile(r"Fra:(\d+)\s+Mem:", re.IGNORECASE)


def extract_previs_spec(prompt: str) -> dict[str, Any] | None:
    """Detect cinematic previs/animation deliverable prompts and parse technical specs.

    Returns ``None`` for standard static 3D asset prompts so normal builds incur zero overhead.
    """
    text = (prompt or "").strip()
    if not text:
        return None
    low = text.lower()
    hits = sum(1 for kw in _CINEMATIC_KEYWORDS if kw in low)
    if hits < 2:
        return None

    fps = 30
    fps_m = _FPS_RE.search(text)
    if fps_m:
        fps = max(12, min(60, int(fps_m.group(1))))

    duration_s = 12.0
    dur_m = _DURATION_RE.search(text)
    if dur_m:
        try:
            duration_s = max(2.0, min(30.0, float(dur_m.group(1).replace(",", "."))))
        except ValueError:
            duration_s = 12.0

    max_frames_for_duration = max(12, int(round(duration_s * fps)))
    frames = max_frames_for_duration
    fr_m = _FRAMES_RE.search(text)
    if fr_m:
        raw_f = int(fr_m.group(1) or fr_m.group(2))
        if 12 <= raw_f <= 1800:
            # Never exceed the requested maximum duration
            frames = min(raw_f, max_frames_for_duration)

    width, height = 1920, 1080
    res_m = _RES_RE.search(text)
    if res_m:
        width = max(640, min(1920, int(res_m.group(1))))
        height = max(360, min(1080, int(res_m.group(2))))

    lens_mm = 20.0
    lr_m = _LENS_RANGE_RE.search(text)
    if lr_m:
        a, b = float(lr_m.group(1)), float(lr_m.group(2))
        if 10.0 <= a <= 85.0 and 10.0 <= b <= 85.0:
            lens_mm = round((a + b) * 0.5, 1)
    else:
        ls_m = _LENS_SINGLE_RE.search(text)
        if ls_m:
            val = float(ls_m.group(1))
            if 10.0 <= val <= 85.0:
                lens_mm = val

    clay_previs = any(tok in low for tok in ("greybox", "graybox", "clay", "previs", "opachi", "neutri"))
    return {
        "duration_s": round(frames / float(fps), 3),
        "max_duration_s": duration_s,
        "fps": fps,
        "frames": frames,
        "width": width,
        "height": height,
        "lens_mm": lens_mm,
        "clay_previs": clay_previs,
        "want_depth": any(tok in low for tok in ("depth", "profondit")),
        "want_normal": any(tok in low for tok in ("normal", "exr")),
        "want_camera_json": any(tok in low for tok in ("json", "traiettoria", "trasformazioni", "camera")),
        "want_storyboard": any(tok in low for tok in ("storyboard", "fotogrammi principali", "keyframe")),
        "want_web_scroll": any(tok in low for tok in ("scrolling", "scroll", "web")),
        "want_mp4": any(tok in low for tok in ("mp4", "video", "previs", "animazion")),
    }


def find_ffmpeg_executable() -> Path | None:
    """Cross-platform FFmpeg discovery (PATH + standard Windows/macOS/Linux locations)."""
    env_ff = (os.environ.get("PRISM_FFMPEG") or "").strip()
    if env_ff:
        p = Path(env_ff).expanduser()
        if p.is_file():
            return p.resolve()
    on_path = shutil.which("ffmpeg")
    if on_path:
        return Path(on_path).resolve()

    candidates: list[Path] = []
    if os.name == "nt":
        local_app = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        candidates.extend([
            local_app / "Programs" / "FFmpeg" / "bin" / "ffmpeg.exe",
            Path.home() / "scoop" / "shims" / "ffmpeg.exe",
            Path(r"C:\ffmpeg\bin\ffmpeg.exe"),
            Path(r"C:\Program Files\ffmpeg\bin\ffmpeg.exe"),
        ])
    elif platform.system() == "Darwin":
        candidates.extend([
            Path("/opt/homebrew/bin/ffmpeg"),
            Path("/usr/local/bin/ffmpeg"),
        ])
    else:
        candidates.extend([Path("/usr/bin/ffmpeg"), Path("/usr/local/bin/ffmpeg")])

    for cand in candidates:
        if cand.is_file():
            return cand.resolve()
    return None


def _kill_proc_tree(proc: subprocess.Popen[Any] | None) -> None:
    if proc is None:
        return
    try:
        if proc.poll() is not None:
            return
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=NO_WINDOW,
                timeout=8,
                check=False,
            )
        else:
            import signal
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                proc.kill()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


_BLENDER_PREVIS_RUNNER = r'''
import bpy
import json
import math
import os
import sys
from mathutils import Vector, Euler, Matrix
from mathutils.bvhtree import BVHTree

cfg = json.loads(os.environ["PRISM_PREVIS_CFG"])
rgb_dir = cfg["rgb_dir"]
depth_dir = cfg["depth_dir"]
normal_dir = cfg["normal_dir"]
cam_json_path = cfg["camera_json_path"]
blend_path = cfg["blend_path"]
fps = int(cfg["fps"])
frames = int(cfg["frames"])
width = int(cfg["width"])
height = int(cfg["height"])
lens_mm = float(cfg.get("lens_mm", 20.0))
clay_previs = bool(cfg.get("clay_previs", True))
want_depth = bool(cfg.get("want_depth", True))
want_normal = bool(cfg.get("want_normal", True))

for d in (rgb_dir, depth_dir, normal_dir):
    os.makedirs(d, exist_ok=True)

scene = bpy.context.scene
scene.render.fps = fps
scene.render.fps_base = 1.0
scene.frame_start = 1
scene.frame_end = frames
scene.render.resolution_x = width
scene.render.resolution_y = height
scene.render.resolution_percentage = 100

def _iter_fcurves(action):
    if action is None:
        return []
    if hasattr(action, "fcurves"):
        return list(action.fcurves)
    out = []
    for layer in getattr(action, "layers", []):
        for strip in getattr(layer, "strips", []):
            for bag in getattr(strip, "channelbags", []):
                out.extend(list(getattr(bag, "fcurves", [])))
    return out

def _subject_bounds():
    floor_tokens = ("floor", "ground", "plane", "pavimento", "terreno", "suolo", "cyclorama", "backdrop", "sfondo")
    s_min = Vector((1e9, 1e9, 1e9))
    s_max = Vector((-1e9, -1e9, -1e9))
    all_min = Vector((1e9, 1e9, 1e9))
    all_max = Vector((-1e9, -1e9, -1e9))
    has_sub = False
    has_all = False
    for obj in scene.objects:
        if obj.type != "MESH" or obj.hide_viewport or obj.hide_render:
            continue
        o_min = Vector((1e9, 1e9, 1e9))
        o_max = Vector((-1e9, -1e9, -1e9))
        for c in obj.bound_box:
            wc = obj.matrix_world @ Vector(c)
            o_min.x = min(o_min.x, wc.x); o_min.y = min(o_min.y, wc.y); o_min.z = min(o_min.z, wc.z)
            o_max.x = max(o_max.x, wc.x); o_max.y = max(o_max.y, wc.y); o_max.z = max(o_max.z, wc.z)
        all_min.x = min(all_min.x, o_min.x); all_min.y = min(all_min.y, o_min.y); all_min.z = min(all_min.z, o_min.z)
        all_max.x = max(all_max.x, o_max.x); all_max.y = max(all_max.y, o_max.y); all_max.z = max(all_max.z, o_max.z)
        has_all = True
        o_sz = o_max - o_min
        low = obj.name.lower()
        if any(tok in low for tok in floor_tokens) or (max(o_sz.x, o_sz.y) > 40.0 and o_sz.z < 0.04 * max(o_sz.x, o_sz.y)):
            continue
        s_min.x = min(s_min.x, o_min.x); s_min.y = min(s_min.y, o_min.y); s_min.z = min(s_min.z, o_min.z)
        s_max.x = max(s_max.x, o_max.x); s_max.y = max(s_max.y, o_max.y); s_max.z = max(s_max.z, o_max.z)
        has_sub = True
    if has_sub:
        return s_min, s_max
    if has_all:
        return all_min, all_max
    return Vector((-20.0, -20.0, 0.0)), Vector((20.0, 20.0, 15.0))

s_min, s_max = _subject_bounds()
s_center = (s_min + s_max) * 0.5
s_size = s_max - s_min
s_radius = max(4.0, math.sqrt(s_size.x * s_size.x + s_size.y * s_size.y) * 0.5)
s_height = max(2.0, s_size.z)

cam = scene.camera
if cam is None or cam.type != "CAMERA":
    cd = bpy.data.cameras.new("Studio3D_FPV_Camera")
    cd.lens = lens_mm
    cam = bpy.data.objects.new("Studio3D_FPV_Camera", cd)
    scene.collection.objects.link(cam)
    scene.camera = cam

cam.data.clip_start = min(float(cam.data.clip_start), 0.1)
cam.data.clip_end = max(float(cam.data.clip_end), s_radius * 20.0, 2500.0)
if cam.data.lens > 32.0 or cam.data.lens < 12.0:
    cam.data.lens = lens_mm

# Build combined scene BVH for collision & clearance QA
depsgraph = bpy.context.evaluated_depsgraph_get()
bvh_verts = []
bvh_polys = []
for obj in scene.objects:
    if obj.type != "MESH" or obj.hide_viewport or obj.hide_render:
        continue
    eval_obj = obj.evaluated_get(depsgraph)
    try:
        mesh = eval_obj.to_mesh()
        mesh.calc_loop_triangles()
        mw = obj.matrix_world
        v_off = len(bvh_verts)
        bvh_verts.extend([mw @ v.co for v in mesh.vertices])
        for tri in mesh.loop_triangles:
            bvh_polys.append((v_off + tri.vertices[0], v_off + tri.vertices[1], v_off + tri.vertices[2]))
        eval_obj.to_mesh_clear()
    except Exception:
        pass
scene_bvh = BVHTree.FromPolygons(bvh_verts, bvh_polys) if bvh_polys else None

def _sample_camera_positions():
    locs = []
    rots = []
    quats = []
    mats = []
    for f in range(1, frames + 1):
        scene.frame_set(f)
        mw = cam.matrix_world.copy()
        locs.append(mw.translation.copy())
        rots.append(mw.to_euler("XYZ"))
        quats.append(mw.to_quaternion())
        mats.append(mw)
    return locs, rots, quats, mats

locs, rots, quats, mats = _sample_camera_positions()
total_travel = sum((locs[i] - locs[i - 1]).length for i in range(1, len(locs)))

synthesized_camera = False
if total_travel < 1.5:
    # Synthesize a true continuous FPV Bezier 3D flythrough with speed ramps & banking!
    synthesized_camera = True
    cam.animation_data_clear()
    for c in list(cam.constraints):
        cam.constraints.remove(c)
    cam.parent = None
    cam.data.lens = lens_mm
    cam.rotation_mode = "XYZ"

    # Build smooth Catmull-Rom waypoints adapted to actual monument/scene geometry:
    # 00:00-00:02 Aerial establish -> 00:02-00:04 FPV dive & speed ramp ->
    # 00:04-00:07 Low/interior sweep -> 00:07-00:10 Ascending reveal & escape ->
    # 00:10-00:12 Final Hero Crane Orbit Reveal
    cx, cy, cz = s_center.x, s_center.y, s_min.z
    r = s_radius
    h = s_height
    waypoints = [
        Vector((cx - r * 2.1, cy - r * 2.3, cz + h * 2.1)),   # 0.00 Aerial establishing
        Vector((cx - r * 1.4, cy - r * 1.8, cz + h * 1.35)),  # 0.16 Begin FPV dive
        Vector((cx - r * 0.25, cy - r * 1.22, cz + h * 0.30)),# 0.30 Slow before entrance arch
        Vector((cx + r * 0.0, cy - r * 0.72, cz + h * 0.24)), # 0.42 Enter / threshold parallax
        Vector((cx + r * 0.30, cy - r * 0.15, cz + h * 0.26)),# 0.56 Interior / arena sweep
        Vector((cx + r * 0.15, cy + r * 0.42, cz + h * 0.46)),# 0.70 Ascending interior curve
        Vector((cx + r * 0.85, cy + r * 0.95, cz + h * 0.85)),# 0.82 Escape upward & outward
        Vector((cx + r * 1.75, cy + r * 1.45, cz + h * 1.40)),# 0.92 Pull-back & crane orbit
        Vector((cx + r * 1.55, cy - r * 1.85, cz + h * 1.55)),# 1.00 Final monumental hero reveal
    ]
    look_waypoints = [
        Vector((cx, cy, cz + h * 0.45)),
        Vector((cx, cy - r * 0.5, cz + h * 0.32)),
        Vector((cx, cy - r * 0.3, cz + h * 0.24)),
        Vector((cx + r * 0.1, cy + r * 0.1, cz + h * 0.28)),
        Vector((cx, cy + r * 0.1, cz + h * 0.35)),
        Vector((cx + r * 0.3, cy + r * 0.4, cz + h * 0.50)),
        Vector((cx, cy, cz + h * 0.48)),
        Vector((cx, cy, cz + h * 0.45)),
        Vector((cx, cy, cz + h * 0.42)),
    ]

    def _catmull_rom(pts, u):
        n = len(pts) - 1
        u = max(0.0, min(1.0, u))
        seg = min(n - 1, int(u * n))
        t = u * n - seg
        p0 = pts[max(0, seg - 1)]
        p1 = pts[seg]
        p2 = pts[min(n, seg + 1)]
        p3 = pts[min(n, seg + 2)]
        t2 = t * t
        t3 = t2 * t
        return 0.5 * (
            (2.0 * p1)
            + (-p0 + p2) * t
            + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
            + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3
        )

    def _speed_ramp_u(norm_t):
        # Smooth monotonic C2 speed ramp matching the 5 cinematic phases:
        # slow aerial -> fast dive -> slow at arch -> dynamic interior -> escape -> slow hero settle
        t = max(0.0, min(1.0, norm_t))
        smooth = t * t * (3.0 - 2.0 * t)
        wave = 0.032 * math.sin(2.0 * math.pi * t) - 0.018 * math.sin(4.0 * math.pi * t)
        return max(0.0, min(1.0, smooth + wave))

    # Also build a visible Blender 3D Bezier path curve in the scene so the .blend file is fully editable!
    curve_data = bpy.data.curves.new("FPV_Camera_Path", type="CURVE")
    curve_data.dimensions = "3D"
    curve_data.resolution_u = 24
    spline = curve_data.splines.new("BEZIER")
    spline.bezier_points.add(len(waypoints) - 1)
    for idx, wp in enumerate(waypoints):
        bp = spline.bezier_points[idx]
        bp.co = wp
        bp.handle_left_type = "AUTO"
        bp.handle_right_type = "AUTO"
    curve_obj = bpy.data.objects.new("FPV_Camera_Path", curve_data)
    scene.collection.objects.link(curve_obj)

    synth_locs = [_catmull_rom(waypoints, _speed_ramp_u(i / max(1, frames - 1))) for i in range(frames)]
    synth_looks = [_catmull_rom(look_waypoints, _speed_ramp_u(i / max(1, frames - 1))) for i in range(frames)]

    for idx in range(frames):
        f = idx + 1
        pos = synth_locs[idx]
        look = synth_looks[idx]
        fwd = look - pos
        if fwd.length < 1e-4:
            fwd = Vector((0.0, 1.0, 0.0))
        fwd.normalize()
        # Continuous FPV banking proportional to lateral path curvature
        prev_p = synth_locs[max(0, idx - 1)]
        next_p = synth_locs[min(frames - 1, idx + 1)]
        v1 = (pos - prev_p)
        v2 = (next_p - pos)
        bank_rad = 0.0
        if v1.length > 1e-4 and v2.length > 1e-4:
            cross_z = v1.normalized().cross(v2.normalized()).z
            bank_rad = max(-0.22, min(0.22, -cross_z * 3.8))
        rot_q = fwd.to_track_quat("-Z", "Y")
        roll_q = Matrix.Rotation(bank_rad, 3, "Z").to_quaternion()
        final_q = rot_q @ roll_q
        cam.location = pos
        cam.rotation_euler = final_q.to_euler("XYZ")
        cam.keyframe_insert(data_path="location", frame=f)
        cam.keyframe_insert(data_path="rotation_euler", frame=f)

    for fc in _iter_fcurves(cam.animation_data.action if cam.animation_data else None):
        for kp in fc.keyframe_points:
            kp.interpolation = "BEZIER"
            kp.handle_left_type = "AUTO_CLAMPED"
            kp.handle_right_type = "AUTO_CLAMPED"

    locs, rots, quats, mats = _sample_camera_positions()
    total_travel = sum((locs[i] - locs[i - 1]).length for i in range(1, len(locs)))

# Automatic 3D Collision & Clearance QA across all frames
MIN_SAFE_CLEARANCE = max(0.55, min(2.0, s_radius * 0.015))
raw_collisions = 0
auto_corrected_frames = 0

def _eval_clearances(pos_list):
    clearances = []
    hits = []
    for idx, p in enumerate(pos_list):
        c_dist = 999.0
        c_hit = False
        if scene_bvh is not None:
            near_loc, near_norm, _face, dist = scene_bvh.find_nearest(p)
            if dist is not None:
                c_dist = float(dist)
                if c_dist < MIN_SAFE_CLEARANCE:
                    c_hit = True
            if idx > 0:
                seg = p - pos_list[idx - 1]
                seg_len = seg.length
                if seg_len > 1e-4:
                    r_loc, r_norm, _rf, r_dist = scene_bvh.ray_cast(pos_list[idx - 1], seg.normalized(), seg_len)
                    if r_loc is not None and r_dist is not None and r_dist < seg_len * 0.995:
                        c_hit = True
                        c_dist = min(c_dist, 0.0)
        if p.z < s_min.z + 0.6:
            c_hit = True
            c_dist = min(c_dist, max(0.0, p.z - s_min.z))
        clearances.append(c_dist)
        hits.append(c_hit)
    return clearances, hits

clearances, hit_flags = _eval_clearances(locs)
raw_collisions = sum(1 for h in hit_flags if h)

if raw_collisions > 0 and scene_bvh is not None:
    # Smooth collision-free clearance nudge preserving trajectory continuity
    offsets = [Vector((0.0, 0.0, 0.0)) for _ in range(frames)]
    for idx, p in enumerate(locs):
        if not hit_flags[idx]:
            continue
        auto_corrected_frames += 1
        near_loc, near_norm, _face, dist = scene_bvh.find_nearest(p)
        push = Vector((0.0, 0.0, 1.0))
        if near_loc is not None and dist is not None:
            away = p - near_loc
            if away.length > 1e-4:
                push = away.normalized()
            elif near_norm is not None and near_norm.length > 1e-4:
                push = near_norm.normalized()
            needed = max(0.0, (MIN_SAFE_CLEARANCE + 0.65) - float(dist))
            offsets[idx] = push * needed
        if p.z + offsets[idx].z < s_min.z + 1.2:
            offsets[idx].z = max(offsets[idx].z, (s_min.z + 1.2) - p.z)

    # Temporal Gaussian smoothing of offsets so camera motion stays silky smooth
    smooth_offsets = []
    radius_k = 6
    sigma = 2.6
    weights = [math.exp(-0.5 * (k / sigma) ** 2) for k in range(-radius_k, radius_k + 1)]
    w_sum = sum(weights)
    for i in range(frames):
        acc = Vector((0.0, 0.0, 0.0))
        for dk, w in zip(range(-radius_k, radius_k + 1), weights):
            j = max(0, min(frames - 1, i + dk))
            acc += offsets[j] * w
        smooth_offsets.append(acc / w_sum)

    corrected_locs = [locs[i] + smooth_offsets[i] for i in range(frames)]
    # Bake smooth collision-free world transforms onto camera (clears conflicting constraints)
    cam.animation_data_clear()
    for c in list(cam.constraints):
        cam.constraints.remove(c)
    cam.parent = None
    cam.rotation_mode = "XYZ"
    for idx in range(frames):
        f = idx + 1
        cam.location = corrected_locs[idx]
        cam.rotation_euler = rots[idx]
        cam.keyframe_insert(data_path="location", frame=f)
        cam.keyframe_insert(data_path="rotation_euler", frame=f)
    locs, rots, quats, mats = _sample_camera_positions()
    clearances, hit_flags = _eval_clearances(locs)

final_collisions = sum(1 for h in hit_flags if h)
min_clearance = round(min(clearances) if clearances else 0.0, 3)

# Consistent global depth range across entire shot (prevents depth flickering for AI Video!)
cam_dists = []
for idx in range(0, frames, max(1, frames // 24)):
    p = locs[idx]
    cam_dists.append((p - s_center).length)
max_cam_dist = max(cam_dists) if cam_dists else s_radius * 2.0
depth_near_m = round(max(0.5, min(2.0, s_radius * 0.015)), 2)
depth_far_m = round(max(80.0, max_cam_dist + s_radius * 1.45), 1)

# Export complete per-frame camera trajectory JSON
traj_frames = []
max_speed = 0.0
for idx in range(frames):
    f = idx + 1
    p = locs[idx]
    if idx == 0:
        spd = (locs[min(1, frames - 1)] - p).length * fps
    else:
        spd = (p - locs[idx - 1]).length * fps
    max_speed = max(max_speed, spd)
    e = rots[idx]
    q = quats[idx]
    mw = mats[idx]
    fov_deg = round(math.degrees(float(cam.data.angle)), 2)
    traj_frames.append({
        "frame": f,
        "time_s": round(idx / float(fps), 4),
        "location_m": [round(p.x, 4), round(p.y, 4), round(p.z, 4)],
        "rotation_euler_rad": [round(e.x, 5), round(e.y, 5), round(e.z, 5)],
        "rotation_euler_deg": [round(math.degrees(e.x), 2), round(math.degrees(e.y), 2), round(math.degrees(e.z), 2)],
        "quaternion_wxyz": [round(q.w, 5), round(q.x, 5), round(q.y, 5), round(q.z, 5)],
        "matrix_world": [[round(float(mw[r][c]), 5) for c in range(4)] for r in range(4)],
        "lens_mm": round(float(cam.data.lens), 2),
        "fov_deg": fov_deg,
        "speed_mps": round(spd, 2),
        "roll_deg": round(math.degrees(e.y), 2),
        "min_clearance_m": round(clearances[idx], 3),
        "collision": bool(hit_flags[idx]),
    })

traj_payload = {
    "format": "prism_studio3d_camera_trajectory_v1",
    "fps": fps,
    "frame_start": 1,
    "frame_end": frames,
    "frame_count": frames,
    "duration_seconds": round(frames / float(fps), 3),
    "resolution": [width, height],
    "aspect_ratio": "16:9",
    "depth_range_m": {"near": depth_near_m, "far": depth_far_m},
    "qa": {
        "synthesized_camera": synthesized_camera,
        "raw_collisions_detected": raw_collisions,
        "auto_corrected_frames": auto_corrected_frames,
        "final_collisions": final_collisions,
        "collision_free": final_collisions == 0,
        "min_clearance_m": min_clearance,
        "total_travel_m": round(total_travel, 2),
        "max_speed_mps": round(max_speed, 2),
    },
    "frames": traj_frames,
}
os.makedirs(os.path.dirname(cam_json_path), exist_ok=True)
with open(cam_json_path, "w", encoding="utf-8") as fh:
    json.dump(traj_payload, fh, indent=2)

# Save QA-verified editable .blend BEFORE temporary compositor setup (keep .blend clean & editable!)
try:
    bpy.ops.wm.save_as_mainfile(filepath=blend_path)
except Exception:
    pass

# Configure fast Architectural Greybox / Clay Previs in Blender 5.3 EEVEE
for eng in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT", "BLENDER_WORKBENCH"):
    try:
        scene.render.engine = eng
        break
    except Exception:
        continue

if hasattr(scene, "eevee"):
    if hasattr(scene.eevee, "taa_render_samples"):
        scene.eevee.taa_render_samples = 4
    if hasattr(scene.eevee, "use_shadows"):
        scene.eevee.use_shadows = True
    if hasattr(scene.eevee, "use_gtao"):
        scene.eevee.use_gtao = True
    if hasattr(scene.eevee, "use_motion_blur"):
        scene.eevee.use_motion_blur = False
if hasattr(scene.render, "use_motion_blur"):
    scene.render.use_motion_blur = False
if hasattr(cam.data, "dof"):
    cam.data.dof.use_dof = False

# Ensure readable directional sun + neutral ambient sky if scene is unlit
has_sun = any(o.type == "LIGHT" and o.data and o.data.type == "SUN" for o in scene.objects)
if not has_sun:
    sun_d = bpy.data.lights.new("Previs_Sun", type="SUN")
    sun_d.energy = 3.2
    sun_d.angle = math.radians(2.0)
    sun_o = bpy.data.objects.new("Previs_Sun", sun_d)
    sun_o.rotation_euler = (math.radians(52.0), math.radians(14.0), math.radians(38.0))
    scene.collection.objects.link(sun_o)

if scene.world is None:
    scene.world = bpy.data.worlds.new("Previs_World")
scene.world.use_nodes = True
bg = scene.world.node_tree.nodes.get("Background")
if bg is not None:
    bg.inputs[0].default_value = (0.58, 0.62, 0.68, 1.0)
    bg.inputs[1].default_value = 0.75

try:
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium Contrast"
except Exception:
    pass

# Enable Depth + Normal passes & Blender 5.3 Compositor multi-output
vl = bpy.context.view_layer
vl.use_pass_z = bool(want_depth)
vl.use_pass_normal = bool(want_normal)

if want_depth or want_normal:
    if hasattr(scene, "compositing_node_group"):
        ng = bpy.data.node_groups.new("PrismPrevisComp", "CompositorNodeTree")
        scene.compositing_node_group = ng
        is_b5 = True
    else:
        scene.use_nodes = True
        ng = scene.node_tree
        ng.nodes.clear()
        is_b5 = False

    rl = ng.nodes.new("CompositorNodeRLayers")

    if want_depth and "Depth" in rl.outputs:
        mr = ng.nodes.new("ShaderNodeMapRange") if is_b5 else ng.nodes.new("CompositorNodeMapRange")
        if hasattr(mr, "clamp"):
            mr.clamp = True
        elif hasattr(mr, "use_clamp"):
            mr.use_clamp = True
        mr.inputs["From Min"].default_value = depth_near_m
        mr.inputs["From Max"].default_value = depth_far_m
        mr.inputs["To Min"].default_value = 1.0
        mr.inputs["To Max"].default_value = 0.0
        ng.links.new(rl.outputs["Depth"], mr.inputs["Value"])

        fo_d = ng.nodes.new("CompositorNodeOutputFile")
        if hasattr(fo_d.format, "media_type"):
            fo_d.format.media_type = "IMAGE"
        fo_d.format.file_format = "PNG"
        fo_d.format.color_mode = "BW"
        fo_d.format.color_depth = "16"
        if is_b5:
            fo_d.directory = depth_dir
            fo_d.file_name = ""
            fo_d.file_output_items.new("FLOAT", "depth_")
            ng.links.new(mr.outputs["Result"], fo_d.inputs[0])
        else:
            fo_d.base_path = depth_dir
            fo_d.file_slots[0].path = "depth_"
            ng.links.new(mr.outputs[0], fo_d.inputs[0])

    if want_normal and "Normal" in rl.outputs:
        fo_n = ng.nodes.new("CompositorNodeOutputFile")
        if hasattr(fo_n.format, "media_type"):
            fo_n.format.media_type = "IMAGE"
        fo_n.format.file_format = "OPEN_EXR"
        fo_n.format.color_depth = "16"
        if is_b5:
            fo_n.directory = normal_dir
            fo_n.file_name = ""
            fo_n.file_output_items.new("VECTOR", "normal_")
            ng.links.new(rl.outputs["Normal"], fo_n.inputs[0])
        else:
            fo_n.base_path = normal_dir
            fo_n.file_slots[0].path = "normal_"
            ng.links.new(rl.outputs["Normal"], fo_n.inputs[0])

scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGB"
scene.render.image_settings.color_depth = "8"
scene.render.filepath = os.path.join(rgb_dir, "frame_")
scene.render.use_file_extension = True

bpy.ops.render.render(animation=True)

summary = {
    "ok": True,
    "qa": traj_payload["qa"],
    "depth_range_m": traj_payload["depth_range_m"],
    "fps": fps,
    "frames": frames,
    "duration_s": round(frames / float(fps), 3),
    "resolution": [width, height],
}
print(os.environ["PRISM_PREVIS_MARKER"] + json.dumps(summary), flush=True)
'''


def _build_storyboard_sheet(
    rgb_frames: list[Path],
    camera_json_path: Path,
    out_path: Path,
    *,
    fps: int,
    qa: dict[str, Any],
) -> bool:
    """Create a crisp labeled 4x3 (12-frame) storyboard PNG contact sheet."""
    if not rgb_frames:
        return False
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return False

    traj_by_frame: dict[int, dict[str, Any]] = {}
    if camera_json_path.is_file():
        try:
            data = json.loads(camera_json_path.read_text(encoding="utf-8"))
            for row in data.get("frames") or []:
                traj_by_frame[int(row.get("frame") or 0)] = row
        except Exception:
            pass

    n = len(rgb_frames)
    panel_count = min(12, n)
    indices = [int(round(i * (n - 1) / max(1, panel_count - 1))) for i in range(panel_count)]
    cols = 4
    rows = max(1, math.ceil(panel_count / cols))
    tile_w, tile_h = 480, 270
    header_h = 56
    pad = 12
    caption_h = 26
    canvas_w = cols * tile_w + (cols + 1) * pad
    canvas_h = header_h + rows * (tile_h + caption_h) + (rows + 1) * pad

    sheet = Image.new("RGB", (canvas_w, canvas_h), (18, 20, 24))
    draw = ImageDraw.Draw(sheet)

    dur_s = n / float(max(1, fps))
    coll_txt = "0 collisioni (QA OK)" if qa.get("collision_free", True) else f"{qa.get('final_collisions', 0)} avvisi"
    title = (
        f"KIKKODERISO PRISM STUDIO 3D - STORYBOARD PREVIS  |  "
        f"{n} frames @ {fps} FPS ({dur_s:.2f}s)  |  "
        f"Clearance min: {qa.get('min_clearance_m', 0.0)}m | {coll_txt}"
    )
    draw.rectangle([0, 0, canvas_w, header_h], fill=(26, 30, 38))
    draw.text((18, 20), title, fill=(235, 240, 248))

    for slot_idx, frame_idx in enumerate(indices):
        r = slot_idx // cols
        c = slot_idx % cols
        x = pad + c * (tile_w + pad)
        y = header_h + pad + r * (tile_h + caption_h + pad)
        frame_path = rgb_frames[frame_idx]
        frame_num = frame_idx + 1
        t_sec = frame_idx / float(max(1, fps))
        row_meta = traj_by_frame.get(frame_num, {})
        spd = row_meta.get("speed_mps", 0.0)
        lens = row_meta.get("lens_mm", 20.0)

        try:
            with Image.open(frame_path) as im:
                thumb = im.convert("RGB").resize((tile_w, tile_h), Image.Resampling.LANCZOS)
                sheet.paste(thumb, (x, y))
        except Exception:
            draw.rectangle([x, y, x + tile_w, y + tile_h], fill=(40, 44, 52))

        draw.rectangle([x, y + tile_h, x + tile_w, y + tile_h + caption_h], fill=(28, 32, 40))
        mm = int(t_sec // 60)
        ss = t_sec % 60.0
        label = f"#{frame_num:04d} | {mm:02d}:{ss:05.2f}  |  {lens}mm | {spd} m/s"
        draw.text((x + 8, y + tile_h + 6), label, fill=(210, 224, 238))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, format="PNG", optimize=True)
    return out_path.is_file()


def _encode_mp4_variants(
    rgb_dir: Path,
    previs_dir: Path,
    *,
    fps: int,
    frames: int,
    ffmpeg_bin: Path | None,
) -> tuple[Path | None, Path | None]:
    """Encode standard preview MP4 + All-Intra Web-Scroll MP4 (`-g 1 +faststart`)."""
    if ffmpeg_bin is None or not ffmpeg_bin.is_file():
        return None, None
    pattern = str(rgb_dir / "frame_%04d.png")
    mp4_path = previs_dir / "previs.mp4"
    scroll_path = previs_dir / "previs_web_scroll.mp4"
    creationflags = NO_WINDOW if os.name == "nt" else 0

    cmd_std = [
        str(ffmpeg_bin), "-y",
        "-framerate", str(fps),
        "-start_number", "1",
        "-i", pattern,
        "-frames:v", str(frames),
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-crf", "18",
        "-preset", "fast",
        "-movflags", "+faststart",
        str(mp4_path),
    ]
    res1 = subprocess.run(
        cmd_std,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        creationflags=creationflags,
        timeout=120,
        check=False,
    )
    std_ok = res1.returncode == 0 and mp4_path.is_file() and mp4_path.stat().st_size > 0

    # All-Intra (`-g 1 -keyint_min 1 -bf 0`) H.264 MP4 for instant zero-lag scroll scrubbing in browsers
    cmd_scroll = [
        str(ffmpeg_bin), "-y",
        "-framerate", str(fps),
        "-start_number", "1",
        "-i", pattern,
        "-frames:v", str(frames),
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-g", "1",
        "-keyint_min", "1",
        "-bf", "0",
        "-crf", "22",
        "-preset", "fast",
        "-movflags", "+faststart",
        str(scroll_path),
    ]
    res2 = subprocess.run(
        cmd_scroll,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        creationflags=creationflags,
        timeout=120,
        check=False,
    )
    scroll_ok = res2.returncode == 0 and scroll_path.is_file() and scroll_path.stat().st_size > 0
    return (mp4_path if std_ok else None), (scroll_path if scroll_ok else None)


def export_previs_bundle_headless(
    *,
    blend_path: Path,
    project_dir: Path,
    spec: dict[str, Any],
    blender_bin: Path,
    cancel_event: threading.Event | None = None,
    register_proc: Any = None,
    on_progress: Any = None,
) -> dict[str, Any]:
    """Execute Blender 5.3 multi-pass previs export + FFmpeg MP4 + Web-Scroll + Storyboard."""
    previs_dir = project_dir / "previs"
    rgb_dir = previs_dir / "rgb"
    depth_dir = previs_dir / "depth"
    normal_dir = previs_dir / "normal"
    camera_json = previs_dir / "camera_trajectory.json"
    storyboard_png = previs_dir / "storyboard.png"
    web_scroll_manifest = previs_dir / "web_scroll_manifest.json"
    for d in (previs_dir, rgb_dir, depth_dir, normal_dir):
        d.mkdir(parents=True, exist_ok=True)

    fps = int(spec.get("fps", 30))
    frames = int(spec.get("frames", 360))
    cfg = {
        "rgb_dir": str(rgb_dir.resolve()),
        "depth_dir": str(depth_dir.resolve()),
        "normal_dir": str(normal_dir.resolve()),
        "camera_json_path": str(camera_json.resolve()),
        "blend_path": str(blend_path.resolve()),
        "fps": fps,
        "frames": frames,
        "width": int(spec.get("width", 1920)),
        "height": int(spec.get("height", 1080)),
        "lens_mm": float(spec.get("lens_mm", 20.0)),
        "clay_previs": bool(spec.get("clay_previs", True)),
        "want_depth": True,
        "want_normal": True,
    }

    script_fd, script_file = tempfile.mkstemp(prefix="prism_previs_", suffix=".py", dir=str(blend_path.parent))
    try:
        with os.fdopen(script_fd, "w", encoding="utf-8") as fh:
            fh.write(_BLENDER_PREVIS_RUNNER)

        env = os.environ.copy()
        env["PRISM_PREVIS_CFG"] = json.dumps(cfg)
        env["PRISM_PREVIS_MARKER"] = PREVIS_MARKER

        cmd = [
            str(blender_bin),
            "-b",
            "--factory-startup",
            "--disable-autoexec",
            str(blend_path),
            "--python-exit-code", "1",
            "--python", script_file,
        ]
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

        proc = subprocess.Popen(cmd, **popen_kwargs)
        if register_proc:
            register_proc(proc)
        stdout_lines: list[str] = []
        stderr_lines: list[str] = []
        last_reported = 0

        def _drain_out() -> None:
            nonlocal last_reported
            if proc.stdout is None:
                return
            try:
                for line in proc.stdout:
                    stdout_lines.append(line)
                    m = _FRAME_PROGRESS_RE.search(line)
                    if m and on_progress is not None:
                        fr = int(m.group(1))
                        if fr > last_reported and (fr == 1 or fr == frames or fr - last_reported >= 6):
                            last_reported = fr
                            on_progress(fr, frames)
            except Exception:
                pass

        def _drain_err() -> None:
            if proc.stderr is None:
                return
            try:
                for line in proc.stderr:
                    stderr_lines.append(line)
            except Exception:
                pass

        t_out = threading.Thread(target=_drain_out, daemon=True)
        t_err = threading.Thread(target=_drain_err, daemon=True)
        t_out.start()
        t_err.start()
        try:
            deadline = time.monotonic() + max(240.0, frames * 1.4)
            while proc.poll() is None:
                if cancel_event is not None and cancel_event.is_set():
                    _kill_proc_tree(proc)
                    raise InterruptedError("Esportazione Previs annullata dall'utente.")
                if time.monotonic() > deadline:
                    _kill_proc_tree(proc)
                    raise TimeoutError("Timeout durante il rendering della sequenza Previs.")
                time.sleep(0.1)
            t_out.join(timeout=5.0)
            t_err.join(timeout=5.0)
        finally:
            _kill_proc_tree(proc)
            for pipe in (proc.stdout, proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except Exception:
                        pass
            if register_proc:
                register_proc(None)

        stdout = "".join(stdout_lines)
        stderr = "".join(stderr_lines)
        if proc.returncode != 0:
            err_tail = ((stderr or "") + "\n" + (stdout or "")).strip()[-1400:]
            raise RuntimeError(f"Blender Previs Exporter terminato con codice {proc.returncode}: {err_tail}")

        parsed: dict[str, Any] = {}
        for line in reversed(stdout.splitlines()):
            if line.strip().startswith(PREVIS_MARKER):
                parsed = json.loads(line.strip()[len(PREVIS_MARKER):])
                break
    finally:
        try:
            os.unlink(script_file)
        except OSError:
            pass

    rgb_files = sorted(rgb_dir.glob("frame_*.png"))
    depth_files = sorted(depth_dir.glob("*.png"))
    normal_files = sorted(normal_dir.glob("*.exr"))

    ffmpeg_bin = find_ffmpeg_executable()
    mp4_path, scroll_path = _encode_mp4_variants(
        rgb_dir,
        previs_dir,
        fps=fps,
        frames=len(rgb_files) or frames,
        ffmpeg_bin=ffmpeg_bin,
    )

    qa = parsed.get("qa") if isinstance(parsed.get("qa"), dict) else {}
    sb_ok = _build_storyboard_sheet(
        rgb_files,
        camera_json,
        storyboard_png,
        fps=fps,
        qa=qa,
    )

    # Copy a crisp establishing/hero frame to renders/previs_hero.png for instant UI preview
    hero_rel: str | None = None
    if rgb_files:
        hero_src = rgb_files[-1] if len(rgb_files) > 10 else rgb_files[0]
        hero_dst = project_dir / "renders" / "previs_hero.png"
        hero_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(hero_src, hero_dst)
        hero_rel = "renders/previs_hero.png"

    # Write Web-Scroll manifest (all-intra MP4 + PNG frame sequence index for scroll-driven websites)
    web_manifest_payload = {
        "format": "prism_web_scroll_v1",
        "fps": fps,
        "frame_count": len(rgb_files),
        "duration_seconds": round(len(rgb_files) / float(max(1, fps)), 3),
        "resolution": parsed.get("resolution") or [cfg["width"], cfg["height"]],
        "all_intra_mp4": "previs/previs_web_scroll.mp4" if scroll_path else None,
        "standard_mp4": "previs/previs.mp4" if mp4_path else None,
        "camera_json": "previs/camera_trajectory.json" if camera_json.is_file() else None,
        "storyboard_png": "previs/storyboard.png" if sb_ok else None,
        "rgb_pattern": "previs/rgb/frame_{:04d}.png",
        "depth_pattern": "previs/depth/depth_{:04d}.png",
        "normal_pattern": "previs/normal/normal_{:04d}.exr",
        "depth_range_m": parsed.get("depth_range_m"),
        "qa": qa,
    }
    web_scroll_manifest.write_text(json.dumps(web_manifest_payload, indent=2), encoding="utf-8")

    return {
        "ok": True,
        "duration_s": round(len(rgb_files) / float(max(1, fps)), 3),
        "fps": fps,
        "frames": len(rgb_files),
        "resolution": parsed.get("resolution") or [cfg["width"], cfg["height"]],
        "rgb_count": len(rgb_files),
        "depth_count": len(depth_files),
        "normal_count": len(normal_files),
        "video_mp4": "previs/previs.mp4" if mp4_path else None,
        "web_scroll_mp4": "previs/previs_web_scroll.mp4" if scroll_path else None,
        "web_scroll_manifest": "previs/web_scroll_manifest.json",
        "camera_json": "previs/camera_trajectory.json" if camera_json.is_file() else None,
        "storyboard_png": "previs/storyboard.png" if sb_ok else None,
        "rgb_dir": "previs/rgb",
        "depth_dir": "previs/depth",
        "normal_dir": "previs/normal",
        "hero_preview": hero_rel,
        "depth_range_m": parsed.get("depth_range_m"),
        "qa": qa,
    }
