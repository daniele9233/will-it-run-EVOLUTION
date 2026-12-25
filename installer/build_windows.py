"""Build the Windows package of Prism: one installer with the app, its Python and the model runtime.

Everything comes from this PC, nothing is downloaded:

    python installer/build_windows.py --runtime <folder with llama-server.exe> [--vulkan <same llama.cpp build, Vulkan>] [--embeddings <multilingual-e5-small>]

The result is `release/installer/`. Run it with Python 3.13 x64 and the libraries in `requirements.txt`.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.metadata as metadata
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Iterable

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / ".build" / "package" / "stage"
OUTPUT = ROOT / "release" / "installer"
MARK = ".made-by-build_windows"

ENGINE = ("memory_engine", "prism_core")
ENGINE_SUFFIXES = {".py", ".md", ".json", ".txt"}
# Parts of Python nobody needs at run time. Tkinter stays: people ask the agent for small desktop programs.
PYTHON_FILES = ("python.exe", "pythonw.exe", "python3.dll", "python313.dll", "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt")
PYTHON_FOLDERS = ("DLLs", "Lib", "tcl")
PYTHON_SKIPPED = {"test", "tests", "idlelib", "turtledemo", "site-packages", "__pycache__"}
RUNTIME_FILES = ("llama-server.exe", "llama-server-impl.dll", "llama.dll", "llama-common.dll", "mtmd.dll", "libomp.dll", "LICENSE*")
RUNTIME_LIBRARIES = ("ggml.dll", "ggml-base.dll", "ggml-cpu*.dll", "ggml-cuda.dll", "ggml-vulkan.dll", "cudart64_*.dll", "cublas64_*.dll", "cublasLt64_*.dll")
# Missing on a freshly installed Windows; Microsoft allows shipping them next to the program.
VISUAL_CPP = ("msvcp140.dll", "msvcp140_1.dll", "vcruntime140.dll", "vcruntime140_1.dll")

EXTERNALLY_MANAGED = """[externally-managed]
Error=This Python belongs to Prism: installing packages here could break the app.
 Create an environment in the project and use that one:
 python -m venv .venv
 .venv\\Scripts\\python -m pip install <package>
"""

LLAMA_LICENSE = """MIT License

Copyright (c) 2023-2026 The ggml authors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""


def _copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def _copy_tree(source: Path, target: Path, wanted: Callable[[Path], bool]) -> None:
    for folder, names, files in os.walk(source):
        here = Path(folder)
        names[:] = [n for n in names if wanted(here / n)]
        for name in files:
            if wanted(here / name):
                _copy(here / name, target / (here / name).relative_to(source))


def empty_stage(stage: Path) -> None:
    """Start from nothing, but only ever delete a folder this script made."""
    if stage.exists():
        if any(stage.iterdir()) and not (stage / MARK).is_file():
            raise SystemExit(f"Non svuoto {stage}: non è stata creata da questo script.")
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    (stage / MARK).touch()


def stage_engine(root: Path, target: Path) -> None:
    def wanted(path: Path) -> bool:
        return path.name not in {"tests", "__pycache__"} if path.is_dir() else path.suffix in ENGINE_SUFFIXES

    for package in ENGINE:
        _copy_tree(root / package, target / package, wanted)


def stage_python(home: Path, target: Path) -> None:
    for name in PYTHON_FILES:
        if (home / name).is_file():
            _copy(home / name, target / name)
    for name in PYTHON_FOLDERS:
        _copy_tree(home / name, target / name, lambda path: path.name not in PYTHON_SKIPPED)
    (target / "Lib" / "EXTERNALLY-MANAGED").write_text(EXTERNALLY_MANAGED, encoding="utf-8")


