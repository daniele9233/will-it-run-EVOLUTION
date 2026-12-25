"""Prism Studio 3D — Milestone 1 Orchestrator, Dual-Mode Blender Bridge & Workspace Artifact Bus.

Mounted exclusively on the single authenticated loopback sidecar (`/v1/studio3d/*` via
`prism_core/routes.py`). Enforces all technical invariants from `STUDIO3D_SKILL.md`:
  - Dual-mode Blender bridge: Live `mcp-for-blender` (`127.0.0.1:9876`) + Zero-Setup Headless (`blender -b`).
  - Strict AST safety validation (`BLENDER_MCP_SAFE_MODE`) & forbids `read_factory_settings` in live mode.
  - Exclusive GPU lease & full process-tree cleanup (`taskkill /F /T` on Windows, `killpg` on POSIX) in `finally`.
  - Atomic Workspace Artifact Bus (`app_local_data_dir()/studio3d/projects/<project_id>/`) with canonical
    glTF 2.0 Y-up meters preview `.glb` (decimated `<= 150k` tris) per step + full-res `master/scene.blend`.
"""

from __future__ import annotations

import ast
import json
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from . import neural_3d, rigging_3d, solidcraft_engine, studio3d_previs, studio3d_runtimes
from .paths import prism_local_dir, redact_text

try:
    from . import blender_headless as _blender_headless
except ImportError:  # pragma: no cover - fallback for stdlib-only test environments
    _blender_headless = None  # type: ignore[assignment]

try:
    import httpx
    from fastapi import APIRouter, HTTPException
    from fastapi.responses import FileResponse
    from pydantic import BaseModel, Field
except ImportError:  # pragma: no cover - allows pure-stdlib unit testing in minimal Python envs
    httpx = None  # type: ignore[assignment]
    APIRouter = Any  # type: ignore[misc, assignment]
    HTTPException = RuntimeError  # type: ignore[misc, assignment]
    FileResponse = Any  # type: ignore[misc, assignment]
    BaseModel = object  # type: ignore[misc, assignment]
    Field = lambda *args, **kwargs: None  # type: ignore[assignment]


_BLENDER_VER_RE = re.compile(r"Blender\s+(\d+\.\d+(?:\.\d+)?)", re.IGNORECASE)


def find_blender_executable() -> Path | None:
    """Cross-platform Blender executable discovery (Windows, macOS Apple Silicon, Linux)."""
    if _blender_headless is not None:
        return _blender_headless.find_blender_executable()
    env_bin = (os.environ.get("PRISM_BLENDER") or "").strip()
    if env_bin:
        p = Path(env_bin).expanduser()
        if p.is_file():
            return p.resolve()
    on_path = shutil.which("blender")
    if on_path:
        return Path(on_path).resolve()
    candidates: list[Path] = [
        prism_local_dir() / "runtimes" / "studio3d" / "blender" / ("blender.exe" if os.name == "nt" else "blender"),
    ]
    if os.name == "nt":
        program_files = Path(os.environ.get("ProgramFiles") or r"C:\Program Files")
        bf_root = program_files / "Blender Foundation"
        if bf_root.is_dir():
            for sub in sorted(bf_root.iterdir(), reverse=True):
                candidates.append(sub / "blender.exe")
    elif platform.system() == "Darwin":
        candidates.extend([
            Path("/Applications/Blender.app/Contents/MacOS/Blender"),
            Path.home() / "Applications/Blender.app/Contents/MacOS/Blender",
        ])
    else:
        candidates.extend([Path("/usr/bin/blender"), Path("/usr/local/bin/blender")])
    for cand in candidates:
        if cand.is_file():
            return cand.resolve()
    return None


def get_blender_version(executable: Path | None) -> str | None:
    if _blender_headless is not None:
        return _blender_headless.blender_version(executable)
    if executable is None or not executable.is_file():
        return None
    try:
        proc = subprocess.run(
            [str(executable), "--version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=NO_WINDOW if os.name == "nt" else 0,
            check=False,
        )
        m = _BLENDER_VER_RE.search(proc.stdout or "")
        return m.group(1) if m else None
    except Exception:
        return None

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
JSON_MARKER = "__PRISM_STUDIO3D_JSON__:"
EVENT_MARKER = "__PRISM_STUDIO3D_EVENT__:"
PREVIEW_MAX_TRIANGLES = 150_000
DEFAULT_MCP_HOST = "127.0.0.1"
DEFAULT_MCP_PORT = 9876

Studio3DStyle = Literal["cycles", "animation", "anime", "low-poly", "cad"]
Studio3DMode = Literal["auto", "sculpt", "box"]
Studio3DTransport = Literal["auto", "live", "headless"]
Studio3DEngine = Literal["auto", "blender", "solidcraft", "mapanything", "hunyuan3d"]
Studio3DStepKind = Literal["blender", "solidcraft", "mapanything", "hunyuan3d_shape", "hunyuan3d_paint", "unirig"]
Studio3DStepId = Literal[
    "blockout", "detail", "rigging", "materials", "lighting",
    "cad_base", "cad_features",
    "mapanything_recon", "camera_match",
    "hunyuan_shape", "hunyuan_paint",
]
MAX_CRITIC_PASSES = 2

_SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
_FENCE_RE = re.compile(r"```(?:json|python|py)?\s*\r?\n([\s\S]*?)\r?\n```", re.IGNORECASE)
_THINK_RE = re.compile(r"<think>[\s\S]*?</think>\s*", re.IGNORECASE)

_FORBIDDEN_IMPORTS = frozenset({
    "subprocess", "socket", "urllib", "http", "requests", "httpx",
    "ftplib", "smtplib", "ctypes", "shutil", "winreg", "pty",
    "webbrowser", "multiprocessing", "asyncio", "ssl", "telnetlib",
})
_FORBIDDEN_CALLS = frozenset({
    "eval", "exec", "compile", "__import__", "breakpoint",
})
_FORBIDDEN_ATTR_CHAINS = frozenset({
    "os.system", "os.popen", "os.remove", "os.unlink", "os.rmdir",
    "os.removedirs", "os.execv", "os.execve", "os.execl", "os.spawnv",
    "shutil.rmtree", "subprocess.run", "subprocess.Popen", "subprocess.call",
    "subprocess.check_output", "subprocess.check_call",
    "pathlib.Path.unlink", "pathlib.Path.rmdir",
})
_LIVE_FORBIDDEN_BLENDER_OPS = frozenset({
    "bpy.ops.wm.read_factory_settings",
    "bpy.ops.wm.open_mainfile",
    "bpy.ops.wm.quit_blender",
})

_SCULPT_HINTS = (
    "sculpt", "scult", "organic", "organico", "statua", "statue", "busto", "bust",
    "personaggio", "character", "creatura", "creature", "drago", "dragon", "animale",
    "animal", "volto", "face", "testa", "head", "mostro", "monster", "gatto", "cat",
    "cane", "dog", "cavallo", "horse", "mano", "hand", "albero", "tree", "roccia",
    "rock", "pianta", "plant", "corallo", "coral", "vaso organico",
)
_BOX_HINTS = (
    "box", "cad", "architett", "facciata", "facade", "edificio", "building", "casa",
    "house", "tavolo", "table", "sedia", "chair", "lampada", "lamp", "auto", "car",
    "robot", "meccan", "mechanic", "ingranagg", "gear", "smartphone", "orologio",
    "watch", "mobile", "furniture", "stanza", "room", "cucina", "kitchen", "scaffale",
    "ponte", "bridge", "torre", "tower", "prodotto", "product", "scocca", "chassis",
)


# ---------------------------------------------------------------------------
# Skill Catalog (dynamic discovery from prism_core/skills + built-in presets)
# ---------------------------------------------------------------------------

_BUILTIN_SKILLS: tuple[dict[str, Any], ...] = (
    {
        "id": "full-asset",
        "name": "Asset 3D Completo",
        "description": "Pipeline completa automatica: blockout, dettagli, materiali PBR, luci da studio e render finale.",
        "recommended_mode": "auto",
        "recommended_style": "cycles",
        "stages": ["blockout", "detail", "materials", "lighting"],
        "prompt_guidance": (
            "Build a clean, hero-quality 3D asset centered at the origin with grounded contact on Z=0. "
            "Use distinct sub-parts with realistic proportions, crisp edge transitions, physically plausible "
            "Principled BSDF materials, and balanced 3-point studio lighting."
        ),
    },
    {
        "id": "sculpt-organic",
        "name": "Scultura Organica",
        "description": "Forme morbide e naturali con voxel remesh, suddivisione e displacement scultoreo.",
        "recommended_mode": "sculpt",
        "recommended_style": "cycles",
        "stages": ["blockout", "detail", "materials", "lighting"],
        "prompt_guidance": (
            "Use an organic sculpting workflow: build primary silhouette volumes, join or remesh smoothly, "
            "apply Subdivision/Multires and subtle sculptural displacement/smooth shading, and use organic "
            "subsurface/roughness variation in Principled BSDF."
        ),
    },
    {
        "id": "box-hardsurface",
        "name": "Box Modeling & Prodotto",
        "description": "Geometria hard-surface pulita con bevel, pannelli, viti/dettagli e fondale cyclorama.",
        "recommended_mode": "box",
        "recommended_style": "cad",
        "stages": ["blockout", "detail", "materials", "lighting"],
        "prompt_guidance": (
            "Use clean hard-surface box modeling: crisp structural volumes, bevel modifiers with 3 segments, "
            "weighted normals, recessed details, brushed metal/anodized/glass Principled BSDF materials "
            "(Transmission Weight), and studio product lighting."
        ),
    },
    {
        "id": "cad-engineering",
        "name": "Oggetto CAD / Stampa 3D",
        "description": "CAD parametrico B-Rep (SolidCraft · 0 VRAM) con export .STEP/.STL + look-dev Blender.",
        "recommended_mode": "box",
        "recommended_style": "cad",
        "recommended_engine": "solidcraft",
        "stages": ["cad_base", "cad_features", "materials", "lighting"],
        "prompt_guidance": (
            "Generate precise parametric B-Rep engineering geometry with exact millimeter dimensions, "
            "clean sketches, extrusions, cutouts, fillets and chamfers ready for STEP/STL manufacturing "
            "and photorealistic studio product rendering."
        ),
    },
    {
        "id": "photo-reconstruct",
        "name": "Ricostruzione da Foto · MapAnything",
        "description": "1..N foto → mesh metrica 3D + pose camera OpenCV→Blender (Apache-2.0 · CUDA & macOS MPS).",
        "recommended_mode": "box",
        "recommended_style": "cycles",
        "recommended_engine": "mapanything",
        "stages": ["mapanything_recon", "camera_match", "lighting"],
        "prompt_guidance": (
            "Reconstruct true metric 3D geometry and calibrated camera poses from reference photos using "
            "MapAnything Apache-2.0, then match lighting and Cycles AgX rendering in Blender."
        ),
    },
    {
        "id": "neural-sculpt",
        "name": "Generazione Neurale · Hunyuan3D",
        "description": "Pack opzionale CUDA 2-Stage (Shape ~10 GiB → Paint PBR low-VRAM) → look-dev Blender.",
        "recommended_mode": "sculpt",
        "recommended_style": "cycles",
        "recommended_engine": "hunyuan3d",
        "stages": ["hunyuan_shape", "hunyuan_paint", "materials", "lighting"],
        "prompt_guidance": (
            "Generate an organic 3D mesh and multi-view PBR textures in two isolated GPU stages to stay "
            "within 16 GiB VRAM, then refine grounding and studio lighting in Blender 5.3."
        ),
    },
    {
        "id": "character-rig",
        "name": "Personaggio Animabile · Auto-Rig",
        "description": "Personaggio + scheletro/skin weights (UniRig CUDA o Blender Auto-Rig macOS/Win) + clip test + FBX.",
        "recommended_mode": "sculpt",
        "recommended_style": "animation",
        "recommended_engine": "blender",
        "auto_rig": True,
        "stages": ["blockout", "rigging", "materials", "lighting"],
        "prompt_guidance": (
            "Create a clean T-Pose humanoid character grounded at Z=0, then automatically rig with a hierarchical "
            "armature, smooth skinning weights, TPose & Idle_Breath test animations, PBR materials, and FBX/GLB export."
        ),
    },
    {
        "id": "blender-cycles",
        "name": "Fotorealismo Cycles",
        "description": "Look-dev fotorealistico con Cycles AgX, roughness fisicamente corretta e illuminazione naturale.",
        "recommended_mode": "auto",
        "recommended_style": "cycles",
        "stages": ["blockout", "detail", "materials", "lighting"],
        "skill_file": "blender-cycles",
    },
    {
        "id": "blender-animation",
        "name": "Animazione 3D Stilizzata",
        "description": "Silhouette leggibile da lungometraggio 3D, colori armonici e rim light cinematografica.",
        "recommended_mode": "sculpt",
        "recommended_style": "animation",
        "stages": ["blockout", "detail", "materials", "lighting"],
        "skill_file": "blender-animation",
    },
    {
        "id": "blender-anime",
        "name": "Anime / Cel Shading",
        "description": "Stile anime grafico con ombre nette, colori vibranti e proporzioni stilizzate.",
        "recommended_mode": "sculpt",
        "recommended_style": "anime",
        "stages": ["blockout", "detail", "materials", "lighting"],
        "skill_file": "blender-anime",
    },
    {
        "id": "blender-low-poly",
        "name": "Low-Poly Game Ready",
        "description": "Mesh sfaccettata leggera ottimizzata per real-time/giochi con flat shading pulito.",
        "recommended_mode": "box",
        "recommended_style": "low-poly",
        "stages": ["blockout", "detail", "materials", "lighting"],
        "skill_file": "blender-low-poly",
    },
    {
        "id": "architectural-facade",
        "name": "Architettura & Facciate",
        "description": "Composizione architettonica con archi, colonne, nicchie profonde e luce solare radente.",
        "recommended_mode": "box",
        "recommended_style": "cycles",
        "stages": ["blockout", "detail", "materials", "lighting"],
        "skill_file": "architectural-facade",
    },
)


def _read_skill_markdown(skill_dir_name: str) -> str:
    path = Path(__file__).resolve().parent / "skills" / skill_dir_name / "SKILL.md"
    if not path.is_file():
        return ""
    raw = path.read_text(encoding="utf-8", errors="replace").strip()
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) == 3:
            return parts[2].strip()
    return raw


def list_studio3d_skills() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for entry in _BUILTIN_SKILLS:
        item = dict(entry)
        skill_file = item.pop("skill_file", None)
        if skill_file:
            md = _read_skill_markdown(skill_file)
            if md:
                item["prompt_guidance"] = md
        item.setdefault("prompt_guidance", item["description"])
        items.append(item)
    return items


def get_skill_by_id(skill_id: str) -> dict[str, Any]:
    for item in list_studio3d_skills():
        if item["id"] == skill_id:
            return item
    return list_studio3d_skills()[0]


def resolve_modeling_mode(mode: Studio3DMode, prompt: str, skill_id: str) -> Literal["sculpt", "box"]:
    if mode in ("sculpt", "box"):
        return mode
    skill = get_skill_by_id(skill_id)
    rec = skill.get("recommended_mode")
    lower = (prompt or "").lower()
    sculpt_score = sum(1 for kw in _SCULPT_HINTS if kw in lower)
    box_score = sum(1 for kw in _BOX_HINTS if kw in lower)
    if sculpt_score > box_score:
        return "sculpt"
    if box_score > sculpt_score:
        return "box"
    if rec in ("sculpt", "box"):
        return rec
    return "box"


def resolve_geometry_engine(
    engine: Studio3DEngine,
    *,
    mode: Literal["sculpt", "box"],
    style: Studio3DStyle,
    skill_id: str,
    solidcraft_available: bool | None = None,
    mapanything_available: bool | None = None,
    hunyuan3d_available: bool | None = None,
) -> Literal["blender", "solidcraft", "mapanything", "hunyuan3d"]:
    """Route Studio 3D tasks across Blender, SolidCraft (0 VRAM), MapAnything (Apache-2.0), and Hunyuan3D (2-Stage)."""
    sc_ready = solidcraft_engine.find_solidcraft_binary() is not None if solidcraft_available is None else solidcraft_available
    ma_ready = studio3d_runtimes.resolve_pack_python("mapanything") is not None if mapanything_available is None else mapanything_available
    hy_ready = studio3d_runtimes.resolve_pack_python("hunyuan3d") is not None if hunyuan3d_available is None else hunyuan3d_available

    if engine == "blender":
        return "blender"
    if engine == "solidcraft":
        if not sc_ready:
            raise RuntimeError(
                "Motore SolidCraft B-Rep non rilevato. Installa `solidcraft-cli` in "
                f"{prism_local_dir() / 'runtimes' / 'studio3d' / 'solidcraft'} (o imposta PRISM_SOLIDCRAFT_BIN) "
                "oppure usa il selettore Motore su 'Auto' / 'Blender'."
            )
        return "solidcraft"
    if engine == "mapanything":
        if not ma_ready:
            raise RuntimeError(
                "Runtime isolato `MapAnything` (Python 3.12 · Apache-2.0) non installato. "
                "Apri 'Runtime AI Isolati' in Studio 3D per installarlo."
            )
        return "mapanything"
    if engine == "hunyuan3d":
        if not hy_ready:
            raise RuntimeError(
                "Pack opzionale `Hunyuan3D-2.1` (Python 3.10 · CUDA) non installato. "
                "Apri 'Runtime AI Isolati' in Studio 3D per installarlo dopo aver accettato la licenza."
            )
        return "hunyuan3d"

    # Auto routing: choose specialized engine ONLY when installed, otherwise graceful Blender fallback!
    if skill_id == "photo-reconstruct" and ma_ready:
        return "mapanything"
    if skill_id == "neural-sculpt" and hy_ready:
        return "hunyuan3d"
    if sc_ready and mode == "box" and (skill_id in ("cad-engineering", "box-hardsurface") or style == "cad"):
        return "solidcraft"
    return "blender"


# ---------------------------------------------------------------------------
# AST Safety Validator (`BLENDER_MCP_SAFE_MODE` invariant)
# ---------------------------------------------------------------------------

class ScriptSafetyError(ValueError):
    """Raised when a generated bpy script violates Studio 3D AST safety rules."""


def _dotted_name(node: ast.AST) -> str:
    parts: list[str] = []
    cur: ast.AST | None = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
        parts.reverse()
        return ".".join(parts)
    return ""


def _strip_unused_forbidden_imports(code: str) -> str:
    """Remove unused top-level imports of forbidden modules without weakening AST security.

    If a forbidden module (e.g. `subprocess` or `shutil`) is actually referenced anywhere
    in the script, it is left untouched so `validate_bpy_script` still rejects it.
    """
    try:
        tree = ast.parse(code, filename="<studio3d_sanitize>", mode="exec")
    except SyntaxError:
        return code

    used_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            used_names.add(node.id)

    remove_lines: set[int] = set()
    for stmt in tree.body:
        if isinstance(stmt, ast.Import):
            if all(
                alias.name.split(".", 1)[0] in _FORBIDDEN_IMPORTS
                and (alias.asname or alias.name.split(".", 1)[0]) not in used_names
                for alias in stmt.names
            ):
                for ln in range(stmt.lineno, (stmt.end_lineno or stmt.lineno) + 1):
                    remove_lines.add(ln)
        elif isinstance(stmt, ast.ImportFrom):
            root_mod = (stmt.module or "").split(".", 1)[0]
            if root_mod in _FORBIDDEN_IMPORTS and all(
                (alias.asname or alias.name) not in used_names for alias in stmt.names
            ):
                for ln in range(stmt.lineno, (stmt.end_lineno or stmt.lineno) + 1):
                    remove_lines.add(ln)
    if not remove_lines:
        return code
    lines = code.splitlines()
    return "\n".join(line for idx, line in enumerate(lines, start=1) if idx not in remove_lines)


