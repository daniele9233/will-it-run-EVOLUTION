"""Pure-Rust SolidCraft Parametric B-Rep CAD Adapter (`tangency-labs/solidcraft`, MIT/Apache-2.0).

Integrates `solidcraft-cli` into Kikkoderiso Prism Studio 3D (Milestone 2):
  - **0 GiB VRAM deterministic CPU kernel:** runs cleanly even while a local LLM stays warm in VRAM.
  - **Cross-platform discovery (Windows + macOS Apple Silicon + Linux):** resolves `PRISM_SOLIDCRAFT_BIN`,
    `PATH`, `app_local_data_dir()/runtimes/studio3d/solidcraft/`, Tauri resources, and standard OS paths.
  - **Dual protocol support:** headless CLI (`solidcraft-cli run <script.json> --out ...`) and stdio
    JSON-RPC 2.0 MCP server (`solidcraft-cli mcp` -> `batch` / `measure` / `export`).
  - **Strict command allowlist validation** before execution (blocks unauthorized file I/O or path escapes).
  - **Canonical Interchange & Blender 5.3 Look-Dev Handoff:** exports Y-up meters `.glb` + `.step` + `.stl`
    and generates zero-double-rotation Blender 5.3 `import_scene.gltf` look-dev handoff scripts.
"""

from __future__ import annotations

import json
import math
import os
import platform
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from .paths import prism_local_dir, redact_text

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SOLIDCRAFT_PROTOCOL_VERSION = "2025-06-18"
MAX_SOLIDCRAFT_COMMANDS = 160

SolidCraftTransport = Literal["auto", "cli", "mcp"]

_ALLOWED_COMMAND_PREFIXES: tuple[str, ...] = (
    "sketch.",
    "solid.",
    "body.",
    "feature.",
    "assembly.",
    "plane.",
    "axis.",
    "param.",
    "transform.",
    "material.",
    "appearance.",
    "pattern.",
    "measure.",
    "inspect.",
    "design.",
)
_FORBIDDEN_COMMAND_PREFIXES: tuple[str, ...] = (
    "file.",
    "export.",
    "import.",
    "system.",
    "shell.",
    "exec.",
    "network.",
    "http.",
)
_CMD_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")


class SolidCraftSafetyError(ValueError):
    """Raised when a SolidCraft command batch fails security/schema validation."""


# ---------------------------------------------------------------------------
# Cross-Platform Binary Discovery & Capability Reporting
# ---------------------------------------------------------------------------

def _exe_names() -> tuple[str, ...]:
    if os.name == "nt":
        return ("solidcraft-cli.exe", "solidcraft.exe")
    return ("solidcraft-cli", "solidcraft")


def _candidate_paths() -> list[Path]:
    names = _exe_names()
    roots: list[Path] = [
        prism_local_dir() / "runtimes" / "studio3d" / "solidcraft",
        prism_local_dir() / "tools" / "solidcraft",
    ]
    res_dir = (os.environ.get("PRISM_RESOURCE_DIR") or "").strip()
    if res_dir:
        roots.append(Path(res_dir).expanduser() / "tools" / "solidcraft")
        roots.append(Path(res_dir).expanduser() / "runtimes" / "studio3d" / "solidcraft")

    out: list[Path] = []
    for root in roots:
        for name in names:
            out.append(root / name)

    out.append(Path.home() / ".cargo" / "bin" / names[0])
    out.append(Path.home() / ".local" / "bin" / names[0])

    system = platform.system()
    if system == "Windows":
        program_files = Path(os.environ.get("ProgramFiles") or r"C:\Program Files")
        local_app = Path(os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local"))
        out.extend([
            program_files / "SolidCraft" / "solidcraft-cli.exe",
            local_app / "Programs" / "SolidCraft" / "solidcraft-cli.exe",
        ])
    elif system == "Darwin":
        out.extend([
            Path("/Applications/SolidCraft.app/Contents/MacOS/solidcraft-cli"),
            Path.home() / "Applications/SolidCraft.app/Contents/MacOS/solidcraft-cli",
            Path("/opt/homebrew/bin/solidcraft-cli"),
            Path("/usr/local/bin/solidcraft-cli"),
        ])
    else:
        out.extend([
            Path("/usr/local/bin/solidcraft-cli"),
            Path("/usr/bin/solidcraft-cli"),
        ])
    return out


def find_solidcraft_binary() -> Path | None:
    """Locate `solidcraft-cli` across Windows, macOS Apple Silicon, and Linux."""
    env_bin = (os.environ.get("PRISM_SOLIDCRAFT_BIN") or "").strip()
    if env_bin:
        p = Path(env_bin).expanduser()
        if p.is_file():
            return p.resolve()

    for name in ("solidcraft-cli", "solidcraft"):
        found = shutil.which(name)
        if found:
            return Path(found).resolve()

    for cand in _candidate_paths():
        if cand.is_file():
            return cand.resolve()
    return None


@lru_cache(maxsize=4)
def _probe_version(binary_str: str, mtime_ns: int) -> str | None:
    del mtime_ns
    cmd = _launch_argv(Path(binary_str), ["--version"])
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=6,
            creationflags=NO_WINDOW if os.name == "nt" else 0,
            check=False,
        )
        out = (proc.stdout or proc.stderr or "").strip()
        return out.splitlines()[0].strip() if out else None
    except Exception:
        return None


