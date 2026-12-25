"""Canonical ACTIVE_TASK_STATE manager (Anti-Drift Anchor + KV-Cache Epoch Control)."""

from __future__ import annotations

import hashlib
import re

from .embeddings import strip_accents
from .extractor import ExtractionResult
from .storage import MemoryStorage
from .token_budget import TokenCounter
from .types import ActiveTaskState, TaskConstraint, TaskDecision


def _constraint_id(text: str) -> str:
    norm = re.sub(r"\s+", " ", strip_accents(text.lower())).strip()
    digest = hashlib.blake2b(norm.encode("utf-8"), digest_size=3).hexdigest().upper()
    return f"C-{digest}"


def _norm_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", strip_accents(text.lower())).strip()


class TaskStateManager:
    """Maintains ACTIVE_TASK_STATE per session with deterministic epoch bumping."""

    def __init__(self, storage: MemoryStorage, counter: TokenCounter | None = None) -> None:
        self.storage = storage
        self.counter = counter or TokenCounter()

    def load(self, session_id: str) -> ActiveTaskState:
        return self.storage.load_latest_task_state(session_id)

    def apply_extraction(
        self,
        session_id: str,
        turn_id: int,
        extraction: ExtractionResult,
        *,
        role: str = "user",
    ) -> tuple[ActiveTaskState, bool, int]:
        """Update ACTIVE_TASK_STATE from extracted signals; persist only if hash changed."""
        state = self.load(session_id)

        if role == "assistant":
            self.keep_settled(state, extraction)

        # 1. Goal update (only user or explicit goal statement updates main goal)
        if extraction.goal_update and (role == "user" or not state.current_goal):
            # Avoid letting small digressions overwrite the primary goal unless explicitly declared
            if not extraction.is_digression:
                state.current_goal = extraction.goal_update.strip()

        # 2. Constraints (deduplicated by normalized text, supports satisfy/revoke)
        by_norm = {_norm_key(c.text): c for c in state.active_constraints}
        for ec in extraction.constraints:
            nk = _norm_key(ec.text)
            if len(nk) < 5:
                continue
            if ec.action == "add":
                if nk not in by_norm:
                    item = TaskConstraint(
                        id=_constraint_id(ec.text),
                        text=ec.text.strip(),
                        status="active",
                        turn_id=turn_id,
                    )
                    state.active_constraints.append(item)
                    by_norm[nk] = item
                else:
                    by_norm[nk].status = "active"
            elif ec.action in ("satisfy", "revoke"):
                for k, existing in by_norm.items():
                    if nk in k or k in nk:
                        existing.status = "satisfied" if ec.action == "satisfy" else "superseded"

        # 3. Decisions with deterministic + Transitive Value-Chain State Superseding
        for ed in extraction.decisions:
            fk = ed.fact_key.strip().lower()
            rep_low = ed.replaces_value.strip().lower() if ed.replaces_value else ""
            previous_active: str | None = ed.replaces_value
            already_active = False

            for existing in state.decisions:
                if existing.status != "active":
                    continue
                same_key = existing.key.lower() == fk
                same_val = existing.value.lower() == ed.value.lower()
                replaced_by_value = bool(rep_low and existing.value.lower() == rep_low)
                if (same_key and same_val) or (same_val and fk.startswith("choice:")):
                    already_active = True
                    break
                if same_key or replaced_by_value:
                    previous_active = existing.value
                    existing.status = "superseded"
                    # Inherit canonical domain slot key across transitive chains (A -> B -> C)
                    if replaced_by_value and fk.startswith("choice:") and not existing.key.lower().startswith("choice:"):
                        fk = existing.key.lower()

            if not already_active:
                state.decisions.append(
                    TaskDecision(
                        key=fk,
                        value=ed.value,
                        status="active",
                        turn_id=turn_id,
                        previous_value=previous_active,
                    )
                )
                for rule in state.active_constraints:
                    rule.text = state.up_to_date(rule.text)

        # 4. Modified files / entities
        existing_files = set(state.modified_entities)
        for fpath in extraction.modified_files:
            if fpath not in existing_files:
                state.modified_entities.append(fpath)
                existing_files.add(fpath)
        state.modified_entities = state.modified_entities[-24:]

        # 5. Remaining steps & completions
        if extraction.completed_steps:
            done_norms = [_norm_key(s) for s in extraction.completed_steps]
            state.remaining_steps = [
                step
                for step in state.remaining_steps
                if not any(dn and (dn in _norm_key(step) or _norm_key(step) in dn) for dn in done_norms)
            ]
        for step in extraction.remaining_steps:
            sn = _norm_key(step)
            if sn and not any(_norm_key(ex) == sn for ex in state.remaining_steps):
                state.remaining_steps.append(step.strip())
        state.remaining_steps = state.remaining_steps[-12:]

        changed, epoch = self.storage.save_task_state_if_changed(session_id, state, turn_id)
        state.state_epoch = epoch
        if changed:
            state.last_turn_id = turn_id
        return state, changed, epoch

    @staticmethod
    def keep_settled(state: ActiveTaskState, extraction: ExtractionResult) -> None:
        """The model repeats and guesses: what it says never replaces a choice already made."""
        settled = {d.key.lower(): d.value.lower() for d in state.decisions if d.status == "active"}
        denied = {
            d.value.lower() for d in extraction.decisions
            if settled.get(d.fact_key.strip().lower(), d.value.lower()) != d.value.lower()
            or (d.replaces_value and d.replaces_value.lower() in settled.values())
        }
        if denied:
            extraction.decisions = [d for d in extraction.decisions if d.value.lower() not in denied]
            extraction.triples = [t for t in extraction.triples if t.target.lower() not in denied]

    def render_within_budget(self, state: ActiveTaskState, max_tokens: int) -> tuple[str, int]:
        rendered = state.render_canonical()
        toks = self.counter.count(rendered)
        if toks <= max_tokens:
            return rendered, toks
        clipped = self.counter.truncate(rendered, max_tokens, preserve_lines=True)
        return clipped, self.counter.count(clipped)


