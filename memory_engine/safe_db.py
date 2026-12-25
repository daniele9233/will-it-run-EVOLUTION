"""Prism opens even when one of its databases is damaged, and a recent copy gives back what was in it."""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

COPY_EVERY_S = 20 * 3600


def _copy_of(path: Path) -> Path:
    return path.with_name(f"{path.name}.copy")


def _sound(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        db = sqlite3.connect(path, timeout=10)
        try:
            return db.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok"
        finally:
            db.close()
    except sqlite3.OperationalError:
        return True  # in use or read-only: not a reason to put it aside
    except sqlite3.DatabaseError:
        return False


def keep_copy(path: Path, *, without: Iterable[str] = (), at_once: bool = False) -> None:
    """A whole copy of the database, at most once a day. `at_once` after a deletion: the copy forgets too."""
    copy = _copy_of(path)
    draft = copy.with_suffix(".tmp")
    try:
        if not path.is_file() or not at_once and copy.exists() and time.time() - copy.stat().st_mtime < COPY_EVERY_S:
            return
        draft.unlink(missing_ok=True)
        source, target = sqlite3.connect(path, timeout=10), sqlite3.connect(draft)
        try:
            source.backup(target)
            for table in without:
                target.execute(f'DROP TABLE IF EXISTS "{table}"')
            target.commit()
            target.execute("PRAGMA journal_mode = DELETE")
            target.execute("VACUUM")
        finally:
            source.close()
            target.close()
        os.replace(draft, copy)
    except (OSError, sqlite3.Error):
        # No room for a copy: Prism works without it. An old copy must not keep what was deleted.
        draft.unlink(missing_ok=True)
        if at_once:
            copy.unlink(missing_ok=True)


def make_sound(path: Path) -> dict[str, Any] | None:
    """Put a damaged database aside and start from its copy, or from nothing. What was done, if anything."""
    if not path.is_file() or path.stat().st_size == 0 or _sound(path):
        return None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for suffix in ("", "-wal", "-shm"):
        part = Path(f"{path}{suffix}")
        if part.exists():
            os.replace(part, path.with_name(f"{path.name}.damaged-{stamp}{suffix}"))
    copy = _copy_of(path)
    restored = _sound(copy)
    made = copy.stat().st_mtime if restored else None
    if restored:
        source, target = sqlite3.connect(copy), sqlite3.connect(path)
        try:
            source.backup(target)
        finally:
            source.close()
            target.close()
    return {"database": path.name.split(".")[0], "restored": restored, "copy_made_at": made}
