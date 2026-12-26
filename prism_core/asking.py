"""A question for the person, with a few ready answers, when the work depends on something only they know."""

from __future__ import annotations

import json
from typing import Any

MOST = 4  # questions in one request: beyond that the model is leaving its work to the person
LONGEST = 200


def _answers(raw: Any) -> list[str]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = raw.splitlines()
    found = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, dict):
            label, more = (str(next((item[key] for key in keys if item.get(key)), "")).strip() for keys in (("label", "text", "option", "value"), ("description", "detail")))
            item = f"{label} — {more}" if label and more else label or more
        if text := " ".join(str(item).split())[:LONGEST]:
            found.append(text)
    return list(dict.fromkeys(found))


def cleaned(args: dict[str, Any]) -> dict[str, Any]:
    """The question as the window shows it, however the model wrote its answers."""
    question = args.get("question") or args.get("text") or ""
    return {"question": str(question).strip()[:600], "options": _answers(args.get("options") or args.get("answers")), "multiple": str(args.get("multiple")).lower() == "true"}


def refused(args: dict[str, Any], already: int) -> str:
    """Why this question is not put to the person, in words for the model. Empty when it is."""
    if already >= MOST:
        return f"Hai già fatto {already} domande per questa richiesta. Adesso decidi tu la soluzione più ragionevole, vai avanti e spiegala nella risposta."
    if not args["question"] or not 2 <= len(args["options"]) <= 5:
        return "ERROR: servono una domanda (question) e da 2 a 5 risposte brevi e diverse tra loro (options)."
    return ""


def told(comment: str) -> str:
    """The result of the tool: what the person said, or that they leave it to the model."""
    return f"Risposta dell'utente: {comment}" if comment else "L'utente lascia decidere a te: scegli la soluzione più ragionevole, vai avanti e spiegala nella risposta."
