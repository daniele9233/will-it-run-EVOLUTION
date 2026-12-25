"""Long tasks: a full memory is summarised and the work goes on; a cut answer is continued, never passed off as finished."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_agent_tools_and_reasoning import _answer, _call, _orchestrator, _scripted, _turn, ws  # noqa: F401

from prism_core.agent import AgentOrchestrator
from prism_core.cloud import CloudVault

CTX = 40_000


def _cut(text: str, **usage: int) -> dict[str, Any]:
    return {**_answer(text), "finish_reason": "length", **usage}


def _long(orch: AgentOrchestrator, ws: Path, request: str = "Lavora sul progetto", ctx: int = CTX, **kwargs: Any) -> Any:
    messages = kwargs.pop("messages", [{"role": "system", "content": "Regole"}, {"role": "user", "content": request}])
    return orch.start_turn(
        session_id="s", project_key="p", messages=messages, workspace=str(ws),
        model_spec={"endpoint": "http://127.0.0.1:1", "ctx_size": ctx, "max_tokens": 8192}, **kwargs,
    )


def _is_summary(messages: list[dict[str, Any]]) -> bool:
    return messages[-1]["role"] == "user" and "riassunto" in str(messages[-1]["content"]).lower() and "Non chiamare strumenti" in str(messages[-1]["content"])


def _well_formed(messages: list[dict[str, Any]]) -> None:
    """Every tool result follows the reply that asked for it, and nobody speaks twice in a row."""
    waiting: list[str] = []
    for before, msg in zip([{}, *messages], messages):
        if msg["role"] == "tool":
            assert msg["tool_call_id"] in waiting, "risultato senza chiamata"
            waiting.remove(msg["tool_call_id"])
            continue
        assert not waiting, "chiamata senza risultato"
        assert msg["role"] != before.get("role") or msg["role"] == "system"
        waiting = [call["id"] for call in msg.get("tool_calls") or []]
    assert not waiting


class _Model:
    """A model with a real memory limit: it counts what it is sent and cuts its reply when there is no room left."""

    def __init__(self, ctx: int, replies: Any, summary: Any = "RIASSUNTO: letti i file, trovato il bug in f3") -> None:
        self.ctx, self.replies, self.summary = ctx, replies, summary
        self.n = 0
        self.sent: list[list[dict[str, Any]]] = []
        self.summaries: list[list[dict[str, Any]]] = []
        self.peak = 0

    def __call__(self, _orch: Any, _spec: dict[str, Any], messages: list[dict[str, Any]], tools: Any) -> dict[str, Any]:
        used = len(json.dumps([messages, tools], ensure_ascii=False)) // 4
        self.peak = max(self.peak, used)
        if _is_summary(messages):
            self.summaries.append([dict(m) for m in messages])
            if isinstance(self.summary, Exception):
                raise self.summary
            return {**_answer(self.summary), "finish_reason": "stop", "prompt_tokens": used, "completion_tokens": 50}
        self.n += 1
        self.sent.append([dict(m) for m in messages])
        if used >= self.ctx - 5:
            return _cut("Il selettore mostra un", prompt_tokens=self.ctx - 5, completion_tokens=5, max_tokens=512)
        reply = self.replies(self.n, messages)
        return {"finish_reason": "stop", "prompt_tokens": used, "completion_tokens": 60, **reply}


def _reads(ws: Path, count: int) -> Any:
    for i in range(1, count + 1):
        (ws / f"f{i}.txt").write_text(f"contenuto {i} " + "parola " * 1500, encoding="utf-8")
    return lambda n, _m: _call("read_file", {"path": f"f{n}.txt"}, f"c{n}") if n <= count else _answer("Ho letto tutto: fatto.")


# --- Full memory ---


def test_a_task_longer_than_the_memory_is_summarised_and_finished(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model = _Model(CTX, _reads(ws, 30))  # about 75,000 tokens of files in a 40,000 token memory
    monkeypatch.setattr(AgentOrchestrator, "_call_llm", lambda *a: model(*a))
    done = _long(_orchestrator(tmp_path), ws, "Leggi tutti i file e trova il bug")
    assert done.status == "completed" and done.answer == "Ho letto tutto: fatto."
    assert model.n == 31 and len(model.summaries) >= 1
    assert model.peak < CTX, "la memoria non deve mai riempirsi del tutto"
    assert sum(s.tool == "read_file" for s in done.steps) == 30
    for messages in [*model.sent, *model.summaries]:
        _well_formed(messages)
    after = next(m for m in model.sent if any("RIASSUNTO: letti i file" in str(x["content"]) for x in m))
    assert after[0]["role"] == "system" and after[0] == model.sent[0][0]  # same start: the runtime's cache stays valid
    assert after[1] == {"role": "user", "content": "Leggi tutti i file e trova il bug"}
    assert "contenuto 1 " not in json.dumps(after), "il vecchio testo deve lasciare spazio"
    assert after[-1]["role"] == "tool" and "parola" in after[-1]["content"], "l'ultimo risultato resta per intero"


def test_the_summary_carries_prisms_own_record_of_the_work(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    read = _reads(ws, 30)
    model = _Model(CTX, lambda n, m: _call("write_file", {"path": "note.md", "content": "appunti"}, "w") if n == 1 else read(n - 1, m), summary="Ho lavorato.")
    monkeypatch.setattr(AgentOrchestrator, "_call_llm", lambda *a: model(*a))
    done = _long(_orchestrator(tmp_path), ws)
    text = next(str(x["content"]) for x in model.sent[-1] if x["role"] == "assistant" and "Ho lavorato." in str(x["content"]))
    assert "note.md" in text and "f1.txt" in text and "f5.txt" in text
    assert any(s.tool == "context_summary" and s.status == "executed" for s in done.steps), "la persona deve vedere che è successo"


def test_the_record_repeats_the_file_names_of_the_request(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model = _Model(CTX, _reads(ws, 30), summary="RIASSUNTO: scrivere documentation.pdf")
    monkeypatch.setattr(AgentOrchestrator, "_call_llm", lambda *a: model(*a))
    done = _long(_orchestrator(tmp_path), ws, "Leggi i file e salva tutto come documentazione.pdf")
    record = next(s.output for s in done.steps if s.tool == "context_summary").split("Registro di Prism:")[1]
    assert "documentazione.pdf" in record and "documentation.pdf" not in record


@pytest.mark.parametrize("summary", [RuntimeError("runtime spento"), "", "<think>solo pensieri"])
def test_without_a_summary_from_the_model_the_work_still_goes_on(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, summary: Any) -> None:
    model = _Model(CTX, _reads(ws, 30), summary=summary)
    monkeypatch.setattr(AgentOrchestrator, "_call_llm", lambda *a: model(*a))
    done = _long(_orchestrator(tmp_path), ws)
    assert done.answer == "Ho letto tutto: fatto." and model.peak < CTX
    assert "f1.txt" in json.dumps(model.sent[-1]) and "contenuto 1 " in json.dumps(model.sent[-1])  # what was read, and how it began


def test_reading_a_file_again_after_the_summary_is_not_refused(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    read = _reads(ws, 20)
    model = _Model(CTX, lambda n, m: _call("read_file", {"path": "f1.txt"}, "again") if n == 21 else _answer("ok") if n == 22 else read(n, m))
    monkeypatch.setattr(AgentOrchestrator, "_call_llm", lambda *a: model(*a))
    _long(_orchestrator(tmp_path), ws)
    assert "contenuto 1 " in model.sent[-1][-1]["content"]


def test_a_long_earlier_conversation_is_summarised_too(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    past = [{"role": role, "content": f"{role} {i} " + "parola " * 2500} for i in range(9) for role in ("user", "assistant")]
    model = _Model(CTX, _reads(ws, 3), summary="La porta è 8431")
    monkeypatch.setattr(AgentOrchestrator, "_call_llm", lambda *a: model(*a))
    done = _long(_orchestrator(tmp_path), ws, messages=[{"role": "system", "content": "Regole"}, *past, {"role": "user", "content": "E adesso leggi i file"}])
    assert done.answer == "Ho letto tutto: fatto." and model.peak < CTX
    assert "La porta è 8431" in json.dumps(model.sent[0], ensure_ascii=False)
    assert model.sent[0][-1] == {"role": "user", "content": "E adesso leggi i file"}
    _well_formed(model.sent[0])


def test_a_short_task_is_never_summarised(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model = _Model(CTX, _reads(ws, 5))
    monkeypatch.setattr(AgentOrchestrator, "_call_llm", lambda *a: model(*a))
    assert _long(_orchestrator(tmp_path), ws).answer == "Ho letto tutto: fatto."
    assert not model.summaries


def test_a_runtime_with_less_memory_than_declared_is_understood(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The reply cut far below its own limit means the memory is full, whatever size was declared."""
    model = _Model(CTX, _reads(ws, 30))
    monkeypatch.setattr(AgentOrchestrator, "_call_llm", lambda *a: model(*a))
    done = _long(_orchestrator(tmp_path), ws, ctx=131_072)
    assert done.answer == "Ho letto tutto: fatto." and model.summaries


