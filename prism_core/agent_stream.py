"""Read an OpenAI-compatible local completion with native decode measurements."""

from __future__ import annotations

import json
import math
import time
from typing import Any, Callable

import httpx

from .watchdog import Looping, Pulse, Repetition, target_of


def completion_error(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        body = {}
    error = body.get("error", {}) if isinstance(body, dict) else {}
    message = error.get("message") if isinstance(error, dict) else error
    if not isinstance(message, str) or not message.strip():
        message = body.get("message") if isinstance(body, dict) else None
    detail = " ".join(message.split())[:600] if isinstance(message, str) else ""
    return f"Runtime locale HTTP {response.status_code}" + (f" · {detail}" if detail else "")


def read_completion(
    response: httpx.Response,
    report: Callable[[dict[str, Any]], None],
    cancelled: Callable[[], bool],
    pulse: Pulse | None = None,
    *,
    patient: bool = False,
) -> dict[str, Any]:
    """The whole answer, told to `report` while it arrives. `patient`: the person asked for repetition."""
    if "text/event-stream" not in response.headers.get("content-type", ""):
        response.read()
        return response.json()

    text: list[str] = []
    reasoning: list[str] = []
    calls: dict[int, dict[str, Any]] = {}
    usage: dict[str, Any] = {}
    timings: dict[str, Any] = {}
    first_token: float | None = None
    last_report = 0.0
    rate: float | None = None
    finish_reason: str | None = None
    ended = False
    stage, read = "reading", None
    written, thought, prepared = Repetition(code=patient), Repetition(), Repetition(code=True)
    for line in response.iter_lines():
        if cancelled():
            return {}
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            ended = True
            break
        event = json.loads(data)
        if event.get("error"):
            raise RuntimeError(str(event["error"]))
        usage.update(event.get("usage") or {})
        timings.update(event.get("timings") or {})
        choice0 = (event.get("choices") or [{}])[0]
        if choice0.get("finish_reason"):
            finish_reason = str(choice0["finish_reason"])
        delta = choice0.get("delta") or {}
        before = stage
        if progress := event.get("prompt_progress"):
            cached = float(progress.get("cache") or 0)
            read = max(0.0, min(1.0, (float(progress.get("processed") or 0) - cached) / max(1.0, float(progress.get("total") or 0) - cached)))
        if delta.get("reasoning_content"):
            stage = "thinking"
            reasoning.append(str(delta["reasoning_content"]))
            if thought.add(reasoning[-1]) is not None:
                raise Looping("thinking", "")
        if delta.get("content"):
            stage = "writing"
            text.append(str(delta["content"]))
            if (kept := written.add(text[-1])) is not None:
                raise Looping("text", kept)
        if delta.get("tool_calls"):
            stage = "calling"
        if pulse is not None:
            pulse.beat(writing=stage != "reading")
        now = time.perf_counter()
        if delta and any(delta.get(key) for key in ("content", "reasoning_content", "tool_calls")):
            first_token = first_token or now
        for item in delta.get("tool_calls") or []:
            if item.get("index", 0) not in calls:
                prepared = Repetition(code=True)
            call = calls.setdefault(item.get("index", 0), {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
            if item.get("id"):
                call["id"] = item["id"]
            for key in ("name", "arguments"):
                call["function"][key] += (item.get("function") or {}).get(key) or ""
            if not patient and prepared.add((item.get("function") or {}).get("arguments") or "") is not None:
                raise Looping("tool", "".join(text), call["function"]["name"], target_of(call["function"]["arguments"]))
        count = int(usage.get("completion_tokens") or timings.get("predicted_n") or 0)
        elapsed = now - first_token if first_token is not None else 0
        measured = timings.get("predicted_per_second") or timings.get("decode_tokens_per_second")
        if isinstance(measured, (int, float)) and math.isfinite(measured) and measured > 0:
            rate = float(measured)
        elif count > 1 and elapsed >= .05:
            rate = (count - 1) / elapsed
        if now - last_report >= .15 or stage != before or event.get("usage"):
            report({
                "stage": stage, "read": read,
                "target": target_of(call["function"]["arguments"]) if (call := next(reversed(calls.values()), None)) else "",
                "text": "".join(text)[-4800:], "tokens": count or None, "decode": rate,
                "tool": next((call["function"]["name"] for call in reversed(calls.values()) if call["function"]["name"]), None),
            })
            last_report = now
    if not ended and finish_reason is None and not cancelled():
        raise httpx.RemoteProtocolError("the answer ended before its end")
    if not usage.get("completion_tokens") and timings.get("predicted_n"):
        usage["completion_tokens"] = timings["predicted_n"]
    if not usage.get("prompt_tokens") and timings.get("prompt_n"):
        usage["prompt_tokens"] = timings["prompt_n"]
    report({"text": "".join(text)[-4800:], "tokens": usage.get("completion_tokens"), "decode": rate, "tool": None})
    return {
        "choices": [{
            "message": {"content": "".join(text), "reasoning_content": "".join(reasoning), "tool_calls": list(calls.values())},
            "finish_reason": finish_reason,
        }],
        "usage": usage,
        "timings": timings,
        "decode_tps": rate,
    }
