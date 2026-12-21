"""Headless Blender 5.x/4.x Engine with persistent `Scene.blend`, `wir_*` helpers & Visual Review.

Runs cleanly WITHOUT needing Blender open or an external TCP add-on (complements Prism's
live Blender MCP bridge on port 9876):
  - Auto-discovers installed Blender (`PRISM_BLENDER`, PATH, Program Files, `D:\\programms\\Blender\\blender.exe`).
  - Maintains persistent `Scene.blend` per session/project.
  - Injects the full `wir_*` helper library (`wir_material`, `wir_box`, `wir_cylinder`,
    `wir_tube`, `wir_light`, `wir_world`, `wir_camera`, `wir_orbit`, `wir_assembly_motion`).
  - Automatically renders a framed PNG preview (inline data URL for Chat UI) and exposes a
    Visual Review prompt builder (up to 3 self-correction passes with a vision LLM).
"""

from __future__ import annotations

import base64
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from .paths import prism_local_dir

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DEFAULT_MCP_HOST = "127.0.0.1"
DEFAULT_MCP_PORT = 9876
_JSON_MARKER = "__PRISM_BLENDER_JSON__:"
_VERSION_RE = re.compile(r"Blender\s+(\d+\.\d+(?:\.\d+)?)", re.IGNORECASE)
_FENCE_RE = re.compile(r"^\s*```(?:python|py)?\s*\r?\n(.*?)\r?\n```\s*$", re.DOTALL | re.IGNORECASE)
_LOCK = threading.RLock()

# Self-contained zero-setup loopback Blender MCP server script injected automatically
# when Prism opens Blender on ANY PC (Windows, macOS, Linux) — no third-party add-on required!
PRISM_BLENDER_MCP_BRIDGE_SOURCE = r"""
import bpy
import io
import json
import os
import queue
import socket
import threading
import traceback
from contextlib import redirect_stdout
from mathutils import Vector

_HOST = os.environ.get("PRISM_BLENDER_MCP_HOST", "127.0.0.1")
_PORT = int(os.environ.get("PRISM_BLENDER_MCP_PORT", "9876"))
_REQ_Q = queue.Queue()

def _scene_summary():
    sc = bpy.context.scene
    objs = []
    for o in bpy.data.objects:
        objs.append({
            "name": o.name,
            "type": o.type,
            "location": [round(float(x), 3) for x in o.location],
            "dimensions": [round(float(x), 3) for x in o.dimensions],
            "materials": [m.name for m in getattr(o.data, "materials", []) if m],
        })
    return {
        "name": sc.name,
        "blender_version": bpy.app.version_string,
        "render_engine": sc.render.engine,
        "object_count": len(objs),
        "objects": objs[:80],
        "materials": [m.name for m in bpy.data.materials][:60],
        "cameras": [o.name for o in bpy.data.objects if o.type == "CAMERA"],
        "lights": [o.name for o in bpy.data.objects if o.type == "LIGHT"],
    }

def _handle_on_main_thread():
    try:
        while not _REQ_Q.empty():
            cmd_type, params, done_ev, box = _REQ_Q.get_nowait()
            try:
                if cmd_type == "get_scene_info":
                    box["resp"] = {"status": "success", "result": _scene_summary()}
                elif cmd_type == "execute_code":
                    code = str((params or {}).get("code") or "")
                    buf = io.StringIO()
                    ns = {"bpy": bpy, "__name__": "__prism_mcp__"}
                    with redirect_stdout(buf):
                        exec(compile(code, "<prism_mcp>", "exec"), ns, ns)
                    box["resp"] = {
                        "status": "success",
                        "result": {"executed": True, "result": buf.getvalue().strip(), "scene": _scene_summary()},
                    }
                else:
                    box["resp"] = {"status": "error", "message": f"Unsupported command: {cmd_type}"}
            except Exception as exc:
                box["resp"] = {"status": "error", "message": f"{exc}\n{traceback.format_exc()[-800:]}"}
            finally:
                done_ev.set()
    except Exception:
        pass
    return 0.05

def _client_worker(conn):
    with conn:
        conn.settimeout(5.0)
        chunks = []
        payload = None
        while True:
            try:
                data = conn.recv(65536)
            except socket.timeout:
                break
            if not data:
                break
            chunks.append(data)
            try:
                payload = json.loads(b"".join(chunks).decode("utf-8"))
                break
            except Exception:
                continue
        if not isinstance(payload, dict):
            return
        done_ev = threading.Event()
        box = {}
        _REQ_Q.put((payload.get("type"), payload.get("params") or {}, done_ev, box))
        done_ev.wait(timeout=115.0)
        resp = box.get("resp") or {"status": "error", "message": "Blender main-thread timeout"}
        try:
            conn.sendall(json.dumps(resp).encode("utf-8"))
        except Exception:
            pass

def _start_prism_mcp_server():
    if getattr(bpy, "_prism_mcp_started", False):
        return
    try:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((_HOST, _PORT))
        srv.listen(8)
    except OSError:
        return
    bpy._prism_mcp_started = True
    bpy.app.timers.register(_handle_on_main_thread, persistent=True)
    def _accept_loop():
        while True:
            try:
                conn, _ = srv.accept()
                threading.Thread(target=_client_worker, args=(conn,), daemon=True).start()
            except Exception:
                break
    threading.Thread(target=_accept_loop, daemon=True, name="prism-blender-mcp").start()

_start_prism_mcp_server()
"""

