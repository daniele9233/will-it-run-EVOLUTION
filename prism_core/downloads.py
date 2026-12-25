"""Safe Resumable Download Manager with Disk-Safety Gate & SHA-256 Verification.

Saves GGUF files directly into Prism's local model directory (`<models_dir>/<publisher>/<repo>/<file>`)
so Prism's native Rust `llama-server` uses them immediately — ZERO LM Studio dependency!
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

from .hardware import free_bytes_for_path
from .paths import core_db_path, default_models_dir

DownloadStatus = Literal["queued", "downloading", "paused", "verifying", "completed", "failed", "cancelled"]

DEFAULT_RESERVE_GB = 15.0


class DiskPlan(BaseModel):
    allowed: bool
    target_dir: str
    drive: str
    size_gb: float
    free_gb: float
    reserve_gb: float
    free_after_gb: float
    reason: str
    suggested_max_gb: float


class VisionFile(BaseModel):
    """The separate GGUF (`mmproj`) without which a model cannot read pictures."""

    filename: str
    size_bytes: int
    size_gb: float
    download_url: str
    sha256: str | None = None


class DownloadRecord(BaseModel):
    id: str
    repo: str
    filename: str
    quant: str
    url: str
    target_dir: str
    target_path: str
    size_bytes: int
    downloaded_bytes: int = 0
    progress_pct: float = 0.0
    speed_mbps: float = 0.0
    eta_seconds: float | None = None
    sha256_expected: str | None = None
    sha256_actual: str | None = None
    status: DownloadStatus = "queued"
    error: str | None = None
    created_at: float = 0.0
    updated_at: float = 0.0


def plan_download(
    target_dir: str | Path,
    size_bytes: int,
    *,
    reserve_gb: float = DEFAULT_RESERVE_GB,
) -> DiskPlan:
    """Refuse any download that would breach the drive's mandatory safety reserve."""
    path = Path(target_dir).expanduser()
    probe = path if path.exists() else path.parent
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    free_b = free_bytes_for_path(probe)
    size_gb = round(max(0, size_bytes) / (1024**3), 2)
    if free_b is None:
        return DiskPlan(
            allowed=True,
            target_dir=str(path),
            drive=str(probe.drive or "/"),
            size_gb=size_gb,
            free_gb=0.0,
            reserve_gb=reserve_gb,
            free_after_gb=0.0,
            reason="Spazio disco non leggibile; download consentito con cautela.",
            suggested_max_gb=0.0,
        )
    free_gb = round(free_b / (1024**3), 2)
    free_after = round(free_gb - size_gb, 2)
    max_safe = round(max(0.0, free_gb - reserve_gb), 2)
    allowed = free_after >= reserve_gb
    if allowed:
        reason = f"Spazio sufficiente: {free_gb:.1f} GiB liberi -> {free_after:.1f} GiB residui (riserva {reserve_gb:.0f} GiB rispettata)."
    else:
        reason = (
            f"BLOCCATO (Disk-Safety Gate): servono {size_gb:.2f} GiB ma resterebbero {free_after:.2f} GiB "
            f"(sotto la riserva minima di {reserve_gb:.0f} GiB). Scegli una quantizzazione <= {max_safe:.1f} GiB o un altro disco."
        )
    return DiskPlan(
        allowed=allowed,
        target_dir=str(path),
        drive=str(probe.drive or "/"),
        size_gb=size_gb,
        free_gb=free_gb,
        reserve_gb=reserve_gb,
        free_after_gb=free_after,
        reason=reason,
        suggested_max_gb=max_safe,
    )


def _safe_filename(name: str) -> str:
    clean = Path(name).name.strip()
    clean = re.sub(r'[<>:"/\\|?*]+', "_", clean)
    if not clean or clean in (".", ".."):
        raise ValueError("Nome file non valido.")
    return clean


