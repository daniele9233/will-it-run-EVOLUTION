"""Model Auto-Tune: Measure Real Hardware Combinations & Persist Winning Launch Profile.

Tests real runtime combinations on the user's PC (GPU layers, KV cache q8_0/q4_0/f16,
Flash Attention on/off, context size, and speculative decoding with a compatible draft model),
measures actual decode tok/s, TTFT, VRAM, and RAM spill, selects the winning combination,
and persists it in SQLite (`model_autotune_profiles`) so the model always loads with that
optimal configuration going forward.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

from .benchmark import BenchmarkStore, MeasuredBenchmark
from .hardware import HardwareService, probe_model_spill_mib
from .paths import core_db_path

_TUNE_PROMPT = (
    "Implement a compact Python function `top_k_frequent(nums, k)` returning the k most frequent "
    "integers in descending order of frequency, then state time and space complexity in one line."
)

SPILL_PENALTY_THRESHOLD_MIB = 300.0


class DraftCandidate(BaseModel):
    id: str
    name: str
    size_bytes: int = 0
    architecture: str | None = None
    spec_type: str = "draft-simple"  # "draft-dflash" | "draft-simple" | "draft-mtp"
    n_max: int = 4


class AutoTuneCandidate(BaseModel):
    id: str
    label: str
    gpu_layers: str = "auto"  # "auto" | "all" | numeric string e.g. "36"
    kv_cache: Literal["q8_0", "q4_0", "f16"] = "q8_0"
    flash_attn: Literal["auto", "on", "off"] = "auto"
    ctx_size: int = 16384
    draft_model: str | None = None
    draft_name: str | None = None
    spec_type: str = "none"  # "none" | "draft-dflash" | "draft-simple" | "draft-mtp"
    spec_draft_n_max: int = 4
    is_baseline: bool = False


class AutoTuneTrial(BaseModel):
    candidate: AutoTuneCandidate
    ok: bool = False
    error: str | None = None
    measured_tps: float = 0.0
    ttft_ms: float | None = None
    prefill_tps: float | None = None
    vram_used_mib: float | None = None
    spill_mib: float | None = None
    actual_ctx: int | None = None
    output_tokens: int = 0
    score: float = 0.0
    winner: bool = False


class AutoTuneProfile(BaseModel):
    model_id: str
    model_name: str
    engine: str = "llama.cpp"
    gpu_layers: str = "auto"
    kv_cache: str = "q8_0"
    flash_attn: str = "on"
    ctx_size: int = 16384
    draft_model: str | None = None
    draft_name: str | None = None
    spec_type: str = "none"
    spec_draft_n_max: int = 4
    measured_tps: float
    ttft_ms: float | None = None
    prefill_tps: float | None = None
    vram_used_mib: float | None = None
    spill_mib: float | None = None
    score: float = 0.0
    baseline_tps: float | None = None
    gain_pct: float | None = None
    gpu_name: str = ""
    trials: list[AutoTuneTrial] = Field(default_factory=list)
    tuned_at: float = 0.0
    summary: str = ""


class AutoTunePlanResponse(BaseModel):
    model_id: str
    model_name: str
    engine: str
    gpu_name: str
    usable_vram_gb: float
    draft_candidates: list[DraftCandidate] = Field(default_factory=list)
    candidates: list[AutoTuneCandidate] = Field(default_factory=list)


def format_ctx_short(ctx: int) -> str:
    if ctx >= 1024:
        return f"{round(ctx / 1024)}K"
    return str(ctx)


def build_profile_summary(
    *,
    gpu_layers: str,
    kv_cache: str,
    flash_attn: str,
    ctx_size: int,
    spec_type: str = "none",
    draft_name: str | None = None,
    draft_model: str | None = None,
    engine: str = "llama.cpp",
) -> str:
    if engine in ("qwen4_fast", "strata"):
        parts = [engine, f"Ctx {format_ctx_short(ctx_size)}"]
        if spec_type and spec_type != "none":
            parts.append(f"Spec {spec_type}")
        return " · ".join(parts)

    gpu_tag = "GPU auto" if gpu_layers == "auto" else ("GPU 100%" if gpu_layers == "all" else f"GPU {gpu_layers}L")
    parts = [gpu_tag, f"KV {kv_cache}", f"FA {flash_attn}", f"Ctx {format_ctx_short(ctx_size)}"]
    if spec_type and spec_type != "none":
        short_draft = draft_name or (Path(draft_model).stem if draft_model else spec_type)
        if len(short_draft) > 22:
            short_draft = f"{short_draft[:19]}…"
        parts.append(f"Draft {short_draft}")
    return " · ".join(parts)


def plan_autotune_candidates(
    *,
    hardware: HardwareService,
    model_id: str,
    model_name: str,
    engine: str = "llama.cpp",
    size_bytes: int | None = None,
    layers: int | None = None,
    max_context: int | None = None,
    draft_candidates: list[DraftCandidate] | None = None,
    preferred_draft_id: str | None = None,
) -> AutoTunePlanResponse:
    """Generate a hardware-aware, fast, real-world candidate set for this PC & model."""
    hw = hardware.detect()
    budget = hw.budget
    usable_vram = max(0.0, float(budget.usable_vram_gb))
    gpu_name = budget.primary_gpu_name or hw.cpu.name
    model_gb = (float(size_bytes) / (1024**3)) if (size_bytes and size_bytes > 0) else 0.0
    max_ctx = max(4096, min(262_144, int(max_context or 131_072)))
    drafts = list(draft_candidates or [])

    engine_norm = (engine or "llama.cpp").strip().lower()
    if engine_norm in ("qwen4_fast", "strata"):
        min_ctx = 8192 if engine_norm == "strata" else 4096
        ctx_list = [c for c in (16384, 32768, 65536, 131072) if min_ctx <= c <= max_ctx]
        if not ctx_list:
            ctx_list = [max(min_ctx, min(16384, max_ctx))]
        cands: list[AutoTuneCandidate] = []
        for idx, c in enumerate(ctx_list[:4]):
            cands.append(
                AutoTuneCandidate(
                    id=f"{engine_norm}_ctx_{c}",
                    label=f"{'Baseline · ' if idx == 0 else ''}{engine_norm} · Ctx {format_ctx_short(c)}",
                    gpu_layers="all",
                    kv_cache="q8_0",
                    flash_attn="on",
                    ctx_size=c,
                    spec_type="none",
                    is_baseline=(idx == 0),
                )
            )
        return AutoTunePlanResponse(
            model_id=model_id,
            model_name=model_name,
            engine=engine_norm,
            gpu_name=gpu_name,
            usable_vram_gb=round(usable_vram, 2),
            draft_candidates=drafts,
            candidates=cands,
        )

    # Determine realistic base & expanded context sizes based on VRAM headroom.
    has_gpu = usable_vram >= 2.0
    vram_headroom = usable_vram - model_gb if (has_gpu and model_gb > 0) else (usable_vram * 0.4 if has_gpu else 0.0)
    if has_gpu and vram_headroom >= 4.0:
        base_ctx = min(16384, max_ctx)
        high_ctx = min(65536 if vram_headroom >= 7.0 else 32768, max_ctx)
    elif has_gpu and vram_headroom >= 1.5:
        base_ctx = min(16384, max_ctx)
        high_ctx = min(32768, max_ctx)
    else:
        base_ctx = min(8192, max_ctx)
        high_ctx = min(16384, max_ctx)
    base_ctx = max(4096, base_ctx)
    high_ctx = max(base_ctx, high_ctx)

    fits_fully = has_gpu and (model_gb <= 0.0 or model_gb <= usable_vram * 0.94)
    total_layers = int(layers) if (layers and layers > 0) else None

    # Compute explicit partial GPU layer count when VRAM is tight or exceeded.
    ngl_fit: str = "all" if fits_fully else "auto"
    ngl_partial: str | None = None
    if has_gpu and total_layers and model_gb > 0.0:
        if not fits_fully:
            ratio = max(0.25, min(0.92, (usable_vram - 0.8) / max(0.5, model_gb)))
            est_layers = max(1, min(total_layers - 1, int(round(total_layers * ratio))))
            ngl_fit = str(est_layers)
            conservative = max(1, int(round(est_layers * 0.78)))
            if conservative < est_layers:
                ngl_partial = str(conservative)
        elif model_gb > usable_vram * 0.72 and total_layers >= 16:
            # Tight fit: also probe slight offload to see if freeing KV headroom avoids shared-VRAM spill.
            ngl_partial = str(max(1, int(round(total_layers * 0.80))))

    raw_candidates: list[AutoTuneCandidate] = []

    # 1. Baseline: Prism standard auto config
    raw_candidates.append(
        AutoTuneCandidate(
            id="baseline_auto_q8",
            label=f"Baseline · GPU auto · KV q8_0 · FA auto · {format_ctx_short(base_ctx)}",
            gpu_layers="auto",
            kv_cache="q8_0",
            flash_attn="auto",
            ctx_size=base_ctx,
            is_baseline=True,
        )
    )

    # 2. Explicit GPU offload + Flash Attention ON + KV q8_0
    if has_gpu:
        gpu_label = "GPU 100%" if ngl_fit == "all" else f"GPU {ngl_fit}L"
        raw_candidates.append(
            AutoTuneCandidate(
                id="gpu_q8_fa_on",
                label=f"{gpu_label} · KV q8_0 · FA on · {format_ctx_short(base_ctx)}",
                gpu_layers=ngl_fit,
                kv_cache="q8_0",
                flash_attn="on",
                ctx_size=base_ctx,
            )
        )

    # 3. Compact KV q4_0 + Flash Attention ON (same context — direct speed/VRAM comparison)
    raw_candidates.append(
        AutoTuneCandidate(
            id="kv_q4_fa_on",
            label=f"{'GPU 100%' if ngl_fit == 'all' else ('GPU ' + ngl_fit + 'L' if ngl_fit != 'auto' else 'GPU auto')} · KV q4_0 · FA on · {format_ctx_short(base_ctx)}",
            gpu_layers=ngl_fit if has_gpu else "auto",
            kv_cache="q4_0",
            flash_attn="on",
            ctx_size=base_ctx,
        )
    )

    # 4. High-context combo unlocked by KV q4_0 + FA on
    if high_ctx > base_ctx:
        hi_gpu = "all" if (fits_fully and vram_headroom >= 3.0) else "auto"
        raw_candidates.append(
            AutoTuneCandidate(
                id="kv_q4_high_ctx",
                label=f"{'GPU 100%' if hi_gpu == 'all' else 'GPU auto'} · KV q4_0 · FA on · {format_ctx_short(high_ctx)}",
                gpu_layers=hi_gpu,
                kv_cache="q4_0",
                flash_attn="on",
                ctx_size=high_ctx,
            )
        )

    # 5. Flash Attention OFF + KV f16 (explicitly measures FA on vs off and f16 vs quantized KV)
    f16_gpu = "all" if (fits_fully and vram_headroom >= 2.2) else "auto"
    raw_candidates.append(
        AutoTuneCandidate(
            id="kv_f16_fa_off",
            label=f"{'GPU 100%' if f16_gpu == 'all' else 'GPU auto'} · KV f16 · FA off · {format_ctx_short(base_ctx)}",
            gpu_layers=f16_gpu,
            kv_cache="f16",
            flash_attn="off",
            ctx_size=base_ctx,
        )
    )

    # 6. Partial GPU offload candidate when VRAM is tight/exceeded
    if ngl_partial is not None:
        raw_candidates.append(
            AutoTuneCandidate(
                id=f"hybrid_ngl_{ngl_partial}_q4",
                label=f"Hybrid GPU {ngl_partial}/{total_layers}L · KV q4_0 · FA on · {format_ctx_short(base_ctx)}",
                gpu_layers=ngl_partial,
                kv_cache="q4_0",
                flash_attn="on",
                ctx_size=base_ctx,
            )
        )

    # 7. Speculative decoding with compatible Draft model (dflash, *-draft*.gguf, small same-arch model, or native MTP)
    chosen_draft: DraftCandidate | None = None
    if preferred_draft_id and preferred_draft_id != "none":
        for d in drafts:
            if d.id.lower() == preferred_draft_id.lower():
                chosen_draft = d
                break
    if chosen_draft is None and drafts and preferred_draft_id != "none":
        # Prioritize dflash > smaller same-arch draft-simple
        ranked_drafts = sorted(
            drafts,
            key=lambda d: (0 if d.spec_type == "draft-dflash" else 1, d.size_bytes),
        )
        chosen_draft = ranked_drafts[0]

    if chosen_draft is not None:
        draft_gb = chosen_draft.size_bytes / (1024**3) if chosen_draft.size_bytes else 0.6
        spec_kv: Literal["q8_0", "q4_0", "f16"] = "q4_0" if (has_gpu and vram_headroom < draft_gb + 1.5) else "q8_0"
        spec_gpu = "all" if (fits_fully and vram_headroom >= draft_gb + 1.8) else "auto"
        short_name = chosen_draft.name if len(chosen_draft.name) <= 24 else f"{chosen_draft.name[:21]}…"
        raw_candidates.append(
            AutoTuneCandidate(
                id="spec_draft",
                label=f"Speculativa · Draft {short_name} · KV {spec_kv} · {format_ctx_short(base_ctx)}",
                gpu_layers=spec_gpu,
                kv_cache=spec_kv,
                flash_attn="on",
                ctx_size=base_ctx,
                draft_model=chosen_draft.id,
                draft_name=chosen_draft.name,
                spec_type=chosen_draft.spec_type or "draft-simple",
                spec_draft_n_max=max(2, min(12, int(chosen_draft.n_max or 4))),
            )
        )
    elif "-mtp" in model_name.lower() or "_mtp" in model_name.lower():
        raw_candidates.append(
            AutoTuneCandidate(
                id="spec_mtp",
                label=f"Speculativa · MTP nativo · KV q8_0 · {format_ctx_short(base_ctx)}",
                gpu_layers=ngl_fit if has_gpu else "auto",
                kv_cache="q8_0",
                flash_attn="on",
                ctx_size=base_ctx,
                draft_model=None,
                draft_name="MTP nativo",
                spec_type="draft-mtp",
                spec_draft_n_max=4,
            )
        )

    # Deduplicate identical runtime configurations while preserving order.
    seen: set[tuple[str, str, str, int, str | None, str]] = set()
    unique: list[AutoTuneCandidate] = []
    for c in raw_candidates:
        sig = (c.gpu_layers, c.kv_cache, c.flash_attn, c.ctx_size, c.draft_model, c.spec_type)
        if sig not in seen:
            seen.add(sig)
            unique.append(c)

    return AutoTunePlanResponse(
        model_id=model_id,
        model_name=model_name,
        engine=engine_norm,
        gpu_name=gpu_name,
        usable_vram_gb=round(usable_vram, 2),
        draft_candidates=drafts,
        candidates=unique,
    )


def score_and_select_winner(trials: list[AutoTuneTrial]) -> tuple[AutoTuneTrial, list[AutoTuneTrial], float | None, float | None]:
    """Score every measured trial by tok/s, TTFT, context headroom, and zero-spill hygiene."""
    successful = [t for t in trials if t.ok and t.measured_tps > 0.05]
    if not successful:
        raise ValueError("Nessuna configurazione completata con successo durante l'Auto-Tune.")

    max_tps = max(t.measured_tps for t in successful)
    ttfts = [t.ttft_ms for t in successful if t.ttft_ms is not None and t.ttft_ms > 1.0]
    min_ttft = min(ttfts) if ttfts else None
    max_ctx = max(t.actual_ctx or t.candidate.ctx_size for t in successful)

    baseline_tps: float | None = None
    for t in successful:
        if t.candidate.is_baseline:
            baseline_tps = t.measured_tps
            break
    if baseline_tps is None:
        baseline_tps = successful[0].measured_tps

    scored: list[AutoTuneTrial] = []
    best_idx = -1
    best_score = -1e9

    for idx, tr in enumerate(trials):
        copy = tr.model_copy(update={"winner": False})
        if not copy.ok or copy.measured_tps <= 0.05:
            copy.score = 0.0
            scored.append(copy)
            continue

        tps_norm = copy.measured_tps / max(0.1, max_tps)
        if min_ttft is not None and copy.ttft_ms is not None and copy.ttft_ms > 1.0:
            ttft_norm = min(1.0, min_ttft / copy.ttft_ms)
        else:
            ttft_norm = 0.75

        eff_ctx = copy.actual_ctx or copy.candidate.ctx_size
        ctx_norm = min(1.0, eff_ctx / max(4096, max_ctx))

        spill = float(copy.spill_mib or 0.0)
        spill_penalty = 0.0
        if spill >= SPILL_PENALTY_THRESHOLD_MIB:
            # Penalize shared-VRAM RAM spill strongly so zero-spill configs beat spilling configs.
            spill_penalty = 0.35 + min(0.35, (spill - SPILL_PENALTY_THRESHOLD_MIB) / 4096.0)

        raw_score = (tps_norm * 65.0) + (ttft_norm * 25.0) + (ctx_norm * 10.0) - (spill_penalty * 100.0)
        copy.score = round(max(0.0, min(100.0, raw_score)), 1)
        scored.append(copy)

        if raw_score > best_score:
            best_score = raw_score
            best_idx = idx

    scored[best_idx].winner = True
    winner = scored[best_idx]

    gain_pct: float | None = None
    if baseline_tps and baseline_tps > 0.1:
        gain_pct = round(((winner.measured_tps - baseline_tps) / baseline_tps) * 100.0, 1)

    return winner, scored, baseline_tps, gain_pct


def measure_autotune_trial(
    *,
    endpoint: str,
    token: str,
    served_model: str,
    candidate: AutoTuneCandidate,
    actual_ctx: int | None = None,
    target_pid: int | None = None,
    max_tokens: int = 56,
    hardware: HardwareService | None = None,
) -> AutoTuneTrial:
    """Measure real decode tok/s, TTFT, prefill tok/s, VRAM usage, and spill for one candidate."""
    base = endpoint.rstrip("/")
    url = base if base.endswith("/v1/chat/completions") else f"{base}/v1/chat/completions"
    headers = {"Content-Type": "application/json"}
    if token.strip():
        headers["Authorization"] = f"Bearer {token.strip()}"

    payload: dict[str, Any] = {
        "model": served_model,
        "messages": [
            {"role": "system", "content": "You are a concise coding assistant. Reply directly without preamble."},
            {"role": "user", "content": _TUNE_PROMPT},
        ],
        "stream": True,
        "max_tokens": max(24, min(96, int(max_tokens))),
        "temperature": 0.0,
        "stream_options": {"include_usage": True},
    }

    t_start = time.perf_counter()
    t_first: float | None = None
    chunks_with_text = 0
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
                if isinstance(usage, dict) and usage.get("completion_tokens"):
                    completion_tokens = int(usage["completion_tokens"])
                timings = evt.get("timings")
                if isinstance(timings, dict):
                    if timings.get("predicted_per_second"):
                        server_decode_tps = float(timings["predicted_per_second"])
                    elif timings.get("decode_tokens_per_second"):
                        server_decode_tps = float(timings["decode_tokens_per_second"])
                    if timings.get("prompt_per_second"):
                        server_prefill_tps = float(timings["prompt_per_second"])
                    if timings.get("predicted_n") and not completion_tokens:
                        completion_tokens = int(timings["predicted_n"])

    t_end = time.perf_counter()
    out_toks = completion_tokens or max(1, chunks_with_text)
    ttft_ms = round(((t_first - t_start) * 1000.0), 1) if t_first is not None else round((t_end - t_start) * 1000.0, 1)
    gen_secs = max(0.05, t_end - (t_first or t_start))
    measured_tps = server_decode_tps if (server_decode_tps and server_decode_tps > 0.1) else (out_toks / gen_secs)

    vram_used_mib: float | None = None
    if hardware is not None:
        try:
            tel = hardware.live(include_spill=False)
            if tel.vram_used_mb > 0:
                vram_used_mib = round(tel.vram_used_mb, 1)
        except Exception:
            pass
    spill_mib = probe_model_spill_mib(target_pid=target_pid)

    return AutoTuneTrial(
        candidate=candidate,
        ok=True,
        measured_tps=round(measured_tps, 1),
        ttft_ms=ttft_ms,
        prefill_tps=round(server_prefill_tps, 1) if server_prefill_tps else None,
        vram_used_mib=vram_used_mib,
        spill_mib=round(spill_mib, 1) if spill_mib is not None else None,
        actual_ctx=actual_ctx or candidate.ctx_size,
        output_tokens=out_toks,
    )


def _norm_key(value: str) -> str:
    return value.replace("\\", "/").strip().lower()


class AutoTuneStore:
    """SQLite persistence for winning Auto-Tune profiles per installed model."""

    def __init__(self, *, db_path: Path | None = None) -> None:
        self.db_path = db_path or core_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS model_autotune_profiles (
                    model_id TEXT PRIMARY KEY,
                    model_name TEXT NOT NULL,
                    engine TEXT NOT NULL DEFAULT 'llama.cpp',
                    gpu_layers TEXT NOT NULL DEFAULT 'auto',
                    kv_cache TEXT NOT NULL DEFAULT 'q8_0',
                    flash_attn TEXT NOT NULL DEFAULT 'on',
                    ctx_size INTEGER NOT NULL DEFAULT 16384,
                    draft_model TEXT,
                    draft_name TEXT,
                    spec_type TEXT NOT NULL DEFAULT 'none',
                    spec_draft_n_max INTEGER NOT NULL DEFAULT 4,
                    measured_tps REAL NOT NULL,
                    ttft_ms REAL,
                    prefill_tps REAL,
                    vram_used_mib REAL,
                    spill_mib REAL,
                    score REAL NOT NULL DEFAULT 0.0,
                    baseline_tps REAL,
                    gain_pct REAL,
                    gpu_name TEXT NOT NULL DEFAULT '',
                    trials_json TEXT NOT NULL DEFAULT '[]',
                    tuned_at REAL NOT NULL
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

    def _row_to_profile(self, row: sqlite3.Row) -> AutoTuneProfile:
        raw_trials = json.loads(row["trials_json"] or "[]")
        trials = [AutoTuneTrial(**item) for item in raw_trials]
        engine = str(row["engine"] or "llama.cpp")
        gpu_layers = str(row["gpu_layers"] or "auto")
        kv_cache = str(row["kv_cache"] or "q8_0")
        flash_attn = str(row["flash_attn"] or "on")
        ctx_size = int(row["ctx_size"] or 16384)
        draft_model = str(row["draft_model"]) if row["draft_model"] else None
        draft_name = str(row["draft_name"]) if row["draft_name"] else None
        spec_type = str(row["spec_type"] or "none")
        return AutoTuneProfile(
            model_id=str(row["model_id"]),
            model_name=str(row["model_name"]),
            engine=engine,
            gpu_layers=gpu_layers,
            kv_cache=kv_cache,
            flash_attn=flash_attn,
            ctx_size=ctx_size,
            draft_model=draft_model,
            draft_name=draft_name,
            spec_type=spec_type,
            spec_draft_n_max=int(row["spec_draft_n_max"] or 4),
            measured_tps=round(float(row["measured_tps"]), 1),
            ttft_ms=round(float(row["ttft_ms"]), 1) if row["ttft_ms"] is not None else None,
            prefill_tps=round(float(row["prefill_tps"]), 1) if row["prefill_tps"] is not None else None,
            vram_used_mib=round(float(row["vram_used_mib"]), 1) if row["vram_used_mib"] is not None else None,
            spill_mib=round(float(row["spill_mib"]), 1) if row["spill_mib"] is not None else None,
            score=round(float(row["score"] or 0.0), 1),
            baseline_tps=round(float(row["baseline_tps"]), 1) if row["baseline_tps"] is not None else None,
            gain_pct=round(float(row["gain_pct"]), 1) if row["gain_pct"] is not None else None,
            gpu_name=str(row["gpu_name"] or ""),
            trials=trials,
            tuned_at=float(row["tuned_at"] or 0.0),
            summary=build_profile_summary(
                gpu_layers=gpu_layers,
                kv_cache=kv_cache,
                flash_attn=flash_attn,
                ctx_size=ctx_size,
                spec_type=spec_type,
                draft_name=draft_name,
                draft_model=draft_model,
                engine=engine,
            ),
        )

    def save(self, profile: AutoTuneProfile) -> AutoTuneProfile:
        ts = profile.tuned_at or time.time()
        summary = build_profile_summary(
            gpu_layers=profile.gpu_layers,
            kv_cache=profile.kv_cache,
            flash_attn=profile.flash_attn,
            ctx_size=profile.ctx_size,
            spec_type=profile.spec_type,
            draft_name=profile.draft_name,
            draft_model=profile.draft_model,
            engine=profile.engine,
        )
        clean = profile.model_copy(update={"tuned_at": ts, "summary": summary})
        trials_json = json.dumps([t.model_dump() for t in clean.trials])
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO model_autotune_profiles (
                    model_id, model_name, engine, gpu_layers, kv_cache, flash_attn,
                    ctx_size, draft_model, draft_name, spec_type, spec_draft_n_max,
                    measured_tps, ttft_ms, prefill_tps, vram_used_mib, spill_mib,
                    score, baseline_tps, gain_pct, gpu_name, trials_json, tuned_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(model_id) DO UPDATE SET
                    model_name = excluded.model_name,
                    engine = excluded.engine,
                    gpu_layers = excluded.gpu_layers,
                    kv_cache = excluded.kv_cache,
                    flash_attn = excluded.flash_attn,
                    ctx_size = excluded.ctx_size,
                    draft_model = excluded.draft_model,
                    draft_name = excluded.draft_name,
                    spec_type = excluded.spec_type,
                    spec_draft_n_max = excluded.spec_draft_n_max,
                    measured_tps = excluded.measured_tps,
                    ttft_ms = excluded.ttft_ms,
                    prefill_tps = excluded.prefill_tps,
                    vram_used_mib = excluded.vram_used_mib,
                    spill_mib = excluded.spill_mib,
                    score = excluded.score,
                    baseline_tps = excluded.baseline_tps,
                    gain_pct = excluded.gain_pct,
                    gpu_name = excluded.gpu_name,
                    trials_json = excluded.trials_json,
                    tuned_at = excluded.tuned_at
                """,
                (
                    clean.model_id,
                    clean.model_name,
                    clean.engine,
                    clean.gpu_layers,
                    clean.kv_cache,
                    clean.flash_attn,
                    clean.ctx_size,
                    clean.draft_model,
                    clean.draft_name,
                    clean.spec_type,
                    clean.spec_draft_n_max,
                    clean.measured_tps,
                    clean.ttft_ms,
                    clean.prefill_tps,
                    clean.vram_used_mib,
                    clean.spill_mib,
                    clean.score,
                    clean.baseline_tps,
                    clean.gain_pct,
                    clean.gpu_name,
                    trials_json,
                    clean.tuned_at,
                ),
            )
            self._conn.commit()
        return clean

    def commit_trials(
        self,
        *,
        model_id: str,
        model_name: str,
        engine: str,
        trials: list[AutoTuneTrial],
        gpu_name: str = "",
        benchmarks: BenchmarkStore | None = None,
    ) -> AutoTuneProfile:
        """Select the winning trial, save to SQLite, and sync real measured tok/s to BenchmarkStore."""
        winner, scored_trials, baseline_tps, gain_pct = score_and_select_winner(trials)
        cand = winner.candidate
        effective_ctx = int(winner.actual_ctx or cand.ctx_size)
        profile = AutoTuneProfile(
            model_id=model_id,
            model_name=model_name,
            engine=engine or "llama.cpp",
            gpu_layers=cand.gpu_layers,
            kv_cache=cand.kv_cache,
            flash_attn=cand.flash_attn,
            ctx_size=effective_ctx,
            draft_model=cand.draft_model,
            draft_name=cand.draft_name,
            spec_type=cand.spec_type or "none",
            spec_draft_n_max=cand.spec_draft_n_max,
            measured_tps=winner.measured_tps,
            ttft_ms=winner.ttft_ms,
            prefill_tps=winner.prefill_tps,
            vram_used_mib=winner.vram_used_mib,
            spill_mib=winner.spill_mib,
            score=winner.score,
            baseline_tps=baseline_tps,
            gain_pct=gain_pct,
            gpu_name=gpu_name,
            trials=scored_trials,
            tuned_at=time.time(),
        )
        saved = self.save(profile)

        # Keep model_benchmarks synchronized with the real measured winning speed.
        if benchmarks is not None:
            benchmarks.record(
                MeasuredBenchmark(
                    model_id=model_id,
                    model_name=model_name,
                    measured_tps=saved.measured_tps,
                    ttft_ms=saved.ttft_ms,
                    prefill_tps=saved.prefill_tps,
                    output_tokens=winner.output_tokens,
                    ctx_size=saved.ctx_size,
                    vram_used_mib=saved.vram_used_mib,
                    spill_mib=saved.spill_mib,
                    engine=saved.engine,
                    source="autotune",
                    measured_at=saved.tuned_at,
                )
            )
        return saved

    def list_all(self) -> list[AutoTuneProfile]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM model_autotune_profiles ORDER BY tuned_at DESC").fetchall()
        return [self._row_to_profile(r) for r in rows]

    def lookup_map(self) -> dict[str, AutoTuneProfile]:
        out: dict[str, AutoTuneProfile] = {}
        for prof in self.list_all():
            norm_id = _norm_key(prof.model_id)
            out[norm_id] = prof
            stem = Path(prof.model_id.replace("\\", "/")).stem.lower()
            if stem:
                out.setdefault(stem, prof)
            out.setdefault(_norm_key(prof.model_name), prof)
            if prof.engine.lower() == "qwen4_fast" or "qwen4_fast" in norm_id:
                out.setdefault("qwen4_fast", prof)
        return out

    def lookup(self, *, model_id: str = "", model_key: str = "", model_name: str = "") -> AutoTuneProfile | None:
        amap = self.lookup_map()
        for raw in (model_id, model_key, model_name):
            if not raw:
                continue
            norm = _norm_key(raw)
            if norm in amap:
                return amap[norm]
            stem = Path(raw.replace("\\", "/")).stem.lower()
            if stem in amap:
                return amap[stem]
        return None

    def delete(self, *, model_id: str = "", model_key: str = "", model_name: str = "") -> bool:
        target = self.lookup(model_id=model_id, model_key=model_key, model_name=model_name)
        if target is None:
            return False
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM model_autotune_profiles WHERE model_id = ?",
                (target.model_id,),
            )
            self._conn.commit()
            return cur.rowcount > 0
