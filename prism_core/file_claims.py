"""Finds the files an answer talks about as read although no tool opened them, so that Prism can have them read for real."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator
from itertools import islice
from pathlib import Path
from typing import Any

from .file_search import project_files

_NAME_RE = re.compile(r"(?<![\w/\\.-])(?:[\w.-]+[/\\])*[\w-][\w.-]*\.[A-Za-z]\w{0,7}\b")
_SENTENCE_RE = re.compile(r"(?<=[.;!?])\s+|\n+")
_ASKED_RE = re.compile(
    r"\b(?:ri)?(?:legg(?:i|ere|imi|ilo|ili|endo)|analizza(?:re|mi|lo|li)?|esamina(?:re|lo|li)?|riassumi(?:mi|lo|li)?|riassumere|controlla(?:re|lo|li)?"
    r"|read|analy[sz]e|examine|review|inspect|summari[sz]e)\b",
    re.IGNORECASE,
)
_CLAIMED_RE = re.compile(
    r"\b(?:ho|abbiamo)\s+(?:\w+\s+)?(?:ri)?(?:letto|aperto|esaminato|analizzato|controllato|consultato|ispezionato)\b"
    r"|\b(?:I|I['’]ve|I have|we|we['’]ve)\s+(?:\w+\s+)?(?:read|opened|examined|analy[sz]ed|reviewed|inspected|checked)\b",
    re.IGNORECASE,
)
_DENIED_RE = re.compile(r"\b(?:non|senza|mai|evita\s+di|don['’]?t|do\s+not|did\s+not|didn['’]?t|haven['’]?t|never|without|not)\s+(?:\w+\s+)?$", re.IGNORECASE)
_READERS = frozenset({"read_file", "grep", "edit_file", "write_file"})
# A script or a command may read anything, and its text does not always say what.
_ANYTHING = frozenset({"run_python", "powershell", "run_tests", "git"})
_MAX_PROJECT_FILES = 5000


def names_in(text: str) -> list[str]:
    """The file names written in a text, each once, in their order."""
    return list(dict.fromkeys(m[0] for m in _NAME_RE.finditer(text)))


def _named(text: str, verb: re.Pattern[str]) -> Iterator[str]:
    """File names in the sentences where `verb` is said and not denied."""
    for sentence in _SENTENCE_RE.split(text):
        if any(not _DENIED_RE.search(sentence[: match.start()]) for match in verb.finditer(sentence)):
            yield from _NAME_RE.findall(sentence)


def opened(steps: Iterable[Any]) -> set[str] | None:
    """Names of the files these steps looked into or wrote; None when they may have looked into any."""
    names: set[str] = set()
    for step in steps:
        if step.status != "executed":
            continue
        if step.tool in _ANYTHING:
            return None
        if step.saved_file:
            names.add(re.split(r"[/\\]", step.saved_file)[-1].lower())
        if step.tool in _READERS:
            told = json.dumps(step.arguments, ensure_ascii=False) + (step.output if step.tool == "grep" else "")
            names.update(re.split(r"[/\\]", name)[-1].lower() for name in _NAME_RE.findall(told))
    return names


def unread(request: str, answer: str, steps: list[Any], earlier: set[str], messages: list[dict[str, Any]], workspace: Path) -> list[str]:
    """Project files that the person asked to read, or that the answer says it read, and that nobody opened."""
    now = opened(steps)
    if now is None:
        return []
    wanted = [name for name in _named(request, _ASKED_RE) if re.split(r"[/\\]", name)[-1].lower() not in now]
    wanted += [name for name in _named(answer, _CLAIMED_RE) if re.split(r"[/\\]", name)[-1].lower() not in now | earlier]
    if not wanted:
        return []
    files = {path.relative_to(workspace).as_posix().lower(): path for path in islice(project_files(workspace), _MAX_PROJECT_FILES)}
    found: dict[str, None] = {}
    sent = json.dumps(messages, ensure_ascii=False)
    for name in wanted:
        tail = name.replace("\\", "/").lower().removeprefix("./")
        path = next((path for rel, path in files.items() if rel == tail or rel.endswith(f"/{tail}")), None)
        if path is not None and not _already_sent(path, sent):
            found[path.relative_to(workspace).as_posix()] = None
    return list(found)


def _already_sent(path: Path, sent: str) -> bool:
    """True when the text of the file is in the messages, e.g. because the person attached it."""
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            line = max((text.strip() for text in islice(handle, 200)), key=len, default="")
    except OSError:
        return False
    return len(line) >= 25 and json.dumps(line, ensure_ascii=False)[1:-1] in sent