def sanitize_bpy_script(code: str) -> str:
    """Auto-repair common Blender 4.x -> 5.3 incompatibilities before strict AST validation."""
    text = (code or "").strip()
    if not text:
        return text

    # 1. Blender 5.0+ renamed BLENDER_EEVEE_NEXT back to BLENDER_EEVEE
    text = text.replace("'BLENDER_EEVEE_NEXT'", "'BLENDER_EEVEE'").replace('"BLENDER_EEVEE_NEXT"', '"BLENDER_EEVEE"')

    # 2. Replace forbidden factory reset with safe Studio 3D scene clear
    text = re.sub(r"\bbpy\.ops\.wm\.read_factory_settings\s*\([^)]*\)", "studio_clear_scene()", text)

    # 3. Prevent LLM step scripts from blocking headless workers with manual render/save calls
    text = re.sub(
        r"^([ \t]*)bpy\.ops\.render\.render\s*\([^)]*\).*$",
        r"\1pass  # Render e previs gestiti automaticamente da Studio 3D",
        text,
        flags=re.MULTILINE,
    )
    text = re.sub(
        r"^([ \t]*)bpy\.ops\.wm\.save_as_mainfile\s*\([^)]*\).*$",
        r"\1pass  # Salvataggio master/scene.blend gestito automaticamente da Studio 3D",
        text,
        flags=re.MULTILINE,
    )

    # 4. Removed in Blender 4.1+ / 5.3: mesh.use_auto_smooth & shade_smooth(use_auto_smooth=...)
    text = re.sub(
        r"^([ \t]*)(?:[a-zA-Z_][\w.\[\]'\"()]*\.)?use_auto_smooth\s*=.*$",
        r"\1pass  # use_auto_smooth rimosso in Blender 4.1+/5.3",
        text,
        flags=re.MULTILINE,
    )
    text = re.sub(
        r"\bbpy\.ops\.object\.shade_smooth\s*\([^)]*use_auto_smooth[^)]*\)",
        "bpy.ops.object.shade_smooth()",
        text,
    )

    # 5. Blender 4.0+/5.3 Principled BSDF renamed sockets
    bsdf_renames = (
        ("Specular", "Specular IOR Level"),
        ("Transmission", "Transmission Weight"),
        ("Subsurface", "Subsurface Weight"),
        ("Coat", "Coat Weight"),
        ("Sheen", "Sheen Weight"),
    )
    for old_sock, new_sock in bsdf_renames:
        text = re.sub(
            rf"(\.inputs\s*(?:\[\s*|\.\s*get\s*\(\s*))(['\"]){old_sock}\2",
            rf"\1\2{new_sock}\2",
            text,
        )

    # 6. Blender 5.0+ Layered Actions removed `action.fcurves` -> use `studio_iter_fcurves(action)`
    text = re.sub(
        r"([a-zA-Z_][\w.]*\.action)\.fcurves\b",
        r"studio_iter_fcurves(\1)",
        text,
    )
    # 6b. Common LLM FCurve / Keyframe API mistakes (`fc.interpolation = ...`, `kp.handle_type = ...`)
    text = re.sub(
        r"^([ \t]*)(\b(?:fc|fcurve|f_curve)\b)\.interpolation\s*=\s*([^\n#]+)",
        r"\1for _kp in \2.keyframe_points: _kp.interpolation = \3",
        text,
        flags=re.MULTILINE,
    )
    text = re.sub(
        r"\b([a-zA-Z_]\w*)\.handle_type\s*=\s*([^\n;#]+)",
        r"\1.handle_left_type = \2; \1.handle_right_type = \2",
        text,
    )

    # 7. Strip strictly unused forbidden boilerplate imports (used ones remain blocked by validate_bpy_script)
    text = _strip_unused_forbidden_imports(text)
    return text.strip()


def validate_bpy_script(code: str, *, live_mode: bool = False) -> str:
    """Validate Python/bpy code using AST inspection before executing in Blender."""
    cleaned = (code or "").strip()
    if not cleaned:
        raise ScriptSafetyError("Lo script Blender è vuoto.")
    if len(cleaned) > 60_000:
        raise ScriptSafetyError("Lo script Blender supera il limite massimo di 60.000 caratteri.")
    try:
        tree = ast.parse(cleaned, filename="<studio3d_step>", mode="exec")
    except SyntaxError as exc:
        raise ScriptSafetyError(f"Errore di sintassi Python alla riga {exc.lineno}: {exc.msg}") from exc

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_mod = alias.name.split(".", 1)[0]
                if root_mod in _FORBIDDEN_IMPORTS:
                    raise ScriptSafetyError(f"Import non consentito nello script Studio 3D: '{alias.name}' (riga {node.lineno}).")
        elif isinstance(node, ast.ImportFrom):
            root_mod = (node.module or "").split(".", 1)[0]
            if root_mod in _FORBIDDEN_IMPORTS:
                raise ScriptSafetyError(f"Import non consentito nello script Studio 3D: '{node.module}' (riga {node.lineno}).")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in _FORBIDDEN_CALLS:
                raise ScriptSafetyError(f"Chiamata non consentita: '{node.func.id}()' (riga {node.lineno}).")
            chain = _dotted_name(node.func)
            if chain in _FORBIDDEN_ATTR_CHAINS:
                raise ScriptSafetyError(f"Operazione di sistema bloccata per sicurezza: '{chain}' (riga {node.lineno}).")
            if live_mode and chain in _LIVE_FORBIDDEN_BLENDER_OPS:
                raise ScriptSafetyError(
                    f"Operazione vietata in modalità Live MCP (disconnette l'add-on): '{chain}' (riga {node.lineno})."
                )
            if isinstance(node.func, ast.Attribute) and node.func.attr == "read_factory_settings":
                raise ScriptSafetyError(
                    f"'read_factory_settings()' è vietato in Studio 3D (riga {node.lineno}); usa studio_clear_scene()."
                )
    return cleaned


# ---------------------------------------------------------------------------
# Canonical Workspace Artifact Bus & Atomic File Helpers
# ---------------------------------------------------------------------------

def studio3d_projects_root() -> Path:
    root = prism_local_dir() / "studio3d" / "projects"
    root.mkdir(parents=True, exist_ok=True)
    return root


def safe_project_id(project_id: str) -> str:
    clean = (project_id or "").strip()
    if not _SAFE_ID_RE.fullmatch(clean):
        raise ValueError("Identificatore progetto Studio 3D non valido.")
    return clean


def project_dir(project_id: str, *, create: bool = False) -> Path:
    pid = safe_project_id(project_id)
    base = (studio3d_projects_root() / pid).resolve()
    root = studio3d_projects_root().resolve()
    if root not in base.parents:
        raise ValueError("Percorso progetto Studio 3D fuori dal workspace consentito.")
    if create:
        for sub in ("inputs", "steps", "master", "cameras", "renders", "logs"):
            (base / sub).mkdir(parents=True, exist_ok=True)
    return base


def resolve_project_artifact(project_id: str, rel_path: str) -> Path:
    """Resolve an artifact relative path strictly inside a project workspace."""
    base = project_dir(project_id, create=False)
    clean_rel = (rel_path or "").strip().replace("\\", "/").lstrip("/")
    if not clean_rel or ".." in clean_rel.split("/"):
        raise ValueError("Percorso artefatto non valido.")
    target = (base / clean_rel).resolve()
    if base not in target.parents and target != base:
        raise ValueError("Accesso negato fuori dalla cartella del progetto Studio 3D.")
    return target


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    atomic_write_text(path, json.dumps(payload, indent=2, ensure_ascii=False))


def append_project_log(project_id: str, event: dict[str, Any]) -> None:
    try:
        pdir = project_dir(project_id, create=True)
        log_path = pdir / "logs" / "pipeline.jsonl"
        sanitized = json.loads(redact_text(json.dumps(event, ensure_ascii=False)))
        sanitized.setdefault("ts", round(time.time(), 3))
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(sanitized, ensure_ascii=False) + "\n")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Dual-Mode Blender Bridge (`mcp-for-blender` TCP :9876 + Headless `blender -b`)
# ---------------------------------------------------------------------------

def mcp_endpoint_config() -> tuple[str, int]:
    host = (os.environ.get("PRISM_BLENDER_MCP_HOST") or DEFAULT_MCP_HOST).strip()
    if host not in ("127.0.0.1", "localhost", "::1"):
        host = DEFAULT_MCP_HOST
    try:
        port = int(os.environ.get("PRISM_BLENDER_MCP_PORT") or DEFAULT_MCP_PORT)
    except ValueError:
        port = DEFAULT_MCP_PORT
    return host, port


def mcp_send_command(
    command_type: str,
    params: dict[str, Any] | None = None,
    *,
    host: str | None = None,
    port: int | None = None,
    connect_timeout: float = 1.5,
    read_timeout: float = 120.0,
) -> dict[str, Any]:
    """Speak directly to `ahujasid/mcp-for-blender` add-on loopback TCP socket (default 127.0.0.1:9876)."""
    target_host, target_port = mcp_endpoint_config()
    if host:
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("Solo endpoint loopback consentiti per Blender MCP.")
        target_host = host
    if port:
        target_port = int(port)

    payload = json.dumps({"type": command_type, "params": params or {}}).encode("utf-8")
    with socket.create_connection((target_host, target_port), timeout=connect_timeout) as sock:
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
            raw = b"".join(chunks)
            try:
                parsed = json.loads(raw.decode("utf-8"))
                break
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
        else:  # pragma: no cover
            parsed = {}

    if not isinstance(parsed, dict):
        raise RuntimeError("Risposta Blender MCP non valida.")
    if parsed.get("status") == "success":
        return parsed.get("result") if isinstance(parsed.get("result"), dict) else {"raw": parsed.get("result")}
    raise RuntimeError(str(parsed.get("message") or "Errore durante l'esecuzione in Blender MCP."))


def probe_mcp_live(*, host: str | None = None, port: int | None = None) -> dict[str, Any]:
    target_host, target_port = mcp_endpoint_config()
    if host:
        target_host = host
    if port:
        target_port = port
    try:
        scene_info = mcp_send_command(
            "get_scene_info",
            {},
            host=target_host,
            port=target_port,
            connect_timeout=0.75,
            read_timeout=2.5,
        )
        return {
            "connected": True,
            "host": target_host,
            "port": target_port,
            "scene_name": scene_info.get("name"),
            "object_count": scene_info.get("object_count"),
            "error": None,
        }
    except Exception as exc:
        return {
            "connected": False,
            "host": target_host,
            "port": target_port,
            "scene_name": None,
            "object_count": None,
            "error": str(exc),
        }


def _kill_process_tree(proc: subprocess.Popen[Any]) -> None:
    """Forcefully terminate subprocess + all children so OS reclaims 100% of GPU VRAM."""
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


# ---------------------------------------------------------------------------
# Embedded Blender 5.3+ Studio Helpers (Safe, Cross-Platform, Y-Up GLB Export)
# ---------------------------------------------------------------------------

STUDIO_BLENDER_PRELUDE = r"""
import bpy
import bmesh
import json
import math
import os
import random
import tempfile
from mathutils import Vector, Euler, Matrix, Quaternion

STUDIO_COLLECTION_NAME = "Studio3D_Scene"


def studio_get_collection():
    scene = bpy.context.scene
    col = bpy.data.collections.get(STUDIO_COLLECTION_NAME)
    if col is None:
        col = bpy.data.collections.new(STUDIO_COLLECTION_NAME)
        scene.collection.children.link(col)
    return col


def studio_clear_scene():
    # Safe cleanup WITHOUT bpy.ops.wm.read_factory_settings (keeps mcp-for-blender add-on alive!)
    scene = bpy.context.scene
    for obj in list(scene.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for col in list(bpy.data.collections):
        if col.name == STUDIO_COLLECTION_NAME or len(col.objects) == 0:
            try:
                bpy.data.collections.remove(col)
            except Exception:
                pass
    for mesh in list(bpy.data.meshes):
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    for mat in list(bpy.data.materials):
        if mat.users == 0:
            bpy.data.materials.remove(mat)
    for light in list(bpy.data.lights):
        if light.users == 0:
            bpy.data.lights.remove(light)
    for cam in list(bpy.data.cameras):
        if cam.users == 0:
            bpy.data.cameras.remove(cam)
    for crv in list(bpy.data.curves):
        if crv.users == 0:
            bpy.data.curves.remove(crv)
    for act in list(bpy.data.actions):
        if act.users == 0:
            bpy.data.actions.remove(act)
    hint = globals().get("__studio_cfg_blend_hint")
    if hint:
        vars_path = os.path.join(os.path.dirname(hint), "step_vars.json")
        if os.path.exists(vars_path):
            try:
                os.unlink(vars_path)
            except OSError:
                pass
    return studio_get_collection()


def _studio_emit(kind, name, extra=None):
    try:
        payload = {"kind": str(kind), "name": str(name)}
        if extra:
            payload.update(extra)
        print("__PRISM_STUDIO3D_EVENT__:" + json.dumps(payload), flush=True)
    except Exception:
        pass


def studio_link(obj):
    col = studio_get_collection()
    if obj.name not in col.objects:
        col.objects.link(obj)
    for parent_col in list(obj.users_collection):
        if parent_col != col:
            parent_col.objects.unlink(obj)
    _studio_emit("object", obj.name, {"obj_type": getattr(obj, "type", "MESH")})
    return obj


def _studio_rgba(val, fallback=(0.6, 0.6, 0.6)):
    if isinstance(val, (tuple, list)) and len(val) >= 3:
        r, g, b = float(val[0]), float(val[1]), float(val[2])
        a = float(val[3]) if len(val) >= 4 else 1.0
        return (max(0.0, min(1.0, r)), max(0.0, min(1.0, g)), max(0.0, min(1.0, b)), max(0.0, min(1.0, a)))
    return (float(fallback[0]), float(fallback[1]), float(fallback[2]), 1.0)


def studio_material(
    name,
    rgb=(0.6, 0.6, 0.6),
    roughness=0.45,
    metallic=0.0,
    transmission=0.0,
    emission=0.0,
    subsurface=0.0,
    coat=0.0,
    **extra,
):
    if "color" in extra and rgb == (0.6, 0.6, 0.6):
        rgb = extra["color"]
    elif "base_color" in extra and rgb == (0.6, 0.6, 0.6):
        rgb = extra["base_color"]
    if "emission_strength" in extra and not emission:
        emission = extra["emission_strength"]
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name=name)
    mat.use_nodes = True
    color = _studio_rgba(rgb)
    mat.diffuse_color = color
    if isinstance(emission, (tuple, list)) and len(emission) >= 3:
        em_color = _studio_rgba(emission, fallback=(0.0, 0.0, 0.0))
        peak = max(em_color[0], em_color[1], em_color[2])
        em_strength = float(extra.get("emission_strength", peak * 2.5 if peak > 1e-4 else 0.0))
    else:
        em_color = _studio_rgba(extra["emission_color"], fallback=color[:3]) if "emission_color" in extra else color
        em_strength = float(emission or 0.0)
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is not None:
        mapping = {
            "Base Color": color,
            "Roughness": float(roughness),
            "Metallic": float(metallic),
            "Transmission Weight": float(transmission),
            "Emission Color": em_color,
            "Emission Strength": em_strength,
            "Subsurface Weight": float(subsurface),
            "Coat Weight": float(coat),
        }
        for key, val in mapping.items():
            inp = bsdf.inputs.get(key)
            if inp is not None:
                inp.default_value = val
    _studio_emit("material", mat.name)
    return mat


def studio_assign_material(obj, mat):
    if obj is None or mat is None or getattr(obj, "data", None) is None or not hasattr(obj.data, "materials"):
        return
    if len(obj.data.materials) == 0:
        obj.data.materials.append(mat)
    else:
        obj.data.materials[0] = mat


def studio_smooth(obj, smooth=True):
    if obj is None or getattr(obj, "type", None) != "MESH" or not obj.data:
        return
    mesh = obj.data
    if hasattr(mesh, "polygons"):
        mesh.polygons.foreach_set("use_smooth", [bool(smooth)] * len(mesh.polygons))
        mesh.update()


def studio_scene_stats():
    depsgraph = bpy.context.evaluated_depsgraph_get()
    total_tris = 0
    mesh_objects = 0
    min_v = Vector((1e9, 1e9, 1e9))
    max_v = Vector((-1e9, -1e9, -1e9))
    has_bounds = False
    for obj in bpy.context.scene.objects:
        if obj.type != "MESH" or obj.hide_viewport or obj.hide_render:
            continue
        mesh_objects += 1
        eval_obj = obj.evaluated_get(depsgraph)
        try:
            temp_mesh = eval_obj.to_mesh()
            temp_mesh.calc_loop_triangles()
            total_tris += len(temp_mesh.loop_triangles)
            eval_obj.to_mesh_clear()
        except Exception:
            total_tris += sum(max(1, len(p.vertices) - 2) for p in obj.data.polygons)
        for corner in obj.bound_box:
            wc = obj.matrix_world @ Vector(corner)
            min_v.x = min(min_v.x, wc.x)
            min_v.y = min(min_v.y, wc.y)
            min_v.z = min(min_v.z, wc.z)
            max_v.x = max(max_v.x, wc.x)
            max_v.y = max(max_v.y, wc.y)
            max_v.z = max(max_v.z, wc.z)
            has_bounds = True
    if not has_bounds:
        bounds_m = [0.0, 0.0, 0.0]
        center_m = [0.0, 0.0, 0.0]
    else:
        size = max_v - min_v
        center = (max_v + min_v) * 0.5
        bounds_m = [round(size.x, 4), round(size.y, 4), round(size.z, 4)]
        center_m = [round(center.x, 4), round(center.y, 4), round(center.z, 4)]
    bone_count = sum(len(o.data.bones) for o in bpy.context.scene.objects if o.type == "ARMATURE" and o.data)
    anim_names = sorted({
        strip.action.name
        for o in bpy.context.scene.objects
        if o.animation_data and o.animation_data.nla_tracks
        for tr in o.animation_data.nla_tracks
        for strip in tr.strips
        if strip.action is not None
    })
    return {
        "triangles": int(total_tris),
        "mesh_objects": int(mesh_objects),
        "total_objects": int(len(bpy.context.scene.objects)),
        "bounds_m": bounds_m,
        "center_m": center_m,
        "bone_count": int(bone_count),
        "animation_names": anim_names,
    }


def studio_export_preview_glb(target_glb_path, max_tris=150000):
    os.makedirs(os.path.dirname(target_glb_path), exist_ok=True)
    stats = studio_scene_stats()
    has_armature = any(o.type == "ARMATURE" for o in bpy.context.scene.objects)
    temp_mods = []
    if (not has_armature) and stats["triangles"] > max_tris and stats["triangles"] > 0:
        ratio = max(0.08, min(0.95, float(max_tris) / float(stats["triangles"])))
        for obj in bpy.context.scene.objects:
            if obj.type == "MESH" and not obj.hide_viewport and len(obj.data.polygons) > 500:
                mod = obj.modifiers.new(name="__StudioPreviewDecimate__", type="DECIMATE")
                mod.ratio = ratio
                temp_mods.append((obj, mod.name))
    fd, tmp_glb = tempfile.mkstemp(
        prefix=".preview_", suffix=".glb", dir=os.path.dirname(target_glb_path)
    )
    os.close(fd)
    try:
        export_kwargs = {
            "filepath": tmp_glb,
            "export_format": "GLB",
            "export_yup": True,
            "export_apply": (not has_armature),
            "export_skins": True,
            "export_animations": True,
            "export_nla_strips": True,
            "export_materials": "EXPORT",
            "export_cameras": False,
            "export_lights": False,
        }
        try:
            bpy.ops.export_scene.gltf(**export_kwargs)
        except TypeError:
            for opt in ("export_lights", "export_nla_strips"):
                export_kwargs.pop(opt, None)
            bpy.ops.export_scene.gltf(**export_kwargs)
        os.replace(tmp_glb, target_glb_path)
    finally:
        for obj, mod_name in temp_mods:
            mod = obj.modifiers.get(mod_name)
            if mod is not None:
                obj.modifiers.remove(mod)
        if os.path.exists(tmp_glb):
            try:
                os.unlink(tmp_glb)
            except OSError:
                pass
    return stats


def studio_export_rigged_fbx(fbx_rel_path="master/rigged.fbx"):
    hint = globals().get("__studio_cfg_blend_hint")
    if not hint:
        return None
    target = os.path.join(os.path.dirname(os.path.dirname(hint)), fbx_rel_path)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    fd_f, tmp_fbx = tempfile.mkstemp(prefix=".rig_", suffix=".fbx", dir=os.path.dirname(target))
    os.close(fd_f)
    try:
        bpy.ops.export_scene.fbx(filepath=tmp_fbx, use_selection=False, add_leaf_bones=False, bake_anim=True)
        os.replace(tmp_fbx, target)
        return target
    finally:
        if os.path.exists(tmp_fbx):
            try:
                os.unlink(tmp_fbx)
            except OSError:
                pass


def studio_iter_fcurves(action):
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


def studio_smooth_action(action, interpolation="BEZIER", handle_type="AUTO_CLAMPED"):
    for fc in studio_iter_fcurves(action):
        for kp in fc.keyframe_points:
            kp.interpolation = interpolation
            kp.handle_left_type = handle_type
            kp.handle_right_type = handle_type
    return action


def _studio_camera_is_animated(cam):
    if cam is None:
        return False
    if cam.animation_data and (cam.animation_data.action or cam.animation_data.drivers):
        return True
    if len(cam.constraints) > 0:
        return True
    par = cam.parent
    while par is not None:
        if par.animation_data and (par.animation_data.action or par.animation_data.drivers):
            return True
        if len(par.constraints) > 0:
            return True
        par = par.parent
    return False


def studio_ensure_camera(camera_pose=None):
    scene = bpy.context.scene
    cam = scene.camera
    if cam is None or cam.type != "CAMERA":
        cam_data = bpy.data.cameras.new("Studio3D_Camera")
        cam_data.lens = 45.0
        cam = bpy.data.objects.new("Studio3D_Camera", cam_data)
        studio_link(cam)
        scene.camera = cam
    if camera_pose and isinstance(camera_pose, dict):
        pos = camera_pose.get("position")
        tgt = camera_pose.get("target")
        if pos and tgt and len(pos) == 3 and len(tgt) == 3:
            # Convert Three.js Y-up meters (x, y, z) -> Blender Z-up meters (x, -z, y)
            b_pos = Vector((float(pos[0]), -float(pos[2]), float(pos[1])))
            b_tgt = Vector((float(tgt[0]), -float(tgt[2]), float(tgt[1])))
            cam.location = b_pos
            direction = b_tgt - b_pos
            if direction.length > 1e-4:
                cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
            if camera_pose.get("fov"):
                cam.data.lens_unit = "FOV"
                cam.data.angle = math.radians(max(18.0, min(90.0, float(camera_pose["fov"]))))
            cam.data.clip_end = max(float(cam.data.clip_end), 2500.0)
            return cam
    if _studio_camera_is_animated(cam):
        # Preserve animated FPV / spline cameras without clobbering keyframes or constraints!
        cam.data.clip_start = min(float(cam.data.clip_start), 0.1)
        cam.data.clip_end = max(float(cam.data.clip_end), 2500.0)
        return cam
    stats = studio_scene_stats()
    # Frame around the actual subject, excluding wide ground/floor planes (EN + IT) so hero renders stay tight!
    _floor_tokens = (
        "studio_floor", "groundfloor", "ground_floor", "cyclorama", "backdrop",
        "pavimento", "terreno", "suolo", "sfondo", "piano_studio", "studio_plane",
    )
    subj_min = Vector((1e9, 1e9, 1e9))
    subj_max = Vector((-1e9, -1e9, -1e9))
    has_subj = False
    for obj in bpy.context.scene.objects:
        if obj.type != "MESH" or obj.hide_viewport or obj.hide_render:
            continue
        low = obj.name.lower()
        if any(tok in low for tok in _floor_tokens) or low in ("floor", "ground", "plane"):
            continue
        o_min = Vector((1e9, 1e9, 1e9))
        o_max = Vector((-1e9, -1e9, -1e9))
        for corner in obj.bound_box:
            wc = obj.matrix_world @ Vector(corner)
            o_min.x, o_min.y, o_min.z = min(o_min.x, wc.x), min(o_min.y, wc.y), min(o_min.z, wc.z)
            o_max.x, o_max.y, o_max.z = max(o_max.x, wc.x), max(o_max.y, wc.y), max(o_max.z, wc.z)
        o_sz = o_max - o_min
        # Skip huge thin floor sheets even if given a custom name
        if max(o_sz.x, o_sz.y) > 8.0 and o_sz.z < 0.08 * max(o_sz.x, o_sz.y):
            continue
        subj_min.x = min(subj_min.x, o_min.x)
        subj_min.y = min(subj_min.y, o_min.y)
        subj_min.z = min(subj_min.z, o_min.z)
        subj_max.x = max(subj_max.x, o_max.x)
        subj_max.y = max(subj_max.y, o_max.y)
        subj_max.z = max(subj_max.z, o_max.z)
        has_subj = True
    if has_subj:
        size = subj_max - subj_min
        center = (subj_max + subj_min) * 0.5
        cx, cy, cz = center.x, center.y, center.z
        bx, by, bz = size.x, size.y, size.z
    else:
        cx, cy, cz = stats["center_m"]
        bx, by, bz = stats["bounds_m"]
    radius = max(0.6, math.sqrt(bx * bx + by * by + bz * bz) * 0.5)
    target = Vector((cx, cy, max(cz, radius * 0.25)))
    cam.location = target + Vector((radius * 1.35, -radius * 1.75, radius * 0.85))
    cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
    cam.data.clip_start = min(float(cam.data.clip_start), 0.1)
    cam.data.clip_end = max(float(cam.data.clip_end), radius * 15.0, 500.0)
    return cam


def studio_configure_render(style="cycles", samples=32, width=1024, height=640, camera_pose=None):
    scene = bpy.context.scene
    studio_ensure_camera(camera_pose=camera_pose)
    scene.render.resolution_x = int(width)
    scene.render.resolution_y = int(height)
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    try:
        scene.view_settings.view_transform = "AgX"
        scene.view_settings.look = "AgX - Medium High Contrast" if style in ("cycles", "cad") else "AgX - Base Contrast"
    except Exception:
        try:
            scene.view_settings.view_transform = "Filmic"
        except Exception:
            pass
    device_used = "CPU"
    if style == "anime":
        for engine_name in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
            try:
                scene.render.engine = engine_name
                device_used = engine_name
                break
            except Exception:
                continue
        if hasattr(scene, "eevee") and hasattr(scene.eevee, "taa_render_samples"):
            scene.eevee.taa_render_samples = max(16, int(samples))
    else:
        scene.render.engine = "CYCLES"
        scene.cycles.samples = max(12, int(samples))
        scene.cycles.use_adaptive_sampling = True
        scene.cycles.use_denoising = True
        try:
            prefs = bpy.context.preferences.addons["cycles"].preferences
            chosen_backend = None
            for backend in ("OPTIX", "CUDA", "METAL", "HIP", "ONEAPI"):
                try:
                    prefs.compute_device_type = backend
                    prefs.get_devices()
                    gpu_devs = [d for d in prefs.devices if d.type == backend]
                    if gpu_devs:
                        for d in prefs.devices:
                            d.use = (d.type == backend)
                        chosen_backend = backend
                        break
                except Exception:
                    continue
            if chosen_backend:
                scene.cycles.device = "GPU"
                device_used = f"CYCLES_{chosen_backend}"
            else:
                scene.cycles.device = "CPU"
                device_used = "CYCLES_CPU"
        except Exception:
            scene.cycles.device = "CPU"
            device_used = "CYCLES_CPU"
    return device_used
"""


