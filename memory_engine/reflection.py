"""Async Idle LLM Reflection Worker for Sistema D+.

Extracts implicit decisions, subtle contradictions/superseding, unspoken constraints,
and colloquial entity relationships by running compact background JSON reflection
against the ALREADY-LOADED local LLM runtime (llama-server / Strata / qwen4_fast / Ollama)
strictly during idle windows (ZERO user TTFT penalty, ZERO extra VRAM!).
"""

from __future__ import annotations

import json
import queue
import re
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable
from urllib.request import Request as UrlRequest, urlopen

from .extractor import (
    ExtractedConstraint,
    ExtractedDecision,
    ExtractedTriple,
    ExtractionResult,
    SLOT_RELATIONS,
    classify_entity_type,
    clean_entity_phrase,
    lookup_tech_slot,
    repair_and_parse_json,
)
from .types import ActiveTaskState

if TYPE_CHECKING:
    from .base import MemoryEngine

_REFLECTION_SYSTEM_PROMPT = (
    "You are an ultra-concise Memory Reflection Engine for a local AI assistant. "
    "Given the current [ACTIVE_TASK_STATE] and a recent conversation turn, extract ONLY NEW or CHANGED "
    "implicit facts that simple keyword rules might miss: indirect decisions, reversals/superseding "
    "(e.g. reverting to an earlier choice or dropping a tool), implicit constraints, and entity relations. "
    "Reply ONLY with a single compact valid JSON object matching this exact schema:\n"
    '{"goal": string|null, '
    '"decisions": [{"slot": string, "value": string, "replaces": string|null}], '
    '"constraints": [{"text": string, "action": "add"|"satisfy"|"revoke"}], '
    '"triples": [{"source": string, "relation": string, "target": string, "is_functional": boolean}]}\n'
    "Use canonical relation types like DEPENDS_ON, USES, CONNECTS_TO, RUNS_ON, MANAGES, SOLVES, BLOCKS, REPLACED_BY. "
    "If nothing new or implicit was stated, return {\"goal\": null, \"decisions\": [], \"constraints\": [], \"triples\": []}. "
    "Never invent facts not clearly implied by the turn."
)

_TRIVIAL_ACK_RE = re.compile(
    r"^(?:ok+|okay|si|sì|no|grazie|perfetto|bene|capito|chiaro|esatto|ottimo|grazie mille|thanks|got it|sure|cool|nice)[.!? ]*$",
    re.IGNORECASE,
)


@dataclass
class ReflectionStats:
    enabled: bool = False
    llm_endpoint: str = ""
    llm_model: str = ""
    queued: int = 0
    runs: int = 0
    skipped: int = 0
    facts_added: int = 0
    conflicts_resolved: int = 0
    triples_added: int = 0
    errors: int = 0
    last_latency_ms: float = 0.0
    last_error: str = ""
    recent_notes: list[str] = field(default_factory=list)


def _should_reflect(content: str, role: str) -> bool:
    """Filter out trivial acks and giant pure-code dumps to avoid wasting local GPU cycles."""
    clean = re.sub(r"```[\s\S]*?```", "", content).strip()
    if len(clean) < 22:
        return False
    if _TRIVIAL_ACK_RE.match(clean):
        return False
    # Prioritize user statements and concise assistant conclusions
    if role == "assistant" and len(clean) > 1200:
        return False
    return True


