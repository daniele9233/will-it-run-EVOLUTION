"""SQLite Persistence & Artifact Storage for the Unified Prism Benchmark Suite.

Every task result is committed immediately so Pause, Stop, Resume, and crash recovery
never lose completed runs, Blender renders, or Three.js scene graphs.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from ..paths import core_db_path, prism_local_dir
from .models import BenchModelSpec, BenchTaskDef, BenchTaskResult, CheckDetail
from .scoring import compute_effective_score


class BenchStore:
    def __init__(self, *, db_path: Path | None = None, artifacts_root: Path | None = None) -> None:
        self.db_path = db_path or core_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.artifacts_root = artifacts_root or (self.db_path.parent / "benchmark_artifacts")
        self.artifacts_root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS bench_sessions (
                    session_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'created',
                    pack TEXT NOT NULL,
                    seed INTEGER NOT NULL,
                    ctx_size INTEGER NOT NULL,
                    temperature REAL NOT NULL,
                    max_tokens INTEGER NOT NULL,
                    repeats INTEGER NOT NULL DEFAULT 1,
                    suite_version TEXT NOT NULL,
                    suite_hash TEXT NOT NULL,
                    meta_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS bench_models (
                    session_id TEXT NOT NULL,
                    model_key TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'local',
                    local_id TEXT,
                    provider TEXT,
                    cloud_model_id TEXT,
                    engine TEXT NOT NULL DEFAULT 'llama.cpp',
                    quant TEXT NOT NULL DEFAULT '',
                    params_b REAL NOT NULL DEFAULT 0.0,
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    vision INTEGER NOT NULL DEFAULT 0,
                    ord_idx INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (session_id, model_key)
                );
                CREATE TABLE IF NOT EXISTS bench_tasks (
                    session_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    ord_idx INTEGER NOT NULL DEFAULT 0,
                    task_json TEXT NOT NULL,
                    PRIMARY KEY (session_id, task_id)
                );
                CREATE TABLE IF NOT EXISTS bench_results (
                    session_id TEXT NOT NULL,
                    model_key TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    repeat_idx INTEGER NOT NULL DEFAULT 0,
                    pillar TEXT NOT NULL,
                    status TEXT NOT NULL,
                    auto_score REAL,
                    human_stars INTEGER,
                    human_note TEXT NOT NULL DEFAULT '',
                    effective_score REAL,
                    failure_kind TEXT,
                    summary TEXT NOT NULL DEFAULT '',
                    checks_json TEXT NOT NULL DEFAULT '[]',
                    raw_output TEXT NOT NULL DEFAULT '',
                    reasoning_output TEXT NOT NULL DEFAULT '',
                    extracted_code TEXT NOT NULL DEFAULT '',
                    duration_ms REAL NOT NULL DEFAULT 0.0,
                    ttft_ms REAL,
                    decode_tps REAL,
                    prefill_tps REAL,
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    vram_used_mib REAL,
                    spill_mib REAL,
                    cost_usd REAL NOT NULL DEFAULT 0.0,
                    artifacts_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    PRIMARY KEY (session_id, model_key, task_id, repeat_idx)
                );
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    def session_dir(self, session_id: str) -> Path:
        d = self.artifacts_root / session_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def attempt_dir(self, session_id: str, model_key: str, task_id: str, repeat_idx: int = 0) -> Path:
        safe_m = "".join(c if c.isalnum() or c in "._-" else "_" for c in model_key)[:44]
        safe_t = "".join(c if c.isalnum() or c in "._-" else "_" for c in task_id)[:44]
        d = self.session_dir(session_id) / f"{safe_m}__{safe_t}__r{repeat_idx}"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def create_session(
        self,
        *,
        title: str,
        pack: str,
        seed: int,
        ctx_size: int,
        temperature: float,
        max_tokens: int,
        repeats: int,
        suite_version: str,
        suite_hash: str,
        models: list[BenchModelSpec],
        tasks: list[BenchTaskDef],
        meta: dict[str, Any] | None = None,
    ) -> str:
        sid = f"bench_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        now = time.time()
        clean_title = title.strip() or f"Benchmark {pack.upper()} · {len(models)} modelli"
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO bench_sessions (
                    session_id, title, status, pack, seed, ctx_size, temperature,
                    max_tokens, repeats, suite_version, suite_hash, meta_json, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    sid, clean_title, "created", pack, int(seed), int(ctx_size), float(temperature),
                    int(max_tokens), max(1, int(repeats)), suite_version, suite_hash,
                    json.dumps(meta or {}, ensure_ascii=False), now, now,
                ),
            )
            for idx, m in enumerate(models):
                self._conn.execute(
                    """
                    INSERT INTO bench_models (
                        session_id, model_key, display_name, kind, local_id, provider,
                        cloud_model_id, engine, quant, params_b, size_bytes, vision, ord_idx
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        sid, m.model_key, m.display_name, m.kind, m.local_id, m.provider,
                        m.cloud_model_id, m.engine, m.quant, float(m.params_b), int(m.size_bytes),
                        1 if m.vision else 0, idx,
                    ),
                )
            for idx, t in enumerate(tasks):
                self._conn.execute(
                    "INSERT INTO bench_tasks (session_id, task_id, ord_idx, task_json) VALUES (?,?,?,?)",
                    (sid, t.task_id, idx, t.model_dump_json()),
                )
            self._conn.commit()
        return sid

    @staticmethod
    def classify_profile(pack: str, pillars: list[str], suite_version: str = "") -> str:
        pset = {p.lower() for p in pillars if p}
        if pset and pset.issubset({"blender_3d", "threejs"}):
            return "3d_only"
        if pack == "full" and str(suite_version).startswith("3."):
            return "full_v3"
        if pack in ("quick", "standard", "full"):
            return pack
        return "custom"

    def list_sessions(self, limit: int = 80, *, include_comparisons: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM bench_sessions ORDER BY created_at DESC LIMIT ?", (int(limit),)
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                meta = json.loads(r["meta_json"] or "{}")
                if not include_comparisons and meta.get("is_comparison"):
                    continue
                sid = str(r["session_id"])
                m_rows = self._conn.execute(
                    "SELECT display_name FROM bench_models WHERE session_id=? ORDER BY ord_idx ASC", (sid,)
                ).fetchall()
                model_names = [str(mr["display_name"]) for mr in m_rows]
                m_cnt = len(model_names)
                t_rows_raw = self._conn.execute("SELECT task_json FROM bench_tasks WHERE session_id=? ORDER BY ord_idx ASC", (sid,)).fetchall()
                t_cnt = len(t_rows_raw)
                seen_pillars: list[str] = []
                for tr in t_rows_raw:
                    try:
                        pil = str(json.loads(tr["task_json"]).get("pillar") or "")
                        if pil and pil not in seen_pillars:
                            seen_pillars.append(pil)
                    except Exception:
                        pass
                r_cnt = self._conn.execute(
                    "SELECT COUNT(DISTINCT model_key || '|' || task_id) FROM bench_results WHERE session_id=?", (sid,)
                ).fetchone()[0]
                top_row = self._conn.execute(
                    """
                    SELECT m.display_name, AVG(CASE WHEN res.status='error' THEN 0.0 ELSE res.effective_score END) AS avg_s
                    FROM bench_results res
                    JOIN bench_models m ON m.session_id = res.session_id AND m.model_key = res.model_key
                    WHERE res.session_id=? AND (res.effective_score IS NOT NULL OR res.status='error')
                    GROUP BY res.model_key
                    ORDER BY avg_s DESC LIMIT 1
                    """,
                    (sid,),
                ).fetchone()
                out.append(
                    {
                        "session_id": sid,
                        "title": str(r["title"]),
                        "status": str(r["status"]),
                        "pack": str(r["pack"]),
                        "profile_id": self.classify_profile(str(r["pack"]), seen_pillars, str(r["suite_version"] or "")),
                        "seed": int(r["seed"]),
                        "ctx_size": int(r["ctx_size"]),
                        "temperature": float(r["temperature"]),
                        "max_tokens": int(r["max_tokens"]),
                        "repeats": int(r["repeats"]),
                        "suite_version": str(r["suite_version"]),
                        "suite_hash": str(r["suite_hash"]),
                        "meta": meta,
                        "created_at": float(r["created_at"]),
                        "updated_at": float(r["updated_at"]),
                        "model_count": int(m_cnt),
                        "models": model_names,
                        "task_count": int(t_cnt),
                        "pillars": seen_pillars,
                        "completed_cells": int(r_cnt),
                        "total_cells": int(m_cnt) * int(t_cnt),
                        "top_model": str(top_row["display_name"]) if top_row else None,
                        "top_score": round(float(top_row["avg_s"]) * 100.0, 1) if (top_row and top_row["avg_s"] is not None) else None,
                    }
                )
            return out

    def build_global_bundle(
        self, profile: str = "auto"
    ) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]] | None:
        """Auto-aggregate latest scans of EVERY distinct model for the selected test profile."""
        real_sessions = [s for s in self.list_sessions(limit=200, include_comparisons=False) if s["completed_cells"] > 0]
        if not real_sessions:
            return None

        by_profile: dict[str, list[dict[str, Any]]] = {}
        for s in real_sessions:
            by_profile.setdefault(s["profile_id"], []).append(s)

        profile_order = ["full_v3", "full", "standard", "quick", "3d_only", "custom"]
        available_profiles: list[dict[str, Any]] = []
        for pid in profile_order:
            slist = by_profile.get(pid)
            if not slist:
                continue
            distinct_models: set[str] = set()
            for s in slist:
                for mn in s.get("models", []):
                    distinct_models.add(mn)
            newest = slist[0]
            available_profiles.append(
                {
                    "profile_id": pid,
                    "pack": newest["pack"],
                    "task_count": newest["task_count"],
                    "pillars": newest["pillars"],
                    "model_count": len(distinct_models),
                    "scan_count": len(slist),
                }
            )

        if not available_profiles:
            return None

        chosen_pid = profile if (profile in by_profile) else max(
            available_profiles,
            key=lambda p: (
                p["profile_id"] == "full_v3",
                p["profile_id"] == "full",
                p["model_count"],
                p["scan_count"],
            ),
        )["profile_id"]

        # Process oldest -> newest so latest scan of each model cleanly wins (unless newest only errored where older succeeded)
        matching = list(reversed(by_profile[chosen_pid]))
        merged_models: dict[str, dict[str, Any]] = {}
        merged_tasks: dict[str, dict[str, Any]] = {}
        merged_results: dict[tuple[str, str, int], dict[str, Any]] = {}
        newest_sess: dict[str, Any] | None = None

        for s_item in matching:
            bundle = self.get_session_bundle(s_item["session_id"])
            if not bundle:
                continue
            sess, models, tasks, results = bundle
            newest_sess = sess
            for t in tasks:
                merged_tasks[t["task_id"]] = t
            for m in models:
                merged_models[m["model_key"]] = m
            for r in results:
                key = (r["model_key"], r["task_id"], int(r["repeat_idx"]))
                prev = merged_results.get(key)
                if prev is None:
                    merged_results[key] = r
                else:
                    # Prefer a valid completed result over a pure connection error if same model was rescanned
                    if r["status"] == "error" and prev["status"] != "error":
                        continue
                    if r["created_at"] >= prev["created_at"]:
                        merged_results[key] = r

        # Keep only models that actually have >= 1 recorded result (no 0%-pending ghosts from cancelled runs)
        active_mkeys = {mk for (mk, _tid, _rep) in merged_results.keys()}
        merged_models = {mk: m for mk, m in merged_models.items() if mk in active_mkeys}

        if not newest_sess or not merged_models or not merged_tasks:
            return None

        # Keep task ordering deterministic from the newest session's task list + any extras
        newest_bundle = self.get_session_bundle(by_profile[chosen_pid][0]["session_id"])
        ordered_tasks = list(newest_bundle[2]) if newest_bundle else list(merged_tasks.values())
        seen_tids = {t["task_id"] for t in ordered_tasks}
        for tid, t in merged_tasks.items():
            if tid not in seen_tids:
                ordered_tasks.append(t)

        virtual_session = {
            **newest_sess,
            "session_id": f"global:{chosen_pid}",
            "title": f"Classifica Unificata · {len(merged_models)} modelli",
            "status": "completed",
            "profile_id": chosen_pid,
            "meta": {
                **(newest_sess.get("meta") or {}),
                "is_global": True,
                "profile_id": chosen_pid,
                "source_scan_count": len(matching),
            },
        }
        return (
            virtual_session,
            list(merged_models.values()),
            ordered_tasks,
            list(merged_results.values()),
            available_profiles,
        )

    def get_session_bundle(self, session_id: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]] | None:
        with self._lock:
            sr = self._conn.execute("SELECT * FROM bench_sessions WHERE session_id=?", (session_id,)).fetchone()
            if not sr:
                return None
            session = {
                "session_id": str(sr["session_id"]),
                "title": str(sr["title"]),
                "status": str(sr["status"]),
                "pack": str(sr["pack"]),
                "seed": int(sr["seed"]),
                "ctx_size": int(sr["ctx_size"]),
                "temperature": float(sr["temperature"]),
                "max_tokens": int(sr["max_tokens"]),
                "repeats": int(sr["repeats"]),
                "suite_version": str(sr["suite_version"]),
                "suite_hash": str(sr["suite_hash"]),
                "meta": json.loads(sr["meta_json"] or "{}"),
                "created_at": float(sr["created_at"]),
                "updated_at": float(sr["updated_at"]),
            }
            m_rows = self._conn.execute(
                "SELECT * FROM bench_models WHERE session_id=? ORDER BY ord_idx ASC", (session_id,)
            ).fetchall()
            models = [
                {
                    "model_key": str(m["model_key"]),
                    "display_name": str(m["display_name"]),
                    "kind": str(m["kind"]),
                    "local_id": m["local_id"],
                    "provider": m["provider"],
                    "cloud_model_id": m["cloud_model_id"],
                    "engine": str(m["engine"]),
                    "quant": str(m["quant"]),
                    "params_b": float(m["params_b"]),
                    "size_bytes": int(m["size_bytes"]),
                    "vision": bool(m["vision"]),
                }
                for m in m_rows
            ]
            t_rows = self._conn.execute(
                "SELECT task_json FROM bench_tasks WHERE session_id=? ORDER BY ord_idx ASC", (session_id,)
            ).fetchall()
            tasks = [json.loads(t["task_json"]) for t in t_rows]
            r_rows = self._conn.execute(
                "SELECT * FROM bench_results WHERE session_id=? ORDER BY created_at ASC", (session_id,)
            ).fetchall()
            results = [self._row_to_result_dict(r) for r in r_rows]
            return session, models, tasks, results

    def _row_to_result_dict(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "session_id": str(r["session_id"]),
            "model_key": str(r["model_key"]),
            "task_id": str(r["task_id"]),
            "repeat_idx": int(r["repeat_idx"]),
            "pillar": str(r["pillar"]),
            "status": str(r["status"]),
            "auto_score": float(r["auto_score"]) if r["auto_score"] is not None else None,
            "human_stars": int(r["human_stars"]) if r["human_stars"] is not None else None,
            "human_note": str(r["human_note"] or ""),
            "effective_score": float(r["effective_score"]) if r["effective_score"] is not None else None,
            "failure_kind": r["failure_kind"],
            "summary": str(r["summary"] or ""),
            "checks": json.loads(r["checks_json"] or "[]"),
            "raw_output": str(r["raw_output"] or ""),
            "reasoning_output": str(r["reasoning_output"] or ""),
            "extracted_code": str(r["extracted_code"] or ""),
            "duration_ms": float(r["duration_ms"] or 0.0),
            "ttft_ms": float(r["ttft_ms"]) if r["ttft_ms"] is not None else None,
            "decode_tps": float(r["decode_tps"]) if r["decode_tps"] is not None else None,
            "prefill_tps": float(r["prefill_tps"]) if r["prefill_tps"] is not None else None,
            "prompt_tokens": int(r["prompt_tokens"] or 0),
            "output_tokens": int(r["output_tokens"] or 0),
            "vram_used_mib": float(r["vram_used_mib"]) if r["vram_used_mib"] is not None else None,
            "spill_mib": float(r["spill_mib"]) if r["spill_mib"] is not None else None,
            "cost_usd": float(r["cost_usd"] or 0.0),
            "artifacts": json.loads(r["artifacts_json"] or "{}"),
            "created_at": float(r["created_at"] or 0.0),
        }

    def save_result(self, res: BenchTaskResult) -> None:
        now = res.created_at or time.time()
        with self._lock:
            # Preserve existing human vote if re-running a cell
            prev = self._conn.execute(
                "SELECT human_stars, human_note FROM bench_results WHERE session_id=? AND model_key=? AND task_id=? AND repeat_idx=?",
                (res.session_id, res.model_key, res.task_id, res.repeat_idx),
            ).fetchone()
            stars = res.human_stars if res.human_stars is not None else (int(prev["human_stars"]) if (prev and prev["human_stars"] is not None) else None)
            note = res.human_note or (str(prev["human_note"]) if prev else "")
            eff = compute_effective_score(res.auto_score, stars)

            self._conn.execute(
                """
                INSERT INTO bench_results (
                    session_id, model_key, task_id, repeat_idx, pillar, status, auto_score,
                    human_stars, human_note, effective_score, failure_kind, summary, checks_json,
                    raw_output, reasoning_output, extracted_code, duration_ms, ttft_ms, decode_tps,
                    prefill_tps, prompt_tokens, output_tokens, vram_used_mib, spill_mib, cost_usd,
                    artifacts_json, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(session_id, model_key, task_id, repeat_idx) DO UPDATE SET
                    status=excluded.status, auto_score=excluded.auto_score,
                    human_stars=excluded.human_stars, human_note=excluded.human_note,
                    effective_score=excluded.effective_score, failure_kind=excluded.failure_kind,
                    summary=excluded.summary, checks_json=excluded.checks_json,
                    raw_output=excluded.raw_output, reasoning_output=excluded.reasoning_output,
                    extracted_code=excluded.extracted_code, duration_ms=excluded.duration_ms,
                    ttft_ms=excluded.ttft_ms, decode_tps=excluded.decode_tps,
                    prefill_tps=excluded.prefill_tps, prompt_tokens=excluded.prompt_tokens,
                    output_tokens=excluded.output_tokens, vram_used_mib=excluded.vram_used_mib,
                    spill_mib=excluded.spill_mib, cost_usd=excluded.cost_usd,
                    artifacts_json=excluded.artifacts_json, created_at=excluded.created_at
                """,
                (
                    res.session_id, res.model_key, res.task_id, res.repeat_idx, res.pillar, res.status,
                    res.auto_score, stars, note, eff, res.failure_kind, res.summary,
                    json.dumps([c.model_dump() if isinstance(c, CheckDetail) else c for c in res.checks], ensure_ascii=False),
                    res.raw_output, res.reasoning_output, res.extracted_code, res.duration_ms,
                    res.ttft_ms, res.decode_tps, res.prefill_tps, res.prompt_tokens, res.output_tokens,
                    res.vram_used_mib, res.spill_mib, res.cost_usd,
                    json.dumps(res.artifacts, ensure_ascii=False), now,
                ),
            )
            self._conn.execute("UPDATE bench_sessions SET updated_at=? WHERE session_id=?", (now, res.session_id))
            self._conn.commit()

    def set_vote(self, session_id: str, model_key: str, task_id: str, stars: int | None, note: str = "") -> bool:
        with self._lock:
            rows = self._conn.execute(
                "SELECT repeat_idx, auto_score FROM bench_results WHERE session_id=? AND model_key=? AND task_id=?",
                (session_id, model_key, task_id),
            ).fetchall()
            if not rows:
                return False
            clean_stars = stars if (stars is not None and 1 <= stars <= 5) else None
            for r in rows:
                auto = float(r["auto_score"]) if r["auto_score"] is not None else None
                eff = compute_effective_score(auto, clean_stars)
                self._conn.execute(
                    "UPDATE bench_results SET human_stars=?, human_note=?, effective_score=? WHERE session_id=? AND model_key=? AND task_id=? AND repeat_idx=?",
                    (clean_stars, note, eff, session_id, model_key, task_id, int(r["repeat_idx"])),
                )
            self._conn.execute("UPDATE bench_sessions SET updated_at=? WHERE session_id=?", (time.time(), session_id))
            self._conn.commit()
            return True

    def patch_session(self, session_id: str, *, status: str | None = None, title: str | None = None) -> bool:
        with self._lock:
            cur = self._conn.execute("SELECT session_id FROM bench_sessions WHERE session_id=?", (session_id,)).fetchone()
            if not cur:
                return False
            if status is not None:
                self._conn.execute("UPDATE bench_sessions SET status=?, updated_at=? WHERE session_id=?", (status, time.time(), session_id))
            if title is not None and title.strip():
                self._conn.execute("UPDATE bench_sessions SET title=?, updated_at=? WHERE session_id=?", (title.strip(), time.time(), session_id))
            self._conn.commit()
            return True

    def delete_session(self, session_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM bench_sessions WHERE session_id=?", (session_id,))
            self._conn.execute("DELETE FROM bench_models WHERE session_id=?", (session_id,))
            self._conn.execute("DELETE FROM bench_tasks WHERE session_id=?", (session_id,))
            self._conn.execute("DELETE FROM bench_results WHERE session_id=?", (session_id,))
            self._conn.commit()
        sdir = self.artifacts_root / session_id
        if sdir.is_dir():
            shutil.rmtree(sdir, ignore_errors=True)
        return cur.rowcount > 0

    def merge_sessions(self, session_ids: list[str], title: str = "") -> str:
        """Compare models tested in separate sessions sharing identical suite_version + suite_hash + seed."""
        if len(session_ids) < 2:
            raise ValueError("Seleziona almeno 2 sessioni da confrontare.")
        bundles = []
        for sid in session_ids:
            b = self.get_session_bundle(sid)
            if not b:
                raise ValueError(f"Sessione non trovata: {sid}")
            bundles.append(b)

        ref_sess = bundles[0][0]
        for sess, _, _, _ in bundles[1:]:
            if sess["suite_version"] != ref_sess["suite_version"] or sess["suite_hash"] != ref_sess["suite_hash"] or sess["seed"] != ref_sess["seed"]:
                raise ValueError(
                    f"Sessioni incompatibili: '{sess['title']}' usa suite/hash/seed diversi "
                    f"({sess['suite_version']}/{sess['suite_hash']}/seed={sess['seed']} vs "
                    f"{ref_sess['suite_version']}/{ref_sess['suite_hash']}/seed={ref_sess['seed']})."
                )

        # Deduplicate models keeping newest results
        merged_models: dict[str, BenchModelSpec] = {}
        merged_results: dict[tuple[str, str, int], dict[str, Any]] = {}
        sampling_diffs: list[str] = []
        for sess, models, _, results in bundles:
            if sess["ctx_size"] != ref_sess["ctx_size"] or abs(sess["temperature"] - ref_sess["temperature"]) > 1e-6:
                sampling_diffs.append(f"{sess['title']}: ctx={sess['ctx_size']}, T={sess['temperature']}")
            for m in models:
                merged_models[m["model_key"]] = BenchModelSpec(**m)
            for r in results:
                key = (r["model_key"], r["task_id"], int(r["repeat_idx"]))
                prev = merged_results.get(key)
                if prev is None or r["created_at"] >= prev["created_at"]:
                    merged_results[key] = r

        tasks = [BenchTaskDef(**t) for t in bundles[0][2]]
        new_title = title.strip() or f"Confronto ({len(merged_models)} modelli · seed {ref_sess['seed']})"
        new_sid = self.create_session(
            title=new_title,
            pack=ref_sess["pack"],
            seed=ref_sess["seed"],
            ctx_size=ref_sess["ctx_size"],
            temperature=ref_sess["temperature"],
            max_tokens=ref_sess["max_tokens"],
            repeats=ref_sess["repeats"],
            suite_version=ref_sess["suite_version"],
            suite_hash=ref_sess["suite_hash"],
            models=list(merged_models.values()),
            tasks=tasks,
            meta={"is_comparison": True, "source_sessions": session_ids, "sampling_diffs": sampling_diffs},
        )
        for r in merged_results.values():
            self.save_result(
                BenchTaskResult(
                    session_id=new_sid,
                    model_key=r["model_key"],
                    task_id=r["task_id"],
                    repeat_idx=int(r["repeat_idx"]),
                    pillar=r["pillar"],
                    status=r["status"],
                    auto_score=r["auto_score"],
                    human_stars=r["human_stars"],
                    human_note=r["human_note"],
                    effective_score=r["effective_score"],
                    failure_kind=r["failure_kind"],
                    summary=r["summary"],
                    checks=[CheckDetail(**c) for c in r["checks"]],
                    raw_output=r["raw_output"],
                    reasoning_output=r["reasoning_output"],
                    extracted_code=r["extracted_code"],
                    duration_ms=r["duration_ms"],
                    ttft_ms=r["ttft_ms"],
                    decode_tps=r["decode_tps"],
                    prefill_tps=r["prefill_tps"],
                    prompt_tokens=r["prompt_tokens"],
                    output_tokens=r["output_tokens"],
                    vram_used_mib=r["vram_used_mib"],
                    spill_mib=r["spill_mib"],
                    cost_usd=r["cost_usd"],
                    artifacts=r["artifacts"],
                    created_at=r["created_at"],
                )
            )
        self.patch_session(new_sid, status="completed")
        return new_sid
