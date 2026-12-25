"""The line to the model: it can be cut at any moment, it is tried again when it breaks, and its failures are explained."""

from __future__ import annotations

import json
import re
import socket
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from typing import Any, TypeVar

import httpx

from .watchdog import Pulse

T = TypeVar("T")

# The line broke, or the service is busy: the same request may work in a moment.
_BROKEN = (httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadError, httpx.WriteError, json.JSONDecodeError)
_BUSY = frozenset({408, 409, 425, 429, 500, 502, 503, 504, 529})
LONGEST_WAIT_S = 60.0


class Stopped(Exception):
    """The person stopped the request while it was waiting."""


def while_wanted(ask: Callable[[dict[str, Any]], T], cancelled: threading.Event | None, pulse: Pulse | None = None) -> T:
    """Run a request, and leave it as soon as `cancelled` is set, even while the other side says nothing, or when `pulse` finds it stuck.

    `ask` gets the httpx extensions to use. Hanging up tells the model to stop working on the answer.
    """
    if cancelled is None:
        return ask({})
    lines: list[socket.socket] = []
    found: list[T] = []
    failure: list[BaseException] = []
    done = threading.Event()

    def trace(event: str, info: dict[str, Any]) -> None:
        if event.endswith(("connect_tcp.complete", "start_tls.complete")):
            line = info["return_value"].get_extra_info("socket")
            if line is not None:
                lines.append(line)
                if cancelled.is_set():
                    hang_up()

    def hang_up() -> None:
        for line in list(lines):
            with suppress(OSError):
                line.shutdown(socket.SHUT_RDWR)

    def run() -> None:
        try:
            found.append(ask({"trace": trace}))
        except BaseException as exc:  # handed over to whoever is waiting
            failure.append(exc)
        finally:
            done.set()

    threading.Thread(target=run, name="prism-model", daemon=True).start()
    while not done.wait(0.1):
        if cancelled.is_set():
            hang_up()
            raise Stopped
        if pulse is not None:
            try:
                pulse.check()
            except Exception:
                hang_up()
                raise
    if failure:
        raise failure[0]
    return found[0]


def _pause(exc: Exception, attempt: int, busy_too: bool) -> float | None:
    """Seconds to wait before trying again. None when trying again is useless."""
    if isinstance(exc, httpx.HTTPStatusError):
        if not busy_too or exc.response.status_code not in _BUSY:
            return None
        with suppress(ValueError):
            return min(LONGEST_WAIT_S, max(0.0, float(exc.response.headers.get("retry-after", ""))))
        return float(2 ** attempt)
    return 1.0 * attempt if isinstance(exc, _BROKEN) else None


def persistent(ask: Callable[[], T], cancelled: threading.Event | None, *, attempts: int = 2, busy_too: bool = False) -> T:
    """Ask again when the line breaks. The person can stop it also while it waits."""
    for attempt in range(1, attempts + 1):
        try:
            return ask()
        except Exception as exc:
            pause = None if attempt == attempts or (cancelled and cancelled.is_set()) else _pause(exc, attempt, busy_too)
            if pause is None:
                raise
            if cancelled is None:
                time.sleep(pause)
            elif cancelled.wait(pause):
                raise
    raise AssertionError("unreachable")


def explain(exc: Exception) -> str:
    """What happened, for the person."""
    text = str(exc).strip()
    if re.search(r"out of memory|failed to allocate|insufficient memory|vk::OutOfDeviceMemory", text, re.IGNORECASE):
        return ("La memoria della scheda video è finita. Chiudi i programmi che la usano, oppure scegli una finestra di contesto "
                f"più piccola o un modello più leggero. ({text[:200]})")
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code in (401, 403):
            return f"Il servizio cloud ha rifiutato la chiave ({code}): controllala nelle Impostazioni."
        if code in _BUSY:
            return f"Il servizio cloud è occupato o ha un guasto ({code}). Ho riprovato più volte: scrivi «continua» tra qualche minuto."
        detail = ""
        with suppress(ValueError, httpx.ResponseNotRead):
            body = exc.response.json()
            error = body.get("error") if isinstance(body, dict) else None
            detail = str(error.get("message") if isinstance(error, dict) else error or "")[:300]
        return f"Il servizio cloud ha rifiutato la richiesta ({code}). {detail}".strip()
    if isinstance(exc, httpx.TimeoutException):
        return "Il modello non ha dato segni di vita per diversi minuti. Scrivi «continua» per riprovare."
    if isinstance(exc, httpx.ConnectError):
        return "Il modello non risponde: il suo motore si è chiuso o non è ancora acceso. Scrivi «continua» e riprendo da qui."
    if isinstance(exc, (httpx.TransportError, httpx.StreamError)):
        return "Il modello si è interrotto a metà della risposta. Scrivi «continua» e riprendo da qui."
    if isinstance(exc, json.JSONDecodeError):
        return "Il modello ha dato una risposta illeggibile. Scrivi «continua» per riprovare."
    return text or type(exc).__name__


def whole_text(text: str) -> str:
    """The text without halves of characters, which a model cut short may leave and nothing can save."""
    if not any("\ud800" <= ch <= "\udfff" for ch in text):
        return text
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def whole(value: Any) -> Any:
    if isinstance(value, str):
        return whole_text(value)
    if isinstance(value, dict):
        return {whole(key): whole(item) for key, item in value.items()}
    return [whole(item) for item in value] if isinstance(value, list) else value
