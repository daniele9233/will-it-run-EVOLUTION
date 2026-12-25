"""Unified SQLite WAL + FTS5 + Vector + Bi-Temporal Graph persistence layer.

All 3 memory architectures (and the Phase 4 Hybrid B+C engine) share this single
transactional SQLite database so hot-swapping between engines preserves 100% of
conversation history, task state anchors, and temporal audit trails.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .types import ActiveTaskState, EngineId, RawTurn, Role, TaskConstraint, TaskDecision


def resolve_memory_scope(session_id: str, project_key: str | None = None) -> tuple[str, str, bool]:
    """Map (session_id, project_key) -> (scope_id, normalized_project_key, is_project_scoped).

    When `project_key` is a real project folder/repo/name (not empty/'default'), ALL chats
    inside that project share the same canonical `scope_id` for long-term memory,
    ACTIVE_TASK_STATE, and the Graphify Knowledge Graph, while retaining per-chat rolling
    history via `origin_session_id`.
    """
    raw_pk = (project_key or "").strip()
    if not raw_pk or raw_pk.lower() in {"default", "__isolated__", "none"}:
        return session_id, "default", False
    norm = raw_pk.replace("\\", "/").rstrip("/").lower()
    slug = re.sub(r"[^a-z0-9]+", "_", norm.split("/")[-1]).strip("_")[:28] or "project"
    digest = hashlib.blake2b(norm.encode("utf-8"), digest_size=6).hexdigest()
    scope_id = f"proj::{slug}_{digest}"
    return scope_id, raw_pk, True

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS memory_sessions (
    session_id      TEXT PRIMARY KEY,
    project_key     TEXT NOT NULL DEFAULT 'default',
    active_engine   TEXT NOT NULL DEFAULT 'hybrid_bc',
    state_epoch     INTEGER NOT NULL DEFAULT 1,
    window_start    INTEGER NOT NULL DEFAULT 1,
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS raw_turns (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id        TEXT NOT NULL REFERENCES memory_sessions(session_id) ON DELETE CASCADE,
    origin_session_id TEXT NOT NULL DEFAULT '',
    local_turn_id     INTEGER NOT NULL DEFAULT 0,
    turn_id           INTEGER NOT NULL,
    role              TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system', 'tool')),
    content           TEXT NOT NULL,
    token_count       INTEGER NOT NULL,
    metadata_json     TEXT NOT NULL DEFAULT '{}',
    created_at        REAL NOT NULL,
    UNIQUE (session_id, turn_id, role)
);
CREATE INDEX IF NOT EXISTS idx_raw_turns_sess_turn ON raw_turns(session_id, turn_id);
CREATE INDEX IF NOT EXISTS idx_raw_turns_origin ON raw_turns(session_id, origin_session_id, local_turn_id);

CREATE TABLE IF NOT EXISTS task_state_snapshots (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id       TEXT NOT NULL REFERENCES memory_sessions(session_id) ON DELETE CASCADE,
    state_epoch      INTEGER NOT NULL,
    source_turn_id   INTEGER NOT NULL,
    current_goal     TEXT NOT NULL DEFAULT '',
    constraints_json TEXT NOT NULL DEFAULT '[]',
    decisions_json   TEXT NOT NULL DEFAULT '[]',
    entities_json    TEXT NOT NULL DEFAULT '[]',
    remaining_json   TEXT NOT NULL DEFAULT '[]',
    canonical_hash   TEXT NOT NULL,
    created_at       REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_task_state_latest ON task_state_snapshots(session_id, state_epoch DESC, id DESC);

CREATE TABLE IF NOT EXISTS core_memory_blocks (
    session_id      TEXT NOT NULL REFERENCES memory_sessions(session_id) ON DELETE CASCADE,
    block_name      TEXT NOT NULL CHECK (block_name IN ('user_profile', 'project_context', 'active_task_state')),
    content         TEXT NOT NULL DEFAULT '',
    max_tokens      INTEGER NOT NULL DEFAULT 260,
    version         INTEGER NOT NULL DEFAULT 1,
    updated_turn_id INTEGER NOT NULL DEFAULT 0,
    updated_at      REAL NOT NULL,
    PRIMARY KEY (session_id, block_name)
);

CREATE TABLE IF NOT EXISTS recall_summaries (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id        TEXT NOT NULL REFERENCES memory_sessions(session_id) ON DELETE CASCADE,
    start_turn_id     INTEGER NOT NULL,
    end_turn_id       INTEGER NOT NULL,
    summary_text      TEXT NOT NULL,
    anchor_turns_json TEXT NOT NULL DEFAULT '[]',
    token_count       INTEGER NOT NULL,
    created_at        REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recall_sess ON recall_summaries(session_id, start_turn_id);

CREATE TABLE IF NOT EXISTS archival_entries (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      TEXT NOT NULL REFERENCES memory_sessions(session_id) ON DELETE CASCADE,
    source_turn_id  INTEGER NOT NULL,
    slot_key        TEXT,
    content         TEXT NOT NULL,
    tags_json       TEXT NOT NULL DEFAULT '[]',
    embedding       BLOB,
    status          TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'superseded')),
    valid_from      REAL NOT NULL,
    invalidated_at  REAL,
    superseded_by   INTEGER REFERENCES archival_entries(id),
    created_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_archival_sess_status ON archival_entries(session_id, status, slot_key);

CREATE TABLE IF NOT EXISTS memory_items (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id         TEXT NOT NULL REFERENCES memory_sessions(session_id) ON DELETE CASCADE,
    memory_type        TEXT NOT NULL CHECK (memory_type IN ('episodic', 'semantic')),
    fact_key           TEXT,
    content            TEXT NOT NULL,
    identifiers        TEXT NOT NULL DEFAULT '',
    importance         REAL NOT NULL DEFAULT 0.5,
    confidence         REAL NOT NULL DEFAULT 0.85,
    access_count       INTEGER NOT NULL DEFAULT 0,
    last_accessed_turn INTEGER NOT NULL DEFAULT 0,
    last_accessed_at   REAL NOT NULL,
    source_turn_id     INTEGER NOT NULL,
    consolidated       INTEGER NOT NULL DEFAULT 0,
    status             TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'superseded')),
    created_at         REAL NOT NULL,
    valid_from         REAL NOT NULL,
    valid_from_turn    INTEGER NOT NULL,
    invalidated_at     REAL,
    invalidated_turn   INTEGER,
    superseded_by      INTEGER REFERENCES memory_items(id),
    embedding          BLOB
);
CREATE INDEX IF NOT EXISTS idx_mem_items_lookup ON memory_items(session_id, status, memory_type);
CREATE INDEX IF NOT EXISTS idx_mem_items_factkey ON memory_items(session_id, fact_key, status);

CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
    content,
    identifiers,
    fact_key,
    session_id UNINDEXED,
    item_id UNINDEXED,
    tokenize = "unicode61 tokenchars '_./:-'"
);

CREATE TABLE IF NOT EXISTS graph_entities (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      TEXT NOT NULL REFERENCES memory_sessions(session_id) ON DELETE CASCADE,
    canonical_name  TEXT NOT NULL,
    display_name    TEXT NOT NULL,
    entity_type     TEXT NOT NULL,
    aliases_json    TEXT NOT NULL DEFAULT '[]',
    summary         TEXT NOT NULL DEFAULT '',
    importance      REAL NOT NULL DEFAULT 0.5,
    access_count    INTEGER NOT NULL DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'superseded')),
    first_turn_id   INTEGER NOT NULL,
    last_turn_id    INTEGER NOT NULL,
    created_at      REAL NOT NULL,
    valid_from      REAL NOT NULL,
    invalidated_at  REAL,
    superseded_by   INTEGER REFERENCES graph_entities(id),
    embedding       BLOB,
    UNIQUE (session_id, canonical_name)
);
CREATE INDEX IF NOT EXISTS idx_graph_ent_sess ON graph_entities(session_id, status, entity_type);

CREATE TABLE IF NOT EXISTS graph_edges (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id       TEXT NOT NULL REFERENCES memory_sessions(session_id) ON DELETE CASCADE,
    source_id        INTEGER NOT NULL REFERENCES graph_entities(id) ON DELETE CASCADE,
    relation_type    TEXT NOT NULL,
    target_id        INTEGER NOT NULL REFERENCES graph_entities(id) ON DELETE CASCADE,
    is_functional    INTEGER NOT NULL DEFAULT 0,
    confidence       REAL NOT NULL DEFAULT 0.85,
    weight           REAL NOT NULL DEFAULT 1.0,
    evidence_text    TEXT NOT NULL DEFAULT '',
    source_turn_id   INTEGER NOT NULL,
    status           TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'superseded')),
    created_at       REAL NOT NULL,
    valid_from       REAL NOT NULL,
    valid_from_turn  INTEGER NOT NULL,
    invalidated_at   REAL,
    invalidated_turn INTEGER,
    superseded_by    INTEGER REFERENCES graph_edges(id)
);
CREATE INDEX IF NOT EXISTS idx_graph_edges_src ON graph_edges(session_id, source_id, status);
CREATE INDEX IF NOT EXISTS idx_graph_edges_tgt ON graph_edges(session_id, target_id, status);
CREATE INDEX IF NOT EXISTS idx_graph_edges_func ON graph_edges(session_id, source_id, relation_type, status);

CREATE TABLE IF NOT EXISTS retrieval_traces (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id       TEXT NOT NULL REFERENCES memory_sessions(session_id) ON DELETE CASCADE,
    turn_id          INTEGER NOT NULL,
    engine_name      TEXT NOT NULL,
    query_text       TEXT NOT NULL,
    tokens_used      INTEGER NOT NULL,
    latency_ms       REAL NOT NULL,
    prefix_hit_ratio REAL NOT NULL DEFAULT 0.0,
    payload_json     TEXT NOT NULL,
    created_at       REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_traces_sess ON retrieval_traces(session_id, id DESC);

-- Chats whose memory the person deleted: the app must not import them again.
CREATE TABLE IF NOT EXISTS forgotten_chats (
    chat_id TEXT PRIMARY KEY
);
"""