def parse_reflection_payload(parsed: dict[str, Any], evidence: str) -> ExtractionResult:
    """Convert repaired LLM JSON into a strictly validated ExtractionResult with hallucination guards."""
    res = ExtractionResult(importance=0.72)

    goal = parsed.get("goal")
    if isinstance(goal, str) and 8 <= len(goal.strip()) <= 220:
        res.goal_update = goal.strip()

    for raw_c in parsed.get("constraints") or []:
        if not isinstance(raw_c, dict):
            continue
        txt = str(raw_c.get("text") or "").strip()
        act = str(raw_c.get("action") or "add").strip().lower()
        if act not in ("add", "satisfy", "revoke"):
            act = "add"
        if 6 <= len(txt) <= 200:
            res.constraints.append(ExtractedConstraint(text=txt, action=act))  # type: ignore[arg-type]

    for raw_d in parsed.get("decisions") or []:
        if not isinstance(raw_d, dict):
            continue
        val_raw = clean_entity_phrase(str(raw_d.get("value") or ""))
        if not val_raw or len(val_raw) < 2 or len(val_raw) > 64:
            continue
        rep_raw = clean_entity_phrase(str(raw_d.get("replaces") or "")) if raw_d.get("replaces") else None
        if rep_raw and rep_raw.lower() == val_raw.lower():
            rep_raw = None

        tech = lookup_tech_slot(val_raw)
        rep_tech = lookup_tech_slot(rep_raw) if rep_raw else None
        raw_slot = str(raw_d.get("slot") or "").strip().lower()
        if tech:
            slot_key, disp_val = tech
        else:
            disp_val = val_raw
            slot_key = (
                raw_slot
                if raw_slot and (":" in raw_slot or len(raw_slot) >= 3)
                else (rep_tech[0] if rep_tech else f"domain:{re.sub(r'[^a-z0-9]+', '_', val_raw.lower())[:24]}")
            )
            if ":" not in slot_key:
                slot_key = f"domain:{slot_key}"
        disp_rep = rep_tech[1] if rep_tech else rep_raw
        pred = SLOT_RELATIONS.get(slot_key, f"USES_{slot_key.split(':', 1)[-1].upper()}")

        res.decisions.append(
            ExtractedDecision(
                fact_key=slot_key,
                subject="Project",
                predicate=pred,
                value=disp_val,
                replaces_value=disp_rep,
                confidence=0.86,
                evidence=f"[LLM Reflection] {evidence[:180]}",
            )
        )
        res.triples.append(
            ExtractedTriple(
                source="Project",
                source_type="Goal",
                relation=pred,
                target=disp_val,
                target_type="Tech" if tech else classify_entity_type(disp_val),
                is_functional=True,
                replaces_target=disp_rep,
                confidence=0.86,
                evidence=f"[LLM Reflection] {evidence[:180]}",
            )
        )
        if disp_rep:
            res.triples.append(
                ExtractedTriple(
                    source=disp_rep,
                    source_type="Tech" if rep_tech else classify_entity_type(disp_rep),
                    relation="REPLACED_BY",
                    target=disp_val,
                    target_type="Tech" if tech else classify_entity_type(disp_val),
                    is_functional=True,
                    confidence=0.86,
                    evidence=f"[LLM Reflection] {evidence[:180]}",
                )
            )

    for raw_t in parsed.get("triples") or []:
        if not isinstance(raw_t, dict):
            continue
        src = clean_entity_phrase(str(raw_t.get("source") or ""))
        tgt = clean_entity_phrase(str(raw_t.get("target") or ""))
        rel = re.sub(r"[^A-Z0-9_]", "_", str(raw_t.get("relation") or "").upper()).strip("_")
        if not src or not tgt or not rel or src.lower() == tgt.lower():
            continue
        if len(src) > 64 or len(tgt) > 64:
            continue
        res.triples.append(
            ExtractedTriple(
                source=src,
                source_type=classify_entity_type(src),
                relation=rel,
                target=tgt,
                target_type=classify_entity_type(tgt),
                is_functional=bool(raw_t.get("is_functional", False)),
                confidence=0.82,
                evidence=f"[LLM Reflection] {evidence[:180]}",
            )
        )

    return res