# ---------------------------------------------------------------------------
# Procedural Fallback / Guided Blueprint Planner (Zero-LLM Ready + Blender 5.3 Tested)
# ---------------------------------------------------------------------------

def _style_palette(style: Studio3DStyle) -> dict[str, Any]:
    palettes: dict[str, dict[str, Any]] = {
        "cycles": {
            "primary": (0.62, 0.56, 0.49),
            "accent": (0.76, 0.52, 0.24),
            "dark": (0.14, 0.15, 0.17),
            "roughness": 0.38,
            "metallic": 0.15,
            "world": (0.04, 0.045, 0.055),
            "key_power": 380.0,
            "fill_power": 130.0,
            "rim_power": 240.0,
        },
        "animation": {
            "primary": (0.28, 0.58, 0.78),
            "accent": (0.94, 0.52, 0.28),
            "dark": (0.16, 0.21, 0.30),
            "roughness": 0.42,
            "metallic": 0.05,
            "world": (0.06, 0.08, 0.12),
            "key_power": 420.0,
            "fill_power": 180.0,
            "rim_power": 320.0,
        },
        "anime": {
            "primary": (0.86, 0.36, 0.52),
            "accent": (0.32, 0.84, 0.76),
            "dark": (0.12, 0.12, 0.20),
            "roughness": 0.72,
            "metallic": 0.0,
            "world": (0.08, 0.07, 0.14),
            "key_power": 520.0,
            "fill_power": 210.0,
            "rim_power": 360.0,
        },
        "low-poly": {
            "primary": (0.42, 0.68, 0.44),
            "accent": (0.88, 0.68, 0.28),
            "dark": (0.22, 0.24, 0.26),
            "roughness": 0.62,
            "metallic": 0.05,
            "world": (0.05, 0.06, 0.07),
            "key_power": 360.0,
            "fill_power": 160.0,
            "rim_power": 220.0,
        },
        "cad": {
            "primary": (0.72, 0.75, 0.79),
            "accent": (0.12, 0.56, 0.82),
            "dark": (0.10, 0.11, 0.13),
            "roughness": 0.24,
            "metallic": 0.78,
            "world": (0.07, 0.075, 0.085),
            "key_power": 450.0,
            "fill_power": 220.0,
            "rim_power": 300.0,
        },
    }
    return palettes.get(style, palettes["cycles"])


def build_procedural_plan(
    prompt: str,
    *,
    style: Studio3DStyle = "cycles",
    mode: Studio3DMode = "auto",
    skill_id: str = "full-asset",
    engine: Studio3DEngine = "auto",
    include_blender_lookdev: bool = True,
    auto_rig: bool = False,
    unirig_available: bool | None = None,
) -> dict[str, Any]:
    """Generate a deterministic pipeline plan (Blender, SolidCraft, MapAnything, Hunyuan3D, + optional Auto-Rig)."""
    resolved_mode = resolve_modeling_mode(mode, prompt, skill_id)
    want_rig = bool(auto_rig or skill_id == "character-rig")
    unirig_ready = (
        studio3d_runtimes.resolve_pack_python("unirig") is not None
        if unirig_available is None
        else unirig_available
    )
    resolved_engine = resolve_geometry_engine(
        engine,
        mode=resolved_mode,
        style=style,
        skill_id=skill_id,
    )
    if resolved_engine == "mapanything":
        has_blender = find_blender_executable() is not None or probe_mcp_live()["connected"]
        steps: list[dict[str, Any]] = [
            {
                "id": "mapanything_recon",
                "kind": "mapanything",
                "title": "Ricostruzione Metrica · MapAnything",
                "description": "Inferenza depth, pose camera e mesh metrica .glb (Apache-2.0 · CUDA/MPS).",
                "checkpoint": studio3d_runtimes.MAPANYTHING_ALLOWED_CHECKPOINT,
                "code": "# Worker isolato Python 3.12 · facebook/map-anything-apache",
            }
        ]
        if include_blender_lookdev and has_blender:
            steps.extend(
                neural_3d.build_mapanything_blender_handoff_steps(
                    recon_glb_rel_path="steps/001_mapanything_recon.glb",
                    poses_rel_path="cameras/poses.json",
                    style=style,
                )
            )
        return {
            "summary": f"Piano MapAnything (Apache-2.0) + Camera Match Blender per: {prompt.strip()[:120]}",
            "resolved_mode": "box",
            "resolved_engine": "mapanything",
            "uses_gpu": True,
            "style": style,
            "skill_id": skill_id,
            "source": "procedural",
            "steps": steps,
        }

    if resolved_engine == "hunyuan3d":
        has_blender = find_blender_executable() is not None or probe_mcp_live()["connected"]
        steps = [
            {
                "id": "hunyuan_shape",
                "kind": "hunyuan3d_shape",
                "title": "Hunyuan3D · Stage 1 Shape (~10 GiB)",
                "description": "Generazione mesh neurale in processo isolato Python 3.10 con rilascio OS VRAM a fine fase.",
                "code": "# Worker isolato Python 3.10 · Hunyuan3D-DiT Shape (Stage 1/2)",
            },
            {
                "id": "hunyuan_paint",
                "kind": "hunyuan3d_paint",
                "title": "Hunyuan3D · Stage 2 Paint PBR",
                "description": "Sintesi texture PBR in nuovo processo isolato (auto low-VRAM su GPU < 22 GiB).",
                "code": "# Worker isolato Python 3.10 · Hunyuan3D-Paint PBR (Stage 2/2)",
            },
        ]
        if want_rig:
            if unirig_ready:
                steps.append({
                    "id": "rigging",
                    "kind": "unirig",
                    "title": "Auto-Rigging Neurale · UniRig",
                    "description": "Predizione scheletro + skinning weights (UniRig MIT · Python 3.11) + export FBX.",
                    "code": "# Worker isolato Python 3.11 · VAST-AI-Research/UniRig",
                })
            elif has_blender:
                tpl = rigging_3d.detect_rig_template(prompt, "sculpt")
                steps.append({
                    "id": "rigging",
                    "kind": "blender",
                    "title": "Auto-Rigging & Animazione Test",
                    "description": "Armatura Blender Rigify-compatibile, skin weights, clip TPose/Idle e export FBX.",
                    "cad_glb_rel_path": "steps/002_hunyuan_paint.glb",
                    "code": rigging_3d.build_blender_autorig_step_code(template=tpl, style=style),
                })
        if include_blender_lookdev and has_blender:
            src_glb = f"steps/{len(steps):03d}_{steps[-1]['id']}.glb"
            steps.extend(
                rigging_3d.build_unirig_blender_handoff_steps(rigged_glb_rel_path=src_glb, style=style)
                if (want_rig and unirig_ready)
                else neural_3d.build_hunyuan_blender_handoff_steps(textured_glb_rel_path=src_glb, style=style)
            )
        return {
            "summary": f"Piano Hunyuan3D-2.1 2-Stage{' + Auto-Rig' if want_rig else ''} + Blender Cycles per: {prompt.strip()[:120]}",
            "resolved_mode": "sculpt",
            "resolved_engine": "hunyuan3d",
            "auto_rig": want_rig,
            "uses_gpu": True,
            "style": style,
            "skill_id": skill_id,
            "source": "procedural",
            "steps": steps,
        }

    if resolved_engine == "solidcraft":
        cad_steps = solidcraft_engine.build_solidcraft_cad_steps(prompt, style=style, skill_id=skill_id)
        has_blender = find_blender_executable() is not None or probe_mcp_live()["connected"]
        steps = list(cad_steps)
        uses_gpu = False
        if include_blender_lookdev and has_blender:
            steps.extend(
                solidcraft_engine.build_blender_cad_handoff_steps(
                    cad_glb_rel_path="steps/002_cad_features.glb",
                    style=style,
                )
            )
            uses_gpu = True
        return {
            "summary": (
                f"Piano CAD B-Rep SolidCraft (0 VRAM{' + Handoff Blender Cycles' if uses_gpu else ''}) "
                f"per: {prompt.strip()[:120]}"
            ),
            "resolved_mode": "box",
            "resolved_engine": "solidcraft",
            "uses_gpu": uses_gpu,
            "style": style,
            "skill_id": skill_id,
            "source": "procedural",
            "steps": steps,
        }

    pal = _style_palette(style)
    is_low_poly = style == "low-poly"
    flat_flag = "False" if is_low_poly else "True"

    if skill_id == "character-rig":
        tpl = rigging_3d.detect_rig_template(prompt, "sculpt")
        char_blockout = rigging_3d.build_character_blockout_code(style=style)
        rig_step = (
            {
                "id": "rigging",
                "kind": "unirig",
                "title": "Auto-Rigging Neurale · UniRig",
                "description": "Predizione scheletro + skin weights UniRig (Python 3.11) + export FBX.",
                "code": "# Worker isolato Python 3.11 · UniRig",
            }
            if unirig_ready
            else {
                "id": "rigging",
                "kind": "blender",
                "title": "Auto-Rigging & Clip Test",
                "description": "Armatura bipede 15 ossa, skinning automatico, clip TPose/Idle_Breath + FBX.",
                "code": rigging_3d.build_blender_autorig_step_code(template=tpl, style=style),
            }
        )
        char_mat_code = f"""
mat_suit = studio_material("Char_Primary", {pal['primary']}, roughness={pal['roughness']}, metallic={pal['metallic']}, coat=0.2)
mat_trim = studio_material("Char_Accent", {pal['accent']}, roughness={max(0.16, pal['roughness'] - 0.14)}, metallic=0.45)
mat_boots = studio_material("Char_Dark", {pal['dark']}, roughness=0.48, metallic=0.22)
for obj in list(bpy.context.scene.objects):
    if obj.type != "MESH":
        continue
    low = obj.name.lower()
    if "foot" in low or "lowerleg" in low or "pelvis" in low:
        studio_assign_material(obj, mat_boots)
    elif "shoulder" in low or "hand" in low or "head" in low:
        studio_assign_material(obj, mat_trim)
    else:
        studio_assign_material(obj, mat_suit)
""".strip()
        char_light_code = f"""
bpy.ops.mesh.primitive_cylinder_add(vertices=64, radius=5.5, depth=0.04, location=(0.0, 0.0, -0.02))
floor = studio_link(bpy.context.active_object)
floor.name = "Studio_Floor"
studio_assign_material(floor, studio_material("Studio_Floor_Mat", (0.11, 0.12, 0.13), roughness=0.72, metallic=0.05))
scene = bpy.context.scene
scene.world = bpy.data.worlds.get("Studio3D_World") or bpy.data.worlds.new("Studio3D_World")
scene.world.use_nodes = True
bg = scene.world.node_tree.nodes.get("Background")
if bg is not None:
    bg.inputs["Color"].default_value = ({pal['world'][0]}, {pal['world'][1]}, {pal['world'][2]}, 1.0)
    bg.inputs["Strength"].default_value = 0.70
for name, loc, pwr, col in (
    ("Key_Light", (2.6, -3.0, 3.0), {pal['key_power']}, (1.0, 0.94, 0.86)),
    ("Fill_Light", (-3.0, -2.0, 1.9), {pal['fill_power']}, (0.76, 0.86, 1.0)),
    ("Rim_Light", (-1.2, 2.9, 2.7), {pal['rim_power']}, (0.95, 0.88, 1.0)),
):
    ld = bpy.data.lights.new(name=name, type="AREA")
    ld.energy, ld.size, ld.color = pwr, 1.9, col
    lo = bpy.data.objects.new(name=name, object_data=ld)
    studio_link(lo)
    lo.location = Vector(loc)
    lo.rotation_euler = (Vector((0.0, 0.0, 0.95)) - lo.location).to_track_quat("-Z", "Y").to_euler()
studio_ensure_camera()
""".strip()
        return {
            "summary": f"Personaggio animabile + Auto-Rig ({'UniRig' if unirig_ready else 'Blender Auto-Rig'}) per: {prompt.strip()[:120]}",
            "resolved_mode": "sculpt",
            "resolved_engine": "blender",
            "auto_rig": True,
            "uses_gpu": True,
            "style": style,
            "skill_id": skill_id,
            "source": "procedural",
            "steps": [
                {
                    "id": "blockout",
                    "kind": "blender",
                    "title": "Personaggio T-Pose",
                    "description": "Silhouette umanoide in T-Pose centrata su Z=0 pronta per il rigging.",
                    "code": char_blockout,
                },
                rig_step,
                {
                    "id": "materials",
                    "kind": "blender",
                    "title": "Materiali PBR Personaggio",
                    "description": f"Shader Principled BSDF per stile {style} preservando armatura e skin weights.",
                    "cad_glb_rel_path": "steps/002_rigging.glb" if unirig_ready else None,
                    "code": (
                        f"studio_clear_scene()\nbpy.ops.import_scene.gltf(filepath=__studio_cad_glb_path)\n{char_mat_code}"
                        if unirig_ready
                        else char_mat_code
                    ),
                },
                {
                    "id": "lighting",
                    "kind": "blender",
                    "title": "Illuminazione & Render Cycles",
                    "description": "Luci 3-point, fondale studio e render finale Cycles AgX.",
                    "code": char_light_code,
                },
            ],
        }

    if resolved_mode == "sculpt":
        step1_code = f"""
studio_clear_scene()
# Base pedestal for grounding at Z=0
bpy.ops.mesh.primitive_cylinder_add(vertices={16 if is_low_poly else 48}, radius=0.95, depth=0.14, location=(0.0, 0.0, 0.07))
pedestal = studio_link(bpy.context.active_object)
pedestal.name = "Base_Plinth"

# Primary organic torso / core silhouette
bpy.ops.mesh.primitive_ico_sphere_add(subdivisions={2 if is_low_poly else 4}, radius=0.58, location=(0.0, 0.0, 0.82))
core = studio_link(bpy.context.active_object)
core.name = "Organic_Core"
core.scale = (0.95, 0.78, 1.18)

# Secondary organic crown / crest volume
bpy.ops.mesh.primitive_ico_sphere_add(subdivisions={2 if is_low_poly else 4}, radius=0.38, location=(0.0, -0.08, 1.56))
head = studio_link(bpy.context.active_object)
head.name = "Organic_Crest"
head.scale = (0.92, 0.98, 1.08)

# Asymmetric sculpted shoulder / wing sweep volumes
for side, sign in (("L", -1.0), ("R", 1.0)):
    bpy.ops.mesh.primitive_uv_sphere_add(segments={12 if is_low_poly else 32}, ring_count={8 if is_low_poly else 20}, radius=0.28, location=(sign * 0.54, 0.05, 1.05))
    flank = studio_link(bpy.context.active_object)
    flank.name = f"Organic_Flank_{{side}}"
    flank.scale = (0.85, 0.65, 1.35)
    flank.rotation_euler = (0.18, sign * -0.32, sign * 0.22)
"""
        step2_code = f"""
# Sculpting detail pass: subdivision, voxel/surface smoothness & procedural sculptural displacement
tex = bpy.data.textures.get("Studio3D_SculptTex") or bpy.data.textures.new("Studio3D_SculptTex", type="CLOUDS")
tex.noise_scale = 0.42
tex.noise_depth = 3

for obj in list(bpy.context.scene.objects):
    if obj.type != "MESH":
        continue
    if obj.name == "Base_Plinth":
        bev = obj.modifiers.new("Plinth_Bevel", "BEVEL")
        bev.width = 0.025
        bev.segments = {1 if is_low_poly else 3}
        studio_smooth(obj, {flat_flag})
        continue
    if not {str(is_low_poly)}:
        sub = obj.modifiers.new("Sculpt_Subsurf", "SUBSURF")
        sub.levels = 2
        sub.render_levels = 2
        disp = obj.modifiers.new("Sculpt_Displace", "DISPLACE")
        disp.texture = tex
        disp.strength = 0.055 if obj.name == "Organic_Core" else 0.035
        disp.mid_level = 0.5
        sm = obj.modifiers.new("Sculpt_Smooth", "SMOOTH")
        sm.factor = 0.45
        sm.iterations = 3
    studio_smooth(obj, {flat_flag})

# Sculpted accent halo ring
bpy.ops.mesh.primitive_torus_add(
    major_segments={18 if is_low_poly else 48},
    minor_segments={8 if is_low_poly else 20},
    major_radius=0.52,
    minor_radius=0.045,
    location=(0.0, 0.06, 1.36),
    rotation=(math.radians(68), 0.0, 0.0),
)
accent = studio_link(bpy.context.active_object)
accent.name = "Sculpt_Accent_Halo"
studio_smooth(accent, {flat_flag})
"""
    else:
        step1_code = f"""
studio_clear_scene()
# Hard-surface base deck grounded at Z=0
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.09))
base = studio_link(bpy.context.active_object)
base.name = "Chassis_Base"
base.scale = (1.65, 1.15, 0.18)

# Main architectural / product body volume
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.68))
body = studio_link(bpy.context.active_object)
body.name = "Main_Housing"
body.scale = (1.28, 0.86, 1.02)

# Upper crown bridge
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, -0.04, 1.34))
crown = studio_link(bpy.context.active_object)
crown.name = "Upper_Deck"
crown.scale = (0.96, 0.68, 0.30)

# Twin vertical structural pillars
for side, sign in (("L", -1.0), ("R", 1.0)):
    bpy.ops.mesh.primitive_cylinder_add(vertices={12 if is_low_poly else 32}, radius=0.11, depth=1.22, location=(sign * 0.72, -0.34, 0.76))
    col = studio_link(bpy.context.active_object)
    col.name = f"Pillar_{{side}}"
"""
        step2_code = f"""
# Box Modeling detail pass: structural bevels, recessed focal lens/panel & mechanical accents
for obj in list(bpy.context.scene.objects):
    if obj.type != "MESH":
        continue
    bev = obj.modifiers.new("Precision_Bevel", "BEVEL")
    bev.width = 0.022 if obj.name != "Chassis_Base" else 0.03
    bev.segments = {1 if is_low_poly else 3}
    bev.limit_method = "ANGLE"
    if not {str(is_low_poly)}:
        obj.modifiers.new("Weighted_Normals", "WEIGHTED_NORMAL")
    studio_smooth(obj, {flat_flag})

# Front recessed optical / technical aperture assembly
bpy.ops.mesh.primitive_cylinder_add(
    vertices={16 if is_low_poly else 48},
    radius=0.28,
    depth=0.16,
    location=(0.0, -0.46, 0.76),
    rotation=(math.radians(90), 0.0, 0.0),
)
bezel = studio_link(bpy.context.active_object)
bezel.name = "Accent_Bezel"
bev_b = bezel.modifiers.new("Bezel_Bevel", "BEVEL")
bev_b.width = 0.015
bev_b.segments = {1 if is_low_poly else 3}
studio_smooth(bezel, {flat_flag})

bpy.ops.mesh.primitive_uv_sphere_add(
    segments={14 if is_low_poly else 32},
    ring_count={8 if is_low_poly else 16},
    radius=0.21,
    location=(0.0, -0.49, 0.76),
)
lens = studio_link(bpy.context.active_object)
lens.name = "Optical_Core"
lens.scale = (1.0, 0.42, 1.0)
studio_smooth(lens, {flat_flag})

# Top instrumentation ribs
for idx in range(-2, 3):
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(idx * 0.16, -0.04, 1.52))
    fin = studio_link(bpy.context.active_object)
    fin.name = f"Vent_Fin_{{idx + 2}}"
    fin.scale = (0.045, 0.56, 0.08)
    fin_bev = fin.modifiers.new("Fin_Bevel", "BEVEL")
    fin_bev.width = 0.008
    fin_bev.segments = 2
    studio_smooth(fin, {flat_flag})
"""

    step3_code = f"""
# Physically plausible PBR materials tailored to style='{style}'
mat_primary = studio_material(
    "Studio_Primary", {pal['primary']},
    roughness={pal['roughness']}, metallic={pal['metallic']},
    subsurface={0.18 if resolved_mode == 'sculpt' and style in ('cycles', 'animation') else 0.0},
    coat={0.25 if style in ('cad', 'animation') else 0.05},
)
mat_accent = studio_material(
    "Studio_Accent", {pal['accent']},
    roughness={max(0.14, pal['roughness'] - 0.18)},
    metallic={0.82 if style in ('cycles', 'cad') else 0.25},
    emission={0.45 if style == 'anime' else 0.0},
)
mat_dark = studio_material(
    "Studio_DarkBase", {pal['dark']},
    roughness=0.52, metallic=0.25,
)
mat_glass = studio_material(
    "Studio_Glass", (0.76, 0.90, 0.98),
    roughness=0.08, metallic=0.0, transmission=0.88, coat=0.6,
)

for obj in list(bpy.context.scene.objects):
    if obj.type != "MESH":
        continue
    low = obj.name.lower()
    if "base" in low or "plinth" in low or "chassis" in low or "fin" in low:
        studio_assign_material(obj, mat_dark)
    elif "optical" in low or "glass" in low:
        studio_assign_material(obj, mat_glass)
    elif "accent" in low or "halo" in low or "bezel" in low or "pillar" in low:
        studio_assign_material(obj, mat_accent)
    else:
        studio_assign_material(obj, mat_primary)
"""

    step4_code = f"""
# Studio 3-point lighting, grounded cyclorama floor, AgX world & hero camera framing
bpy.ops.mesh.primitive_cylinder_add(vertices=64, radius=6.5, depth=0.04, location=(0.0, 0.0, -0.02))
floor = studio_link(bpy.context.active_object)
floor.name = "Studio_Floor"
mat_floor = studio_material("Studio_Floor_Mat", (0.11, 0.12, 0.13), roughness=0.72, metallic=0.05)
studio_assign_material(floor, mat_floor)

scene = bpy.context.scene
scene.world = bpy.data.worlds.get("Studio3D_World") or bpy.data.worlds.new("Studio3D_World")
scene.world.use_nodes = True
bg = scene.world.node_tree.nodes.get("Background")
if bg is not None:
    bg.inputs["Color"].default_value = ({pal['world'][0]}, {pal['world'][1]}, {pal['world'][2]}, 1.0)
    bg.inputs["Strength"].default_value = 0.65

def _add_area(name, loc, target, power, size, color):
    ldata = bpy.data.lights.new(name=name, type="AREA")
    ldata.energy = power
    ldata.size = size
    ldata.color = color
    lobj = bpy.data.objects.new(name=name, object_data=ldata)
    studio_link(lobj)
    lobj.location = Vector(loc)
    lobj.rotation_euler = (Vector(target) - lobj.location).to_track_quat("-Z", "Y").to_euler()
    return lobj

_add_area("Key_Light", (2.8, -3.1, 3.2), (0.0, 0.0, 0.8), {pal['key_power']}, 1.9, (1.0, 0.94, 0.86))
_add_area("Fill_Light", (-3.2, -2.1, 1.8), (0.0, 0.0, 0.7), {pal['fill_power']}, 2.8, (0.76, 0.86, 1.0))
_add_area("Rim_Light", (-1.4, 3.0, 2.7), (0.0, 0.0, 0.9), {pal['rim_power']}, 1.5, (0.95, 0.88, 1.0))

studio_ensure_camera()
"""

    summary = (
        f"Piano 3D procedurale ({'Sculpting Organico' if resolved_mode == 'sculpt' else 'Box Modeling'}, "
        f"stile {style}) per: {prompt.strip()[:120]}"
    )
    blender_steps = [
        {
            "id": "blockout",
            "kind": "blender",
            "title": "Blockout & Proporzioni",
            "description": "Volumi primari centrati all'origine e appoggiati su Z=0.",
            "code": step1_code.strip(),
        },
        {
            "id": "detail",
            "kind": "blender",
            "title": "Sculpting & Superfici" if resolved_mode == "sculpt" else "Box Modeling & Dettagli",
            "description": (
                "Suddivisione organica, displacement scultoreo e smooth shading."
                if resolved_mode == "sculpt"
                else "Bevel di precisione, normali pesate e dettagli strutturali."
            ),
            "code": step2_code.strip(),
        },
        {
            "id": "materials",
            "kind": "blender",
            "title": "Materiali PBR",
            "description": f"Shader Principled BSDF calibrati per lo stile {style}.",
            "code": step3_code.strip(),
        },
        {
            "id": "lighting",
            "kind": "blender",
            "title": "Illuminazione & Render",
            "description": "Set luci a 3 punti, fondale studio, inquadratura e render Cycles/EEVEE.",
            "code": step4_code.strip(),
        },
    ]
    if want_rig:
        tpl = rigging_3d.detect_rig_template(prompt, resolved_mode)
        rig_entry = (
            {
                "id": "rigging",
                "kind": "unirig",
                "title": "Auto-Rigging · UniRig",
                "description": "Predizione scheletro + skinning weights UniRig + export FBX.",
                "code": "# Worker isolato Python 3.11 · UniRig",
            }
            if unirig_ready
            else {
                "id": "rigging",
                "kind": "blender",
                "title": "Auto-Rigging & Clip Test",
                "description": "Armatura Blender automatica, skinning weights, clip TPose/Idle + FBX.",
                "code": rigging_3d.build_blender_autorig_step_code(template=tpl, style=style),
            }
        )
        blender_steps.insert(2, rig_entry)
    return {
        "summary": summary,
        "resolved_mode": resolved_mode,
        "resolved_engine": "blender",
        "auto_rig": want_rig,
        "uses_gpu": True,
        "style": style,
        "skill_id": skill_id,
        "source": "procedural",
        "steps": blender_steps,
    }


