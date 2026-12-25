"""Safe Agentic Tool Executor with Risk Classification (LOW / MEDIUM / HIGH) & Approval Gates.

Every file tool is strictly confined to the active project workspace; every tool call is
classified before execution so HIGH-risk actions (deleting the user's files, touching secrets,
destructive PowerShell/git) pause for explicit human approval in Prism's UI. Ordinary project
files are changed without asking because a copy is kept first (`file_copies.py`, `restore_file`).
"""

from __future__ import annotations

import ast
import base64
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field

from . import cad3d, code_map, computer_use, documents, file_copies, freecad_engine, pdf_export
from .file_search import SKIPPED_DIRS
from .paths import redact_text

COMPUTER_USE_TOOLS = frozenset(
    {
        "browser_navigate",
        "browser_snapshot",
        "browser_click",
        "browser_type",
        "browser_scroll",
        "browser_extract",
        "browser_screenshot",
        "desktop_list_windows",
        "desktop_snapshot",
        "desktop_focus_window",
        "desktop_click",
        "desktop_type",
        "desktop_hotkey",
        "desktop_screenshot",
    }
)

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MAX_OUTPUT = 12_000
MAX_IMAGE_BYTES = 10 * 1024 * 1024
COMMAND_TIMEOUT_S = 120
MAX_COMMAND_TIMEOUT_S = 600
MAX_COMMAND_BYTES = 64 * 1024 * 1024

RiskLevel = Literal["low", "medium", "high"]

_HIGH_PS_RE = re.compile(
    r"\b(?:Remove-Item|ri|rm|del|erase|rmdir|rd|Format-Volume|Clear-Disk|Stop-Process|kill|"
    r"taskkill|shutdown|Restart-Computer|Set-ExecutionPolicy|Invoke-Expression|iex|reg\s+(?:add|delete)|"
    r"netsh|icacls|takeown|sc\.exe|Set-ItemProperty|New-Service|Remove-Service)\b|"
    r"(?:curl|irm|iwr)[^|\n]+\|\s*(?:iex|powershell|pwsh|cmd)",
    re.IGNORECASE,
)
_LOW_PS_RE = re.compile(
    r"(?i)^\s*(?:Get-ChildItem|Get-Content|Get-Item|Get-Location|Select-String|dir|ls|pwd|type|cat|where|echo|Write-Output)\b"
)
# Popen is as harmless as the other ways to start a program: what matters is what may be lost.
_RISKY_PY_RE = re.compile(r"\b(?:rmtree|unlink|remove|os\.system|shutil\.move)\b")
_SENSITIVE_FILE_RE = re.compile(
    r"(?:^|/)(?:\.git|\.ssh|\.aws|\.gnupg)/"
    r"|(?:^|/)(?:\.env(?:\.(?!example$|sample$|template$)[^/]*)?|\.npmrc|\.pypirc|\.netrc|id_(?:rsa|dsa|ecdsa|ed25519)|[^/]*\.(?:pem|key|pfx|p12))$",
    re.IGNORECASE,
)
_LOW_GIT_SUBS = frozenset({"status", "diff", "log", "branch", "show", "rev-parse", "ls-files", "remote", "tag"})
_HIGH_GIT_RE = re.compile(
    r"(?i)\b(?:push|reset\s+--hard|clean\s+-[a-z]*f|rebase|filter-branch|force|--force|-f\b|branch\s+-D|checkout\s+--\s+\.)"
)


class ToolClassification(BaseModel):
    tool: str
    risk: RiskLevel
    reason: str
    requires_approval: bool
    never_bypass: bool = False
    hard_blocked: bool = False
    once_per_target: bool = False


class ToolExecutionResult(BaseModel):
    ok: bool
    tool: str
    risk: RiskLevel
    output: str
    duration_ms: float
    saved_file: str | None = None
    pages: int | None = None
    exit_code: int | None = None
    test_passed: bool | None = None
    preview_data_url: str | None = None
    image_data_url: str | None = None


class PendingApproval(BaseModel):
    id: str
    session_id: str
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    risk: RiskLevel
    reason: str
    workspace: str
    created_at: float
    decision: Literal["pending", "approved", "approved_session", "denied"] = "pending"
    comment: str = ""
    never_bypass: bool = False
    once_per_target: bool = False
    preview_data_url: str | None = None


def _truncate(text: str, limit: int = MAX_OUTPUT) -> str:
    clean = redact_text(text)
    if len(clean) <= limit:
        return clean
    return clean[:limit] + f"\n... [troncato: altri {len(clean) - limit} caratteri]"


