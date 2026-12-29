"""Statistical Scoring, 95% Bootstrap CIs, Paired Quantization McNemar+Holm, 1v1 Duel & Exporters."""

from __future__ import annotations

import base64
import csv
import html as html_mod
import io
import json
import math
import random
import re
from pathlib import Path
from typing import Any

from .models import PILLAR_INFO, PILLAR_ORDER, ExportFormat, PillarId

_QUANT_BPW: dict[str, float] = {
    "F16": 16.0, "BF16": 16.0, "Q8_0": 8.5, "Q6_K": 6.57, "Q5_K_M": 5.69, "Q5_K_S": 5.54,
    "Q4_K_M": 4.85, "Q4_K_S": 4.58, "Q4_0": 4.5, "IQ4_NL": 4.5, "IQ4_XS": 4.25,
    "Q3_K_L": 4.27, "Q3_K_M": 3.91, "Q3_K_P": 3.85, "Q3_K_S": 3.5, "IQ3_M": 3.66,
    "IQ3_S": 3.44, "IQ3_XS": 3.3, "IQ3_XXS": 3.06, "Q2_K": 2.96, "IQ2_M": 2.7, "IQ2_XS": 2.31,
}
_QUANT_STRIP_RE = re.compile(
    r"[-_.]?(?:ud[-_.])?(?:iq[1-4]_[a-z0-9]+|q[2-8]_(?:k_[a-z]|0|1|k)|bf16|f16|fp16|fp8|gguf|ple|ngram|mtp)\b",
    re.IGNORECASE,
)


def compute_effective_score(auto_score: float | None, human_stars: int | None) -> float | None:
    human_norm = round((human_stars - 1) / 4.0, 4) if (human_stars is not None and 1 <= human_stars <= 5) else None
    if auto_score is not None and human_norm is not None:
        return round((auto_score + human_norm) / 2.0, 4)
    if auto_score is not None:
        return round(auto_score, 4)
    return human_norm


def _bootstrap_ci(values: list[float], *, seed: int = 42, n_boot: int = 600) -> tuple[float, float]:
    if not values:
        return (0.0, 0.0)
    if len(values) == 1:
        v = round(values[0] * 100.0, 1)
        return (v, v)
    rng = random.Random(seed)
    n = len(values)
    means: list[float] = []
    for _ in range(n_boot):
        s = 0.0
        for _ in range(n):
            s += values[rng.randrange(n)]
        means.append((s / n) * 100.0)
    means.sort()
    lo = means[max(0, int(0.025 * n_boot))]
    hi = means[min(n_boot - 1, int(0.975 * n_boot))]
    return (round(lo, 1), round(hi, 1))


def _bootstrap_pillar_ci(
    pillar_values: dict[str, list[float]], *, seed: int = 42, n_boot: int = 600
) -> tuple[float, float]:
    """Stratified bootstrap 95% CI matching the exact pillar-weighted `overall_score` estimator."""
    active_groups = [vals for vals in pillar_values.values() if vals]
    if not active_groups:
        return (0.0, 0.0)
    k_pillars = len(active_groups)
    point = round(sum(sum(g) / len(g) for g in active_groups) / k_pillars * 100.0, 1)
    # When every active pillar has only 1 task (e.g. Quick 8-task pack), bootstrap across pillars
    if all(len(g) == 1 for g in active_groups):
        lo, hi = _bootstrap_ci([g[0] for g in active_groups], seed=seed, n_boot=n_boot)
        return (min(point, lo), max(point, hi))
    rng = random.Random(seed)
    means: list[float] = []
    for _ in range(n_boot):
        p_sum = 0.0
        for g in active_groups:
            ng = len(g)
            if ng == 1:
                p_sum += g[0]
            else:
                gs = 0.0
                for _ in range(ng):
                    gs += g[rng.randrange(ng)]
                p_sum += gs / ng
        means.append((p_sum / k_pillars) * 100.0)
    means.sort()
    lo = min(point, round(means[max(0, int(0.025 * n_boot))], 1))
    hi = max(point, round(means[min(n_boot - 1, int(0.975 * n_boot))], 1))
    return (lo, hi)