_STEP_SECTION_RE = re.compile(
    r"^[ \t]*={2,}\s*STEP\s*(\d+)?\s*(?:[:|\-]\s*)?([^\r\n=]+?)\s*={2,}[ \t]*$",
    re.MULTILINE | re.IGNORECASE,
)
_SUMMARY_SECTION_RE = re.compile(
    r"^[ \t]*={2,}\s*SUMMARY\s*={2,}[ \t]*\r?\n([\s\S]*?)(?=^[ \t]*={2,}\s*STEP\b|\Z)",
    re.MULTILINE | re.IGNORECASE,
)
_PY_FENCE_BLOCK_RE = re.compile(
    r"```(?:python|py)?[ \t]*\r?\n([\s\S]*?)(?:\r?\n```|\Z)",
    re.IGNORECASE,
)
_PY_CODE_LINE_RE = re.compile(
    r"^\s*(?:import\s+|from\s+\w|def\s+|class\s+|for\s+|while\s+|if\s+|with\s+|try:|bpy\.|bmesh\.|studio_|[a-zA-Z_]\w*\s*=)"
)


def _strip_thinking(text: str) -> str:
    cleaned = _THINK_RE.sub("", text or "").strip()
    if cleaned.lower().startswith("<think>"):
        # Unclosed <think> prefix before structured output
        for marker in ("=== SUMMARY", "=== STEP", "```python", "```json", "{"):
            idx = cleaned.find(marker)
            if idx >= 0:
                cleaned = cleaned[idx:].strip()
                break
    return cleaned


def _repair_json_text(candidate: str) -> str:
    """Repair common LLM JSON defects: raw control chars inside strings and trailing commas."""
    out: list[str] = []
    in_str = False
    escaped = False
    for ch in candidate:
        if in_str:
            if escaped:
                out.append(ch)
                escaped = False
            elif ch == "\\":
                out.append(ch)
                escaped = True
            elif ch == '"':
                out.append(ch)
                in_str = False
            elif ch == "\n":
                out.append("\\n")
            elif ch == "\r":
                out.append("\\r")
            elif ch == "\t":
                out.append("\\t")
            else:
                out.append(ch)
        else:
            if ch == '"':
                in_str = True
            out.append(ch)
    repaired = "".join(out)
    repaired = re.sub(r",(\s*[}\]])", r"\1", repaired)
    return repaired


def _extract_json_object(text: str) -> dict[str, Any]:
    raw = _strip_thinking(text)
    m = _FENCE_RE.search(raw)
    if m:
        raw = m.group(1).strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("Il modello locale non ha restituito un JSON di piano valido.")
    candidate = raw[start : end + 1]
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError:
        data = json.loads(_repair_json_text(candidate))
    if not isinstance(data, dict):
        raise ValueError("Il piano 3D deve essere un oggetto JSON.")
    return data


def _infer_step_id(header_text: str, idx: int) -> str:
    expected = ("blockout", "detail", "materials", "lighting")
    low = (header_text or "").lower()
    if "blockout" in low or "proporzion" in low or "struttura base" in low:
        return "blockout"
    if "detail" in low or "dettagl" in low or "sculpt" in low or "ornament" in low:
        return "detail"
    if "material" in low or "pbr" in low or "shader" in low or "textur" in low:
        return "materials"
    if "light" in low or "luc" in low or "illumin" in low or "render" in low or "camera" in low:
        return "lighting"
    return expected[min(idx, 3)]


def _extract_code_and_desc(body: str) -> tuple[str, str]:
    body = (body or "").strip()
    if not body:
        return "", ""
    m = _PY_FENCE_BLOCK_RE.search(body)
    if m:
        desc = body[: m.start()].strip()
        desc = re.sub(r"^[#*\-\s]+", "", desc).splitlines()[0].strip() if desc else ""
        code = m.group(1).strip()
        # Strip any accidental stray closing fence
        code = re.sub(r"\r?\n```\s*$", "", code).strip()
        return code, desc[:240]
    # Unfenced fallback: split optional 1-line prose description from raw Python code
    lines = body.splitlines()
    code_start = 0
    for i, line in enumerate(lines):
        if _PY_CODE_LINE_RE.match(line):
            code_start = i
            break
    desc = " ".join(ln.strip(" #*-") for ln in lines[:code_start] if ln.strip()).strip()
    code = "\n".join(lines[code_start:]).strip()
    return code, desc[:240]


def _parse_llm_blender_plan(text: str) -> dict[str, Any]:
    """Parse local-LLM Blender 4-step plans from delimited sections, markdown fences, or JSON fallback."""
    cleaned = _strip_thinking(text)
    if not cleaned:
        raise ValueError("Il modello locale ha restituito una risposta vuota.")

    summary = ""
    sum_m = _SUMMARY_SECTION_RE.search(cleaned)
    if sum_m:
        summary = " ".join(ln.strip(" -#*") for ln in sum_m.group(1).splitlines() if ln.strip())[:240]

    # Strategy 1: Explicit `=== STEP N: id | Title ===` delimited blocks (zero JSON escaping needed!)
    matches = list(_STEP_SECTION_RE.finditer(cleaned))
    if matches:
        steps: list[dict[str, Any]] = []
        for idx, match in enumerate(matches[:4]):
            header = (match.group(2) or "").strip()
            body_start = match.end()
            body_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(cleaned)
            body = cleaned[body_start:body_end]
            code, desc = _extract_code_and_desc(body)
            if not code:
                continue
            parts = [p.strip() for p in re.split(r"\s*\|\s*", header, maxsplit=1) if p.strip()]
            if len(parts) == 2:
                sid = _infer_step_id(parts[0], idx)
                title = parts[1]
            else:
                sid = _infer_step_id(header, idx)
                title = header
            steps.append({
                "id": sid,
                "title": (title or sid.capitalize())[:80],
                "description": desc,
                "code": code,
            })
        if steps:
            return {"summary": summary, "steps": steps}

    # Strategy 2: Markdown headings + fenced ```python``` blocks
    py_blocks = list(re.finditer(r"```(?:python|py)[ \t]*\r?\n([\s\S]*?)(?:\r?\n```|\Z)", cleaned, re.IGNORECASE))
    if py_blocks:
        steps = []
        prev_end = 0
        for idx, bm in enumerate(py_blocks[:4]):
            preamble = cleaned[prev_end : bm.start()].strip()
            prev_end = bm.end()
            heading_lines = [ln.strip(" #*-:`") for ln in preamble.splitlines() if ln.strip()]
            title = heading_lines[-1][:80] if heading_lines else ""
            if idx == 0 and not summary and len(heading_lines) > 1:
                summary = heading_lines[0][:240]
            sid = _infer_step_id(title, idx)
            code = re.sub(r"\r?\n```\s*$", "", bm.group(1)).strip()
            if code:
                steps.append({
                    "id": sid,
                    "title": title or sid.capitalize(),
                    "description": "",
                    "code": code,
                })
        if steps:
            return {"summary": summary, "steps": steps}

    # Strategy 3: Backwards-compatible JSON (with automatic string/comma repair)
    if "{" in cleaned and "}" in cleaned:
        return _extract_json_object(cleaned)

    raise ValueError("Il modello locale non ha prodotto blocchi Python validi (`=== STEP ===` o ```python```).")