WIR_HELPERS_SOURCE = r"""
import bpy
from math import cos, radians, sin
from mathutils import Vector


def wir_material(name, rgb, roughness=0.45, metallic=0.0, transmission=0.0, emission=0.0):
    color = (*rgb, 1.0)
    material = bpy.data.materials.new(name)
    material.diffuse_color = color
    material.use_nodes = True
    shader = material.node_tree.nodes.get("Principled BSDF")
    if shader is not None:
        for channel, value in {
            "Base Color": color,
            "Roughness": roughness,
            "Metallic": metallic,
            "Transmission Weight": transmission,
            "Emission Color": color,
            "Emission Strength": emission,
        }.items():
            inp = shader.inputs.get(channel)
            if inp is not None:
                inp.default_value = value
    return material


def _wir_object(name, data, location):
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    obj.location = location
    return obj


def wir_box(name, location, size, material=None, bevel=0.015):
    a, b, c = (value / 2.0 for value in size)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(
        [(-a, -b, -c), (a, -b, -c), (a, b, -c), (-a, b, -c), (-a, -b, c), (a, -b, c), (a, b, c), (-a, b, c)],
        [],
        [(3, 2, 1, 0), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7), (4, 5, 6, 7)],
    )
    mesh.update()
    obj = _wir_object(name, mesh, location)
    if material:
        mesh.materials.append(material)
    if bevel > 0:
        mod = obj.modifiers.new("Edge radius", "BEVEL")
        mod.width = bevel
        mod.segments = 3
        obj.modifiers.new("Face normals", "WEIGHTED_NORMAL")
    return obj


def wir_cylinder(name, location, radius, depth, material=None):
    bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=radius, depth=depth, location=location)
    obj = bpy.context.active_object
    obj.name = name
    if material:
        obj.data.materials.append(material)
    mod = obj.modifiers.new("Edge radius", "BEVEL")
    mod.width = min(radius, depth) * 0.075
    mod.segments = 3
    obj.modifiers.new("Face normals", "WEIGHTED_NORMAL")
    return obj


def wir_tube(name, points, radius, material=None):
    curve = bpy.data.curves.new(name, "CURVE")
    curve.dimensions = "3D"
    curve.bevel_depth = radius
    curve.bevel_resolution = 2
    curve.use_fill_caps = True
    spline = curve.splines.new("POLY")
    spline.points.add(len(points) - 1)
    for point, position in zip(spline.points, points):
        point.co = (*position, 1.0)
    if material:
        curve.materials.append(material)
    return _wir_object(name, curve, (0.0, 0.0, 0.0))


def wir_light(name, location, target, power, size, color=(1.0, 1.0, 1.0)):
    light = bpy.data.lights.new(name, "AREA")
    light.energy, light.size, light.color = power, size, color
    obj = _wir_object(name, light, location)
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()
    return obj


def wir_world(rgb, strength=0.35):
    scene = bpy.context.scene
    scene.world = bpy.data.worlds.new("Scene environment")
    scene.world.use_nodes = True
    background = scene.world.node_tree.nodes.get("Background")
    if background is not None:
        background.inputs["Color"].default_value = (*rgb, 1.0)
        background.inputs["Strength"].default_value = strength


def wir_camera(name, poses, lens=35):
    scene = bpy.context.scene
    camera = _wir_object(name, bpy.data.cameras.new(name), (0.0, 0.0, 0.0))
    camera.data.lens = lens
    camera.rotation_mode = "QUATERNION"
    scene.camera = camera
    for frame, position, target in poses:
        camera.location = position
        camera.rotation_quaternion = (Vector(target) - camera.location).to_track_quat("-Z", "Y")
        if len(poses) > 1:
            camera.keyframe_insert(data_path="location", frame=frame)
            camera.keyframe_insert(data_path="rotation_quaternion", frame=frame)
    scene.frame_set(poses[0][0])
    return camera


def wir_orbit(name, target, radius, height, start_angle, end_angle, start_frame, end_frame, lens=35):
    steps = max(1, min(24, end_frame - start_frame))
    poses = []
    for index in range(steps + 1):
        t = index / steps
        angle = radians(start_angle + t * (end_angle - start_angle))
        position = (target[0] + radius * cos(angle), target[1] + radius * sin(angle), target[2] + height)
        poses.append((round(start_frame + t * (end_frame - start_frame)), position, target))
    return wir_camera(name, poses, lens)


def wir_assembly_motion(obj, offset, start_frame, end_frame):
    final_position = obj.location.copy()
    obj.location = final_position + Vector(offset)
    obj.keyframe_insert(data_path="location", frame=start_frame)
    obj.location = final_position
    obj.keyframe_insert(data_path="location", frame=end_frame)
"""

