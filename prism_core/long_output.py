"""What a command prints, kept whole.

The model gets the beginning, the end and the lines with errors; the rest stays in a file that it can read and search.
"""

from __future__ import annotations

import contextlib
import re
import shutil
import time
import uuid
from pathlib import Path

from .paths import prism_local_dir, redact_text

PREFIX = "@output/"
KEEP_SECONDS = 7 * 86_400
MAX_FILE_CHARS = 20_000_000
MAX_TOTAL_BYTES = 200 * 1024 * 1024
MAX_ERROR_LINES, MAX_ERROR_CHARS = 25, 2_500

_ERROR_RE = re.compile(r"\b(?:error|errors|errore|errori|exception|traceback|failed|failure|failures|fatal|panic|panicked|cannot|undefined|unresolved|fallit[oaie]|impossibile)\b|\w(?:Error|Exception)\b", re.IGNORECASE)
_NO_ERROR_RE = re.compile(r"\b(?:0|no|nessun|zero) (?:errors?|errori|errore|failed|failures?|fallit[oaie])\b|\b(?:errors?|failed|failures?)\s*[:=]\s*0\b", re.IGNORECASE)


def _root() -> Path:
    return prism_local_dir() / "long-output"


def _folder(session_id: str) -> Path:
    return _root() / (re.sub(r"[^A-Za-z0-9_-]", "_", session_id) or "default")


def _forget_old() -> None:
    files = sorted(((info.st_mtime, info.st_size, path) for path in _root().glob("*/*.txt") if (info := path.stat())), reverse=True)
    total = 0
    for when, size, path in files:
        total += size
        if when < time.time() - KEEP_SECONDS or total > MAX_TOTAL_BYTES:
            path.unlink(missing_ok=True)


def shorten(session_id: str, text: str, limit: int) -> str:
    """The text if it is short, otherwise what matters of it and where to find the rest."""
    clean = redact_text(text)
    if len(clean) <= limit:
        return clean
    name = f"{uuid.uuid4().hex[:8]}.txt"
    where = f"Testo intero in {PREFIX}{name}: cercaci con grep (path=\"{PREFIX}{name}\") o leggilo con read_file da una riga (line)."
    try:
        folder = _folder(session_id)
        folder.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            _forget_old()
        (folder / name).write_text(clean[:MAX_FILE_CHARS], encoding="utf-8", newline="\n")
    except OSError:
        where = "Il testo intero non è stato conservato: rilancia il comando salvando l'output in un file."

    room = limit - MAX_ERROR_CHARS - 600
    head_end, tail_start = room // 4, len(clean) - (room - room // 4)
    # Whole lines, unless they are endless.
    if (cut := clean.rfind("\n", head_end // 2, head_end)) > 0:
        head_end = cut
    if (cut := clean.find("\n", tail_start, tail_start + room // 4)) > 0:
        tail_start = cut + 1
    first = clean.count("\n", 0, head_end) + 2
    omitted = clean[head_end:tail_start].strip("\n").split("\n")
    rows, used, more = [], 0, 0
    for number, line in enumerate(omitted, first):
        if _ERROR_RE.search(line) and not _NO_ERROR_RE.search(line):
            row = f"  {number}: {line.strip()[:200]}"
            if len(rows) < MAX_ERROR_LINES and used + len(row) < MAX_ERROR_CHARS:
                rows.append(row)
                used += len(row) + 1
            else:
                more += 1
    errors = "\nRighe con errori nella parte tolta:\n" + "\n".join(rows) + (f"\n  … e altre {more}" if more else "") if rows else ""
    return (
        f"{clean[:head_end]}\n... [troncato: altri {tail_start - head_end} caratteri, righe {first}-{first + len(omitted) - 1} di {clean.count(chr(10)) + 1}. {where}]"
        f"{errors}\n... [fine del testo]\n{clean[tail_start:]}"
    )


def find(session_id: str, raw: str) -> Path | None:
    """The file behind an address like `@output/ab12cd34.txt`. Only of this chat."""
    name = raw.strip().replace("\\", "/").removeprefix("./")
    if not name.startswith(PREFIX):
        return None
    path = _folder(session_id) / name.removeprefix(PREFIX)
    if not re.fullmatch(r"[0-9a-f]{8}\.txt", path.name) or path.parent != _folder(session_id) or not path.is_file():
        raise ValueError(f"'{raw}' non c'è più: gli output si conservano {KEEP_SECONDS // 86_400} giorni. Rilancia il comando.")
    return path


def forget(session_id: str) -> None:
    shutil.rmtree(_folder(session_id), ignore_errors=True)
