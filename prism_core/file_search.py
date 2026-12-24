"""Regex search over workspace text files.

Runs as a child process of the sidecar: a regex that backtracks forever holds the
interpreter lock, so it must be possible to kill it without freezing Prism.
Standard library only.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import sys
from pathlib import Path
from typing import Iterator

SKIPPED_DIRS = frozenset({".git", "node_modules", "__pycache__", "target", ".venv"})
MAX_MATCHES = 200
MAX_LINE = 300
MAX_FILE_BYTES = 2_000_000


def _files(root: Path, start: Path) -> Iterator[Path]:
    if start.is_file():
        yield start
        return
    for folder, dirs, names in os.walk(start):
        dirs[:] = sorted(d for d in dirs if d not in SKIPPED_DIRS and root in (Path(folder) / d).resolve().parents)
        for name in sorted(names):
            path = Path(folder) / name
            if not path.is_symlink():
                yield path


def project_files(root: Path) -> Iterator[Path]:
    return _files(root, root)


def search(root: Path, start: Path, pattern: str, glob: str = "") -> str:
    regex = re.compile(pattern)
    rows: list[str] = []
    for path in _files(root, start):
        rel = path.relative_to(root).as_posix()
        if glob and not (fnmatch.fnmatch(path.name, glob) or fnmatch.fnmatch(rel, glob)):
            continue
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            data = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in data[:4096]:
            continue
        for number, line in enumerate(data.decode("utf-8", errors="replace").replace("\r\n", "\n").split("\n"), 1):
            if regex.search(line):
                if len(rows) == MAX_MATCHES:
                    return "\n".join(rows) + f"\n... [oltre {MAX_MATCHES} risultati: restringi pattern, path o glob]"
                rows.append(f"{rel}:{number}: {line.strip()[:MAX_LINE]}")
    return "\n".join(rows) or "Nessun risultato."


if __name__ == "__main__":
    request = json.load(sys.stdin)
    try:
        sys.stdout.write(search(Path(request["root"]), Path(request["start"]), request["pattern"], request["glob"]))
    except re.error as exc:
        sys.exit(f"regex non valida: {exc}")
