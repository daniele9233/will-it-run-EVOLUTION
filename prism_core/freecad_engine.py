"""FreeCAD B-Rep generation with a bounded geometry-only Python interface."""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from threading import Event

from .cad_scene import DETAIL_PROMPT, validate_details
from .facade_plan import compile_plan
from .paths import default_models_dir, prism_local_dir, redact_text

ROLES = (
    "STONE", "STONEFINE", "BLOCKS", "GRANITE", "GRANITE_PALE", "MARBLE",
    "WATER", "FOAM", "IRON", "BRASS", "WOOD", "PLASTER", "GLASS",
    "TERRACOTTA", "COBBLE", "BRONZE", "FOLIAGE", "ASHLAR", "GRANITE_SHAFT", "GRANITE_PALE_SHAFT",
)
LEGACY_ROLES = {
    "travertine": "STONE", "dark_stone": "STONEFINE", "red_granite": "GRANITE",
    "pale_granite": "GRANITE_PALE",
}
PROMPT = """Generate one complete FreeCAD geometry script in a Python fenced block.
Use meters, Z-up, front facing -Y. Build precise solid B-Rep parts. Register each
solid with add("ROLE", shape). Choose from: """ + ", ".join(ROLES) + """.
Prism provides Vector, math, Part and add. Do not use any imports, files, Blender,
classes, attributes other than the listed methods, or export code.
Use math.sin and math.radians directly. Names beginning with an underscore are reserved.
Examples:
wall = Part.makeBox(8, 2, 6, Vector(-4, 0, 0))
arch = Part.makeCylinder(1.5, 3, Vector(0, -0.5, 3), Vector(0, 1, 0))
opening = Part.makeBox(3, 3, 3, Vector(-1.5, -0.5, 0)).fuse(arch)
add("STONE", wall.cut(opening))
Part.makeCone(r1,r2,height,base,direction), Part.makeSphere(r, center),
Part.makePolygon([Vector(...), ..., first]), Part.Face(wire), .extrude(Vector(...)),
Part.makeCompound([solid1, solid2]), .cut(shape), .fuse(shape), .common(shape)
are available. Keep details in separate solids rather than fusing unrelated parts.
Use arch_void(x, y, base_z, width, spring_z, depth) for a solid semicircular
opening cutter extruded in +Y. Cut it from the wall before adding the wall.
Use arch_band(x, y, base_z, width, spring_z, depth, thickness) for a matching
open surround, including jambs. Do not cover the openings with a second full wall.
half_ellipse(x, y, z, radius_x, radius_y, height) builds a solid half-oval
that projects toward -Y from its straight rear chord at y.
Use list and tuple literals, functions, arithmetic and bounded for loops over
range. While loops and comprehensions are unsupported. For repeated mouldings
compute the count first, then use for i in range(count) and derive position from i.
Use math.sin, cos, tan, radians, sqrt and pi. Add water and foam as separate parts.
Read Vector coordinates using .x, .y and .z. Assign calculated coordinates to variables.
Return the complete geometry script, with no prose.
""" + DETAIL_PROMPT
_ALLOWED = {
    ast.Module, ast.Assign, ast.AugAssign, ast.Expr, ast.Constant, ast.Name,
    ast.Load, ast.Store, ast.Call, ast.Attribute, ast.keyword, ast.List, ast.Tuple,
    ast.Subscript, ast.Slice, ast.BinOp, ast.UnaryOp, ast.Add, ast.Sub, ast.Mult,
    ast.Div, ast.FloorDiv, ast.Mod, ast.Pow, ast.UAdd, ast.USub, ast.Not,
    ast.Compare, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In,
    ast.NotIn, ast.BoolOp, ast.And, ast.Or, ast.If, ast.IfExp, ast.For,
    ast.FunctionDef, ast.arguments, ast.arg, ast.Return, ast.Pass,
}
_PART = {"makeBox", "makeCylinder", "makeCone", "makeSphere", "makePolygon", "Face", "makeCompound"}
_MATH = {"sin", "cos", "tan", "sqrt", "radians", "degrees", "pi", "atan2"}
_SHAPE = {"cut", "fuse", "common", "extrude"}
_VECTOR_COORDINATES = {"x", "y", "z"}
_KEYWORDS = {"radius", "height", "pnt", "dir", "angle", "closed", "intersect"}
_HELPERS = {"add", "Vector", "detail", "arch_void", "arch_band", "half_ellipse"}


