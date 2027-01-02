"""The state of a run of the agent, and the database that keeps it when Prism is closed."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from . import changes, documents, watchdog
from .follow_up import Mark, Remembered, has_pictures
from .tools import PendingApproval

KEEP_DAYS = 30
MAX_HISTORIES = 100  # chats whose finished work is kept
MAX_HISTORY_BYTES = 20 * 1024 * 1024  # beyond this the pictures go
_PICTURE_GONE = "[immagine tolta: questo modello non vede le immagini]"


class AgentStepTrace(BaseModel):
    step: int
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    risk: Literal["low", "medium", "high"]
    status: Literal["executed", "denied", "error", "pending_approval"]
    output: str = ""
    duration_ms: float = 0.0
    saved_file: str | None = None
    pages: int | None = None
    preview_data_url: str | None = None


class _Progress:
    def __init__(self, inbox: list[str] | None = None) -> None:
        self.cancelled = threading.Event()
        self.closed = False  # cancelled because the app went away, not by choice
        self.inbox = [] if inbox is None else inbox
        self.pulse: watchdog.Pulse | None = None  # while the model is answering
        self._lock = threading.Lock()
        self._tokens: deque[dict[str, Any]] = deque(maxlen=400)  # the latest, for the pages that show them live
        self._traced = 0
        self._value: dict[str, Any] = {"text": "", "steps": [], "decode": None, "tokens": None, "tool": None, "stage": "reading", "target": "", "read": None}

    def update(self, values: dict[str, Any]) -> None:
        with self._lock:
            self._value.update(values)

    def heard(self, words: int) -> None:
        """How many of the messages written since this piece of work began have reached the model."""
        with self._lock:
            self._value["heard"] = self._value.get("heard", 0) + words

    def token(self, event: dict[str, Any]) -> None:
        with self._lock:
            self._tokens.append(event)
            self._traced += 1

    def snapshot(self, since: int | None = None) -> dict[str, Any]:
        """What it is doing. `since`: how many tokens the page already has, to get only the new ones."""
        pulse = self.pulse
        with self._lock:
            news = {} if since is None else {"traced": self._traced, "trace": list(self._tokens)[-(self._traced - since):] if self._traced > since else []}
            return {**self._value, **news, "quiet": round(pulse.quiet, 1) if pulse else None}


class _SavedAgentRun:
    def __init__(
        self,
        *,
        run_id: str,
        session_id: str,
        project_key: str,
        workspace: Path,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model_spec: dict[str, Any],
        steps: list[AgentStepTrace],
        pending_call: dict[str, Any] | None,
        approval_id: str | None,
        remaining_calls: list[dict[str, Any]],
        step_index: int,
        max_steps: int,
        include_blender: bool,
        visual_review: bool,
        vision_capable: bool,
        user_request: str = "",
        failed_test_detail: str | None = None,
        edited_after_fail: list[str] | None = None,
    ) -> None:
        self.run_id = run_id
        self.session_id = session_id
        self.project_key = project_key
        self.workspace = workspace
        self.messages = messages
        self.tools = tools
        self.model_spec = model_spec
        self.steps = steps
        self.pending_call = pending_call
        self.approval_id = approval_id
        self.remaining_calls = remaining_calls
        self.step_index = step_index
        self.max_steps = max_steps
        self.include_blender = include_blender
        self.visual_review = visual_review
        self.vision_capable = vision_capable
        self.user_request = user_request
        self.failed_test_detail = failed_test_detail
        self.edited_after_fail = edited_after_fail or []
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.decode_tps: float | None = None
        self.ttft_ms: float | None = None  # of the first reply, as the time it took to read the request
        self.prefill_ms: float | None = None
        self.progress: _Progress | None = None
        self.approval: PendingApproval | None = None  # the question the person has to answer
        self.halted = False  # it stopped before the end of the work
        self.idle = 0  # replies in a row that did nothing
        self.blanks = 0  # empty replies in a row
        self.loops = 0  # times it was caught repeating itself in this request
        self.warned = False  # already told once that it goes round in circles
        self.versions: list[tuple[str, str]] = []  # what the files it wrote became, each time
        self.todo: list[dict[str, Any]] = []  # the parts of the work as the model listed them: text, done
        self.plan = False  # look at everything, change nothing, answer with a plan
        self.checked = False  # already asked once to finish or try its work before answering
        self.checks: dict[str, Any] = {}  # the mistakes the project had before this request (`project_check.py`)
        self.inbox: list[str] = []  # what the person wrote while it was working, still to read
        self.additions: list[str] = []  # the same, once read
        self.answered: list[str] = []  # the questions of this request and what the person answered
        self.cost_usd = 0.0
        self.last_preview_data_url: str | None = None
        self.last_scene_path: str | None = None
        self.new_images: list[tuple[str, str]] = []
        self.right_names: dict[str, str] = {}  # misspelled document name -> the one the person asked for
        self.sent_back = False  # already asked once to really read a file it only talked about
        self.approved_targets: set[str] = set()  # windows and sites the person approved for this request
        self.no_web = False  # the person said no to the web for this request
        self.read_web = False  # words of strangers are in the conversation
        self.deletions: dict[str, bool] = {}  # files of the current reply already approved or refused together
        self.unfinished: dict[Path, tuple[int, int]] = {}  # files cut off by the length limit, as they were left
        self.visual_review_passes = 0
        self.created_at = time.time()
        self.changes_id = run_id  # stays the same when the work goes on after a stop
        self.watch: changes.Watch | None = None
        # The message with the person's request: it always stays word for word, whatever gets summarised.
        self.request = next((m for m in reversed(messages) if m.get("role") == "user"), None)
        self.context_limit = int(model_spec.get("ctx_size") or 0)
        self.counted = 0  # tokens the runtime counted for the first `counted_messages` messages
        self.counted_messages = 0
        self.token_scale = 1.0  # real tokens for each estimated one
        self.cut_documents: dict[Path, str] = {}  # documents whose text is still arriving in parts
        self.partial = ""  # an answer cut by the length limit, up to its last whole line
        self.answers: list[tuple[dict[str, Any], str]] = []  # the answers given in this chat, and the run that gave each
        self.context = ""  # what the beginning says about the project
        self.seen: dict[str, Mark] = {}  # files as they were when the model last read or wrote them
        self.rules_given: list[str] = []  # folders whose own rules the model has read
        self.local = True
        self.parts = self.stalls = 0

    def keep(self, path: Path) -> None:
        """Remember a project file as it is, before it changes."""
        changes.keep(self.session_id, self.changes_id, self.workspace, path)

    def tell(self, text: str) -> None:
        """A word from Prism to the model. Two messages in a row from the same side are more than some models accept."""
        last = self.messages[-1]
        if last.get("role") == "user" and isinstance(last.get("content"), str):
            last["content"] = f"{last['content']}\n\n{text}"
            self.counted = 0
        else:
            self.messages.append({"role": "user", "content": text})

    def hear(self) -> None:
        """Pass what the person wrote meanwhile to the model, after the results of the last step."""
        words, self.inbox[:] = list(self.inbox), []
        if not words:
            return
        text = "[Aggiunto dall'utente mentre lavoravi: tienine conto da subito]\n" + "\n\n".join(words)
        self.additions += words
        self.user_request = "\n".join([self.user_request, *words])
        last = self.messages[-1]
        if last.get("role") != "user":
            self.messages.append({"role": "user", "content": text})
        elif isinstance(last.get("content"), list):
            last["content"] = [*last["content"], {"type": "text", "text": text}]
        else:
            last["content"] = f"{last.get('content') or ''}\n\n{text}"
        self.counted = 0
        if self.progress:
            self.progress.heard(len(words))

    def added_words(self) -> str:
        said = [*self.additions, *self.answered]
        return "\nDopo la richiesta iniziale ho aggiunto:\n" + "\n".join(f"- {words}" for words in said) if said else ""

    def close_calls(self, reason: str) -> None:
        """Every call needs a result: give one to those that were never run."""
        at = next((i for i in range(len(self.messages) - 1, -1, -1) if self.messages[i].get("tool_calls")), None)
        if at is not None:
            done = {m.get("tool_call_id") for m in self.messages[at + 1 :]}
            missing = [call for call in self.messages[at]["tool_calls"] if call.get("id") not in done]
            end = next((i for i in range(at + 1, len(self.messages)) if self.messages[i].get("role") != "tool"), len(self.messages))
            self.messages[end:end] = [
                {"role": "tool", "tool_call_id": call.get("id"), "name": (call.get("function") or {}).get("name"), "content": reason} for call in missing
            ]
        self.remaining_calls = []

    def has_pictures(self) -> bool:
        return has_pictures(self.messages)

    def forget_pictures(self) -> None:
        for message in self.messages:
            if isinstance(message.get("content"), list):
                texts = [str(part.get("text") or "") if part.get("type") == "text" else _PICTURE_GONE for part in message["content"]]
                message["content"] = "\n".join(filter(None, texts))


# What is written down as it is. Never the address or the key of the model: they are not state of the work.
_PLAIN = (
    "run_id", "session_id", "project_key", "messages", "tools", "pending_call", "step_index", "max_steps", "include_blender", "visual_review", "vision_capable",
    "user_request", "failed_test_detail", "edited_after_fail", "prompt_tokens", "completion_tokens", "cost_usd", "last_scene_path", "last_preview_data_url",
    "right_names", "sent_back", "deletions", "partial", "parts", "stalls", "visual_review_passes", "created_at", "inbox", "additions", "answered", "halted", "todo", "checked", "changes_id", "plan", "context", "seen", "rules_given", "local", "no_web", "read_web", "checks",
)


def _positions(run: _SavedAgentRun) -> list[tuple[int, str]]:
    """Where the answers are now. The ones a summary took the place of are gone."""
    at = {id(message): index for index, message in enumerate(run.messages)}
    return [(at[id(message)], answer) for message, answer in run.answers if id(message) in at]


class RunStore:
    """The work of each chat, unfinished and finished, in Prism's own database."""

    def __init__(self, path: Path | None) -> None:
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(path) if path else ":memory:", check_same_thread=False)
        with self._lock, self._db:
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS agent_runs (session_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, state TEXT NOT NULL, "
                "summary TEXT NOT NULL, data TEXT NOT NULL, updated_at REAL NOT NULL)"
            )
            self._db.execute("CREATE TABLE IF NOT EXISTS agent_history (session_id TEXT PRIMARY KEY, data TEXT NOT NULL, updated_at REAL NOT NULL)")
            for table in ("agent_runs", "agent_history"):
                self._db.execute(f"DELETE FROM {table} WHERE updated_at < ?", (time.time() - KEEP_DAYS * 86_400,))

    def save(self, run: _SavedAgentRun, state: str, *, doing: dict[str, Any] | None, left: list[dict[str, Any]], created: set[str]) -> None:
        steps = [step.model_dump(exclude={"preview_data_url"}) for step in run.steps]
        written = {run.workspace / step.saved_file for step in run.steps if step.saved_file} | set(run.cut_documents)
        data = {
            **{key: getattr(run, key) for key in _PLAIN},
            "workspace": str(run.workspace), "steps": steps, "remaining_calls": left, "doing": doing, "created": sorted(created),
            "approval": run.approval.model_dump() if run.approval else None, "approval_id": run.approval_id,
            "request": next((i for i, m in enumerate(run.messages) if m is run.request), None), "answers": _positions(run),
            "new_images": run.new_images, "approved_targets": sorted(run.approved_targets),
            "unfinished": [[str(path), list(mark)] for path, mark in run.unfinished.items()],
            "cut_documents": [[str(path), body] for path, body in run.cut_documents.items()],
            "drafts": documents.export_drafts(written),
        }
        summary = {
            "request": run.user_request.rsplit("[USER_QUERY]\n", 1)[-1].strip()[:500], "workspace": str(run.workspace), "has_images": run.has_pictures(),
            "steps": [{key: step[key] for key in ("tool", "status", "saved_file", "pages")} for step in steps], "approval": data["approval"],
        }
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO agent_runs VALUES (?, ?, ?, ?, ?, ?)",
                (run.session_id, run.run_id, state, json.dumps(summary, ensure_ascii=False), json.dumps(data, ensure_ascii=False), time.time()),
            )

    def list(self, session_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT session_id, run_id, state, summary, updated_at FROM agent_runs WHERE ? IS NULL OR session_id = ? ORDER BY updated_at DESC", (session_id, session_id),
            ).fetchall()
        return [{"session_id": sid, "run_id": rid, "state": state, "updated_at": at, **json.loads(summary)} for sid, rid, state, summary, at in rows]

    def load(self, run_id: str) -> tuple[_SavedAgentRun, list[str]] | None:
        """The run as it was, and the files it had created."""
        with self._lock:
            row = self._db.execute("SELECT data FROM agent_runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        data = json.loads(row[0])
        run = _SavedAgentRun(
            **{key: data[key] for key in (
                "run_id", "session_id", "project_key", "messages", "tools", "pending_call", "approval_id", "remaining_calls", "step_index", "max_steps",
                "include_blender", "visual_review", "vision_capable",
            )},
            workspace=Path(data["workspace"]), model_spec={}, steps=[AgentStepTrace(**step) for step in data["steps"]],
        )
        for key in _PLAIN:
            if key in data:  # work left by an older Prism has fewer
                setattr(run, key, data[key])
        run.request = run.messages[data["request"]] if data["request"] is not None else None
        run.answers = [(run.messages[index], answer) for index, answer in data.get("answers", [])]
        run.approval = PendingApproval(**data["approval"]) if data["approval"] else None
        run.new_images = [(name, url) for name, url in data["new_images"]]
        run.approved_targets = set(data["approved_targets"])
        run.unfinished = {Path(path): (mark[0], mark[1]) for path, mark in data["unfinished"]}
        run.cut_documents = {Path(path): body for path, body in data["cut_documents"]}
        documents.restore_drafts(data["drafts"])
        if doing := data["doing"]:
            run.messages.append({"role": "tool", "tool_call_id": doing["id"], "name": doing["name"], "content": (
                "Prism è stato chiuso mentre questa azione era in corso, e il risultato non si conosce: controlla se è già avvenuta prima di ripeterla."
            )})
        return run, data["created"]

    def remember(self, run: _SavedAgentRun) -> None:
        """Keep finished work for the next message of its chat."""
        def written() -> str:
            return Remembered(
                workspace=str(run.workspace), local=run.local, messages=run.messages, tools=run.tools, answers=_positions(run), context=run.context,
                seen=run.seen, rules_given=run.rules_given, read_web=run.read_web, unfinished=[(str(path), mark) for path, mark in run.unfinished.items()], token_scale=run.token_scale,
            ).model_dump_json()

        data = written()
        if len(data) > MAX_HISTORY_BYTES:
            run.forget_pictures()
            data = written()
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO agent_history VALUES (?, ?, ?)", (run.session_id, data, time.time()))
            self._db.execute("DELETE FROM agent_history WHERE session_id NOT IN (SELECT session_id FROM agent_history ORDER BY updated_at DESC LIMIT ?)", (MAX_HISTORIES,))

    def recall(self, session_id: str) -> Remembered | None:
        with self._lock:
            row = self._db.execute("SELECT data FROM agent_history WHERE session_id = ?", (session_id,)).fetchone()
        return Remembered.model_validate_json(row[0]) if row else None

    def forget(self, session_id: str) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM agent_history WHERE session_id = ?", (session_id,))

    def delete(self, run_id: str) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM agent_runs WHERE run_id = ?", (run_id,))

    def close(self) -> None:
        with self._lock:
            self._db.close()
