"""The parts of the Windows package that can go wrong without anybody noticing."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import re
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("build_windows", Path(__file__).parents[1] / "build_windows.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


def put(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def library(site: Path, name: str, version: str = "1.0", requires: tuple[str, ...] = (), text: str = "value = 1\n") -> Path:
    """Install a tiny library the way pip does, with its list of files and hashes."""
    module = put(site / name / "__init__.py", text)
    info = site / f"{name}-{version}.dist-info"
    put(info / "METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n" + "".join(f"Requires-Dist: {r}\n" for r in requires))
    digest = base64.urlsafe_b64encode(hashlib.sha256(module.read_bytes()).digest()).rstrip(b"=").decode()
    put(info / "RECORD", f"{name}/__init__.py,sha256={digest},{module.stat().st_size}\n{name}-{version}.dist-info/METADATA,,\n"
                         f"{name}/__pycache__/__init__.cpython-313.pyc,,\n../../Scripts/{name}.exe,,\n{name}-{version}.dist-info/RECORD,,\n")
    put(site / name / "__pycache__" / "__init__.cpython-313.pyc")
    return module


def test_the_engine_travels_without_tests_and_caches(tmp_path):
    root = tmp_path / "repo"
    put(root / "memory_engine" / "server.py")
    put(root / "memory_engine" / "tests" / "test_server.py")
    put(root / "prism_core" / "agent.py")
    put(root / "prism_core" / "__pycache__" / "agent.pyc")
    put(root / "prism_core" / "skills" / "blender" / "SKILL.md")
    put(root / "prism_core" / "notes.sqlite3")
    build.stage_engine(root, tmp_path / "engine")
    found = sorted(p.relative_to(tmp_path / "engine").as_posix() for p in (tmp_path / "engine").rglob("*") if p.is_file())
    assert found == ["memory_engine/server.py", "prism_core/agent.py", "prism_core/skills/blender/SKILL.md"]


def test_a_library_brings_the_ones_it_needs(tmp_path):
    library(tmp_path, "web", requires=("core>=1", "speed; extra == 'fast'", "other; python_version < '3'"))
    library(tmp_path, "core")
    library(tmp_path, "speed")
    assert [d.metadata["Name"] for d in build.needed_libraries({"web": "1.0"}, [str(tmp_path)])] == ["web", "core"]


def test_a_library_of_another_version_stops_the_build(tmp_path):
    library(tmp_path, "web", version="2.0")
    with pytest.raises(SystemExit, match=r"web.*1\.0.*2\.0"):
        build.needed_libraries({"web": "1.0"}, [str(tmp_path)])


def test_a_library_changed_by_hand_stops_the_build(tmp_path):
    module = library(tmp_path / "site", "web")
    [found] = build.needed_libraries({"web": "1.0"}, [str(tmp_path / "site")])
    build.copy_library(found, tmp_path / "ok")
    assert (tmp_path / "ok" / "web" / "__init__.py").is_file()
    assert not list((tmp_path / "ok").rglob("*.pyc")) and not list(tmp_path.rglob("Scripts"))

    module.write_text("value = 2\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="web/__init__.py"):
        build.copy_library(found, tmp_path / "changed")


def test_python_travels_without_the_libraries_of_this_pc(tmp_path):
    home = tmp_path / "Python313"
    for name in ("python.exe", "python313.dll", "vcruntime140.dll", "LICENSE.txt", "NEWS.txt", "DLLs/_ssl.pyd", "Lib/os.py", "tcl/tcl8.6/init.tcl",
                 "Lib/test/test_os.py", "Lib/idlelib/idle.py", "Lib/site-packages/secret/__init__.py", "Lib/__pycache__/os.pyc", "Scripts/pip.exe"):
        put(home / name)
    build.stage_python(home, tmp_path / "python")
    found = sorted(p.relative_to(tmp_path / "python").as_posix() for p in (tmp_path / "python").rglob("*") if p.is_file())
    assert found == ["DLLs/_ssl.pyd", "LICENSE.txt", "Lib/EXTERNALLY-MANAGED", "Lib/os.py",
                     "python.exe", "python313.dll", "tcl/tcl8.6/init.tcl", "vcruntime140.dll"]
    assert ".venv" in (tmp_path / "python" / "Lib" / "EXTERNALLY-MANAGED").read_text(encoding="utf-8")


def test_the_runtime_keeps_only_what_the_server_loads(tmp_path):
    source = tmp_path / "runtime-b1"
    for name in ("llama-server.exe", "llama-server-impl.dll", "llama.dll", "llama-common.dll", "mtmd.dll", "ggml.dll", "ggml-cuda.dll",
                 "ggml-cpu-haswell.dll", "libomp.dll", "cublas64_12.dll", "LICENSE-LLVM-OpenMP", "llama-bench.exe", "llama-bench-impl.dll", "ggml-rpc-server.exe"):
        put(source / name)
    build.stage_runtime(source, tmp_path / "runtime")
    names = {p.name for p in (tmp_path / "runtime").iterdir()}
    assert "llama-bench.exe" not in names and "llama-bench-impl.dll" not in names and "ggml-rpc-server.exe" not in names
    assert {"llama-server.exe", "llama-server-impl.dll", "ggml-cuda.dll", "cublas64_12.dll", "LICENSE-LLVM-OpenMP", "LICENSE-llama.cpp"} <= names


def test_vulkan_is_added_only_from_the_same_build(tmp_path):
    ours, same, other = (tmp_path / name for name in ("runtime", "same", "other"))
    for folder, version in ((ours, "b1"), (same, "b1"), (other, "b2")):
        for name in ("ggml.dll", "ggml-base.dll", "llama.dll"):
            put(folder / name, version)
    put(same / "ggml-vulkan.dll", "vulkan")
    put(other / "ggml-vulkan.dll", "vulkan")

    build.stage_vulkan(same, ours)
    assert (ours / "ggml-vulkan.dll").read_text(encoding="utf-8") == "vulkan"

    (ours / "ggml-vulkan.dll").unlink()
    with pytest.raises(SystemExit, match="ggml.dll"):
        build.stage_vulkan(other, ours)
    assert not (ours / "ggml-vulkan.dll").exists()


def test_a_folder_without_vulkan_stops_the_build(tmp_path):
    with pytest.raises(SystemExit, match="ggml-vulkan.dll"):
        build.stage_vulkan(tmp_path, tmp_path / "runtime")


def test_a_folder_without_the_server_is_not_a_runtime(tmp_path):
    with pytest.raises(SystemExit, match="llama-server.exe"):
        build.stage_runtime(tmp_path, tmp_path / "runtime")


def test_the_package_says_whose_parts_it_carries(tmp_path):
    library(tmp_path / "site", "web", version="1.0")
    put(tmp_path / "site" / "web-1.0.dist-info" / "METADATA", "Metadata-Version: 2.4\nName: web\nVersion: 1.0\nLicense-Expression: MIT\n")
    library(tmp_path / "site", "old", version="2.0")
    put(tmp_path / "site" / "old-2.0.dist-info" / "METADATA",
        "Metadata-Version: 2.1\nName: old\nVersion: 2.0\nClassifier: License :: OSI Approved :: BSD License\n")
    text = build.third_party(build.needed_libraries({"web": "1.0", "old": "2.0"}, [str(tmp_path / "site")]))
    assert "web 1.0: MIT" in text and "old 2.0: BSD License" in text
    for part in ("Python", "llama.cpp", "NVIDIA", "Visual C++", "multilingual-e5-small"):
        assert part in text


def test_only_a_folder_made_by_the_build_is_emptied(tmp_path):
    mine = tmp_path / "stage"
    build.empty_stage(mine)
    put(mine / "old.txt")
    build.empty_stage(mine)
    assert not (mine / "old.txt").exists()

    other = put(tmp_path / "documents" / "thesis.txt")
    with pytest.raises(SystemExit, match="documents"):
        build.empty_stage(other.parent)
    assert other.is_file()


def test_program_and_documents_carry_the_same_version():
    def text(path: str) -> str:
        return (build.ROOT / path).read_text(encoding="utf-8")

    version = json.loads(text("desktop/src-tauri/tauri.conf.json"))["version"]
    lock = json.loads(text("desktop/package-lock.json"))
    assert {json.loads(text("desktop/package.json"))["version"], lock["version"], lock["packages"][""]["version"]} == {version}
    assert re.search(r'^version = "(.+?)"', text("desktop/src-tauri/Cargo.toml"), re.M)[1] == version
    assert re.search(r'name = "kikkoderiso-prism"\nversion = "(.+?)"', text("desktop/src-tauri/Cargo.lock"))[1] == version
    assert re.search(r"^## v([\d.]+)", text("CHANGELOG.md"), re.M)[1] == version
    assert f"Release-v{version}-" in text("README.md") and f"releases/tag/v{version})" in text("README.md")
    assert (build.ROOT / "docs" / f"RELEASE_v{version}.md").is_file()