@pytest.mark.parametrize(("ctx", "declared"), [(0, 30_000), (131_072, 30_000), (131_072, 60_000)])  # the last one counts twice the tokens Prism guesses
def test_a_runtime_that_refuses_a_full_memory_gets_a_summary(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, ctx: int, declared: int) -> None:
    sizes: list[int] = []
    read = _reads(ws, 30)
    state = {"n": 0}

    def post(_url: str, *, json: dict[str, Any], **_k: Any) -> httpx.Response:  # noqa: A002
        size = len(str(json["messages"])) // 4
        if size > 30_000:
            state["refused"] = 1
            return httpx.Response(400, json={"error": {"message": f"request ({declared + 1} tokens) exceeds the available context size ({declared} tokens)", "type": "exceed_context_size_error"}})
        if _is_summary(json["messages"]):
            message, tokens = {"content": "RIASSUNTO"}, 10
        else:
            assert json.get("tools"), "gli strumenti servono per continuare il lavoro"
            assert not state.get("refused") or "RIASSUNTO" in str(json["messages"]), "il lavoro vecchio va riassunto, non buttato"
            state["n"] += 1
            sizes.append(size)
            message, tokens = read(state["n"], None), 10
        return httpx.Response(200, json={"choices": [{"message": message, "finish_reason": "stop"}], "usage": {"prompt_tokens": size, "completion_tokens": tokens}})

    monkeypatch.setattr(httpx, "post", post)
    done = _long(_orchestrator(tmp_path), ws, ctx=ctx)
    assert done.status == "completed" and done.answer == "Ho letto tutto: fatto."
    assert state["n"] == 31


