"""What the model should know about the PC before its first command: system, shell, programs, state of the repository."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

_PROGRAMS = ("git", "gh", "node", "npm", "pnpm", "yarn", "bun", "deno", "python", "uv", "cargo", "go", "java", "dotnet", "docker", "ffmpeg")


@lru_cache(maxsize=1)
def _computer() -> str:
    if os.name == "nt":
        build = sys.getwindowsversion().build
        system = f"Windows {'11' if build >= 22000 else platform.release()}"
        shell = " I comandi passano da Windows PowerShell 5.1: per unirne due usa `;`, perché `&&` e `||` lì non esistono."
    else:
        system, shell = f"macOS {platform.mac_ver()[0]}" if sys.platform == "darwin" else "Linux", ""
    found = [name for name in _PROGRAMS if shutil.which(name)]
    return f"Il PC ha {system}.{shell}" + (f" Programmi installati: {', '.join(found)}." if found else "")


def _repository(workspace: Path) -> str:
    if not any((folder / ".git").exists() for folder in (workspace, *workspace.parents)):
        return ""
    try:
        done = subprocess.run(
            # A repository may name a program of its own to be started here: not without the person knowing.
            ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "status", "--porcelain=v1", "--branch"],
            cwd=workspace, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    head, _, changed = done.stdout.partition("\n")
    if done.returncode or not head.startswith("## "):
        return ""
    branch = head[3:].removeprefix("No commits yet on ").split("...")[0]
    return f"Il progetto è un repository git, ramo {branch}, {'con modifiche non ancora in un commit' if changed.strip() else 'senza modifiche in sospeso'}."


def describe(workspace: Path) -> str:
    return "\n".join(filter(None, (_computer(), _repository(workspace))))