def _exact_two_sided_sign_p(wins: int, losses: int) -> float:
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2.0**n)
    return min(1.0, round(2.0 * tail, 5))


def _model_family(name: str) -> str:
    clean = Path(name).stem if name.lower().endswith(".gguf") else name
    fam = _QUANT_STRIP_RE.sub("", clean)
    fam = re.sub(r"[-_.]+", " ", fam).strip().lower()
    return fam or clean.lower()


def _model_bpw(quant: str, name: str) -> float:
    q = (quant or "").upper().strip()
    if q in _QUANT_BPW:
        return _QUANT_BPW[q]
    up = name.upper()
    for tag, bpw in _QUANT_BPW.items():
        if tag in up:
            return bpw
    return 4.5


def build_report(
    session: dict[str, Any],
    models: list[dict[str, Any]],
    tasks: list[dict[str, Any]],
    results: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute complete leaderboard, 8-axis radar, failure taxonomy, Pareto metrics & matrix."""
    # Collapse repeats per (model_key, task_id) cleanly
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in results:
        grouped.setdefault((r["model_key"], r["task_id"]), []).append(r)

    task_map = {t["task_id"]: t for t in tasks}
    active_pillars: list[PillarId] = [p for p in PILLAR_ORDER if any(t["pillar"] == p for t in tasks)]

    model_rows: list[dict[str, Any]] = []
    matrix: dict[str, dict[str, dict[str, Any]]] = {t["task_id"]: {} for t in tasks}

    for m in models:
        mk = m["model_key"]
        pillar_eff: dict[str, list[float]] = {p: [] for p in active_pillars}
        pillar_auto: dict[str, list[float]] = {p: [] for p in active_pillars}
        all_eff: list[float] = []
        all_auto: list[float] = []
        all_stars: list[int] = []
        tps_vals: list[float] = []
        ttft_vals: list[float] = []
        prefill_vals: list[float] = []
        vram_vals: list[float] = []
        spill_vals: list[float] = []
        tested_ts: list[float] = []
        total_duration_ms = 0.0
        total_cost_usd = 0.0
        counts = {"passed": 0, "partial": 0, "failed": 0, "skipped": 0, "error": 0, "pending": 0}
        failures: dict[str, int] = {}

        for t in tasks:
            tid = t["task_id"]
            reps = grouped.get((mk, tid), [])
            if not reps:
                counts["pending"] += 1
                matrix[tid][mk] = {"status": "pending", "effective_score": None, "auto_score": None, "human_stars": None}
                continue

            # Latest repeat holds rich artifacts; scores average across repeats
            latest = sorted(reps, key=lambda x: (x.get("repeat_idx", 0), x.get("created_at", 0)))[-1]
            eff_scores = [x["effective_score"] for x in reps if x.get("effective_score") is not None]
            auto_scores = [x["auto_score"] for x in reps if x.get("auto_score") is not None]
            mean_eff = round(sum(eff_scores) / len(eff_scores), 4) if eff_scores else None
            mean_auto = round(sum(auto_scores) / len(auto_scores), 4) if auto_scores else None
            stars = latest.get("human_stars")

            st = latest["status"]
            counts[st] = counts.get(st, 0) + 1
            if latest.get("failure_kind"):
                fk = str(latest["failure_kind"])
                failures[fk] = failures.get(fk, 0) + 1

            if mean_eff is not None:
                pillar_eff[t["pillar"]].append(mean_eff)
                all_eff.append(mean_eff)
            elif st == "error":
                pillar_eff[t["pillar"]].append(0.0)
                all_eff.append(0.0)
            if mean_auto is not None:
                pillar_auto[t["pillar"]].append(mean_auto)
                all_auto.append(mean_auto)
            elif st == "error":
                pillar_auto[t["pillar"]].append(0.0)
                all_auto.append(0.0)
            if stars is not None:
                all_stars.append(int(stars))

            for x in reps:
                total_duration_ms += float(x.get("duration_ms") or 0.0)
                total_cost_usd += float(x.get("cost_usd") or 0.0)
                if x.get("created_at") and float(x["created_at"]) > 0:
                    tested_ts.append(float(x["created_at"]))
                if x.get("decode_tps") and float(x["decode_tps"]) > 0.1 and int(x.get("output_tokens") or 0) >= 8:
                    tps_vals.append(float(x["decode_tps"]))
                if x.get("ttft_ms") is not None and float(x["ttft_ms"]) > 0:
                    ttft_vals.append(float(x["ttft_ms"]))
                if x.get("prefill_tps") and float(x["prefill_tps"]) > 0.1:
                    prefill_vals.append(float(x["prefill_tps"]))
                if x.get("vram_used_mib") and float(x["vram_used_mib"]) > 0:
                    vram_vals.append(float(x["vram_used_mib"]))
                if x.get("spill_mib") is not None:
                    spill_vals.append(float(x["spill_mib"]))

            matrix[tid][mk] = {
                "status": st,
                "effective_score": mean_eff,
                "auto_score": mean_auto,
                "human_stars": stars,
                "human_note": latest.get("human_note", ""),
                "failure_kind": latest.get("failure_kind"),
                "summary": latest.get("summary", ""),
                "decode_tps": latest.get("decode_tps"),
                "ttft_ms": latest.get("ttft_ms"),
                "duration_ms": latest.get("duration_ms"),
                "vram_used_mib": latest.get("vram_used_mib"),
                "spill_mib": latest.get("spill_mib"),
                "checks": latest.get("checks", []),
                "raw_output": latest.get("raw_output", ""),
                "reasoning_output": latest.get("reasoning_output", ""),
                "extracted_code": latest.get("extracted_code", ""),
                "artifacts": latest.get("artifacts", {}),
                "source_session_id": latest.get("session_id"),
                "prompt_tokens": latest.get("prompt_tokens", 0),
                "output_tokens": latest.get("output_tokens", 0),
                "repeats_count": len(reps),
            }

        pillar_scores: dict[str, float | None] = {}
        pillar_auto_scores: dict[str, float | None] = {}
        pillar_has_error: dict[str, bool] = {}
        for p in active_pillars:
            vals = pillar_eff[p]
            p_tasks = [t for t in tasks if t["pillar"] == p]
            p_statuses = [matrix[t["task_id"]][mk]["status"] for t in p_tasks]
            all_skipped = all(s == "skipped" for s in p_statuses)
            has_err = any(s == "error" for s in p_statuses)
            pillar_has_error[p] = has_err
            if vals:
                pillar_scores[p] = round((sum(vals) / len(vals)) * 100.0, 1)
            elif has_err:
                pillar_scores[p] = 0.0
            else:
                pillar_scores[p] = None if all_skipped else None
            avals = pillar_auto[p]
            if avals:
                pillar_auto_scores[p] = round((sum(avals) / len(avals)) * 100.0, 1)
            elif has_err:
                pillar_auto_scores[p] = 0.0
            else:
                pillar_auto_scores[p] = None

        # Fair overall score: average over ALL non-skipped active pillars (runtime `error` counts as 0%, NEVER inflates score!)
        scored_pillar_vals = [v for v in pillar_scores.values() if v is not None]
        overall_score = round(sum(scored_pillar_vals) / len(scored_pillar_vals), 1) if scored_pillar_vals else 0.0
        scored_auto_vals = [v for v in pillar_auto_scores.values() if v is not None]
        auto_overall = round(sum(scored_auto_vals) / len(scored_auto_vals), 1) if scored_auto_vals else 0.0
        ci_lo, ci_hi = _bootstrap_pillar_ci(pillar_eff, seed=int(session.get("seed", 42)) + len(mk))

        mean_tps = round(sum(tps_vals) / len(tps_vals), 1) if tps_vals else None
        median_ttft = round(sorted(ttft_vals)[len(ttft_vals) // 2], 1) if ttft_vals else None
        mean_prefill = round(sum(prefill_vals) / len(prefill_vals), 1) if prefill_vals else None
        peak_vram_mib = round(max(vram_vals), 1) if vram_vals else (0.0 if m.get("kind") == "cloud" else None)
        max_spill_mib = round(max(spill_vals), 1) if spill_vals else None
        vram_gib = (peak_vram_mib / 1024.0) if (peak_vram_mib and peak_vram_mib > 256.0) else None
        score_per_gib = round(overall_score / vram_gib, 1) if vram_gib else None

        completed_n = len(tasks) - counts["pending"]
        model_rows.append(
            {
                "rank": 0,
                "model_key": mk,
                "display_name": m["display_name"],
                "kind": m.get("kind", "local"),
                "engine": m.get("engine", "llama.cpp"),
                "quant": m.get("quant", ""),
                "params_b": m.get("params_b", 0.0),
                "size_bytes": m.get("size_bytes", 0),
                "vision": bool(m.get("vision", False)),
                "overall_score": overall_score,
                "auto_score": auto_overall,
                "ci_low": ci_lo,
                "ci_high": ci_hi,
                "mean_stars": round(sum(all_stars) / len(all_stars), 2) if all_stars else None,
                "pillar_scores": pillar_scores,
                "pillar_auto_scores": pillar_auto_scores,
                "mean_tps": mean_tps,
                "median_ttft_ms": median_ttft,
                "mean_prefill_tps": mean_prefill,
                "peak_vram_mib": peak_vram_mib,
                "max_spill_mib": max_spill_mib,
                "score_per_gib": score_per_gib,
                "total_duration_ms": round(total_duration_ms, 1),
                "total_cost_usd": round(total_cost_usd, 5),
                "counts": counts,
                "error_count": counts.get("error", 0),
                "incomplete": counts.get("error", 0) > 0 or counts.get("pending", 0) > 0,
                "completed_tasks": completed_n,
                "total_tasks": len(tasks),
                "failures": failures,
                "tested_at": max(tested_ts) if tested_ts else None,
            }
        )

    model_rows.sort(
        key=lambda r: (
            r["completed_tasks"] > 0,
            r["overall_score"],
            r["auto_score"],
            r["mean_tps"] or 0.0,
        ),
        reverse=True,
    )
    for idx, row in enumerate(model_rows, start=1):
        row["rank"] = idx

    total_cells = len(models) * len(tasks)
    done_cells = sum(r["completed_tasks"] for r in model_rows)

    return {
        "session": session,
        "pillars": [PILLAR_INFO[p] for p in active_pillars],
        "tasks": tasks,
        "leaderboard": model_rows,
        "matrix": matrix,
        "progress": {
            "completed": done_cells,
            "total": total_cells,
            "pct": round((done_cells / total_cells) * 100.0, 1) if total_cells else 0.0,
        },
        "duel_default": (
            build_duel(model_rows[0]["model_key"], model_rows[1]["model_key"], model_rows, tasks, matrix)
            if len(model_rows) >= 2
            else None
        ),
        "quantizations": build_quant_analysis(model_rows, tasks, matrix, seed=int(session.get("seed", 42))),
    }


def build_duel(
    model_a_key: str,
    model_b_key: str,
    leaderboard: list[dict[str, Any]],
    tasks: list[dict[str, Any]],
    matrix: dict[str, dict[str, dict[str, Any]]],
) -> dict[str, Any] | None:
    """Head-to-head comparison between two models with pillar deltas and divergent tasks."""
    row_a = next((r for r in leaderboard if r["model_key"] == model_a_key), None)
    row_b = next((r for r in leaderboard if r["model_key"] == model_b_key), None)
    if not row_a or not row_b:
        return None

    pillar_deltas: list[dict[str, Any]] = []
    for p in PILLAR_ORDER:
        va = row_a["pillar_scores"].get(p)
        vb = row_b["pillar_scores"].get(p)
        if va is None and vb is None:
            continue
        pillar_deltas.append(
            {
                "pillar": p,
                "label_it": PILLAR_INFO[p]["label_it"],
                "score_a": va,
                "score_b": vb,
                "delta": round((va or 0.0) - (vb or 0.0), 1) if (va is not None and vb is not None) else None,
            }
        )

    wins_a = wins_b = ties = 0
    divergent: list[dict[str, Any]] = []
    for t in tasks:
        tid = t["task_id"]
        ca = matrix.get(tid, {}).get(model_a_key) or {}
        cb = matrix.get(tid, {}).get(model_b_key) or {}
        sa = ca.get("effective_score")
        sb = cb.get("effective_score")
        if sa is None or sb is None:
            continue
        diff = sa - sb
        if diff > 0.08:
            wins_a += 1
            divergent.append(
                {
                    "task_id": tid,
                    "pillar": t["pillar"],
                    "title_it": t["title_it"],
                    "winner": "a",
                    "score_a": round(sa * 100.0, 1),
                    "score_b": round(sb * 100.0, 1),
                    "summary_a": ca.get("summary", ""),
                    "summary_b": cb.get("summary", ""),
                }
            )
        elif diff < -0.08:
            wins_b += 1
            divergent.append(
                {
                    "task_id": tid,
                    "pillar": t["pillar"],
                    "title_it": t["title_it"],
                    "winner": "b",
                    "score_a": round(sa * 100.0, 1),
                    "score_b": round(sb * 100.0, 1),
                    "summary_a": ca.get("summary", ""),
                    "summary_b": cb.get("summary", ""),
                }
            )
        else:
            ties += 1

    p_val = _exact_two_sided_sign_p(wins_a, wins_b)
    return {
        "model_a": row_a,
        "model_b": row_b,
        "score_delta": round(row_a["overall_score"] - row_b["overall_score"], 1),
        "wins_a": wins_a,
        "wins_b": wins_b,
        "ties": ties,
        "sign_test_p": p_val,
        "significant": p_val < 0.05,
        "pillar_deltas": pillar_deltas,
        "divergent_tasks": divergent,
    }


def build_quant_analysis(
    leaderboard: list[dict[str, Any]],
    tasks: list[dict[str, Any]],
    matrix: dict[str, dict[str, dict[str, Any]]],
    *,
    seed: int = 42,
    reference_key: str | None = None,
) -> dict[str, Any]:
    """Paired McNemar + Bootstrap 95% CI + Holm correction across quantizations or manual reference."""
    local_rows = [r for r in leaderboard if r.get("kind") == "local" and r["completed_tasks"] > 0]
    if len(local_rows) < 2:
        return {"available": False, "families": [], "reference_key": None, "rows": []}

    fam_groups: dict[str, list[dict[str, Any]]] = {}
    for r in local_rows:
        fam = _model_family(r["display_name"])
        fam_groups.setdefault(fam, []).append(r)

    multi_fams = [fam for fam, grp in fam_groups.items() if len(grp) >= 2]
    target_members = fam_groups[multi_fams[0]] if multi_fams else local_rows
    target_members = sorted(
        target_members,
        key=lambda r: (_model_bpw(r.get("quant", ""), r["display_name"]), r.get("size_bytes", 0)),
        reverse=True,
    )

    ref = next((r for r in local_rows if r["model_key"] == reference_key), None) if reference_key else target_members[0]
    if ref is None:
        ref = target_members[0]
    compare_list = [r for r in (local_rows if reference_key else target_members) if r["model_key"] != ref["model_key"]]

    raw_rows: list[dict[str, Any]] = []
    for cand in compare_list:
        diffs: list[float] = []
        wins = losses = shared = 0
        for t in tasks:
            tid = t["task_id"]
            sr = (matrix.get(tid, {}).get(ref["model_key"]) or {}).get("effective_score")
            sc = (matrix.get(tid, {}).get(cand["model_key"]) or {}).get("effective_score")
            if sr is None or sc is None:
                continue
            shared += 1
            d = sc - sr
            diffs.append(d)
            if d > 0.05:
                wins += 1
            elif d < -0.05:
                losses += 1
        mean_diff = round((sum(diffs) / len(diffs)) * 100.0, 1) if diffs else 0.0
        ci_lo, ci_hi = _bootstrap_ci(diffs, seed=seed + shared)
        p_raw = _exact_two_sided_sign_p(wins, losses)
        # Approximate minimum detectable gap at ~80% power
        if len(diffs) >= 2:
            m = sum(diffs) / len(diffs)
            sd = math.sqrt(sum((x - m) ** 2 for x in diffs) / (len(diffs) - 1))
            mdg = round(2.8 * (sd / math.sqrt(len(diffs))) * 100.0, 1)
        else:
            mdg = None

        raw_rows.append(
            {
                "model_key": cand["model_key"],
                "display_name": cand["display_name"],
                "quant": cand.get("quant", ""),
                "bpw": _model_bpw(cand.get("quant", ""), cand["display_name"]),
                "size_gb": round((cand.get("size_bytes") or 0) / (1024**3), 2) if cand.get("size_bytes") else None,
                "vram_mib": cand.get("peak_vram_mib"),
                "mean_tps": cand.get("mean_tps"),
                "score": cand["overall_score"],
                "shared_tasks": shared,
                "diff_pct": mean_diff,
                "diff_ci_low": ci_lo,
                "diff_ci_high": ci_hi,
                "wins_vs_ref": wins,
                "losses_vs_ref": losses,
                "p_raw": p_raw,
                "p_holm": p_raw,
                "min_detectable_gap": mdg,
                "verdict": "noise",
            }
        )

    # Holm-Bonferroni correction
    order = sorted(range(len(raw_rows)), key=lambda i: raw_rows[i]["p_raw"])
    m_tests = len(order)
    running_max = 0.0
    for rank_idx, orig_idx in enumerate(order):
        adj = min(1.0, raw_rows[orig_idx]["p_raw"] * (m_tests - rank_idx))
        running_max = max(running_max, adj)
        raw_rows[orig_idx]["p_holm"] = round(running_max, 5)
        ci_excludes_zero = (raw_rows[orig_idx]["diff_ci_low"] > 0) or (raw_rows[orig_idx]["diff_ci_high"] < 0)
        if raw_rows[orig_idx]["p_holm"] < 0.05 and ci_excludes_zero:
            raw_rows[orig_idx]["verdict"] = "real_gain" if raw_rows[orig_idx]["diff_pct"] > 0 else "real_loss"
        else:
            raw_rows[orig_idx]["verdict"] = "noise"

    return {
        "available": True,
        "auto_grouped_families": multi_fams,
        "reference": {
            "model_key": ref["model_key"],
            "display_name": ref["display_name"],
            "quant": ref.get("quant", ""),
            "bpw": _model_bpw(ref.get("quant", ""), ref["display_name"]),
            "score": ref["overall_score"],
            "mean_tps": ref.get("mean_tps"),
            "vram_mib": ref.get("peak_vram_mib"),
        },
        "rows": raw_rows,
    }


# ---------------------------------------------------------------------------
# SELF-CONTAINED REPORT EXPORTERS (HTML, MARKDOWN, CSV, JSON)
# ---------------------------------------------------------------------------
def _inline_png_b64(path_str: str | None) -> str | None:
    if not path_str:
        return None
    p = Path(path_str)
    if not p.is_file() or p.stat().st_size > 1_500_000:
        return None
    try:
        return "data:image/png;base64," + base64.b64encode(p.read_bytes()).decode("ascii")
    except OSError:
        return None


def export_report(report: dict[str, Any], fmt: ExportFormat) -> tuple[str, str]:
    """Return `(content_str, filename)` in `html`, `md`, `csv`, or `json` format."""
    sess = report["session"]
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", sess.get("title") or sess["session_id"])[:42].strip("_") or "benchmark"

    if fmt == "json":
        return json.dumps(report, indent=2, ensure_ascii=False), f"prism_benchmark_{slug}.json"

    if fmt == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "model", "kind", "engine", "task_id", "pillar", "status", "effective_score_pct",
            "auto_score_pct", "human_stars", "failure_kind", "decode_tps", "ttft_ms", "duration_ms",
            "vram_used_mib", "spill_mib", "prompt_tokens", "output_tokens", "summary",
        ])
        for m in report["leaderboard"]:
            mk = m["model_key"]
            for t in report["tasks"]:
                cell = report["matrix"].get(t["task_id"], {}).get(mk, {})
                writer.writerow([
                    m["display_name"], m["kind"], m["engine"], t["task_id"], t["pillar"],
                    cell.get("status", "pending"),
                    round(cell["effective_score"] * 100, 1) if cell.get("effective_score") is not None else "",
                    round(cell["auto_score"] * 100, 1) if cell.get("auto_score") is not None else "",
                    cell.get("human_stars") or "",
                    cell.get("failure_kind") or "",
                    cell.get("decode_tps") or "",
                    cell.get("ttft_ms") or "",
                    cell.get("duration_ms") or "",
                    cell.get("vram_used_mib") or "",
                    cell.get("spill_mib") or "",
                    cell.get("prompt_tokens") or 0,
                    cell.get("output_tokens") or 0,
                    cell.get("summary", ""),
                ])
        return buf.getvalue(), f"prism_benchmark_{slug}.csv"

    if fmt == "md":
        lines = [
            f"# Kikkoderiso Benchmark Report — {sess.get('title') or sess['session_id']}",
            "",
            f"- **Suite:** `v{sess.get('suite_version')}` · **Hash:** `{sess.get('suite_hash')}` · **Pack:** `{sess.get('pack')}` · **Seed:** `{sess.get('seed')}` · **Context:** `{sess.get('ctx_size')}`",
            "",
            "## Classifica Generale",
            "",
            "| # | Modello | Score | IC 95% | Auto | Voto ★ | tok/s | TTFT (ms) | VRAM Peak |",
            "|---:|---|---:|---|---:|---:|---:|---:|---:|",
        ]
        for r in report["leaderboard"]:
            vram = f"{r['peak_vram_mib'] / 1024:.1f} GiB" if r.get("peak_vram_mib") else ("0 (Cloud)" if r["kind"] == "cloud" else "—")
            lines.append(
                f"| {r['rank']} | **{r['display_name']}** | **{r['overall_score']:.1f}%** | [{r['ci_low']:.1f}–{r['ci_high']:.1f}] | "
                f"{r['auto_score']:.1f}% | {r['mean_stars'] or '—'} | {r['mean_tps'] or '—'} | {r['median_ttft_ms'] or '—'} | {vram} |"
            )
        lines.extend(["", "## Dettaglio per Task", ""])
        for t in report["tasks"]:
            lines.append(f"### [{t['pillar'].upper()}] {t['title_it']}")
            for r in report["leaderboard"]:
                cell = report["matrix"].get(t["task_id"], {}).get(r["model_key"], {})
                sc = f"{cell['effective_score'] * 100:.0f}%" if cell.get("effective_score") is not None else "—"
                lines.append(f"- **{r['display_name']}**: `{cell.get('status', 'pending')}` · **{sc}** · {cell.get('summary', '')}")
            lines.append("")
        return "\n".join(lines), f"prism_benchmark_{slug}.md"

    # Self-contained Dark HTML Report with SVG radar & embedded Blender thumbnails
    esc = html_mod.escape
    rows_html = []
    for r in report["leaderboard"]:
        vram = f"{r['peak_vram_mib'] / 1024:.1f} GiB" if r.get("peak_vram_mib") else ("Cloud 0 VRAM" if r["kind"] == "cloud" else "—")
        rows_html.append(
            f"<tr><td>#{r['rank']}</td><td><b>{esc(r['display_name'])}</b><br><small>{esc(r['engine'])}</small></td>"
            f"<td class='g'><b>{r['overall_score']:.1f}%</b></td><td>[{r['ci_low']:.1f}–{r['ci_high']:.1f}]</td>"
            f"<td>{r['mean_tps'] or '—'}</td><td>{r['median_ttft_ms'] or '—'} ms</td><td>{vram}</td></tr>"
        )
    task_blocks = []
    for t in report["tasks"]:
        cols = []
        for r in report["leaderboard"]:
            cell = report["matrix"].get(t["task_id"], {}).get(r["model_key"], {})
            sc = f"{cell['effective_score'] * 100:.0f}%" if cell.get("effective_score") is not None else "—"
            art = cell.get("artifacts") or {}
            img_tag = ""
            if art.get("hero_png"):
                b64 = _inline_png_b64(art["hero_png"])
                if b64:
                    img_tag = f"<img src='{b64}' alt='render' style='width:100%;border:1px solid #2b2a26;margin-top:6px'/>"
            cols.append(
                f"<div class='card'><div class='ch'><b>{esc(r['display_name'])}</b><span>{esc(str(cell.get('status')))} · {sc}</span></div>"
                f"<p class='m'>{esc(str(cell.get('summary', '')))}</p>{img_tag}</div>"
            )
        task_blocks.append(f"<h3>[{esc(t['pillar'].upper())}] {esc(t['title_it'])}</h3><div class='grid'>{''.join(cols)}</div>")

    html_doc = f"""<!DOCTYPE html>
<html lang="it"><head><meta charset="utf-8"><title>Kikkoderiso Benchmark — {esc(sess.get('title') or sess['session_id'])}</title>
<style>
body{{background:#0a0b09;color:#eae6df;font:13px/1.45 ui-monospace,Consolas,monospace;margin:0;padding:28px;max-width:1280px;margin-inline:auto}}
h1,h2,h3{{letter-spacing:.08em;text-transform:uppercase;font-weight:500}}h1{{color:#90c961;border-bottom:1px solid #2c2b28;padding-bottom:10px}}
h3{{color:#e09bb6;margin-top:26px}}table{{width:100%;border-collapse:collapse;margin:14px 0}}
th,td{{padding:8px 10px;border-bottom:1px dashed #2e2d29;text-align:left}}th{{color:#8e8a84;font-size:11px;text-transform:uppercase}}
.g{{color:#90c961}}.m{{color:#9b9790;font-size:12px}}small{{color:#78756e}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px}}
.card{{border:1px solid #2a2926;background:#12110f;padding:10px;border-radius:3px}}
.ch{{display:flex;justify-content:space-between;gap:8px;border-bottom:1px dashed #292824;padding-bottom:6px;margin-bottom:6px}}
</style></head><body>
<h1>KIKKODERISO BENCHMARK · {esc(sess.get('title') or sess['session_id'])}</h1>
<p class="m">Suite v{esc(str(sess.get('suite_version')))} · Hash {esc(str(sess.get('suite_hash')))} · Pack {esc(str(sess.get('pack')))} · Seed {sess.get('seed')} · Context {sess.get('ctx_size')}</p>
<h2>Classifica Generale</h2>
<table><thead><tr><th>#</th><th>Modello</th><th>Score</th><th>IC 95%</th><th>tok/s</th><th>TTFT</th><th>VRAM</th></tr></thead>
<tbody>{''.join(rows_html)}</tbody></table>
<h2>Galleria & Risultati per Task</h2>
{''.join(task_blocks)}
</body></html>"""
    return html_doc, f"prism_benchmark_{slug}.html"
