"""Safe Agentic Tool Executor with Risk Classification (LOW / MEDIUM / HIGH) & Approval Gates.

Every file tool is strictly confined to the active project workspace; every tool call is
classified before execution so HIGH-risk actions (deleting files, overwriting pre-existing
user files, destructive PowerShell/git) pause for explicit human approval in Prism's UI.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from . import cad3d, computer_use, freecad_engine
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


class ToolExecutionResult(BaseModel):
    ok: bool
    tool: str
    risk: RiskLevel
    output: str
    duration_ms: float
    saved_file: str | None = None
    exit_code: int | None = None
    test_passed: bool | None = None
    preview_data_url: str | None = None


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
    preview_data_url: str | None = None


def _truncate(text: str, limit: int = MAX_OUTPUT) -> str:
    clean = redact_text(text)
    if len(clean) <= limit:
        return clean
    return clean[:limit] + f"\n... [troncato: altri {len(clean) - limit} caratteri]"


def resolve_confined(workspace: Path, raw_path: str) -> Path:
    root = workspace.resolve()
    rel = (raw_path or "").strip()
    if not rel:
        return root
    cand = (root / rel).resolve() if not Path(rel).is_absolute() else Path(rel).resolve()
    if cand == root or root in cand.parents:
        return cand
    raise ValueError(f"Percorso '{raw_path}' fuori dal workspace autorizzato ({root}).")


def classify_tool(
    tool: str,
    arguments: dict[str, Any],
    *,
    workspace: Path | None = None,
    created_in_session: set[str] | None = None,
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
        )

    if t in ("list_dir", "read_file", "blender_scene_info", "memory_recall", "sculta_spec", "bob_spec"):
        return ToolClassification(tool=t, risk="low", reason="Lettura in sola consultazione.", requires_approval=False)

    if t == "sculta_eval":
        return ToolClassification(tool=t, risk="low", reason="Modellazione 3D sandboxed Sculta (--no-fs) + preview PNG e export GLB.", requires_approval=False)

    if t == "bob_eval":
        return ToolClassification(tool=t, risk="medium", reason="Esegue lo script di modellazione nel runtime Bob e salva un GLB nel progetto.", requires_approval=False)

    if t == "photoreal_3d_build":
        return ToolClassification(tool=t, risk="low", reason="Generazione B-Rep con l'interfaccia geometrica di Prism Studio.", requires_approval=False)

    if t == "memory_remember":
        return ToolClassification(tool=t, risk="low", reason="Salvataggio nota in Sistema D+.", requires_approval=False)

    if t == "blender_execute":
        return ToolClassification(tool=t, risk="medium", reason="Esecuzione script Python su Scene.blend isolata.", requires_approval=False)

    if t == "delete_file":
        return ToolClassification(
            tool=t,
            risk="high",
            reason=f"Eliminazione permanente del file '{args.get('path', '')}'.",
            requires_approval=not trust_session,
        )

    if t == "write_file":
        raw = str(args.get("path") or "").strip()
        created = created_in_session or set()
        overwrites_existing = False
        if workspace and raw:
            try:
                p = resolve_confined(workspace, raw)
                if p.is_file() and str(p).lower() not in created:
                    overwrites_existing = True
            except ValueError:
                return ToolClassification(
                    tool=t,
                    risk="high",
                    reason=f"Tentativo di scrittura fuori dal workspace: {raw}",
                    requires_approval=True,
                )
        if overwrites_existing:
            return ToolClassification(
                tool=t,
                risk="high",
                reason=f"Sovrascrittura di un file preesistente: '{raw}'.",
                requires_approval=not trust_session,
            )
        return ToolClassification(
            tool=t,
            risk="medium",
            reason=f"Creazione/aggiornamento file '{raw}'.",
            requires_approval=False,
        )

    if t == "run_python":
        code = str(args.get("code") or "")
        risky_py = bool(re.search(r"\b(?:rmtree|unlink|remove|os\.system|subprocess\.Popen|shutil\.move)\b", code))
        if risky_py:
            return ToolClassification(
                tool=t,
                risk="high",
                reason="Script Python contiene chiamate di sistema o rimozione file.",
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
                "description": "Read a UTF-8 text file inside the workspace (supports offset for long files).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Relative path to the file."},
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
                "description": "Create or overwrite a text file inside the workspace. Parent folders are created automatically.",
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
                "name": "delete_file",
                "description": "Delete a file inside the workspace (HIGH risk — requires user approval).",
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
                "name": "run_python",
                "description": "Run a Python snippet inside the workspace and return stdout/stderr.",
                "parameters": {
                    "type": "object",
                    "properties": {"code": {"type": "string", "description": "Python code to execute."}},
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
                    "properties": {"command": {"type": "string", "description": "Optional explicit test command, e.g. 'pytest tests/test_x.py'."}},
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
                    "properties": {"command": {"type": "string", "description": "PowerShell command line."}},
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
                        "description": "Search Sistema D+ permanent project memory for earlier decisions, constraints, code chunks, or graph relations.",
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
                        "description": "Save a durable decision, constraint, or architectural note into Sistema D+ project memory.",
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
                        "description": "Click a browser element by ref (e.g. 'e3') from the latest browser_snapshot.",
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
                        "description": "Type text into a browser input by ref (e.g. 'e1'). Password/critical fields require single-shot user approval.",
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
                        "description": "Extract clean visible text from the active browser page or an optional CSS selector.",
                        "parameters": {
                            "type": "object",
                            "properties": {"selector": {"type": "string", "description": "Optional CSS selector."}},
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
                                "with_som": {"type": "boolean", "description": "Overlay numbered Set-of-Mark boxes (default true)."},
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
        trust_session=True,
    )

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
            else:
                compact = {k: v for k, v in res.items() if k not in ("data_url", "elements")}
                out_text = json.dumps(compact, ensure_ascii=False)
            return ToolExecutionResult(
                ok=bool(res.get("ok", True)),
                tool=t,
                risk=cls.risk,
                output=_truncate(out_text),
                duration_ms=round((time.perf_counter() - t0) * 1000, 1),
                preview_data_url=preview,
            )

        if t == "list_dir":
            target = resolve_confined(workspace, str(args.get("path") or ""))
            if not target.is_dir():
                raise ValueError(f"Cartella non trovata: {args.get('path') or '.'}")
            rows: list[str] = []
            for entry in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[:150]:
                if entry.name in (".git", "node_modules", "__pycache__", "target", ".venv"):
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
            if b"\x00" in head or head.startswith((b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"%PDF", b"PK\x03\x04", b"GGUF")):
                raise ValueError(
                    f"'{args.get('path')}' e un file binario ({target.suffix or 'bin'}, {target.stat().st_size} B): "
                    "read_file legge solo file di testo."
                )
            text = target.read_text(encoding="utf-8", errors="replace")
            offset = max(0, int(args.get("offset") or 0))
            chunk = text[offset : offset + MAX_OUTPUT]
            rest = len(text) - offset - len(chunk)
            if rest > 0:
                chunk += f"\n... [altri {rest} caratteri: richiama read_file con offset={offset + len(chunk)}]"
            return ToolExecutionResult(ok=True, tool=t, risk=cls.risk, output=redact_text(chunk), duration_ms=round((time.perf_counter() - t0) * 1000, 1))

        if t == "write_file":
            raw = str(args.get("path") or "").strip()
            content = str(args.get("content") or "")
            target = resolve_confined(workspace, raw)
            if raw.endswith(("/", "\\")) or (not content and not target.suffix and not target.exists()):
                raise ValueError("write_file scrive un file reale con contenuto, non una cartella vuota. Le cartelle padre vengono create automaticamente.")
            existed = target.exists()
            target.parent.mkdir(parents=True, exist_ok=True)
            append = bool(args.get("append", False)) and target.is_file()
            if append:
                with target.open("a", encoding="utf-8") as fh:
                    fh.write(content)
            else:
                target.write_text(content, encoding="utf-8")
            if not existed and approvals is not None:
                approvals.mark_created(session_id, target)
            rel = target.relative_to(workspace.resolve()).as_posix()
            return ToolExecutionResult(
                ok=True,
                tool=t,
                risk=cls.risk,
                output=f"{'Aggiunto a' if append else 'Scritto'} {rel} ({len(content)} caratteri).",
                saved_file=rel,
                duration_ms=round((time.perf_counter() - t0) * 1000, 1),
            )

        if t == "delete_file":
            target = resolve_confined(workspace, str(args.get("path") or ""))
            if not target.is_file():
                raise ValueError(f"File non trovato: {args.get('path')}")
            rel = target.relative_to(workspace.resolve()).as_posix()
            target.unlink()
            return ToolExecutionResult(
                ok=True,
                tool=t,
                risk="high",
                output=f"Eliminato {rel}.",
                saved_file=rel,
                duration_ms=round((time.perf_counter() - t0) * 1000, 1),
            )

        if t == "run_python":
            code = str(args.get("code") or "")
            if not code.strip():
                raise ValueError("Codice Python vuoto.")
            proc = subprocess.run(
                [sys.executable, "-X", "utf8", "-c", code],
                cwd=str(workspace.resolve()),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
                creationflags=NO_WINDOW,
                stdin=subprocess.DEVNULL,
                check=False,
            )
            combined = (proc.stdout or "") + ("\n[stderr]\n" + proc.stderr if proc.stderr else "")
            return ToolExecutionResult(
                ok=proc.returncode == 0,
                tool=t,
                risk=cls.risk,
                output=_truncate(f"exit code {proc.returncode}\n{combined.strip()}"),
                exit_code=proc.returncode,
                duration_ms=round((time.perf_counter() - t0) * 1000, 1),
            )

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
            proc = subprocess.run(
                cmd,
                cwd=str(root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max(timeout_s, 120.0),
                creationflags=NO_WINDOW,
                stdin=subprocess.DEVNULL,
                check=False,
            )
            combined = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
            return ToolExecutionResult(
                ok=proc.returncode == 0,
                tool=t,
                risk=cls.risk,
                output=_truncate(f"exit code {proc.returncode}\n{combined.strip()}"),
                exit_code=proc.returncode,
                test_passed=(proc.returncode == 0),
                duration_ms=round((time.perf_counter() - t0) * 1000, 1),
            )

        if t == "git":
            git_args = str(args.get("args") or "").strip()
            if not git_args:
                raise ValueError("Argomenti git mancanti.")
            import shlex
            parts = shlex.split(git_args, posix=os.name != "nt")
            proc = subprocess.run(
                ["git", *parts],
                cwd=str(workspace.resolve()),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
                creationflags=NO_WINDOW,
                stdin=subprocess.DEVNULL,
                check=False,
            )
            combined = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
            return ToolExecutionResult(
                ok=proc.returncode == 0,
                tool=t,
                risk=cls.risk,
                output=_truncate(f"exit code {proc.returncode}\n{combined.strip()}"),
                exit_code=proc.returncode,
                duration_ms=round((time.perf_counter() - t0) * 1000, 1),
            )

        if t == "powershell":
            ps_cmd = str(args.get("command") or "").strip()
            if not ps_cmd:
                raise ValueError("Comando PowerShell mancante.")
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
                cwd=str(workspace.resolve()),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
                creationflags=NO_WINDOW,
                stdin=subprocess.DEVNULL,
                check=False,
            )
            combined = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
            return ToolExecutionResult(
                ok=proc.returncode == 0,
                tool=t,
                risk=cls.risk,
                output=_truncate(f"exit code {proc.returncode}\n{combined.strip()}"),
                exit_code=proc.returncode,
                duration_ms=round((time.perf_counter() - t0) * 1000, 1),
            )

        raise ValueError(f"Tool non supportato: {tool}")
    except Exception as exc:
        return ToolExecutionResult(
            ok=False,
            tool=t,
            risk=cls.risk,
            output=f"ERROR: {redact_text(str(exc))}",
            duration_ms=round((time.perf_counter() - t0) * 1000, 1),
        )
