"""Safe Agentic Tool Executor with Risk Classification (LOW / MEDIUM / HIGH) & Approval Gates.

File tools work in the active project, and outside it only where the person agreed (`outside.py`); every tool call is
classified before execution so HIGH-risk actions (deleting the user's files, touching secrets,
destructive PowerShell/git) pause for explicit human approval in Prism's UI. Ordinary project
files are changed without asking because a copy is kept first (`file_copies.py`, `restore_file`).
"""

from __future__ import annotations

import ast
import base64
import difflib
import errno
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Iterator, Literal

from pydantic import BaseModel, Field

from . import background, cad3d, code_check, code_map, computer_use, document_reader, documents, file_copies, freecad_engine, long_output, open_on_pc, outside, pdf_export, permissions, web
from .file_search import SKIPPED_DIRS, decoded, encoded, files_below, is_text, matches, project_files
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
DOCUMENT_SEARCH_S = 25.0

RiskLevel = Literal["low", "medium", "high"]
# "approved_always" is written down for this project (`permissions.py`), "approved_session" covers everything in this chat.
Decision = Literal["approved", "approved_session", "approved_always", "denied"]

_HIGH_PS_RE = re.compile(
    r"\b(?:Remove-Item|ri|rm|del|erase|rmdir|rd|Format-Volume|Clear-Disk|Stop-Process|kill|"
    r"taskkill|shutdown|Restart-Computer|Set-ExecutionPolicy|Invoke-Expression|iex|reg\s+(?:add|delete)|"
    r"netsh|icacls|takeown|sc\.exe|Set-ItemProperty|New-Service|Remove-Service)\b|"
    r"(?:curl|irm|iwr)[^|\n]+\|\s*(?:iex|powershell|pwsh|cmd)",
    re.IGNORECASE,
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
    covers: tuple[str, str] | None = None  # what one approval is good for until the end of the request, and its name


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
    images: list[tuple[str, str]] = Field(default_factory=list)  # name and data URL, for models that see


class PendingApproval(BaseModel):
    id: str
    session_id: str
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    risk: RiskLevel
    reason: str
    workspace: str
    created_at: float
    decision: Literal["pending", "approved", "approved_session", "approved_always", "denied"] = "pending"
    comment: str = ""
    never_bypass: bool = False
    once_per_target: bool = False
    covers: str = ""
    remember: str = ""  # what a yes for good would cover, in words. Empty when it has to be asked every time
    preview_data_url: str | None = None


def _write(path: Path, data: bytes) -> None:
    """Write a file whole, or leave it as it was: a full disk must not leave half of it."""
    full = "Il disco è pieno: {}. Libera spazio e riprova."
    before = path.read_bytes() if path.is_file() else None
    if shutil.disk_usage(path.parent).free + len(before or b"") < len(data) + 1_000_000:
        raise ValueError(full.format("il file è rimasto com'era"))
    try:
        path.write_bytes(data)
    except OSError as exc:
        left = "il file è rimasto com'era"
        try:
            if before is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(before)
        except OSError:
            left = "il file è scritto a metà, restore_file ne riprende la versione di prima"
        if exc.errno == errno.ENOSPC:
            raise ValueError(full.format(left)) from None
        raise


def _truncate(text: str, limit: int = MAX_OUTPUT) -> str:
    clean = redact_text(text)
    if len(clean) <= limit:
        return clean
    return clean[:limit] + f"\n... [troncato: altri {len(clean) - limit} caratteri]"


def _shell(command: str) -> list[str]:
    # Without this Windows PowerShell prints accents in the encoding of the console.
    return ["powershell", "-NoProfile", "-NonInteractive", "-Command", f"[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); {command}"]


def _nearest(text: str, old: str) -> tuple[str, str]:
    """For a text to replace that is not in the file: the same text but for spaces at the end of lines, or a hint with what is nearest."""
    rows, wanted = text.split("\n"), old.strip("\n").split("\n")
    trailing = [n for n in range(len(rows) - len(wanted) + 1) if all(a.rstrip() == b.rstrip() for a, b in zip(rows[n:], wanted))]
    if len(trailing) == 1:
        return "\n".join(rows[trailing[0] : trailing[0] + len(wanted)]), ""
    size, at = len(wanted), None
    if not trailing:
        same = [n for n in range(len(rows) - size + 1) if all(a.strip() == b.strip() for a, b in zip(rows[n:], wanted))]
        if len(same) == 1:
            at = same[0]
        else:
            offset, key = max(enumerate(wanted), key=lambda item: len(item[1].strip()))
            close = difflib.get_close_matches(key.strip(), [row.strip() for row in rows], n=1, cutoff=0.6) if len(rows) <= 20_000 and key.strip() else []
            if close:
                at = max(0, next(n for n, row in enumerate(rows) if row.strip() == close[0]) - offset)
    if at is None:
        return "", ""
    shown = rows[at : at + min(size, 30)]
    return "", f" Il testo più vicino è alle righe {at + 1}-{at + len(shown)}, copialo esattamente così:\n" + "\n".join(shown)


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


# What programs print has to reach Prism with its accents.
_ENV = {**os.environ, "PYTHONIOENCODING": "utf-8"}


def run_to_end(command: list[str], cwd: Path, limit: float, cancelled: Callable[[], bool], env: dict[str, str] | None = None) -> tuple[int | None, str, str, str]:
    """Run a command until it ends, runs out of time or is stopped by the person; never leaves its children behind.

    The exit code (None when stopped), why it was stopped, and what it printed on the two streams.
    Output goes to temporary files: with pipes, a process started in the background would keep the command waiting.
    """
    started = time.perf_counter()
    stopped = ""
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(
            command,
            cwd=str(cwd.resolve()),
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            creationflags=NO_WINDOW,
            start_new_session=os.name != "nt",
            env={**_ENV, **(env or {})},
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
                    f"(massimo {MAX_COMMAND_TIMEOUT_S}); se e un server o un processo che non finisce, rilancialo con powershell e background=true."
                )
            elif os.fstat(out.fileno()).st_size + os.fstat(err.fileno()).st_size > MAX_COMMAND_BYTES:
                stopped = "comando interrotto: sta stampando troppo. Salva i dati in un file o riduci l'output."
        if stopped:
            computer_use._kill_process_tree(proc)
        texts = []
        for stream in (out, err):
            stream.seek(0)
            texts.append(decoded(stream.read(MAX_COMMAND_BYTES))[0].replace("\r\n", "\n"))
    return None if stopped else proc.returncode, stopped, texts[0], texts[1]


def _run_command(
    tool: str, risk: RiskLevel, command: list[str], workspace: Path, args: dict[str, Any], cancelled: Callable[[], bool], session_id: str,
) -> ToolExecutionResult:
    started = time.perf_counter()
    code, stopped, *texts = run_to_end(command, workspace, _command_timeout(args), cancelled)
    label = "\n[stderr]\n" if tool == "run_python" else "\n"
    combined = (texts[0] + (label + texts[1] if texts[1] else "")).strip()
    heading = f"ERROR: {stopped}\nOutput fino a quel momento:" if stopped else f"exit code {code}"
    ok = not stopped and code == 0
    return ToolExecutionResult(
        ok=ok,
        tool=tool,
        risk=risk,
        output=long_output.shorten(session_id, f"{heading}\n{combined}", MAX_OUTPUT),
        exit_code=code,
        test_passed=ok if tool == "run_tests" else None,
        duration_ms=round((time.perf_counter() - started) * 1000, 1),
    )


def resolve_confined(workspace: Path, raw_path: str) -> Path:
    root = workspace.resolve()
    if not (raw_path or "").strip():
        return root
    cand = outside.target(root, raw_path)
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


_TALKING_MODULES = frozenset({
    "socket", "ssl", "urllib", "urllib3", "requests", "httpx", "aiohttp", "http", "ftplib", "smtplib", "poplib", "imaplib", "xmlrpc", "asyncio", "webbrowser", "websocket",
    "websockets", "subprocess", "multiprocessing", "ctypes", "importlib", "runpy", "pty", "winreg", "win32com", "pip",
})
_TALKING_NAMES = frozenset({"system", "popen", "startfile", "eval", "exec", "compile", "__import__", "__builtins__", "read_csv", "read_html", "read_json"})


def python_talks(code: str) -> bool:
    """True when a script could reach the network or start another program."""
    try:
        nodes = list(ast.walk(ast.parse(code)))
    except (SyntaxError, ValueError, RecursionError):
        return True
    for node in nodes:
        if isinstance(node, ast.Import) and any(alias.name.split(".")[0] in _TALKING_MODULES for alias in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and ((node.module or "").split(".")[0] in _TALKING_MODULES or any(alias.name in _TALKING_NAMES for alias in node.names)):
            return True
        name = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""
        if name in _TALKING_NAMES or name.startswith(("spawn", "exec")):
            return True
    return False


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

    if t in outside.TOOLS and workspace is not None:
        try:
            found = outside.locate(workspace, str(args.get("path") or ""))
        except (OSError, ValueError) as exc:
            return ToolClassification(tool=t, risk="high", reason=str(exc), requires_approval=True, hard_blocked=True)
        if found is not None:
            return _classify_outside(t, found, trust_session)

    if t in ("list_dir", "read_file", "grep", "background_task", "find_code", "blender_scene_info", "memory_recall", "sculta_spec", "bob_spec"):
        return ToolClassification(tool=t, risk="low", reason="Lettura in sola consultazione.", requires_approval=False)

    if t == "sculta_eval":
        return ToolClassification(tool=t, risk="low", reason="Modellazione 3D sandboxed Sculta (--no-fs) + preview PNG e export GLB.", requires_approval=False)

    if t == "bob_eval":
        return ToolClassification(tool=t, risk="medium", reason="Esegue lo script di modellazione nel runtime Bob e salva un GLB nel progetto.", requires_approval=False)

    if t == "photoreal_3d_build":
        return ToolClassification(tool=t, risk="low", reason="Generazione B-Rep con l'interfaccia geometrica di Prism Studio.", requires_approval=False)

    if t == "ask_user":  # not a permission: nothing the person allowed before can answer in their place
        return ToolClassification(tool=t, risk="low", reason=str(args.get("question") or ""), requires_approval=True, never_bypass=True)

    if t == "use_skill":
        return ToolClassification(tool=t, risk="low", reason="Lettura di una guida del progetto.", requires_approval=False)

    if t == "todo":
        return ToolClassification(tool=t, risk="low", reason="Elenco delle parti del lavoro.", requires_approval=False)

    if t == "open_on_pc":
        try:
            kind, value = open_on_pc.what_is(str(args.get("target") or ""), workspace or Path())
        except ValueError:
            kind, value = "app", ""  # refused when it runs
        return ToolClassification(
            tool=t, risk="high" if kind == "program" else "low", requires_approval=kind == "program" and not trust_session,
            reason=f"Avvio di un programma: {value}." if kind == "program" else "Apre un'app, un sito, una cartella o un documento.",
        )

    if t in web.TOOLS:
        what = f"cercare sul web «{args.get('query', '')}»" if t == "web_search" else f"leggere la pagina {args.get('url', '')}"
        return ToolClassification(
            tool=t, risk="low", requires_approval=not web.allowed(), once_per_target=True, covers=(web.CONSENT, "il web"),
            reason=f"Prism vuole {what[:300]}. Le parole cercate vanno a DuckDuckGo e gli indirizzi ai siti aperti: è l'unica cosa che esce da questo PC.",
        )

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
            p = resolve_confined(workspace, raw)
            if p.is_file() and str(p).lower() not in created:
                # Any other project file is copied first (file_copies), so the change can be undone.
                if _SENSITIVE_FILE_RE.search(p.relative_to(workspace.resolve()).as_posix()):
                    needs_ok = "di un file con credenziali o interno a git"
                elif p.stat().st_size > file_copies.MAX_COPY_BYTES:
                    needs_ok = "di un file troppo grande per salvarne una copia"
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
            reason=f"Creazione/aggiornamento {documents.KINDS.get(suffix, 'file')} '{raw}'.",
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
        kind, folders = outside.in_python(str(args.get("code") or ""), workspace) if workspace else ("read", [])
        if folders:
            return _outside_consent(t, kind, folders, trust_session, "Uno script Python vuole")
        return ToolClassification(tool=t, risk="medium", reason="Esecuzione script Python nel workspace.", requires_approval=False)

    if t == "run_tests":
        cmd = str(args.get("command") or "")
        if cmd and not permissions.is_test(cmd):
            return ToolClassification(
                tool=t,
                risk="high",
                reason=f"Comando che non sembra una suite di test: `{cmd[:90]}`.",
                requires_approval=not trust_session,
            )
        if folders := outside.in_command(cmd, workspace) if workspace else []:
            return _outside_consent(t, "write", folders, trust_session, f"Il comando `{cmd[:120]}` vuole")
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
        if permissions.only_looks(cmd):
            if folders := outside.in_command(cmd, workspace) if workspace else []:
                return _outside_consent(t, "read", folders, trust_session, f"Il comando `{cmd[:120]}` vuole")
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


def _outside_consent(tool: str, kind: str, folders: list[Path], trusted: bool, who: str) -> ToolClassification:
    """One question for all the folders that an action needs. Its answer is good for them and for what they contain."""
    where = ", ".join(str(folder) for folder in folders)
    return ToolClassification(
        tool=tool, risk="medium", requires_approval=not trusted, once_per_target=True,
        covers=("\n".join(f"{kind}:{folder}" for folder in folders), "questa cartella" if len(folders) == 1 else "queste cartelle"),
        reason=f"{who} {'leggere' if kind == 'read' else 'leggere e scrivere'} fuori dal progetto: {where}.",
    )


def _classify_outside(tool: str, path: Path, trusted: bool) -> ToolClassification:
    kind = outside.TOOLS[tool]
    if why := outside.forbidden(path, kind):
        return ToolClassification(tool=tool, risk="high", reason=f"{why} ({path})", requires_approval=True, hard_blocked=True)
    if kind == "delete" or outside.delicate(path):
        what = {"read": "Lettura", "write": "Modifica", "delete": "Eliminazione"}[kind]
        reason = f"{what} fuori dal progetto: {path}." + (" Può contenere chiavi o impostazioni di altri programmi." if outside.delicate(path) else "")
        return ToolClassification(tool=tool, risk="high", reason=reason, requires_approval=True, never_bypass=True)
    return _outside_consent(tool, kind, [outside.folder_of(tool, path)], trusted, "Prism vuole")


def get_openai_tool_schemas(
    *,
    include_blender: bool = False,
    include_memory: bool = True,
    include_computer_use: bool = False,
    include_guides: bool = False,
) -> list[dict[str, Any]]:
    """Compact OpenAI-format tool definitions tailored for local 7B-35B models."""
    schemas: list[dict[str, Any]] = [
        {
            "type": "function",
            "function": {
                "name": "list_dir",
                "description": "List files and folders inside a workspace directory, or find files by name anywhere below it with glob.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Relative directory path (empty for workspace root). For a folder outside the workspace its full path, or ~/Downloads, ~/Desktop, ~/Documents."},
                        "glob": {"type": "string", "description": "File name to look for in all subfolders, e.g. '*.xlsx'."},
                    },
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "Read a file: text, PDF, Word, Excel (cells and formulas), PowerPoint, OpenDocument, EPUB, RTF, or look at an image if you can see images. For a long file give the line to start from.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Relative path to the file, or full path if it is outside the workspace (~/Downloads/x works)."},
                        "line": {"type": "integer", "description": "Line to start from, e.g. one given by find_code or grep."},
                        "offset": {"type": "integer", "description": "Character offset to continue reading."},
                        "page": {"type": "integer", "description": "Only for a scanned PDF: first page to look at."},
                    },
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "write_file",
                "description": "Create or overwrite a text file. Parent folders are created automatically. To change part of an existing file use edit_file. Write files longer than about 300 lines in several calls: the first part, then the rest with append=true.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Relative file path (must include filename, not a directory), or full path if the user wants it outside the workspace (~/Desktop/x works)."},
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
                "name": "export_xlsx",
                "description": "Create a NEW Excel file (.xlsx) from Markdown tables. Each table is one sheet, named by the '## Name' heading before it. The header is row 1, data starts at row 2. Cells may hold formulas: {r} is the row's own number, e.g. =B{r}*C{r}, and =SUM(B2:B{r-1}) in the last row. Other sheets: ='Sheet name'!B2. Write plain numbers (1200.50), '1200.50 €', '22%' and dates as 2027-01-31. For a chart add a line after the table: 'Grafico a colonne: LabelColumn, ValueColumn' (also: a linee, a barre, a torta). To change an existing Excel file use run_python with openpyxl instead.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Relative .xlsx filename inside the workspace."},
                        "content": {"type": "string", "description": "Markdown with headings and tables, or its next rows."},
                        "append": {"type": "boolean", "description": "true to add rows or sheets to the end of the file you already exported to this path."},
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
                        "background": {"type": "boolean", "description": "true for servers and other commands that do not end: it returns at once and the command keeps running."},
                    },
                    "required": ["command"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "web_search",
                "description": "Search the web. Use it for news, prices, versions, documentation, and anything you do not know for certain or that may have changed.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "A few words, as in a search engine. Never include private data."},
                        "recent": {"type": "string", "enum": ["day", "week", "month", "year"], "description": "Only recent results."},
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "web_fetch",
                "description": "Read a web page, an online PDF or a raw text file as text. Quicker than the browser. Cite the address of what you use.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string"},
                        "offset": {"type": "integer", "description": "Character to go on from, for a long page."},
                    },
                    "required": ["url"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "open_on_pc",
                "description": "Open an app, a website, a folder or a document on the user's screen, when the user asks to open it. You do not see the window: to read a page use web_fetch.",
                "parameters": {
                    "type": "object",
                    "properties": {"target": {"type": "string", "description": "App name (e.g. 'Spotify'), web address, folder (e.g. 'Downloads') or file path."}},
                    "required": ["target"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "todo",
                "description": "Your list of the parts of a request, shown to the user. Use it when the request has 3 or more parts: write it before starting, and send it again, whole, each time a part is done. Not for simple requests.",
                "parameters": {
                    "type": "object",
                    "properties": {"items": {"type": "array", "items": {
                        "type": "object",
                        "properties": {"text": {"type": "string"}, "done": {"type": "boolean"}},
                        "required": ["text", "done"],
                    }}},
                    "required": ["items"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "ask_user",
                "description": "Ask the user one question with 2 to 5 ready answers, and wait. Only when the result depends on a preference or a fact that only the user knows and a wrong guess would waste the work. "
                               "Not for permission or confirmation (Prism asks by itself), not for what you can find out with the tools, not for small choices: make those yourself.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "question": {"type": "string", "description": "One short question, in the language of the user."},
                        "options": {"type": "array", "items": {"type": "string"}, "description": "2 to 5 short answers, the one you recommend first. The user can also write another one."},
                        "multiple": {"type": "boolean", "description": "True when more than one answer can be chosen."},
                    },
                    "required": ["question", "options"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "background_task",
                "description": "Read the new output of a command started with background=true, or stop it.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string", "description": "Its id, e.g. bg1."},
                        "action": {"type": "string", "enum": ["read", "stop"]},
                        "wait": {"type": "integer", "description": "Seconds to wait for it to end before reading (max 300)."},
                    },
                    "required": ["id", "action"],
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
    if include_guides:
        schemas.append({
            "type": "function",
            "function": {
                "name": "use_skill",
                "description": "Open one of the guides listed in [WORKSPACE_SKILLS]. Before you start, open the one whose description fits the request, and follow it.",
                "parameters": {"type": "object", "properties": {"name": {"type": "string", "description": "Exact name in the list."}}, "required": ["name"]},
            },
        })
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
        remember: str = "",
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
            covers=classification.covers[0] if classification.covers else "",
            remember=remember,
            preview_data_url=preview_data_url,
        )
        with self._lock:
            self._pending[aid] = req
            self._events[aid] = threading.Event()
        return req

    def restore(self, request: PendingApproval) -> None:
        """Ask again a question that was open when Prism was closed."""
        with self._lock:
            self._pending[request.id] = request
            self._events[request.id] = threading.Event()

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
        decision: Decision,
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


def _for_a_while(files: Iterator[Path]) -> Iterator[Path]:
    """The files found in a short time: outside a project a folder may hold a whole disk."""
    deadline = time.monotonic() + DOCUMENT_SEARCH_S
    for path in files:
        if time.monotonic() > deadline:
            return
        yield path


def _outside_project(path: Path, tool: str, args: dict[str, Any], **context: Any) -> ToolExecutionResult:
    """The same tool in a folder outside the project: files are then named in full."""
    base = path
    while not base.is_dir():
        if base == base.parent:
            raise ValueError(f"Percorso non trovato: {path}")
        base = base.parent
    rel = "" if base == path else path.relative_to(base).as_posix()
    done = execute_workspace_tool(tool, {**args, "path": rel}, workspace=base, **context)
    output = done.output
    if tool in ("list_dir", "grep"):
        output = f"[Cartella {base.as_posix()}]\n{output}" if done.ok else output
    elif not (tool == "read_file" and done.ok and not done.images):
        output = output.replace(done.saved_file or rel, (base / (done.saved_file or rel)).as_posix(), 1)
    return done.model_copy(update={"output": output, "saved_file": (base / done.saved_file).as_posix() if done.saved_file else None})


def _document_texts(workspace: Path, start: Path) -> dict[str, str]:
    """The text of the PDF, Word, Excel... files to search in, as far as a short wait allows."""
    texts: dict[str, str] = {}
    deadline = time.monotonic() + DOCUMENT_SEARCH_S
    for path in [start] if start.is_file() else _for_a_while(project_files(workspace.resolve())):
        if not document_reader.is_document(path) or (start != path and start not in path.parents):
            continue
        rel = path.relative_to(workspace.resolve()).as_posix()
        if time.monotonic() > deadline:
            texts[rel] = ""
            continue
        try:
            texts[rel] = document_reader.text_of(path)
        except (OSError, document_reader.UnreadableDocument):
            continue
    return texts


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
    before_change: Callable[[Path], None] = lambda _path: None,
    outside_ok: bool = False,
) -> ToolExecutionResult:
    """Execute one workspace tool safely after risk checks/approval. `outside_ok`: the caller asked the person about files outside the project."""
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
        before_change(target)
        copied = target.is_file() and file_copies.save(session_id, target)
        return " Copia dell'originale salvata: restore_file la ripristina." if copied else ""

    def background_state(task: Any, printed: bytes, before: str = "") -> ToolExecutionResult:
        text = decoded(printed)[0].replace("\r\n", "\n").strip()
        advice = f" Continua a lavorare; leggi o ferma con background_task id={task.id}." if task.proc.poll() is None else ""
        return ToolExecutionResult(
            ok=task.stopped or task.proc.poll() in (None, 0), tool=t, risk=cls.risk,
            output=long_output.shorten(session_id, f"{before}{task.id}: {task.state()}.{advice}\n{text or '(nessun nuovo output)'}", MAX_OUTPUT),
            duration_ms=round((time.perf_counter() - t0) * 1000, 1),
        )

    def run_command(argv: list[str], cwd: Path) -> ToolExecutionResult:
        started = time.time()
        try:
            return _run_command(t, cls.risk, argv, cwd, args, cancelled, session_id)
        finally:
            if approvals is not None:
                approvals.mark_command(session_id, started, time.time())

    try:
        stored = long_output.find(session_id, str(args.get("path") or "")) if t in ("read_file", "grep") else None
        if stored:  # the whole of an output that was too long
            found = execute_workspace_tool(t, {**args, "path": stored.name}, workspace=stored.parent, session_id=session_id, timeout_s=timeout_s, cancelled=cancelled)
            return found.model_copy(update={"output": found.output.replace(stored.name, f"{long_output.PREFIX}{stored.name}")})

        away = outside.locate(workspace, str(args.get("path") or "")) if outside_ok and t in outside.TOOLS else None
        if away is not None:
            if cls.hard_blocked:
                raise ValueError(cls.reason)
            return _outside_project(away, t, args, approvals=approvals, session_id=session_id, timeout_s=timeout_s, sees_images=sees_images,
                                    cancelled=cancelled, before_change=before_change)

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
                images=[(str(args.get("path") or t), preview)] if preview and sees_images else [],
            )

        if t == "list_dir":
            target = resolve_confined(workspace, str(args.get("path") or ""))
            if not target.is_dir():
                raise ValueError(f"Cartella non trovata: {args.get('path') or '.'}")
            rows: list[str] = []
            wanted = str(args.get("glob") or "").strip()
            if wanted:
                found = [rel for path in _for_a_while(files_below(workspace.resolve(), target))
                         if matches(path.relative_to(target).as_posix(), wanted) and (rel := path.relative_to(workspace.resolve()).as_posix())]
                more = f"\n... [altri {len(found) - 300} file: restringi glob o path]" if len(found) > 300 else ""
                return ToolExecutionResult(ok=True, tool=t, risk=cls.risk, output=_truncate("\n".join(found[:300]) + more if found else "Nessun file trovato."),
                                           duration_ms=round((time.perf_counter() - t0) * 1000, 1))
            entries = [entry for entry in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())) if entry.name not in SKIPPED_DIRS]
            for entry in entries[:200]:
                tag = "[DIR]" if entry.is_dir() else f"[{entry.stat().st_size} B]"
                rows.append(f"{tag:12s} {entry.name}")
            if len(entries) > 200:
                rows.append(f"... [altri {len(entries) - 200}: usa glob per cercare un nome]")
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
                    images=[(str(args.get("path")), f"data:{mime};base64,{base64.b64encode(target.read_bytes()).decode('ascii')}")],
                    duration_ms=round((time.perf_counter() - t0) * 1000, 1),
                )
            if document_reader.is_document(target):
                try:
                    text = document_reader.text_of(target)
                except document_reader.ScannedDocument as exc:
                    if not sees_images:
                        raise ValueError(f"{exc} Per leggerla serve un modello che vede le immagini.") from None
                    pages, total = document_reader.page_images(target, int(args.get("page") or 1))
                    if not pages:
                        raise ValueError(f"'{args.get('path')}' non ha altre pagine da mostrare: sono {total}.") from None
                    last = pages[-1][0]
                    return ToolExecutionResult(
                        ok=True, tool=t, risk=cls.risk,
                        output=f"'{args.get('path')}' è una scansione di {total} pagine: trovi le pagine {pages[0][0]}-{last} come immagini nel prossimo messaggio."
                               + (f" Per le altre richiama read_file con page={last + 1}." if last < total else ""),
                        images=[(f"{args.get('path')}, pagina {number}", url) for number, url in pages],
                        duration_ms=round((time.perf_counter() - t0) * 1000, 1),
                    )
            elif not is_text(head) or head.startswith((b"%PDF", b"PK\x03\x04", b"GGUF")):
                raise ValueError(
                    f"'{args.get('path')}' e un file binario ({target.suffix or 'bin'}, {target.stat().st_size} B): "
                    "read_file legge solo file di testo."
                )
            else:
                text = decoded(target.read_bytes())[0].replace("\r\n", "\n").replace("\r", "\n")
            offset = max(0, int(args.get("offset") or 0))
            line = int(args.get("line") or 0)
            if line > 0:
                before = text.removesuffix("\n").split("\n")
                if line > len(before):
                    raise ValueError(f"'{args.get('path')}' ha {len(before)} righe.")
                there = sum(len(row) + 1 for row in before[: line - 1])
                # Models often give both: the offset repeats the line, is left from an earlier part, or goes on from this one.
                offset = there if offset == line else max(offset, there)
            if offset and offset >= len(text):
                raise ValueError(f"'{args.get('path')}' finisce a {len(text)} caratteri: dopo non c'è altro da leggere.")
            chunk = text[offset : offset + MAX_OUTPUT]
            rest = len(text) - offset - len(chunk)
            if rest > 0:
                chunk += f"\n... [altri {rest} caratteri: richiama read_file con offset={offset + len(chunk)}]"
            elif offset:
                chunk += f"\n... [fine del file: {len(text)} caratteri, non c'è altro da leggere]"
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
            request = {"root": str(workspace.resolve()), "start": str(start), "pattern": pattern, "glob": str(args.get("glob") or ""),
                       "documents": _document_texts(workspace, start)}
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
            data = target.read_bytes()
            text, encoding = decoded(data)
            if encoding is None or not is_text(data[:4096]):
                raise ValueError(f"'{args.get('path')}' è binario o danneggiato: non modificato.")
            if "\r\n" in text:
                # read_file shows \n: match the file's own newlines so an edit never mixes them.
                old, new = (part.replace("\r\n", "\n").replace("\n", "\r\n") for part in (old, new))
            count = text.count(old)
            if count == 0:
                exact, hint = _nearest(text.replace("\r\n", "\n"), old.replace("\r\n", "\n"))
                if not exact:
                    raise ValueError("old_string non trovato nel file." + (hint or " Rileggilo con read_file e copia il testo esatto, spazi compresi."))
                newline = "\r\n" if "\r\n" in text else "\n"
                old, new, count = exact.replace("\n", newline), new.strip("\r\n"), 1
            if count > 1 and args.get("replace_all") is not True:
                raise ValueError(f"old_string compare {count} volte: aggiungi righe di contesto o usa replace_all=true.")
            undo = copy_first(target)
            _write(target, encoded(text.replace(old, new), encoding))
            file_copies.wrote(session_id, target)
            rel = target.relative_to(workspace.resolve()).as_posix()
            return ToolExecutionResult(
                ok=True,
                tool=t,
                risk=cls.risk,
                output=f"Modificato {rel} ({count} sostituzion{'e' if count == 1 else 'i'}).{undo}{code_check.note(target, text.replace(old, new))}",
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
                output=f"{documents.KINDS[suffix]} salvato: {res['path']} ({res['summary']}).{undo}",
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
            before, encoding = decoded(target.read_bytes()) if target.is_file() else ("", "utf-8")
            if os.linesep != "\n" and ("\r\n" in before or not before):
                content = content.replace("\r\n", "\n").replace("\n", os.linesep)
            _write(target, encoded(before + content, encoding) if append and encoding else (
                target.read_bytes() + content.encode("utf-8") if append else encoded(content, encoding)))
            file_copies.wrote(session_id, target)
            if not existed and approvals is not None:
                approvals.mark_created(session_id, target)
            rel = target.relative_to(workspace.resolve()).as_posix()
            return ToolExecutionResult(
                ok=True,
                tool=t,
                risk=cls.risk,
                output=f"{'Aggiunto a' if append else 'Scritto'} {rel} ({len(content)} caratteri).{undo}{code_check.note(target, before + content if append else content)}",
                saved_file=rel,
                duration_ms=round((time.perf_counter() - t0) * 1000, 1),
            )

        if t == "delete_file":
            target = resolve_confined(workspace, str(args.get("path") or ""))
            if not target.is_file():
                raise ValueError(f"File non trovato: {args.get('path')}")
            rel = target.relative_to(workspace.resolve()).as_posix()
            before_change(target)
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
            before_change(target)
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
                cmd = _shell(cmd_raw)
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
            return _run_command(t, cls.risk, ["git", *_split_git_args(git_args)], workspace, args, cancelled, session_id)

        if t == "powershell":
            ps_cmd = str(args.get("command") or "").strip()
            if not ps_cmd:
                raise ValueError("Comando PowerShell mancante.")
            if args.get("background") is True:
                task, printed = background.start(session_id, ps_cmd, _shell(ps_cmd), workspace.resolve(), _ENV, cancelled)
                return background_state(task, printed)
            return run_command(_shell(ps_cmd), workspace)

        if t in web.TOOLS:
            found = (web.search(str(args.get("query") or ""), str(args.get("recent") or ""), cancelled) if t == "web_search"
                     else web.fetch(str(args.get("url") or ""), int(args.get("offset") or 0), cancelled))
            return ToolExecutionResult(ok=True, tool=t, risk=cls.risk, output=found, duration_ms=round((time.perf_counter() - t0) * 1000, 1))

        if t == "open_on_pc":
            return ToolExecutionResult(ok=True, tool=t, risk=cls.risk, output=open_on_pc.open_it(str(args.get("target") or ""), workspace),
                                       duration_ms=round((time.perf_counter() - t0) * 1000, 1))

        if t == "background_task":
            task = background._find(session_id, str(args.get("id") or "").strip())
            if task is None:
                raise ValueError(f"Nessun comando in background con questo id. Ci sono: {background.names(session_id) or 'nessuno'}.")
            if str(args.get("action") or "read") == "stop":
                stopped = background.stop(session_id, task.id)
                return background_state(task, task.news(), "" if stopped else "Era già finito. ")
            if (seconds := max(0, min(300, int(args.get("wait") or 0)))):
                background.wait(task, seconds, cancelled)
            return background_state(task, task.news())

        raise ValueError(f"Tool non supportato: {tool}")
    except Exception as exc:
        return ToolExecutionResult(
            ok=False,
            tool=t,
            risk=cls.risk,
            output=f"ERROR: {redact_text(str(exc))}",
            duration_ms=round((time.perf_counter() - t0) * 1000, 1),
        )
