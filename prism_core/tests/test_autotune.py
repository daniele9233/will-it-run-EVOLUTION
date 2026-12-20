"""Comprehensive tests for Prism Model Auto-Tune (planner, scoring, SQLite persistence, FastAPI routes)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from memory_engine.server import create_app
from prism_core.autotune import (
    AutoTuneCandidate,
    AutoTuneStore,
    AutoTuneTrial,
    DraftCandidate,
    build_profile_summary,
    plan_autotune_candidates,
    score_and_select_winner,
)
from prism_core.benchmark import BenchmarkStore
from prism_core.hardware import HardwareService


def test_plan_autotune_candidates_covers_all_dimensions_and_draft() -> None:
    hw = HardwareService()
    drafts = [
        DraftCandidate(
            id="Qwen3/Qwen3-0.6B-Q8_0.gguf",
            name="Qwen3-0.6B-Q8_0",
            size_bytes=700 * 1024 * 1024,
            architecture="qwen3",
            spec_type="draft-simple",
            n_max=6,
        )
    ]
    plan = plan_autotune_candidates(
        hardware=hw,
        model_id="Qwen3/Qwen3-14B-Q4_K_M.gguf",
        model_name="Qwen3-14B-Q4_K_M",
        engine="llama.cpp",
        size_bytes=9 * (1024**3),
        layers=40,
        max_context=131_072,
        draft_candidates=drafts,
    )
    assert len(plan.candidates) >= 5
    kv_types = {c.kv_cache for c in plan.candidates}
    fa_modes = {c.flash_attn for c in plan.candidates}
    ctx_sizes = {c.ctx_size for c in plan.candidates}
    assert "q8_0" in kv_types
    assert "q4_0" in kv_types
    assert "f16" in kv_types
    assert "on" in fa_modes
    assert "off" in fa_modes
    assert len(ctx_sizes) >= 2
    spec_cands = [c for c in plan.candidates if c.spec_type != "none"]
    assert len(spec_cands) == 1
    assert spec_cands[0].draft_model == "Qwen3/Qwen3-0.6B-Q8_0.gguf"
    assert spec_cands[0].spec_type == "draft-simple"


def test_plan_autotune_candidates_tight_vram_adds_hybrid_layers() -> None:
    hw = HardwareService()
    # Simulate a huge 28 GiB model so hybrid GPU layer splitting is always planned when a GPU exists.
    plan = plan_autotune_candidates(
        hardware=hw,
        model_id="Big/Huge-32B-Q6_K.gguf",
        model_name="Huge-32B-Q6_K",
        engine="llama.cpp",
        size_bytes=28 * (1024**3),
        layers=64,
        max_context=32_768,
    )
    assert any(c.is_baseline for c in plan.candidates)
    if hw.detect().budget.usable_vram_gb >= 2.0 and hw.detect().budget.usable_vram_gb < 29.0:
        numeric_ngl = [c for c in plan.candidates if c.gpu_layers.isdigit()]
        assert len(numeric_ngl) >= 1


def test_score_and_select_winner_penalizes_spill_and_rewards_tps_and_ttft() -> None:
    c_base = AutoTuneCandidate(
        id="base", label="Baseline", gpu_layers="auto", kv_cache="q8_0", flash_attn="auto", ctx_size=16384, is_baseline=True
    )
    c_spill = AutoTuneCandidate(
        id="spill", label="Spilling", gpu_layers="all", kv_cache="f16", flash_attn="on", ctx_size=32768
    )
    c_clean = AutoTuneCandidate(
        id="clean", label="Clean q4_0 + Draft", gpu_layers="all", kv_cache="q4_0", flash_attn="on", ctx_size=32768,
        draft_model="draft.gguf", draft_name="Draft-0.6B", spec_type="draft-simple", spec_draft_n_max=6,
    )
    c_fail = AutoTuneCandidate(
        id="fail", label="OOM", gpu_layers="all", kv_cache="f16", flash_attn="off", ctx_size=65536
    )

    trials = [
        AutoTuneTrial(candidate=c_base, ok=True, measured_tps=40.0, ttft_ms=320.0, spill_mib=0.0, output_tokens=56),
        AutoTuneTrial(candidate=c_spill, ok=True, measured_tps=52.0, ttft_ms=260.0, spill_mib=950.0, output_tokens=56),
        AutoTuneTrial(candidate=c_clean, ok=True, measured_tps=50.0, ttft_ms=190.0, spill_mib=0.0, output_tokens=56),
        AutoTuneTrial(candidate=c_fail, ok=False, error="OOM", measured_tps=0.0, output_tokens=0),
    ]

    winner, scored, baseline_tps, gain_pct = score_and_select_winner(trials)
    assert winner.candidate.id == "clean"
    assert winner.winner is True
    assert sum(1 for t in scored if t.winner) == 1
    assert baseline_tps == 40.0
    assert gain_pct == 25.0

    with pytest.raises(ValueError):
        score_and_select_winner([AutoTuneTrial(candidate=c_fail, ok=False, error="OOM")])


def test_autotune_store_sqlite_persistence_lookup_and_benchmark_sync(tmp_path: Path) -> None:
    db_file = tmp_path / "prism_core.sqlite3"
    store = AutoTuneStore(db_path=db_file)
    benches = BenchmarkStore(db_path=db_file)
    try:
        c1 = AutoTuneCandidate(
            id="base", label="Baseline", gpu_layers="auto", kv_cache="q8_0", flash_attn="auto", ctx_size=16384, is_baseline=True
        )
        c2 = AutoTuneCandidate(
            id="win",
            label="GPU 100% · KV q4_0 · FA on · 32K",
            gpu_layers="all",
            kv_cache="q4_0",
            flash_attn="on",
            ctx_size=32768,
            draft_model="Qwen3/Qwen3-0.6B.gguf",
            draft_name="Qwen3-0.6B",
            spec_type="draft-simple",
            spec_draft_n_max=6,
        )
        saved = store.commit_trials(
            model_id=r"Qwen3\Qwen3-14B-Q4_K_M.gguf",
            model_name="Qwen3-14B-Q4_K_M",
            engine="llama.cpp",
            gpu_name="RTX 4090",
            benchmarks=benches,
            trials=[
                AutoTuneTrial(candidate=c1, ok=True, measured_tps=42.0, ttft_ms=280.0, output_tokens=56),
                AutoTuneTrial(candidate=c2, ok=True, measured_tps=63.0, ttft_ms=175.0, vram_used_mib=11200.0, spill_mib=0.0, output_tokens=56),
            ],
        )
        assert saved.gpu_layers == "all"
        assert saved.kv_cache == "q4_0"
        assert saved.flash_attn == "on"
        assert saved.ctx_size == 32768
        assert saved.draft_model == "Qwen3/Qwen3-0.6B.gguf"
        assert saved.spec_type == "draft-simple"
        assert saved.measured_tps == 63.0
        assert saved.gain_pct == 50.0
        assert "KV q4_0" in saved.summary
        assert "Draft Qwen3-0.6B" in saved.summary

        # Lookup works by exact id, forward-slash id, stem model_key, and model_name
        assert store.lookup(model_id="Qwen3/Qwen3-14B-Q4_K_M.gguf") is not None
        assert store.lookup(model_key="Qwen3-14B-Q4_K_M") is not None
        assert store.lookup(model_name="Qwen3-14B-Q4_K_M") is not None

        # BenchmarkStore received the real measured winning speed with source="autotune"
        bmap = benches.lookup_map()
        brec = bmap.get("qwen3-14b-q4_k_m")
        assert brec is not None
        assert brec.measured_tps == 63.0
        assert brec.ttft_ms == 175.0
        assert brec.source == "autotune"

        # Delete profile cleanly
        assert store.delete(model_key="Qwen3-14B-Q4_K_M") is True
        assert store.lookup(model_key="Qwen3-14B-Q4_K_M") is None
    finally:
        store.close()
        benches.close()


def test_autotune_fastapi_routes_end_to_end(tmp_path: Path) -> None:
    token = "test-autotune-token"
    app = create_app(db_path=str(tmp_path / "memory.sqlite3"), auth_token=token)
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app) as client:
        # 1. Plan
        r_plan = client.post(
            "/v1/autotune/plan",
            headers=headers,
            json={
                "model_id": "Demo/Demo-8B-Q4_K_M.gguf",
                "model_name": "Demo-8B-Q4_K_M",
                "engine": "llama.cpp",
                "size_bytes": 5 * (1024**3),
                "layers": 32,
                "max_context": 65536,
            },
        )
        assert r_plan.status_code == 200
        plan = r_plan.json()
        assert len(plan["candidates"]) >= 4

        # 2. Commit two trials
        c0 = plan["candidates"][0]
        c1 = plan["candidates"][1]
        r_commit = client.post(
            "/v1/autotune/commit",
            headers=headers,
            json={
                "model_id": "Demo/Demo-8B-Q4_K_M.gguf",
                "model_name": "Demo-8B-Q4_K_M",
                "engine": "llama.cpp",
                "gpu_name": "Test GPU",
                "trials": [
                    {"candidate": c0, "ok": True, "measured_tps": 55.0, "ttft_ms": 210.0, "output_tokens": 56},
                    {"candidate": c1, "ok": True, "measured_tps": 71.5, "ttft_ms": 165.0, "output_tokens": 56},
                ],
            },
        )
        assert r_commit.status_code == 200
        saved = r_commit.json()
        assert saved["measured_tps"] == 71.5
        assert saved["gain_pct"] == 30.0

        # 3. Lookup by model_key (as Rust ChatEngine::start does on every model load!)
        r_get = client.get("/v1/autotune/profile", headers=headers, params={"model_key": "Demo-8B-Q4_K_M"})
        assert r_get.status_code == 200
        prof = r_get.json()["profile"]
        assert prof is not None
        assert prof["kv_cache"] == c1["kv_cache"]
        assert prof["flash_attn"] == c1["flash_attn"]
        assert prof["ctx_size"] == c1["ctx_size"]

        # 4. List all
        r_list = client.get("/v1/autotune/profiles", headers=headers)
        assert r_list.status_code == 200
        assert len(r_list.json()["profiles"]) == 1

        # 5. Delete
        r_del = client.delete("/v1/autotune/profile", headers=headers, params={"model_id": "Demo/Demo-8B-Q4_K_M.gguf"})
        assert r_del.status_code == 200
        assert r_del.json()["deleted"] is True

        r_after = client.get("/v1/autotune/profile", headers=headers, params={"model_key": "Demo-8B-Q4_K_M"})
        assert r_after.json()["profile"] is None


def test_build_profile_summary_formats_cleanly() -> None:
    s = build_profile_summary(
        gpu_layers="36",
        kv_cache="q4_0",
        flash_attn="on",
        ctx_size=32768,
        spec_type="draft-simple",
        draft_name="Qwen3-0.6B-Q8_0",
    )
    assert s == "GPU 36L · KV q4_0 · FA on · Ctx 32K · Draft Qwen3-0.6B-Q8_0"
