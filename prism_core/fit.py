"""Model Fit Engine: GGUF quantization quality, memory calculator, tok/s estimator & 8 verdicts.

Calibrated specifically for Prism's native `llama-server` (`--cache-type-k q8_0 --cache-type-v q8_0`),
`Strata` (`--kv int8`), and `qwen4_fast` (`--kv int8`) runtimes — ZERO LM Studio dependency.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from .hardware import ResourceBudget

FitVerdict = Literal[
    "PERFECT",
    "EXCELLENT",
    "GOOD",
    "USABLE",
    "TIGHT",
    "PARTIAL_OFFLOAD",
    "CPU_ONLY",
    "IMPOSSIBLE",
]
Placement = Literal["GPU", "HYBRID", "CPU", "NONE"]

# (bytes_per_param, speed_bytes_per_param, quality_retention_pct, ppl_delta, label)
QUANT_TABLE: dict[str, tuple[float, float, float, float, str]] = {
    "F16": (2.00, 2.00, 100.0, 0.000, "Lossless FP16"),
    "BF16": (2.00, 2.00, 100.0, 0.000, "Lossless BF16"),
    "Q8_0": (1.06, 1.06, 99.9, 0.002, "Praticamente lossless"),
    "Q6_K": (0.82, 0.82, 99.5, 0.015, "Qualita eccellente"),
    "Q6_K_XL": (0.84, 0.84, 99.6, 0.012, "Qualita eccellente"),
    "Q5_K_M": (0.71, 0.71, 98.8, 0.040, "Ottimo equilibrio"),
    "Q5_K_S": (0.68, 0.68, 98.4, 0.055, "Molto buono"),
    "Q5_0": (0.69, 0.69, 98.1, 0.070, "Buono"),
    "Q4_K_M": (0.60, 0.60, 97.6, 0.085, "Standard consigliato"),
    "Q4_K_S": (0.57, 0.57, 97.0, 0.110, "Compatto bilanciato"),
    "Q4_K_XL": (0.63, 0.63, 98.0, 0.072, "Dynamic 4-bit alto"),
    "IQ4_NL": (0.58, 0.61, 97.8, 0.078, "Importance 4-bit non-lineare"),
    "IQ4_XS": (0.54, 0.57, 96.8, 0.115, "Importance 4-bit compatto"),
    "Q4_0": (0.56, 0.56, 95.8, 0.160, "Legacy 4-bit"),
    "Q3_K_L": (0.51, 0.51, 95.4, 0.180, "3-bit alta precisione"),
    "Q3_K_M": (0.47, 0.47, 94.2, 0.240, "3-bit medio"),
    "Q3_K_S": (0.43, 0.43, 92.5, 0.340, "3-bit compatto"),
    "IQ3_M": (0.46, 0.49, 94.8, 0.210, "Importance 3-bit medio"),
    "IQ3_S": (0.43, 0.46, 93.6, 0.270, "Importance 3-bit stretto"),
    "IQ3_XXS": (0.39, 0.42, 91.8, 0.380, "Importance 3-bit ultra-compatto"),
    "Q4IQ": (0.43, 0.43, 95.5, 0.175, "qwen4_fast nativo IQ"),
    "Q2_K": (0.37, 0.37, 86.5, 0.650, "2-bit degradazione visibile"),
    "IQ2_M": (0.35, 0.38, 89.2, 0.490, "Importance 2-bit medio"),
    "IQ2_XS": (0.31, 0.34, 86.0, 0.680, "Importance 2-bit stretto"),
    "IQ2_XXS": (0.28, 0.31, 82.0, 0.920, "Estremo 2-bit"),
}

_QUANT_RE = re.compile(
    r"(?<![A-Za-z0-9])(BF16|F16|Q8_0|Q6_K_XL|Q6_K|Q5_K_M|Q5_K_S|Q5_0|Q4_K_XL|Q4_K_M|Q4_K_S|Q4_0|"
    r"IQ4_NL|IQ4_XS|Q3_K_L|Q3_K_M|Q3_K_S|IQ3_M|IQ3_S|IQ3_XXS|Q2_K|IQ2_M|IQ2_XS|IQ2_XXS|Q4IQ)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_PARAMS_RE = re.compile(r"(?:^|[^0-9])(\d+(?:\.\d+)?)\s*[bB](?:[^A-Za-z]|$)")
_MOE_ACTIVE_RE = re.compile(r"[Aa](\d+(?:\.\d+)?)\s*[bB](?:[^A-Za-z]|$)")


class FitResult(BaseModel):
    verdict: FitVerdict
    placement: Placement
    score: int = Field(ge=0, le=100)
    quant: str
    quality_pct: float
    quality_label: str
    weights_gb: float
    kv_cache_gb: float
    overhead_gb: float
    total_gb: float
    gpu_offload_pct: int = Field(ge=0, le=100)
    estimated_tps: float
    recommended_ctx: int
    reasons: list[str] = Field(default_factory=list)


def parse_quant(text: str) -> str:
    m = _QUANT_RE.search(text or "")
    if m:
        q = m.group(1).upper()
        if q in QUANT_TABLE:
            return q
    if "q4iq" in (text or "").lower():
        return "Q4IQ"
    return "Q4_K_M"


def parse_params_b(text: str) -> tuple[float, float]:
    """Return `(total_params_b, active_params_b)` parsed from a model name/repo."""
    s = text or ""
    m_tot = _PARAMS_RE.search(s)
    total_b = float(m_tot.group(1)) if m_tot else 8.0
    m_act = _MOE_ACTIVE_RE.search(s)
    active_b = float(m_act.group(1)) if m_act else total_b
    if active_b > total_b:
        active_b = total_b
    return total_b, active_b


def estimate_kv_cache_gb(params_b: float, ctx_size: int, *, kv_quant: str = "q8_0") -> float:
    """Estimate GQA KV-cache footprint in GiB (calibrated for Qwen/Llama/Gemma/Granite)."""
    # Empirically, modern GQA models (4-8 KV heads) use ~0.045-0.085 GiB per 1K ctx at fp16,
    # halved to ~0.024-0.048 GiB per 1K ctx with Prism's default q8_0 KV cache!
    kv_factor = 0.54 if kv_quant.lower() in ("q8_0", "int8") else 1.0
    if params_b <= 4.0:
        gb_per_1k = 0.032
    elif params_b <= 10.0:
        gb_per_1k = 0.062
    elif params_b <= 18.0:
        gb_per_1k = 0.088
    elif params_b <= 36.0:
        gb_per_1k = 0.115
    else:
        gb_per_1k = 0.165
    return round(gb_per_1k * kv_factor * (max(1024, ctx_size) / 1000.0), 2)


def analyze_fit(
    *,
    budget: ResourceBudget,
    params_b: float,
    active_params_b: float | None = None,
    quant: str = "Q4_K_M",
    size_bytes: int | None = None,
    ctx_size: int = 16384,
    kv_quant: str = "q8_0",
    vision_mmproj_gb: float = 0.0,
) -> FitResult:
    """Compute exact memory footprint, placement, speed, quality, and 8-tier Fit verdict."""
    q_norm = quant.upper() if quant.upper() in QUANT_TABLE else parse_quant(quant)
    bpp, speed_bpp, qual_pct, _ppl, qual_label = QUANT_TABLE[q_norm]
    act_b = active_params_b if active_params_b and active_params_b > 0 else params_b

    weights_gb = round(size_bytes / (1024**3), 2) if size_bytes and size_bytes > 0 else round(params_b * bpp, 2)
    kv_gb = estimate_kv_cache_gb(params_b, ctx_size, kv_quant=kv_quant)
    overhead_gb = round(0.45 + vision_mmproj_gb, 2)
    total_gb = round(weights_gb + kv_gb + overhead_gb, 2)

    usable_vram = budget.usable_vram_gb
    usable_ram = budget.usable_ram_gb
    total_mem = usable_vram + usable_ram
    gpu_bw = max(60.0, budget.primary_gpu_bw_gbps or 0.0)
    ram_bw = max(24.0, budget.ram_bw_gbps or 48.0)

    # Bytes read per generated token depend on ACTIVE parameters (crucial for MoE like 35B-A3B!)
    active_read_gb = max(0.35, act_b * speed_bpp)
    reasons: list[str] = []

    if usable_vram > 0 and total_gb <= usable_vram:
        placement: Placement = "GPU"
        offload_pct = 100
        headroom = usable_vram - total_gb
        # Realistic memory-bandwidth efficiency ~62% on llama.cpp CUDA
        tps = round(min(260.0, (gpu_bw * 0.62) / active_read_gb), 1)
        if headroom >= 2.5 and qual_pct >= 96.5:
            verdict: FitVerdict = "PERFECT"
            score = min(100, int(88 + (qual_pct - 96.0) * 3.0))
        elif headroom >= 1.2:
            verdict = "EXCELLENT"
            score = min(94, int(80 + qual_pct * 0.14))
        elif headroom >= 0.4:
            verdict = "GOOD"
            score = int(72 + qual_pct * 0.12)
        else:
            verdict = "TIGHT"
            score = int(62 + qual_pct * 0.10)
        reasons.append(f"Interamente in VRAM ({total_gb:.1f}/{usable_vram:.1f} GiB, margine +{headroom:.1f} GiB)")
        reasons.append(f"KV cache {kv_quant.upper()} a {ctx_size // 1024}K: {kv_gb:.2f} GiB · Qualita {qual_pct:.1f}%")
        rec_ctx = ctx_size
        if headroom >= 3.0:
            rec_ctx = min(131072, max(ctx_size, 32768))
    elif usable_vram > 0 and total_gb <= total_mem:
        placement = "HYBRID"
        vram_for_weights = max(0.0, usable_vram - kv_gb - overhead_gb)
        offload_ratio = max(0.0, min(0.95, vram_for_weights / max(0.2, weights_gb)))
        offload_pct = int(round(offload_ratio * 100))
        gpu_part = active_read_gb * offload_ratio
        cpu_part = active_read_gb * (1.0 - offload_ratio)
        tok_time_s = (gpu_part / (gpu_bw * 0.58)) + (cpu_part / (ram_bw * 0.45))
        tps = round(max(1.5, min(95.0, 1.0 / max(0.005, tok_time_s))), 1)
        if offload_pct >= 75 and tps >= 18.0:
            verdict = "USABLE"
            score = int(56 + offload_pct * 0.16)
        else:
            verdict = "PARTIAL_OFFLOAD"
            score = int(34 + offload_pct * 0.24)
        reasons.append(f"Offload ibrido GPU/RAM ({offload_pct}% GPU, {total_gb:.1f} GiB vs {usable_vram:.1f} GiB VRAM)")
        reasons.append(f"Velocita stimata ~{tps:.1f} tok/s (spill parziale in RAM di sistema)")
        rec_ctx = min(ctx_size, 16384)
    elif total_gb <= usable_ram:
        placement = "CPU"
        offload_pct = 0
        tps = round(max(0.8, (ram_bw * 0.42) / active_read_gb), 1)
        verdict = "CPU_ONLY"
        score = int(20 + min(22.0, tps * 1.4))
        reasons.append(f"Solo CPU/RAM ({total_gb:.1f}/{usable_ram:.1f} GiB RAM, nessuna VRAM sufficiente)")
        rec_ctx = min(ctx_size, 8192)
    else:
        placement = "NONE"
        offload_pct = 0
        tps = 0.0
        verdict = "IMPOSSIBLE"
        score = 0
        reasons.append(f"Richiede {total_gb:.1f} GiB ma il PC offre {total_mem:.1f} GiB totali sicuri (VRAM+RAM)")
        rec_ctx = 4096

    return FitResult(
        verdict=verdict,
        placement=placement,
        score=max(0, min(100, score)),
        quant=q_norm,
        quality_pct=qual_pct,
        quality_label=qual_label,
        weights_gb=weights_gb,
        kv_cache_gb=kv_gb,
        overhead_gb=overhead_gb,
        total_gb=total_gb,
        gpu_offload_pct=offload_pct,
        estimated_tps=tps,
        recommended_ctx=rec_ctx,
        reasons=reasons,
    )