_SUMMARY_SNIPPET = r"""
def _prism_collect_summary():
    import json as _json
    import bpy as _bpy
    from mathutils import Vector as _Vec
    sc = _bpy.context.scene
    objs = []
    min_v = [1e9, 1e9, 1e9]
    max_v = [-1e9, -1e9, -1e9]
    has_mesh = False
    for o in _bpy.data.objects:
        objs.append({
            "name": o.name,
            "type": o.type,
            "location": [round(float(x), 3) for x in o.location],
            "dimensions": [round(float(x), 3) for x in o.dimensions],
            "materials": [m.name for m in getattr(o.data, "materials", []) if m],
        })
        if o.type in ("MESH", "CURVE", "SURFACE"):
            has_mesh = True
            for corner in o.bound_box:
                wc = o.matrix_world @ _Vec(corner)
                for i in range(3):
                    min_v[i] = min(min_v[i], float(wc[i]))
                    max_v[i] = max(max_v[i], float(wc[i]))
    bbox = {"min": [round(x, 3) for x in min_v], "max": [round(x, 3) for x in max_v]} if has_mesh else None
    return {
        "blender_version": _bpy.app.version_string,
        "render_engine": sc.render.engine,
        "object_count": len(objs),
        "objects": objs[:80],
        "materials": [m.name for m in _bpy.data.materials][:60],
        "cameras": [o.name for o in _bpy.data.objects if o.type == "CAMERA"],
        "lights": [o.name for o in _bpy.data.objects if o.type == "LIGHT"],
        "bbox": bbox,
    }
"""

