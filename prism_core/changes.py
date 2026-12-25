"""What one answer changed in the project: the files as they were and as it left them, to show the difference and to undo it.

Lives next to the copies of `file_copies.py`, which serve the model's own `restore_file`, and is forgotten together with them.
"""

from __future__ import annotations

import contextlib
import difflib
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from . import file_copies
from .file_search import decoded, is_text, project_files

MAX_WATCHED = 3_000
MAX_WATCHED_FILE = 1_000_000
MAX_WATCHED_BYTES = 40_000_000
MAX_DIFF_LINES = 600


def _folder(session_id: str, change_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", change_id):
        raise KeyError(change_id)
    session = re.sub(r"[^A-Za-z0-9_-]", "_", session_id) or "default"
    return file_copies._root() / session / "answers" / change_id


def _load(folder: Path) -> dict[str, Any]:
    try:
        return json.loads((folder / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise KeyError(folder.name) from None


def _store(folder: Path, index: dict[str, Any]) -> None:
    fresh = folder / "index.new"
    fresh.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    os.replace(fresh, folder / "index.json")


def _blob(folder: Path, data: bytes | None) -> str:
    if data is None:
        return ""
    name = hashlib.sha256(data).hexdigest()
    if not (folder / f"{name}.copy").is_file():
        (folder / f"{name}.copy").write_bytes(data)
    return name


def _data(folder: Path, name: str) -> bytes | None:
    return (folder / f"{name}.copy").read_bytes() if name else None


def _now(path: Path) -> bytes | None:
    return path.read_bytes() if path.is_file() else None


def keep(session_id: str, change_id: str, workspace: Path, path: Path, data: bytes | None = None, *, known: bool = False) -> None:
    """Remember a file as it is before its first change. `known`: its content, or its absence, is in `data`."""
    folder, root = _folder(session_id, change_id), workspace.resolve()
    if not path.is_relative_to(root):
        return
    try:
        index = _load(folder)
    except KeyError:
        folder.mkdir(parents=True, exist_ok=True)
        index = {"workspace": str(root), "undone": False, "files": {}}
    rel = path.relative_to(root).as_posix()
    if rel in index["files"] or (not known and path.is_file() and path.stat().st_size > file_copies.MAX_COPY_BYTES):
        return
    index["files"][rel] = {"before": _blob(folder, data if known else _now(path))}
    _store(folder, index)


_kept: list[Watch] = []  # the last project watched: looking again is quick


def watch(workspace: Path) -> Watch:
    root = workspace.resolve()
    while _kept:
        with contextlib.suppress(IndexError):
            found = _kept.pop()
            if found.root == root:
                return found
    return Watch(root)


def give_back(used: Watch) -> None:
    _kept[:] = [used]


class Watch:
    """The files of a project before a command runs, to tell afterwards which ones it touched."""

    def __init__(self, workspace: Path) -> None:
        self.root = workspace.resolve()
        self.seen: dict[Path, tuple[tuple[int, int], bytes | None]] = {}

    def look(self) -> None:
        total, found = 0, {}
        for count, path in enumerate(project_files(self.root)):
            if count >= MAX_WATCHED:
                break
            try:
                info = path.stat()
                mark = (info.st_mtime_ns, info.st_size)
                old = self.seen.get(path)
                total += info.st_size if info.st_size <= MAX_WATCHED_FILE else 0
                if old and old[0] == mark:
                    found[path] = old
                elif info.st_size <= MAX_WATCHED_FILE and total <= MAX_WATCHED_BYTES:
                    found[path] = (mark, path.read_bytes())
                else:
                    found[path] = (mark, None)
            except OSError:
                continue
        self.seen = found

    def record(self, session_id: str, change_id: str) -> None:
        """Keep the old content of what changed since `look`."""
        before = self.seen
        self.look()
        full = len(before) >= MAX_WATCHED or len(self.seen) >= MAX_WATCHED
        changed: list[tuple[Path, bytes | None]] = []
        for path, (mark, data) in before.items():
            now = self.seen.get(path)
            if data is not None and (now is None and not path.exists() or now is not None and now[0] != mark and now[1] != data):
                changed.append((path, data))
        changed += [(path, None) for path in self.seen.keys() - before.keys() if not full]
        for path, data in changed:
            with contextlib.suppress(OSError):  # the command has run: what cannot be kept cannot be undone, nothing else is lost
                keep(session_id, change_id, self.root, path, data, known=True)


def _counts(before: bytes | None, after: bytes | None) -> tuple[int, int, list[str]]:
    """Lines added, lines removed, and the lines of the difference. Nothing for files that are not text."""
    if any(data is not None and not is_text(data[:4096]) for data in (before, after)):
        return 0, 0, []
    old, new = (decoded(data or b"")[0].replace("\r\n", "\n").splitlines() for data in (before, after))
    if len(old) + len(new) > 40_000:
        return max(0, len(new) - len(old)), max(0, len(old) - len(new)), []
    lines = list(difflib.unified_diff(old, new, lineterm="", n=3))[2:]
    return sum(row.startswith("+") for row in lines), sum(row.startswith("-") for row in lines), lines


def close(session_id: str, change_id: str) -> list[dict[str, Any]]:
    """At the end of an answer: remember the files as it leaves them. Returns what really changed."""
    folder = _folder(session_id, change_id)
    try:
        index = _load(folder)
    except KeyError:
        return []
    root, found = Path(index["workspace"]), []
    for rel, entry in sorted(index["files"].items()):
        try:
            after = _now(root / rel)
        except OSError:
            continue
        entry["after"] = "" if after is None else hashlib.sha256(after).hexdigest()  # enough to undo
        with contextlib.suppress(OSError):  # the copy only shows the difference and puts the change back
            _blob(folder, after)
        if entry["after"] != entry["before"]:
            added, removed, _ = _counts(_data(folder, entry["before"]), after)
            found.append({"path": rel, "kind": _kind(entry), "added": added, "removed": removed})
    try:
        _store(folder, index)
    except OSError:
        return []  # nothing to show or to undo, but the answer stays
    return found


def _kind(entry: dict[str, str]) -> str:
    return "created" if not entry["before"] else "deleted" if not entry["after"] else "modified"


def listing(session_id: str, change_id: str) -> dict[str, Any]:
    folder = _folder(session_id, change_id)
    index = _load(folder)
    files = []
    for rel, entry in sorted(index["files"].items()):
        if entry.get("after", entry["before"]) == entry["before"]:
            continue
        try:
            added, removed, lines = _counts(_data(folder, entry["before"]), _data(folder, entry["after"]))
        except OSError:
            added, removed, lines = 0, 0, []
        diff = "\n".join(lines[:MAX_DIFF_LINES]) + (f"\n… {len(lines) - MAX_DIFF_LINES}" if len(lines) > MAX_DIFF_LINES else "")
        files.append({"path": rel, "kind": _kind(entry), "added": added, "removed": removed, "diff": diff})
    return {"undone": index["undone"], "files": files}


def undo(session_id: str, change_id: str, *, back: bool = False) -> dict[str, Any]:
    """Put the files as they were before the answer, or (`back`) as the answer left them. Files changed since then stay."""
    folder = _folder(session_id, change_id)
    index = _load(folder)
    root, done, skipped = Path(index["workspace"]), [], []
    for rel, entry in sorted(index["files"].items()):
        have, want = (entry["before"], entry.get("after", "")) if back else (entry.get("after", ""), entry["before"])
        if have == want:
            continue
        path = root / rel
        try:
            now = _now(path)
            if ("" if now is None else hashlib.sha256(now).hexdigest()) != have:
                skipped.append(rel)
                continue
            data = _data(folder, want)
            if data is None:
                path.unlink()
                _drop_empty(path.parent, root)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            done.append(rel)
        except OSError:
            skipped.append(rel)
    index["undone"] = not back
    _store(folder, index)
    if done:
        _tell_later(folder.parent, done, back)
    return {"undone": index["undone"], "done": done, "skipped": skipped}


def _drop_empty(folder: Path, root: Path) -> None:
    while folder != root and folder.is_relative_to(root) and not any(folder.iterdir()):
        folder.rmdir()
        folder = folder.parent


def _tell_later(folder: Path, files: list[str], back: bool) -> None:
    what = "ha rimesso le tue modifiche a" if back else "ha annullato le tue modifiche a"
    with (folder / "news.txt").open("a", encoding="utf-8") as handle:
        handle.write(f"{what} {', '.join(files[:30])}\n")


def news(session_id: str) -> str:
    """What the person did to the files with these buttons since the last message, for the model. Told once."""
    path = _folder(session_id, "x").parent / "news.txt"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
        path.unlink()
    except OSError:
        return ""
    return f"[PRISM] Dall'ultima risposta l'utente {'; poi '.join(lines)}. Se ti servono, rileggi quei file." if lines else ""