def test_one_huge_result_is_shortened_not_fatal(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for i in range(8):
        (ws / f"g{i}.txt").write_text(f"inizio{i} " + "parola " * 1600 + f" fine{i}", encoding="utf-8")
    many = {"content": "", "tool_calls": [{"id": f"k{i}", "function": {"name": "read_file", "arguments": json.dumps({"path": f"g{i}.txt"})}} for i in range(8)]}
    model = _Model(16_000, lambda n, _m: many if n == 1 else _answer("fatto"))
    monkeypatch.setattr(AgentOrchestrator, "_call_llm", lambda *a: model(*a))
    done = _long(_orchestrator(tmp_path), ws, ctx=16_000)
    assert done.answer == "fatto"
    last = json.dumps(model.sent[-1])
    assert all(f"inizio{i}" in last and f"fine{i}" in last for i in range(8)) and "read_file" in last
    _well_formed(model.sent[-1])


def test_the_reply_length_uses_the_real_count_not_a_guess(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[int] = []

    def post(_url: str, *, json: dict[str, Any], **_k: Any) -> httpx.Response:  # noqa: A002
        asked.append(json["max_tokens"])
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}], "usage": {}})

    monkeypatch.setattr(httpx, "post", post)
    text = [{"role": "user", "content": "x" * 300_000}]  # looks like 100,000 tokens, the runtime counted 70,000
    spec = {"endpoint": "http://127.0.0.1:1", "ctx_size": 100_000, "max_tokens": 8192}
    _orchestrator(tmp_path)._call_llm({**spec, "_used_tokens": 70_000}, text, None)
    _orchestrator(tmp_path)._call_llm(spec, text, None)
    assert asked == [8192, 512]


