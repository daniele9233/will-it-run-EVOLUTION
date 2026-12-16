"""Deterministic token counting, strict budget packing, and KV-Cache-safe prompt assembly.

Key engineering features:
  1. Subword-calibrated tokenizer producing exact token lists for Longest Common Prefix (LCP)
     KV-Cache prefix-hit measurement (no external tiktoken/network dependency required).
  2. Strict TokenBudgetManager guaranteeing retrieved/core blocks never overflow budget.
  3. Two-tier thermal PromptAssembler:
       - `cache_optimal` (default): [B0 Static] -> [B1 Pinned State Epoch] -> [B2 Chunked Rolling Window] -> [B3 Ephemeral Retrieved + Query]
       - `classic_prefix` (ablation): [B0 Static] -> [B1 Pinned State] -> [Retrieved] -> [Rolling Window] -> [Query]
  4. Chunked Watermark Eviction (Hysteresis) preventing per-turn shift invalidation of KV-Cache.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Sequence

from .types import AssembledPrompt, MemoryContextBundle, PromptLayoutMode, RawTurn

_TOKEN_RE = re.compile(
    r"[A-Za-zÀ-ÖØ-öø-ÿ]+|[0-9]+(?:\.[0-9]+)?|[^\sA-Za-zÀ-ÖØ-öø-ÿ0-9]|\n+",
    re.UNICODE,
)


class TokenCounter:
    """Fast, deterministic BPE-calibrated local tokenizer for EN/IT prose and code."""

    def tokenize(self, text: str) -> list[str]:
        if not text:
            return []
        tokens: list[str] = []
        for piece in _TOKEN_RE.findall(text):
            n = len(piece)
            if n <= 6:
                tokens.append(piece)
            elif piece[0].isdigit():
                # BPE splits numbers in ~3-digit chunks.
                for i in range(0, n, 3):
                    tokens.append(piece[i : i + 3])
            else:
                # Approximate subword pieces for longer words/identifiers.
                chunks = max(1, math.ceil(n / 4.2))
                step = max(1, math.ceil(n / chunks))
                for i in range(0, n, step):
                    tokens.append(piece[i : i + step])
        return tokens

    def count(self, text: str) -> int:
        if not text:
            return 0
        return len(self.tokenize(text))

    def truncate(self, text: str, max_tokens: int, *, preserve_lines: bool = True) -> str:
        if max_tokens <= 0 or not text:
            return ""
        if self.count(text) <= max_tokens:
            return text
        if preserve_lines:
            kept: list[str] = []
            used = 0
            for line in text.splitlines():
                ltok = self.count(line) + (1 if kept else 0)
                if used + ltok <= max_tokens - 1:
                    kept.append(line)
                    used += ltok
                else:
                    if not kept:
                        # Single overly long line: fall back to word truncation.
                        return self._truncate_words(line, max_tokens)
                    break
            if kept:
                return "\n".join(kept) + "\n…"
        return self._truncate_words(text, max_tokens)

    def _truncate_words(self, text: str, max_tokens: int) -> str:
        words = text.split()
        out: list[str] = []
        used = 0
        limit = max(1, max_tokens - 1)
        for w in words:
            wt = self.count(w)
            if used + wt > limit:
                if not out:
                    return w[: max(4, limit * 3)] + "…"
                break
            out.append(w)
            used += wt
        return " ".join(out) + "…"


class TokenBudgetManager:
    """Enforces hard token ceilings across Core, Task Anchor, and Retrieved memory blocks."""

    def __init__(self, counter: TokenCounter | None = None) -> None:
        self.counter = counter or TokenCounter()

    def allocate(
        self,
        total_budget: int,
        *,
        core_ratio: float = 0.28,
        task_ratio: float = 0.22,
        min_retrieved: int = 128,
    ) -> tuple[int, int, int]:
        """Split a total memory token budget into (core_cap, task_cap, retrieved_cap)."""
        budget = max(160, total_budget)
        retrieved_floor = min(min_retrieved, int(budget * 0.5))
        remaining = max(64, budget - retrieved_floor)
        core_cap = max(32, int(remaining * (core_ratio / max(1e-6, core_ratio + task_ratio))))
        task_cap = max(32, remaining - core_cap)
        # Re-check exact sum so core + task + retrieved == budget
        retrieved_cap = max(64, budget - core_cap - task_cap)
        return core_cap, task_cap, retrieved_cap

    def pack_lines(
        self,
        header: str,
        lines: Sequence[str],
        max_tokens: int,
        *,
        footer: str = "",
    ) -> tuple[str, int, list[int]]:
        """Greedily pack lines into `max_tokens`, returning (rendered, tokens_used, kept_indices)."""
        if max_tokens <= 0:
            return "", 0, []
        header_t = self.counter.count(header) if header else 0
        footer_t = self.counter.count(footer) if footer else 0
        overhead = header_t + footer_t + (2 if header and footer else 1 if header or footer else 0)
        if overhead >= max_tokens:
            trimmed = self.counter.truncate(header, max_tokens, preserve_lines=False)
            return trimmed, self.counter.count(trimmed), []

        kept_lines: list[str] = []
        kept_indices: list[int] = []
        used = overhead
        for idx, line in enumerate(lines):
            clean = line.strip()
            if not clean:
                continue
            cost = self.counter.count(clean) + 1
            if used + cost <= max_tokens:
                kept_lines.append(clean)
                kept_indices.append(idx)
                used += cost
            elif not kept_lines and max_tokens - used >= 12:
                clipped = self.counter.truncate(clean, max_tokens - used - 1, preserve_lines=False)
                kept_lines.append(clipped)
                kept_indices.append(idx)
                used += self.counter.count(clipped) + 1
                break

        if not kept_lines:
            return "", 0, []

        parts: list[str] = []
        if header:
            parts.append(header)
        parts.extend(kept_lines)
        if footer:
            parts.append(footer)
        rendered = "\n".join(parts)
        actual = self.counter.count(rendered)
        if actual > max_tokens:
            rendered = self.counter.truncate(rendered, max_tokens, preserve_lines=True)
            actual = self.counter.count(rendered)
        return rendered, actual, kept_indices


def longest_common_prefix_len(prev: Sequence[str], curr: Sequence[str]) -> int:
    limit = min(len(prev), len(curr))
    i = 0
    while i < limit and prev[i] == curr[i]:
        i += 1
    return i


@dataclass
class _WindowCursor:
    window_start_turn: int = 1
    prev_tokens: list[str] = field(default_factory=list)


class PromptAssembler:
    """KV-Cache friendly prompt assembler with Chunked Watermark Eviction and LCP telemetry."""

    def __init__(
        self,
        *,
        counter: TokenCounter | None = None,
        layout_mode: PromptLayoutMode = "cache_optimal",
        high_water_turns: int = 16,
        evict_chunk_turns: int = 8,
        max_history_tokens: int = 3200,
    ) -> None:
        self.counter = counter or TokenCounter()
        self.layout_mode = layout_mode
        self.high_water_turns = max(4, high_water_turns)
        self.evict_chunk_turns = max(2, min(evict_chunk_turns, self.high_water_turns - 2))
        self.max_history_tokens = max(512, max_history_tokens)
        self._cursors: dict[str, _WindowCursor] = {}

    def reset_session(self, session_id: str) -> None:
        self._cursors.pop(session_id, None)

    @staticmethod
    def _dedup_window_echoes(retrieved_text: str, window_turns: Sequence[RawTurn]) -> str:
        """Remove redundant verbatim `[EPI T<n>]` / `Observation (T<n>)` echoes already in Block 2."""
        if not retrieved_text or not window_turns:
            return retrieved_text
        win_ids = {int(t.turn_id) for t in window_turns}
        out_lines: list[str] = []
        body_count = 0
        for ln in retrieved_text.splitlines():
            s = ln.strip()
            if not s:
                continue
            if s.startswith("[") and s.endswith("]"):
                out_lines.append(ln)
                continue
            # Match `- [EPI T12 ...]` or `- [SEM T12 ...] Observation (T12): ...`
            m_epi = re.match(r"^-\s*\[EPI\s+T(\d+)\b", s)
            if m_epi and int(m_epi.group(1)) in win_ids:
                continue
            m_obs = re.match(r"^-\s*\[SEM\s+T(\d+)\b[^\]]*\]\s*Observation\s*\(T\d+\):", s)
            if m_obs and int(m_obs.group(1)) in win_ids:
                continue
            out_lines.append(ln)
            body_count += 1
        return "\n".join(out_lines) if body_count > 0 else ""

    def _select_chunked_window(
        self,
        session_id: str,
        history: Sequence[RawTurn],
    ) -> tuple[list[RawTurn], bool, int]:
        cursor = self._cursors.setdefault(session_id, _WindowCursor())
        if not history:
            return [], False, cursor.window_start_turn

        active = [t for t in history if t.turn_id >= cursor.window_start_turn]
        evicted = False

        # Group by distinct turn_id so eviction NEVER splits a (user, assistant) pair
        # or starts the window on an orphaned assistant message (which breaks Jinja templates).
        distinct_turns = sorted({t.turn_id for t in active})
        total_toks = sum(max(1, t.token_count or self.counter.count(t.content)) + 6 for t in active)

        if len(distinct_turns) > self.high_water_turns or total_toks > self.max_history_tokens:
            drop_turns = min(self.evict_chunk_turns, max(1, len(distinct_turns) - 2))
            cutoff_turn = distinct_turns[drop_turns]
            active = [t for t in active if t.turn_id >= cutoff_turn]
            distinct_turns = distinct_turns[drop_turns:]

            # If still above token cap, evict additional chunks of 2 full turns.
            while len(distinct_turns) > 2:
                total_toks = sum(max(1, t.token_count or self.counter.count(t.content)) + 6 for t in active)
                if total_toks <= self.max_history_tokens:
                    break
                step = min(2, len(distinct_turns) - 2)
                cutoff_turn = distinct_turns[step]
                active = [t for t in active if t.turn_id >= cutoff_turn]
                distinct_turns = distinct_turns[step:]

            # Ensure first message in window is a user turn whenever possible
            while len(active) > 1 and active[0].role == "assistant":
                active = active[1:]
            if active:
                cursor.window_start_turn = active[0].turn_id
            evicted = True

        return active, evicted, cursor.window_start_turn

    def assemble(
        self,
        *,
        session_id: str,
        static_system_prompt: str,
        bundle: MemoryContextBundle,
        history: Sequence[RawTurn],
        current_user_query: str,
        ephemeral_context: str = "",
        layout_mode: PromptLayoutMode | None = None,
    ) -> AssembledPrompt:
        mode = layout_mode or self.layout_mode
        window_turns, evicted, window_start = self._select_chunked_window(session_id, history)

        # Block 0: Immutable static prefix (zero volatile timestamps/scenes).
        b0 = static_system_prompt.strip()

        # Block 1: Slow-changing epoch-pinned state (Core Memory + ACTIVE_TASK_STATE).
        b1_parts = [p for p in (bundle.core_memory_text.strip(), bundle.task_state_text.strip()) if p]
        b1 = "\n\n".join(b1_parts)

        # Block 3 content: Turn-scoped retrieved memory (minus redundant verbatim echoes of turns
        # already present in Block 2 rolling history!) + ephemeral attachments/scene.
        retrieved = self._dedup_window_echoes(bundle.retrieved_memory_text.strip(), window_turns)
        eph_parts = [p for p in (retrieved, ephemeral_context.strip()) if p]
        ephemeral_block = "\n\n".join(eph_parts)

        messages: list[dict[str, str]] = []
        if mode == "classic_prefix":
            # Classic prompt order: [Static] -> [Core/Task] -> [Retrieved] -> [Rolling Window] -> [Query]
            sys_sections = [p for p in (b0, b1, retrieved) if p]
            messages.append({"role": "system", "content": "\n\n".join(sys_sections)})
            for turn in window_turns:
                role = "assistant" if turn.role == "assistant" else "user"
                messages.append({"role": role, "content": turn.content})
            user_tail = f"{ephemeral_context.strip()}\n\n{current_user_query}" if ephemeral_context.strip() else current_user_query
            messages.append({"role": "user", "content": user_tail})
        else:
            # Cache-optimal two-tier thermal order:
            # [B0 Static] + [B1 Epoch-Pinned State] in stable system prefix ->
            # [B2 Chunked Rolling History] ->
            # [B3 Ephemeral Retrieved Memory + Attachments + Current User Query]
            sys_sections = [p for p in (b0, b1) if p]
            messages.append({"role": "system", "content": "\n\n".join(sys_sections)})
            for turn in window_turns:
                role = "assistant" if turn.role == "assistant" else "user"
                messages.append({"role": role, "content": turn.content})
            if ephemeral_block:
                tail = f"{ephemeral_block}\n\n[USER_QUERY]\n{current_user_query}"
            else:
                tail = current_user_query
            messages.append({"role": "user", "content": tail})

        # Serialize messages in canonical ChatML-like token stream to measure exact KV-Cache LCP.
        flat_tokens: list[str] = []
        for msg in messages:
            flat_tokens.append(f"<|{msg['role']}|>")
            flat_tokens.extend(self.counter.tokenize(msg["content"]))
            flat_tokens.append("<|end|>")

        cursor = self._cursors.setdefault(session_id, _WindowCursor())
        lcp = longest_common_prefix_len(cursor.prev_tokens, flat_tokens) if cursor.prev_tokens else 0
        total_tokens = len(flat_tokens)
        hit_ratio = (lcp / total_tokens) if (cursor.prev_tokens and total_tokens > 0) else 0.0
        cursor.prev_tokens = flat_tokens

        b0_t = self.counter.count(b0)
        b1_t = self.counter.count(b1)
        b2_t = sum(self.counter.count(t.content) + 4 for t in window_turns)
        b3_t = self.counter.count(ephemeral_block) + self.counter.count(current_user_query)

        return AssembledPrompt(
            messages=messages,
            layout_mode=mode,
            block_tokens={
                "static_system": b0_t,
                "pinned_state": b1_t,
                "rolling_history": b2_t,
                "ephemeral_tail": b3_t,
                "total": total_tokens,
            },
            kv_prefix_hit_ratio=round(hit_ratio, 4),
            lcp_tokens=lcp,
            total_prompt_tokens=total_tokens,
            eviction_triggered=evicted,
            window_start_turn=window_start,
            state_epoch=bundle.state_epoch,
        )