_RENDER_SNIPPET = r"""
def _prism_render_preview(preview_path, width=768, height=512):
    import bpy as _bpy
    from mathutils import Vector as _Vec
    sc = _bpy.context.scene
    sc.render.image_settings.file_format = "PNG"
    sc.render.resolution_x = width
    sc.render.resolution_y = height
    sc.render.resolution_percentage = 100
    # Auto-create camera + soft light if scene has none
    if sc.camera is None:
        cams = [o for o in _bpy.data.objects if o.type == "CAMERA"]
        if cams:
            sc.camera = cams[0]
        else:
            pts = []
            for o in _bpy.data.objects:
                if o.type in ("MESH", "CURVE", "SURFACE"):
                    for c in o.bound_box:
                        pts.append(o.matrix_world @ _Vec(c))
            if pts:
                mn = _Vec((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
                mx = _Vec((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
                center = (mn + mx) * 0.5
                diag = max(2.0, (mx - mn).length)
                cam_pos = center + _Vec((diag * 0.95, -diag * 1.15, diag * 0.72))
            else:
                center = _Vec((0.0, 0.0, 0.5))
                cam_pos = _Vec((4.5, -5.5, 3.5))
            cam_data = _bpy.data.cameras.new("PrismAutoCam")
            cam_obj = _bpy.data.objects.new("PrismAutoCam", cam_data)
            _bpy.context.collection.objects.link(cam_obj)
            cam_obj.location = cam_pos
            cam_obj.rotation_euler = (center - cam_pos).to_track_quat("-Z", "Y").to_euler()
            sc.camera = cam_obj
    if not any(o.type == "LIGHT" for o in _bpy.data.objects):
        ld = _bpy.data.lights.new("PrismAutoKey", "SUN")
        ld.energy = 3.0
        lo = _bpy.data.objects.new("PrismAutoKey", ld)
        _bpy.context.collection.objects.link(lo)
        lo.rotation_euler = (0.7, 0.2, 0.6)
    # Pick fast headless-safe engine (CYCLES CPU/GPU or BLENDER_WORKBENCH)
    try:
        sc.render.engine = "CYCLES"
        sc.cycles.samples = 16
        sc.cycles.use_denoising = False
        sc.cycles.device = "CPU"
    except Exception:
        sc.render.engine = "BLENDER_WORKBENCH"
    sc.render.filepath = preview_path
    _bpy.ops.render.render(write_still=True)
"""


class BlenderStatus(BaseModel):
    available: bool
    executable: str | None = None
    version: str | None = None
    scene_path: str | None = None
    scene_exists: bool = False
    preview_path: str | None = None
    mcp_live: bool = False
    transport: str = "headless"


class BlenderRunResult(BaseModel):
    ok: bool
    scene_path: str
    preview_path: str | None = None
    preview_data_url: str | None = None
    summary: dict[str, Any] = Field(default_factory=dict)
    stdout: str = ""
    stderr: str = ""
    duration_ms: float = 0.0
    error: str | None = None
    transport: str = "headless"


def ensure_mcp_bridge_script() -> Path:
    """Write Prism's built-in loopback Blender MCP startup bridge on any PC."""
    bridge_dir = prism_local_dir() / "blender_bridge"
    bridge_dir.mkdir(parents=True, exist_ok=True)
    bridge_path = bridge_dir / "prism_mcp_bridge.py"
    try:
        if not bridge_path.is_file() or bridge_path.read_text(encoding="utf-8") != PRISM_BLENDER_MCP_BRIDGE_SOURCE:
            bridge_path.write_text(PRISM_BLENDER_MCP_BRIDGE_SOURCE, encoding="utf-8")
    except OSError:
        pass
    return bridge_path


def _mcp_endpoint() -> tuple[str, int]:
    host = (os.environ.get("PRISM_BLENDER_MCP_HOST") or DEFAULT_MCP_HOST).strip()
    if host not in ("127.0.0.1", "localhost", "::1"):
        host = DEFAULT_MCP_HOST
    try:
        port = int(os.environ.get("PRISM_BLENDER_MCP_PORT") or DEFAULT_MCP_PORT)
    except ValueError:
        port = DEFAULT_MCP_PORT
    return host, port


