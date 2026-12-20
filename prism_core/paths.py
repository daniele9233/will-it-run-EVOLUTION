"""Shared paths, SQLite helper, and secret redaction for Kikkoderiso Prism Core."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bhf_[A-Za-z0-9]{20,}\b"),
    re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)[A-Za-z0-9._-]{12,}"),
    re.compile(r"(?i)((?:api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?)[^\s'\",;]{12,}"),
)


def redact_text(text: str) -> str:
    """Strip API keys, bearer tokens, and secrets before persisting or logging."""
    if not text:
        return ""
    out = text
    for pat in _SECRET_PATTERNS:
        if pat.groups >= 1:
            out = pat.sub(r"\1[REDACTED]", out)
        else:
            out = pat.sub("[REDACTED]", out)
    return out


def prism_local_dir() -> Path:
    override = os.environ.get("PRISM_DATA_DIR")
    if override:
        p = Path(override).expanduser().resolve()
    elif os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        p = Path(base) / "com.kikkoderiso.prism"
    else:
        p = Path.home() / ".local" / "share" / "kikkoderiso-prism"
    p.mkdir(parents=True, exist_ok=True)
    return p


def prism_roaming_dir() -> Path:
    override = os.environ.get("PRISM_DATA_DIR")
    if override:
        p = Path(override).expanduser().resolve() / "roaming"
    elif os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        p = Path(base) / "KikkoderisoPrism"
    else:
        p = Path.home() / ".config" / "kikkoderiso-prism"
    p.mkdir(parents=True, exist_ok=True)
    return p


def default_models_dir() -> Path:
    env_dir = os.environ.get("PRISM_MODELS_DIR")
    if env_dir:
        p = Path(env_dir).expanduser()
        if p.is_dir():
            return p.resolve()
    for candidate in (Path(r"D:\Models"), Path(r"C:\Models"), Path.home() / "Models"):
        if candidate.is_dir():
            return candidate.resolve()
    fallback = prism_local_dir() / "models"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def model_library_roots(primary: Path) -> tuple[Path, ...]:
    configured = os.environ.get("PRISM_MODEL_LIBRARIES")
    if configured:
        try:
            libraries = json.loads(configured)
            if Path(libraries["primary"]).resolve() == primary.resolve():
                additional = Path(libraries["additional"]).resolve()
                if additional != primary.resolve() and additional.is_dir():
                    return primary, additional
        except (KeyError, OSError, TypeError, ValueError):
            pass
    return (primary,)


def core_db_path() -> Path:
    return prism_local_dir() / "prism_core.sqlite3"
