"""Smart VRAM Gateway: Real `VRAM(ctx)` Linear Learning + Windows `spill_probe` Anti-Spill.

Tracks real GPU memory consumption per model across loads in SQLite, learns each model's
true `VRAM(ctx) = fixed_mib + per_1k_mib * (ctx / 1000)` curve, chooses the maximum
non-spilling context before loading, and detects silent Windows NVIDIA DDR-RAM spill via
per-process `\\GPU Process Memory(*)\\Shared Usage` counters — ZERO LM Studio dependency!
"""

from __future__ import annotations

import json
import math
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from .fit import estimate_kv_cache_gb, parse_params_b, parse_quant, QUANT_TABLE
from .hardware import HardwareService, probe_model_spill_mib
from .paths import core_db_path

CONTEXT_STEP = 1024
MARGIN_MIB = 600.0
SPILL_THRESHOLD_MIB = 300.0
MIN_SPAN_TOKENS = 2048
MAX_POINTS = 10


class LoadPoint(BaseModel):
    ctx_size: int
    vram_mib: float
    spill_mib: float = 0.0
    tps: float | None = None
    ts: float = 0.0


class LearnedVramProfile(BaseModel):
    model_key: str
    fixed_mib: float
    per_1k_mib: float
    source: str = "estimated"  # "estimated" | "measured_1pt" | "learned_linear"
    points: list[LoadPoint] = Field(default_factory=list)
    last_spill_mib: float = 0.0
    updated_at: float = 0.0


class ContextPlan(BaseModel):
    model_key: str
    requested_ctx: int
    recommended_ctx: int
    free_vram_mib: float
    estimated_vram_mib: float
    margin_mib: float
    profile_source: str
    clamped: bool
    reason: str


class SpillCheckResult(BaseModel):
    model_key: str
    ctx_size: int
    spill_mib: float | None
    free_vram_mib: float
    spilling: bool
    strikes: int
    should_shrink: bool
    recommended_ctx: int
    message: str


def _floor_step(tokens: float) -> int:
    return max(0, int(math.floor(tokens / CONTEXT_STEP)) * CONTEXT_STEP)


def fit_linear_vram(points: list[LoadPoint], fallback_fixed: float, fallback_slope: float) -> tuple[float, float, str]:
    """Fit `VRAM(ctx) = fixed_mib + per_1k_mib * (ctx / 1000)` from non-spilling measurements."""
    clean = [p for p in points if p.vram_mib > 256.0 and p.spill_mib < SPILL_THRESHOLD_MIB]
    if not clean:
        return round(fallback_fixed, 1), round(fallback_slope, 2), "estimated"

    if len(clean) == 1:
        p = clean[0]
        slope = max(8.0, fallback_slope)
        fixed = max(256.0, p.vram_mib - slope * (p.ctx_size / 1000.0))
        return round(fixed, 1), round(slope, 2), "measured_1pt"

    xs = [p.ctx_size / 1000.0 for p in clean]
    ys = [p.vram_mib for p in clean]
    span = (max(xs) - min(xs)) * 1000.0
    if span < MIN_SPAN_TOKENS:
        avg_fixed = sum(y - fallback_slope * x for x, y in zip(xs, ys)) / len(clean)
        return round(max(256.0, avg_fixed), 1), round(fallback_slope, 2), "measured_1pt"

    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    num = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    den = sum((x - mean_x) ** 2 for x in xs)
    slope = (num / den) if den > 1e-6 else fallback_slope
    slope = max(6.0, min(512.0, slope))
    fixed = max(256.0, mean_y - slope * mean_x)
    return round(fixed, 1), round(slope, 2), "learned_linear"