def _mcp_request(
    command_type: str,
    params: dict[str, Any] | None = None,
    *,
    connect_timeout: float = 0.25,
    read_timeout: float = 60.0,
) -> dict[str, Any]:
    host, port = _mcp_endpoint()
    payload = json.dumps({"type": command_type, "params": params or {}}).encode("utf-8")
    with socket.create_connection((host, port), timeout=connect_timeout) as sock:
        sock.settimeout(read_timeout)
        sock.sendall(payload)
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > 4_000_000:
                raise RuntimeError("Risposta Blender MCP troppo grande (> 4 MB).")
            try:
                parsed = json.loads(b"".join(chunks).decode("utf-8"))
                break
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
        else:
            parsed = {}
    if not isinstance(parsed, dict):
        raise RuntimeError("Risposta Blender MCP non valida.")
    if parsed.get("status") == "success":
        res = parsed.get("result")
        return res if isinstance(res, dict) else {"result": res}
    raise RuntimeError(str(parsed.get("message") or "Errore durante l'esecuzione in Blender MCP."))


def probe_live_mcp() -> bool:
    """Fast loopback probe checking if a live Blender MCP bridge is listening on port 9876."""
    try:
        _mcp_request("get_scene_info", {}, connect_timeout=0.2, read_timeout=1.5)
        return True
    except Exception:
        return False


def _windows_registry_blender_candidates() -> list[Path]:
    if os.name != "nt":
        return []
    found: list[Path] = []
    try:
        import winreg

        # 1. File association (.blend) & App Paths
        reg_queries = [
            (winreg.HKEY_CLASSES_ROOT, r"blendfile\shell\open\command", ""),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\blender.exe", ""),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\blender.exe", ""),
        ]
        for hive, subkey, val_name in reg_queries:
            try:
                with winreg.OpenKey(hive, subkey) as key:
                    raw, _ = winreg.QueryValueEx(key, val_name)
                    if isinstance(raw, str):
                        m = re.search(r'"([^"]*blender\.exe)"|(\S*blender\.exe)', raw, re.IGNORECASE)
                        if m:
                            found.append(Path(m.group(1) or m.group(2)))
            except OSError:
                continue

        # 2. Installed programs (Uninstall keys) — catches custom install drives on any Windows PC
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for root_key in (
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
                r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
            ):
                try:
                    with winreg.OpenKey(hive, root_key) as uk:
                        count = winreg.QueryInfoKey(uk)[0]
                        for i in range(min(count, 500)):
                            try:
                                sub_name = winreg.EnumKey(uk, i)
                                with winreg.OpenKey(uk, sub_name) as item:
                                    disp = ""
                                    try:
                                        disp = str(winreg.QueryValueEx(item, "DisplayName")[0] or "")
                                    except OSError:
                                        pass
                                    if "blender" not in disp.lower():
                                        continue
                                    for field in ("InstallLocation", "DisplayIcon"):
                                        try:
                                            val = str(winreg.QueryValueEx(item, field)[0] or "").strip().strip('"')
                                        except OSError:
                                            continue
                                        if not val:
                                            continue
                                        p = Path(val.split(",")[0].strip())
                                        if p.is_dir():
                                            found.append(p / "blender.exe")
                                        elif p.name.lower() == "blender.exe":
                                            found.append(p)
                            except OSError:
                                continue
                except OSError:
                    continue
    except Exception:
        pass
    return found