def _post_chat_completion(
    chat_url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    *,
    disable_thinking: bool = True,
    timeout: float = 180.0,
) -> dict[str, Any]:
    """Call loopback OpenAI-compatible chat/completions with safe `enable_thinking: False` fallback."""
    req_payload = dict(payload)
    if disable_thinking:
        req_payload["chat_template_kwargs"] = {"enable_thinking": False}
    resp = httpx.post(f"{chat_url}/chat/completions", headers=headers, json=req_payload, timeout=timeout)
    if disable_thinking and resp.status_code in (400, 422):
        # Server or backend does not accept `chat_template_kwargs` — retry cleanly without it
        resp = httpx.post(f"{chat_url}/chat/completions", headers=headers, json=payload, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def plan_with_local_llm(
    *,
    runtime: dict[str, Any],
    prompt: str,
    style: Studio3DStyle,
    mode: Studio3DMode,
    skill_id: str,
    engine: Studio3DEngine = "auto",
    include_blender_lookdev: bool = True,
    auto_rig: bool = False,
    reference: str | None = None,
    references: list[str] | None = None,
) -> dict[str, Any]:
    """Ask Prism's local LLM runtime (loopback only) for a validated Studio 3D plan (Blender or SolidCraft B-Rep)."""
    if httpx is None:
        raise RuntimeError("httpx non disponibile nel runtime Python.")
    endpoint = str(runtime.get("endpoint") or "").strip().rstrip("/")
    url = urlsplit(endpoint)
    if url.scheme != "http" or url.hostname not in {"127.0.0.1", "::1", "localhost"} or not url.port:
        raise ValueError("Studio 3D accetta solo runtime LLM locali su loopback.")

    resolved_mode = resolve_modeling_mode(mode, prompt, skill_id)
    want_rig = bool(auto_rig or skill_id == "character-rig")
    unirig_ready = studio3d_runtimes.resolve_pack_python("unirig") is not None
    resolved_engine = resolve_geometry_engine(engine, mode=resolved_mode, style=style, skill_id=skill_id)
    if resolved_engine in ("mapanything", "hunyuan3d"):
        # Neural pipelines are driven directly by dedicated isolated AI workers (no raw LLM bpy codegen needed)
        return build_procedural_plan(
            prompt,
            style=style,
            mode=mode,
            skill_id=skill_id,
            engine=resolved_engine,
            include_blender_lookdev=include_blender_lookdev,
            auto_rig=want_rig,
        )
    skill = get_skill_by_id(skill_id)
    previs_spec = studio3d_previs.extract_previs_spec(prompt)

    if resolved_engine == "solidcraft":
        system_prompt = (
            "You are a Principal Parametric CAD Engineer using SolidCraft (`solidcraft-cli`) inside Kikkoderiso Prism.\n"
            "Return ONLY raw JSON with keys: `summary` (short Italian string) and `steps` (array of EXACTLY 2 objects).\n"
            "Step 1 id=`cad_base`, Step 2 id=`cad_features`. Each step has `id`, `title`, `description`, and `commands`.\n"
            "`commands` is an array of SolidCraft engine objects: `{\"command\": \"...\", \"params\": {...}}`.\n"
            "ALLOWED COMMANDS: `sketch.create`, `sketch.rectangle.two_point`, `sketch.circle.center_radius`, `sketch.finish`, "
            "`solid.extrude`, `solid.fillet`, `solid.chamfer`, `material.set`.\n"
            "STRICT RULES:\n"
            "1. Dimensions in millimeters. Keep parts grounded at Z=0.\n"
            "2. NEVER emit `file.*`, `export.*`, `import.*`, or filesystem paths — Prism handles GLB/STEP/STL export safely.\n"
            "3. Return ONLY valid JSON with no prose."
        )
        user_text = (
            f"Prompt CAD utente: {prompt}\n"
            f"Stile visivo finale: {style}\n"
            f"Skill ({skill['name']}): {skill['prompt_guidance']}\n"
            "Genera i 2 step incrementali SolidCraft B-Rep (`cad_base` e `cad_features`)."
        )
    else:
        previs_rules = ""
        if previs_spec is not None:
            previs_rules = (
                "\nCINEMATIC PREVIS & ANIMATED CAMERA MODE (ACTIVE):\n"
                f"- Use REAL architectural proportions and scale matching the prompt (grounded at Z=0, centered at X=0, Y=0) "
                f"with REAL open pass-through arches/entrances/corridors and generous interior clearance.\n"
                f"- In STEP 4 (`lighting`), set `bpy.context.scene.frame_start = 1`, `bpy.context.scene.frame_end = {previs_spec['frames']}`, "
                f"`bpy.context.scene.render.fps = {previs_spec['fps']}`, create a 3D Bezier/spline camera path + animated wide-angle FPV camera "
                f"(`lens = {previs_spec['lens_mm']}`, `clip_end = 2500.0`) with smooth non-linear speed-ramp keyframes, continuous banking, and "
                f"collision-free passage through real openings.\n"
                "- NEVER call `bpy.ops.render.render(...)`, NEVER touch `scene.node_tree`, and NEVER write files/JSON/MP4 manually: "
                "Prism Studio 3D automatically executes Step 5 (3D collision QA + EEVEE 1080p RGB PNG, Normalized Depth PNG, Normal EXR, MP4, "
                "Web-Scroll MP4, Camera Trajectory JSON, and Storyboard) immediately after Step 4!\n"
            )
        system_prompt = (
            "You are a Principal Blender 5.3 Technical Director inside Kikkoderiso Prism Studio 3D.\n"
            "Respond ONLY using this exact delimited format (DO NOT wrap Python code in JSON):\n\n"
            "=== SUMMARY ===\n"
            "<1 short Italian sentence describing the 3D scene>\n\n"
            "=== STEP 1: blockout | Blockout & Proporzioni ===\n"
            "<1 short Italian description>\n"
            "```python\n"
            "studio_clear_scene()\n"
            "# Python bpy code creating primary silhouette volumes\n"
            "```\n\n"
            "=== STEP 2: detail | Dettagli & Rifinitura ===\n"
            "<1 short Italian description>\n"
            "```python\n"
            "# Python bpy code adding recognizable architectural/organic details\n"
            "```\n\n"
            "=== STEP 3: materials | Materiali PBR ===\n"
            "<1 short Italian description>\n"
            "```python\n"
            "# Python bpy code assigning PBR or neutral greybox/clay materials with studio_material() & studio_assign_material()\n"
            "```\n\n"
            "=== STEP 4: lighting | Illuminazione, Camera & Render ===\n"
            "<1 short Italian description>\n"
            "```python\n"
            "# Python bpy code adding grounded floor, sun/studio lights, animated camera if requested, and calling studio_ensure_camera()\n"
            "```\n\n"
            "STRICT BLENDER 5.3 RULES:\n"
            "1. NEVER call `bpy.ops.wm.read_factory_settings()`, `bpy.ops.render.render()`, `bpy.ops.wm.save_as_mainfile()`, "
            "`os.system`, `subprocess`, `shutil`, `socket`, `eval`, `exec`.\n"
            "2. Helpers already in scope: `bpy`, `bmesh`, `math`, `random`, `Vector`, `Euler`, `Matrix`, "
            "`studio_clear_scene()`, `studio_link(obj)`, `studio_iter_fcurves(action)`, `studio_smooth_action(action)`, "
            "`studio_material(name, rgb, roughness=0.45, metallic=0.0, transmission=0.0, emission=0.0, subsurface=0.0, coat=0.0)`, "
            "`studio_assign_material(obj, mat)`, `studio_smooth(obj, smooth=True)`, `studio_ensure_camera()`.\n"
            "3. Blender 5.3 compatibility: NEVER access `mesh.use_auto_smooth` (removed in 4.1+), NEVER use `'BLENDER_EEVEE_NEXT'` "
            "(renamed to `'BLENDER_EEVEE'`), NEVER access `action.fcurves`, `fc.interpolation`, or `kp.handle_type` directly "
            "(always call `studio_smooth_action(cam.animation_data.action)`), "
            "NEVER access `scene.node_tree` (removed in 5.0+). Prefer `studio_material(...)` over manual BSDF socket lookups.\n"
            "4. Faithfully model the ACTUAL subject requested by the user with distinct named parts (`obj.name = '...'`) "
            "linked via `studio_link(obj)`, grounded flush at Z=0, centered on X=0, Y=0. "
            "Compute exact flush contact Z coordinates so walls, columns, arches, roofs, steps, and details touch cleanly with zero floating parts.\n"
            "5. Keep each step concise (25–110 lines of clean Python) so all 4 steps complete cleanly with zero syntax errors.\n"
            "6. Each step executes in an isolated Python process opening the `.blend` saved by the previous step: always retrieve "
            "objects/materials via `bpy.data.objects` / `bpy.data.materials.get(...)` or `studio_material(...)` and never rely on "
            "custom helper functions defined only in an earlier step."
            f"{previs_rules}"
        )
        user_text = (
            f"Prompt utente: {prompt}\n"
            f"Modalità di modellazione: {'Sculpting Organico (subsurf/displacement/smooth)' if resolved_mode == 'sculpt' else 'Box Modeling (BMesh/bevel/hard-surface)'}\n"
            f"Stile visivo: {style}\n"
            f"Skill selezionata ({skill['name']}): {skill['prompt_guidance']}\n"
            "Genera tutti e 4 gli step incrementali nel formato `=== STEP N: id | Titolo ===` con codice Python pulito."
        )

    merged_refs: list[str] = []
    for candidate in ([reference] if reference else []) + list(references or []):
        cleaned_ref = (candidate or "").strip()
        if cleaned_ref and cleaned_ref not in merged_refs:
            merged_refs.append(cleaned_ref)
        if len(merged_refs) >= 5:
            break

    chat_url = endpoint if endpoint.endswith("/v1") else f"{endpoint}/v1"
    headers = {"Content-Type": "application/json"}
    token = str(runtime.get("token") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    def _build_user_content(imgs: list[str]) -> Any:
        if not imgs or not runtime.get("vision"):
            return user_text
        parts: list[dict[str, Any]] = [{"type": "text", "text": user_text}]
        for img_uri in imgs:
            parts.append({"type": "image_url", "image_url": {"url": img_uri}})
        return parts

    image_attempts: list[list[str]] = [merged_refs] if (merged_refs and runtime.get("vision")) else [[]]
    if len(merged_refs) > 1 and runtime.get("vision"):
        image_attempts.append([merged_refs[0]])
        image_attempts.append([])
    elif len(merged_refs) == 1 and runtime.get("vision"):
        image_attempts.append([])

    started = time.perf_counter()
    data: dict[str, Any] | None = None
    last_http_exc: Exception | None = None
    for attempt_imgs in image_attempts:
        try:
            data = _post_chat_completion(
                chat_url,
                headers,
                {
                    "model": runtime.get("model") or "prism-local",
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": _build_user_content(attempt_imgs)},
                    ],
                    "temperature": 0.2,
                    "max_tokens": 8192,
                },
                disable_thinking=True,
                timeout=240.0,
            )
            break
        except Exception as exc:
            last_http_exc = exc
            if not attempt_imgs:
                raise
    if data is None:
        raise last_http_exc or RuntimeError("Impossibile ottenere una risposta dal modello locale.")
    elapsed = max(0.01, time.perf_counter() - started)
    choice_msg = data["choices"][0]["message"]
    msg = choice_msg.get("content") or ""
    if isinstance(msg, list):
        msg = "".join(str(part.get("text") or "") for part in msg if isinstance(part, dict))
    msg_str = str(msg).strip()
    if not msg_str:
        reasoning_fallback = str(choice_msg.get("reasoning_content") or "").strip()
        if reasoning_fallback and ("=== STEP" in reasoning_fallback or "```python" in reasoning_fallback):
            msg_str = reasoning_fallback
    parsed = _extract_json_object(msg_str) if resolved_engine == "solidcraft" else _parse_llm_blender_plan(msg_str)
    raw_steps = parsed.get("steps")
    if not isinstance(raw_steps, list) or len(raw_steps) < 1:
        raise ValueError("Il piano generato dal modello locale non contiene step validi.")

    validated_steps: list[dict[str, Any]] = []
    uses_gpu = True

    if resolved_engine == "solidcraft":
        cad_ids = ("cad_base", "cad_features")
        for idx, step in enumerate(raw_steps[:2]):
            if not isinstance(step, dict):
                raise ValueError(f"Step SolidCraft #{idx + 1} non valido.")
            sid = str(step.get("id") or cad_ids[min(idx, 1)])
            if sid not in cad_ids:
                sid = cad_ids[min(idx, 1)]
            cmds = solidcraft_engine.validate_solidcraft_commands(step.get("commands") or [])
            validated_steps.append({
                "id": sid,
                "kind": "solidcraft",
                "title": str(step.get("title") or sid)[:80],
                "description": str(step.get("description") or "")[:240],
                "commands": cmds,
                "code": json.dumps({"commands": cmds}, indent=2),
            })
        has_blender = find_blender_executable() is not None or probe_mcp_live()["connected"]
        uses_gpu = bool(include_blender_lookdev and has_blender)
        if uses_gpu:
            last_cad_rel = f"steps/{len(validated_steps):03d}_{validated_steps[-1]['id']}.glb"
            validated_steps.extend(
                solidcraft_engine.build_blender_cad_handoff_steps(
                    cad_glb_rel_path=last_cad_rel,
                    style=style,
                )
            )
    else:
        expected_ids = ("blockout", "detail", "materials", "lighting")
        step_slice = raw_steps[:4]
        for idx, step in enumerate(step_slice):
            if not isinstance(step, dict):
                raise ValueError(f"Step #{idx + 1} non valido nel piano.")
            sid = str(step.get("id") or expected_ids[min(idx, 3)])
            if sid not in expected_ids:
                sid = expected_ids[min(idx, 3)]
            raw_code = sanitize_bpy_script(str(step.get("code") or "").strip())
            if idx == 0 and "studio_clear_scene" not in raw_code:
                raw_code = "studio_clear_scene()\n" + raw_code
            if idx == len(step_slice) - 1 and "studio_ensure_camera" not in raw_code:
                raw_code = raw_code + "\nstudio_ensure_camera()"
            code = validate_bpy_script(raw_code, live_mode=True)
            validated_steps.append({
                "id": sid,
                "kind": "blender",
                "title": str(step.get("title") or sid.capitalize())[:80],
                "description": str(step.get("description") or "")[:240],
                "code": code,
            })
        if want_rig:
            tpl = rigging_3d.detect_rig_template(prompt, resolved_mode)
            rig_entry = (
                {
                    "id": "rigging",
                    "kind": "unirig",
                    "title": "Auto-Rigging · UniRig",
                    "description": "Predizione scheletro + skinning weights UniRig + export FBX.",
                    "code": "# Worker isolato Python 3.11 · UniRig",
                }
                if unirig_ready
                else {
                    "id": "rigging",
                    "kind": "blender",
                    "title": "Auto-Rigging & Clip Test",
                    "description": "Armatura Blender automatica, skinning weights, clip TPose/Idle + FBX.",
                    "code": rigging_3d.build_blender_autorig_step_code(template=tpl, style=style),
                }
            )
            validated_steps.insert(min(2, len(validated_steps)), rig_entry)

    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    out_tokens = usage.get("completion_tokens")
    decode_tps = round(float(out_tokens) / elapsed, 1) if isinstance(out_tokens, (int, float)) and out_tokens > 0 else None
    return {
        "summary": str(parsed.get("summary") or f"Piano generato da {runtime.get('model')}")[:240],
        "resolved_mode": "box" if resolved_engine == "solidcraft" else resolved_mode,
        "resolved_engine": resolved_engine,
        "auto_rig": want_rig,
        "uses_gpu": uses_gpu,
        "style": style,
        "skill_id": skill_id,
        "source": "llm",
        "model": str(runtime.get("model") or "local"),
        "generation_seconds": round(elapsed, 2),
        "decode_tps": decode_tps,
        "steps": validated_steps,
    }


# ---------------------------------------------------------------------------
# Step Execution Engines (Live MCP vs Headless Worker)
# ---------------------------------------------------------------------------

def _build_step_wrapper_script(
    step_code: str,
    *,
    glb_path: Path,
    blend_path: Path,
    render_path: Path | None = None,
    style: Studio3DStyle = "cycles",
    render_samples: int = 32,
    camera_pose: dict[str, Any] | None = None,
    save_blend: bool = True,
    cad_glb_path: Path | None = None,
) -> str:
    cfg = {
        "glb_path": str(glb_path.resolve()),
        "blend_path": str(blend_path.resolve()),
        "render_path": str(render_path.resolve()) if render_path else None,
        "style": style,
        "render_samples": int(render_samples),
        "camera_pose": camera_pose,
        "save_blend": bool(save_blend),
        "max_tris": PREVIEW_MAX_TRIANGLES,
    }
    cad_prelude = (
        f"__studio_cad_glb_path = {json.dumps(str(cad_glb_path.resolve()))}\n"
        if cad_glb_path is not None
        else "__studio_cad_glb_path = ''\n"
    )
    cad_prelude += f"__studio_cfg_blend_hint = {json.dumps(str(blend_path.resolve()))}\n"
    cad_prelude += """
__studio_vars_path = os.path.join(os.path.dirname(__studio_cfg_blend_hint), "step_vars.json")
__studio_builtin_keys = set(globals().keys()) | {"__studio_builtin_keys", "__studio_vars_path"}
if os.path.isfile(__studio_cfg_blend_hint) and os.path.isfile(__studio_vars_path):
    try:
        with open(__studio_vars_path, "r", encoding="utf-8") as __vf:
            __saved_vars = json.load(__vf)
        if isinstance(__saved_vars, dict):
            for __k, __meta in __saved_vars.items():
                if not isinstance(__k, str) or __k.startswith("_") or __k in __studio_builtin_keys or not isinstance(__meta, dict):
                    continue
                __vt = __meta.get("type")
                if __vt == "material":
                    __v = bpy.data.materials.get(__meta.get("name", ""))
                    if __v is not None:
                        globals()[__k] = __v
                elif __vt == "object":
                    __v = bpy.data.objects.get(__meta.get("name", ""))
                    if __v is not None:
                        globals()[__k] = __v
                elif __vt == "collection":
                    __v = bpy.data.collections.get(__meta.get("name", ""))
                    if __v is not None:
                        globals()[__k] = __v
                elif __vt == "value":
                    globals()[__k] = __meta.get("value")
                elif __vt == "tuple" and isinstance(__meta.get("value"), list):
                    globals()[__k] = tuple(__meta.get("value"))
                elif __vt == "list" and isinstance(__meta.get("value"), list):
                    globals()[__k] = list(__meta.get("value"))
    except Exception:
        pass
"""
    epilogue = f"""
__studio_cfg = json.loads({json.dumps(json.dumps(cfg))})
try:
    __persisted = {{}}
    if os.path.isfile(__studio_vars_path):
        try:
            with open(__studio_vars_path, "r", encoding="utf-8") as __vf:
                __prev = json.load(__vf)
            if isinstance(__prev, dict):
                __persisted.update(__prev)
        except Exception:
            pass
    for __k, __v in list(globals().items()):
        if not isinstance(__k, str) or __k.startswith("_") or __k in __studio_builtin_keys:
            continue
        if isinstance(__v, bpy.types.Material):
            __persisted[__k] = {{"type": "material", "name": __v.name}}
        elif isinstance(__v, bpy.types.Object):
            __persisted[__k] = {{"type": "object", "name": __v.name}}
        elif isinstance(__v, bpy.types.Collection):
            __persisted[__k] = {{"type": "collection", "name": __v.name}}
        elif isinstance(__v, (int, float, str, bool)) and len(str(__v)) <= 256:
            __persisted[__k] = {{"type": "value", "value": __v}}
        elif isinstance(__v, tuple) and len(__v) <= 16 and all(isinstance(__x, (int, float, str, bool)) for __x in __v):
            __persisted[__k] = {{"type": "tuple", "value": list(__v)}}
        elif isinstance(__v, list) and len(__v) <= 16 and all(isinstance(__x, (int, float, str, bool)) for __x in __v):
            __persisted[__k] = {{"type": "list", "value": list(__v)}}
    if __studio_cfg["save_blend"]:
        os.makedirs(os.path.dirname(__studio_vars_path), exist_ok=True)
        with open(__studio_vars_path, "w", encoding="utf-8") as __vf:
            json.dump(__persisted, __vf)
except Exception:
    pass
__studio_stats = studio_export_preview_glb(__studio_cfg["glb_path"], max_tris=__studio_cfg["max_tris"])
if __studio_cfg["save_blend"]:
    os.makedirs(os.path.dirname(__studio_cfg["blend_path"]), exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=__studio_cfg["blend_path"])
__render_device = None
if __studio_cfg["render_path"]:
    __render_device = studio_configure_render(
        style=__studio_cfg["style"],
        samples=__studio_cfg["render_samples"],
        camera_pose=__studio_cfg["camera_pose"],
    )
    os.makedirs(os.path.dirname(__studio_cfg["render_path"]), exist_ok=True)
    __fd, __tmp_png = tempfile.mkstemp(prefix=".hero_", suffix=".png", dir=os.path.dirname(__studio_cfg["render_path"]))
    os.close(__fd)
    try:
        bpy.context.scene.render.filepath = __tmp_png
        bpy.ops.render.render(write_still=True)
        os.replace(__tmp_png, __studio_cfg["render_path"])
    finally:
        if os.path.exists(__tmp_png):
            try:
                os.unlink(__tmp_png)
            except OSError:
                pass
__payload = {{
    "ok": True,
    "stats": __studio_stats,
    "render_device": __render_device,
}}
print({json.dumps(JSON_MARKER)} + json.dumps(__payload))
"""
    return f"{STUDIO_BLENDER_PRELUDE}\n{cad_prelude}\n# --- STUDIO 3D STEP ---\n{step_code}\n\n# --- STUDIO 3D EXPORT ---\n{epilogue}"


def _parse_marker_payload(stdout: str) -> dict[str, Any]:
    for line in reversed((stdout or "").splitlines()):
        stripped = line.strip()
        if stripped.startswith(JSON_MARKER):
            raw = stripped[len(JSON_MARKER) :].strip()
            data = json.loads(raw)
            if isinstance(data, dict):
                return data
    return {}


def execute_step_live_mcp(
    step_code: str,
    *,
    glb_path: Path,
    blend_path: Path,
    render_path: Path | None = None,
    style: Studio3DStyle = "cycles",
    render_samples: int = 24,
    camera_pose: dict[str, Any] | None = None,
    cad_glb_path: Path | None = None,
) -> dict[str, Any]:
    validate_bpy_script(step_code, live_mode=True)
    wrapped = _build_step_wrapper_script(
        step_code,
        glb_path=glb_path,
        blend_path=blend_path,
        render_path=render_path,
        style=style,
        render_samples=render_samples,
        camera_pose=camera_pose,
        save_blend=True,
        cad_glb_path=cad_glb_path,
    )
    res = mcp_send_command("execute_code", {"code": wrapped}, read_timeout=240.0)
    if res.get("executed") is False:
        raise RuntimeError(str(res.get("error") or "Errore esecuzione script su Blender MCP Live."))
    out_text = str(res.get("result") or res.get("raw") or "")
    parsed = _parse_marker_payload(out_text)
    if not glb_path.is_file():
        raise RuntimeError("Blender MCP Live non ha esportato il file preview.glb atteso.")
    return parsed


def execute_step_headless(
    step_code: str,
    *,
    glb_path: Path,
    blend_path: Path,
    open_existing_blend: bool,
    render_path: Path | None = None,
    style: Studio3DStyle = "cycles",
    render_samples: int = 32,
    camera_pose: dict[str, Any] | None = None,
    cad_glb_path: Path | None = None,
    cancel_event: threading.Event | None = None,
    register_proc: Any = None,
    on_live_event: Any = None,
) -> dict[str, Any]:
    validate_bpy_script(step_code, live_mode=False)
    blender_bin = find_blender_executable()
    if blender_bin is None:
        raise RuntimeError("Blender non rilevato. Configura PRISM_BLENDER o installa Blender 4.2/5.3+.")

    wrapped = _build_step_wrapper_script(
        step_code,
        glb_path=glb_path,
        blend_path=blend_path,
        render_path=render_path,
        style=style,
        render_samples=render_samples,
        camera_pose=camera_pose,
        save_blend=True,
        cad_glb_path=cad_glb_path,
    )

    blend_path.parent.mkdir(parents=True, exist_ok=True)
    script_fd, script_file = tempfile.mkstemp(prefix="prism_studio3d_", suffix=".py", dir=str(blend_path.parent))
    try:
        with os.fdopen(script_fd, "w", encoding="utf-8") as fh:
            fh.write(wrapped)
        cmd = [str(blender_bin), "-b", "--factory-startup", "--disable-autoexec"]
        if open_existing_blend and blend_path.is_file():
            cmd.append(str(blend_path))
        cmd.extend(["--python-exit-code", "1", "--python", script_file])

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

        proc = subprocess.Popen(cmd, **popen_kwargs)
        if register_proc:
            register_proc(proc)
        stdout_lines: list[str] = []
        stderr_lines: list[str] = []

        def _drain_stdout() -> None:
            if proc.stdout is None:
                return
            try:
                for line in proc.stdout:
                    stdout_lines.append(line)
                    stripped = line.strip()
                    if stripped.startswith(EVENT_MARKER) and on_live_event is not None:
                        try:
                            evt = json.loads(stripped[len(EVENT_MARKER) :].strip())
                            if isinstance(evt, dict):
                                on_live_event(evt)
                        except Exception:
                            pass
            except Exception:
                pass

        def _drain_stderr() -> None:
            if proc.stderr is None:
                return
            try:
                for line in proc.stderr:
                    stderr_lines.append(line)
            except Exception:
                pass

        # Drain stdout & stderr concurrently so Windows 4 KiB OS pipe buffers NEVER deadlock Blender!
        t_out = threading.Thread(target=_drain_stdout, daemon=True)
        t_err = threading.Thread(target=_drain_stderr, daemon=True)
        t_out.start()
        t_err.start()
        try:
            deadline = time.monotonic() + (360.0 if render_path else 120.0)
            while proc.poll() is None:
                if cancel_event is not None and cancel_event.is_set():
                    _kill_process_tree(proc)
                    raise InterruptedError("Operazione Studio 3D annullata dall'utente.")
                if time.monotonic() > deadline:
                    _kill_process_tree(proc)
                    raise TimeoutError("Timeout esecuzione worker Blender Headless.")
                time.sleep(0.08)
            t_out.join(timeout=5.0)
            t_err.join(timeout=5.0)
            stdout = "".join(stdout_lines)
            stderr = "".join(stderr_lines)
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

        if proc.returncode != 0:
            err_tail = ((stderr or "") + "\n" + (stdout or "")).strip()[-1800:]
            raise RuntimeError(f"Blender Headless terminato con codice {proc.returncode}: {err_tail}")
        parsed = _parse_marker_payload(stdout)
        if not glb_path.is_file():
            raise RuntimeError("Blender Headless non ha prodotto il file preview.glb.")
        return parsed
    finally:
        try:
            os.unlink(script_file)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Studio 3D Job Manager & Exclusive GPU Lease Coordinator
# ---------------------------------------------------------------------------

@dataclass
class Studio3DJob:
    job_id: str
    project_id: str
    prompt: str
    style: Studio3DStyle
    mode: Literal["sculpt", "box"]
    skill_id: str
    transport: Literal["live", "headless", "solidcraft", "neural"]
    engine: Literal["blender", "solidcraft", "mapanything", "hunyuan3d"] = "blender"
    uses_gpu: bool = True
    status: Literal["queued", "running", "completed", "failed", "cancelled"] = "queued"
    current_step: int = 0
    total_steps: int = 0
    active_label: str = "Inizializzazione…"
    gpu_lease: str = "Standby"
    steps: list[dict[str, Any]] = field(default_factory=list)
    latest_glb: str | None = None
    latest_render: str | None = None
    blend_rel_path: str | None = None
    step_rel_path: str | None = None
    stl_rel_path: str | None = None
    fbx_rel_path: str | None = None
    poses_rel_path: str | None = None
    bone_count: int = 0
    animation_names: list[str] = field(default_factory=list)
    rig_engine: str | None = None
    critic_passes: int = 0
    memory_saved: bool = False
    cad_metrics: dict[str, Any] | None = None
    previs_artifacts: dict[str, Any] | None = None
    worker_pids: list[int] = field(default_factory=list)
    live_events: list[dict[str, Any]] = field(default_factory=list)
    render_device: str | None = None
    triangles: int = 0
    bounds_m: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])
    error: str | None = None
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)
    active_proc: subprocess.Popen[Any] | None = field(default=None, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "project_id": self.project_id,
            "prompt": self.prompt,
            "style": self.style,
            "mode": self.mode,
            "skill_id": self.skill_id,
            "transport": self.transport,
            "engine": self.engine,
            "uses_gpu": self.uses_gpu,
            "status": self.status,
            "current_step": self.current_step,
            "total_steps": self.total_steps,
            "active_label": self.active_label,
            "gpu_lease": self.gpu_lease,
            "steps": self.steps,
            "latest_glb": self.latest_glb,
            "latest_render": self.latest_render,
            "blend_rel_path": self.blend_rel_path,
            "step_rel_path": self.step_rel_path,
            "stl_rel_path": self.stl_rel_path,
            "fbx_rel_path": self.fbx_rel_path,
            "poses_rel_path": self.poses_rel_path,
            "bone_count": self.bone_count,
            "animation_names": self.animation_names,
            "rig_engine": self.rig_engine,
            "critic_passes": self.critic_passes,
            "memory_saved": self.memory_saved,
            "cad_metrics": self.cad_metrics,
            "previs_artifacts": self.previs_artifacts,
            "worker_pids": self.worker_pids,
            "live_events": self.live_events[-80:],
            "render_device": self.render_device,
            "triangles": self.triangles,
            "bounds_m": self.bounds_m,
            "error": self.error,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_ms": round(((self.finished_at or time.time()) - self.started_at) * 1000.0, 1),
        }