_LEADING_TURN_TAG_RE = re.compile(r"^(\[T\d+[^\]]*\]\s*)")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?\n])\s+")


def build_stale_slot_pairs(active_task_state: ActiveTaskState) -> list[tuple[str, set[str]]]:
    """Return `(superseded_value_lower, active_values_lower_for_same_slot)` pairs."""
    active_by_slot: dict[str, set[str]] = {}
    superseded_by_slot: dict[str, set[str]] = {}
    for d in active_task_state.decisions:
        sk = d.key.lower()
        if d.status == "active":
            active_by_slot.setdefault(sk, set()).add(d.value.lower())
        else:
            superseded_by_slot.setdefault(sk, set()).add(d.value.lower())
    pairs: list[tuple[str, set[str]]] = []
    for sk, sup_set in superseded_by_slot.items():
        act_set = active_by_slot.get(sk, set())
        for sv in sup_set - act_set:
            pairs.append((sv, act_set))
    return pairs


def strip_stale_sentences(
    content: str,
    stale_slot_pairs: list[tuple[str, set[str]]],
) -> str | None:
    """Surgically strip only sentences that leak a superseded decision value without its replacement.

    Preserves unrelated active facts in multi-sentence turns (e.g., Turn 2 mentioning both a
    superseded pavement choice AND an active fountain placement), while guaranteeing zero stale
    leakage. Returns `None` if all sentences in the record are stale.
    """
    if not stale_slot_pairs or not content:
        return content

    low_full = content.lower()
    any_hit = any(re.search(rf"\b{re.escape(sv)}\b", low_full) for sv, _ in stale_slot_pairs)
    if not any_hit:
        return content

    prefix = ""
    body = content
    m_tag = _LEADING_TURN_TAG_RE.match(content)
    if m_tag:
        prefix = m_tag.group(1)
        body = content[m_tag.end() :]

    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(body.strip()) if s.strip()]
    if not sentences:
        return None

    clean_sentences: list[str] = []
    for sent in sentences:
        low_s = sent.lower()
        leaks = False
        for sv, slot_actives in stale_slot_pairs:
            if re.search(rf"\b{re.escape(sv)}\b", low_s):
                if not any(re.search(rf"\b{re.escape(av)}\b", low_s) for av in slot_actives):
                    leaks = True
                    break
        if not leaks:
            clean_sentences.append(sent)

    if not clean_sentences:
        return None
    return f"{prefix}{' '.join(clean_sentences)}".strip()