def test_stopping_during_the_summary_stops_the_work(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    orch = _orchestrator(tmp_path)
    model = _Model(CTX, _reads(ws, 30))

    def call(*args: Any) -> dict[str, Any]:
        if _is_summary(args[2]):
            assert orch.cancel("r1")
        return model(*args)

    monkeypatch.setattr(AgentOrchestrator, "_call_llm", call)
    done = _long(orch, ws, progress_id="r1")
    assert done.status == "cancelled" and len(model.summaries) == 1


# --- Cut answers ---


def test_a_cut_answer_is_continued_and_joined(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[dict[str, Any]]] = []

    def reply(n: int, messages: list[dict[str, Any]]) -> dict[str, Any]:
        seen.append([dict(m) for m in messages])
        return [_cut("# Titolo\n\nPrima riga.\nSeconda riga interrot"), _cut("Seconda riga intera.\n\n## Due\nTerza ri"), _answer("Terza riga.\nFine.")][n - 1]

    _scripted(monkeypatch, reply)
    done = _turn(_orchestrator(tmp_path), ws)
    assert done.status == "completed"
    assert done.answer == "# Titolo\n\nPrima riga.\nSeconda riga intera.\n\n## Due\nTerza riga.\nFine."
    assert seen[1][-2] == {"role": "assistant", "content": "# Titolo\n\nPrima riga.\n"}
    assert "Prima riga." in seen[1][-1]["content"]
    _well_formed(seen[2])


def test_half_a_sentence_is_never_the_answer(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    replies = [_cut("Il selettore mostra un"), _answer("Il volo costa 143 €.")]
    _scripted(monkeypatch, lambda n, _m: replies[n - 1])
    assert _turn(_orchestrator(tmp_path), ws).answer == "Il volo costa 143 €."


@pytest.mark.parametrize(("second", "expected"), [
    ("riga due\nriga tre", "riga uno\nriga due\nriga tre"),  # the last line said again
    ("Continuo da dove mi ero interrotto:\n\nriga tre", "riga uno\nriga due\nriga tre"),
    ("riga uno\nriga due\nriga tre", "riga uno\nriga due\nriga tre"),  # everything said again
])
def test_repeated_lines_are_not_doubled(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, second: str, expected: str) -> None:
    replies = [_cut("riga uno\nriga due\nriga tr"), _answer(second)]
    _scripted(monkeypatch, lambda n, _m: replies[n - 1])
    assert _turn(_orchestrator(tmp_path), ws).answer == expected


def test_code_cut_in_the_middle_stays_one_block(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    replies = [_cut("Ecco:\n```python\na = 1\nb = "), _answer("```python\nb = 2\n```\nFatto.")]
    _scripted(monkeypatch, lambda n, _m: replies[n - 1])
    assert _turn(_orchestrator(tmp_path), ws).answer == "Ecco:\n```python\na = 1\nb = 2\n```\nFatto."


def test_an_answer_that_starts_over_replaces_the_first_half(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    replies = [_cut("# Guida\nIntro lunga.\nAltro te"), _answer("# Guida\nIntro breve.\nFine.")]
    _scripted(monkeypatch, lambda n, _m: replies[n - 1])
    assert _turn(_orchestrator(tmp_path), ws).answer == "# Guida\nIntro breve.\nFine."


def test_text_before_a_tool_call_is_not_glued_to_the_answer(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    replies = [_cut("Sto guardando.\nOra leg"), _call("list_dir", {}), _answer("Il progetto è vuoto.")]
    _scripted(monkeypatch, lambda n, _m: replies[n - 1])
    assert _turn(_orchestrator(tmp_path), ws).answer == "Il progetto è vuoto."


@pytest.mark.parametrize("text", ["", "mezza fra", "# Sempre\nuguale\nda ca"])
def test_a_model_that_never_finishes_is_stopped_and_reported(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    calls = []
    _scripted(monkeypatch, lambda n, _m: calls.append(n) or _cut(text))
    done = _turn(_orchestrator(tmp_path), ws)
    assert len(calls) <= 6
    assert "incompleta" in done.answer and "continua" in done.answer


def test_an_incomplete_answer_can_be_continued_later(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    orch = _orchestrator(tmp_path)
    parts = [_cut("# Guida\nUno.\nDu"), *[_cut("")] * 3, _answer("Due.\nFine.")]
    seen: list[list[dict[str, Any]]] = []

    def reply(n: int, messages: list[dict[str, Any]]) -> dict[str, Any]:
        seen.append([dict(m) for m in messages])
        return parts[n - 1]

    _scripted(monkeypatch, reply)
    first = _turn(orch, ws)
    assert first.answer.startswith("# Guida\nUno.") and "incompleta" in first.answer
    again = orch.start_turn(session_id="s", project_key="p", messages=[{"role": "user", "content": "continua"}], workspace=str(ws), model_spec={"endpoint": "http://127.0.0.1:1"})
    assert again.answer == "# Guida\nUno.\nDue.\nFine."
    _well_formed(seen[-1])


@pytest.mark.parametrize(("provider", "body"), [
    ("claude", {"content": [{"type": "text", "text": "metà"}], "stop_reason": "max_tokens", "usage": {}}),
    ("openai", {"choices": [{"message": {"content": "metà"}, "finish_reason": "length"}], "usage": {}}),
])
def test_cloud_models_also_say_when_a_reply_was_cut(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, provider: str, body: dict[str, Any]) -> None:
    vault = CloudVault(secrets_dir=tmp_path / "secrets")
    monkeypatch.setattr(vault, "load_key", lambda _provider: "k")
    monkeypatch.setattr(httpx.Client, "post", lambda _client, url, **_k: httpx.Response(200, json=body, request=httpx.Request("POST", url)))
    reply = vault.chat_completion(provider=provider, model_id="m", messages=[{"role": "user", "content": "ciao"}], tools=None)
    assert reply["content"] == "metà" and reply["finish_reason"] == "length"