class Studio3DOrchestrator:
    """Thread-safe Studio 3D pipeline runner with Exclusive GPU Lease, 0-VRAM SolidCraft & isolated neural workers."""

    def __init__(
        self,
        hardware: Any = None,
        *,
        memory_pool: Any = None,
        mapanything: neural_3d.MapAnythingAdapter | None = None,
        meshgen: neural_3d.MeshGenAdapter | None = None,
        unirig: rigging_3d.UniRigAdapter | None = None,
    ) -> None:
        self.hardware = hardware
        self.memory_pool = memory_pool
        self.runtime_manager = studio3d_runtimes.StudioRuntimeManager()
        self.mapanything = mapanything or neural_3d.MapAnythingAdapter()
        self.meshgen: neural_3d.MeshGenAdapter = meshgen or neural_3d.Hunyuan3DAdapter()
        self.unirig = unirig or rigging_3d.UniRigAdapter()
        self._lock = threading.RLock()
        self._gpu_lease_lock = threading.Lock()
        self._jobs: dict[str, Studio3DJob] = {}

    def retrieve_memory_hints(self, query: str, *, session_id: str = "studio3d", project_key: str = "studio3d") -> str:
        """Read-path retrieval from Sistema D+ memory (preserves static system prefix & never blocks)."""
        if self.memory_pool is None:
            return ""
        try:
            eng = self.memory_pool.get(session_id, project_key=project_key)
            ctx = eng.retrieve(query=query, token_budget=400)
            parts: list[str] = []
            if getattr(ctx, "core_memory", None):
                parts.append(str(ctx.core_memory).strip())
            if getattr(ctx, "retrieved_memory", None):
                parts.append(str(ctx.retrieved_memory).strip())
            return "\n".join(p for p in parts if p)[:1200]
        except Exception:
            return ""

    def record_memory_outcome(self, job: Studio3DJob, *, session_id: str = "studio3d", project_key: str = "studio3d") -> bool:
        """Non-blocking Write-Path ingestion into Sistema D+ after a successful Studio 3D build."""
        if self.memory_pool is None:
            return False
        try:
            eng = self.memory_pool.get(session_id, project_key=project_key)
            next_turn = int(eng.storage.max_turn_id(eng.scope_id)) + 1
            summary = (
                f"Studio 3D progetto {job.project_id}: '{job.prompt[:160]}' | "
                f"stile={job.style}, modalità={job.mode}, skill={job.skill_id}, motore={job.engine}, "
                f"triangoli={job.triangles}, ossa={job.bone_count}, rig={job.rig_engine or 'none'}."
            )
            eng.ingest(
                turn_id=next_turn,
                role="assistant",
                content=summary,
                metadata={"source": "studio3d", "style": job.style, "mode": job.mode, "skill": job.skill_id},
                background=True,
            )
            return True
        except Exception:
            return False

    def _hardware_caps(self) -> tuple[str | None, float, float, bool, bool]:
        gpu_name = None
        vram_total_mb = 0.0
        vram_free_mb = 0.0
        cuda_available = False
        mps_available = platform.system() == "Darwin" and platform.machine().lower() in ("arm64", "aarch64")
        if self.hardware is not None:
            try:
                tel = self.hardware.live_telemetry()
                gpu_name = tel.gpu_name
                vram_total_mb = float(tel.vram_total_mb or 0.0)
                vram_free_mb = float(tel.vram_free_mb or 0.0)
                cuda_available = bool(gpu_name and "nvidia" in gpu_name.lower())
            except Exception:
                pass
        return gpu_name, vram_total_mb, vram_free_mb, cuda_available, mps_available

    def get_runtimes(self) -> dict[str, Any]:
        _, vram_total_mb, _, cuda_available, mps_available = self._hardware_caps()
        return self.runtime_manager.list_runtimes(
            cuda_available=cuda_available,
            mps_available=mps_available,
            vram_total_gb=vram_total_mb / 1024.0 if vram_total_mb > 0 else 0.0,
        )

    def get_status(self) -> dict[str, Any]:
        blender_bin = find_blender_executable()
        blender_ver = get_blender_version(blender_bin)
        mcp = probe_mcp_live()
        sc = solidcraft_engine.get_solidcraft_status()
        gpu_name, vram_total_mb, vram_free_mb, cuda_available, mps_available = self._hardware_caps()
        runtimes = self.runtime_manager.list_runtimes(
            cuda_available=cuda_available,
            mps_available=mps_available,
            vram_total_gb=vram_total_mb / 1024.0 if vram_total_mb > 0 else 0.0,
        )
        ma_ready = studio3d_runtimes.resolve_pack_python("mapanything") is not None
        hy_ready = studio3d_runtimes.resolve_pack_python("hunyuan3d") is not None
        ur_ready = studio3d_runtimes.resolve_pack_python("unirig") is not None
        with self._lock:
            active_job = next((j.job_id for j in self._jobs.values() if j.status in ("queued", "running")), None)

        return {
            "available": bool(mcp["connected"] or blender_bin is not None or sc["available"] or ma_ready or hy_ready),
            "os": platform.system().lower(),
            "arch": platform.machine().lower(),
            "blender_path": str(blender_bin) if blender_bin else None,
            "blender_version": blender_ver,
            "mcp_live": mcp,
            "solidcraft": sc,
            "runtimes": runtimes,
            "memory_connected": self.memory_pool is not None,
            "default_transport": "live" if mcp["connected"] else "headless",
            "capabilities": {
                "live_mcp": bool(mcp["connected"]),
                "headless_blender": blender_bin is not None,
                "solidcraft_cad": bool(sc["available"]),
                "mapanything": ma_ready,
                "hunyuan3d": hy_ready,
                "unirig": ur_ready,
                "blender_autorig": blender_bin is not None or bool(mcp["connected"]),
                "cuda": cuda_available,
                "mps": mps_available,
                "gpu_name": gpu_name,
                "vram_total_mb": vram_total_mb,
                "vram_free_mb": vram_free_mb,
            },
            "active_job_id": active_job,
            "skills": list_studio3d_skills(),
        }

    def list_projects(self, limit: int = 20) -> list[dict[str, Any]]:
        root = studio3d_projects_root()
        rows: list[dict[str, Any]] = []
        for entry in root.iterdir():
            manifest_path = entry / "scene_manifest.json"
            if entry.is_dir() and manifest_path.is_file():
                try:
                    data = json.loads(manifest_path.read_text(encoding="utf-8"))
                    rows.append(data)
                except Exception:
                    continue
        rows.sort(key=lambda r: float(r.get("updated_at") or r.get("started_at") or 0.0), reverse=True)
        return rows[: max(1, min(limit, 50))]

    def build_cad_fast(
        self,
        *,
        prompt: str,
        commands: list[dict[str, Any]] | None = None,
        style: Studio3DStyle = "cad",
        skill_id: str = "cad-engineering",
        project_id: str | None = None,
        sc_transport: solidcraft_engine.SolidCraftTransport = "auto",
    ) -> dict[str, Any]:
        """Synchronous 0-VRAM SolidCraft B-Rep build (< 1s) without acquiring GPU Lease or unloading LLM."""
        if commands:
            safe_cmds = solidcraft_engine.validate_solidcraft_commands(commands)
        else:
            cad_steps = solidcraft_engine.build_solidcraft_cad_steps(prompt, style=style, skill_id=skill_id)
            safe_cmds = [cmd for step in cad_steps for cmd in step["commands"]]

        pid = safe_project_id(project_id) if project_id else uuid4().hex[:16]
        pdir = project_dir(pid, create=True)
        glb_rel = "steps/001_cad_fast.glb"
        step_rel = "master/part.step"
        stl_rel = "master/part.stl"

        out = solidcraft_engine.run_solidcraft_commands(
            safe_cmds,
            glb_path=pdir / glb_rel,
            step_path=pdir / step_rel,
            stl_path=pdir / stl_rel,
            transport=sc_transport,
        )
        metrics = out.get("metrics") or {}
        manifest = {
            "job_id": f"cad_{uuid4().hex[:12]}",
            "project_id": pid,
            "prompt": prompt,
            "style": style,
            "mode": "box",
            "skill_id": skill_id,
            "transport": "solidcraft",
            "engine": "solidcraft",
            "uses_gpu": False,
            "status": "completed",
            "latest_glb": glb_rel,
            "step_rel_path": step_rel if out.get("step_path") else None,
            "stl_rel_path": stl_rel if out.get("stl_path") else None,
            "cad_metrics": metrics,
            "triangles": int(metrics.get("triangles") or 0),
            "bounds_m": metrics.get("bounds_m") or [0.0, 0.0, 0.0],
            "duration_ms": out.get("duration_ms"),
            "updated_at": round(time.time(), 3),
        }
        atomic_write_json(pdir / "scene_manifest.json", manifest)
        return {
            "ok": True,
            "project_id": pid,
            "engine": "solidcraft",
            "uses_gpu": False,
            "transport": out.get("transport"),
            "glb_path": glb_rel,
            "step_path": step_rel if out.get("step_path") else None,
            "stl_path": stl_rel if out.get("stl_path") else None,
            "metrics": metrics,
            "duration_ms": out.get("duration_ms"),
        }

    def start_job(
        self,
        *,
        prompt: str,
        style: Studio3DStyle,
        mode: Studio3DMode,
        skill_id: str,
        transport: Studio3DTransport,
        steps: list[dict[str, Any]],
        engine: Studio3DEngine = "auto",
        references: list[str] | None = None,
        render_final: bool = True,
        render_samples: int = 28,
        project_id: str | None = None,
    ) -> Studio3DJob:
        if not steps:
            raise ValueError("Nessuno step da eseguire nel piano Studio 3D.")

        has_blender_steps = any((s.get("kind") or "blender") == "blender" for s in steps)
        has_solidcraft_steps = any(s.get("kind") == "solidcraft" for s in steps)
        has_mapanything_steps = any(s.get("kind") == "mapanything" for s in steps)
        has_hunyuan_steps = any(s.get("kind") in ("hunyuan3d_shape", "hunyuan3d_paint") for s in steps)
        has_unirig_steps = any(s.get("kind") == "unirig" for s in steps)

        if has_solidcraft_steps and solidcraft_engine.find_solidcraft_binary() is None:
            raise RuntimeError(
                "Binario `solidcraft-cli` non rilevato per eseguire gli step CAD SolidCraft."
            )
        if has_mapanything_steps and not (references and any((r or "").strip() for r in references)):
            raise ValueError("La ricostruzione metrica MapAnything richiede almeno una foto di riferimento.")

        chosen_transport: Literal["live", "headless", "solidcraft", "neural"] = (
            "neural" if (has_mapanything_steps or has_hunyuan_steps) else "solidcraft"
        )
        if has_blender_steps:
            mcp_state = probe_mcp_live() if transport in ("auto", "live") else {"connected": False}
            if transport == "live" and not mcp_state["connected"]:
                raise RuntimeError(
                    "Blender MCP Live non rilevato su 127.0.0.1:9876. Apri Blender con l'add-on MCP attivo oppure usa modalità Auto/Headless."
                )
            chosen_transport = "live" if mcp_state["connected"] else "headless"
            if chosen_transport == "headless" and find_blender_executable() is None:
                raise RuntimeError("Né Blender MCP Live né un binario Blender Headless sono stati trovati.")

        # Pre-validate EVERY step before acquiring the GPU lease
        validated_steps: list[dict[str, Any]] = []
        for idx, raw_step in enumerate(steps):
            kind = str(raw_step.get("kind") or "blender")
            if kind == "solidcraft":
                cmds = solidcraft_engine.validate_solidcraft_commands(raw_step.get("commands") or [])
                code_str = str(raw_step.get("code") or json.dumps({"commands": cmds}, indent=2))
                validated_steps.append({
                    "index": idx + 1,
                    "id": str(raw_step.get("id") or f"cad_step_{idx + 1}"),
                    "kind": "solidcraft",
                    "title": str(raw_step.get("title") or f"CAD Step {idx + 1}"),
                    "description": str(raw_step.get("description") or ""),
                    "commands": cmds,
                    "code": code_str,
                    "status": "pending",
                    "glb_path": None,
                    "render_path": None,
                    "triangles": 0,
                    "duration_ms": None,
                    "error": None,
                })
            elif kind == "mapanything":
                ckpt = neural_3d.validate_mapanything_checkpoint(raw_step.get("checkpoint"))
                validated_steps.append({
                    "index": idx + 1,
                    "id": str(raw_step.get("id") or "mapanything_recon"),
                    "kind": "mapanything",
                    "title": str(raw_step.get("title") or "Ricostruzione Metrica · MapAnything"),
                    "description": str(raw_step.get("description") or ""),
                    "checkpoint": ckpt,
                    "code": str(raw_step.get("code") or f"# MapAnything ({ckpt})"),
                    "status": "pending",
                    "glb_path": None,
                    "render_path": None,
                    "triangles": 0,
                    "duration_ms": None,
                    "error": None,
                })
            elif kind in ("hunyuan3d_shape", "hunyuan3d_paint", "unirig"):
                validated_steps.append({
                    "index": idx + 1,
                    "id": str(raw_step.get("id") or kind),
                    "kind": kind,
                    "title": str(raw_step.get("title") or kind),
                    "description": str(raw_step.get("description") or ""),
                    "code": str(raw_step.get("code") or f"# {kind}"),
                    "status": "pending",
                    "glb_path": None,
                    "render_path": None,
                    "triangles": 0,
                    "duration_ms": None,
                    "error": None,
                })
            else:
                code = validate_bpy_script(
                    sanitize_bpy_script(str(raw_step.get("code") or "")),
                    live_mode=(chosen_transport == "live"),
                )
                validated_steps.append({
                    "index": idx + 1,
                    "id": str(raw_step.get("id") or f"step_{idx + 1}"),
                    "kind": "blender",
                    "title": str(raw_step.get("title") or f"Step {idx + 1}"),
                    "description": str(raw_step.get("description") or ""),
                    "cad_glb_rel_path": raw_step.get("cad_glb_rel_path"),
                    "code": code,
                    "status": "pending",
                    "glb_path": None,
                    "render_path": None,
                    "triangles": 0,
                    "duration_ms": None,
                    "error": None,
                })

        uses_gpu = bool(has_blender_steps or has_mapanything_steps or has_hunyuan_steps or has_unirig_steps)
        if uses_gpu and not self._gpu_lease_lock.acquire(blocking=False):
            raise RuntimeError("Un'altra pipeline Studio 3D detiene già il GPU Lease esclusivo.")

        pid = safe_project_id(project_id) if project_id else uuid4().hex[:16]
        pdir = project_dir(pid, create=True)
        input_images = neural_3d.materialize_reference_images(references or [], pdir / "inputs")

        resolved_mode: Literal["sculpt", "box"] = (
            "sculpt" if has_hunyuan_steps else ("box" if (has_solidcraft_steps or has_mapanything_steps) else resolve_modeling_mode(mode, prompt, skill_id))
        )
        resolved_engine: Literal["blender", "solidcraft", "mapanything", "hunyuan3d"] = (
            "mapanything" if has_mapanything_steps
            else "hunyuan3d" if has_hunyuan_steps
            else "solidcraft" if (has_solidcraft_steps or engine == "solidcraft")
            else "blender"
        )
        initial_lease = (
            "MapAnything (CUDA/MPS)" if has_mapanything_steps
            else "Hunyuan3D · Stage 1/2" if has_hunyuan_steps
            else "0 VRAM · SolidCraft CPU" if has_solidcraft_steps
            else ("Blender MCP Live" if chosen_transport == "live" else "Blender Headless")
        )
        job = Studio3DJob(
            job_id=uuid4().hex,
            project_id=pid,
            prompt=prompt,
            style=style,
            mode=resolved_mode,
            skill_id=skill_id,
            transport=chosen_transport,
            engine=resolved_engine,
            uses_gpu=uses_gpu,
            status="running",
            total_steps=len(validated_steps),
            active_label="Avvio pipeline Studio 3D…",
            gpu_lease=initial_lease,
            steps=validated_steps,
        )
        with self._lock:
            self._jobs[job.job_id] = job

        worker = threading.Thread(
            target=self._run_job_thread,
            args=(job, render_final, render_samples, uses_gpu, input_images),
            daemon=True,
            name=f"studio3d-{job.job_id[:8]}",
        )
        worker.start()
        return job

    def _persist_manifest(self, job: Studio3DJob) -> None:
        pdir = project_dir(job.project_id, create=True)
        manifest = job.to_dict()
        manifest["updated_at"] = round(time.time(), 3)
        atomic_write_json(pdir / "scene_manifest.json", manifest)

    def _run_job_thread(
        self,
        job: Studio3DJob,
        render_final: bool,
        render_samples: int,
        holds_gpu_lease: bool,
        input_images: list[Path] | None = None,
    ) -> None:
        pdir = project_dir(job.project_id, create=True)
        blend_path = pdir / "master" / "scene.blend"
        cumulative_cad_cmds: list[dict[str, Any]] = []
        last_cad_idx = max((i for i, s in enumerate(job.steps) if s.get("kind") == "solidcraft"), default=-1)
        blender_steps_run = 0
        images = input_images or []
        _, vram_total_mb, _, cuda_available, _ = self._hardware_caps()
        low_vram_neural = (vram_total_mb == 0.0) or ((vram_total_mb / 1024.0) < 22.0)

        def _release_gpu() -> None:
            """Call under `self._lock`, in the same block that sets the final status and saves the manifest.

            Whoever sees the job finished can then start the next one, and this job no longer writes to the project.
            """
            nonlocal holds_gpu_lease
            if job.active_proc is not None:
                _kill_process_tree(job.active_proc)
                job.active_proc = None
            if holds_gpu_lease:
                holds_gpu_lease = False
                self._gpu_lease_lock.release()

        try:
            append_project_log(job.project_id, {
                "event": "job_start",
                "job_id": job.job_id,
                "engine": job.engine,
                "transport": job.transport,
                "uses_gpu": job.uses_gpu,
                "mode": job.mode,
                "style": job.style,
                "skill_id": job.skill_id,
            })
            self._persist_manifest(job)

            def _reg(proc: subprocess.Popen[Any] | None) -> None:
                with self._lock:
                    job.active_proc = proc

            for idx, step in enumerate(job.steps):
                if job.cancel_event.is_set():
                    raise InterruptedError("Operazione Studio 3D annullata.")
                step_num = idx + 1
                is_last = step_num == len(job.steps)
                step_kind = step.get("kind") or "blender"
                glb_rel = f"steps/{step_num:03d}_{step['id']}.glb"
                glb_abs = pdir / glb_rel

                if step_kind == "mapanything":
                    with self._lock:
                        job.current_step = step_num
                        step["status"] = "running"
                        job.active_label = f"Step {step_num}/{len(job.steps)} · {step['title']}"
                        job.gpu_lease = "MapAnything (Apache-2.0)"

                    poses_rel = "cameras/poses.json"
                    poses_abs = pdir / poses_rel
                    out = self.mapanything.reconstruct(
                        image_paths=images,
                        glb_path=glb_abs,
                        poses_path=poses_abs,
                        checkpoint=str(step.get("checkpoint") or studio3d_runtimes.MAPANYTHING_ALLOWED_CHECKPOINT),
                        cancel_event=job.cancel_event,
                        register_proc=_reg,
                    )
                    with self._lock:
                        step["status"] = "done"
                        step["glb_path"] = glb_rel
                        step["triangles"] = int(out.get("triangles") or 0)
                        step["duration_ms"] = out.get("duration_ms")
                        step["worker_pid"] = out.get("worker_pid")
                        job.latest_glb = glb_rel
                        job.poses_rel_path = poses_rel if poses_abs.is_file() else None
                        job.triangles = int(out.get("triangles") or job.triangles)
                        if out.get("bounds_m"):
                            job.bounds_m = out["bounds_m"]
                        if out.get("worker_pid"):
                            job.worker_pids.append(int(out["worker_pid"]))
                    append_project_log(job.project_id, {
                        "event": "artifact",
                        "engine": "mapanything",
                        "step": step_num,
                        "glb_path": glb_rel,
                        "poses_path": poses_rel,
                        "worker_pid": out.get("worker_pid"),
                        "duration_ms": out.get("duration_ms"),
                    })
                    self._persist_manifest(job)
                    continue

                if step_kind == "hunyuan3d_shape":
                    with self._lock:
                        job.current_step = step_num
                        step["status"] = "running"
                        job.active_label = f"Step {step_num}/{len(job.steps)} · {step['title']}"
                        job.gpu_lease = "Hunyuan3D Shape · Stage 1/2"

                    out = self.meshgen.run_shape_stage(
                        prompt=job.prompt,
                        image_path=images[0] if images else None,
                        output_glb=glb_abs,
                        low_vram=low_vram_neural,
                        cuda_available=(cuda_available or bool(os.environ.get("PRISM_STUDIO3D_HUNYUAN3D_ALLOW_NON_CUDA"))),
                        cancel_event=job.cancel_event,
                        register_proc=_reg,
                    )
                    with self._lock:
                        step["status"] = "done"
                        step["glb_path"] = glb_rel
                        step["triangles"] = int(out.get("triangles") or 0)
                        step["duration_ms"] = out.get("duration_ms")
                        step["worker_pid"] = out.get("worker_pid")
                        job.latest_glb = glb_rel
                        job.triangles = int(out.get("triangles") or job.triangles)
                        if out.get("bounds_m"):
                            job.bounds_m = out["bounds_m"]
                        if out.get("worker_pid"):
                            job.worker_pids.append(int(out["worker_pid"]))
                    append_project_log(job.project_id, {
                        "event": "artifact",
                        "engine": "hunyuan3d_shape",
                        "step": step_num,
                        "glb_path": glb_rel,
                        "worker_pid": out.get("worker_pid"),
                        "low_vram": low_vram_neural,
                        "duration_ms": out.get("duration_ms"),
                    })
                    self._persist_manifest(job)
                    continue

                if step_kind == "hunyuan3d_paint":
                    with self._lock:
                        job.current_step = step_num
                        step["status"] = "running"
                        job.active_label = f"Step {step_num}/{len(job.steps)} · {step['title']}"
                        job.gpu_lease = "Hunyuan3D Paint · Stage 2/2 (low-VRAM)" if low_vram_neural else "Hunyuan3D Paint · Stage 2/2"

                    if not job.latest_glb:
                        raise RuntimeError("Hunyuan3D Stage 2 (Paint) richiede la mesh generata allo Stage 1 (Shape).")
                    prev_mesh = resolve_project_artifact(job.project_id, job.latest_glb)
                    out = self.meshgen.run_paint_stage(
                        input_mesh_glb=prev_mesh,
                        image_path=images[0] if images else None,
                        prompt=job.prompt,
                        output_glb=glb_abs,
                        low_vram=low_vram_neural,
                        cuda_available=(cuda_available or bool(os.environ.get("PRISM_STUDIO3D_HUNYUAN3D_ALLOW_NON_CUDA"))),
                        cancel_event=job.cancel_event,
                        register_proc=_reg,
                    )
                    with self._lock:
                        step["status"] = "done"
                        step["glb_path"] = glb_rel
                        step["triangles"] = int(out.get("triangles") or 0)
                        step["duration_ms"] = out.get("duration_ms")
                        step["worker_pid"] = out.get("worker_pid")
                        job.latest_glb = glb_rel
                        job.triangles = int(out.get("triangles") or job.triangles)
                        if out.get("bounds_m"):
                            job.bounds_m = out["bounds_m"]
                        if out.get("worker_pid"):
                            job.worker_pids.append(int(out["worker_pid"]))
                    append_project_log(job.project_id, {
                        "event": "artifact",
                        "engine": "hunyuan3d_paint",
                        "step": step_num,
                        "glb_path": glb_rel,
                        "worker_pid": out.get("worker_pid"),
                        "low_vram": low_vram_neural,
                        "duration_ms": out.get("duration_ms"),
                    })
                    self._persist_manifest(job)
                    continue

                if step_kind == "unirig":
                    with self._lock:
                        job.current_step = step_num
                        step["status"] = "running"
                        job.active_label = f"Step {step_num}/{len(job.steps)} · {step['title']}"
                        job.gpu_lease = "UniRig Auto-Rig (Python 3.11)"

                    if not job.latest_glb:
                        raise RuntimeError("UniRig richiede una mesh .glb generata dallo step precedente.")
                    prev_mesh = resolve_project_artifact(job.project_id, job.latest_glb)
                    fbx_abs = pdir / "master" / "rigged.fbx"
                    out = self.unirig.rig_mesh(
                        input_mesh_glb=prev_mesh,
                        output_glb=glb_abs,
                        output_fbx=fbx_abs,
                        cuda_available=(cuda_available or bool(os.environ.get("PRISM_STUDIO3D_UNIRIG_ALLOW_NON_CUDA"))),
                        cancel_event=job.cancel_event,
                        register_proc=_reg,
                    )
                    with self._lock:
                        step["status"] = "done"
                        step["glb_path"] = glb_rel
                        step["triangles"] = int(out.get("triangles") or 0)
                        step["duration_ms"] = out.get("duration_ms")
                        step["worker_pid"] = out.get("worker_pid")
                        job.latest_glb = glb_rel
                        job.bone_count = int(out.get("bone_count") or 0)
                        job.animation_names = list(out.get("animation_names") or [])
                        job.rig_engine = "unirig"
                        if fbx_abs.is_file():
                            job.fbx_rel_path = "master/rigged.fbx"
                        if out.get("triangles"):
                            job.triangles = int(out["triangles"])
                        if out.get("bounds_m"):
                            job.bounds_m = out["bounds_m"]
                        if out.get("worker_pid"):
                            job.worker_pids.append(int(out["worker_pid"]))
                    append_project_log(job.project_id, {
                        "event": "artifact",
                        "engine": "unirig",
                        "step": step_num,
                        "glb_path": glb_rel,
                        "fbx_path": job.fbx_rel_path,
                        "bone_count": job.bone_count,
                        "worker_pid": out.get("worker_pid"),
                        "duration_ms": out.get("duration_ms"),
                    })
                    self._persist_manifest(job)
                    continue

                if step_kind == "solidcraft":
                    with self._lock:
                        job.current_step = step_num
                        step["status"] = "running"
                        job.active_label = f"Step {step_num}/{len(job.steps)} · {step['title']}"
                        job.gpu_lease = "0 VRAM · SolidCraft B-Rep (CPU)"

                    cumulative_cad_cmds.extend(step.get("commands") or [])
                    is_final_cad = idx == last_cad_idx
                    step_abs = (pdir / "master" / "part.step") if is_final_cad else None
                    stl_abs = (pdir / "master" / "part.stl") if is_final_cad else None

                    t0 = time.perf_counter()
                    out = solidcraft_engine.run_solidcraft_commands(
                        cumulative_cad_cmds,
                        glb_path=glb_abs,
                        step_path=step_abs,
                        stl_path=stl_abs,
                        cancel_event=job.cancel_event,
                        register_proc=_reg,
                    )
                    dur_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                    metrics = out.get("metrics") if isinstance(out.get("metrics"), dict) else {}
                    tris = int(metrics.get("triangles") or 0)
                    bounds = metrics.get("bounds_m") if isinstance(metrics.get("bounds_m"), list) else [0.0, 0.0, 0.0]

                    with self._lock:
                        step["status"] = "done"
                        step["glb_path"] = glb_rel
                        step["triangles"] = tris
                        step["duration_ms"] = dur_ms
                        job.latest_glb = glb_rel
                        if tris > 0:
                            job.triangles = tris
                        if any(bounds):
                            job.bounds_m = bounds
                        job.cad_metrics = metrics
                        if step_abs and step_abs.is_file():
                            job.step_rel_path = "master/part.step"
                        if stl_abs and stl_abs.is_file():
                            job.stl_rel_path = "master/part.stl"

                    append_project_log(job.project_id, {
                        "event": "artifact",
                        "engine": "solidcraft",
                        "step": step_num,
                        "id": step["id"],
                        "glb_path": glb_rel,
                        "step_path": job.step_rel_path,
                        "stl_path": job.stl_rel_path,
                        "triangles": tris,
                        "duration_ms": dur_ms,
                    })
                    self._persist_manifest(job)
                    continue

                # --- Blender Step (Direct OR Handoff from SolidCraft GLB) ---
                with self._lock:
                    job.current_step = step_num
                    step["status"] = "running"
                    job.active_label = f"Step {step_num}/{len(job.steps)} · {step['title']}"
                    job.gpu_lease = (
                        f"Blender Cycles ({job.transport})" if (is_last and render_final)
                        else f"Blender {'MCP Live' if job.transport == 'live' else 'Headless'}"
                    )

                render_rel = "renders/hero.png" if (is_last and render_final) else None
                render_abs = (pdir / render_rel) if render_rel else None
                cad_glb_abs: Path | None = None
                if step.get("cad_glb_rel_path"):
                    cad_glb_abs = resolve_project_artifact(job.project_id, str(step["cad_glb_rel_path"]))
                elif job.engine in ("solidcraft", "mapanything", "hunyuan3d") and blender_steps_run == 0 and job.latest_glb:
                    cad_glb_abs = resolve_project_artifact(job.project_id, job.latest_glb)

                def _on_live_evt(evt: dict[str, Any], _step_num: int = step_num, _title: str = str(step["title"])) -> None:
                    with self._lock:
                        entry = {
                            "step": _step_num,
                            "kind": str(evt.get("kind") or "object"),
                            "name": str(evt.get("name") or ""),
                            "ts": round(time.time(), 3),
                        }
                        job.live_events.append(entry)
                        if len(job.live_events) > 120:
                            del job.live_events[:-80]
                        if entry["name"]:
                            job.active_label = f"Step {_step_num}/{len(job.steps)} · {_title} → {entry['name']}"

                t0 = time.perf_counter()
                if job.transport == "live":
                    out = execute_step_live_mcp(
                        step["code"],
                        glb_path=glb_abs,
                        blend_path=blend_path,
                        render_path=render_abs,
                        style=job.style,
                        render_samples=render_samples,
                        cad_glb_path=cad_glb_abs,
                    )
                else:
                    out = execute_step_headless(
                        step["code"],
                        glb_path=glb_abs,
                        blend_path=blend_path,
                        open_existing_blend=(blender_steps_run > 0),
                        render_path=render_abs,
                        style=job.style,
                        render_samples=render_samples,
                        cad_glb_path=cad_glb_abs,
                        cancel_event=job.cancel_event,
                        register_proc=_reg,
                        on_live_event=_on_live_evt,
                    )
                blender_steps_run += 1

                dur_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                stats = out.get("stats") if isinstance(out.get("stats"), dict) else {}
                tris = int(stats.get("triangles") or 0)
                bounds = stats.get("bounds_m") if isinstance(stats.get("bounds_m"), list) else [0.0, 0.0, 0.0]

                with self._lock:
                    step["status"] = "done"
                    step["glb_path"] = glb_rel
                    step["triangles"] = tris
                    step["duration_ms"] = dur_ms
                    job.latest_glb = glb_rel
                    job.triangles = tris
                    job.bounds_m = bounds
                    if blend_path.is_file():
                        job.blend_rel_path = "master/scene.blend"
                    if (pdir / "master" / "rigged.fbx").is_file():
                        job.fbx_rel_path = "master/rigged.fbx"
                    bones = int(stats.get("bone_count") or 0)
                    if bones > 0:
                        job.bone_count = bones
                        job.rig_engine = job.rig_engine or "blender_autorig"
                    anims = stats.get("animation_names")
                    if isinstance(anims, list) and anims:
                        job.animation_names = [str(a) for a in anims]
                    if render_abs and render_abs.is_file():
                        step["render_path"] = render_rel
                        job.latest_render = render_rel
                        job.render_device = out.get("render_device") or job.render_device

                append_project_log(job.project_id, {
                    "event": "artifact",
                    "engine": "blender",
                    "step": step_num,
                    "id": step["id"],
                    "glb_path": glb_rel,
                    "render_path": render_rel if (render_abs and render_abs.is_file()) else None,
                    "triangles": tris,
                    "duration_ms": dur_ms,
                })
                self._persist_manifest(job)

            previs_spec = studio3d_previs.extract_previs_spec(job.prompt)
            blender_bin = find_blender_executable()
            if previs_spec is not None and blend_path.is_file() and blender_bin is not None:
                previs_step: dict[str, Any] = {
                    "index": len(job.steps) + 1,
                    "id": "previs_export",
                    "kind": "blender",
                    "title": "Previs Cinematografica · MP4 / Depth / Normal / JSON",
                    "description": (
                        f"{previs_spec['frames']} frame @ {previs_spec['fps']} FPS "
                        f"({previs_spec['width']}x{previs_spec['height']}) · RGB, Depth, Normal EXR, MP4, Storyboard, QA collisioni."
                    ),
                    "code": "# Esportazione automatica previs Blender 5.3 + FFmpeg + Storyboard",
                    "status": "running",
                    "glb_path": job.latest_glb,
                    "render_path": None,
                    "triangles": job.triangles,
                    "duration_ms": None,
                    "error": None,
                }
                with self._lock:
                    job.steps.append(previs_step)
                    job.total_steps = len(job.steps)
                    job.current_step = previs_step["index"]
                    job.active_label = f"Step {previs_step['index']}/{job.total_steps} · Previs 0/{previs_spec['frames']} frame"
                    job.gpu_lease = "Blender EEVEE Previs"

                def _on_previs_progress(cur_f: int, tot_f: int) -> None:
                    pct = int(round((cur_f / max(1, tot_f)) * 100.0))
                    with self._lock:
                        job.active_label = f"Step {previs_step['index']}/{job.total_steps} · Previs {cur_f}/{tot_f} ({pct}%) · RGB + Depth + Normal"

                t_prev = time.perf_counter()
                previs_out = studio3d_previs.export_previs_bundle_headless(
                    blend_path=blend_path,
                    project_dir=pdir,
                    spec=previs_spec,
                    blender_bin=blender_bin,
                    cancel_event=job.cancel_event,
                    register_proc=_reg,
                    on_progress=_on_previs_progress,
                )
                prev_ms = round((time.perf_counter() - t_prev) * 1000.0, 1)
                with self._lock:
                    previs_step["status"] = "done"
                    previs_step["duration_ms"] = prev_ms
                    if previs_out.get("hero_preview"):
                        previs_step["render_path"] = str(previs_out["hero_preview"])
                        if not job.latest_render:
                            job.latest_render = str(previs_out["hero_preview"])
                    job.previs_artifacts = previs_out
                append_project_log(job.project_id, {
                    "event": "previs_export",
                    "duration_ms": prev_ms,
                    "frames": previs_out.get("frames"),
                    "fps": previs_out.get("fps"),
                    "video_mp4": previs_out.get("video_mp4"),
                    "web_scroll_mp4": previs_out.get("web_scroll_mp4"),
                    "storyboard_png": previs_out.get("storyboard_png"),
                    "camera_json": previs_out.get("camera_json"),
                    "qa": previs_out.get("qa"),
                })
                self._persist_manifest(job)

            saved_mem = self.record_memory_outcome(job)
            with self._lock:
                job.status = "completed"
                job.active_label = "Scena 3D completata"
                job.gpu_lease = "VRAM libera"
                job.memory_saved = saved_mem
                job.finished_at = time.time()
                self._persist_manifest(job)
                append_project_log(job.project_id, {"event": "done", "ok": True, "job_id": job.job_id, "memory_saved": saved_mem})
                _release_gpu()
        except InterruptedError as exc:
            with self._lock:
                job.status = "cancelled"
                job.error = str(exc)
                job.active_label = "Operazione annullata"
                job.gpu_lease = "VRAM libera"
                job.finished_at = time.time()
                for st in job.steps:
                    if st["status"] == "running":
                        st["status"] = "cancelled"
                self._persist_manifest(job)
                append_project_log(job.project_id, {"event": "cancelled", "job_id": job.job_id})
                _release_gpu()
        except Exception as exc:
            msg = redact_text(str(exc))
            with self._lock:
                job.status = "failed"
                job.error = msg
                job.active_label = "Errore nella pipeline"
                job.gpu_lease = "VRAM libera"
                job.finished_at = time.time()
                for st in job.steps:
                    if st["status"] == "running":
                        st["status"] = "failed"
                        st["error"] = msg
                self._persist_manifest(job)
                append_project_log(job.project_id, {"event": "error", "job_id": job.job_id, "message": msg})
                _release_gpu()
        finally:
            with self._lock:
                _release_gpu()

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.to_dict() if job else None

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return {"cancelled": False, "found": False}
            job.cancel_event.set()
            proc = job.active_proc
        if proc is not None:
            _kill_process_tree(proc)
        return {"cancelled": True, "found": True}

    def render_project(
        self,
        project_id: str,
        *,
        style: Studio3DStyle = "cycles",
        samples: int = 36,
        camera_pose: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        pdir = project_dir(project_id, create=False)
        blend_path = pdir / "master" / "scene.blend"
        if not blend_path.is_file():
            raise FileNotFoundError("File master/scene.blend non trovato per questo progetto.")
        if not self._gpu_lease_lock.acquire(blocking=False):
            raise RuntimeError("GPU Lease occupato da un'altra operazione Studio 3D.")
        try:
            render_rel = f"renders/hero_{uuid4().hex[:6]}.png"
            render_abs = pdir / render_rel
            glb_abs = pdir / "steps" / "latest_sync.glb"
            t0 = time.perf_counter()
            out = execute_step_headless(
                "pass  # Re-render existing master/scene.blend from active/viewport camera",
                glb_path=glb_abs,
                blend_path=blend_path,
                open_existing_blend=True,
                render_path=render_abs,
                style=style,
                render_samples=samples,
                camera_pose=camera_pose,
            )
            dur_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            manifest_path = pdir / "scene_manifest.json"
            if manifest_path.is_file():
                try:
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                    manifest["latest_render"] = render_rel
                    manifest["render_device"] = out.get("render_device")
                    manifest["updated_at"] = round(time.time(), 3)
                    atomic_write_json(manifest_path, manifest)
                except Exception:
                    pass
            return {
                "ok": True,
                "project_id": project_id,
                "render_path": render_rel,
                "render_device": out.get("render_device"),
                "duration_ms": dur_ms,
            }
        finally:
            self._gpu_lease_lock.release()

    def critique_project(
        self,
        project_id: str,
        *,
        runtime: dict[str, Any],
        prompt: str,
        pass_number: int = 1,
        reference: str | None = None,
    ) -> dict[str, Any]:
        """Run Vision Critic evaluation (strictly capped at MAX_CRITIC_PASSES = 2) on latest hero render."""
        if pass_number < 1 or pass_number > MAX_CRITIC_PASSES:
            raise ValueError(f"Vision Critic limitato a massimo {MAX_CRITIC_PASSES} passaggi (richiesto #{pass_number}).")
        if httpx is None:
            raise RuntimeError("httpx non disponibile per Vision Critic.")
        if not runtime.get("vision"):
            raise ValueError("Il modello locale selezionato non supporta la visione per il Vision Critic.")
        endpoint = str(runtime.get("endpoint") or "").strip().rstrip("/")
        url = urlsplit(endpoint)
        if url.scheme != "http" or url.hostname not in {"127.0.0.1", "::1", "localhost"} or not url.port:
            raise ValueError("Vision Critic accetta solo runtime locali su loopback.")

        pdir = project_dir(project_id, create=False)
        manifest_path = pdir / "scene_manifest.json"
        hero_path = pdir / "renders" / "hero.png"
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                if manifest.get("latest_render"):
                    cand = resolve_project_artifact(project_id, str(manifest["latest_render"]))
                    if cand.is_file():
                        hero_path = cand
            except Exception:
                pass
        if not hero_path.is_file():
            raise FileNotFoundError("Render hero.png non trovato per la valutazione Vision Critic.")

        import base64
        render_b64 = "data:image/png;base64," + base64.b64encode(hero_path.read_bytes()).decode("ascii")
        content: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": (
                    f"Evaluate this Blender 5.3 render (Critic pass {pass_number}/{MAX_CRITIC_PASSES}) against prompt: '{prompt}'.\n"
                    "Return ONLY raw JSON with keys: `score_10` (number 1..10), `summary` (short Italian feedback), "
                    "`defects` (array of up to 4 concrete visual defects), `needs_refinement` (boolean), and "
                    "`patch_code` (focused Blender 5.3 bpy snippet to improve materials/lighting/proportions in the open scene, "
                    "or empty string if score_10 >= 8.5). NEVER use read_factory_settings, os.system, or subprocess."
                ),
            },
            {"type": "image_url", "image_url": {"url": render_b64}},
        ]
        if reference:
            content.append({"type": "image_url", "image_url": {"url": reference}})

        chat_url = endpoint if endpoint.endswith("/v1") else f"{endpoint}/v1"
        headers = {"Content-Type": "application/json"}
        if runtime.get("token"):
            headers["Authorization"] = f"Bearer {runtime['token']}"

        data_crit = _post_chat_completion(
            chat_url,
            headers,
            {
                "model": runtime.get("model") or "prism-local",
                "messages": [
                    {"role": "system", "content": "You are a concise, precise 3D Look-Dev Vision Critic. Output ONLY valid JSON."},
                    {"role": "user", "content": content},
                ],
                "temperature": 0.2,
                "max_tokens": 1800,
            },
            disable_thinking=True,
            timeout=120.0,
        )
        msg = data_crit["choices"][0]["message"].get("content") or ""
        if isinstance(msg, list):
            msg = "".join(str(p.get("text") or "") for p in msg if isinstance(p, dict))
        parsed = _extract_json_object(str(msg))

        patch_code = sanitize_bpy_script(str(parsed.get("patch_code") or "").strip())
        if patch_code:
            patch_code = validate_bpy_script(patch_code, live_mode=False)
        defects = [str(d)[:220] for d in (parsed.get("defects") or [])[:4]]
        score = max(1.0, min(10.0, float(parsed.get("score_10") or 7.0)))
        needs_ref = bool(parsed.get("needs_refinement", bool(patch_code and score < 8.5)))
        return {
            "ok": True,
            "project_id": project_id,
            "pass_number": pass_number,
            "max_passes": MAX_CRITIC_PASSES,
            "score_10": round(score, 1),
            "summary": str(parsed.get("summary") or "")[:300],
            "defects": defects,
            "needs_refinement": bool(needs_ref and patch_code),
            "patch_code": patch_code,
        }

    def apply_critique_patch(
        self,
        project_id: str,
        *,
        patch_code: str,
        pass_number: int = 1,
        style: Studio3DStyle = "cycles",
        samples: int = 32,
    ) -> dict[str, Any]:
        """Apply an AST-validated Vision Critic patch onto master/scene.blend under Exclusive GPU Lease."""
        if pass_number < 1 or pass_number > MAX_CRITIC_PASSES:
            raise ValueError(f"Vision Critic limitato a massimo {MAX_CRITIC_PASSES} passaggi.")
        safe_code = validate_bpy_script(patch_code, live_mode=False)
        pdir = project_dir(project_id, create=False)
        blend_path = pdir / "master" / "scene.blend"
        if not blend_path.is_file():
            raise FileNotFoundError("File master/scene.blend non trovato per applicare la correzione.")
        if not self._gpu_lease_lock.acquire(blocking=False):
            raise RuntimeError("GPU Lease occupato da un'altra operazione Studio 3D.")
        try:
            glb_rel = f"steps/critic_pass_{pass_number}.glb"
            render_rel = f"renders/hero_critic_{pass_number}.png"
            t0 = time.perf_counter()
            out = execute_step_headless(
                safe_code,
                glb_path=pdir / glb_rel,
                blend_path=blend_path,
                open_existing_blend=True,
                render_path=pdir / render_rel,
                style=style,
                render_samples=samples,
            )
            dur_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            stats = out.get("stats") if isinstance(out.get("stats"), dict) else {}
            manifest_path = pdir / "scene_manifest.json"
            if manifest_path.is_file():
                try:
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                    manifest["latest_glb"] = glb_rel
                    manifest["latest_render"] = render_rel
                    manifest["critic_passes"] = max(int(manifest.get("critic_passes") or 0), pass_number)
                    manifest["updated_at"] = round(time.time(), 3)
                    atomic_write_json(manifest_path, manifest)
                except Exception:
                    pass
            return {
                "ok": True,
                "project_id": project_id,
                "pass_number": pass_number,
                "glb_path": glb_rel,
                "render_path": render_rel,
                "render_device": out.get("render_device"),
                "triangles": int(stats.get("triangles") or 0),
                "duration_ms": dur_ms,
            }
        finally:
            self._gpu_lease_lock.release()

    def sync_live_snapshot(self, project_id: str) -> dict[str, Any]:
        """Pull current live Blender MCP (`127.0.0.1:9876`) scene into the Prism Studio 3D viewport."""
        mcp = probe_mcp_live()
        if not mcp["connected"]:
            raise RuntimeError("Blender MCP Live non è connesso su 127.0.0.1:9876.")
        pdir = project_dir(project_id, create=True)
        glb_rel = f"steps/live_{uuid4().hex[:6]}.glb"
        glb_abs = pdir / glb_rel
        blend_abs = pdir / "master" / "scene.blend"
        t0 = time.perf_counter()
        out = execute_step_live_mcp(
            "pass  # Snapshot current live Blender scene to canonical Y-up preview GLB",
            glb_path=glb_abs,
            blend_path=blend_abs,
            render_path=None,
        )
        stats = out.get("stats") if isinstance(out.get("stats"), dict) else {}
        return {
            "ok": True,
            "project_id": project_id,
            "glb_path": glb_rel,
            "triangles": int(stats.get("triangles") or 0),
            "bounds_m": stats.get("bounds_m") or [0.0, 0.0, 0.0],
            "duration_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        }


def open_project_path(path: Path, *, reveal: bool = False) -> dict[str, Any]:
    """Cross-platform reveal/open for Windows Explorer, macOS Finder (`open`), and Linux (`xdg-open`)."""
    resolved = path.resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"Percorso non trovato: {resolved.name}")
    system = platform.system()
    if system == "Windows":
        if reveal and resolved.is_file():
            subprocess.Popen(["explorer.exe", f"/select,{resolved}"], stdin=subprocess.DEVNULL)
        else:
            os.startfile(str(resolved))  # type: ignore[attr-defined]
    elif system == "Darwin":
        cmd = ["open", "-R", str(resolved)] if (reveal and resolved.is_file()) else ["open", str(resolved)]
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL)
    else:
        target = str(resolved.parent if (reveal and resolved.is_file()) else resolved)
        subprocess.Popen(["xdg-open", target], stdin=subprocess.DEVNULL)
    return {"ok": True, "path": str(resolved)}


