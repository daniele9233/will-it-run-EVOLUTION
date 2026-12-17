"""Pure-Rust Sculta 3D Modeling Engine Integration (CLI + Zero-GPU Studio Preview + GLB Export).

Complements Prism's Blender Headless engine with a ~1.8 MB pure-Rust declarative 3D kernel
(`Sculta-Pipe` language): ~15ms evaluation, watertight manifold booleans, deterministic
craftsmanship lint (`--critique`), 4-view studio PNG renders, and direct `.glb` export.
Cross-platform (Windows + macOS Apple Silicon + Linux).
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from .paths import prism_local_dir

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_FENCE_RE = re.compile(r"^\s*```(?:sculta|pipe|text|txt)?\s*\r?\n(.*?)\r?\n```\s*$", re.DOTALL | re.IGNORECASE)
_LOCK = threading.RLock()

ScultaView = Literal["quad", "iso", "front", "back", "left", "right", "top"]
ScultaProfile = Literal["general", "mechanical", "print"]


class ScultaStatus(BaseModel):
    available: bool
    binary_path: str | None = None
    version: str | None = None
    glb_path: str
    preview_path: str | None = None


class ScultaExecResult(BaseModel):
    ok: bool
    version: str | None = None
    glb_path: str
    script_path: str
    preview_path: str | None = None
    preview_data_url: str | None = None
    observation: dict[str, Any] = Field(default_factory=dict)
    strict_fallback: bool = False
    stdout: str = ""
    error: str = ""
    duration_ms: float = 0.0


def _strip_fences(raw: str) -> str:
    txt = (raw or "").strip()
    m = _FENCE_RE.match(txt)
    if m:
        return m.group(1).strip()
    # Extract first fenced sculta block if prose surrounded it
    m2 = re.search(r"```(?:sculta|pipe)\s*\r?\n([\s\S]+?)\r?\n```", txt, re.IGNORECASE)
    if m2:
        return m2.group(1).strip()
    return txt


@lru_cache(maxsize=1)
def find_sculta_binary() -> Path | None:
    """Auto-discover `sculta` binary across Windows, macOS, and Linux."""
    env_bin = os.environ.get("PRISM_SCULTA", "").strip()
    if env_bin:
        p = Path(env_bin)
        if p.is_file():
            return p

    exe_name = "sculta.exe" if os.name == "nt" else "sculta"
    on_path = shutil.which("sculta")
    if on_path:
        return Path(on_path)

    candidates: list[Path] = [
        prism_local_dir() / "tools" / "sculta" / exe_name,
        Path.home() / ".local" / "bin" / exe_name,
        Path.home() / ".cargo" / "bin" / exe_name,
    ]
    if os.name == "nt":
        candidates.extend(
            [
                Path(r"D:\Models\tools\sculta\sculta.exe"),
                Path(r"C:\Program Files\sculta\sculta.exe"),
            ]
        )
    else:
        candidates.extend([Path("/usr/local/bin/sculta"), Path("/opt/homebrew/bin/sculta")])

    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def clear_sculta_cache() -> None:
    find_sculta_binary.cache_clear()
    _sculta_version.cache_clear()


@lru_cache(maxsize=2)
def _sculta_version(binary_str: str) -> str | None:
    try:
        proc = subprocess.run(
            [binary_str, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            creationflags=NO_WINDOW,
            stdin=subprocess.DEVNULL,
            check=False,
        )
        out = (proc.stdout or proc.stderr or "").strip()
        return out.splitlines()[0].strip() if out else None
    except Exception:
        return None


def sculta_dir_for(session_id: str, workspace: Path | None = None) -> Path:
    if workspace is not None:
        base = workspace.resolve() / "sculta_3d"
    else:
        safe = re.sub(r"[^a-zA-Z0-9_.-]+", "_", session_id or "default")[:64] or "default"
        base = prism_local_dir() / "sculta" / safe
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_status(*, session_id: str = "default", workspace: Path | None = None) -> ScultaStatus:
    exe = find_sculta_binary()
    out_dir = sculta_dir_for(session_id, workspace)
    glb = out_dir / "scene.glb"
    preview = out_dir / "preview.png"
    return ScultaStatus(
        available=exe is not None,
        binary_path=str(exe) if exe else None,
        version=_sculta_version(str(exe)) if exe else None,
        glb_path=str(glb),
        preview_path=str(preview) if preview.is_file() else None,
    )


def get_spec(topic: str = "") -> dict[str, Any]:
    exe = find_sculta_binary()
    if exe is None:
        return {"ok": False, "error": "Binario `sculta` non trovato.", "spec": ""}
    cmd = [str(exe), "spec"]
    if topic.strip():
        cmd += ["--topic", topic.strip()]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=NO_WINDOW,
            stdin=subprocess.DEVNULL,
            check=False,
        )
        return {
            "ok": proc.returncode == 0,
            "version": _sculta_version(str(exe)),
            "spec": (proc.stdout or "").strip(),
            "error": (proc.stderr or "").strip() if proc.returncode != 0 else "",
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc), "spec": ""}


def eval_scene(
    code: str,
    *,
    session_id: str = "default",
    workspace: Path | None = None,
    view: ScultaView = "quad",
    size: int = 768,
    profile: ScultaProfile = "general",
    strict: bool = True,
    unit: str = "m",
    timeout_s: float = 30.0,
) -> ScultaExecResult:
    t0 = time.perf_counter()
    exe = find_sculta_binary()
    out_dir = sculta_dir_for(session_id, workspace)
    script_path = out_dir / "scene.sculta"
    glb_path = out_dir / "scene.glb"
    preview_path = out_dir / "preview.png"

    if exe is None:
        return ScultaExecResult(
            ok=False,
            glb_path=str(glb_path),
            script_path=str(script_path),
            error="Motore Sculta non trovato. Installa `sculta` in PATH o `D:\\Models\\tools\\sculta\\sculta.exe`.",
            duration_ms=round((time.perf_counter() - t0) * 1000.0, 1),
        )

    clean_code = _strip_fences(code)
    if not clean_code:
        return ScultaExecResult(
            ok=False,
            version=_sculta_version(str(exe)),
            glb_path=str(glb_path),
            script_path=str(script_path),
            error="Script Sculta vuoto.",
            duration_ms=round((time.perf_counter() - t0) * 1000.0, 1),
        )

    clamped_size = max(256, min(1536, int(size)))
    safe_unit = unit if unit in ("m", "cm", "mm", "um", "in", "ft") else "m"

    def _run(use_strict: bool) -> subprocess.CompletedProcess[str]:
        cmd = [
            str(exe),
            "eval",
            "--scene",
            "--no-fs",
            "--critique",
            "--json",
            "--unit",
            safe_unit,
            "--profile",
            profile,
            "--strict" if use_strict else "--no-strict",
            "--view",
            view,
            "--size",
            str(clamped_size),
            "--out",
            str(glb_path),
            "--render",
            str(preview_path),
            str(script_path),
        ]
        return subprocess.run(
            cmd,
            cwd=str(out_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            creationflags=NO_WINDOW,
            stdin=subprocess.DEVNULL,
            check=False,
        )

    with _LOCK:
        script_path.write_text(clean_code + "\n", encoding="utf-8")
        if preview_path.exists():
            try:
                preview_path.unlink()
            except OSError:
                pass
        strict_fallback = False
        try:
            proc = _run(strict)
            if proc.returncode == 3 and strict:
                # Retry non-strict so user still receives GLB + studio PNG while preserving critique lint
                proc = _run(False)
                strict_fallback = proc.returncode == 0
        except subprocess.TimeoutExpired:
            return ScultaExecResult(
                ok=False,
                version=_sculta_version(str(exe)),
                glb_path=str(glb_path),
                script_path=str(script_path),
                error=f"Sculta timeout dopo {timeout_s:.0f}s.",
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 1),
            )

        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()
        obs: dict[str, Any] = {}
        if stdout:
            try:
                parsed = json.loads(stdout)
                if isinstance(parsed, dict):
                    obs = parsed
            except json.JSONDecodeError:
                obs = {"raw": stdout[:2000]}

        preview_url: str | None = None
        if preview_path.is_file() and preview_path.stat().st_size > 100:
            raw_png = preview_path.read_bytes()
            preview_url = "data:image/png;base64," + base64.b64encode(raw_png).decode("ascii")

        ok = proc.returncode == 0 and glb_path.is_file()
        err_msg = ""
        if not ok:
            err_msg = stderr or str(obs.get("error") or obs.get("message") or stdout[:1000] or f"Sculta exit code {proc.returncode}")

        return ScultaExecResult(
            ok=ok,
            version=_sculta_version(str(exe)),
            glb_path=str(glb_path),
            script_path=str(script_path),
            preview_path=str(preview_path) if preview_path.is_file() else None,
            preview_data_url=preview_url,
            observation=obs,
            strict_fallback=strict_fallback,
            stdout=stdout[:4000],
            error=err_msg,
            duration_ms=round((time.perf_counter() - t0) * 1000.0, 1),
        )


def open_output(*, session_id: str = "default", workspace: Path | None = None, reveal: bool = False) -> dict[str, Any]:
    out_dir = sculta_dir_for(session_id, workspace)
    glb = out_dir / "scene.glb"
    target = glb if glb.is_file() else out_dir
    try:
        if os.name == "nt":
            if reveal and glb.is_file():
                subprocess.Popen(["explorer.exe", f"/select,{glb}"])
            else:
                os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(target)] if reveal else ["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(out_dir if reveal else target)])
        return {"ok": True, "path": str(target)}
    except Exception as exc:
        return {"ok": False, "path": str(target), "error": str(exc)}
