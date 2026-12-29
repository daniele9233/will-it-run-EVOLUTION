"""Comprehensive unit & real-hardware integration tests for Prism Core (zero LM Studio)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi.testclient import TestClient

from memory_engine.server import create_app
from prism_core import blender_headless
from prism_core.catalog import CatalogService, detect_qwen4_fast
from prism_core.cloud import CloudVault, dpapi_protect, dpapi_unprotect
from prism_core.downloads import DownloadManager, plan_download
from prism_core.fit import analyze_fit, parse_params_b, parse_quant
from prism_core.gateway import SmartVramGateway
from prism_core.hardware import HardwareService, parse_model_spill
from prism_core.workspace_skills import discover_workspace_skills
from prism_core.tools import ApprovalManager, classify_tool, execute_workspace_tool


def test_real_hardware_detection_and_spill_parser() -> None:
    hw = HardwareService()
    prof = hw.detect(force=True)
    assert prof.cpu.threads >= 2
    assert prof.ram.total_gb > 1.0
    assert prof.budget.usable_ram_gb > 0.0
    assert len(prof.drives) >= 1

    live = hw.live()
    assert live.ram_total_gb > 1.0
    if prof.gpus:
        assert live.vram_total_mb >= 0.0

    # Spill parser tests (both generic mark and exact PID targeting)
    sample = (
        "524288000|4120|llama-server|D:\\Models\\llama.cpp\\llama-server.exe\n"
        "104857600|9999|chrome|C:\\Program Files\\Google\\Chrome\\chrome.exe\n"
        "209715200|7777|qwen4_fast_iq|D:\\Models\\qwen4_fast\\src\\qwen4_fast_iq.exe\n"
    )
    assert parse_model_spill(sample) == 700.0
    assert parse_model_spill(sample, target_pid=4120) == 500.0
    assert parse_model_spill(sample, target_pid=9999) == 100.0


def test_fit_engine_verdicts_and_moe_speed() -> None:
    hw = HardwareService()
    budget = hw.detect().budget
    assert parse_params_b("Qwen4-35B-A3B-IQ3_XXS") == (35.0, 3.0)
    assert parse_quant("Holo-3.1-9B.Q4_K_M.gguf") == "Q4_K_M"

    fit_small = analyze_fit(budget=budget, params_b=8.0, quant="Q4_K_M", ctx_size=16384)
    assert fit_small.verdict in ("PERFECT", "EXCELLENT", "GOOD", "USABLE", "CPU_ONLY")
    assert fit_small.quality_pct == 97.6
    assert fit_small.estimated_tps > 0.0

    fit_huge = analyze_fit(budget=budget, params_b=405.0, quant="F16", ctx_size=32768)
    assert fit_huge.verdict == "IMPOSSIBLE"
    assert fit_huge.score == 0


def test_catalog_local_and_qwen4_fast_detection() -> None:
    hw = HardwareService()
    cat = CatalogService(hw)
    res = cat.search(scope="all", live_hf=False)
    assert res["total"] >= 10
    assert "budget" in res
    # On this PC D:\Models\qwen4_fast is installed; verify detection doesn't crash regardless
    q4 = detect_qwen4_fast()
    if q4 is not None:
        assert q4["serve"].is_file()
        assert q4["engine"].is_file()


def test_download_manager_disk_safety_gate_blocks_overflow(tmp_path: Path) -> None:
    # Requesting 900,000 GiB must ALWAYS be refused by Disk-Safety Gate!
    huge_bytes = 900_000 * (1024**3)
    plan = plan_download(tmp_path, huge_bytes, reserve_gb=15.0)
    assert plan.allowed is False
    assert "Disk-Safety Gate" in plan.reason

    mgr = DownloadManager(db_path=tmp_path / "dl.sqlite3", models_dir=tmp_path / "models")
    try:
        rec, rej_plan = mgr.enqueue(
            repo="owner/giant",
            filename="giant-Q8_0.gguf",
            url="https://example.invalid/giant.gguf",
            size_bytes=huge_bytes,
            start_immediately=False,
        )
        assert rec is None
        assert rej_plan.allowed is False
    finally:
        mgr.close()


def test_smart_vram_gateway_linear_learning_and_two_strike_spill(tmp_path: Path) -> None:
    hw = HardwareService()
    gw = SmartVramGateway(hw, db_path=tmp_path / "gw.sqlite3")
    try:
        key = "test-9b-q4_k_m"
        # Record 2 non-spilling points -> learns exact linear slope (40 MiB / 1K ctx, fixed ~6000 MiB)
        r1 = gw.record_load(key, ctx_size=8192, vram_delta_mib=6328.0, spill_mib_override=0.0, measured_tps=64.0)
        assert r1["profile"]["source"] == "measured_1pt"
        r2 = gw.record_load(key, ctx_size=32768, vram_delta_mib=7311.0, spill_mib_override=0.0, measured_tps=61.0)
        assert r2["profile"]["source"] == "learned_linear"
        assert 38.0 <= r2["profile"]["per_1k_mib"] <= 42.0
        assert 5900.0 <= r2["profile"]["fixed_mib"] <= 6100.0

        # Plan context when only 7200 MiB free (margin 600 -> 6600 usable -> ~15K max ctx)
        plan = gw.plan_context(key, requested_ctx=65536, free_vram_mib_override=7200.0)
        assert plan.clamped is True
        assert 12288 <= plan.recommended_ctx <= 16384

        # Two-strike spill detector: 1st strike warns, 2nd strike triggers auto-shrink!
        s1 = gw.check_spill(key, ctx_size=32768, spill_mib_override=480.0)
        assert s1.spilling is True and s1.strikes == 1 and s1.should_shrink is False
        s2 = gw.check_spill(key, ctx_size=32768, spill_mib_override=520.0)
        assert s2.spilling is True and s2.strikes == 2 and s2.should_shrink is True
        assert s2.recommended_ctx == 16384
    finally:
        gw.close()


def test_gateway_keeps_the_chosen_context_when_the_runtime_splits_the_weights(tmp_path: Path) -> None:
    gw = SmartVramGateway(HardwareService(), db_path=tmp_path / "gw.sqlite3")
    try:
        # 24.8 GB of weights on a 16 GB card: llama.cpp --fit keeps part of them in RAM at any context,
        # so the weights must not eat the context (measured: 64K costs +81 MiB VRAM over 16K).
        moe = "Qwen4-35B-A3B-Q3_K_XXS-00001-of-00002"
        kw = {"size_bytes": 14_460_526_880, "free_vram_mib_override": 14800.0}
        assert gw.plan_context(moe, requested_ctx=65536, **kw).recommended_ctx == 4096
        plan = gw.plan_context(moe, requested_ctx=65536, runtime_fits=True, **kw)
        assert plan.recommended_ctx == 65536
        assert plan.clamped is False

        # The conversation cache itself still has to fit on the card.
        small = gw.plan_context(moe, requested_ctx=131072, runtime_fits=True, size_bytes=14_460_526_880, free_vram_mib_override=4600.0)
        assert small.clamped is True
        assert 16384 <= small.recommended_ctx <= 65536

        # No dedicated GPU: same cautious limit as before.
        cpu = gw.plan_context(moe, requested_ctx=65536, runtime_fits=True, size_bytes=14_460_526_880, free_vram_mib_override=0.0)
        assert cpu.recommended_ctx == 16384
    finally:
        gw.close()


def test_gateway_route_plans_for_the_fitting_runtime_by_default() -> None:
    from prism_core.routes import GatewayPlanReq

    assert GatewayPlanReq(model_key="m").runtime_fits is True


def test_tools_risk_classification_confinement_and_execution(tmp_path: Path) -> None:
    approvals = ApprovalManager()
    existing = tmp_path / "existing.txt"
    existing.write_text("original", encoding="utf-8")

    assert classify_tool("list_dir", {}, workspace=tmp_path).risk == "low"
    assert classify_tool("git", {"args": "status"}, workspace=tmp_path).risk == "low"
    assert classify_tool("git", {"args": "push --force"}, workspace=tmp_path).requires_approval is True
    assert classify_tool("powershell", {"command": "Remove-Item -Recurse -Force foo"}, workspace=tmp_path).requires_approval is True
    # Existing project files are copied first, so changing them needs no approval; deleting them still does.
    assert classify_tool("write_file", {"path": "existing.txt", "content": "x"}, workspace=tmp_path).requires_approval is False
    assert classify_tool("write_file", {"path": "new_file.py", "content": "print(1)"}, workspace=tmp_path).requires_approval is False
    assert classify_tool("delete_file", {"path": "existing.txt"}, workspace=tmp_path).requires_approval is True

    # Execute safe write + read + run_python + confinement block
    w_res = execute_workspace_tool("write_file", {"path": "sub/demo.py", "content": "print('OK_PRISM')"}, workspace=tmp_path, approvals=approvals, session_id="s1")
    assert w_res.ok is True and w_res.saved_file == "sub/demo.py"
    # Rewriting file created in same session is MEDIUM (no approval needed!)
    assert classify_tool("write_file", {"path": "sub/demo.py", "content": "print(2)"}, workspace=tmp_path, created_in_session=approvals.created_for("s1")).requires_approval is False

    py_res = execute_workspace_tool("run_python", {"code": "print(6 * 7)"}, workspace=tmp_path)
    assert py_res.ok is True and "42" in py_res.output

    esc_res = execute_workspace_tool("read_file", {"path": "../../Windows/win.ini"}, workspace=tmp_path)
    assert esc_res.ok is False and "fuori dal workspace" in esc_res.output


def test_workspace_skills_and_ecc_catalog(tmp_path: Path) -> None:
    sdir = tmp_path / ".agents" / "skills" / "blender-piazza"
    sdir.mkdir(parents=True)
    (sdir / "SKILL.md").write_text("---\nname: blender-piazza\ndescription: Guida architettura piazza 3D\n---\nUsa sempre wir_box e wir_material.\n", encoding="utf-8")

    found = discover_workspace_skills(tmp_path, "Costruisci una blender-piazza con colonne")
    assert found["matched_count"] == 1
    assert "wir_box" in found["prompt_block"]



def test_cloud_dpapi_encryption_roundtrip(tmp_path: Path) -> None:
    raw = b"sk-test-super-secret-prism-key-987654321"
    enc = dpapi_protect(raw)
    assert enc != raw  # on Windows must be real DPAPI ciphertext!
    assert dpapi_unprotect(enc) == raw

    vault = CloudVault(secrets_dir=tmp_path / "secrets")
    saved = vault.save_key("claude", "sk-ant-demo-key-1234567890ABCD")
    assert saved["configured"] is True and saved["hint"] == "…ABCD"
    assert vault.load_key("claude") == "sk-ant-demo-key-1234567890ABCD"
    st = vault.status()
    assert any(p["id"] == "claude" and p["configured"] for p in st["providers"])
    assert any(m["key"] == "cloud:claude:claude-fable-5-2" for m in st["models"])
    vault.delete_key("claude")
    assert vault.load_key("claude") is None


def test_real_headless_blender_wir_helpers_and_preview_render(tmp_path: Path) -> None:
    st = blender_headless.get_status(session_id="unit_bl", workspace=tmp_path)
    if not st.available:
        return  # Skip cleanly on machines without Blender
    res = blender_headless.execute_scene(
        code=(
            "m = wir_material('Marmo', (0.9, 0.88, 0.84), roughness=0.25)\n"
            "wir_box('Basamento', (0, 0, 0.5), (2.4, 2.4, 1.0), material=m)\n"
            "wir_cylinder('Colonna', (0, 0, 2.0), radius=0.4, depth=2.0, material=m)\n"
            "wir_light('KeyLight', (4, -4, 6), (0, 0, 1), power=450, size=2.0)\n"
            "wir_world((0.08, 0.1, 0.14), strength=0.4)\n"
            "wir_camera('Cam1', [(1, (5.5, -6.0, 4.0), (0, 0, 1.2))], lens=35)\n"
        ),
        session_id="unit_bl",
        workspace=tmp_path,
        render_preview=True,
        width=320,
        height=240,
    )
    assert res.ok is True, f"Blender headless failed: {res.error}"
    assert Path(res.scene_path).is_file()
    assert res.preview_path is not None and Path(res.preview_path).is_file()
    assert res.preview_data_url is not None and res.preview_data_url.startswith("data:image/png;base64,")
    names = {o["name"] for o in res.summary.get("objects", [])}
    assert "Basamento" in names and "Colonna" in names


def test_sidecar_mounts_prism_core_routes_with_auth(tmp_path: Path) -> None:
    token = "prism-core-auth-tok"
    app = create_app(db_path=tmp_path / "mem.sqlite3", api_token=token)
    client = TestClient(app)
    hdr = {"Authorization": f"Bearer {token}"}
    try:
        assert client.get("/v1/hardware/live").status_code == 401
        r_live = client.get("/v1/hardware/live", headers=hdr)
        assert r_live.status_code == 200 and r_live.json()["ram_total_gb"] > 0
        r_mod = client.get("/v1/models/search?live_hf=false", headers=hdr)
        assert r_mod.status_code == 200 and r_mod.json()["total"] >= 10
        r_cloud = client.get("/v1/cloud/status", headers=hdr)
        assert r_cloud.status_code == 200 and len(r_cloud.json()["providers"]) == 4
        r_sculta = client.get("/v1/sculta/status", headers=hdr)
        assert r_sculta.status_code == 200 and "available" in r_sculta.json()
    finally:
        if getattr(app.state, "prism_core", None):
            app.state.prism_core.shutdown()
        app.state.pool.shutdown()


def test_sculta_3d_engine_eval_glb_and_studio_preview(tmp_path: Path) -> None:
    from prism_core import sculta_engine

    st = sculta_engine.get_status(session_id="pytest", workspace=tmp_path)
    if not st.available:
        pytest.skip("sculta binary not installed")
    res = sculta_engine.eval_scene(
        'base = box(2, 2, 0.4) | bevel("top_rim", 0.05)\ncol = cylinder(0.25, 1.8) | on(base)\n',
        session_id="pytest",
        workspace=tmp_path,
        view="quad",
        size=512,
    )
    assert res.ok, res.error
    assert Path(res.glb_path).is_file() and Path(res.glb_path).stat().st_size > 200
    assert res.preview_data_url and res.preview_data_url.startswith("data:image/png;base64,")
    assert res.duration_ms < 5000.0


def test_basalt_header_vision_detection_and_strata_nemochonk_info(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os
    import struct
    from prism_core.catalog import _basalt_has_vision, _nemochonk_strata_info

    def make_basalt(path: Path, sections: list[str]) -> None:
        buf = bytearray(64 + 128 * len(sections))
        buf[0:8] = b"BASALTMF"
        struct.pack_into("<I", buf, 8, 1)
        struct.pack_into("<I", buf, 12, len(sections))
        for i, name in enumerate(sections):
            raw = name.encode("utf-8")
            buf[64 + i * 128 : 64 + i * 128 + len(raw)] = raw
        path.write_bytes(bytes(buf))

    with_vis = tmp_path / "qwen4_vis.basalt"
    no_vis = tmp_path / "qwen4_text.basalt"
    make_basalt(with_vis, ["dense", "experts", "vision/mmproj", "dflash2", "meta"])
    make_basalt(no_vis, ["dense", "experts", "dflash2", "meta"])
    assert _basalt_has_vision(with_vis) is True
    assert _basalt_has_vision(no_vis) is False

    strata_root = tmp_path / "strata"
    (strata_root / "control-0.1.96" / "serve").mkdir(parents=True)
    (strata_root / "control-0.1.96" / "serve" / "server.py").write_text("", encoding="utf-8")
    (strata_root / "nemochonk-0.1.96").mkdir(parents=True)
    exe = "strata-nemochonk.exe" if os.name == "nt" else "strata-nemochonk"
    (strata_root / "nemochonk-0.1.96" / exe).write_text("", encoding="utf-8")
    (strata_root / "nemochonk-assets").mkdir(parents=True)
    monkeypatch.setenv("PRISM_STRATA_RUNTIME_DIR", str(strata_root))

    model = tmp_path / "NemoChonk-Nano-95B-A7B-Preview-GSQ-RCO-IQ2_XS.gguf"
    model.write_bytes(b"GGUF")
    assert _nemochonk_strata_info(model) == (True, False)

    (strata_root / "nemochonk-assets" / "NemoChonk-Nano-95B-A7B-Vision.strata").write_bytes(b"VIS")
    assert _nemochonk_strata_info(model) == (True, True)


def test_strata_dynamic_discovery_orders_semver_and_shares_assets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os
    from prism_core.catalog import _discover_strata_roots, _nemochonk_strata_info
    import prism_core.catalog as cat_mod

    for name in ("Strata-0.2.9", "Strata-0.2.44", "Strata-0.2.45", "Strata", "Basalt-RTX40"):
        (tmp_path / name).mkdir()
    ordered = _discover_strata_roots(tmp_path)
    assert [p.name for p in ordered] == ["Strata-0.2.45", "Strata-0.2.44", "Strata-0.2.9", "Strata"]

    # Put engine+control in 0.2.45, vision asset only in sibling 0.2.44
    exe = "strata-nemochonk.exe" if os.name == "nt" else "strata-nemochonk"
    (tmp_path / "Strata-0.2.45" / "control-0.1.97" / "serve").mkdir(parents=True)
    (tmp_path / "Strata-0.2.45" / "control-0.1.97" / "serve" / "server.py").write_text("", encoding="utf-8")
    (tmp_path / "Strata-0.2.45" / "nemochonk-0.1.97").mkdir(parents=True)
    (tmp_path / "Strata-0.2.45" / "nemochonk-0.1.97" / exe).write_text("", encoding="utf-8")
    (tmp_path / "Strata-0.2.44" / "nemochonk-assets").mkdir(parents=True)
    (tmp_path / "Strata-0.2.44" / "nemochonk-assets" / "NemoChonk-Nano-95B-A7B-Vision.strata").write_bytes(b"VIS")

    monkeypatch.delenv("PRISM_STRATA_RUNTIME_DIR", raising=False)
    monkeypatch.setattr(cat_mod, "_strata_nemochonk_roots", lambda: ordered)
    model = tmp_path / "NemoChonk-Nano-95B-A7B-Preview-GSQ-RCO-IQ2_XS.gguf"
    model.write_bytes(b"GGUF")
    assert _nemochonk_strata_info(model) == (True, True)