# ---------------------------------------------------------------------------
# FastAPI Request Schemas (module-level so PEP 563 annotations resolve cleanly)
# ---------------------------------------------------------------------------

class RuntimeSpec(BaseModel):
    endpoint: str
    token: str = ""
    model: str
    vision: bool = False


class PlanReq(BaseModel):
    prompt: str = Field(min_length=1, max_length=12_000)
    style: Studio3DStyle = "cycles"
    mode: Studio3DMode = "auto"
    skill_id: str = "full-asset"
    engine: Studio3DEngine = "auto"
    include_blender_lookdev: bool = True
    auto_rig: bool = False
    use_memory: bool = True
    reference: str | None = Field(default=None, max_length=5_000_000)
    references: list[str] | None = Field(default=None, max_length=8)
    runtime: RuntimeSpec | None = None


class CritiqueReq(BaseModel):
    prompt: str = Field(min_length=1, max_length=12_000)
    pass_number: int = Field(default=1, ge=1, le=MAX_CRITIC_PASSES)
    reference: str | None = Field(default=None, max_length=5_000_000)
    runtime: RuntimeSpec


class ApplyPatchReq(BaseModel):
    patch_code: str = Field(min_length=1, max_length=60_000)
    pass_number: int = Field(default=1, ge=1, le=MAX_CRITIC_PASSES)
    style: Studio3DStyle = "cycles"
    samples: int = Field(default=32, ge=8, le=128)