class IdleReflectionWorker:
    """Runs background LLM reflection strictly when the local LLM runtime is idle."""

    def __init__(
        self,
        *,
        idle_delay_s: float = 1.5,
        timeout_s: float = 20.0,
        llm_caller: Callable[[str, str], str] | None = None,
    ) -> None:
        self.idle_delay_s = max(0.0, idle_delay_s)
        self.timeout_s = timeout_s
        self._custom_caller = llm_caller
        self._endpoint: str = ""
        self._model: str = "prism-local"
        self._token: str = ""
        self._llm_busy = False
        self._last_activity = 0.0
        self._lock = threading.RLock()
        self._queue: queue.Queue[tuple[MemoryEngine, int, str, str] | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self.stats = ReflectionStats()

    def configure_llm(self, endpoint_url: str, model_id: str = "prism-local", bearer_token: str = "") -> None:
        with self._lock:
            self._endpoint = endpoint_url.rstrip("/")
            self._model = model_id.strip() or "prism-local"
            self._token = bearer_token
            self.stats.enabled = bool(self._endpoint or self._custom_caller)
            self.stats.llm_endpoint = self._endpoint
            self.stats.llm_model = self._model

    def set_llm_busy(self, busy: bool) -> None:
        with self._lock:
            self._llm_busy = busy
            self._last_activity = time.monotonic()

    def is_configured(self) -> bool:
        with self._lock:
            return bool(self._endpoint or self._custom_caller)

    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._loop, name="prism-idle-reflection", daemon=True)
            self._thread.start()

    def enqueue(self, engine: MemoryEngine, turn_id: int, role: str, content: str) -> bool:
        if not self.is_configured():
            return False
        if not _should_reflect(content, role):
            with self._lock:
                self.stats.skipped += 1
            return False
        self._ensure_thread()
        with self._lock:
            self._last_activity = time.monotonic()
            self.stats.queued += 1
        self._queue.put((engine, turn_id, role, content))
        return True

    def _call_llm(self, system_prompt: str, user_prompt: str) -> str:
        if self._custom_caller is not None:
            return self._custom_caller(system_prompt, user_prompt)
        with self._lock:
            endpoint = self._endpoint
            model = self._model
            token = self._token
        if not endpoint:
            raise RuntimeError("reflection_llm_not_configured")
        url = f"{endpoint}/v1/chat/completions" if not endpoint.endswith("/v1") else f"{endpoint}/chat/completions"
        payload = json.dumps({
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.0,
            "max_tokens": 320,
            "stream": False,
        }).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = UrlRequest(url, data=payload, headers=headers, method="POST")
        with urlopen(req, timeout=self.timeout_s) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        return str(body["choices"][0]["message"]["content"])

    def reflect_turn_sync(self, engine: MemoryEngine, turn_id: int, role: str, content: str) -> dict[str, Any]:
        """Run one reflection pass immediately and merge verified implicit facts into engine stores."""
        t0 = time.perf_counter()
        if not self.is_configured():
            return {"ran": False, "reason": "not_configured"}
        if not _should_reflect(content, role):
            with self._lock:
                self.stats.skipped += 1
            return {"ran": False, "reason": "skipped_trivial"}

        task_state: ActiveTaskState = engine.get_task_state()
        # Include recent superseded decisions so LLM can resolve "torniamo a quello di prima"!
        history_dec = [
            f"- {d.key}: {d.value} (superseded at T{d.turn_id})"
            for d in task_state.decisions
            if d.status == "superseded"
        ][-6:]
        hist_block = ("\n[SUPERSEDED_HISTORY]\n" + "\n".join(history_dec) + "\n[/SUPERSEDED_HISTORY]\n") if history_dec else ""
        prose_only = re.sub(r"```[\s\S]*?```", "[code omitted]", content).strip()[:1400]
        user_prompt = (
            f"{task_state.render_canonical()}{hist_block}\n"
            f"[NEW_TURN T{turn_id} role={role}]\n{prose_only}\n[/NEW_TURN]"
        )

        try:
            raw_reply = self._call_llm(_REFLECTION_SYSTEM_PROMPT, user_prompt)
            parsed = repair_and_parse_json(raw_reply)
            if not parsed:
                raise ValueError("unparseable_reflection_json")
            ext = parse_reflection_payload(parsed, prose_only)
            applied = engine.apply_reflection_extraction(turn_id, role, ext)
            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            with self._lock:
                self.stats.runs += 1
                self.stats.facts_added += applied["facts_added"]
                self.stats.conflicts_resolved += applied["conflicts_resolved"]
                self.stats.triples_added += applied["triples_added"]
                self.stats.last_latency_ms = elapsed
                note = f"T{turn_id}: +{applied['facts_added']} facts, +{applied['triples_added']} triples, {applied['conflicts_resolved']} superseded ({elapsed}ms)"
                self.stats.recent_notes = (self.stats.recent_notes + [note])[-12:]
            return {"ran": True, "latency_ms": elapsed, **applied}
        except Exception as exc:
            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            with self._lock:
                self.stats.errors += 1
                self.stats.last_error = str(exc)[:180]
                self.stats.last_latency_ms = elapsed
            return {"ran": False, "error": str(exc), "latency_ms": elapsed}

    def _loop(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                self._queue.task_done()
                return
            engine, turn_id, role, content = item
            try:
                # Wait patiently until local LLM is idle (never steal GPU during user streaming!)
                wait_deadline = time.monotonic() + 30.0
                while time.monotonic() < wait_deadline:
                    with self._lock:
                        busy = self._llm_busy
                        since = time.monotonic() - self._last_activity
                    if not busy and since >= self.idle_delay_s:
                        break
                    time.sleep(0.1)
                self.reflect_turn_sync(engine, turn_id, role, content)
            finally:
                self._queue.task_done()

    def flush(self, timeout_s: float = 30.0) -> None:
        deadline = time.perf_counter() + timeout_s
        while not self._queue.empty() and time.perf_counter() < deadline:
            time.sleep(0.02)
        if self._thread is not None and self._thread.is_alive():
            self._queue.join()

    def shutdown(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            self._queue.put(None)
            self._thread.join(timeout=3.0)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self.stats.enabled,
                "llm_endpoint": self.stats.llm_endpoint,
                "llm_model": self.stats.llm_model,
                "llm_busy": self._llm_busy,
                "pending_queue": self._queue.qsize(),
                "runs": self.stats.runs,
                "skipped": self.stats.skipped,
                "facts_added": self.stats.facts_added,
                "conflicts_resolved": self.stats.conflicts_resolved,
                "triples_added": self.stats.triples_added,
                "errors": self.stats.errors,
                "last_latency_ms": self.stats.last_latency_ms,
                "last_error": self.stats.last_error,
                "recent_notes": list(self.stats.recent_notes),
            }