def find_blender_executable() -> Path | None:
    """Universal cross-platform Blender discovery (Windows, macOS Apple Silicon, Linux) on ANY PC."""
    for env_key in ("PRISM_BLENDER", "WILLITRUN_BLENDER"):
        val = os.environ.get(env_key)
        if val:
            p = Path(val).expanduser()
            if p.is_file():
                return p.resolve()

    which = shutil.which("blender")
    if which:
        return Path(which).resolve()

    exe_name = "blender.exe" if os.name == "nt" else "blender"
    bundled_candidates = [
        prism_local_dir() / "runtimes" / "studio3d" / "blender" / exe_name,
        prism_local_dir() / "blender" / exe_name,
    ]
    res_dir = os.environ.get("PRISM_RESOURCE_DIR")
    if res_dir:
        bundled_candidates.append(Path(res_dir) / "blender" / exe_name)
    for cand in bundled_candidates:
        if cand.is_file():
            return cand.resolve()

    sys_name = platform.system()
    if os.name == "nt":
        for base_env in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"), os.environ.get("LOCALAPPDATA")):
            if not base_env:
                continue
            base = Path(base_env)
            for root in (base / "Blender Foundation", base / "Programs" / "Blender Foundation"):
                if root.is_dir():
                    matches = sorted(root.glob("*/blender.exe"), reverse=True)
                    if matches:
                        return matches[0].resolve()
        # Registry + Scoop + Steam + Chocolatey + WindowsApps (works on ANY Windows PC)
        extra_win: list[Path] = [
            *_windows_registry_blender_candidates(),
            Path.home() / "scoop" / "apps" / "blender" / "current" / "blender.exe",
            Path(os.environ.get("PROGRAMFILES(X86)") or r"C:\Program Files (x86)") / "Steam" / "steamapps" / "common" / "Blender" / "blender.exe",
            Path(os.environ.get("LOCALAPPDATA") or "") / "Microsoft" / "WindowsApps" / "blender.exe",
            Path(r"C:\ProgramData\chocolatey\bin\blender.exe"),
            Path(r"D:\programms\Blender\blender.exe"),
            Path(r"C:\Blender\blender.exe"),
        ]
        for cand in extra_win:
            try:
                if cand.is_file():
                    return cand.resolve()
            except OSError:
                continue
    elif sys_name == "Darwin":
        mac_candidates: list[Path] = [
            Path("/Applications/Blender.app/Contents/MacOS/Blender"),
            Path.home() / "Applications" / "Blender.app" / "Contents" / "MacOS" / "Blender",
            Path("/opt/homebrew/bin/blender"),
            Path("/usr/local/bin/blender"),
        ]
        for app_root in (Path("/Applications"), Path.home() / "Applications"):
            if app_root.is_dir():
                mac_candidates.extend(sorted(app_root.glob("Blender*.app/Contents/MacOS/Blender"), reverse=True))
        for cand in mac_candidates:
            if cand.is_file():
                return cand.resolve()
    else:
        for cand in (
            Path("/usr/bin/blender"),
            Path("/usr/local/bin/blender"),
            Path("/snap/bin/blender"),
            Path.home() / ".local" / "bin" / "blender",
        ):
            if cand.is_file():
                return cand.resolve()
    return None


@lru_cache(maxsize=4)
def _probe_version(exe_str: str, mtime_ns: int) -> str | None:
    del mtime_ns
    try:
        proc = subprocess.run(
            [exe_str, "--version"],
            capture_output=True,
            text=True,
            timeout=6.0,
            creationflags=NO_WINDOW,
            stdin=subprocess.DEVNULL,
            check=False,
        )
        m = _VERSION_RE.search(proc.stdout or "")
        return m.group(1) if m else None
    except Exception:
        return None


def blender_version(exe: Path | None) -> str | None:
    if exe is None or not exe.is_file():
        return None
    try:
        return _probe_version(str(exe), exe.stat().st_mtime_ns)
    except OSError:
        return None


def _scene_dir(session_id: str, workspace: Path | None = None) -> Path:
    if workspace is not None and workspace.is_dir():
        d = workspace.resolve() / ".prism_blender"
    else:
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", session_id or "default")[:48]
        d = prism_local_dir() / "blender_scenes" / safe
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_status(session_id: str = "default", workspace: Path | None = None) -> BlenderStatus:
    exe = find_blender_executable()
    sdir = _scene_dir(session_id, workspace)
    scene = sdir / "Scene.blend"
    preview = sdir / "preview.png"
    live = probe_live_mcp()
    return BlenderStatus(
        available=exe is not None or live,
        executable=str(exe) if exe else None,
        version=blender_version(exe),
        scene_path=str(scene),
        scene_exists=scene.is_file(),
        preview_path=str(preview) if preview.is_file() else None,
        mcp_live=live,
        transport="live" if live else "headless",
    )


def _strip_fences(code: str) -> str:
    m = _FENCE_RE.match(code.strip())
    return m.group(1) if m else code