class StepSpec(BaseModel):
    id: str = "step"
    kind: Studio3DStepKind = "blender"
    title: str = "Step"
    description: str = ""
    code: str = Field(default="", max_length=60_000)
    commands: list[dict[str, Any]] | None = None
    checkpoint: str | None = None
    cad_glb_rel_path: str | None = None


class RunReq(BaseModel):
    prompt: str = Field(min_length=1, max_length=12_000)
    style: Studio3DStyle = "cycles"
    mode: Studio3DMode = "auto"
    skill_id: str = "full-asset"
    engine: Studio3DEngine = "auto"
    transport: Studio3DTransport = "auto"
    uses_gpu: bool | None = None
    references: list[str] | None = None
    steps: list[StepSpec] = Field(min_length=1, max_length=8)
    render_final: bool = True
    render_samples: int = Field(default=28, ge=8, le=128)
    project_id: str | None = None


class RuntimeInstallReq(BaseModel):
    license_accepted: bool = False


class CadFastReq(BaseModel):
    prompt: str = Field(min_length=1, max_length=12_000)
    commands: list[dict[str, Any]] | None = None
    style: Studio3DStyle = "cad"
    skill_id: str = "cad-engineering"
    project_id: str | None = None
    sc_transport: solidcraft_engine.SolidCraftTransport = "auto"


class RenderReq(BaseModel):
    style: Studio3DStyle = "cycles"
    samples: int = Field(default=36, ge=8, le=128)
    camera_pose: dict[str, Any] | None = None


class ExportReq(BaseModel):
    rel_path: str
    destination: str


class OpenReq(BaseModel):
    kind: Literal["blend", "glb", "step", "stl", "fbx", "mp4", "web_scroll_mp4", "storyboard", "camera_json", "folder"]
    rel_path: str | None = None


# ---------------------------------------------------------------------------
# FastAPI Router Mounting (`/v1/studio3d/*`)
# ---------------------------------------------------------------------------

def mount(router: APIRouter, *, hardware: Any = None, memory_pool: Any = None) -> Studio3DOrchestrator:
    orchestrator = Studio3DOrchestrator(hardware=hardware, memory_pool=memory_pool)

    @router.get("/v1/studio3d/status")
    def studio3d_status() -> dict[str, Any]:
        return orchestrator.get_status()

    @router.get("/v1/studio3d/runtimes")
    def studio3d_runtimes_list() -> dict[str, Any]:
        return orchestrator.get_runtimes()

    @router.post("/v1/studio3d/runtimes/{pack_id}/install")
    def studio3d_runtime_install(pack_id: str, req: RuntimeInstallReq) -> dict[str, Any]:
        try:
            _, vram_total_mb, _, cuda_available, mps_available = orchestrator._hardware_caps()
            job = orchestrator.runtime_manager.start_install(
                pack_id,
                license_accepted=req.license_accepted,
                cuda_available=cuda_available,
                mps_available=mps_available,
                vram_total_gb=vram_total_mb / 1024.0 if vram_total_mb > 0 else 0.0,
            )
            return job.to_dict()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409 if "già in corso" in str(exc) else 400, detail=str(exc)) from exc

    @router.get("/v1/studio3d/runtimes/jobs/{job_id}")
    def studio3d_runtime_job(job_id: str) -> dict[str, Any]:
        data = orchestrator.runtime_manager.get_job(job_id)
        if data is None:
            raise HTTPException(status_code=404, detail="Job installazione runtime non trovato.")
        return data

    @router.post("/v1/studio3d/runtimes/jobs/{job_id}/cancel")
    def studio3d_runtime_cancel(job_id: str) -> dict[str, Any]:
        return orchestrator.runtime_manager.cancel_job(job_id)

    @router.delete("/v1/studio3d/runtimes/{pack_id}")
    def studio3d_runtime_delete(pack_id: str) -> dict[str, Any]:
        try:
            return orchestrator.runtime_manager.uninstall_runtime(pack_id)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/v1/studio3d/projects")
    def studio3d_projects(limit: int = 20) -> dict[str, Any]:
        return {"projects": orchestrator.list_projects(limit=limit)}

    @router.post("/v1/studio3d/plan")
    def studio3d_plan(req: PlanReq) -> dict[str, Any]:
        try:
            mem_hints = orchestrator.retrieve_memory_hints(req.prompt) if req.use_memory else ""
            prompt_with_mem = f"{req.prompt}\n\n[Preferenze del progetto]\n{mem_hints}" if mem_hints else req.prompt
            if req.runtime is not None:
                out = plan_with_local_llm(
                    runtime=req.runtime.model_dump(),
                    prompt=prompt_with_mem,
                    style=req.style,
                    mode=req.mode,
                    skill_id=req.skill_id,
                    engine=req.engine,
                    include_blender_lookdev=req.include_blender_lookdev,
                    auto_rig=req.auto_rig,
                    reference=req.reference,
                    references=req.references,
                )
            else:
                out = build_procedural_plan(
                    req.prompt,
                    style=req.style,
                    mode=req.mode,
                    skill_id=req.skill_id,
                    engine=req.engine,
                    include_blender_lookdev=req.include_blender_lookdev,
                    auto_rig=req.auto_rig,
                )
            out["memory_used"] = bool(mem_hints)
            return out
        except (ScriptSafetyError, solidcraft_engine.SolidCraftSafetyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=redact_text(str(exc))) from exc

    @router.post("/v1/studio3d/projects/{project_id}/critique")
    def studio3d_critique(project_id: str, req: CritiqueReq) -> dict[str, Any]:
        try:
            return orchestrator.critique_project(
                project_id,
                runtime=req.runtime.model_dump(),
                prompt=req.prompt,
                pass_number=req.pass_number,
                reference=req.reference,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ScriptSafetyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=redact_text(str(exc))) from exc

    @router.post("/v1/studio3d/projects/{project_id}/apply_patch")
    def studio3d_apply_patch(project_id: str, req: ApplyPatchReq) -> dict[str, Any]:
        try:
            return orchestrator.apply_critique_patch(
                project_id,
                patch_code=req.patch_code,
                pass_number=req.pass_number,
                style=req.style,
                samples=req.samples,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ScriptSafetyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409 if "GPU Lease" in str(exc) else 400, detail=str(exc)) from exc

    @router.post("/v1/studio3d/cad/build")
    def studio3d_cad_build(req: CadFastReq) -> dict[str, Any]:
        """Fast 0-VRAM SolidCraft B-Rep build (runs in parallel without unloading local LLM)."""
        try:
            return orchestrator.build_cad_fast(
                prompt=req.prompt,
                commands=req.commands,
                style=req.style,
                skill_id=req.skill_id,
                project_id=req.project_id,
                sc_transport=req.sc_transport,
            )
        except (solidcraft_engine.SolidCraftSafetyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/v1/studio3d/run")
    def studio3d_run(req: RunReq) -> dict[str, Any]:
        try:
            job = orchestrator.start_job(
                prompt=req.prompt,
                style=req.style,
                mode=req.mode,
                skill_id=req.skill_id,
                engine=req.engine,
                transport=req.transport,
                references=req.references,
                steps=[s.model_dump() for s in req.steps],
                render_final=req.render_final,
                render_samples=req.render_samples,
                project_id=req.project_id,
            )
            return job.to_dict()
        except (ScriptSafetyError, solidcraft_engine.SolidCraftSafetyError, neural_3d.NeuralLicenseError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            code = 409 if "GPU Lease" in str(exc) else 400
            raise HTTPException(status_code=code, detail=str(exc)) from exc

    @router.get("/v1/studio3d/jobs/{job_id}")
    def studio3d_job(job_id: str) -> dict[str, Any]:
        data = orchestrator.get_job(job_id)
        if data is None:
            raise HTTPException(status_code=404, detail="Job Studio 3D non trovato.")
        return data

    @router.post("/v1/studio3d/jobs/{job_id}/cancel")
    def studio3d_cancel(job_id: str) -> dict[str, Any]:
        return orchestrator.cancel_job(job_id)

    @router.post("/v1/studio3d/projects/{project_id}/render")
    def studio3d_render(project_id: str, req: RenderReq) -> dict[str, Any]:
        try:
            return orchestrator.render_project(
                project_id,
                style=req.style,
                samples=req.samples,
                camera_pose=req.camera_pose,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=409 if "GPU Lease" in str(exc) else 400, detail=str(exc)) from exc

    @router.post("/v1/studio3d/projects/{project_id}/sync_live")
    def studio3d_sync_live(project_id: str) -> dict[str, Any]:
        try:
            return orchestrator.sync_live_snapshot(project_id)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/v1/studio3d/projects/{project_id}/artifact")
    def studio3d_artifact(project_id: str, path: str):
        try:
            target = resolve_project_artifact(project_id, path)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not target.is_file():
            raise HTTPException(status_code=404, detail="Artefatto Studio 3D non trovato.")
        suffix = target.suffix.lower()
        media_type = (
            "model/gltf-binary" if suffix == ".glb"
            else "image/png" if suffix == ".png"
            else "video/mp4" if suffix == ".mp4"
            else "application/step" if suffix in (".step", ".stp")
            else "model/stl" if suffix == ".stl"
            else "application/json" if suffix == ".json"
            else "application/octet-stream"
        )
        return FileResponse(str(target), media_type=media_type)

    @router.post("/v1/studio3d/projects/{project_id}/export")
    def studio3d_export(project_id: str, req: ExportReq) -> dict[str, Any]:
        try:
            src = resolve_project_artifact(project_id, req.rel_path)
            if not src.is_file():
                raise HTTPException(status_code=404, detail="File sorgente non trovato.")
            dest = Path(req.destination).expanduser().resolve()
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
            return {"ok": True, "destination": str(dest)}
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/v1/studio3d/projects/{project_id}/open")
    def studio3d_open(project_id: str, req: OpenReq) -> dict[str, Any]:
        try:
            pdir = project_dir(project_id, create=False)
            if req.kind == "folder":
                return open_project_path(pdir, reveal=False)
            if req.kind == "blend":
                return open_project_path(pdir / "master" / "scene.blend", reveal=False)
            if req.kind == "step":
                return open_project_path(pdir / "master" / "part.step", reveal=True)
            if req.kind == "stl":
                return open_project_path(pdir / "master" / "part.stl", reveal=True)
            if req.kind == "fbx":
                return open_project_path(pdir / "master" / "rigged.fbx", reveal=True)
            if req.kind == "mp4":
                return open_project_path(pdir / "previs" / "previs.mp4", reveal=False)
            if req.kind == "web_scroll_mp4":
                return open_project_path(pdir / "previs" / "previs_web_scroll.mp4", reveal=False)
            if req.kind == "storyboard":
                return open_project_path(pdir / "previs" / "storyboard.png", reveal=False)
            if req.kind == "camera_json":
                return open_project_path(pdir / "previs" / "camera_trajectory.json", reveal=True)
            rel = req.rel_path or "steps/004_lighting.glb"
            return open_project_path(resolve_project_artifact(project_id, rel), reveal=True)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return orchestrator
