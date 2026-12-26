"""Notices when the model goes round in circles or stops answering: nobody has to sit and watch it.

The same rules for repetition are in `desktop/src/lib/repetition.ts`, for the chat without tools; both are tried on `repetition-cases.json`.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Iterable
from typing import Any

import httpx

PROSE, CODE = 600, 6_000  # characters of pure repetition that are too many, in words and in code or data
LONGEST_PIECE = 2_500
CHECK_EVERY = 160
MOST_LOOPS = 2  # times it is put back on track in one request

QUIET_WRITING = 60.0  # seconds without any sign of life: the model is stuck, not slow
QUIET_READING = 300.0  # reading a long request on a slow computer takes longer
ASLEEP = 5.0
ASK_AFTER, ASK_EVERY = 4.0, 4.0  # a slow model proves it is alive before anybody worries

SAME_FAILURE, SAME_FAILURE_LIMIT = 4, 8
SAME_FILE, SAME_FILE_LIMIT = 3, 6

_WANTS_REPETITION = re.compile(r"\b(?:ripet\w+|repeat\w*|\d+\s+(?:volte|times)|(?:cento|mille|dieci|venti|cinquanta)\s+volte)\b", re.IGNORECASE)


class Looping(Exception):
    """The model writes the same thing over and over. `kept` is what is worth keeping."""

    def __init__(self, kind: str, kept: str, tool: str = "", target: str = "") -> None:
        super().__init__("Il modello continuava a ripetersi. Scrivi «continua» per riprovare.")
        self.kind, self.kept, self.tool, self.target = kind, kept, tool, target


class Stuck(Exception):
    """The model is switched on but does nothing."""

    def __init__(self, seconds: float) -> None:
        super().__init__(f"Il modello si è bloccato: non dava più segni di vita da {seconds:.0f} secondi. Scrivi «continua» e riprendo da qui.")


def wants_repetition(request: str) -> bool:
    return bool(_WANTS_REPETITION.search(request))


def _same_piece(text: str, span: int) -> int | None:
    """Where the first copy ends, when the end of `text` is one piece repeated for at least `span` characters and three times."""
    if len(text) < span:
        return None
    mark = text[-24:]
    at = len(text) - 24
    for _ in range(40):
        at = text.rfind(mark, 0, at + 23)
        size = len(text) - 24 - at
        need = max(span, 3 * size)
        if at < 0 or size > LONGEST_PIECE or need > len(text):
            return None
        tail = text[-need:]
        if tail[size:] == tail[:-size]:
            start = len(text) - need
            while start > 0 and text[start - 1] == text[start - 1 + size]:
                start -= 1
            return start + size
    return None


def loop_start(text: str, *, code: bool = False) -> int | None:
    """How much of `text` to keep when its end only repeats itself. None when it goes on."""
    code = code or text.count("```") % 2 == 1
    found = _same_piece(text, CODE if code else PROSE)
    if code:
        return found
    if found is not None:
        while found < len(text) and text[found] in ".!?…;:,)»\"":  # the sentence that stays is whole
            found += 1
        return found
    # The same line with a counter that grows.
    window = max(0, len(text) - 2 * CODE)
    plain = re.sub(r"\d+", "0", text[window:])
    found = _same_piece(plain, CODE)
    if found is not None:
        shorter = 0
        for number in re.finditer(r"\d+", text[window:]):
            if number.start() - shorter >= found:
                break
            shorter += len(number.group()) - 1
        return window + found + shorter
    # A few sentences in changing order.
    window = max(0, len(text) - CODE)
    pieces = [piece.strip() for piece in re.split(r"[\n.!?]+", text[window:])]
    last = [piece for piece in pieces if len(piece) >= 15 and not piece.startswith("|")][-36:]
    if len(last) == 36 and len(set(last)) <= 5:
        return max(text.find(piece) + len(piece) for piece in set(last)) + 1
    return None


class Repetition:
    """Follows a text while it is written."""

    def __init__(self, *, code: bool = False) -> None:
        self.text, self._code, self._next = "", code, CHECK_EVERY

    def add(self, piece: str) -> str | None:
        """What is worth keeping, once the text only repeats itself."""
        self.text += piece
        if len(self.text) < self._next:
            return None
        self._next = len(self.text) + CHECK_EVERY
        keep = loop_start(self.text, code=self._code)
        return None if keep is None else self.text[:keep]


class Pulse:
    """The signs of life of a model while it answers. A long silence is checked with the engine before calling it stuck."""

    def __init__(self, endpoint: str = "", headers: dict[str, str] | None = None) -> None:
        self._url, self._headers = f"{endpoint}/slots" if endpoint else "", headers or {}
        self._heard = self._asked = self._checked = time.monotonic()
        self._writing = False
        self._work: Any = None
        self._asking = threading.Lock()

    def beat(self, *, writing: bool = False) -> None:
        self._heard = time.monotonic()
        self._writing = self._writing or writing

    @property
    def quiet(self) -> float:
        return time.monotonic() - self._heard

    def check(self) -> None:
        """Raises `Stuck` when the model has done nothing for too long. To be called several times a second."""
        now = time.monotonic()
        if now - self._checked > ASLEEP:
            self._heard = min(now, self._heard + now - self._checked)  # the computer was asleep, and the model with it
        self._checked = now
        quiet = self.quiet
        if quiet > (QUIET_WRITING if self._writing else QUIET_READING):
            raise Stuck(quiet)
        if self._url and quiet > ASK_AFTER and time.monotonic() - self._asked > ASK_EVERY and self._asking.acquire(blocking=False):
            self._asked = time.monotonic()
            threading.Thread(target=self._ask, name="prism-pulse", daemon=True).start()

    def _ask(self) -> None:
        """llama-server counts what it reads and writes, even when nothing is ready to be sent."""
        try:
            answer = httpx.get(self._url, headers=self._headers, timeout=20.0)
            slots = answer.json() if answer.is_success else None
            if not isinstance(slots, list):
                self._url = ""
                return
            work = [(slot.get("id"), slot.get("n_prompt_tokens_processed"), [step.get("n_decoded") for step in slot.get("next_token") or []])
                    for slot in slots if slot.get("is_processing")]
            if work and self._work is not None and work != self._work:
                self._heard = time.monotonic()
            self._work = work
        except (httpx.HTTPError, ValueError, AttributeError, TypeError):
            return  # no answer is no sign of life
        finally:
            self._asking.release()


def target_of(arguments: Any) -> str:
    """The file, command or address an action is about, also while the model is still writing it."""
    if isinstance(arguments, dict):
        found = next((str(arguments[key]) for key in ("path", "command", "url", "query", "pattern", "args", "target", "name") if arguments.get(key)), "")
    else:
        match = re.search(r'"(?:path|command|url|query|pattern|args|target|name)"\s*:\s*"((?:[^"\\]|\\.)*)"', str(arguments)[:600])
        try:
            found = json.loads(f'"{match.group(1)}"') if match else ""
        except ValueError:
            found = ""
    lines = found.strip().splitlines()
    return lines[0][:90] if lines else ""


def _failure(step: Any) -> str:
    """What went wrong, without what changes at every try. Empty when it went well."""
    if step.status == "executed" and (step.tool not in ("run_python", "run_tests", "powershell") or step.output.startswith("exit code 0")):
        return ""
    lines = [line.strip() for line in step.output.splitlines() if re.search(r"error|errore|exception|fail|assert", line, re.IGNORECASE)]
    lines = lines or step.output.strip().splitlines()[-1:]
    return "\n".join(re.sub(r"0x[0-9a-fA-F]+|\d+(?:\.\d+)?\s*m?s\b|\bline \d+|riga \d+", "·", line)[:200] for line in dict.fromkeys(lines[-12:]))


def going_round(steps: list[Any], versions: Iterable[tuple[str, str]]) -> tuple[int, str, str]:
    """How serious it is (0 no, 1 to say, 2 to stop), what keeps coming back, and in which words for the model."""
    failure = _failure(steps[-1]) if steps and steps[-1].status != "denied" else ""
    if failure:
        same = sum(1 for step in steps[-16:] if step.tool == steps[-1].tool and _failure(step) == failure)
        if same >= SAME_FAILURE:
            what = failure.splitlines()[-1]
            return (2 if same >= SAME_FAILURE_LIMIT else 1), f"lo stesso errore è tornato {same} volte: {what}", (
                f"Lo stesso errore è tornato {same} volte: «{what}». Quello che stai provando non lo risolve. Fermati, rileggi per intero il messaggio e il codice "
                "che lo provoca, scrivi in una riga la causa vera e prendi un'altra strada. Se manca qualcosa che solo l'utente può dare, chiedilo.")
    seen = list(versions)
    if seen:
        same = seen.count(seen[-1])
        if same >= SAME_FILE:
            path = seen[-1][0]
            return (2 if same >= SAME_FILE_LIMIT else 1), f"{path} tornava sempre com'era", (
                f"Hai riportato {path} allo stesso identico contenuto {same} volte: stai facendo e disfacendo la stessa modifica. "
                "Decidi qual è la versione giusta secondo la richiesta, lasciala e vai avanti da un'altra strada.")
    return 0, "", ""