def _run_blender_script(
    exe: Path,
    scene: Path,
    script_body: str,
    *,
    cwd: Path,
    timeout_s: float = 180.0,
) -> tuple[int, str, str, dict[str, Any]]:
    with tempfile.NamedTemporaryFile("w", suffix=".py", encoding="utf-8", delete=False) as tf:
        tf.write(script_body)
        script_path = Path(tf.name)
    try:
        cmd = [str(exe), "--background", "--python-exit-code", "1"]
        if scene.is_file():
            cmd.append(str(scene))
        else:
            cmd.append("--factory-startup")
        cmd.extend(["--python", str(script_path)])
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            creationflags=NO_WINDOW,
            stdin=subprocess.DEVNULL,
            check=False,
        )
        summary: dict[str, Any] = {}
        for line in (proc.stdout or "").splitlines():
            if line.startswith(_JSON_MARKER):
                try:
                    summary = json.loads(line[len(_JSON_MARKER) :])
                except Exception:
                    pass
        return proc.returncode, proc.stdout or "", proc.stderr or "", summary
    finally:
        script_path.unlink(missing_ok=True)


def scene_info(session_id: str = "default", workspace: Path | None = None, *, prefer_live: bool = True) -> BlenderRunResult:
    t0 = time.perf_counter()
    sdir = _scene_dir(session_id, workspace)
    scene = sdir / "Scene.blend"
    preview = sdir / "preview.png"

    if prefer_live:
        try:
            live_summary = _mcp_request("get_scene_info", {}, connect_timeout=0.25, read_timeout=3.0)
            return BlenderRunResult(
                ok=True,
                scene_path=str(scene),
                preview_path=str(preview) if preview.is_file() else None,
                summary=live_summary,
                duration_ms=round((time.perf_counter() - t0) * 1000, 1),
                transport="live",
            )
        except Exception:
            pass

    exe = find_blender_executable()
    if exe is None:
        return BlenderRunResult(ok=False, scene_path=str(scene), error="Blender non trovato su questo PC.")

    script = (
        "import json, bpy\n"
        + _SUMMARY_SNIPPET
        + f"\nprint({_JSON_MARKER!r} + json.dumps(_prism_collect_summary()))\n"
    )
    with _LOCK:
        rc, out, err, summary = _run_blender_script(exe, scene, script, cwd=workspace or sdir, timeout_s=45.0)
    return BlenderRunResult(
        ok=rc == 0,
        scene_path=str(scene),
        preview_path=str(preview) if preview.is_file() else None,
        summary=summary,
        stdout=out[-3000:],
        stderr=err[-2000:],
        duration_ms=round((time.perf_counter() - t0) * 1000, 1),
        error=None if rc == 0 else (err[-500:] or f"Blender exit {rc}"),
        transport="headless",
    )


