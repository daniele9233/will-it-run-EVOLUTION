"""Copies of project files, taken just before Prism changes or deletes them.

They are what lets Prism work on project files without asking first: every change can be undone.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import shutil
import time
from pathlib import Path

from .paths import prism_local_dir

MAX_COPY_BYTES = 20 * 1024 * 1024
MAX_COPIES_PER_FILE = 20
MAX_TOTAL_BYTES = 1024 * 1024 * 1024
KEEP_SECONDS = 30 * 86_400


def _root() -> Path:
    return prism_local_dir() / "file-copies"


def _folder(session_id: str, path: Path) -> Path:
    session = re.sub(r"[^A-Za-z0-9_-]", "_", session_id) or "default"
    return _root() / session / f"{path.name[:40]}-{hashlib.sha256(str(path).encode('utf-8', 'surrogatepass')).hexdigest()[:12]}"


def _copies(folder: Path) -> list[Path]:
    return sorted(folder.glob("*.copy"))


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _add(folder: Path, data: bytes) -> None:
    (folder / f"{time.time_ns():020d}.copy").write_bytes(data)


def _forget_old_sessions(current: Path) -> None:
    sessions = []
    for session in _root().iterdir():
        if session.is_dir() and session != current:
            files = [(item.stat().st_mtime, item.stat().st_size) for item in session.rglob("*.copy")]
            sessions.append((max((when for when, _ in files), default=0.0), sum(size for _, size in files), session))
    total = 0
    for newest, size, session in sorted(sessions, key=lambda item: item[0], reverse=True):
        total += size
        if total > MAX_TOTAL_BYTES or newest < time.time() - KEEP_SECONDS:
            shutil.rmtree(session, ignore_errors=True)


def save(session_id: str, path: Path, *, always: bool = False) -> bool:
    """Copy a file that is about to change. Skipped while its content is still what Prism itself wrote."""
    if path.stat().st_size > MAX_COPY_BYTES:
        return False  # Only reached after the person approved the change.
    data = path.read_bytes()
    folder = _folder(session_id, path)
    if not always and _written(folder) == _digest(data):
        return False
    if not folder.parent.is_dir():
        folder.parent.mkdir(parents=True)
        _forget_old_sessions(folder.parent)
    folder.mkdir(exist_ok=True)
    _add(folder, data)
    for extra in _copies(folder)[1:-MAX_COPIES_PER_FILE + 1]:
        extra.unlink()  # The first one, the file as the person gave it, always stays.
    return True


def _written(folder: Path) -> str:
    try:
        return str(json.loads((folder / "info.json").read_text(encoding="utf-8"))["written"])
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def wrote(session_id: str, path: Path) -> None:
    """Remember what Prism wrote, to tell its own text from what the person writes later."""
    with contextlib.suppress(OSError):  # the file is already written: without this note one more copy is kept, nothing else
        if path.stat().st_size > MAX_COPY_BYTES:
            return
        folder = _folder(session_id, path)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "info.json").write_text(json.dumps({"path": str(path), "written": _digest(path.read_bytes())}), encoding="utf-8")


def restore(session_id: str, path: Path) -> str:
    """Swap the file with its latest copy, so that restoring can be undone as well."""
    folder = _folder(session_id, path)
    copies = _copies(folder)
    if not copies:
        raise ValueError("Nessuna copia di questo file: in questa conversazione Prism non l'ha modificato ne eliminato.")
    data = copies[-1].read_bytes()
    if path.is_file():
        _add(folder, path.read_bytes())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    copies[-1].unlink()
    older = len(copies) - 1
    return f" Restano {older} copie precedenti in {folder}." if older else ""
