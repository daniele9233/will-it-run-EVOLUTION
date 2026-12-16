"""Real Measured Model Benchmarks & Hardware Recommendation Advisor.

Stores actual measured decode speeds (tok/s), TTFT, VRAM usage, and spill per model in SQLite
(`model_benchmarks`), runs live micro-benchmarks against Prism's local OpenAI-compatible runtime
(`llama-server`, `qwen4_fast`, `Strata`), and computes ranked best-model / best-engine /
best-quant recommendations for the user's real GPU & RAM.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, Field

from .catalog import CatalogService, detect_qwen4_fast
from .fit import QUANT_TABLE, analyze_fit, parse_params_b, parse_quant
from .hardware import HardwareService, probe_model_spill_mib
from .paths import core_db_path, default_models_dir

_BENCH_PROMPT = (
    "Write a concise, clean Python function `merge_intervals(intervals)` that merges overlapping "
    "[start, end] pairs and briefly explain its time complexity in two short sentences."
)

# Candidate quants ordered from highest quality to most compact for automatic optimal-quant selection.
_AUTO_QUANT_ORDER: tuple[str, ...] = (
    "Q6_K",
    "Q5_K_M",
    "IQ4_NL",
    "Q4_K_M",
    "IQ4_XS",
    "Q3_K_M",
    "IQ3_S",
)


class MeasuredBenchmark(BaseModel):
    model_id: str
    model_name: str
    measured_tps: float
    ttft_ms: float | None = None
    prefill_tps: float | None = None
    prompt_tokens: int = 0
    output_tokens: int = 0
    ctx_size: int = 16384
    vram_used_mib: float | None = None
    spill_mib: float | None = None
    engine: str = "llama.cpp"
    source: str = "benchmark"  # "benchmark" | "chat"
    measured_at: float = 0.0


class HardwareRecommendation(BaseModel):
    rank: int
    tier: str
    name: str
    repo: str
    installed: bool = False
    installed_id: str | None = None
    params_b: float
    active_params_b: float
    best_quant: str
    quality_pct: float
    quality_label: str
    best_engine: str
    engine_required: bool = False
    engine_note: str
    tokens_per_sec: float
    measured: bool = False
    measured_ttft_ms: float | None = None
    vram_gb: float
    recommended_ctx: int
    verdict: str
    score: int
    vision: bool = False
    reasoning: bool = False
    alignment: str = "standard"


class HardwareRecommendResponse(BaseModel):
    scanned_at: float
    gpu_name: str
    usable_vram_gb: float
    total_vram_gb: float
    usable_ram_gb: float
    gpu_bandwidth_gbps: float
    best_overall_engine: str
    best_overall_reason: str
    qwen4_fast_available: bool
    installed_count: int
    measured_count: int
    recommendations: list[HardwareRecommendation] = Field(default_factory=list)


class BenchmarkStore:
    """SQLite-persisted store of REAL measured model throughput (never guesses)."""

    def __init__(self, *, db_path: Path | None = None) -> None:
        self.db_path = db_path or core_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS model_benchmarks (
                    model_id TEXT PRIMARY KEY,
                    model_name TEXT NOT NULL,
                    measured_tps REAL NOT NULL,
                    ttft_ms REAL,
                    prefill_tps REAL,
                    prompt_tokens INTEGER DEFAULT 0,
                    output_tokens INTEGER DEFAULT 0,
                    ctx_size INTEGER DEFAULT 16384,
                    vram_used_mib REAL,
                    spill_mib REAL,
                    engine TEXT DEFAULT 'llama.cpp',
                    source TEXT DEFAULT 'benchmark',
                    measured_at REAL NOT NULL
                )
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    def _row_to_model(self, row: sqlite3.Row) -> MeasuredBenchmark:
        return MeasuredBenchmark(
            model_id=str(row["model_id"]),
            model_name=str(row["model_name"]),
            measured_tps=round(float(row["measured_tps"]), 1),
            ttft_ms=round(float(row["ttft_ms"]), 1) if row["ttft_ms"] is not None else None,
            prefill_tps=round(float(row["prefill_tps"]), 1) if row["prefill_tps"] is not None else None,
            prompt_tokens=int(row["prompt_tokens"] or 0),
            output_tokens=int(row["output_tokens"] or 0),
            ctx_size=int(row["ctx_size"] or 16384),
            vram_used_mib=round(float(row["vram_used_mib"]), 1) if row["vram_used_mib"] is not None else None,
            spill_mib=round(float(row["spill_mib"]), 1) if row["spill_mib"] is not None else None,
            engine=str(row["engine"] or "llama.cpp"),
            source=str(row["source"] or "benchmark"),
            measured_at=float(row["measured_at"] or 0.0),
        )

    def record(self, item: MeasuredBenchmark) -> MeasuredBenchmark:
        ts = item.measured_at or time.time()
        clean = item.model_copy(update={"measured_tps": round(max(0.1, item.measured_tps), 1), "measured_at": ts})
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO model_benchmarks (
                    model_id, model_name, measured_tps, ttft_ms, prefill_tps,
                    prompt_tokens, output_tokens, ctx_size, vram_used_mib,
                    spill_mib, engine, source, measured_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(model_id) DO UPDATE SET
                    model_name = excluded.model_name,
                    measured_tps = excluded.measured_tps,
                    ttft_ms = COALESCE(excluded.ttft_ms, model_benchmarks.ttft_ms),
                    prefill_tps = COALESCE(excluded.prefill_tps, model_benchmarks.prefill_tps),
                    prompt_tokens = excluded.prompt_tokens,
                    output_tokens = excluded.output_tokens,
                    ctx_size = excluded.ctx_size,
                    vram_used_mib = COALESCE(excluded.vram_used_mib, model_benchmarks.vram_used_mib),
                    spill_mib = COALESCE(excluded.spill_mib, model_benchmarks.spill_mib),
                    engine = excluded.engine,
                    source = excluded.source,
                    measured_at = excluded.measured_at
                """,
                (
                    clean.model_id,
                    clean.model_name,
                    clean.measured_tps,
                    clean.ttft_ms,
                    clean.prefill_tps,
                    clean.prompt_tokens,
                    clean.output_tokens,
                    clean.ctx_size,
                    clean.vram_used_mib,
                    clean.spill_mib,
                    clean.engine,
                    clean.source,
                    clean.measured_at,
                ),
            )
            self._conn.commit()
        return clean

    def list_all(self) -> list[MeasuredBenchmark]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM model_benchmarks ORDER BY measured_at DESC").fetchall()
        return [self._row_to_model(r) for r in rows]

    def lookup_map(self) -> dict[str, MeasuredBenchmark]:
        """Lookup by exact model_id, filename stem, model_name, and qwen4_fast alias."""
        out: dict[str, MeasuredBenchmark] = {}
        for rec in self.list_all():
            out[rec.model_id.lower()] = rec
            stem = Path(rec.model_id).stem.lower()
            out.setdefault(stem, rec)
            out.setdefault(rec.model_name.lower(), rec)
            if rec.engine.lower() == "qwen4_fast" or "qwen4" in rec.model_name.lower() or "qwen4" in rec.model_id.lower():
                out.setdefault("qwen4_fast", rec)
        return out

    def run_live_benchmark(
        self,
        *,
        endpoint: str,
        token: str,
        served_model: str,
        model_id: str,
        model_name: str,
        ctx_size: int = 16384,
        engine: str = "llama.cpp",
        target_pid: int | None = None,
        max_tokens: int = 64,
        hardware: HardwareService | None = None,
    ) -> MeasuredBenchmark:
        """Run a real streaming generation pass and measure exact decode tok/s + TTFT + VRAM."""
        base = endpoint.rstrip("/")
        url = base if base.endswith("/v1/chat/completions") else f"{base}/v1/chat/completions"
        headers = {"Content-Type": "application/json"}
        if token.strip():
            headers["Authorization"] = f"Bearer {token.strip()}"

        payload: dict[str, Any] = {
            "model": served_model or model_name,
            "messages": [
                {"role": "system", "content": "You are a concise coding assistant. Answer directly."},
                {"role": "user", "content": _BENCH_PROMPT},
            ],
            "stream": True,
            "max_tokens": max(24, min(128, int(max_tokens))),
            "temperature": 0.1,
            "stream_options": {"include_usage": True},
        }

        t_start = time.perf_counter()
        t_first: float | None = None
        chunks_with_text = 0
        prompt_tokens = 0
        completion_tokens = 0
        server_decode_tps: float | None = None
        server_prefill_tps: float | None = None

        with httpx.Client(timeout=httpx.Timeout(120.0, connect=15.0)) as client:
            with client.stream("POST", url, headers=headers, json=payload) as resp:
                resp.raise_for_status()
                for raw_line in resp.iter_lines():
                    line = (raw_line or "").strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        evt = json.loads(data_str)
                    except Exception:
                        continue
                    choices = evt.get("choices") or []
                    if choices:
                        delta = (choices[0] or {}).get("delta") or {}
                        piece = delta.get("content") or delta.get("reasoning_content") or ""
                        if piece:
                            if t_first is None:
                                t_first = time.perf_counter()
                            chunks_with_text += 1
                    usage = evt.get("usage")
                    if isinstance(usage, dict):
                        if usage.get("prompt_tokens"):
                            prompt_tokens = int(usage["prompt_tokens"])
                        if usage.get("completion_tokens"):
                            completion_tokens = int(usage["completion_tokens"])
                    timings = evt.get("timings")
                    if isinstance(timings, dict):
                        if timings.get("predicted_per_second"):
                            server_decode_tps = float(timings["predicted_per_second"])
                        if timings.get("prompt_per_second"):
                            server_prefill_tps = float(timings["prompt_per_second"])
                        if timings.get("predicted_n") and not completion_tokens:
                            completion_tokens = int(timings["predicted_n"])
                        if timings.get("prompt_n") and not prompt_tokens:
                            prompt_tokens = int(timings["prompt_n"])

        t_end = time.perf_counter()
        out_toks = completion_tokens or max(1, chunks_with_text)
        ttft_ms = round(((t_first - t_start) * 1000.0), 1) if t_first is not None else round((t_end - t_start) * 1000.0, 1)
        gen_secs = max(0.05, (t_end - (t_first or t_start)))
        measured_tps = server_decode_tps if (server_decode_tps and server_decode_tps > 0.1) else (out_toks / gen_secs)

        vram_used_mib: float | None = None
        if hardware is not None:
            try:
                tel = hardware.live(include_spill=False)
                if tel.vram_used_mb > 0:
                    vram_used_mib = tel.vram_used_mb
            except Exception:
                pass
        spill_mib = probe_model_spill_mib(target_pid=target_pid)

        rec = MeasuredBenchmark(
            model_id=model_id,
            model_name=model_name,
            measured_tps=round(measured_tps, 1),
            ttft_ms=ttft_ms,
            prefill_tps=round(server_prefill_tps, 1) if server_prefill_tps else None,
            prompt_tokens=prompt_tokens,
            output_tokens=out_toks,
            ctx_size=ctx_size,
            vram_used_mib=vram_used_mib,
            spill_mib=spill_mib,
            engine=engine,
            source="benchmark",
            measured_at=time.time(),
        )
        return self.record(rec)