def execute_scene(
    code: str,
    *,
    session_id: str = "default",
    workspace: Path | None = None,
    render_preview: bool = True,
    reset_scene: bool = False,
    width: int = 768,
    height: int = 512,
    timeout_s: float = 180.0,
    prefer_live: bool = True,
) -> BlenderRunResult:
    """Execute Blender bpy code with `wir_*` helpers: auto-bridges Live MCP (:9876) if open, else Headless `Scene.blend`."""
    t0 = time.perf_counter()
    sdir = _scene_dir(session_id, workspace)
    scene = sdir / "Scene.blend"
    preview = sdir / "preview.png"

    user_code = _strip_fences(code).strip()
    if not user_code:
        return BlenderRunResult(ok=False, scene_path=str(scene), error="Script Blender vuoto.")

    if prefer_live:
        try:
            live_code = WIR_HELPERS_SOURCE + "\n" + user_code
            live_res = _mcp_request(
                "execute_code",
                {"code": live_code},
                connect_timeout=0.25,
                read_timeout=min(timeout_s, 115.0),
            )
            if live_res.get("executed") is not False:
                summary = live_res.get("scene") if isinstance(live_res.get("scene"), dict) else {}
                if not summary:
                    try:
                        summary = _mcp_request("get_scene_info", {}, connect_timeout=0.25, read_timeout=3.0)
                    except Exception:
                        summary = {}
                return BlenderRunResult(
                    ok=True,
                    scene_path=str(scene),
                    preview_path=str(preview) if preview.is_file() else None,
                    summary=summary,
                    stdout=str(live_res.get("result") or "")[:3000],
                    duration_ms=round((time.perf_counter() - t0) * 1000, 1),
                    transport="live",
                )
        except Exception:
            pass

    exe = find_blender_executable()
    if exe is None:
        return BlenderRunResult(ok=False, scene_path=str(scene), error="Blender non trovato su questo PC.")

    if reset_scene and scene.is_file():
        scene.unlink(missing_ok=True)

    clear_default = ""
    if not scene.is_file():
        clear_default = (
            "for _o in list(bpy.data.objects):\n"
            "    bpy.data.objects.remove(_o, do_unlink=True)\n"
        )

    render_call = (
        f"_prism_render_preview({str(preview)!r}, width={int(width)}, height={int(height)})\n"
        if render_preview
        else ""
    )

    full_script = (
        "import json, bpy\n"
        + WIR_HELPERS_SOURCE
        + "\n"
        + clear_default
        + "\n# --- USER / MODEL SCRIPT ---\n"
        + user_code
        + "\n# --- SAVE & SUMMARY ---\n"
        + _SUMMARY_SNIPPET
        + "\n"
        + _RENDER_SNIPPET
        + f"\nbpy.ops.wm.save_as_mainfile(filepath={str(scene)!r})\n"
        + render_call
        + f"print({_JSON_MARKER!r} + json.dumps(_prism_collect_summary()))\n"
    )

    with _LOCK:
        rc, out, err, summary = _run_blender_script(exe, scene, full_script, cwd=workspace or sdir, timeout_s=timeout_s)

    data_url: str | None = None
    if rc == 0 and render_preview and preview.is_file():
        try:
            b64 = base64.b64encode(preview.read_bytes()).decode("ascii")
            data_url = f"data:image/png;base64,{b64}"
        except OSError:
            data_url = None

    return BlenderRunResult(
        ok=rc == 0,
        scene_path=str(scene),
        preview_path=str(preview) if preview.is_file() else None,
        preview_data_url=data_url,
        summary=summary,
        stdout=out[-3000:],
        stderr=err[-2000:],
        duration_ms=round((time.perf_counter() - t0) * 1000, 1),
        error=None if rc == 0 else (err[-600:] or out[-600:] or f"Blender exit {rc}"),
        transport="headless",
    )


def open_scene_in_blender(session_id: str = "default", workspace: Path | None = None) -> dict[str, Any]:
    exe = find_blender_executable()
    if exe is None:
        return {"ok": False, "error": "Blender non trovato su questo PC."}
    sdir = _scene_dir(session_id, workspace)
    scene = sdir / "Scene.blend"
    bridge = ensure_mcp_bridge_script()
    cmd = [str(exe)]
    if scene.is_file():
        cmd.append(str(scene))
    if bridge.is_file() and not probe_live_mcp():
        cmd.extend(["--python", str(bridge)])
    subprocess.Popen(cmd, cwd=str(workspace or sdir), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"ok": True, "scene_path": str(scene), "executable": str(exe), "mcp_bridge": str(bridge)}


VISUAL_REVIEW_SYSTEM_PROMPT = (
    "Sei un Direttore Artistico 3D esperto in Blender 5.x. Ispeziona l'immagine renderizzata della scena "
    "rispetto alla richiesta dell'utente. Verifica proporzioni, oggetti fluttuanti o compenetrati, materiali, "
    "inquadratura e illuminazione. Se la scena e gia fedele e pulita rispondi con `APPROVATA:` seguito da una "
    "breve nota. Altrimenti elenca i difetti concreti e fornisci lo script Python `bpy` (usando `wir_*` helpers) "
    "che corregge la scena preservando gli oggetti gia buoni."
)
