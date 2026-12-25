"""A quick look at a file just written: does it parse? A mistake seen at once costs one step, seen later many."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import tomllib
import warnings
from pathlib import Path

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_MAX_CHARS = 2_000_000
_SCRIPT_RE = re.compile(r"<script\b([^>]*)>(.*?)</script\s*>", re.IGNORECASE | re.DOTALL)
_TYPE_RE = re.compile(r"\btype\s*=\s*[\"']?([^\"'\s>]+)", re.IGNORECASE)


def _javascript(text: str, module: bool | None) -> tuple[int, str] | None:
    """The first mistake of a script. `module` is None when the file name does not tell which kind it is."""
    node = shutil.which("node")
    if not node or not text.strip():
        return None
    found = None
    with tempfile.TemporaryDirectory(prefix="prism-check-", ignore_cleanup_errors=True) as folder:
        for suffix in ((".cjs", ".mjs") if module is None else (".mjs",) if module else (".cjs",)):
            path = Path(folder) / f"script{suffix}"
            path.write_text(text, encoding="utf-8", newline="")
            try:
                run = subprocess.run([node, "--check", str(path)], capture_output=True, timeout=10, creationflags=_NO_WINDOW, check=False)
            except (OSError, subprocess.TimeoutExpired):
                return None
            if run.returncode == 0:
                return None
            said = run.stderr.decode("utf-8", "replace")
            where = re.search(rf"script\{suffix}:(\d+)", said)
            why = re.search(r"^SyntaxError: (.+)$", said, re.MULTILINE)
            if not where or not why:
                return None
            if found is None or "outside a module" in found[1]:
                found = int(where.group(1)), why.group(1).strip()
    return found


def _first_mistake(path: Path, text: str) -> tuple[int, str] | None:
    suffix = path.suffix.lower()
    if suffix in (".py", ".pyw"):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                compile(text, path.name, "exec", dont_inherit=True)
        except SyntaxError as exc:
            return exc.lineno or 1, exc.msg
        except (ValueError, RecursionError, MemoryError):
            return None
    elif suffix in (".json", ".ipynb") and not re.match(r"(?:[tj]sconfig|\.|devcontainer)", path.name.lower()) and ".vscode" not in path.parts:
        try:
            json.loads(text)
        except json.JSONDecodeError as exc:
            return exc.lineno, exc.msg
    elif suffix == ".toml":
        try:
            tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            line = re.search(r"line (\d+)", str(exc))
            return int(line.group(1)) if line else 1, str(exc)
    elif suffix in (".js", ".mjs", ".cjs"):
        return _javascript(text, {".mjs": True, ".cjs": False}.get(suffix))
    elif suffix in (".html", ".htm"):
        for match in _SCRIPT_RE.finditer(text):
            kind = (_TYPE_RE.search(match.group(1)) or ["", ""])[1].lower()
            if kind not in ("", "module", "text/javascript", "application/javascript"):
                continue
            mistake = _javascript(match.group(2), kind == "module")
            if mistake:
                return text.count("\n", 0, match.start(2)) + mistake[0], mistake[1]
    return None


def note(path: Path, text: str) -> str:
    """A line for the model when the file does not parse, or nothing."""
    text = text.replace("\r\n", "\n")
    if not text.strip() or len(text) > _MAX_CHARS:
        return ""
    mistake = _first_mistake(path, text)
    if mistake is None:
        return ""
    line, why = mistake
    rows = text.split("\n")
    shown = rows[line - 1].strip()[:160] if 0 < line <= len(rows) else ""
    return (f"\nATTENZIONE: errore di sintassi alla riga {line}: {why}{f' → {shown}' if shown else ''}. "
            "Correggilo adesso con edit_file, a meno che tu non debba ancora scrivere il resto del file.")
