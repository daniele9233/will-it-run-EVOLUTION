"""Run Bob's CLI through the existing Prism sidecar."""

from __future__ import annotations

import base64
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any


def _run(command: list[str], cwd: Path, timeout: int) -> str:
    try:
        result = subprocess.run(command, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"Bob si è fermato dopo {timeout} secondi.") from exc
    if result.returncode:
        error = result.stderr or result.stdout
        encoding = "utf-16-le" if b"\x00" in error else "utf-8"
        raise RuntimeError(error.decode(encoding, errors="replace").strip()[-1500:] or f"Bob exit {result.returncode}")
    return result.stdout.decode("utf-8", errors="replace").strip()


def _command(workspace: Path) -> list[str]:
    native = os.environ.get("PRISM_BOB") or shutil.which("bob")
    if native:
        return [native]
    resource_dir = os.environ.get("PRISM_RESOURCE_DIR")
    if os.name == "nt" and resource_dir:
        binary = Path(resource_dir) / "runtime" / "bob-linux-x86_64"
        if binary.is_file():
            try:
                path = _run(["wsl.exe", "--exec", "wslpath", "-a", str(binary).removeprefix("\\\\?\\")], workspace, 12)
            except (OSError, RuntimeError) as exc:
                raise RuntimeError(f"Bob richiede una distribuzione WSL accessibile: {exc}") from exc
            return ["wsl.exe", "--cd", str(workspace), "--exec", path]
    raise RuntimeError("Bob assente. Installa il runtime Bob o imposta PRISM_BOB al percorso del launcher.")


def spec(workspace: Path) -> str:
    return _run([*_command(workspace), "spec"], workspace, 20)


def evaluate(script: str, workspace: Path, *, render: bool = True) -> dict[str, Any]:
    if not script.strip() or len(script) > 40000:
        raise ValueError("Lo script Bob deve contenere da 1 a 40000 caratteri.")
    output_root = workspace / "bob_3d"
    output_root.mkdir(exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix="scene-", dir=output_root))
    (output / "scene.pipe").write_text(script, encoding="utf-8")
    command = [*_command(output), "eval", "--json", "--scene", "--out", "scene.glb"]
    if render:
        command.extend(["--render", "preview.png", "--size", "768x432", "--spp", "24"])
    report = _run([*command, "scene.pipe"], output, 120)
    glb = output / "scene.glb"
    if not glb.is_file():
        raise RuntimeError(report[-1500:] or "Bob non ha esportato la scena GLB.")
    preview = output / "preview.png"
    image = "data:image/png;base64," + base64.b64encode(preview.read_bytes()).decode("ascii") if preview.is_file() else None
    return {"scene_path": str(glb), "report": report[:5000], "preview_path": str(preview) if image else None,
            "preview_data_url": image}