REMEMBERED_IMPORTANCE = 0.6

_FTS_TERM_RE = re.compile(r"[A-Za-z0-9_./:-À-ÖØ-öø-ÿ]{2,}", re.UNICODE)


def build_safe_fts_query(raw_query: str, max_terms: int = 16) -> str:
    """Safely quote FTS5 terms so punctuation/hyphens/paths never raise syntax errors."""
    seen: set[str] = set()
    parts: list[str] = []
    for match in _FTS_TERM_RE.finditer(raw_query):
        tok = match.group(0).strip(".-:/")
        if len(tok) < 2:
            continue
        low = tok.lower()
        if low in seen or low in {"and", "or", "not", "near"}:
            continue
        seen.add(low)
        escaped = tok.replace('"', '""')
        parts.append(f'"{escaped}"')
        if len(parts) >= max_terms:
            break
    return " OR ".join(parts)


class MemoryStorage:
    """Thread-safe SQLite WAL persistence layer shared by all memory architectures."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=10.0)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON;")
            self._conn.execute("PRAGMA busy_timeout = 5000;")
            self._conn.execute("PRAGMA secure_delete = ON;")  # deleted memories leave no readable trace in the file
            if self.db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL;")
                self._conn.execute("PRAGMA synchronous = NORMAL;")
            self._conn.executescript(SCHEMA_SQL)
            self._run_migrations()
            self._conn.commit()

    def _run_migrations(self) -> None:
        """Idempotent schema migrations for existing SQLite databases on disk."""
        cols = {
            r["name"]
            for r in self._conn.execute("PRAGMA table_info(raw_turns)").fetchall()
        }
        if "origin_session_id" not in cols:
            self._conn.execute("ALTER TABLE raw_turns ADD COLUMN origin_session_id TEXT NOT NULL DEFAULT ''")
        if "local_turn_id" not in cols:
            self._conn.execute("ALTER TABLE raw_turns ADD COLUMN local_turn_id INTEGER NOT NULL DEFAULT 0")
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_raw_turns_origin ON raw_turns(session_id, origin_session_id, local_turn_id)"
        )

    @property
    def lock(self) -> threading.RLock:
        return self._lock

    @property
    def conn(self) -> sqlite3.Connection:
        return self._conn

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def db_size_bytes(self) -> int:
        if self.db_path == ":memory:":
            with self._lock:
                pages = self._conn.execute("PRAGMA page_count").fetchone()[0]
                page_size = self._conn.execute("PRAGMA page_size").fetchone()[0]
                return int(pages) * int(page_size)
        total = 0
        for suffix in ("", "-wal", "-shm"):
            p = Path(self.db_path + suffix)
            if p.exists():
                total += os.path.getsize(p)
        return total

    def checkpoint_wal(self) -> None:
        """Compact SQLite WAL journal back into the main database file."""
        if self.db_path == ":memory:":
            return
        with self._lock:
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            self._conn.commit()

    # ------------------------------------------------------------------
    # Sessions & Raw Turns
    # ------------------------------------------------------------------
    def ensure_session(
        self,
        session_id: str,
        *,
        project_key: str = "default",
        active_engine: EngineId = "hybrid_bc",
    ) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM memory_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if row is not None:
                return dict(row)
            self._conn.execute(
                """
                INSERT INTO memory_sessions (session_id, project_key, active_engine, state_epoch, window_start, created_at, updated_at)
                VALUES (?, ?, ?, 1, 1, ?, ?)
                """,
                (session_id, project_key, active_engine, now, now),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM memory_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            return dict(row)

    def set_active_engine(self, session_id: str, engine_id: EngineId) -> None:
        self.ensure_session(session_id, active_engine=engine_id)
        with self._lock:
            self._conn.execute(
                "UPDATE memory_sessions SET active_engine = ?, updated_at = ? WHERE session_id = ?",
                (engine_id, time.time(), session_id),
            )
            self._conn.commit()

    def get_state_epoch(self, session_id: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT state_epoch FROM memory_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            return int(row["state_epoch"]) if row else 1

    def bump_state_epoch(self, session_id: str) -> int:
        self.ensure_session(session_id)
        with self._lock:
            self._conn.execute(
                "UPDATE memory_sessions SET state_epoch = state_epoch + 1, updated_at = ? WHERE session_id = ?",
                (time.time(), session_id),
            )
            self._conn.commit()
            return self.get_state_epoch(session_id)

    def resolve_global_turn_id(
        self,
        scope_id: str,
        origin_session_id: str,
        local_turn_id: int,
    ) -> int:
        """Map a chat-local turn_id to a monotonically increasing project-scope turn_id."""
        if not origin_session_id or origin_session_id == scope_id:
            return local_turn_id
        with self._lock:
            existing = self._conn.execute(
                """
                SELECT turn_id FROM raw_turns
                WHERE session_id = ? AND origin_session_id = ? AND local_turn_id = ?
                LIMIT 1
                """,
                (scope_id, origin_session_id, local_turn_id),
            ).fetchone()
            if existing is not None:
                return int(existing["turn_id"])
            cur_max = self.max_turn_id(scope_id)
            return max(local_turn_id, cur_max + 1)

    def save_raw_turn(
        self,
        session_id: str,
        turn_id: int,
        role: Role,
        content: str,
        token_count: int,
        metadata: dict[str, Any] | None = None,
        *,
        origin_session_id: str = "",
        local_turn_id: int | None = None,
    ) -> RawTurn:
        self.ensure_session(session_id)
        now = time.time()
        orig = origin_session_id or session_id
        ltid = local_turn_id if local_turn_id is not None else turn_id
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO raw_turns (
                    session_id, origin_session_id, local_turn_id,
                    turn_id, role, content, token_count, metadata_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id, turn_id, role) DO UPDATE SET
                    content = excluded.content,
                    token_count = excluded.token_count,
                    metadata_json = excluded.metadata_json,
                    origin_session_id = excluded.origin_session_id,
                    local_turn_id = excluded.local_turn_id
                """,
                (session_id, orig, ltid, turn_id, role, content, token_count, meta_json, now),
            )
            self._conn.execute(
                "UPDATE memory_sessions SET updated_at = ? WHERE session_id = ?",
                (now, session_id),
            )
            self._conn.commit()
        return RawTurn(
            session_id=session_id,
            turn_id=turn_id,
            role=role,
            content=content,
            token_count=token_count,
            metadata=metadata or {},
            created_at=now,
        )

    def get_raw_turns(
        self,
        session_id: str,
        *,
        from_turn: int | None = None,
        to_turn: int | None = None,
        origin_session_id: str | None = None,
        limit: int | None = None,
    ) -> list[RawTurn]:
        clauses = ["session_id = ?"]
        params: list[Any] = [session_id]
        if origin_session_id is not None:
            clauses.append("origin_session_id = ?")
            params.append(origin_session_id)
        if from_turn is not None:
            clauses.append("turn_id >= ?")
            params.append(from_turn)
        if to_turn is not None:
            clauses.append("turn_id <= ?")
            params.append(to_turn)
        sql = f"SELECT * FROM raw_turns WHERE {' AND '.join(clauses)} ORDER BY turn_id ASC, id ASC"
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [
            RawTurn(
                session_id=r["session_id"],
                turn_id=int(r["turn_id"]),
                role=r["role"],
                content=r["content"],
                token_count=int(r["token_count"]),
                metadata=json.loads(r["metadata_json"] or "{}"),
                created_at=float(r["created_at"]),
            )
            for r in rows
        ]

    def count_origin_sessions(self, scope_id: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(DISTINCT origin_session_id) AS c FROM raw_turns WHERE session_id = ? AND origin_session_id != ''",
                (scope_id,),
            ).fetchone()
            return int(row["c"]) if row else 0

    def fetch_raw_turn(self, session_id: str, turn_id: int) -> list[RawTurn]:
        return self.get_raw_turns(session_id, from_turn=turn_id, to_turn=turn_id)

    def max_turn_id(self, session_id: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT MAX(turn_id) AS m FROM raw_turns WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            return int(row["m"]) if row and row["m"] is not None else 0

    # ------------------------------------------------------------------
    # Active Task State Snapshots
    # ------------------------------------------------------------------
    def load_latest_task_state(self, session_id: str) -> ActiveTaskState:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM task_state_snapshots
                WHERE session_id = ?
                ORDER BY state_epoch DESC, id DESC
                LIMIT 1
                """,
                (session_id,),
            ).fetchone()
        if row is None:
            return ActiveTaskState(state_epoch=self.get_state_epoch(session_id))
        return ActiveTaskState(
            current_goal=row["current_goal"],
            active_constraints=[TaskConstraint(**c) for c in json.loads(row["constraints_json"] or "[]")],
            decisions=[TaskDecision(**d) for d in json.loads(row["decisions_json"] or "[]")],
            modified_entities=json.loads(row["entities_json"] or "[]"),
            remaining_steps=json.loads(row["remaining_json"] or "[]"),
            state_epoch=int(row["state_epoch"]),
            last_turn_id=int(row["source_turn_id"]),
        )

    def save_task_state_if_changed(
        self,
        session_id: str,
        state: ActiveTaskState,
        source_turn_id: int,
    ) -> tuple[bool, int]:
        """Persist snapshot and bump state_epoch ONLY when canonical_hash changes."""
        self.ensure_session(session_id)
        new_hash = state.canonical_hash()
        with self._lock:
            latest = self._conn.execute(
                """
                SELECT canonical_hash, state_epoch FROM task_state_snapshots
                WHERE session_id = ?
                ORDER BY state_epoch DESC, id DESC
                LIMIT 1
                """,
                (session_id,),
            ).fetchone()
            if latest is not None and latest["canonical_hash"] == new_hash:
                return False, int(latest["state_epoch"])

            epoch = self.bump_state_epoch(session_id)
            state.state_epoch = epoch
            state.last_turn_id = source_turn_id
            self._conn.execute(
                """
                INSERT INTO task_state_snapshots (
                    session_id, state_epoch, source_turn_id, current_goal,
                    constraints_json, decisions_json, entities_json, remaining_json,
                    canonical_hash, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    epoch,
                    source_turn_id,
                    state.current_goal,
                    json.dumps([c.model_dump() for c in state.active_constraints], ensure_ascii=False),
                    json.dumps([d.model_dump() for d in state.decisions], ensure_ascii=False),
                    json.dumps(state.modified_entities, ensure_ascii=False),
                    json.dumps(state.remaining_steps, ensure_ascii=False),
                    new_hash,
                    time.time(),
                ),
            )
            self._conn.commit()
            return True, epoch

    # ------------------------------------------------------------------
    # Retrieval Traces
    # ------------------------------------------------------------------
    def record_trace(
        self,
        *,
        session_id: str,
        turn_id: int,
        engine_name: str,
        query_text: str,
        tokens_used: int,
        latency_ms: float,
        payload: dict[str, Any],
        prefix_hit_ratio: float = 0.0,
    ) -> int:
        self.ensure_session(session_id)
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO retrieval_traces (
                    session_id, turn_id, engine_name, query_text,
                    tokens_used, latency_ms, prefix_hit_ratio, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    turn_id,
                    engine_name,
                    query_text,
                    tokens_used,
                    latency_ms,
                    prefix_hit_ratio,
                    json.dumps(payload, ensure_ascii=False),
                    time.time(),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def list_sessions(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT s.*,
                    (SELECT COUNT(*) FROM raw_turns r WHERE r.session_id = s.session_id) AS turn_count,
                    (SELECT COUNT(*) FROM memory_items m WHERE m.session_id = s.session_id AND m.status = 'active') AS active_memories,
                    (SELECT COUNT(*) FROM graph_entities g WHERE g.session_id = s.session_id AND g.status = 'active') AS active_entities
                FROM memory_sessions s
                ORDER BY s.updated_at DESC
                """
            ).fetchall()
        return [dict(r) for r in rows]

    def list_projects(self, *, limit_remembered: int = 40) -> list[dict[str, Any]]:
        """What Prism remembers of each project, in the person's own words, newest project first."""
        with self._lock:
            scopes = self._conn.execute(
                """
                SELECT s.session_id, s.project_key, MAX(r.created_at) AS updated_at,
                       COUNT(DISTINCT r.origin_session_id) AS chats
                FROM memory_sessions s JOIN raw_turns r ON r.session_id = s.session_id
                GROUP BY s.session_id ORDER BY updated_at DESC
                """
            ).fetchall()
            projects = []
            for scope in scopes:
                rows = self._conn.execute(
                    """
                    SELECT r.content, r.created_at, r.turn_id,
                           -- a turn whose every fact was replaced later is history, not something still remembered
                           (COUNT(m.fact_key) = 0 OR SUM(m.fact_key IS NOT NULL AND m.status = 'active') > 0) AS still_true
                    FROM raw_turns r
                    LEFT JOIN memory_items m ON m.session_id = r.session_id AND m.source_turn_id = r.turn_id
                    WHERE r.session_id = ? AND r.role = 'user'
                    GROUP BY r.id
                    HAVING COALESCE(MAX(CASE WHEN m.content LIKE '[T% user]%' THEN m.importance END), 1.0) >= ?
                    ORDER BY r.created_at DESC, r.id DESC
                    """,
                    (scope["session_id"], REMEMBERED_IMPORTANCE),
                ).fetchall()
                state = self.load_latest_task_state(scope["session_id"])
                rules = {rule.turn_id for rule in state.active_constraints if rule.status == "active"}
                rows = [row for row in rows if row["still_true"] or row["turn_id"] in rules]
                projects.append(
                    {
                        "scope_id": scope["session_id"],
                        "project_key": scope["project_key"],
                        "chats": int(scope["chats"]),
                        "updated_at": float(scope["updated_at"]),
                        "goal": state.current_goal,
                        "remembered_count": len(rows),
                        "remembered": [
                            {"text": " ".join(state.up_to_date(row["content"]).split())[:300], "at": float(row["created_at"])}
                            for row in rows[:limit_remembered]
                        ],
                    }
                )
        return projects

    def known_chats(self) -> list[str]:
        """Chats already in memory, plus those the person asked to forget."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT origin_session_id AS chat_id FROM raw_turns UNION SELECT chat_id FROM forgotten_chats"
            ).fetchall()
        return [row["chat_id"] for row in rows if row["chat_id"]]

    def forget_scope(self, scope_id: str) -> bool:
        """Delete everything remembered of one project (or of one chat without a project)."""
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO forgotten_chats SELECT DISTINCT origin_session_id FROM raw_turns WHERE session_id = ?",
                (scope_id,),
            )
            self._conn.execute("DELETE FROM memory_fts WHERE session_id = ?", (scope_id,))
            deleted = self._conn.execute("DELETE FROM memory_sessions WHERE session_id = ?", (scope_id,)).rowcount
            self._conn.execute("INSERT INTO memory_fts(memory_fts) VALUES('optimize')")
            self._conn.commit()
        self.checkpoint_wal()
        return deleted > 0

    def get_overview(self, *, limit_turns: int = 80, limit_items: int = 80) -> dict[str, Any]:
        """Return cross-session persisted turns, memory items, task states, and latest graph scope."""
        with self._lock:
            sessions = self.list_sessions()
            turn_rows = self._conn.execute(
                """
                SELECT r.id, r.session_id, r.origin_session_id, r.turn_id, r.role, r.content,
                       r.created_at, COALESCE(s.project_key, 'default') AS project_key
                FROM raw_turns r
                LEFT JOIN memory_sessions s ON s.session_id = r.session_id
                ORDER BY r.created_at DESC, r.id DESC
                LIMIT ?
                """,
                (int(limit_turns),),
            ).fetchall()
            item_rows = self._conn.execute(
                """
                SELECT m.id, m.session_id, m.memory_type, m.fact_key, m.content,
                       m.importance, m.status, m.source_turn_id, m.created_at,
                       COALESCE(s.project_key, 'default') AS project_key
                FROM memory_items m
                LEFT JOIN memory_sessions s ON s.session_id = m.session_id
                WHERE m.status = 'active'
                ORDER BY m.created_at DESC, m.id DESC
                LIMIT ?
                """,
                (int(limit_items),),
            ).fetchall()
            # Latest task_state snapshot per session
            snap_rows = self._conn.execute(
                """
                SELECT t.session_id, t.state_epoch, t.source_turn_id, t.current_goal,
                       t.constraints_json, t.decisions_json, t.created_at,
                       COALESCE(s.project_key, 'default') AS project_key
                FROM task_state_snapshots t
                JOIN (
                    SELECT session_id, MAX(id) AS max_id
                    FROM task_state_snapshots
                    GROUP BY session_id
                ) latest ON latest.max_id = t.id
                LEFT JOIN memory_sessions s ON s.session_id = t.session_id
                ORDER BY t.created_at DESC
                LIMIT 30
                """
            ).fetchall()
            graph_scope_row = self._conn.execute(
                """
                SELECT g.session_id, COALESCE(s.project_key, 'default') AS project_key,
                       COUNT(g.id) AS node_cnt,
                       (SELECT COUNT(*) FROM graph_edges e WHERE e.session_id = g.session_id) AS edge_cnt,
                       MAX(g.created_at) AS last_ts
                FROM graph_entities g
                LEFT JOIN memory_sessions s ON s.session_id = g.session_id
                GROUP BY g.session_id
                ORDER BY (edge_cnt > 0) DESC, last_ts DESC
                LIMIT 1
                """
            ).fetchone()

        task_states: list[dict[str, Any]] = []
        for row in snap_rows:
            task_states.append(
                {
                    "session_id": row["session_id"],
                    "project_key": row["project_key"],
                    "state_epoch": int(row["state_epoch"]),
                    "last_turn_id": int(row["source_turn_id"]),
                    "current_goal": row["current_goal"] or "",
                    "active_constraints": json.loads(row["constraints_json"] or "[]"),
                    "decisions": json.loads(row["decisions_json"] or "[]"),
                    "updated_at": float(row["created_at"]),
                }
            )

        return {
            "sessions": sessions,
            "recent_turns": [dict(r) for r in turn_rows],
            "memories": [dict(r) for r in item_rows],
            "task_states": task_states,
            "latest_graph_scope": dict(graph_scope_row) if graph_scope_row else None,
        }