def _plain(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def needed_libraries(pinned: dict[str, str], where: list[str] | None = None) -> list[metadata.Distribution]:
    """The pinned libraries and everything they need on this Python, each one once."""
    from packaging.requirements import Requirement

    known = {_plain(d.metadata["Name"]): d for d in metadata.distributions(**({"path": where} if where else {}))}
    found: dict[str, metadata.Distribution] = {}
    waiting = list(pinned)
    while waiting:
        name = _plain(waiting.pop(0))
        if name in found:
            continue
        library = known.get(name)
        wanted = {_plain(k): v for k, v in pinned.items()}.get(name)
        if library is None or (wanted and library.version != wanted):
            raise SystemExit(f"Serve {name}=={wanted or '*'}, qui c'è {library.version if library else 'niente'}: "
                             "python -m pip install -r installer/requirements.txt")
        found[name] = library
        for line in library.requires or []:
            need = Requirement(line)
            if need.marker is None or need.marker.evaluate({"extra": ""}):
                waiting.append(need.name)
    return list(found.values())


def copy_library(library: metadata.Distribution, target: Path) -> None:
    """Copy one installed library, refusing files that are not the ones its author published."""
    for file in library.files or []:
        if ".." in file.parts or file.suffix == ".pyc":
            continue
        data = Path(library.locate_file(file)).read_bytes()
        if file.hash:
            digest = base64.urlsafe_b64encode(hashlib.new(file.hash.mode, data).digest()).rstrip(b"=").decode()
            if digest != file.hash.value:
                raise SystemExit(f"{file.as_posix()} è diverso dall'originale di {library.metadata['Name']}: reinstallala prima di creare il pacchetto.")
        path = target / Path(*file.parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def third_party(libraries: Iterable[metadata.Distribution]) -> str:
    """Whose parts travel in the package, and under which licence."""
    lines = [
        "Third-party parts of the Kikkoderiso Prism package",
        "",
        f"Python {sys.version.split()[0]}: PSF License, text in python/LICENSE.txt",
        "llama.cpp and ggml: MIT License, text in runtime/LICENSE-llama.cpp",
        "LLVM OpenMP runtime: Apache-2.0 WITH LLVM-exception, text in runtime/LICENSE-LLVM-OpenMP",
        "cudart, cublas, cublasLt: NVIDIA CUDA Toolkit redistributable libraries, NVIDIA CUDA EULA",
        "msvcp140, vcruntime140: Microsoft Visual C++ redistributable libraries",
        "multilingual-e5-small (when present): intfloat, MIT License",
        "",
        "Python libraries, licence texts in python/Lib/site-packages/*.dist-info:",
    ]
    for library in libraries:
        about = library.metadata
        classifiers = [c.rsplit(" :: ", 1)[-1] for c in about.get_all("Classifier") or [] if c.startswith("License ::")]
        licence = about.get("License-Expression") or ", ".join(classifiers) or (about.get("License") or "see its files").splitlines()[0]
        lines.append(f"- {about['Name']} {library.version}: {licence}")
    return "\n".join(lines) + "\n"


def stage_runtime(source: Path, target: Path) -> None:
    if not (source / "llama-server.exe").is_file():
        raise SystemExit(f"In {source} non c'è llama-server.exe.")
    for pattern in (*RUNTIME_FILES, *RUNTIME_LIBRARIES):
        for file in source.glob(pattern):
            _copy(file, target / file.name)
    (target / "LICENSE-llama.cpp").write_text(LLAMA_LICENSE, encoding="utf-8")


def stage_vulkan(source: Path, target: Path) -> None:
    """Add the library for AMD and Intel cards. Parts of two different llama.cpp builds would crash at the first model."""
    if not (source / "ggml-vulkan.dll").is_file():
        raise SystemExit(f"In {source} non c'è ggml-vulkan.dll.")
    for name in ("ggml.dll", "ggml-base.dll", "llama.dll"):
        if (source / name).read_bytes() != (target / name).read_bytes():
            raise SystemExit(f"{name} è diversa in {source}: serve la versione Vulkan della stessa build di llama.cpp.")
    _copy(source / "ggml-vulkan.dll", target / "ggml-vulkan.dll")


def visual_cpp_folder() -> Path:
    bases = {os.environ.get(name) for name in ("ProgramFiles", "ProgramFiles(x86)")} - {None}
    found = [p for base in bases for p in Path(base).glob("Microsoft Visual Studio/*/*/VC/Redist/MSVC/*/x64/Microsoft.VC14*.CRT")]
    if not found:
        raise SystemExit("Mancano le librerie Visual C++ ridistribuibili: installa Visual Studio Build Tools.")
    return max(found, key=lambda p: [int(n) for n in re.findall(r"\d+", p.parts[-3])])


def _run(command: Iterable[str | Path], **options) -> None:
    command = [str(part) for part in command]
    print(">", " ".join(command[:6]), flush=True)
    if subprocess.run(command, **options).returncode:
        raise SystemExit(f"Comando fallito: {' '.join(command[:6])}")


def check_stage(stage: Path) -> None:
    """Load every part the way a PC without Python, Visual C++ and PATH would."""
    windows = Path(os.environ["SystemRoot"])
    bare = {"SystemRoot": str(windows), "PATH": str(windows / "System32"), "TEMP": os.environ["TEMP"], "PYTHONNOUSERSITE": "1"}
    imports = "fastapi, uvicorn, httpx, pydantic, numpy, networkx, onnxruntime, tokenizers, PIL.Image, pytest, sqlite3, ssl, ctypes, tkinter, venv"
    code = (f"import sys, {imports}, memory_engine.server, prism_core.routes\n"
            "outside = [m.__file__ for m in list(sys.modules.values()) if getattr(m, '__file__', None) and not m.__file__.lower().startswith(sys.argv[1].lower())]\n"
            "sys.exit('fuori dal pacchetto: ' + str(outside[:5]) if outside else 0)")
    _run([stage / "python" / "python.exe", "-c", code, stage], cwd=stage / "engine", env=bare)
    _run([stage / "runtime" / "llama-server.exe", "--version"], cwd=stage, env=bare)


def main() -> None:
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("--runtime", type=Path, required=True, help="cartella con llama-server.exe e le sue librerie")
    options.add_argument("--vulkan", type=Path, help="la stessa build di llama.cpp in versione Vulkan, per le schede AMD e Intel")
    options.add_argument("--embeddings", type=Path, help="cartella di multilingual-e5-small, per la memoria che capisce il significato")
    options.add_argument("--stage-only", action="store_true", help="prepara e controlla le parti senza creare l'installer")
    chosen = options.parse_args()
    if sys.version_info[:2] != (3, 13) or sys.maxsize < 2**32:
        raise SystemExit("Serve Python 3.13 a 64 bit: è quello che viaggia nel pacchetto.")

    lines = (ROOT / "installer" / "requirements.txt").read_text(encoding="utf-8").splitlines()
    pinned = dict(line.split("==") for line in lines if "==" in line)
    libraries = needed_libraries(pinned)
    empty_stage(STAGE)
    stage_engine(ROOT, STAGE / "engine")
    stage_python(Path(sys.base_prefix), STAGE / "python")
    for library in libraries:
        copy_library(library, STAGE / "python" / "Lib" / "site-packages")
    stage_runtime(chosen.runtime, STAGE / "runtime")
    if chosen.vulkan:
        stage_vulkan(chosen.vulkan, STAGE / "runtime")
    for name in VISUAL_CPP:
        for part in ("python", "runtime"):
            _copy(visual_cpp_folder() / name, STAGE / part / name)
    if chosen.embeddings:
        _copy_tree(chosen.embeddings, STAGE / "engine" / ".models" / "embeddings" / "multilingual-e5-small", lambda path: True)
    (STAGE / "engine" / "THIRD_PARTY.txt").write_text(third_party(libraries), encoding="utf-8")
    # Compiled now, the first start is quick and the installed folder never changes.
    _run([STAGE / "python" / "python.exe", "-m", "compileall", "-q", "-j", "4", "--invalidation-mode", "unchecked-hash",
          STAGE / "python" / "Lib", STAGE / "engine"])
    check_stage(STAGE)
    size = sum(p.stat().st_size for p in STAGE.rglob("*") if p.is_file())
    print(f"Parti pronte: {size / 1e9:.2f} GB in {STAGE}", flush=True)
    if chosen.stage_only:
        return

    npm = ["npm.cmd", "--prefix", ROOT / "desktop", "run", "tauri", "--"]
    _run([*npm, "build", "--no-bundle"], cwd=ROOT)
    _run([*npm, "bundle", "--bundles", "nsis", "--config", ROOT / "installer" / "tauri.windows.json"], cwd=ROOT)
    target = Path(os.environ.get("CARGO_TARGET_DIR") or ROOT / "desktop" / "src-tauri" / "target")
    made = max((target / "release" / "bundle" / "nsis").glob("*-setup.exe"), key=lambda p: p.stat().st_mtime)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    final = OUTPUT / made.name.replace(" ", "")
    shutil.copy2(made, final)
    with final.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    (OUTPUT / "SHA256SUMS.txt").write_text(f"{digest}  {final.name}\n", encoding="utf-8", newline="\n")
    print(f"Installer: {final} ({final.stat().st_size / 1e6:.0f} MB)")


if __name__ == "__main__":
    main()