def _pick_best_engine(
    *,
    name: str,
    backend_hint: str,
    placement: str,
    gpu_vendor: str,
    qwen4_fast_available: bool,
) -> tuple[str, bool, str]:
    low = name.lower()
    if backend_hint == "qwen4_fast" or "q4iq" in low or ("qwen4" in low and qwen4_fast_available):
        return (
            "qwen4_fast (CUDA · 128K)",
            True,
            "Engine CUDA dedicato ad altissima velocità per pesi IQ3/IQ4 nativi (fino a 128K ctx)."
            if qwen4_fast_available
            else "Richiede runtime qwen4_fast per la massima velocità (altrimenti usa llama.cpp GGUF).",
        )
    if backend_hint == "strata" or ".strata" in low or "ple-" in low:
        return (
            "Strata Engine (CUDA · KV int8)",
            True,
            "Engine dedicato Strata con KV cache int8 per modelli PLE/Qwen4.",
        )
    accel = "CUDA" if gpu_vendor == "nvidia" else ("Vulkan/ROCm" if gpu_vendor == "amd" else "CPU")
    if placement == "GPU":
        return (
            f"llama.cpp ({accel} · KV q8_0)",
            False,
            "100% in VRAM con Flash Attention e KV cache q8_0: zero spill in RAM.",
        )
    if placement == "HYBRID":
        return (
            f"llama.cpp ({accel} + CPU Hybrid)",
            False,
            "Offload parziale su GPU + RAM di sistema; per più velocità scegli una quant più compatta.",
        )
    return (
        "llama.cpp (CPU AVX2)",
        False,
        "Esecuzione su CPU: riduci quantizzazione o dimensioni modello per entrare in VRAM.",
    )


