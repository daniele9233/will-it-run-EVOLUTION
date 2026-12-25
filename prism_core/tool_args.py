"""The arguments a model writes for a tool, put into the kind the tool expects when their meaning is clear."""

from __future__ import annotations

import json
from typing import Any

_KINDS = {"string": "un testo", "integer": "un numero intero", "number": "un numero", "boolean": "true o false",
          "array": "un elenco", "object": "un oggetto JSON"}


def _fit(value: Any, kind: str) -> Any:
    """The value as `kind`, or None when it cannot be one."""
    if kind == "string":
        return value if isinstance(value, str) else None if isinstance(value, (dict, list)) else json.dumps(value)
    if kind == "boolean":
        return value if isinstance(value, bool) else {"true": True, "false": False}.get(str(value).strip().lower())
    if kind in ("integer", "number"):
        if isinstance(value, bool):
            return None
        try:
            number = float(value)
            return int(number) if kind == "integer" or number.is_integer() else number
        except (TypeError, ValueError, OverflowError):
            return None
    wanted = list if kind == "array" else dict
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            parsed = None
        value = parsed if isinstance(parsed, wanted) else [value] if kind == "array" else None
    return value if isinstance(value, wanted) else None


def fitted(args: dict[str, Any], schema: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """The arguments in the right kind, and what is wrong with the ones that cannot be."""
    fields = schema.get("properties") or {}
    ready: dict[str, Any] = {}
    wrong: list[str] = []
    for name, value in args.items():
        kind = (fields.get(name) or {}).get("type")
        if value is None or kind not in _KINDS:
            if value is not None:
                ready[name] = value
            continue
        fit = _fit(value, kind)
        if fit is None and name == "content" and str(args.get("path")).lower().endswith(".json"):
            fit = json.dumps(value, ensure_ascii=False, indent=2)  # the file itself, written as an object
        if fit is None:
            wrong.append(f"{name} deve essere {_KINDS[kind]}")
        else:
            ready[name] = fit
    return ready, "; ".join(wrong)