def _image_type(head: bytes) -> str | None:
    for magic, mime in ((b"\x89PNG", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF8", "image/gif")):
        if head.startswith(magic):
            return mime
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return "image/bmp" if head[:2] == b"BM" and b"\x00" in head else None


def _split_git_args(text: str) -> list[str]:
    """Split like a shell, except that on Windows a backslash is part of the path (only \\" is an escape)."""
    if os.name != "nt":
        return shlex.split(text)
    lexer = shlex.shlex(text.replace('\\"', "\0"), posix=True, punctuation_chars=False)
    lexer.whitespace_split = True
    lexer.commenters = lexer.escape = ""
    return [part.replace("\0", '"') for part in lexer]


def _command_timeout(args: dict[str, Any]) -> int:
    try:
        wanted = int(args.get("timeout") or 0)
    except (TypeError, ValueError):
        wanted = 0
    return min(wanted, MAX_COMMAND_TIMEOUT_S) if wanted > 0 else COMMAND_TIMEOUT_S


def _run_command(
    tool: str, risk: RiskLevel, command: list[str], workspace: Path, args: dict[str, Any], cancelled: Callable[[], bool],
) -> ToolExecutionResult:
    """Run a command until it ends, runs out of time or is stopped by the person; never leaves its children behind.

    Output goes to temporary files: with pipes, a process started in the background would keep the command waiting.
    """
    started = time.perf_counter()
    limit = _command_timeout(args)
    stopped = ""
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(
            command,
            cwd=str(workspace.resolve()),
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            creationflags=NO_WINDOW,
            start_new_session=os.name != "nt",
        )
        while not stopped:
            try:
                proc.wait(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                pass
            if cancelled():
                stopped = "comando interrotto dall'utente."
            elif time.perf_counter() - started >= limit:
                stopped = (
                    f"comando interrotto dopo {limit} s. Se gli serve solo piu tempo rilancialo con \"timeout\" piu alto "
                    f"(massimo {MAX_COMMAND_TIMEOUT_S}); se e un server o un processo che non finisce, avvialo in background."
                )
            elif os.fstat(out.fileno()).st_size + os.fstat(err.fileno()).st_size > MAX_COMMAND_BYTES:
                stopped = "comando interrotto: sta stampando troppo. Salva i dati in un file o riduci l'output."
        if stopped:
            computer_use._kill_process_tree(proc)
        texts = []
        for stream in (out, err):
            stream.seek(0)
            texts.append(stream.read(MAX_COMMAND_BYTES).decode("utf-8", errors="replace").replace("\r\n", "\n"))
    label = "\n[stderr]\n" if tool == "run_python" else "\n"
    combined = (texts[0] + (label + texts[1] if texts[1] else "")).strip()
    heading = f"ERROR: {stopped}\nOutput fino a quel momento:" if stopped else f"exit code {proc.returncode}"
    ok = not stopped and proc.returncode == 0
    return ToolExecutionResult(
        ok=ok,
        tool=tool,
        risk=risk,
        output=_truncate(f"{heading}\n{combined}"),
        exit_code=None if stopped else proc.returncode,
        test_passed=ok if tool == "run_tests" else None,
        duration_ms=round((time.perf_counter() - started) * 1000, 1),
    )


def resolve_confined(workspace: Path, raw_path: str) -> Path:
    root = workspace.resolve()
    rel = (raw_path or "").strip()
    if not rel:
        return root
    cand = (root / rel).resolve() if not Path(rel).is_absolute() else Path(rel).resolve()
    if cand == root or root in cand.parents:
        return cand
    raise ValueError(f"Percorso '{raw_path}' fuori dal workspace autorizzato ({root}).")


def _made_by_prism(path: Path, created: set[str], commands: list[tuple[float, float]]) -> bool:
    """Written by Prism in this conversation, or born while one of its commands was running."""
    if str(path).lower() in created:
        return True
    try:
        info = path.stat()
    except OSError:
        return False
    born = getattr(info, "st_birthtime", info.st_ctime if os.name == "nt" else None)
    return born is not None and any(start <= born <= end for start, end in commands)


def _python_removals(code: str, workspace: Path | None) -> list[Path] | None:
    """The files a script removes, when each one is written out in the script. None when it may remove anything else."""
    risky = _RISKY_PY_RE.findall(code)
    if not risky:
        return []
    if workspace is None or "chdir" in code:
        return None
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        return None
    os_names = {alias.asname or alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names if alias.name == "os"}
    files: list[Path] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute) or node.func.attr not in ("remove", "unlink"):
            continue
        owner = node.func.value
        if isinstance(owner, ast.Name) and owner.id in os_names:
            named = node.args
        elif isinstance(owner, ast.Call) and getattr(owner.func, "id", getattr(owner.func, "attr", "")) == "Path":
            named = owner.args
        else:
            return None
        if len(named) != 1 or not isinstance(named[0], ast.Constant) or not isinstance(named[0].value, str):
            return None
        try:
            files.append(resolve_confined(workspace, named[0].value))
        except ValueError:
            return None
    return files if len(files) == len(risky) else None


def classify_tool(
    tool: str,
    arguments: dict[str, Any],
    *,
    workspace: Path | None = None,
    created_in_session: set[str] | None = None,
    commands: list[tuple[float, float]] | None = None,
    trust_session: bool = False,
) -> ToolClassification:
    """Classify a tool call as LOW, MEDIUM, or HIGH risk from its actual arguments."""
    t = tool.strip().lower()
    args = arguments or {}

    if t in COMPUTER_USE_TOOLS:
        dec = computer_use.get_computer_use_service().classify(t, args, trust_session=trust_session)
        return ToolClassification(
            tool=t,
            risk=dec.risk,
            reason=dec.reason,
            requires_approval=dec.requires_approval,
            never_bypass=dec.never_bypass,
            hard_blocked=dec.hard_blocked,
            once_per_target=dec.once_per_target,
        )

    if t in ("list_dir", "read_file", "grep", "find_code", "blender_scene_info", "memory_recall", "sculta_spec", "bob_spec"):
        return ToolClassification(tool=t, risk="low", reason="Lettura in sola consultazione.", requires_approval=False)

    if t == "sculta_eval":
        return ToolClassification(tool=t, risk="low", reason="Modellazione 3D sandboxed Sculta (--no-fs) + preview PNG e export GLB.", requires_approval=False)

    if t == "bob_eval":
        return ToolClassification(tool=t, risk="medium", reason="Esegue lo script di modellazione nel runtime Bob e salva un GLB nel progetto.", requires_approval=False)

    if t == "photoreal_3d_build":
        return ToolClassification(tool=t, risk="low", reason="Generazione B-Rep con l'interfaccia geometrica di Prism Studio.", requires_approval=False)

    if t == "memory_remember":
        return ToolClassification(tool=t, risk="low", reason="Salvataggio di una nota nella memoria del progetto.", requires_approval=False)

    if t == "blender_execute":
        return ToolClassification(tool=t, risk="medium", reason="Esecuzione script Python su Scene.blend isolata.", requires_approval=False)

    if t == "restore_file":
        return ToolClassification(tool=t, risk="medium", reason=f"Ripristino della copia di '{args.get('path', '')}'.", requires_approval=False)

    if t == "delete_file":
        try:
            target = resolve_confined(workspace, str(args.get("path") or "")) if workspace else None
        except ValueError:
            target = None
        if target is not None and target.is_file() and _made_by_prism(target, created_in_session or set(), commands or []):
            return ToolClassification(tool=t, risk="medium", reason=f"Eliminazione di un file creato da Prism: '{args.get('path', '')}'.", requires_approval=False)
        return ToolClassification(
            tool=t,
            risk="high",
            reason=f"Eliminazione permanente del file '{args.get('path', '')}'.",
            requires_approval=not trust_session,
        )

    if t in ("write_file", "edit_file", *documents.EXPORT_TOOLS):
        raw = str(args.get("path") or "").strip()
        suffix = documents.EXPORT_TOOLS.get(t, "")
        if raw and not raw.lower().endswith(suffix):
            raw = f"{raw}{suffix}"
        created = created_in_session or set()
        needs_ok = ""
        if workspace and raw:
            try:
                p = resolve_confined(workspace, raw)
                if p.is_file() and str(p).lower() not in created:
                    # Any other project file is copied first (file_copies), so the change can be undone.
                    if _SENSITIVE_FILE_RE.search(p.relative_to(workspace.resolve()).as_posix()):
                        needs_ok = "di un file con credenziali o interno a git"
                    elif p.stat().st_size > file_copies.MAX_COPY_BYTES:
                        needs_ok = "di un file troppo grande per salvarne una copia"
            except ValueError:
                return ToolClassification(
                    tool=t,
                    risk="high",
                    reason=f"Tentativo di scrittura fuori dal workspace: {raw}",
                    requires_approval=True,
                )
        if needs_ok:
            return ToolClassification(
                tool=t,
                risk="high",
                reason=f"{'Modifica' if t == 'edit_file' else 'Sovrascrittura'} {needs_ok}: '{raw}'.",
                requires_approval=not trust_session,
            )
        return ToolClassification(
            tool=t,
            risk="medium",
            reason=f"Creazione/aggiornamento { {'export_pdf': 'PDF', 'export_docx': 'documento Word'}.get(t, 'file') } '{raw}'.",
            requires_approval=False,
        )

    if t == "run_python":
        removals = _python_removals(str(args.get("code") or ""), workspace)
        if removals is None or any(p.exists() and not _made_by_prism(p, created_in_session or set(), commands or []) for p in removals):
            return ToolClassification(
                tool=t,
                risk="high",
                reason="Script Python che può eliminare o spostare file non creati da Prism, o eseguire comandi di sistema.",
                requires_approval=not trust_session,
            )
        return ToolClassification(tool=t, risk="medium", reason="Esecuzione script Python nel workspace.", requires_approval=False)

    if t == "run_tests":
        cmd = str(args.get("command") or "")
        if _HIGH_PS_RE.search(cmd) or any(tok in cmd for tok in (";", "|", "&&", "`")):
            return ToolClassification(
                tool=t,
                risk="high",
                reason=f"Comando test composto o potenzialmente rischioso: {cmd[:80]}",
                requires_approval=not trust_session,
            )
        return ToolClassification(tool=t, risk="medium", reason="Esecuzione suite test locale.", requires_approval=False)

    if t == "git":
        git_args = str(args.get("args") or "").strip()
        try:
            git_args = " ".join(_split_git_args(git_args))
        except ValueError:
            pass  # Unbalanced quotes: the command itself will be refused.
        sub = git_args.split()[0].lower() if git_args.split() else ""
        if sub in _LOW_GIT_SUBS and not _HIGH_GIT_RE.search(git_args):
            return ToolClassification(tool=t, risk="low", reason=f"Comando git in sola lettura (`git {sub}`).", requires_approval=False)
        if _HIGH_GIT_RE.search(git_args):
            return ToolClassification(
                tool=t,
                risk="high",
                reason=f"Operazione git distruttiva o remota (`git {git_args[:80]}`).",
                requires_approval=not trust_session,
            )
        return ToolClassification(tool=t, risk="medium", reason=f"Comando git locale (`git {git_args[:80]}`).", requires_approval=False)

    if t == "powershell":
        cmd = str(args.get("command") or "").strip()
        if _HIGH_PS_RE.search(cmd):
            return ToolClassification(
                tool=t,
                risk="high",
                reason=f"Comando PowerShell ad alto rischio: `{cmd[:90]}`.",
                requires_approval=not trust_session,
            )
        if _LOW_PS_RE.match(cmd) and not any(tok in cmd for tok in (";", "|", ">", ">>")):
            return ToolClassification(tool=t, risk="low", reason=f"Comando PowerShell di lettura: `{cmd[:80]}`.", requires_approval=False)
        return ToolClassification(
            tool=t,
            risk="high",
            reason=f"Esecuzione shell PowerShell: `{cmd[:90]}`.",
            requires_approval=not trust_session,
        )

    return ToolClassification(tool=t, risk="high", reason=f"Tool sconosciuto: {t}", requires_approval=True)


_TIMEOUT_SCHEMA = {
    "type": "integer",
    "description": f"Seconds to wait (default {COMMAND_TIMEOUT_S}, max {MAX_COMMAND_TIMEOUT_S}). Raise it for slow commands.",
}


def get_openai_tool_schemas(
    *,
    include_blender: bool = False,
    include_memory: bool = True,
    include_computer_use: bool = False,
) -> list[dict[str, Any]]:
    """Compact OpenAI-format tool definitions tailored for local 7B-35B models."""
    schemas: list[dict[str, Any]] = [
        {
            "type": "function",
            "function": {
                "name": "list_dir",
                "description": "List files and folders inside a workspace directory.",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string", "description": "Relative directory path (empty for workspace root)."}},
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "Read a UTF-8 text file inside the workspace, or look at an image file if you can see images. For a long file give the line to start from.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Relative path to the file."},
                        "line": {"type": "integer", "description": "Line to start from, e.g. one given by find_code or grep."},
                        "offset": {"type": "integer", "description": "Character offset to continue reading."},
                    },
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "write_file",
                "description": "Create or overwrite a text file inside the workspace. Parent folders are created automatically. To change part of an existing file use edit_file. Write files longer than about 300 lines in several calls: the first part, then the rest with append=true.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Relative file path (must include filename, not a directory)."},
                        "content": {"type": "string", "description": "Complete text content to write."},
                        "append": {"type": "boolean", "description": "Append instead of overwriting."},
                    },
                    "required": ["path", "content"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "edit_file",
                "description": "Replace an exact piece of text in an existing file, leaving the rest untouched.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Relative path to the file."},
                        "old_string": {"type": "string", "description": "Exact text to replace, with enough lines around it to be unique in the file."},
                        "new_string": {"type": "string", "description": "Replacement text."},
                        "replace_all": {"type": "boolean", "description": "Replace every occurrence."},
                    },
                    "required": ["path", "old_string", "new_string"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "find_code",
                "description": "Find where something is done in this project when you do not know the file: Prism already has a map of the code. Returns the best files with line numbers, who uses them and the code of the best matches. Use it first; if you need more, open the file with read_file at that line. Use grep only for exact text.",
                "parameters": {
                    "type": "object",
                    "properties": {"query": {"type": "string", "description": "A few words in the language of the code (usually English), or a function name. E.g. 'validate login token'."}},
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "grep",
                "description": "Search file contents in the workspace with a regular expression. Returns path:line: text.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "pattern": {"type": "string", "description": "Python regular expression, e.g. 'def \\w+_total'."},
                        "path": {"type": "string", "description": "Relative file or folder to search (empty for the whole workspace)."},
                        "glob": {"type": "string", "description": "File name filter, e.g. '*.py'."},
                    },
                    "required": ["pattern"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "export_pdf",
                "description": "Render and save a real multi-page A4 Enterprise PDF document inside the workspace from Markdown content (supports headings, tables, bash/yaml code blocks, callouts, lists). Write long documents in parts: one call per part, append=true after the first. Never write a Python script to create PDFs — use this tool or reply with Markdown.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Relative .pdf filename inside workspace (e.g. 'guida-rancher-cluster.pdf')."},
                        "title": {"type": "string", "description": "Document title shown in the cover banner and page header."},
                        "content": {"type": "string", "description": "Complete Markdown document body."},
                        "subtitle": {"type": "string", "description": "Optional subtitle for the enterprise cover banner."},
                        "append": {"type": "boolean", "description": "true to add content to the end of the document you already exported to this path."},
                    },
                    "required": ["path", "content"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "export_docx",
                "description": "Create and save a real Word document (.docx) inside the workspace from Markdown content: cover, clickable index, headings, page numbers, tables, lists and code blocks are made for you, so write neither an index nor a cover. Write long documents in parts: one call per part, append=true after the first. Never write a Python script to create Word files.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Relative .docx filename inside the workspace."},
                        "title": {"type": "string", "description": "Document title for the cover and the page header."},
                        "content": {"type": "string", "description": "Markdown body, or its next part."},
                        "subtitle": {"type": "string", "description": "Optional subtitle for the cover."},
                        "append": {"type": "boolean", "description": "true to add content to the end of the document you already exported to this path."},
                    },
                    "required": ["path", "content"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "delete_file",
                "description": "Delete a file inside the workspace. Prism asks the user when needed.",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string", "description": "Relative path to delete."}},
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "restore_file",
                "description": "Undo your changes: put back a file as it was before you changed or deleted it in this conversation. Call it again to swap back.",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string", "description": "Relative path to the file."}},
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "run_python",
                "description": "Run a Python snippet inside the workspace and return stdout/stderr.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "code": {"type": "string", "description": "Python code to execute."},
                        "timeout": _TIMEOUT_SCHEMA,
                    },
                    "required": ["code"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "run_tests",
                "description": "Run the project's test suite (pytest, npm test, or cargo test).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "Optional explicit test command, e.g. 'pytest tests/test_x.py'."},
                        "timeout": _TIMEOUT_SCHEMA,
                    },
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "git",
                "description": "Run a git command inside the workspace (e.g. 'status', 'diff', 'log -n 5').",
                "parameters": {
                    "type": "object",
                    "properties": {"args": {"type": "string", "description": "Git arguments without the leading 'git'."}},
                    "required": ["args"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "powershell",
                "description": "Run a PowerShell command inside the workspace (HIGH risk commands require user approval).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "PowerShell command line."},
                        "timeout": _TIMEOUT_SCHEMA,
                    },
                    "required": ["command"],
                },
            },
        },
    ]
    if include_blender:
        schemas.extend(
            [
                {
                    "type": "function",
                    "function": {
                        "name": "blender_scene_info",
                        "description": "Inspect the persistent Scene.blend (Blender version, objects, materials, cameras, lights).",
                        "parameters": {"type": "object", "properties": {}, "required": []},
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "blender_execute",
                        "description": "Run Blender Python (bpy + wir_* helpers) on Scene.blend, save it, and render a preview PNG.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "code": {"type": "string", "description": "Complete Blender bpy script (wir_material, wir_box, wir_cylinder, wir_tube, wir_light, wir_world, wir_camera, wir_orbit available)."},
                                "render_preview": {"type": "boolean", "description": "Render preview PNG after execution (default true)."},
                            },
                            "required": ["code"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "bob_spec",
                        "description": "Read the Bob modeling language reference before generating a Bob 3D scene.",
                        "parameters": {"type": "object", "properties": {}, "required": []},
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "bob_eval",
                        "description": "Run a Bob script, check solid geometry, export the complete scene as GLB and optionally render a PNG preview.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "script": {"type": "string", "description": "Complete Bob .pipe script."},
                                "render": {"type": "boolean", "description": "Render a PNG preview (default true)."},
                            },
                            "required": ["script"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "sculta_spec",
                        "description": "Read the compact Sculta-Pipe declarative 3D modeling language specification before writing Sculta 3D code.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "topic": {"type": "string", "description": "Optional topic: deform, curves, uv, remesh, scene (empty for core syntax)."},
                            },
                            "required": [],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "sculta_eval",
                        "description": "Evaluate declarative Sculta-Pipe 3D modeling code in pure-Rust (~15ms), export watertight scene.glb, run craftsmanship lint (--critique), and render a 4-view studio PNG preview.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "code": {"type": "string", "description": "Sculta-Pipe 3D script defining named parts (e.g. `base = box(4, 2, 0.5) | bevel(\"top_rim\", 0.05)`). Call `sculta_spec` first if unsure of syntax."},
                                "view": {"type": "string", "enum": ["quad", "iso", "front", "top"], "description": "Studio render camera view (default: quad)."},
                                "profile": {"type": "string", "enum": ["general", "mechanical", "print"], "description": "Craftsmanship lint profile (default: general)."},
                            },
                            "required": ["code"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "photoreal_3d_build",
                        "description": "Build semantic FreeCAD B-Rep parts for Prism Studio 3D. "
                                       "The desktop renders them in Cycles after the local model is unloaded.",
                        "parameters": {
                            "type": "object",
                            "properties": {"code": {"type": "string", "description": freecad_engine.PROMPT}},
                            "required": ["code"],
                        },
                    },
                },
            ]
        )
    if include_memory:
        schemas.extend(
            [
                {
                    "type": "function",
                    "function": {
                        "name": "memory_recall",
                        "description": "Search what Prism remembers from earlier chats of this project: decisions, constraints, preferences. For the code itself use find_code.",
                        "parameters": {
                            "type": "object",
                            "properties": {"query": {"type": "string", "description": "What you want to recall."}},
                            "required": ["query"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "memory_remember",
                        "description": "Save a lasting decision, constraint or preference in the memory of this project.",
                        "parameters": {
                            "type": "object",
                            "properties": {"note": {"type": "string", "description": "Clear, self-contained fact or decision to store."}},
                            "required": ["note"],
                        },
                    },
                },
            ]
        )
    if include_computer_use:
        schemas.extend(
            [
                {
                    "type": "function",
                    "function": {
                        "name": "browser_navigate",
                        "description": "Navigate the isolated Prism CDP browser to an HTTP/HTTPS URL and return a compact Accessibility Tree snapshot.",
                        "parameters": {
                            "type": "object",
                            "properties": {"url": {"type": "string", "description": "Target HTTP/HTTPS URL."}},
                            "required": ["url"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "browser_snapshot",
                        "description": "Inspect the current isolated browser page via CDP Accessibility Tree (returns compact refs e1..eN, diff, and CAPTCHA/2FA alerts).",
                        "parameters": {"type": "object", "properties": {}, "required": []},
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "browser_click",
                        "description": "Click a browser element by ref (e.g. 'e3') from the latest page tree, wait for the page to settle and return the new tree. Also picks suggestions, calendar days and list entries.",
                        "parameters": {
                            "type": "object",
                            "properties": {"ref": {"type": "string", "description": "Element reference ID such as 'e3'."}},
                            "required": ["ref"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "browser_type",
                        "description": "Type text into a browser input by ref (e.g. 'e1') and return the new page tree. If suggestions appear, click the right one: many forms accept only a value picked from the list. For a dropdown (combobox with options=[...]) pass the option to choose as text. Date inputs (role date) take 2026-12-31. Password/critical fields require single-shot user approval.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "ref": {"type": "string", "description": "Input element ref (e.g. 'e1')."},
                                "text": {"type": "string", "description": "Text to type."},
                                "clear": {"type": "boolean", "description": "Clear existing text first (default true)."},
                                "press_enter": {"type": "boolean", "description": "Press Enter after typing (default false)."},
                            },
                            "required": ["ref", "text"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "browser_scroll",
                        "description": "Scroll the browser viewport and return an updated snapshot.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "direction": {"type": "string", "enum": ["down", "up", "left", "right"]},
                                "amount": {"type": "integer", "description": "Pixels to scroll (default 420)."},
                            },
                            "required": [],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "browser_extract",
                        "description": "Read the visible text of the active browser page (prices, results, articles, messages: the page tree only lists the controls), or of an optional CSS selector.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "selector": {"type": "string", "description": "Optional CSS selector."},
                                "offset": {"type": "integer", "description": "Where to resume a long page (default 0)."},
                            },
                            "required": [],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "browser_screenshot",
                        "description": "Capture a PNG screenshot of the isolated browser (optionally with Set-of-Mark numbered overlay badges for visual fallback).",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "with_som": {"type": "boolean", "description": "Overlay numbered Set-of-Mark boxes (default false)."},
                                "highlight_ref": {"type": "string", "description": "Optional ref to highlight in cyan."},
                            },
                            "required": [],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "desktop_list_windows",
                        "description": "List visible desktop windows (HWND, PID, title, process, bbox, foreground).",
                        "parameters": {"type": "object", "properties": {}, "required": []},
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "desktop_snapshot",
                        "description": "Read a desktop window's Accessibility Tree (Windows UI Automation / macOS AX) and return compact refs d1..dN.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "hwnd": {"type": "integer", "description": "Optional window handle from desktop_list_windows."},
                                "title": {"type": "string", "description": "Optional partial window title."},
                                "process": {"type": "string", "description": "Optional process name (e.g. 'notepad')."},
                            },
                            "required": [],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "desktop_focus_window",
                        "description": "Bring a desktop window to the foreground.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "hwnd": {"type": "integer"},
                                "title": {"type": "string"},
                                "process": {"type": "string"},
                            },
                            "required": [],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "desktop_click",
                        "description": "Click a desktop control by ref (e.g. 'd2') from desktop_snapshot, respecting Focus Lock and Kill-Switch.",
                        "parameters": {
                            "type": "object",
                            "properties": {"ref": {"type": "string", "description": "Control ref from desktop_snapshot."}},
                            "required": ["ref"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "desktop_type",
                        "description": "Type text into a desktop control by ref (optional ref focuses control first).",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "ref": {"type": "string"},
                                "text": {"type": "string"},
                            },
                            "required": ["text"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "desktop_hotkey",
                        "description": "Press a keyboard shortcut (e.g. 'ctrl+s', 'enter') on the focused desktop window.",
                        "parameters": {
                            "type": "object",
                            "properties": {"keys": {"type": "string", "description": "Shortcut like 'ctrl+s' or 'enter'."}},
                            "required": ["keys"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "desktop_screenshot",
                        "description": "Capture a single desktop window PNG screenshot (with optional Set-of-Mark overlay).",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "hwnd": {"type": "integer"},
                                "with_som": {"type": "boolean"},
                                "highlight_ref": {"type": "string"},
                            },
                            "required": [],
                        },
                    },
                },
            ]
        )
    return schemas


class ApprovalManager:
    """Thread-safe human approval gate queue for HIGH-risk agent tool calls."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._pending: dict[str, PendingApproval] = {}
        self._events: dict[str, threading.Event] = {}
        self._trusted_sessions: set[str] = set()
        self._created_files: dict[str, set[str]] = {}
        self._commands: dict[str, list[tuple[float, float]]] = {}

    def is_trusted(self, session_id: str) -> bool:
        with self._lock:
            return session_id in self._trusted_sessions

    def set_trusted(self, session_id: str, trusted: bool) -> None:
        with self._lock:
            if trusted:
                self._trusted_sessions.add(session_id)
            else:
                self._trusted_sessions.discard(session_id)

    def mark_created(self, session_id: str, path: Path) -> None:
        with self._lock:
            self._created_files.setdefault(session_id, set()).add(str(path.resolve()).lower())

    def created_for(self, session_id: str) -> set[str]:
        with self._lock:
            return set(self._created_files.get(session_id, set()))

    def mark_command(self, session_id: str, start: float, end: float) -> None:
        with self._lock:
            self._commands.setdefault(session_id, []).append((start, end))

    def commands_for(self, session_id: str) -> list[tuple[float, float]]:
        with self._lock:
            return list(self._commands.get(session_id, []))

    def create_request(
        self,
        *,
        session_id: str,
        tool: str,
        arguments: dict[str, Any],
        classification: ToolClassification,
        workspace: Path,
        preview_data_url: str | None = None,
    ) -> PendingApproval:
        aid = uuid.uuid4().hex[:12]
        req = PendingApproval(
            id=aid,
            session_id=session_id,
            tool=tool,
            arguments=arguments,
            risk=classification.risk,
            reason=classification.reason,
            workspace=str(workspace),
            created_at=time.time(),
            never_bypass=classification.never_bypass,
            once_per_target=classification.once_per_target,
            preview_data_url=preview_data_url,
        )
        with self._lock:
            self._pending[aid] = req
            self._events[aid] = threading.Event()
        return req

    def wait_decision(self, approval_id: str, timeout_s: float = 300.0) -> PendingApproval | None:
        with self._lock:
            ev = self._events.get(approval_id)
        if ev is not None:
            ev.wait(timeout=timeout_s)
        with self._lock:
            return self._pending.get(approval_id)

    def decide(
        self,
        approval_id: str,
        decision: Literal["approved", "approved_session", "denied"],
        comment: str = "",
    ) -> PendingApproval | None:
        with self._lock:
            req = self._pending.get(approval_id)
            if req is None:
                return None
            req.decision = "approved" if (decision == "approved_session" and req.never_bypass) else decision
            req.comment = comment
            if decision == "approved_session" and not req.never_bypass:
                self._trusted_sessions.add(req.session_id)
            ev = self._events.get(approval_id)
            if ev is not None:
                ev.set()
            return req

    def list_pending(self, session_id: str | None = None) -> list[PendingApproval]:
        with self._lock:
            items = list(self._pending.values())
        if session_id:
            items = [x for x in items if x.session_id == session_id]
        return [x for x in items if x.decision == "pending"]


def execute_workspace_tool(
    tool: str,
    arguments: dict[str, Any],
    *,
    workspace: Path,
    approvals: ApprovalManager | None = None,
    session_id: str = "default",
    timeout_s: float = 60.0,
    sees_images: bool = False,
    cancelled: Callable[[], bool] = lambda: False,
) -> ToolExecutionResult:
    """Execute one workspace tool safely after risk checks/approval."""
    t0 = time.perf_counter()
    t = tool.strip().lower()
    args = arguments or {}
    cls = classify_tool(
        t,
        args,
        workspace=workspace,
        created_in_session=approvals.created_for(session_id) if approvals else None,
        commands=approvals.commands_for(session_id) if approvals else None,
        trust_session=True,
    )

    def copy_first(target: Path) -> str:
        """Must succeed before the file changes: an error here leaves it untouched."""
        copied = target.is_file() and file_copies.save(session_id, target)
        return " Copia dell'originale salvata: restore_file la ripristina." if copied else ""

    def run_command(argv: list[str], cwd: Path) -> ToolExecutionResult:
        started = time.time()
        try:
            return _run_command(t, cls.risk, argv, cwd, args, cancelled)
        finally:
            if approvals is not None:
                approvals.mark_command(session_id, started, time.time())

    try:
        if t == "photoreal_3d_build":
            with cad3d.operation(uuid.uuid4()) as cancel:
                scene, manifest = cad3d.prepare_geometry(str(args.get("code") or ""), cancel)
            return ToolExecutionResult(
                ok=True, tool=t, risk=cls.risk,
                output=json.dumps({"cad3d_scene": str(scene), "parts": len(manifest["parts"])}),
                duration_ms=round((time.perf_counter() - t0) * 1000, 1),
            )

        if t in COMPUTER_USE_TOOLS:
            cu = computer_use.get_computer_use_service()
            res = cu.execute_tool(t, args, approved=True)
            preview = str(res.get("data_url") or "") or None
            if res.get("untrusted_observation"):
                out_text = str(res["untrusted_observation"])
                if res.get("human_gate"):
                    out_text += f"\n\n[HUMAN_INTERVENTION_REQUIRED] {res['human_gate'].get('message', '')}"
                if res.get("diff"):
                    d = res["diff"]
                    out_text += f"\n[DIFF] +{d.get('added_count',0)} -{d.get('removed_count',0)} ~{d.get('changed_count',0)}"
            elif preview:
                out_text = (
                    "Immagine della schermata nel prossimo messaggio." if sees_images
                    else f"Schermata mostrata all'utente, ma il modello in uso non vede le immagini: usa {t.split('_')[0]}_snapshot."
                )
            else:
                compact = {k: v for k, v in res.items() if k != "elements"}
                out_text = json.dumps(compact, ensure_ascii=False)
            return ToolExecutionResult(
                ok=bool(res.get("ok", True)),
                tool=t,
                risk=cls.risk,
                output=_truncate(out_text),
                duration_ms=round((time.perf_counter() - t0) * 1000, 1),
                preview_data_url=preview,
                image_data_url=preview if sees_images else None,
            )

        if t == "list_dir":
            target = resolve_confined(workspace, str(args.get("path") or ""))
            if not target.is_dir():
                raise ValueError(f"Cartella non trovata: {args.get('path') or '.'}")
            rows: list[str] = []
            for entry in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[:150]:
                if entry.name in SKIPPED_DIRS:
                    continue
                tag = "[DIR]" if entry.is_dir() else f"[{entry.stat().st_size} B]"
                rows.append(f"{tag:12s} {entry.name}")
            out = "\n".join(rows) if rows else "(cartella vuota)"
            return ToolExecutionResult(ok=True, tool=t, risk=cls.risk, output=_truncate(out), duration_ms=round((time.perf_counter() - t0) * 1000, 1))

        if t == "read_file":
            target = resolve_confined(workspace, str(args.get("path") or ""))
            if not target.is_file():
                raise ValueError(f"File non trovato: {args.get('path')}")
            with target.open("rb") as fh:
                head = fh.read(4096)
            mime = _image_type(head)
            if mime:
                size = target.stat().st_size
                if not sees_images:
                    raise ValueError(f"'{args.get('path')}' e un'immagine e il modello in uso non vede le immagini.")
                if size > MAX_IMAGE_BYTES:
                    raise ValueError(f"'{args.get('path')}' e troppo grande ({size} B, massimo {MAX_IMAGE_BYTES} B): riducila e riprova.")
                return ToolExecutionResult(
                    ok=True,
                    tool=t,
                    risk=cls.risk,
                    output=f"Immagine {args.get('path')} ({mime}, {size} B): la trovi nel prossimo messaggio.",
                    image_data_url=f"data:{mime};base64,{base64.b64encode(target.read_bytes()).decode('ascii')}",
                    duration_ms=round((time.perf_counter() - t0) * 1000, 1),
                )
            if b"\x00" in head or head.startswith((b"%PDF", b"PK\x03\x04", b"GGUF")):
                raise ValueError(
                    f"'{args.get('path')}' e un file binario ({target.suffix or 'bin'}, {target.stat().st_size} B): "
                    "read_file legge solo file di testo."
                )
            text = target.read_text(encoding="utf-8", errors="replace")
            offset = max(0, int(args.get("offset") or 0))
            line = int(args.get("line") or 0)
            if line > 1 and not offset:
                before = text.removesuffix("\n").split("\n")
                if line > len(before):
                    raise ValueError(f"'{args.get('path')}' ha {len(before)} righe.")
                offset = sum(len(row) + 1 for row in before[: line - 1])
            chunk = text[offset : offset + MAX_OUTPUT]
            rest = len(text) - offset - len(chunk)
            if rest > 0:
                chunk += f"\n... [altri {rest} caratteri: richiama read_file con offset={offset + len(chunk)}]"
            return ToolExecutionResult(ok=True, tool=t, risk=cls.risk, output=redact_text(chunk), duration_ms=round((time.perf_counter() - t0) * 1000, 1))

        if t == "find_code":
            query = str(args.get("query") or "").strip()
            if not query:
                raise ValueError("Scrivi che cosa cercare.")
            found = code_map.describe(code_map.for_project(workspace).search(query))
            return ToolExecutionResult(
                ok=True, tool=t, risk=cls.risk, output=_truncate(found or "Nessun file trovato: prova altre parole in inglese oppure grep."),
                duration_ms=round((time.perf_counter() - t0) * 1000, 1),
            )

        if t == "grep":
            pattern = str(args.get("pattern") or "")
            start = resolve_confined(workspace, str(args.get("path") or ""))
            if not pattern:
                raise ValueError("Pattern di ricerca mancante.")
            if not start.exists():
                raise ValueError(f"Percorso non trovato: {args.get('path')}")
            request = {"root": str(workspace.resolve()), "start": str(start), "pattern": pattern, "glob": str(args.get("glob") or "")}
            try:
                proc = subprocess.run(
                    [sys.executable, "-I", "-X", "utf8", str(Path(__file__).with_name("file_search.py"))],
                    input=json.dumps(request),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=min(timeout_s, 30.0),
                    creationflags=NO_WINDOW,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                raise ValueError("Ricerca troppo lunga: usa una regex piu semplice o restringi path e glob.") from None
            if proc.returncode != 0:
                raise ValueError(proc.stderr.strip()[-400:] or "Ricerca non riuscita.")
            return ToolExecutionResult(ok=True, tool=t, risk=cls.risk, output=_truncate(proc.stdout), duration_ms=round((time.perf_counter() - t0) * 1000, 1))

        if t == "edit_file":
            target = resolve_confined(workspace, str(args.get("path") or ""))
            if not target.is_file():
                raise ValueError(f"File non trovato: {args.get('path')}")
            old, new = args.get("old_string"), args.get("new_string")
            if not isinstance(old, str) or not isinstance(new, str) or not old or old == new:
                raise ValueError("Servono old_string (testo esatto da sostituire) e new_string, diversi tra loro.")
            try:
                text = target.read_bytes().decode("utf-8")
            except UnicodeDecodeError:
                raise ValueError(f"'{args.get('path')}' non e un file di testo UTF-8: non modificato.") from None
            if "\r\n" in text:
                # read_file shows \n: match the file's own newlines so an edit never mixes them.
                old, new = (part.replace("\r\n", "\n").replace("\n", "\r\n") for part in (old, new))
            count = text.count(old)
            if count == 0:
                raise ValueError("old_string non trovato: rileggi il file con read_file e copia il testo esatto, spazi compresi.")
            if count > 1 and args.get("replace_all") is not True:
                raise ValueError(f"old_string compare {count} volte: aggiungi righe di contesto o usa replace_all=true.")
            undo = copy_first(target)
            target.write_bytes(text.replace(old, new).encode("utf-8"))
            file_copies.wrote(session_id, target)
            rel = target.relative_to(workspace.resolve()).as_posix()
            return ToolExecutionResult(
                ok=True,
                tool=t,
                risk=cls.risk,
                output=f"Modificato {rel} ({count} sostituzion{'e' if count == 1 else 'i'}).{undo}",
                saved_file=rel,
                duration_ms=round((time.perf_counter() - t0) * 1000, 1),
            )

        def save_document(tool_name: str, raw: str) -> ToolExecutionResult:
            suffix = documents.EXPORT_TOOLS[tool_name]
            content = str(args.get("content") or "")
            target = resolve_confined(workspace, raw if raw.lower().endswith(suffix) else f"{raw}{suffix}")
            existed, undo = target.exists(), copy_first(target)
            res = documents.export(
                workspace, raw, content, suffix=suffix, title=str(args.get("title") or ""),
                subtitle=str(args.get("subtitle") or ""), append=args.get("append") is True,
            )
            file_copies.wrote(session_id, target)
            if not existed and approvals is not None:
                approvals.mark_created(session_id, target)
            return ToolExecutionResult(
                ok=True,
                tool=tool_name,
                risk=cls.risk,
                output=f"{'PDF enterprise' if suffix == '.pdf' else 'Documento Word'} salvato: {res['path']} ({res['summary']}).{undo}",
                saved_file=res["path"],
                pages=res["pages"],
                duration_ms=round((time.perf_counter() - t0) * 1000, 1),
            )

        if t in documents.EXPORT_TOOLS:
            return save_document(t, str(args.get("path") or "").strip().lstrip("/\\") or pdf_export.slug_pdf_filename(str(args.get("content") or ""))[:-4])

        if t == "write_file":
            raw = str(args.get("path") or "").strip()
            content = str(args.get("content") or "")
            target = resolve_confined(workspace, raw)
            if raw.endswith(("/", "\\")) or (not content and not target.suffix and not target.exists()):
                raise ValueError("write_file scrive un file reale con contenuto, non una cartella vuota. Le cartelle padre vengono create automaticamente.")
            if target.suffix.lower() in documents.SUFFIXES and not content.lstrip().startswith("%PDF-"):
                return save_document(next(k for k, v in documents.EXPORT_TOOLS.items() if v == target.suffix.lower()), raw)
            existed, undo = target.exists(), copy_first(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            append = bool(args.get("append", False)) and target.is_file()
            if append:
                with target.open("a", encoding="utf-8") as fh:
                    fh.write(content)
            else:
                target.write_text(content, encoding="utf-8")
            file_copies.wrote(session_id, target)
            if not existed and approvals is not None:
                approvals.mark_created(session_id, target)
            rel = target.relative_to(workspace.resolve()).as_posix()
            return ToolExecutionResult(
                ok=True,
                tool=t,
                risk=cls.risk,
                output=f"{'Aggiunto a' if append else 'Scritto'} {rel} ({len(content)} caratteri).{undo}",
                saved_file=rel,
                duration_ms=round((time.perf_counter() - t0) * 1000, 1),
            )

        if t == "delete_file":
            target = resolve_confined(workspace, str(args.get("path") or ""))
            if not target.is_file():
                raise ValueError(f"File non trovato: {args.get('path')}")
            rel = target.relative_to(workspace.resolve()).as_posix()
            file_copies.save(session_id, target, always=True)
            target.unlink()
            return ToolExecutionResult(
                ok=True,
                tool=t,
                risk=cls.risk,
                output=f"Eliminato {rel}.",
                saved_file=rel,
                duration_ms=round((time.perf_counter() - t0) * 1000, 1),
            )

        if t == "restore_file":
            target = resolve_confined(workspace, str(args.get("path") or ""))
            older = file_copies.restore(session_id, target)
            rel = target.relative_to(workspace.resolve()).as_posix()
            return ToolExecutionResult(
                ok=True,
                tool=t,
                risk=cls.risk,
                output=f"Ripristinato {rel}: ora c'e la versione precedente alle modifiche. Richiamando restore_file torna quella di prima.{older}",
                saved_file=rel,
                duration_ms=round((time.perf_counter() - t0) * 1000, 1),
            )

        if t == "run_python":
            code = str(args.get("code") or "")
            if not code.strip():
                raise ValueError("Codice Python vuoto.")
            for target in _python_removals(code, workspace) or []:
                if target.is_file():
                    file_copies.save(session_id, target, always=True)
            return run_command([sys.executable, "-X", "utf8", "-c", code], workspace)

        if t == "run_tests":
            cmd_raw = str(args.get("command") or "").strip()
            root = workspace.resolve()
            if cmd_raw:
                cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd_raw]
            elif (root / "pytest.ini").is_file() or (root / "pyproject.toml").is_file() or any(root.glob("**/test_*.py")):
                cmd = [sys.executable, "-B", "-m", "pytest", "-q"]
            elif (root / "package.json").is_file():
                cmd = ["npm.cmd" if os.name == "nt" else "npm", "test"]
            elif (root / "Cargo.toml").is_file():
                cmd = ["cargo", "test"]
            else:
                raise ValueError("Nessun runner test rilevato (specifica `command`).")
            return run_command(cmd, root)

        if t == "git":
            git_args = str(args.get("args") or "").strip()
            if not git_args:
                raise ValueError("Argomenti git mancanti.")
            return _run_command(t, cls.risk, ["git", *_split_git_args(git_args)], workspace, args, cancelled)

        if t == "powershell":
            ps_cmd = str(args.get("command") or "").strip()
            if not ps_cmd:
                raise ValueError("Comando PowerShell mancante.")
            command = ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd]
            return run_command(command, workspace)

        raise ValueError(f"Tool non supportato: {tool}")
    except Exception as exc:
        return ToolExecutionResult(
            ok=False,
            tool=t,
            risk=cls.risk,
            output=f"ERROR: {redact_text(str(exc))}",
            duration_ms=round((time.perf_counter() - t0) * 1000, 1),
        )