def _select_optimal_quant(
    *,
    budget: Any,
    params_b: float,
    active_params_b: float,
    preferred_quant: str,
    installed: bool,
    size_bytes: int | None,
    ctx_size: int,
    vision: bool,
) -> tuple[str, Any]:
    if installed:
        fit = analyze_fit(
            budget=budget,
            params_b=params_b,
            active_params_b=active_params_b,
            quant=preferred_quant,
            size_bytes=size_bytes,
            ctx_size=ctx_size,
            vision_mmproj_gb=0.65 if vision else 0.0,
        )
        return preferred_quant, fit

    # For downloadable recommendations, evaluate all candidates and pick the highest-scoring GPU quant!
    best_q = preferred_quant if preferred_quant in QUANT_TABLE else "Q4_K_M"
    best_fit = analyze_fit(
        budget=budget,
        params_b=params_b,
        active_params_b=active_params_b,
        quant=best_q,
        ctx_size=ctx_size,
        vision_mmproj_gb=0.65 if vision else 0.0,
    )
    best_key = (best_fit.placement == "GPU", best_fit.score + (best_fit.quality_pct - 90.0) * 0.9)
    for cand in _AUTO_QUANT_ORDER:
        fit = analyze_fit(
            budget=budget,
            params_b=params_b,
            active_params_b=active_params_b,
            quant=cand,
            ctx_size=ctx_size,
            vision_mmproj_gb=0.65 if vision else 0.0,
        )
        cand_key = (fit.placement == "GPU", fit.score + (fit.quality_pct - 90.0) * 0.9)
        if cand_key > best_key:
            best_q, best_fit, best_key = cand, fit, cand_key
    return best_q, best_fit