class Cancelled(RuntimeError):
    pass


def cad_data_dir() -> Path:
    directory = os.environ.get("PRISM_CAD_DATA_DIR")
    return Path(directory).expanduser().resolve() if directory else prism_local_dir()


def tools_roots():
    resources = os.environ.get("PRISM_RESOURCE_DIR")
    if resources:
        yield Path(resources) / "tools"
    yield cad_data_dir() / "tools"
    yield default_models_dir() / "tools"


def find_freecad() -> Path | None:
    override = os.environ.get("PRISM_FREECAD_BIN")
    if override:
        path = Path(override).expanduser().resolve()
        return path if path.is_file() else None
    for name in ("FreeCADCmd", "freecadcmd", "freecad-python"):
        if hit := shutil.which(name):
            return Path(hit).resolve()
    for root in tools_roots():
        folder = root / "freecad"
        for pattern in ("bin/*cmd.exe", "*/bin/*cmd.exe", "bin/freecadcmd"):
            hits = sorted(folder.glob(pattern), reverse=True)
            if hits:
                return hits[0].resolve()
    if sys.platform == "darwin":
        for relative in ("Resources/bin/freecadcmd", "MacOS/FreeCADCmd", "MacOS/freecadcmd"):
            path = Path("/Applications/FreeCAD.app/Contents") / relative
            if path.is_file():
                return path
    if os.name == "nt":
        for folder in Path(os.environ.get("ProgramFiles", "C:/Program Files")).glob("FreeCAD*"):
            path = folder / "bin" / "FreeCADCmd.exe"
            if path.is_file():
                return path
    return None


def clean_script(code: str) -> str:
    block = re.search(r"```(?:python|freecad|py)[ \t]*\r?\n([\s\S]*?)```", code, re.IGNORECASE)
    return (block[1] if block else code).strip()


def checked_script(code: str) -> str:
    code = clean_script(code)
    if not code or len(code) > 40_000:
        raise ValueError("Script FreeCAD vuoto o troppo lungo.")
    tree = ast.parse(code)
    if len(tree.body) == 1 and isinstance(tree.body[0], ast.Expr):
        call = tree.body[0].value
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "architectural_facade":
            if len(call.args) != 1 or call.keywords:
                raise ValueError("architectural_facade richiede un solo piano strutturato.")
            return compile_plan(ast.literal_eval(call.args[0]))[0]
    # These imports are redundant. Replace them with the curated objects in the runner.
    tree.body = [
        node for node in tree.body if not isinstance(node, ast.Import)
        or not all(item.name in {"math", "Part"} and item.asname is None for item in node.names)
    ]
    nodes = list(ast.walk(tree))
    if len(nodes) > 7000:
        raise ValueError("Script FreeCAD troppo complesso.")
    functions = {n.name for n in nodes if isinstance(n, ast.FunctionDef)}
    builtins = {"range", "min", "max", "abs", "round", "len", "float", "int", "enumerate"} | _HELPERS
    for node in nodes:
        if type(node) not in _ALLOWED:
            raise ValueError(f"FreeCAD: costrutto non supportato ({type(node).__name__}).")
        name = (node.id if isinstance(node, ast.Name) else node.name if isinstance(node, ast.FunctionDef)
                else node.arg if isinstance(node, ast.arg) else "")
        if name.startswith("_") or (name in builtins | {"Part", "math"} and (
                isinstance(node, (ast.arg, ast.FunctionDef)) or isinstance(getattr(node, "ctx", None), ast.Store))):
            raise ValueError(f"FreeCAD: nome riservato ({name}).")
        if isinstance(node, (ast.Assign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(not isinstance(target, (ast.Name, ast.Tuple, ast.List)) or any(
                not isinstance(item, (ast.Name, ast.Tuple, ast.List, ast.Store))
                for item in ast.walk(target)) for target in targets):
                raise ValueError("FreeCAD: assegna solo a variabili.")
        if isinstance(node, ast.FunctionDef) and (node.decorator_list or node.returns or
                node.args.vararg or node.args.kwarg or node.args.kwonlyargs):
            raise ValueError("FreeCAD: usa funzioni semplici senza decoratori o annotazioni.")
        if isinstance(node, ast.arg) and node.annotation:
            raise ValueError("FreeCAD: usa argomenti senza annotazioni.")
        if isinstance(node, ast.For) and any(
                not isinstance(item, (ast.Name, ast.Tuple, ast.List, ast.Store)) for item in ast.walk(node.target)):
            raise ValueError("FreeCAD: usa variabili nei cicli.")
        if isinstance(node, ast.Attribute):
            if isinstance(node.value, ast.Name) and node.value.id in {"Part", "math"}:
                allowed = _PART if node.value.id == "Part" else _MATH
            else:
                allowed = _SHAPE | {"append"}
                if isinstance(node.ctx, ast.Load):
                    allowed |= _VECTOR_COORDINATES
            if node.attr not in allowed:
                raise ValueError(f"FreeCAD: attributo non supportato ({node.attr}).")
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                if node.func.id not in functions | builtins:
                    raise ValueError(f"FreeCAD: funzione non supportata ({node.func.id}).")
            elif not isinstance(node.func, ast.Attribute) or node.func.attr in _VECTOR_COORDINATES:
                raise ValueError("FreeCAD: chiamata indiretta non supportata.")
        if isinstance(node, ast.keyword) and node.arg not in _KEYWORDS:
            raise ValueError(f"FreeCAD: argomento non supportato ({node.arg}).")
    return ast.unparse(tree)


def run_headless(cmd: list[str], directory: Path, log_name: str, *, timeout: float,
                 cancel: Event | None = None) -> str:
    log = directory / log_name
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(("PRISM_MEMORY_TOKEN", "PYTHONPATH", "PYTHONHOME"))}
    if cancel is not None and cancel.is_set():
        raise Cancelled("Operazione annullata.")
    with log.open("wb") as stream:
        process = subprocess.Popen(
            cmd, cwd=directory, env=env, stdin=subprocess.DEVNULL,
            stdout=stream, stderr=subprocess.STDOUT, start_new_session=os.name != "nt",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            end = time.monotonic() + timeout
            while process.poll() is None:
                if cancel is not None and cancel.is_set():
                    raise Cancelled("Operazione annullata.")
                if time.monotonic() >= end:
                    raise TimeoutError(f"{Path(cmd[0]).stem}: timeout ({timeout:g} s).")
                time.sleep(0.15)
        finally:
            if process.poll() is None:
                if os.name == "nt":
                    try:
                        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)],
                                       capture_output=True, timeout=5,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                    finally:
                        if process.poll() is None:
                            process.kill()
                else:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                process.wait()
    with log.open("rb") as stream:
        stream.seek(max(0, log.stat().st_size - 12288))
        output = redact_text(stream.read().decode("utf-8", errors="replace")).strip()
    if process.returncode:
        raise RuntimeError(f"{Path(cmd[0]).stem} ({process.returncode}): {output[-4000:]}")
    return output