class DownloadManager:
    """Thread-safe persistent download queue with pause, resume, cancel, retry & SHA-256."""

    def __init__(
        self,
        *,
        db_path: Path | None = None,
        models_dir: Path | None = None,
        reserve_gb: float = DEFAULT_RESERVE_GB,
    ) -> None:
        self.db_path = db_path or core_db_path()
        self.models_dir = models_dir or default_models_dir()
        self.reserve_gb = reserve_gb
        self._lock = threading.RLock()
        self._flags: dict[str, str] = {}  # id -> "pause" | "cancel"
        self._threads: dict[str, threading.Thread] = {}
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_db()

    def _init_db(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS prism_downloads (
                    id TEXT PRIMARY KEY,
                    repo TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    quant TEXT NOT NULL,
                    url TEXT NOT NULL,
                    target_dir TEXT NOT NULL,
                    target_path TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    downloaded_bytes INTEGER NOT NULL DEFAULT 0,
                    speed_mbps REAL NOT NULL DEFAULT 0.0,
                    sha256_expected TEXT,
                    sha256_actual TEXT,
                    status TEXT NOT NULL,
                    error TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            # Mark interrupted downloads from a prior app exit as paused (resumable!)
            self._conn.execute(
                "UPDATE prism_downloads SET status = 'paused', speed_mbps = 0 WHERE status IN ('downloading', 'verifying')"
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            for did in list(self._flags.keys()):
                self._flags[did] = "pause"
            for did in list(self._threads.keys()):
                self._flags[did] = "pause"
        for th in list(self._threads.values()):
            th.join(timeout=2.0)
        with self._lock:
            self._conn.close()

    def _row_to_record(self, r: sqlite3.Row) -> DownloadRecord:
        sz = int(r["size_bytes"])
        dl = int(r["downloaded_bytes"])
        spd = float(r["speed_mbps"] or 0.0)
        pct = round(100.0 * min(1.0, dl / sz), 1) if sz > 0 else 0.0
        eta = round(((sz - dl) / (1024 * 1024)) / spd, 1) if (spd > 0.01 and sz > dl and r["status"] == "downloading") else None
        return DownloadRecord(
            id=str(r["id"]),
            repo=str(r["repo"]),
            filename=str(r["filename"]),
            quant=str(r["quant"]),
            url=str(r["url"]),
            target_dir=str(r["target_dir"]),
            target_path=str(r["target_path"]),
            size_bytes=sz,
            downloaded_bytes=dl,
            progress_pct=pct,
            speed_mbps=round(spd, 2),
            eta_seconds=eta,
            sha256_expected=r["sha256_expected"],
            sha256_actual=r["sha256_actual"],
            status=r["status"],
            error=r["error"],
            created_at=float(r["created_at"]),
            updated_at=float(r["updated_at"]),
        )

    def list_downloads(self) -> list[DownloadRecord]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM prism_downloads ORDER BY created_at DESC LIMIT 80").fetchall()
            return [self._row_to_record(r) for r in rows]

    def get(self, download_id: str) -> DownloadRecord | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM prism_downloads WHERE id = ?", (download_id,)).fetchone()
            return self._row_to_record(row) if row else None

    def _folder_for(self, repo: str, target_dir: str | Path | None) -> Path:
        base_dir = Path(target_dir).expanduser().resolve() if target_dir else self.models_dir
        repo_parts = [re.sub(r"[^A-Za-z0-9._-]+", "_", p) for p in repo.strip("/").split("/")[:2] if p]
        return base_dir.joinpath(*repo_parts) if repo_parts else base_dir

    def _has_vision(self, folder: Path) -> bool:
        """Is a vision file in this folder, or on its way? All the sizes of a model share one."""
        if any(folder.glob("*mmproj*.gguf")):
            return True
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM prism_downloads WHERE target_dir = ? AND lower(filename) LIKE '%mmproj%' "
                "AND status IN ('queued', 'downloading', 'paused', 'verifying') LIMIT 1",
                (str(folder),),
            ).fetchone()
        return row is not None

    def enqueue_model(
        self,
        *,
        repo: str,
        filename: str,
        url: str,
        size_bytes: int,
        vision: VisionFile | None = None,
        quant: str = "Q4_K_M",
        sha256: str | None = None,
        target_dir: str | Path | None = None,
        reserve_gb: float | None = None,
        start_immediately: bool = True,
    ) -> tuple[list[DownloadRecord], DiskPlan]:
        """Queue a model and, if it reads pictures, its vision file: both or neither, within the disk reserve."""
        folder = self._folder_for(repo, target_dir)
        wanted: list[dict[str, Any]] = [{"filename": filename, "url": url, "size_bytes": size_bytes, "quant": quant, "sha256": sha256}]
        if vision is not None and not self._has_vision(folder):
            here = folder / _safe_filename(filename)
            if here.is_file() and here.stat().st_size == size_bytes:
                wanted.clear()  # downloaded before Prism fetched vision too: only that part is missing
            wanted.append({"filename": vision.filename, "url": vision.download_url, "size_bytes": vision.size_bytes,
                           "quant": "visione", "sha256": vision.sha256})
        reserve = reserve_gb if reserve_gb is not None else self.reserve_gb
        plan = plan_download(folder, sum(item["size_bytes"] for item in wanted), reserve_gb=reserve)
        if not plan.allowed:
            return [], plan
        records = [self.enqueue(repo=repo, target_dir=target_dir, reserve_gb=reserve, start_immediately=start_immediately, **item)[0] for item in wanted]
        return [r for r in records if r is not None], plan

    def enqueue(
        self,
        *,
        repo: str,
        filename: str,
        url: str,
        size_bytes: int,
        quant: str = "Q4_K_M",
        sha256: str | None = None,
        target_dir: str | Path | None = None,
        reserve_gb: float | None = None,
        start_immediately: bool = True,
    ) -> tuple[DownloadRecord | None, DiskPlan]:
        safe_fn = _safe_filename(filename)
        dest_dir = self._folder_for(repo, target_dir)
        plan = plan_download(dest_dir, size_bytes, reserve_gb=reserve_gb if reserve_gb is not None else self.reserve_gb)
        if not plan.allowed:
            return None, plan

        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_path = dest_dir / safe_fn
        did = uuid.uuid4().hex[:12]
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO prism_downloads (
                    id, repo, filename, quant, url, target_dir, target_path,
                    size_bytes, downloaded_bytes, speed_mbps, sha256_expected,
                    status, error, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 0.0, ?, 'queued', NULL, ?, ?)
                """,
                (did, repo, safe_fn, quant, url, str(dest_dir), str(dest_path), int(size_bytes), sha256, now, now),
            )
            self._conn.commit()
            rec = self.get(did)
        if start_immediately and rec is not None:
            self._spawn(did)
            rec = self.get(did)
        return rec, plan

    def _spawn(self, download_id: str) -> None:
        with self._lock:
            existing = self._threads.get(download_id)
            if existing is not None and existing.is_alive():
                return
            self._flags.pop(download_id, None)
            th = threading.Thread(target=self._run_worker, args=(download_id,), daemon=True, name=f"prism-dl-{download_id}")
            self._threads[download_id] = th
            th.start()

    def _update(self, download_id: str, **fields: Any) -> None:
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [download_id]
        with self._lock:
            self._conn.execute(f"UPDATE prism_downloads SET {cols} WHERE id = ?", vals)
            self._conn.commit()

    def _run_worker(self, download_id: str) -> None:
        rec = self.get(download_id)
        if rec is None:
            return
        dest = Path(rec.target_path)
        part = dest.with_suffix(dest.suffix + ".part")
        dest.parent.mkdir(parents=True, exist_ok=True)

        offset = part.stat().st_size if part.is_file() else 0
        self._update(download_id, status="downloading", downloaded_bytes=offset, error=None)

        headers: dict[str, str] = {}
        if offset > 0:
            headers["Range"] = f"bytes={offset}-"

        try:
            with httpx.Client(timeout=httpx.Timeout(connect=15.0, read=60.0, write=30.0, pool=15.0), follow_redirects=True) as client:
                with client.stream("GET", rec.url, headers=headers) as resp:
                    if resp.status_code == 416 and offset >= rec.size_bytes and rec.size_bytes > 0:
                        pass  # already downloaded completely in .part
                    else:
                        resp.raise_for_status()
                        if resp.status_code == 200 and offset > 0:
                            # Server ignored Range header -> restart cleanly
                            offset = 0
                        total_sz = rec.size_bytes
                        cl = resp.headers.get("content-length")
                        if cl and cl.isdigit():
                            inferred = int(cl) + (offset if resp.status_code == 206 else 0)
                            if inferred > 0:
                                total_sz = inferred
                                self._update(download_id, size_bytes=total_sz)

                        mode = "ab" if (offset > 0 and resp.status_code == 206) else "wb"
                        downloaded = offset
                        t_last = time.perf_counter()
                        b_last = downloaded
                        with part.open(mode) as fh:
                            for chunk in resp.iter_bytes(chunk_size=256 * 1024):
                                flag = self._flags.get(download_id)
                                if flag == "cancel":
                                    fh.close()
                                    part.unlink(missing_ok=True)
                                    self._update(download_id, status="cancelled", speed_mbps=0.0)
                                    return
                                if flag == "pause":
                                    self._update(download_id, status="paused", downloaded_bytes=downloaded, speed_mbps=0.0)
                                    return
                                if not chunk:
                                    continue
                                fh.write(chunk)
                                downloaded += len(chunk)
                                now_t = time.perf_counter()
                                if now_t - t_last >= 0.35:
                                    spd = ((downloaded - b_last) / (1024 * 1024)) / max(0.05, now_t - t_last)
                                    self._update(download_id, downloaded_bytes=downloaded, speed_mbps=round(spd, 2))
                                    t_last = now_t
                                    b_last = downloaded
                        self._update(download_id, downloaded_bytes=downloaded, speed_mbps=0.0)

            # Optional SHA-256 verification (64-hex expected hash)
            actual_sha: str | None = None
            if rec.sha256_expected and len(rec.sha256_expected.strip()) == 64:
                self._update(download_id, status="verifying", speed_mbps=0.0)
                h = hashlib.sha256()
                with part.open("rb") as fh:
                    while True:
                        buf = fh.read(1024 * 1024)
                        if not buf:
                            break
                        h.update(buf)
                actual_sha = h.hexdigest().lower()
                if actual_sha != rec.sha256_expected.strip().lower():
                    part.unlink(missing_ok=True)
                    self._update(
                        download_id,
                        status="failed",
                        sha256_actual=actual_sha,
                        error=f"Checksum SHA-256 non valido (atteso {rec.sha256_expected[:12]}, trovato {actual_sha[:12]}).",
                    )
                    return

            os.replace(part, dest)
            final_sz = dest.stat().st_size
            self._update(
                download_id,
                status="completed",
                size_bytes=final_sz,
                downloaded_bytes=final_sz,
                sha256_actual=actual_sha,
                speed_mbps=0.0,
                error=None,
            )
        except Exception as exc:
            self._update(download_id, status="failed", speed_mbps=0.0, error=str(exc)[:300])

    def action(self, download_id: str, op: Literal["pause", "resume", "cancel", "retry", "delete"]) -> DownloadRecord | None:
        rec = self.get(download_id)
        if rec is None:
            return None
        if op == "pause":
            self._flags[download_id] = "pause"
            if rec.status == "queued":
                self._update(download_id, status="paused", speed_mbps=0.0)
        elif op == "cancel":
            self._flags[download_id] = "cancel"
            if rec.status in ("queued", "paused", "failed"):
                Path(rec.target_path + ".part").unlink(missing_ok=True)
                self._update(download_id, status="cancelled", speed_mbps=0.0)
        elif op in ("resume", "retry"):
            if rec.status in ("paused", "failed", "cancelled", "queued"):
                self._spawn(download_id)
        elif op == "delete":
            self._flags[download_id] = "cancel"
            Path(rec.target_path + ".part").unlink(missing_ok=True)
            with self._lock:
                self._conn.execute("DELETE FROM prism_downloads WHERE id = ?", (download_id,))
                self._conn.commit()
            return None
        return self.get(download_id)