def _tier_label(card: Any, idx: int) -> str:
    if card.backend_hint == "qwen4_fast" or card.active_params_b < card.params_b:
        return "Top MoE / Velocità"
    if card.vision:
        return "Top Visione"
    if card.alignment == "uncensored":
        return "Top Uncensored"
    if "coding" in (card.tasks or []) and card.params_b >= 12:
        return "Top Coding"
    if card.reasoning:
        return "Top Ragionamento"
    if card.params_b <= 9:
        return "Top Ultra-Veloce"
    return "Top Bilanciato" if idx == 0 else "Consigliato"


def build_hardware_recommendations(
    hardware: HardwareService,
    catalog: CatalogService,
    benchmarks: BenchmarkStore,
    *,
    ctx_size: int = 32768,
    models_dir: Path | None = None,
    force_scan: bool = True,
) -> HardwareRecommendResponse:
    """Scan real PC hardware and return ranked best models, optimal quant, best engine & tok/s."""
    profile = hardware.detect(force=force_scan)
    budget = profile.budget
    primary_gpu = profile.gpus[0] if profile.gpus else None
    gpu_vendor = primary_gpu.vendor if primary_gpu else "cpu"
    q4_available = detect_qwen4_fast(models_dir or default_models_dir()) is not None

    search_res = catalog.search(
        query="",
        scope="all",
        task="all",
        alignment="all",
        ctx_size=ctx_size,
        live_hf=False,
        models_dir=models_dir,
    )
    bmap = benchmarks.lookup_map()
    installed_count = sum(1 for m in search_res["models"] if m["installed"])

    candidates: list[HardwareRecommendation] = []
    seen_names: set[str] = set()

    for raw in search_res["models"]:
        name = str(raw["name"])
        key_norm = name.lower().strip()
        if key_norm in seen_names:
            continue
        seen_names.add(key_norm)

        installed = bool(raw["installed"])
        params_b = float(raw["params_b"])
        active_b = float(raw["active_params_b"])
        pref_q = str(raw.get("recommended_quant") or parse_quant(name))
        size_bytes = int(round(float(raw.get("size_gb") or 0.0) * (1024**3))) if installed and raw.get("size_gb") else None
        vision = bool(raw.get("vision"))

        opt_q, fit = _select_optimal_quant(
            budget=budget,
            params_b=params_b,
            active_params_b=active_b,
            preferred_quant=pref_q,
            installed=installed,
            size_bytes=size_bytes,
            ctx_size=ctx_size,
            vision=vision,
        )
        if fit.verdict in ("IMPOSSIBLE", "CPU_ONLY") and primary_gpu and budget.usable_vram_gb >= 6.0:
            continue

        engine_name, engine_req, engine_note = _pick_best_engine(
            name=name,
            backend_hint=str(raw.get("backend_hint") or "llama"),
            placement=fit.placement,
            gpu_vendor=gpu_vendor,
            qwen4_fast_available=q4_available,
        )

        # Prefer REAL measured tok/s when available!
        inst_path_stem = Path(str(raw.get("installed_path") or "")).stem.lower() if raw.get("installed_path") else ""
        is_q4 = raw.get("backend_hint") == "qwen4_fast" and q4_available
        meas = (
            bmap.get(str(raw["id"]).lower())
            or bmap.get(key_norm)
            or (bmap.get(inst_path_stem) if inst_path_stem else None)
            or (bmap.get("qwen4_fast") if is_q4 else None)
        )
        base_tps = max(fit.estimated_tps, float(raw["fit"]["estimated_tps"])) if is_q4 else fit.estimated_tps
        tps = meas.measured_tps if meas else base_tps
        measured_flag = meas is not None

        # Composite ranking score: favors high-capability models in the GPU's VRAM sweet spot,
        # high quality quants (>=93%), fast tok/s, dedicated engines like qwen4_fast, and installed models.
        vram_gb = budget.usable_vram_gb
        effective_verdict = "EXCELLENT" if is_q4 else fit.verdict
        base_fit_score = max(fit.score, 90) if is_q4 else fit.score
        if vram_gb >= 12.0:
            cap_bonus = 24.0 if params_b >= 24.0 else (21.0 if params_b >= 12.0 else (11.0 if params_b >= 8.0 else 0.0))
        elif vram_gb >= 7.0:
            cap_bonus = 18.0 if 7.0 <= params_b <= 14.0 else 6.0
        else:
            cap_bonus = 16.0 if params_b <= 8.0 else 4.0
        q_bonus = 7.0 if fit.quality_pct >= 96.5 else (3.0 if fit.quality_pct >= 93.5 else -8.0)
        engine_bonus = 10.0 if is_q4 else 0.0
        gpu_ok = fit.placement == "GPU" or is_q4
        raw_rank_score = (
            base_fit_score * 0.55
            + cap_bonus
            + q_bonus
            + engine_bonus
            + (10.0 if gpu_ok else 0.0)
            + (4.0 if installed else 0.0)
            + min(8.0, tps / 18.0)
        )
        display_score = int(round(min(99, max(40, raw_rank_score))))

        class _CardProxy:
            pass

        cp = _CardProxy()
        cp.backend_hint = str(raw.get("backend_hint") or "llama")  # type: ignore[attr-defined]
        cp.active_params_b = active_b  # type: ignore[attr-defined]
        cp.params_b = params_b  # type: ignore[attr-defined]
        cp.vision = vision  # type: ignore[attr-defined]
        cp.alignment = str(raw.get("alignment") or "standard")  # type: ignore[attr-defined]
        cp.tasks = list(raw.get("tasks") or [])  # type: ignore[attr-defined]
        cp.reasoning = bool(raw.get("reasoning"))  # type: ignore[attr-defined]

        candidates.append(
            HardwareRecommendation(
                rank=0,
                tier=_tier_label(cp, len(candidates)),
                name=name,
                repo=str(raw.get("repo") or name),
                installed=installed,
                installed_id=str(raw["id"]) if installed else None,
                params_b=params_b,
                active_params_b=active_b,
                best_quant=opt_q,
                quality_pct=fit.quality_pct,
                quality_label=fit.quality_label,
                best_engine=engine_name,
                engine_required=engine_req,
                engine_note=engine_note,
                tokens_per_sec=round(tps, 1),
                measured=measured_flag,
                measured_ttft_ms=meas.ttft_ms if meas else None,
                vram_gb=fit.total_gb,
                recommended_ctx=fit.recommended_ctx,
                verdict=effective_verdict,
                score=display_score,
                vision=vision,
                reasoning=bool(raw.get("reasoning")),
                alignment=str(raw.get("alignment") or "standard"),
            )
        )

    # Sort by capability-weighted fit score, then diversify across tiers (max 2 per tier in Top 8)
    candidates.sort(
        key=lambda c: (c.verdict in ("PERFECT", "EXCELLENT", "GOOD"), c.score, c.params_b, c.tokens_per_sec),
        reverse=True,
    )
    selected: list[HardwareRecommendation] = []
    tier_counts: dict[str, int] = {}
    # Pass 1: #1 winner of each distinct tier first
    for item in candidates:
        if tier_counts.get(item.tier, 0) == 0 and len(selected) < 8:
            selected.append(item)
            tier_counts[item.tier] = 1
    # Pass 2: fill remaining slots up to 8 (max 2 per tier)
    selected_names = {s.name for s in selected}
    for item in candidates:
        if item.name not in selected_names and tier_counts.get(item.tier, 0) < 2 and len(selected) < 8:
            selected.append(item)
            selected_names.add(item.name)
            tier_counts[item.tier] = tier_counts.get(item.tier, 0) + 1
    selected.sort(key=lambda c: (c.score, c.tokens_per_sec), reverse=True)
    for i, item in enumerate(selected, start=1):
        item.rank = i
    top = selected

    if q4_available and gpu_vendor == "nvidia":
        best_engine = "llama.cpp (CUDA · KV q8_0) + qwen4_fast (CUDA · 128K)"
        best_reason = (
            f"Con {budget.primary_gpu_name or 'la tua GPU'} ({budget.usable_vram_gb:.1f} GiB VRAM usabili, "
            f"{int(budget.primary_gpu_bw_gbps)} GB/s), llama.cpp con KV q8_0 è l'engine universale ottimale per tutti i GGUF "
            "mentre qwen4_fast sblocca 128K e massima velocità sui modelli Qwen4 MoE nativi."
        )
    elif gpu_vendor == "nvidia":
        best_engine = "llama.cpp (CUDA · Flash Attention · KV q8_0)"
        best_reason = (
            f"Engine nativo CUDA consigliato per {budget.primary_gpu_name or 'GPU NVIDIA'} "
            f"({budget.usable_vram_gb:.1f} GiB VRAM usabili): zero dipendenze esterne e KV cache dimezzata."
        )
    elif gpu_vendor == "amd":
        best_engine = "llama.cpp (Vulkan / ROCm · KV q8_0)"
        best_reason = "Accelera i layer su GPU AMD con KV cache q8_0 compatta."
    else:
        best_engine = "llama.cpp (CPU AVX2 · Q4_K_M / IQ4_XS)"
        best_reason = "Nessuna GPU discreta rilevata: usa modelli 4B–8B in Q4_K_M/IQ4_XS su CPU."

    return HardwareRecommendResponse(
        scanned_at=time.time(),
        gpu_name=budget.primary_gpu_name or profile.cpu.name,
        usable_vram_gb=budget.usable_vram_gb,
        total_vram_gb=budget.total_vram_gb,
        usable_ram_gb=budget.usable_ram_gb,
        gpu_bandwidth_gbps=budget.primary_gpu_bw_gbps,
        best_overall_engine=best_engine,
        best_overall_reason=best_reason,
        qwen4_fast_available=q4_available,
        installed_count=installed_count,
        measured_count=len(benchmarks.list_all()),
        recommendations=top,
    )