def load_manifest(directory: Path) -> dict:
    file = directory / "manifest.json"
    if not file.is_file() or file.stat().st_size > 64_000:
        raise ValueError("Manifest FreeCAD mancante o troppo grande.")
    data = json.loads(file.read_text(encoding="utf-8"))
    parts = data.get("parts")
    if data.get("unit") != "m" or not isinstance(parts, list) or not 1 <= len(parts) <= len(ROLES):
        raise ValueError("Manifest FreeCAD non valido.")
    seen = set()
    for part in parts:
        role = part.get("role")
        if role not in ROLES or role in seen or part.get("file") != f"parts/{role}.stl":
            raise ValueError("Ruolo o percorso STL non valido.")
        seen.add(role)
        mesh = directory / part["file"]
        facets = part.get("faces")
        if (not mesh.is_file() or not mesh.resolve().is_relative_to(directory.resolve())
                or type(facets) is not int or not 0 < facets <= 2_000_000
                or mesh.stat().st_size != 84 + 50 * facets
                or type(part.get("vertices")) is not int or not 3 <= part["vertices"] <= facets * 3):
            raise ValueError(f"STL non valida per {role}.")
    validate_details(data.get("details", []))
    return data


_EXPORT = """
import math
import json
import os
from pathlib import Path
from types import SimpleNamespace
from FreeCAD import Vector
import Part
import MeshPart

groups = {}
details = []

def arch_void(x, y, base_z, width, spring_z, depth):
    if min(width, depth, spring_z - base_z) <= 0:
        raise ValueError("Dimensioni non valide per arch_void.")
    radius = width / 2
    bounds = Part.makeBox(width, depth, spring_z - base_z + radius, Vector(x-radius, y, base_z))
    legs = Part.makeBox(width, depth, spring_z - base_z, Vector(x-radius, y, base_z))
    round_head = Part.makeCylinder(radius, depth, Vector(x, y, spring_z), Vector(0, 1, 0))
    return legs.fuse(round_head).common(bounds).removeSplitter()

def arch_band(x, y, base_z, width, spring_z, depth, thickness):
    if thickness <= 0:
        raise ValueError("Spessore non valido per arch_band.")
    outside = arch_void(x, y, base_z, width + 2*thickness, spring_z, depth)
    inside = arch_void(x, y-.001, base_z-.001, width, spring_z, depth+.002)
    return outside.cut(inside).removeSplitter()

def half_ellipse(x, y, z, radius_x, radius_y, height):
    if min(radius_x, radius_y, height) <= 0:
        raise ValueError("Dimensioni non valide per half_ellipse.")
    vertices = [Vector(x + radius_x * math.cos(math.pi * index / 96),
                       y - radius_y * math.sin(math.pi * index / 96), z)
                for index in range(97)]
    return Part.Face(Part.makePolygon(vertices + [vertices[0]])).extrude(Vector(0, 0, height))

def detail(kind, *args):
    if len(details) >= 55:
        raise ValueError("Troppi dettagli di scena.")
    details.append((kind, *args))

def add(role, shape):
    role = aliases.get(role, role.upper())
    if role not in roles:
        raise ValueError("Ruolo PBR sconosciuto: " + role)
    group = groups.setdefault(role, [])
    if sum(map(len, groups.values())) >= 2500:
        raise ValueError("Limite di 2500 solidi superato.")
    if not isinstance(shape, Part.Shape) or shape.isNull() or not shape.isValid():
        raise ValueError("B-Rep vuota o non valida: " + role)
    group.append(shape)

def bounded_range(*args):
    result = range(*args)
    if len(result) > 2500:
        raise ValueError("Ciclo troppo lungo.")
    return result

try:
    scope = dict(__builtins__={}, add=add, detail=detail, Vector=Vector, range=bounded_range,
                 min=min, max=max, abs=abs, round=round, len=len, float=float, int=int,
                 enumerate=enumerate, arch_void=arch_void, arch_band=arch_band, half_ellipse=half_ellipse,
                 architectural_facade=architectural_facade,
                 Part=SimpleNamespace(**{key: getattr(Part, key) for key in part_names}),
                 math=SimpleNamespace(**{key: getattr(math, key) for key in math_names}))
    exec(compile(source, "geometry.py", "exec"), scope)
    parts = []
    Path("parts").mkdir(exist_ok=True)
    for role, shapes in groups.items():
        mesh = MeshPart.meshFromShape(Shape=Part.makeCompound(shapes),
                                      LinearDeflection=0.004, AngularDeflection=0.20, Relative=False)
        if not 0 < mesh.CountFacets <= 2_000_000:
            raise ValueError("Tessellazione vuota o troppo grande: " + role)
        file = "parts/" + role + ".stl"
        mesh.write(str(Path(file).resolve()))
        parts.append(dict(role=role, file=file, vertices=mesh.CountPoints, faces=mesh.CountFacets))
    Path("manifest.json").write_text(json.dumps(dict(unit="m", parts=parts, details=details)), encoding="utf-8")
except Exception:
    import traceback
    traceback.print_exc()
    os._exit(1)
print("PRISM_FREECAD_OK", flush=True)
os._exit(0)
"""


def build_geometry(code: str, directory: Path, *, cancel: Event | None = None) -> dict:
    exe = find_freecad()
    if exe is None:
        raise RuntimeError("FreeCADCmd non trovato. Configura PRISM_FREECAD_BIN.")
    source = checked_script(code)
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "geometry.py").write_text(source + "\n", encoding="utf-8")
    wrapper = directory / "run_freecad.py"
    wrapper.write_text(
        f"source = {source!r}\nroles = {ROLES!r}\naliases = {LEGACY_ROLES!r}\n"
        f"part_names = {tuple(sorted(_PART))!r}\nmath_names = {tuple(sorted(_MATH))!r}\n"
        + Path(__file__).with_name("facade_worker.py").read_text(encoding="utf-8-sig")
        + "\n"
        + _EXPORT, encoding="utf-8",
    )
    output = run_headless([str(exe), str(wrapper.resolve())], directory, "freecad.log",
                          timeout=180, cancel=cancel)
    if "PRISM_FREECAD_OK" not in output:
        raise RuntimeError(output[-4000:] or "FreeCAD non ha eseguito lo script.")
    return load_manifest(directory)