class SmartVramGateway:
    """Persistent VRAM(ctx) learner + live Windows per-process spill watchdog."""

    def __init__(self, hardware: HardwareService, *, db_path: Path | None = None) -> None:
        self.hardware = hardware
        self.db_path = db_path or core_db_path()
        self._lock = threading.RLock()
        self._spill_strikes: dict[str, int] = {}
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_db()

    def _init_db(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS prism_vram_profiles (
                    model_key TEXT PRIMARY KEY,
                    fixed_mib REAL NOT NULL,
                    per_1k_mib REAL NOT NULL,
                    source TEXT NOT NULL,
                    points_json TEXT NOT NULL,
                    last_spill_mib REAL NOT NULL DEFAULT 0.0,
                    updated_at REAL NOT NULL
                )
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _default_estimate(
        self,
        model_key: str,
        *,
        size_bytes: int | None = None,
        params_b: float | None = None,
        quant: str | None = None,
        kv_quant: str = "q8_0",
    ) -> tuple[float, float]:
        p_b, _ = parse_params_b(model_key) if params_b is None else (params_b, params_b)
        q = parse_quant(model_key) if quant is None else quant.upper()
        bpp = QUANT_TABLE.get(q, QUANT_TABLE["Q4_K_M"])[0]
        w_mib = (size_bytes / (1024 * 1024)) if (size_bytes and size_bytes > 0) else (p_b * bpp * 1024.0)
        fixed_mib = round(w_mib + 420.0, 1)
        kv_1k_mib = round(estimate_kv_cache_gb(p_b, 1000, kv_quant=kv_quant) * 1024.0, 2)
        return fixed_mib, max(12.0, kv_1k_mib)

    def get_profile(
        self,
        model_key: str,
        *,
        size_bytes: int | None = None,
        params_b: float | None = None,
        quant: str | None = None,
    ) -> LearnedVramProfile:
        with self._lock:
            row = self._conn.execute("SELECT * FROM prism_vram_profiles WHERE model_key = ?", (model_key,)).fetchone()
        if row is not None:
            pts = [LoadPoint(**p) for p in json.loads(row["points_json"] or "[]")]
            return LearnedVramProfile(
                model_key=str(row["model_key"]),
                fixed_mib=float(row["fixed_mib"]),
                per_1k_mib=float(row["per_1k_mib"]),
                source=str(row["source"]),
                points=pts,
                last_spill_mib=float(row["last_spill_mib"]),
                updated_at=float(row["updated_at"]),
            )
        fixed, slope = self._default_estimate(model_key, size_bytes=size_bytes, params_b=params_b, quant=quant)
        return LearnedVramProfile(model_key=model_key, fixed_mib=fixed, per_1k_mib=slope, source="estimated")

    def list_profiles(self) -> list[LearnedVramProfile]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM prism_vram_profiles ORDER BY updated_at DESC LIMIT 60").fetchall()
        out: list[LearnedVramProfile] = []
        for row in rows:
            pts = [LoadPoint(**p) for p in json.loads(row["points_json"] or "[]")]
            out.append(
                LearnedVramProfile(
                    model_key=str(row["model_key"]),
                    fixed_mib=float(row["fixed_mib"]),
                    per_1k_mib=float(row["per_1k_mib"]),
                    source=str(row["source"]),
                    points=pts,
                    last_spill_mib=float(row["last_spill_mib"]),
                    updated_at=float(row["updated_at"]),
                )
            )
        return out

    def plan_context(
        self,
        model_key: str,
        *,
        requested_ctx: int = 32768,
        max_model_ctx: int = 131072,
        size_bytes: int | None = None,
        free_vram_mib_override: float | None = None,
        margin_mib: float = MARGIN_MIB,
        runtime_fits: bool = False,
    ) -> ContextPlan:
        """Choose the largest non-spilling context length based on live VRAM & learned VRAM(ctx).

        `runtime_fits`: the runtime splits the weights between VRAM and RAM by itself (llama.cpp `--fit on`),
        so weights larger than the free VRAM are no reason to cut the context: only the KV cache has to fit.
        """
        prof = self.get_profile(model_key, size_bytes=size_bytes)
        req = max(4096, min(int(requested_ctx), max(4096, int(max_model_ctx))))

        if free_vram_mib_override is not None:
            free_vram = float(free_vram_mib_override)
        else:
            live = self.hardware.live()
            free_vram = live.vram_free_mb if live.vram_total_mb > 0 else self.hardware.detect().budget.usable_vram_gb * 1024.0

        usable_mib = max(0.0, free_vram - margin_mib)
        est_at_req = round(prof.fixed_mib + prof.per_1k_mib * (req / 1000.0), 1)

        if free_vram <= 0:
            return ContextPlan(
                model_key=model_key,
                requested_ctx=req,
                recommended_ctx=min(req, 16384),
                free_vram_mib=0.0,
                estimated_vram_mib=est_at_req,
                margin_mib=margin_mib,
                profile_source=prof.source,
                clamped=req > 16384,
                reason="Nessuna VRAM GPU dedicata rilevata: contesto limitato per CPU/RAM.",
            )

        if runtime_fits:
            rec = max(4096, min(req, _floor_step(usable_mib / max(6.0, prof.per_1k_mib) * 1000.0)))
            return ContextPlan(
                model_key=model_key,
                requested_ctx=req,
                recommended_ctx=rec,
                free_vram_mib=round(free_vram, 1),
                estimated_vram_mib=round(min(usable_mib, prof.fixed_mib + prof.per_1k_mib * (rec / 1000.0)), 1),
                margin_mib=margin_mib,
                profile_source=prof.source,
                clamped=rec < req,
                reason=(
                    f"Contesto ridotto {req // 1024}K -> {rec // 1024}K: la cache della conversazione non entra in VRAM."
                    if rec < req
                    else f"Contesto {req // 1024}K rispettato: il runtime divide i pesi tra VRAM e RAM."
                ),
            )

        if est_at_req <= usable_mib:
            return ContextPlan(
                model_key=model_key,
                requested_ctx=req,
                recommended_ctx=req,
                free_vram_mib=round(free_vram, 1),
                estimated_vram_mib=est_at_req,
                margin_mib=margin_mib,
                profile_source=prof.source,
                clamped=False,
                reason=f"Entra in VRAM ({est_at_req:.0f} MiB <= {usable_mib:.0f} MiB liberi sicuri, profilo {prof.source}).",
            )

        left_for_kv = usable_mib - prof.fixed_mib
        if left_for_kv <= 0:
            rec = 4096
            reason = (
                f"Pesi stimati ({prof.fixed_mib:.0f} MiB) vicini alla VRAM libera ({free_vram:.0f} MiB): "
                "ridotto contesto a 4K per minimizzare spill in RAM."
            )
        else:
            rec = max(4096, min(req, _floor_step((left_for_kv / max(6.0, prof.per_1k_mib)) * 1000.0)))
            est_rec = round(prof.fixed_mib + prof.per_1k_mib * (rec / 1000.0), 1)
            reason = (
                f"Contesto auto-adattato {req // 1024}K -> {rec // 1024}K ({est_rec:.0f}/{usable_mib:.0f} MiB VRAM, "
                f"profilo {prof.source}) per evitare spill in RAM."
            )
            est_at_req = est_rec

        return ContextPlan(
            model_key=model_key,
            requested_ctx=req,
            recommended_ctx=rec,
            free_vram_mib=round(free_vram, 1),
            estimated_vram_mib=est_at_req,
            margin_mib=margin_mib,
            profile_source=prof.source,
            clamped=rec < req,
            reason=reason,
        )

    def record_load(
        self,
        model_key: str,
        *,
        ctx_size: int,
        vram_delta_mib: float,
        target_pid: int | None = None,
        spill_mib_override: float | None = None,
        measured_tps: float | None = None,
        size_bytes: int | None = None,
    ) -> dict[str, Any]:
        """Persist a real load measurement, refit `VRAM(ctx)`, and run Windows `spill_probe`."""
        spill = spill_mib_override if spill_mib_override is not None else (probe_model_spill_mib(target_pid=target_pid) or 0.0)
        existing = self.get_profile(model_key, size_bytes=size_bytes)
        fb_fixed, fb_slope = self._default_estimate(model_key, size_bytes=size_bytes)

        pts = list(existing.points)
        pts.append(
            LoadPoint(
                ctx_size=int(ctx_size),
                vram_mib=round(max(0.0, float(vram_delta_mib)), 1),
                spill_mib=round(max(0.0, float(spill)), 1),
                tps=round(float(measured_tps), 2) if measured_tps is not None else None,
                ts=time.time(),
            )
        )
        pts = pts[-MAX_POINTS:]

        fixed, slope, source = fit_linear_vram(pts, fb_fixed, fb_slope)
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO prism_vram_profiles (
                    model_key, fixed_mib, per_1k_mib, source, points_json, last_spill_mib, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(model_key) DO UPDATE SET
                    fixed_mib = excluded.fixed_mib,
                    per_1k_mib = excluded.per_1k_mib,
                    source = excluded.source,
                    points_json = excluded.points_json,
                    last_spill_mib = excluded.last_spill_mib,
                    updated_at = excluded.updated_at
                """,
                (model_key, fixed, slope, source, json.dumps([p.model_dump() for p in pts]), spill, now),
            )
            self._conn.commit()

        spilling = spill >= SPILL_THRESHOLD_MIB
        rec_ctx = max(4096, _floor_step(ctx_size * 0.55)) if spilling else ctx_size
        return {
            "profile": LearnedVramProfile(
                model_key=model_key,
                fixed_mib=fixed,
                per_1k_mib=slope,
                source=source,
                points=pts,
                last_spill_mib=spill,
                updated_at=now,
            ).model_dump(),
            "spilling": spilling,
            "spill_mib": spill,
            "should_shrink": spilling and ctx_size > 4096,
            "recommended_ctx": rec_ctx,
        }

    def check_spill(
        self,
        model_key: str,
        *,
        ctx_size: int,
        target_pid: int | None = None,
        spill_mib_override: float | None = None,
    ) -> SpillCheckResult:
        """Two-strike live spill check while a model is running (avoids transient false positives)."""
        live = self.hardware.live(include_spill=False)
        spill = spill_mib_override if spill_mib_override is not None else probe_model_spill_mib(target_pid=target_pid)
        spilling = spill is not None and spill >= SPILL_THRESHOLD_MIB
        with self._lock:
            if spilling:
                strikes = self._spill_strikes.get(model_key, 0) + 1
                self._spill_strikes[model_key] = strikes
            else:
                strikes = 0
                self._spill_strikes[model_key] = 0

        should_shrink = spilling and strikes >= 2 and ctx_size > 4096
        rec_ctx = max(4096, _floor_step(ctx_size * 0.5)) if should_shrink else ctx_size
        if spill is None:
            msg = "Contatore GPU Shared Memory non disponibile."
        elif should_shrink:
            msg = f"VRAM SPILL confermato ({spill:.0f} MiB in RAM di sistema, {strikes}x): consigliato reload a {rec_ctx // 1024}K."
        elif spilling:
            msg = f"Avviso spill VRAM ({spill:.0f} MiB in RAM di sistema — controllo {strikes}/2)."
        else:
            msg = f"Nessuno spill in RAM di sistema ({spill:.0f} MiB shared, {live.vram_free_mb:.0f} MiB VRAM liberi)."

        return SpillCheckResult(
            model_key=model_key,
            ctx_size=ctx_size,
            spill_mib=spill,
            free_vram_mib=live.vram_free_mb,
            spilling=spilling,
            strikes=strikes,
            should_shrink=should_shrink,
            recommended_ctx=rec_ctx,
            message=msg,
        )
