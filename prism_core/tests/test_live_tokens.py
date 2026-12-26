"""The Home and LLM pages show the real tokens also when the agent answers."""

from __future__ import annotations

import json
import math
from typing import Any

import httpx
import pytest

from prism_core.agent_runs import _Progress
from prism_core.agent_stream import read_completion, token_event


def _stream(*events: dict[str, Any]) -> httpx.Response:
    lines = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=lines.encode())


def _token(text: str, chances: dict[str, float], key: str = "content") -> dict[str, Any]:
    tops = [{"id": n, "token": word, "logprob": math.log(chance)} for n, (word, chance) in enumerate(chances.items())]
    return {"choices": [{"delta": {key: text}, "logprobs": {"content": [{**tops[0], "top_logprobs": tops}]}}]}


def test_each_token_comes_with_its_real_chances() -> None:
    progress = _Progress()
    read_completion(_stream(
        _token("Penso", {"Penso": 0.9}, "reasoning_content"), _token("Ciao", {"Ciao": 0.75, "Salve": 0.25}),
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"name": "grep", "arguments": "{}"}}]}, "finish_reason": "tool_calls"}]},
    ), progress.update, lambda: False, trace=progress.token)
    seen = progress.snapshot(0)
    assert seen["traced"] == 2 and [(e["text"], e["reasoning"]) for e in seen["trace"]] == [("Penso", True), ("Ciao", False)]
    second = seen["trace"][1]
    assert second["prob"] == pytest.approx(0.75) and [c["text"] for c in second["candidates"]] == ["Ciao", "Salve"]
    assert second["entropy"] == pytest.approx(-(0.75 * math.log(0.75) + 0.25 * math.log(0.25)) / math.log(4))


def test_only_the_new_ones_are_sent() -> None:
    progress = _Progress()
    for n in range(500):
        progress.token({"n": n})
    assert progress.snapshot(498)["trace"] == [{"n": 498}, {"n": 499}] and progress.snapshot(500)["trace"] == []
    assert len(progress.snapshot(0)["trace"]) == 400 and "trace" not in progress.snapshot()


def test_a_runtime_that_gives_no_chances_still_shows_the_words() -> None:
    event = token_event({"delta": {"content": "Ciao"}}, "Ciao", False)
    assert event["text"] == "Ciao" and event["candidates"][0]["text"] == "Ciao" and event["id"] == token_event({}, "Ciao", False)["id"]


def test_the_wait_for_the_first_word_is_measured() -> None:
    result = read_completion(_stream({"choices": [{"delta": {"content": "Ciao"}, "finish_reason": "stop"}]}), lambda _v: None, lambda: False, asked_at=0.0)
    assert result["ttft_ms"] > 0