def solidcraft_version(binary: Path | None = None) -> str | None:
    exe = binary or find_solidcraft_binary()
    if exe is None or not exe.is_file():
        return None
    try:
        return _probe_version(str(exe), exe.stat().st_mtime_ns)
    except OSError:
        return None


def clear_solidcraft_cache() -> None:
    _probe_version.cache_clear()


def _launch_argv(binary: Path, args: list[str]) -> list[str]:
    """Allow executing either native binaries or Python test shims cleanly on Windows/POSIX."""
    if binary.suffix.lower() == ".py":
        import sys
        return [sys.executable, str(binary), *args]
    return [str(binary), *args]


def _kill_process_tree(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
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


def get_solidcraft_status() -> dict[str, Any]:
    exe = find_solidcraft_binary()
    ver = solidcraft_version(exe) if exe else None
    install_dir = prism_local_dir() / "runtimes" / "studio3d" / "solidcraft"
    return {
        "available": exe is not None,
        "binary_path": str(exe) if exe else None,
        "version": ver,
        "install_dir": str(install_dir),
        "license": "MIT / Apache-2.0",
        "vram_gb": 0.0,
        "formats": ["glb", "step", "stl", "3mf", "dxf", "obj"],
    }


# ---------------------------------------------------------------------------
# Strict Command Batch Validation (Security Gate)
# ---------------------------------------------------------------------------

def _validate_param_value(val: Any, *, depth: int = 0) -> None:
    if depth > 6:
        raise SolidCraftSafetyError("Parametri SolidCraft troppo annidati.")
    if val is None or isinstance(val, (bool, str)):
        if isinstance(val, str) and len(val) > 512:
            raise SolidCraftSafetyError("Parametro stringa SolidCraft troppo lungo.")
        return
    if isinstance(val, (int, float)):
        if not math.isfinite(float(val)):
            raise SolidCraftSafetyError("Parametro numerico non finito (NaN/Inf) nel comando SolidCraft.")
        return
    if isinstance(val, list):
        if len(val) > 256:
            raise SolidCraftSafetyError("Lista parametri SolidCraft troppo lunga.")
        for item in val:
            _validate_param_value(item, depth=depth + 1)
        return
    if isinstance(val, dict):
        if len(val) > 64:
            raise SolidCraftSafetyError("Oggetto parametri SolidCraft troppo grande.")
        for k, v in val.items():
            if not isinstance(k, str) or len(k) > 64:
                raise SolidCraftSafetyError("Chiave parametro SolidCraft non valida.")
            _validate_param_value(v, depth=depth + 1)
        return
    raise SolidCraftSafetyError(f"Tipo parametro SolidCraft non supportato: {type(val).__name__}")


def validate_solidcraft_commands(commands: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate a SolidCraft command sequence before running it against `solidcraft-cli`."""
    if not isinstance(commands, list) or not commands:
        raise SolidCraftSafetyError("La lista dei comandi SolidCraft è vuota.")
    if len(commands) > MAX_SOLIDCRAFT_COMMANDS:
        raise SolidCraftSafetyError(f"Troppi comandi SolidCraft (max {MAX_SOLIDCRAFT_COMMANDS}).")

    cleaned: list[dict[str, Any]] = []
    for idx, entry in enumerate(commands):
        if not isinstance(entry, dict):
            raise SolidCraftSafetyError(f"Comando SolidCraft #{idx + 1} non è un oggetto JSON.")
        cmd_name = str(entry.get("command") or "").strip()
        if not _CMD_NAME_RE.fullmatch(cmd_name):
            raise SolidCraftSafetyError(f"Nome comando SolidCraft non valido al passo #{idx + 1}: '{cmd_name}'.")
        if any(cmd_name.startswith(bad) for bad in _FORBIDDEN_COMMAND_PREFIXES):
            raise SolidCraftSafetyError(
                f"Comando di I/O o sistema non consentito nei comandi utente: '{cmd_name}' (gli export sono gestiti da Prism)."
            )
        if not any(cmd_name.startswith(ok) for ok in _ALLOWED_COMMAND_PREFIXES):
            raise SolidCraftSafetyError(f"Prefisso comando SolidCraft non consentito: '{cmd_name}'.")
        params = entry.get("params", {})
        if not isinstance(params, dict):
            raise SolidCraftSafetyError(f"I parametri del comando '{cmd_name}' devono essere un oggetto JSON.")
        _validate_param_value(params)
        cleaned.append({"command": cmd_name, "params": params})
    return cleaned


# ---------------------------------------------------------------------------
# Deterministic Parametric Blueprints (Zero-LLM, 0 VRAM)
# ---------------------------------------------------------------------------

def _cad_archetype(prompt: str) -> Literal["cylindrical", "bracket", "enclosure"]:
    low = (prompt or "").lower()
    if any(k in low for k in ("cilindr", "cylinder", "flang", "ingran", "gear", "manopol", "knob", "tubo", "pipe", "ruot", "wheel", "lente", "lens", "vaso", "bottigl", "tazza", "cup")):
        return "cylindrical"
    if any(k in low for k in ("staffa", "bracket", "support", "mount", "giunt", "joint", "cernier", "hinge", "morsa", "clamp", "angolo", "corner")):
        return "bracket"
    return "enclosure"


def build_solidcraft_cad_steps(
    prompt: str,
    *,
    style: str = "cad",
    skill_id: str = "cad-engineering",
) -> list[dict[str, Any]]:
    """Build two incremental parametric SolidCraft B-Rep command steps (base solid -> machined features)."""
    del skill_id
    kind = _cad_archetype(prompt)
    accent_color = [0.12, 0.56, 0.82] if style == "cad" else [0.76, 0.52, 0.24]

    if kind == "cylindrical":
        base_cmds = [
            {"command": "sketch.create", "params": {"plane": "XY"}},
            {"command": "sketch.circle.center_radius", "params": {"center": [0, 0], "radius": 48}},
            {"command": "sketch.finish", "params": {}},
            {"command": "solid.extrude", "params": {"distance": 14}},
            {"command": "sketch.create", "params": {"plane": "XY", "offset": 14}},
            {"command": "sketch.circle.center_radius", "params": {"center": [0, 0], "radius": 30}},
            {"command": "sketch.finish", "params": {}},
            {"command": "solid.extrude", "params": {"distance": 42, "operation": "join"}},
        ]
        detail_cmds = [
            {"command": "sketch.create", "params": {"plane": "XY", "offset": 56}},
            {"command": "sketch.circle.center_radius", "params": {"center": [0, 0], "radius": 16}},
            {"command": "sketch.finish", "params": {}},
            {"command": "solid.extrude", "params": {"distance": -56, "operation": "cut"}},
            {"command": "sketch.create", "params": {"plane": "XY", "offset": 14}},
            {"command": "sketch.circle.center_radius", "params": {"center": [39, 0], "radius": 4}},
            {"command": "sketch.circle.center_radius", "params": {"center": [-39, 0], "radius": 4}},
            {"command": "sketch.circle.center_radius", "params": {"center": [0, 39], "radius": 4}},
            {"command": "sketch.circle.center_radius", "params": {"center": [0, -39], "radius": 4}},
            {"command": "sketch.finish", "params": {}},
            {"command": "solid.extrude", "params": {"distance": -14, "operation": "cut"}},
            {"command": "solid.fillet", "params": {"radius": 2.5}},
            {"command": "solid.chamfer", "params": {"distance": 1.2}},
            {"command": "material.set", "params": {"color": [0.74, 0.77, 0.81], "metallic": 0.82, "roughness": 0.24}},
        ]
    elif kind == "bracket":
        base_cmds = [
            {"command": "sketch.create", "params": {"plane": "XY"}},
            {"command": "sketch.rectangle.two_point", "params": {"p0": [-55, -35], "p1": [55, 35]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "solid.extrude", "params": {"distance": 12}},
            {"command": "sketch.create", "params": {"plane": "XY", "offset": 12}},
            {"command": "sketch.rectangle.two_point", "params": {"p0": [-55, -35], "p1": [-39, 35]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "solid.extrude", "params": {"distance": 68, "operation": "join"}},
        ]
        detail_cmds = [
            {"command": "sketch.create", "params": {"plane": "XY", "offset": 12}},
            {"command": "sketch.circle.center_radius", "params": {"center": [24, -18], "radius": 5}},
            {"command": "sketch.circle.center_radius", "params": {"center": [24, 18], "radius": 5}},
            {"command": "sketch.finish", "params": {}},
            {"command": "solid.extrude", "params": {"distance": -12, "operation": "cut"}},
            {"command": "solid.fillet", "params": {"radius": 4.0}},
            {"command": "solid.chamfer", "params": {"distance": 1.5}},
            {"command": "material.set", "params": {"color": [0.68, 0.71, 0.75], "metallic": 0.85, "roughness": 0.26}},
        ]
    else:
        base_cmds = [
            {"command": "sketch.create", "params": {"plane": "XY"}},
            {"command": "sketch.rectangle.two_point", "params": {"p0": [-70, -45], "p1": [70, 45]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "solid.extrude", "params": {"distance": 14}},
            {"command": "sketch.create", "params": {"plane": "XY", "offset": 14}},
            {"command": "sketch.rectangle.two_point", "params": {"p0": [-60, -36], "p1": [60, 36]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "solid.extrude", "params": {"distance": 54, "operation": "join"}},
        ]
        detail_cmds = [
            {"command": "sketch.create", "params": {"plane": "XZ", "offset": -36}},
            {"command": "sketch.circle.center_radius", "params": {"center": [0, 41], "radius": 18}},
            {"command": "sketch.finish", "params": {}},
            {"command": "solid.extrude", "params": {"distance": -12, "operation": "cut"}},
            {"command": "sketch.create", "params": {"plane": "XY", "offset": 68}},
            {"command": "sketch.rectangle.two_point", "params": {"p0": [-42, -22], "p1": [42, 22]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "solid.extrude", "params": {"distance": -6, "operation": "cut"}},
            {"command": "solid.fillet", "params": {"radius": 3.5}},
            {"command": "solid.chamfer", "params": {"distance": 1.2}},
            {"command": "material.set", "params": {"color": accent_color, "metallic": 0.78, "roughness": 0.22}},
        ]

    validate_solidcraft_commands(base_cmds)
    validate_solidcraft_commands(detail_cmds)
    return [
        {
            "id": "cad_base",
            "kind": "solidcraft",
            "title": "CAD B-Rep Base",
            "description": "Sketch parametrici e solidi B-Rep primari in SolidCraft (0 VRAM).",
            "commands": base_cmds,
            "code": json.dumps({"commands": base_cmds}, indent=2),
        },
        {
            "id": "cad_features",
            "kind": "solidcraft",
            "title": "Lavorazioni, Raccordi & STEP/STL",
            "description": "Fori, tasche, fillet/chamfer esatti ed export GLB + STEP + STL.",
            "commands": detail_cmds,
            "code": json.dumps({"commands": detail_cmds}, indent=2),
        },
    ]


def build_blender_cad_handoff_steps(
    *,
    cad_glb_rel_path: str,
    style: str = "cad",
) -> list[dict[str, Any]]:
    """Build Blender 5.3 Look-Dev handoff steps that import SolidCraft Y-up GLB without manual 90° rotation."""
    pal_map = {
        "cycles": {"primary": (0.70, 0.68, 0.64), "roughness": 0.30, "metallic": 0.65, "world": (0.05, 0.055, 0.065)},
        "animation": {"primary": (0.28, 0.58, 0.78), "roughness": 0.38, "metallic": 0.15, "world": (0.06, 0.08, 0.12)},
        "anime": {"primary": (0.86, 0.38, 0.52), "roughness": 0.68, "metallic": 0.05, "world": (0.08, 0.07, 0.14)},
        "low-poly": {"primary": (0.45, 0.68, 0.46), "roughness": 0.58, "metallic": 0.10, "world": (0.05, 0.06, 0.07)},
        "cad": {"primary": (0.74, 0.77, 0.81), "roughness": 0.22, "metallic": 0.84, "world": (0.07, 0.075, 0.085)},
    }
    pal = pal_map.get(style, pal_map["cad"])

    # Note: `__studio_cad_glb_path` is resolved at runtime from the project workspace by Studio3DOrchestrator!
    step3_code = f"""
# Handoff SolidCraft B-Rep (.glb Y-up meters) -> Blender 5.3 (Z-up meters handled natively by glTF importer!)
studio_clear_scene()
bpy.ops.import_scene.gltf(filepath=__studio_cad_glb_path)

imported_meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
for obj in imported_meshes:
    studio_link(obj)
    studio_smooth(obj, {str(style != "low-poly")})

# Normalize CAD part onto Z=0 centered in X/Y without changing scale or applying extra manual rotation
if imported_meshes:
    min_x = min_y = min_z = 1e9
    max_x = max_y = max_z = -1e9
    for obj in imported_meshes:
        for corner in obj.bound_box:
            wc = obj.matrix_world @ Vector(corner)
            min_x, max_x = min(min_x, wc.x), max(max_x, wc.x)
            min_y, max_y = min(min_y, wc.y), max(max_y, wc.y)
            min_z, max_z = min(min_z, wc.z), max(max_z, wc.z)
    cx = (min_x + max_x) * 0.5
    cy = (min_y + max_y) * 0.5
    roots = [obj for obj in bpy.context.scene.objects if obj.parent is None]
    for root in roots:
        root.location.x -= cx
        root.location.y -= cy
        root.location.z -= min_z

mat_metal = studio_material(
    "CAD_Machined_Primary", {pal['primary']},
    roughness={pal['roughness']}, metallic={pal['metallic']},
    coat={0.30 if style == 'cad' else 0.08},
)
for obj in imported_meshes:
    if len(obj.data.materials) == 0:
        studio_assign_material(obj, mat_metal)
"""

    step4_code = f"""
# Studio cyclorama, 3-point product lighting & AgX framing around imported SolidCraft CAD geometry
stats = studio_scene_stats()
bx, by, bz = stats["bounds_m"]
span = max(0.25, math.sqrt(bx * bx + by * by + bz * bz))

bpy.ops.mesh.primitive_cylinder_add(vertices=64, radius=max(2.5, span * 4.5), depth=0.02, location=(0.0, 0.0, -0.01))
floor = studio_link(bpy.context.active_object)
floor.name = "CAD_Studio_Cyclorama"
mat_floor = studio_material("CAD_Cyclorama_Mat", (0.12, 0.13, 0.14), roughness=0.68, metallic=0.04)
studio_assign_material(floor, mat_floor)

scene = bpy.context.scene
scene.world = bpy.data.worlds.get("Studio3D_World") or bpy.data.worlds.new("Studio3D_World")
scene.world.use_nodes = True
bg = scene.world.node_tree.nodes.get("Background")
if bg is not None:
    bg.inputs["Color"].default_value = ({pal['world'][0]}, {pal['world'][1]}, {pal['world'][2]}, 1.0)
    bg.inputs["Strength"].default_value = 0.72

def _cad_light(name, offset, power_scale, size_scale, color):
    ldata = bpy.data.lights.new(name=name, type="AREA")
    ldata.energy = power_scale * max(0.35, span * span)
    ldata.size = max(0.4, span * size_scale)
    ldata.color = color
    lobj = bpy.data.objects.new(name=name, object_data=ldata)
    studio_link(lobj)
    target = Vector((0.0, 0.0, max(0.05, bz * 0.45)))
    lobj.location = target + Vector((offset[0] * span, offset[1] * span, offset[2] * span))
    lobj.rotation_euler = (target - lobj.location).to_track_quat("-Z", "Y").to_euler()
    return lobj

_cad_light("CAD_Key", (1.6, -1.8, 1.9), 260.0, 1.1, (1.0, 0.96, 0.90))
_cad_light("CAD_Fill", (-1.9, -1.2, 1.2), 140.0, 1.8, (0.78, 0.88, 1.0))
_cad_light("CAD_Rim", (-0.8, 2.0, 1.6), 210.0, 1.0, (0.94, 0.96, 1.0))

studio_ensure_camera()
"""
    return [
        {
            "id": "materials",
            "kind": "blender",
            "title": "Handoff Blender & Materiali PBR",
            "description": f"Import nativo glTF ({cad_glb_rel_path}) e shader PBR da prodotto.",
            "cad_glb_rel_path": cad_glb_rel_path,
            "code": step3_code.strip(),
        },
        {
            "id": "lighting",
            "kind": "blender",
            "title": "Cyclorama, Luci & Render Cycles",
            "description": "Illuminazione studio calibrata sulla scala metrica CAD + Cycles AgX.",
            "code": step4_code.strip(),
        },
    ]


# ---------------------------------------------------------------------------
# Subprocess Execution: Headless CLI (`run`) & Stdio MCP (`solidcraft-cli mcp`)
# ---------------------------------------------------------------------------

def _run_subprocess_checked(
    argv: list[str],
    *,
    timeout_s: float = 45.0,
    cancel_event: threading.Event | None = None,
    register_proc: Any = None,
) -> tuple[int, str, str]:
    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = NO_WINDOW
    else:
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(argv, **popen_kwargs)
    if register_proc:
        register_proc(proc)
    out_chunks: list[str] = []
    err_chunks: list[str] = []

    def _drain(stream: Any, sink: list[str]) -> None:
        if stream is None:
            return
        try:
            for line in stream:
                sink.append(line)
        except Exception:
            pass

    t_out = threading.Thread(target=_drain, args=(proc.stdout, out_chunks), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc.stderr, err_chunks), daemon=True)
    t_out.start()
    t_err.start()
    try:
        deadline = time.monotonic() + timeout_s
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                _kill_process_tree(proc)
                raise InterruptedError("Operazione SolidCraft annullata dall'utente.")
            if time.monotonic() > deadline:
                _kill_process_tree(proc)
                raise TimeoutError("Timeout esecuzione worker SolidCraft.")
            time.sleep(0.05)
        t_out.join(timeout=5.0)
        t_err.join(timeout=5.0)
        return proc.returncode or 0, "".join(out_chunks), "".join(err_chunks)
    finally:
        _kill_process_tree(proc)
        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except Exception:
                    pass
        if register_proc:
            register_proc(None)


def execute_solidcraft_cli(
    commands: list[dict[str, Any]],
    *,
    glb_path: Path,
    step_path: Path | None = None,
    stl_path: Path | None = None,
    binary: Path | None = None,
    cancel_event: threading.Event | None = None,
    register_proc: Any = None,
) -> dict[str, Any]:
    """Execute validated SolidCraft commands via headless `solidcraft-cli run` (0 VRAM)."""
    exe = binary or find_solidcraft_binary()
    if exe is None:
        raise RuntimeError(
            "Binario `solidcraft-cli` non rilevato. Posizionalo in "
            f"{prism_local_dir() / 'runtimes' / 'studio3d' / 'solidcraft'} o imposta PRISM_SOLIDCRAFT_BIN."
        )
    safe_cmds = validate_solidcraft_commands(commands)
    glb_path.parent.mkdir(parents=True, exist_ok=True)
    if step_path:
        step_path.parent.mkdir(parents=True, exist_ok=True)
    if stl_path:
        stl_path.parent.mkdir(parents=True, exist_ok=True)

    # Atomic temp files so partial writes are never seen by the Three.js viewport
    fd_glb, tmp_glb_str = tempfile.mkstemp(prefix=".sc_", suffix=".glb", dir=str(glb_path.parent))
    os.close(fd_glb)
    os.unlink(tmp_glb_str)
    tmp_glb = Path(tmp_glb_str)

    export_cmds = list(safe_cmds)
    export_cmds.append({"command": "file.export", "params": {"path": str(tmp_glb)}})
    tmp_step: Path | None = None
    if step_path is not None:
        fd_st, tmp_st_str = tempfile.mkstemp(prefix=".sc_", suffix=".step", dir=str(step_path.parent))
        os.close(fd_st)
        os.unlink(tmp_st_str)
        tmp_step = Path(tmp_st_str)
        export_cmds.append({"command": "file.export", "params": {"path": str(tmp_step)}})
    tmp_stl: Path | None = None
    if stl_path is not None:
        fd_sl, tmp_sl_str = tempfile.mkstemp(prefix=".sc_", suffix=".stl", dir=str(stl_path.parent))
        os.close(fd_sl)
        os.unlink(tmp_sl_str)
        tmp_stl = Path(tmp_sl_str)
        export_cmds.append({"command": "file.export", "params": {"path": str(tmp_stl), "quality": "fine"}})

    fd_scr, script_str = tempfile.mkstemp(prefix=".sc_batch_", suffix=".json", dir=str(glb_path.parent))
    try:
        with os.fdopen(fd_scr, "w", encoding="utf-8") as fh:
            json.dump({"commands": export_cmds}, fh, indent=2)

        t0 = time.perf_counter()
        argv = _launch_argv(exe, ["run", script_str, "--out", str(tmp_glb)])
        rc, stdout, stderr = _run_subprocess_checked(
            argv,
            timeout_s=45.0,
            cancel_event=cancel_event,
            register_proc=register_proc,
        )
        duration_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        if rc != 0:
            detail = redact_text((stderr or stdout or "").strip()[-1500:])
            raise RuntimeError(f"SolidCraft CLI terminato con codice {rc}: {detail}")
        if not tmp_glb.is_file():
            raise RuntimeError("SolidCraft CLI non ha prodotto il file preview .glb atteso.")

        os.replace(tmp_glb, glb_path)
        if tmp_step and tmp_step.is_file() and step_path is not None:
            os.replace(tmp_step, step_path)
        if tmp_stl and tmp_stl.is_file() and stl_path is not None:
            os.replace(tmp_stl, stl_path)

        metrics = _parse_solidcraft_metrics(stdout)
        return {
            "ok": True,
            "transport": "cli",
            "glb_path": str(glb_path),
            "step_path": str(step_path) if (step_path and step_path.is_file()) else None,
            "stl_path": str(stl_path) if (stl_path and stl_path.is_file()) else None,
            "metrics": metrics,
            "duration_ms": duration_ms,
        }
    finally:
        for p in (Path(script_str), tmp_glb, tmp_step, tmp_stl):
            if p and p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass


def execute_solidcraft_mcp(
    commands: list[dict[str, Any]],
    *,
    glb_path: Path,
    step_path: Path | None = None,
    stl_path: Path | None = None,
    binary: Path | None = None,
    cancel_event: threading.Event | None = None,
    register_proc: Any = None,
) -> dict[str, Any]:
    """Execute transactional CAD batch over `solidcraft-cli mcp` stdio JSON-RPC 2.0 (0 VRAM)."""
    exe = binary or find_solidcraft_binary()
    if exe is None:
        raise RuntimeError("Binario `solidcraft-cli` non rilevato.")
    safe_cmds = validate_solidcraft_commands(commands)
    glb_path.parent.mkdir(parents=True, exist_ok=True)
    if step_path:
        step_path.parent.mkdir(parents=True, exist_ok=True)
    if stl_path:
        stl_path.parent.mkdir(parents=True, exist_ok=True)

    fd_glb, tmp_glb_str = tempfile.mkstemp(prefix=".sc_mcp_", suffix=".glb", dir=str(glb_path.parent))
    os.close(fd_glb)
    os.unlink(tmp_glb_str)
    tmp_glb = Path(tmp_glb_str)

    batch_cmds = list(safe_cmds)
    batch_cmds.append({"command": "export.glb", "params": {"path": str(tmp_glb)}})
    tmp_step: Path | None = None
    if step_path is not None:
        fd_st, tmp_st_str = tempfile.mkstemp(prefix=".sc_mcp_", suffix=".step", dir=str(step_path.parent))
        os.close(fd_st)
        os.unlink(tmp_st_str)
        tmp_step = Path(tmp_st_str)
        batch_cmds.append({"command": "export.step", "params": {"path": str(tmp_step)}})
    tmp_stl: Path | None = None
    if stl_path is not None:
        fd_sl, tmp_sl_str = tempfile.mkstemp(prefix=".sc_mcp_", suffix=".stl", dir=str(stl_path.parent))
        os.close(fd_sl)
        os.unlink(tmp_sl_str)
        tmp_stl = Path(tmp_sl_str)
        batch_cmds.append({"command": "file.export", "params": {"path": str(tmp_stl), "quality": "fine"}})

    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = NO_WINDOW
    else:
        popen_kwargs["start_new_session"] = True

    t0 = time.perf_counter()
    proc = subprocess.Popen(_launch_argv(exe, ["mcp"]), **popen_kwargs)
    if register_proc:
        register_proc(proc)

    def _rpc_send(payload: dict[str, Any]) -> None:
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(payload) + "\n")
        proc.stdin.flush()

    def _rpc_recv(expected_id: int, timeout_s: float = 30.0) -> dict[str, Any]:
        assert proc.stdout is not None
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("Operazione SolidCraft MCP annullata.")
            line = proc.stdout.readline()
            if not line:
                if proc.poll() is not None:
                    raise RuntimeError("SolidCraft MCP chiuso inaspettatamente durante la risposta.")
                time.sleep(0.02)
                continue
            stripped = line.strip()
            if not stripped.startswith("{"):
                continue
            try:
                msg = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == expected_id:
                if "error" in msg and msg["error"]:
                    err_obj = msg["error"]
                    err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                    raise RuntimeError(f"SolidCraft MCP error: {err_msg}")
                result = msg.get("result")
                if isinstance(result, dict) and result.get("isError") is True:
                    content = result.get("content") or []
                    first_txt = content[0].get("text") if content and isinstance(content[0], dict) else "SolidCraft tool error"
                    raise RuntimeError(str(first_txt))
                return result if isinstance(result, dict) else {}
        raise TimeoutError(f"Timeout risposta JSON-RPC SolidCraft MCP (id={expected_id}).")

    try:
        _rpc_send({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": SOLIDCRAFT_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "KikkoderisoPrism", "version": "0.7.1"},
            },
        })
        _rpc_recv(1, timeout_s=10.0)
        _rpc_send({"jsonrpc": "2.0", "method": "notifications/initialized"})

        _rpc_send({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "batch", "arguments": {"commands": batch_cmds}},
        })
        batch_res = _rpc_recv(2, timeout_s=40.0)

        metrics: dict[str, Any] = {}
        try:
            _rpc_send({
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "measure", "arguments": {}},
            })
            meas_res = _rpc_recv(3, timeout_s=8.0)
            metrics = _extract_mcp_metrics(meas_res)
        except Exception:
            metrics = _extract_mcp_metrics(batch_res)

        if not tmp_glb.is_file():
            raise RuntimeError("SolidCraft MCP non ha esportato il file preview .glb.")
        os.replace(tmp_glb, glb_path)
        if tmp_step and tmp_step.is_file() and step_path is not None:
            os.replace(tmp_step, step_path)
        if tmp_stl and tmp_stl.is_file() and stl_path is not None:
            os.replace(tmp_stl, stl_path)

        return {
            "ok": True,
            "transport": "mcp",
            "glb_path": str(glb_path),
            "step_path": str(step_path) if (step_path and step_path.is_file()) else None,
            "stl_path": str(stl_path) if (stl_path and stl_path.is_file()) else None,
            "metrics": metrics,
            "duration_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        }
    finally:
        _kill_process_tree(proc)
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except Exception:
                    pass
        if register_proc:
            register_proc(None)
        for p in (tmp_glb, tmp_step, tmp_stl):
            if p and p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass


def run_solidcraft_commands(
    commands: list[dict[str, Any]],
    *,
    glb_path: Path,
    step_path: Path | None = None,
    stl_path: Path | None = None,
    transport: SolidCraftTransport = "auto",
    binary: Path | None = None,
    cancel_event: threading.Event | None = None,
    register_proc: Any = None,
) -> dict[str, Any]:
    """Run SolidCraft via CLI or MCP with automatic fallback when `transport='auto'`."""
    if transport == "mcp":
        return execute_solidcraft_mcp(
            commands,
            glb_path=glb_path,
            step_path=step_path,
            stl_path=stl_path,
            binary=binary,
            cancel_event=cancel_event,
            register_proc=register_proc,
        )
    if transport == "cli":
        return execute_solidcraft_cli(
            commands,
            glb_path=glb_path,
            step_path=step_path,
            stl_path=stl_path,
            binary=binary,
            cancel_event=cancel_event,
            register_proc=register_proc,
        )
    try:
        return execute_solidcraft_cli(
            commands,
            glb_path=glb_path,
            step_path=step_path,
            stl_path=stl_path,
            binary=binary,
            cancel_event=cancel_event,
            register_proc=register_proc,
        )
    except InterruptedError:
        raise
    except Exception:
        return execute_solidcraft_mcp(
            commands,
            glb_path=glb_path,
            step_path=step_path,
            stl_path=stl_path,
            binary=binary,
            cancel_event=cancel_event,
            register_proc=register_proc,
        )


def _parse_solidcraft_metrics(stdout: str) -> dict[str, Any]:
    for line in reversed((stdout or "").splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                data = json.loads(s)
                if isinstance(data, dict):
                    return {
                        "triangles": int(data.get("triangles") or 0),
                        "volume_cm3": data.get("volume_cm3"),
                        "area_cm2": data.get("area_cm2"),
                        "bounds_m": data.get("bounds_m") or [0.0, 0.0, 0.0],
                    }
            except json.JSONDecodeError:
                continue
    return {"triangles": 0, "volume_cm3": None, "area_cm2": None, "bounds_m": [0.0, 0.0, 0.0]}


def _extract_mcp_metrics(res: dict[str, Any]) -> dict[str, Any]:
    structured = res.get("structuredContent")
    if isinstance(structured, dict):
        return {
            "triangles": int(structured.get("triangles") or 0),
            "volume_cm3": structured.get("volume_cm3"),
            "area_cm2": structured.get("area_cm2"),
            "bounds_m": structured.get("bounds_m") or [0.0, 0.0, 0.0],
        }
    content = res.get("content")
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parsed = _parse_solidcraft_metrics(item["text"])
                if parsed.get("triangles") or parsed.get("volume_cm3") is not None:
                    return parsed
    return {"triangles": 0, "volume_cm3": None, "area_cm2": None, "bounds_m": [0.0, 0.0, 0.0]}
