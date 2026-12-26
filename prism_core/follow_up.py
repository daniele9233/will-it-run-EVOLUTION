"""What a new message finds of the work already done in its chat."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

MOST_CHANGED_LINES = 40
MOST_CHANGED_CHARS = 3_000

Mark = tuple[int, int]


class Remembered(BaseModel):
    """The conversation with the model up to its last answer: also what the chat does not show."""

    workspace: str
    local: bool  # what a model on this PC has read stays on this PC
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]]
    answers: list[tuple[int, str]]  # where each answer is, and the run that gave it
    context: str = ""  # what the beginning says about the project, to tell only what changes
    seen: dict[str, Mark] = Field(default_factory=dict)  # files as they were when the model last read or wrote them
    rules_given: list[str] = Field(default_factory=list)
    unfinished: list[tuple[str, Mark]] = Field(default_factory=list)
    token_scale: float = 1.0
    read_web: bool = False

    def until(self, run_id: str, thoughts: bool = True) -> list[dict[str, Any]] | None:
        """The messages up to that answer. None when it is not here.

        `thoughts` keeps what the model thought: without it the text changes, and the engine reads again all that comes after.
        """
        at = next((index for index, answer in reversed(self.answers) if answer == run_id), None)
        if at is None:
            return None
        return [{key: value for key, value in message.items() if thoughts or key != "reasoning_content"} for message in self.messages[: at + 1]]

    def has(self, prefix: str) -> bool:
        return any(str((tool.get("function") or {}).get("name")).startswith(prefix) for tool in self.tools)


def changed_context(old: str, new: str) -> str | None:
    """The lines that changed, in words for the model. None when so much changed that the beginning must be written again."""
    before, now = old.splitlines(), new.splitlines()
    added = [line for line in now if line.strip() and line not in before]
    gone = [line for line in before if line.strip() and line not in now]
    if not added and not gone:
        return ""
    if len(added) + len(gone) > MOST_CHANGED_LINES or sum(map(len, [*added, *gone])) > MOST_CHANGED_CHARS:
        return None
    parts = ["[PRISM] Dall'inizio della chat è cambiato questo."]
    if added:
        parts.append("Adesso c'è:\n" + "\n".join(added))
    if gone:
        parts.append("Non vale più:\n" + "\n".join(gone))
    return "\n".join(parts)


def mark_of(path: Path) -> Mark | None:
    try:
        info = path.stat()
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size


def stale(seen: dict[str, Mark], workspace: Path) -> str:
    """The files that someone else changed after the model read them. Each change is told once."""
    changed, gone = [], []
    for name, mark in list(seen.items()):
        now = mark_of(workspace / name)
        if now is None:
            gone.append(name)
            del seen[name]
        elif now != tuple(mark):
            changed.append(name)
            seen[name] = now
    words = []
    if changed:
        words.append(f"Questi file sono cambiati dopo che li hai letti o scritti: {', '.join(changed[:30])}. Il testo che ne hai qui sopra è vecchio: rileggili prima di usarli.")
    if gone:
        words.append(f"Questi file non ci sono più: {', '.join(gone[:30])}.")
    return f"[PRISM] {' '.join(words)}" if words else ""


def words_of(messages: list[dict[str, Any]]) -> str:
    """Everything written in these messages, without the pictures."""
    pieces: list[str] = []
    for message in messages:
        content = message.get("content")
        pieces += [str(part.get("text") or "") for part in content] if isinstance(content, list) else [str(content or "")]
    return "\n".join(pieces)


def has_pictures(messages: list[dict[str, Any]]) -> bool:
    return any(part.get("type") == "image_url" for m in messages if isinstance(m.get("content"), list) for part in m["content"])


def with_notes(content: Any, notes: list[str]) -> Any:
    """The person's message with what Prism has to say before it."""
    notes = [note for note in notes if note]
    if not notes:
        return content
    if isinstance(content, list):
        return [*({"type": "text", "text": note} for note in notes), *content]
    return "\n\n".join([*notes, content])
