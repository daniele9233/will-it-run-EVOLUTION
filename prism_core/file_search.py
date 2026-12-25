"""Regex search over workspace text files, and the encodings such files come in.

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
WHOLE_FILE_BYTES = 2_000_000  # above this a file is read line by line
MAX_FILE_BYTES = 1_000_000_000
_MARKS = ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16-be"))


def decoded(data: bytes) -> tuple[str, str | None]:
    """The text of a file, and the encoding that gives back the same bytes. No encoding when none of them does.

    Excel and many older Windows programs save accents in the local encoding: read as UTF-8 they would be lost.
    """
    for mark, encoding in _MARKS:
        if data.startswith(mark):
            try:
                return data[len(mark):].decode("utf-8" if encoding == "utf-8-sig" else "utf-16-be" if encoding == "utf-16-be" else "utf-16-le"), encoding
            except UnicodeDecodeError:
                return data.decode(encoding, errors="replace"), None
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        text = data.decode("utf-8", errors="replace")
    bad = text.count("\ufffd")
    if sum(ch > "\x7f" for ch in text) - bad > bad:
        return text, None  # UTF-8 with a damaged spot
    try:
        return data.decode("cp1252"), "cp1252"
    except UnicodeDecodeError:
        return data.decode("latin-1"), "latin-1"


def encoded(text: str, encoding: str | None) -> bytes:
    """The bytes of a file in the encoding it had, or in UTF-8 when that one lacks a letter."""
    if encoding in ("utf-16", "utf-16-be"):
        mark = b"\xff\xfe" if encoding == "utf-16" else b"\xfe\xff"
        return mark + text.encode("utf-16-le" if encoding == "utf-16" else "utf-16-be")
    try:
        return text.encode(encoding or "utf-8")
    except UnicodeEncodeError:
        return text.encode("utf-8")


def is_text(head: bytes) -> bool:
    return b"\x00" not in head or head.startswith((b"\xff\xfe", b"\xfe\xff"))


def files_below(root: Path, start: Path) -> Iterator[Path]:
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
    return files_below(root, root)


def matches(rel: str, glob: str) -> bool:
    return not glob or fnmatch.fnmatch(rel.rsplit("/", 1)[-1], glob) or fnmatch.fnmatch(rel, glob)


def _lines(path: Path) -> Iterator[str]:
    with path.open("rb") as handle:
        head = handle.read(WHOLE_FILE_BYTES + 1)
        if not is_text(head[:4096]):
            return
        if len(head) <= WHOLE_FILE_BYTES or head.startswith((b"\xff\xfe", b"\xfe\xff")):
            yield from decoded(head + handle.read())[0].replace("\r\n", "\n").split("\n")
            return
        handle.seek(0)
        while raw := handle.readline(WHOLE_FILE_BYTES):
            yield decoded(raw)[0].rstrip("\r\n")


def _texts(root: Path, start: Path, glob: str, documents: dict[str, str], closed: list[str]) -> Iterator[tuple[str, Iterator[str]]]:
    for path in files_below(root, start):
        rel = path.relative_to(root).as_posix()
        if rel in documents or not matches(rel, glob):
            continue
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                closed.append(f"{rel} (troppo grande)")
                continue
            with path.open("rb") as handle:
                handle.read(1)
        except OSError:
            closed.append(f"{rel} (in uso o protetto)")
            continue
        yield rel, _lines(path)
    yield from ((rel, iter(text.split("\n"))) for rel, text in documents.items() if text and matches(rel, glob))


def search(root: Path, start: Path, pattern: str, glob: str = "", documents: dict[str, str] | None = None) -> str:
    """Matching lines of the text files and of the documents, whose text the caller has already taken out."""
    regex = re.compile(pattern)
    rows: list[str] = []
    documents = documents or {}
    closed: list[str] = []
    for rel, lines in _texts(root, start, glob, documents, closed):
        for number, line in enumerate(lines, 1):
            if regex.search(line):
                if len(rows) == MAX_MATCHES:
                    return "\n".join(rows) + f"\n... [oltre {MAX_MATCHES} risultati: restringi pattern, path o glob]"
                rows.append(f"{rel}:{number}: {line.strip()[:MAX_LINE]}")
    late = [rel for rel, text in documents.items() if not text and matches(rel, glob)]
    note = f"\n[Documenti non ancora letti: {', '.join(late[:20])}. Ripeti la ricerca o aprili con read_file.]" if late else ""
    if closed:
        note += f"\n[Attenzione: non ho potuto cercare in {', '.join(closed[:20])}.]"
    return ("\n".join(rows) or "Nessun risultato.") + note


if __name__ == "__main__":
    request = json.load(sys.stdin)
    try:
        sys.stdout.write(search(Path(request["root"]), Path(request["start"]), request["pattern"], request["glob"], request.get("documents")))
    except re.error as exc:
        sys.exit(f"regex non valida: {exc}")
