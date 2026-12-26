"""Permissions the person gave once and for all, one project at a time.

A rule covers one exact command, or everything that starts in one way when the rest of the line cannot turn the command into
something else (`npm test …`). A line Prism cannot read with certainty is never remembered and never covered: the person is asked.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .paths import prism_local_dir

SHELLS = frozenset({"powershell", "run_tests"})
KINDS = frozenset({"command", "prefix", "tool", "open", "read", "write"})

_CHAT_FOLDER_RE = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
# What the shell itself would work out, outside or inside double quotes. PowerShell takes curly quotes as quotes.
_WORKED_OUT, _WORKED_OUT_IN_QUOTES = frozenset("$`(){}@&<>#"), frozenset("$`")
_CURLY_QUOTES = frozenset("‘’‚‛“”„")
_HARMLESS_REDIRECT_RE = re.compile(r"[12*]?>(?:&1|\s?\$null)(?=[\s;|]|$)")

_LOOKING = frozenset({
    "get-childitem", "gci", "dir", "ls", "get-content", "gc", "cat", "type", "get-item", "gi", "get-location", "gl", "pwd", "get-date", "get-command", "gcm", "get-process", "gps",
    "test-path", "select-string", "sls", "findstr", "where", "where.exe", "select-object", "select", "sort-object", "sort", "measure-object", "measure", "group-object", "group",
    "format-table", "ft", "format-list", "fl", "out-string", "out-null", "out-host", "write-output", "write-host", "echo",
})
_MOVING = frozenset({"cd", "chdir", "set-location", "sl", "push-location", "pushd", "pop-location", "popd"})
# These delete, change the system or run any text they are given: they are asked every time.
_NEVER = frozenset({
    "remove-item", "ri", "rm", "del", "erase", "rmdir", "rd", "clear-content", "clc", "clear-item", "cli", "format", "format-volume", "clear-disk", "diskpart", "stop-process", "spps", "kill",
    "taskkill", "shutdown", "restart-computer", "stop-computer", "set-executionpolicy", "invoke-expression", "iex", "invoke-command", "icm", "reg", "netsh", "icacls", "takeown", "sc",
    "set-itemproperty", "sp", "remove-itemproperty", "rp", "new-service", "remove-service", "schtasks", "vssadmin", "bcdedit", "cipher", "sudo", "su", "runas", "dd", "start-process",
    "saps", "start", "cmd", "powershell", "pwsh", "bash", "sh", "zsh", "wsl", "cscript", "wscript", "mshta", "rundll32", "regsvr32", "msiexec",
})
_GIT_NEVER = frozenset({"reset", "clean", "rebase", "filter-branch", "filter-repo", "restore", "reflog", "gc", "update-ref", "config", "rm"})

# Programs that do one thing, whatever comes after their name.
_ALONE = frozenset({
    "pytest", "ruff", "mypy", "pyright", "black", "flake8", "pylint", "isort", "eslint", "prettier", "stylelint", "tsc", "vitest", "jest", "rustfmt", "gofmt", "clang-format",
})
_THEN = {
    **dict.fromkeys(("npm", "pnpm", "yarn", "bun"), frozenset({"test", "start", "build", "lint"})),
    "cargo": frozenset({"build", "test", "check", "clippy", "fmt", "run", "doc", "bench", "tree"}),
    "go": frozenset({"build", "test", "vet", "fmt"}),
    "dotnet": frozenset({"build", "test", "run", "format"}),
    "git": frozenset({"status", "diff", "log", "show", "blame", "add", "commit"}),
    "mvn": frozenset({"test", "compile", "package", "verify"}),
    "gradle": frozenset({"test", "build", "check"}),
    "swift": frozenset({"build", "test"}),
    "flutter": frozenset({"build", "test", "analyze", "run"}),
    "docker": frozenset({"ps", "images", "logs"}),
}
_COMPOSE = frozenset({"up", "ps", "logs", "build"})
_PYTHON = frozenset({"python", "python3", "py"})
_PYTHON_MODULES = _ALONE | {"unittest", "compileall", "json.tool"}
_SCRIPT_RE = re.compile(r"(?!-)(?!.*\.\.)[\w./\\ -]+\.(?:py|m?js|cjs|ts|rb)")

_lock = threading.RLock()


@dataclass(frozen=True)
class Rule:
    kind: str
    words: tuple[str, ...]

    @property
    def shown(self) -> str:
        if self.kind == "tool":
            return " · ".join(self.words[0].split("__")[1:]) or self.words[0]
        if self.kind in ("read", "write", "open"):
            return self.words[0]
        text = " ".join(f'"{word}"' if not word or re.search(r"[\s;|]", word) else word for word in self.words)
        return f"{text} …" if self.kind == "prefix" else text


# --- Reading a command line ---------------------------------------------------------------------------------------


def parts(command: str) -> list[list[str]] | None:
    """The commands of a line, each as its words. None when the shell would work something out, or the line is not clear."""
    if not command.strip() or not command.isprintable() or _CURLY_QUOTES & set(command):
        return None
    found: list[list[str]] = [[]]
    word: str | None = None
    at = 0
    while at < len(command):
        char = command[at]
        if word is None and (redirect := _HARMLESS_REDIRECT_RE.match(command, at)):
            at = redirect.end()
            continue
        if char in "'\"":
            word, at = word or "", at + 1
            while True:
                end = command.find(char, at)
                if end < 0 or (char == '"' and _WORKED_OUT_IN_QUOTES & set(command[at:end])):
                    return None
                word, at = word + command[at:end], end + 1
                if command[at : at + 1] != char:
                    break
                word, at = word + char, at + 1  # two in a row are one, inside the text
            continue
        if char in _WORKED_OUT:
            return None
        if char == " " or char in ";|":
            if word is not None:
                found[-1].append(word)
                word = None
            if char != " ":
                found.append([])
        else:
            word = (word or "") + char
        at += 1
    if word is not None:
        found[-1].append(word)
    if len(found) > 1 and not found[-1] and command.rstrip().endswith(";"):
        found.pop()
    if any(not words or any(item.startswith("--%") for item in words) for words in found):
        return None
    return [[_program(words[0]), *words[1:]] for words in found]


def _program(word: str) -> str:
    return word if re.search(r"[/\\]", word) else re.sub(r"\.(?:exe|cmd|bat)$", "", word, flags=re.IGNORECASE)


def only_looks(command: str) -> bool:
    """A line that shows something and changes nothing."""
    found = parts(command)
    return found is not None and all(words[0].lower() in _LOOKING | _MOVING for words in found)


def is_test(command: str) -> bool:
    """A line that runs the tests of a project, or a program Prism knows to be of that kind."""
    found = parts(command)
    return found is not None and all(
        words[0].lower() in _LOOKING | _MOVING or not _never(words) and (_start(words) > 0 or any(re.search(r"(?:^|[\W_])(?:tests?|spec)(?:[\W_]|$)", word) for word in words)) for words in found
    )


def _start(words: list[str]) -> int:
    """How many words say what a command does, whatever follows. 0 when only the whole of it does."""
    name, rest = words[0].lower(), words[1:]
    if name in _ALONE:
        return 1
    if not rest:
        return 0
    if name in ("npm", "pnpm", "yarn", "bun") and rest[0] == "run":
        return 3 if len(rest) > 1 and re.fullmatch(r"\w[\w:.-]*", rest[1]) else 0
    if rest[0] in _THEN.get(name, ()):
        return 2
    if name == "docker" and rest[0] == "compose":
        return 3 if len(rest) > 1 and rest[1] in _COMPOSE else 0
    if name in ("npx", "bunx"):
        return 2 if rest[0] in _ALONE else 0
    if name in ("uv", "poetry", "pipenv") and rest[0] == "run" and len(rest) > 1:
        inner = _start(rest[1:])
        return inner + 2 if inner else 0
    if name in _PYTHON and rest[0] == "-m":
        return 3 if len(rest) > 1 and rest[1] in _PYTHON_MODULES else 0
    if name in _PYTHON | {"node", "ruby"}:
        return 2 if _SCRIPT_RE.fullmatch(rest[0]) and not Path(rest[0]).is_absolute() else 0
    return 0


def _never(words: list[str]) -> bool:
    name, rest = words[0].lower(), words[1:]
    if name != "git":
        return name in _NEVER
    if not rest or rest[0].startswith("-") or rest[0] in _GIT_NEVER:
        return True
    more = rest[1:]
    if rest[0] == "push":
        return any(":" in word or word.startswith("+") or re.fullmatch(r"-[a-z]*[fd][a-z]*|--(?:force.*|delete|mirror|prune)", word) for word in more)
    return (
        rest[0] == "branch" and any(re.fullmatch(r"-[a-zA-Z]*[dDfM][a-zA-Z]*|--(?:delete|force)", word) for word in more)
        or rest[0] in ("checkout", "switch") and any(word in ("--", ".", "-f", "--force", "--discard-changes") for word in more)
        or rest[0] == "stash" and more[:1] in (["drop"], ["clear"])
    )


def _lines(tool: str, args: dict[str, Any]) -> list[list[str]] | None:
    if tool == "git":
        found = parts(f"git {args.get('args') or ''}")
        return found if found and len(found) == 1 else None
    return parts(str(args.get("command") or "")) if tool in SHELLS else None


# --- What can be remembered, and what is ----------------------------------------------------------------------------


def offer(tool: str, args: dict[str, Any]) -> list[Rule]:
    """The rules that a yes for good would write down for this action. None of them when it has to be asked every time."""
    found = _lines(tool, args)
    if found is None or any(_never(words) for words in found):
        return []
    rules = []
    for words in found:
        if words[0].lower() in _LOOKING | _MOVING:
            continue
        start = _start(words)
        rules.append(Rule("prefix", tuple(words[:start])) if start else Rule("command", tuple(words)))
    return list(dict.fromkeys(rules))


def allows(tool: str, args: dict[str, Any], workspace: Path, *, exact: bool = False) -> bool:
    """True when the person already said yes for good to every part of this command. `exact`: nothing may be added to it."""
    found, rules = _lines(tool, args), _rules(workspace)
    if not found or not rules or any(_never(words) for words in found):
        return False

    def covered(words: list[str]) -> bool:
        if words[0].lower() in _LOOKING | _MOVING:
            return True
        line = tuple(words)
        return any(line == rule.words or (rule.kind == "prefix" and not exact and line[: len(rule.words)] == rule.words) for rule in rules if rule.kind in ("command", "prefix"))

    return all(covered(words) for words in found)


def has(workspace: Path, rule: Rule) -> bool:
    return rule in _rules(workspace)


def folder_allowed(kind: str, folder: Path, workspace: Path) -> bool:
    return covers_folder({f"{rule.kind}:{rule.words[0]}" for rule in _rules(workspace) if rule.kind in ("read", "write")}, kind, folder)


def covers_folder(granted: Iterable[str], kind: str, folder: Path) -> bool:
    """True when one of these permissions, written `read:folder` or `write:folder`, reaches this folder. Writing includes reading."""
    for item in granted:
        given, _, where = item.partition(":")
        if (given == kind or (given, kind) == ("write", "read")) and (Path(where) == folder or Path(where) in folder.parents):
            return True
    return False


# --- The file they are kept in -----------------------------------------------------------------------------------------


def _state_file() -> Path:
    return prism_local_dir() / "permissions.json"


def _project(workspace: Path) -> str:
    """Chats without a project have a folder each, but share their permissions."""
    root = workspace.resolve()
    return "" if root.parent.name == "workspaces" and _CHAT_FOLDER_RE.fullmatch(root.name.lower()) else str(root)


def _load() -> list[tuple[str, Rule]]:
    """What cannot be read counts as never said."""
    try:
        rows = json.loads(_state_file().read_text(encoding="utf-8"))["rules"]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    found = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        project, kind, words = row.get("project"), row.get("kind"), row.get("words")
        if isinstance(project, str) and kind in KINDS and isinstance(words, list) and words and all(isinstance(word, str) for word in words):
            found.append((project, Rule(kind, tuple(words))))
    return found


def _store(rows: list[tuple[str, Rule]]) -> None:
    path = _state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = path.with_suffix(".new")
    fresh.write_text(json.dumps({"rules": [{"project": project, "kind": rule.kind, "words": list(rule.words)} for project, rule in rows]}, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(fresh, path)


def _rules(workspace: Path) -> list[Rule]:
    with _lock, contextlib.suppress(OSError):
        project = _project(workspace)
        return [rule for where, rule in _load() if where == project]
    return []


def add(workspace: Path, rules: Iterable[Rule]) -> None:
    with _lock:
        project = _project(workspace)
        _store(list(dict.fromkeys([*_load(), *((project, rule) for rule in rules)])))


def _id(project: str, rule: Rule) -> str:
    return hashlib.sha256(json.dumps([project, rule.kind, *rule.words]).encode()).hexdigest()[:16]


def listing() -> list[dict[str, str]]:
    with _lock:
        return [{"id": _id(project, rule), "project": project, "kind": rule.kind, "shown": rule.shown} for project, rule in _load()]


def remove(rule_id: str) -> list[dict[str, str]]:
    with _lock:
        rows = _load()
        kept = [(project, rule) for project, rule in rows if _id(project, rule) != rule_id]
        if len(kept) != len(rows):
            _store(kept)
        return listing()
