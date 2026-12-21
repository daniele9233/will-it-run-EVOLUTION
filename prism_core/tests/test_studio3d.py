"""Unit & integration tests for Prism Studio 3D (Milestone 1).

Executable both with `pytest` and with pure Python stdlib `unittest`!
"""

from __future__ import annotations

import json
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path

from prism_core import studio3d


class TestStudio3DCore(unittest.TestCase):
    def test_ast_safety_blocks_dangerous_code_and_factory_reset(self) -> None:
        safe = "studio_clear_scene()\nbpy.ops.mesh.primitive_cube_add(size=1.0)\n"
        self.assertEqual(studio3d.validate_bpy_script(safe, live_mode=True), safe.strip())

        dangerous_samples = [
            "import subprocess\nsubprocess.run(['calc'])",
            "import os\nos.system('whoami')",
            "import socket\nsocket.socket()",
            "eval('1+1')",
            "bpy.ops.wm.read_factory_settings(use_empty=True)",
        ]
        for snippet in dangerous_samples:
            with self.assertRaises(studio3d.ScriptSafetyError, msg=f"Should reject: {snippet}"):
                studio3d.validate_bpy_script(snippet, live_mode=True)

        # Live mode also blocks open_mainfile so mcp-for-blender socket is never terminated
        with self.assertRaises(studio3d.ScriptSafetyError):
            studio3d.validate_bpy_script("bpy.ops.wm.open_mainfile(filepath='x.blend')", live_mode=True)

    def test_mode_auto_resolution_and_skill_catalog(self) -> None:
        skills = studio3d.list_studio3d_skills()
        ids = {s["id"] for s in skills}
        self.assertTrue({"full-asset", "sculpt-organic", "box-hardsurface", "blender-cycles", "blender-anime"} <= ids)

        self.assertEqual(studio3d.resolve_modeling_mode("auto", "Una scultura organica di un drago", "full-asset"), "sculpt")
        self.assertEqual(studio3d.resolve_modeling_mode("auto", "Un tavolo meccanico CAD con ingranaggi", "full-asset"), "box")
        self.assertEqual(studio3d.resolve_modeling_mode("sculpt", "Un cubo CAD", "box-hardsurface"), "sculpt")
        self.assertEqual(studio3d.resolve_modeling_mode("box", "Un busto scultura", "sculpt-organic"), "box")

    def test_procedural_plans_pass_ast_validation_for_all_modes_and_styles(self) -> None:
        for mode in ("sculpt", "box"):
            for style in ("cycles", "animation", "anime", "low-poly", "cad"):
                plan = studio3d.build_procedural_plan(
                    "Lampada da tavolo moderna",
                    style=style,  # type: ignore[arg-type]
                    mode=mode,  # type: ignore[arg-type]
                    skill_id="full-asset",
                )
                self.assertEqual(plan["resolved_mode"], mode)
                self.assertEqual(len(plan["steps"]), 4)
                for step in plan["steps"]:
                    studio3d.validate_bpy_script(step["code"], live_mode=True)

    def test_workspace_artifact_path_traversal_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old_env = os.environ.get("PRISM_DATA_DIR")
            os.environ["PRISM_DATA_DIR"] = tmp
            try:
                pdir = studio3d.project_dir("proj_test_01", create=True)
                target = pdir / "steps" / "001_blockout.glb"
                studio3d.atomic_write_text(target, "glb_placeholder")
                resolved = studio3d.resolve_project_artifact("proj_test_01", "steps/001_blockout.glb")
                self.assertEqual(resolved, target.resolve())

                for bad_id in ("../escape", "bad/id", "a b", ""):
                    with self.assertRaises(ValueError):
                        studio3d.safe_project_id(bad_id)

                for bad_rel in ("../secret.txt", "steps/../../etc/passwd", ""):
                    with self.assertRaises(ValueError):
                        studio3d.resolve_project_artifact("proj_test_01", bad_rel)
            finally:
                if old_env is None:
                    os.environ.pop("PRISM_DATA_DIR", None)
                else:
                    os.environ["PRISM_DATA_DIR"] = old_env

    def test_mock_mcp_live_tcp_bridge_roundtrip(self) -> None:
        received: list[dict] = []
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        port = srv.getsockname()[1]
        srv.listen(2)

        def _serve() -> None:
            for _ in range(2):
                conn, _ = srv.accept()
                with conn:
                    data = conn.recv(65536)
                    req = json.loads(data.decode("utf-8"))
                    received.append(req)
                    if req.get("type") == "get_scene_info":
                        reply = {"status": "success", "result": {"name": "Scene", "object_count": 3}}
                    else:
                        reply = {"status": "success", "result": {"executed": True, "result": "ok"}}
                    conn.sendall(json.dumps(reply).encode("utf-8"))

        thread = threading.Thread(target=_serve, daemon=True)
        thread.start()
        try:
            probe = studio3d.probe_mcp_live(host="127.0.0.1", port=port)
            self.assertTrue(probe["connected"])
            self.assertEqual(probe["scene_name"], "Scene")
            self.assertEqual(probe["object_count"], 3)

            res = studio3d.mcp_send_command("execute_code", {"code": "x = 1"}, host="127.0.0.1", port=port)
            self.assertTrue(res["executed"])
        finally:
            thread.join(timeout=3.0)
            srv.close()

        self.assertEqual([r["type"] for r in received], ["get_scene_info", "execute_code"])

    def test_headless_blender_real_step_execution_if_installed(self) -> None:
        blender_bin = studio3d.find_blender_executable()
        if blender_bin is None:
            self.skipTest("Blender executable not installed on test host")

        with tempfile.TemporaryDirectory() as tmp:
            old_env = os.environ.get("PRISM_DATA_DIR")
            os.environ["PRISM_DATA_DIR"] = tmp
            try:
                plan = studio3d.build_procedural_plan(
                    "Scultura organica test",
                    style="low-poly",
                    mode="sculpt",
                    skill_id="sculpt-organic",
                )
                orch = studio3d.Studio3DOrchestrator()
                job = orch.start_job(
                    prompt="Scultura organica test",
                    style="low-poly",
                    mode="sculpt",
                    skill_id="sculpt-organic",
                    transport="headless",
                    steps=plan["steps"],
                    render_final=True,
                    render_samples=8,
                )
                # Wait for real Blender 5.3 4-step pipeline + Cycles render to finish
                import time
                deadline = time.monotonic() + 180.0
                snap = orch.get_job(job.job_id)
                while snap and snap["status"] in ("queued", "running") and time.monotonic() < deadline:
                    time.sleep(0.3)
                    snap = orch.get_job(job.job_id)

                self.assertIsNotNone(snap)
                assert snap is not None
                self.assertEqual(snap["status"], "completed", msg=f"Job failed: {snap.get('error')}")
                self.assertEqual(snap["transport"], "headless")
                self.assertGreater(snap["triangles"], 100)
                self.assertIsNotNone(snap["latest_glb"])
                self.assertIsNotNone(snap["latest_render"])

                # Verify all 4 incremental GLBs, master/scene.blend, and hero PNG exist and have valid magic bytes!
                pdir = studio3d.project_dir(snap["project_id"])
                for st in snap["steps"]:
                    self.assertEqual(st["status"], "done")
                    glb = pdir / st["glb_path"]
                    self.assertTrue(glb.is_file(), msg=f"Missing step GLB: {glb}")
                    self.assertEqual(glb.read_bytes()[:4], b"glTF")

                hero = pdir / snap["latest_render"]
                self.assertTrue(hero.is_file())
                self.assertEqual(hero.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
                self.assertTrue((pdir / "master" / "scene.blend").is_file())
                self.assertTrue((pdir / "scene_manifest.json").is_file())

                # Verify re-render from custom Three.js viewport camera pose works cleanly
                rerender = orch.render_project(
                    snap["project_id"],
                    style="cycles",
                    samples=8,
                    camera_pose={"position": [2.2, 1.5, 2.8], "target": [0.0, 0.7, 0.0], "fov": 42.0},
                )
                self.assertTrue(rerender["ok"])
                hero2 = pdir / rerender["render_path"]
                self.assertTrue(hero2.is_file())
                self.assertEqual(hero2.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            finally:
                if old_env is None:
                    os.environ.pop("PRISM_DATA_DIR", None)
                else:
                    os.environ["PRISM_DATA_DIR"] = old_env

    def test_extract_json_object_strips_think_tags(self) -> None:
        raw = '<think>Reasoning about a Chinese temple pagoda...</think>\n```json\n{"summary":"Tempio cinese","steps":[],}\n```'
        parsed = studio3d._extract_json_object(raw)
        self.assertEqual(parsed["summary"], "Tempio cinese")

        # Raw unescaped newline inside JSON string value (common LLM defect)
        broken = '{"summary": "Tempio\ncinese", "steps": [{"id": "blockout", "code": "x = 1\ny = 2",},]}'
        repaired = studio3d._extract_json_object(broken)
        self.assertEqual(repaired["steps"][0]["id"], "blockout")

    def test_parse_llm_blender_plan_delimited_markdown_and_json(self) -> None:
        delimited = (
            "<think>Planning Chinese pagoda step by step...</think>\n"
            "=== SUMMARY ===\n"
            "Tempio cinese a pagoda con colonne rosse e lanterne.\n\n"
            "=== STEP 1: blockout | Blockout Pagoda ===\n"
            "Base e piani principali del tempio.\n"
            "```python\n"
            "studio_clear_scene()\n"
            "bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0, 0, 1.0))\n"
            "obj = bpy.context.active_object\n"
            "obj.name = \"Pagoda_Base\"\n"
            "studio_link(obj)\n"
            "```\n\n"
            "=== STEP 2: detail | Tetti e Colonne ===\n"
            "Colonne rosse e tetti curvi.\n"
            "```python\n"
            "bpy.ops.mesh.primitive_cylinder_add(radius=0.2, depth=2.0, location=(1, 1, 1))\n"
            "studio_link(bpy.context.active_object)\n"
            "```\n\n"
            "=== STEP 3: materials | Materiali PBR ===\n"
            "Lacca rossa e pietra.\n"
            "```python\n"
            "m = studio_material('Lacquer_Red', (0.7, 0.08, 0.06), roughness=0.25)\n"
            "for o in bpy.data.objects:\n"
            "    studio_assign_material(o, m)\n"
            "```\n\n"
            "=== STEP 4: lighting | Luci e Render ===\n"
            "Sole e inquadratura.\n"
            "```python\n"
            "studio_ensure_camera()\n"
            "```\n"
        )
        parsed = studio3d._parse_llm_blender_plan(delimited)
        self.assertIn("Tempio cinese", parsed["summary"])
        self.assertEqual([s["id"] for s in parsed["steps"]], ["blockout", "detail", "materials", "lighting"])
        for step in parsed["steps"]:
            studio3d.validate_bpy_script(step["code"], live_mode=True)

        # Markdown headings + fenced python blocks fallback (including unclosed trailing fence)
        md_fallback = (
            "## Step 1: Blockout\n"
            "```python\nstudio_clear_scene()\nx = 1\n```\n"
            "## Step 2: Dettagli\n"
            "```python\ny = 2\n```\n"
            "## Step 3: Materiali\n"
            "```python\nz = 3\n```\n"
            "## Step 4: Illuminazione\n"
            "```python\nstudio_ensure_camera()\n"
        )
        parsed_md = studio3d._parse_llm_blender_plan(md_fallback)
        self.assertEqual(len(parsed_md["steps"]), 4)
        self.assertEqual([s["id"] for s in parsed_md["steps"]], ["blockout", "detail", "materials", "lighting"])

    def test_fastapi_sidecar_mounts_all_studio3d_post_routes_without_422_query_bug(self) -> None:
        try:
            from fastapi.testclient import TestClient
            from memory_engine.server import create_app
        except ImportError:
            self.skipTest("FastAPI / TestClient not installed in stdlib-only environment")

        app = create_app(db_path=":memory:", prefer_neural=False, use_reranker=False)
        spec = app.openapi()
        for path, methods in spec.get("paths", {}).items():
            for method, op in methods.items():
                if method in ("post", "put", "patch"):
                    bad_query = [
                        p for p in op.get("parameters", [])
                        if p.get("in") == "query" and p.get("name") in ("req", "body", "payload")
                    ]
                    self.assertEqual(
                        bad_query,
                        [],
                        msg=f"PEP 563 local-model bug on {method.upper()} {path}: {bad_query}",
                    )

        client = TestClient(app)
        status_resp = client.get("/v1/studio3d/status")
        self.assertEqual(status_resp.status_code, 200)

        plan_resp = client.post(
            "/v1/studio3d/plan",
            json={
                "prompt": "tempio cinese",
                "style": "cycles",
                "mode": "auto",
                "skill_id": "full-asset",
                "engine": "auto",
                "include_blender_lookdev": True,
                "auto_rig": False,
                "use_memory": False,
            },
        )
        self.assertEqual(plan_resp.status_code, 200, msg=plan_resp.text)
        plan_data = plan_resp.json()
        self.assertEqual(len(plan_data["steps"]), 4)

    def test_headless_large_stdout_no_pipe_deadlock_and_tuple_emission(self) -> None:
        blender_bin = studio3d.find_blender_executable()
        if blender_bin is None:
            self.skipTest("Blender executable not installed on test host")

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            events: list[dict] = []
            # Print > 16 KiB to stdout (4x Windows 4 KiB OS pipe buffer) + pass RGB tuple emission to studio_material!
            step_code = "\n".join([
                "studio_clear_scene()",
                "for _i in range(400):",
                "    print('LOG_BURST_' + ('X' * 48))",
                "bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0.5))",
                "cube = bpy.context.active_object",
                "cube.name = 'Pagoda_Test_Cube'",
                "studio_link(cube)",
                "mat = studio_material('GlowTuple', (1.0, 0.4, 0.1), 0.3, 0.0, 0.0, (1.0, 0.5, 0.2), 0.1, 0.0)",
                "studio_assign_material(cube, mat)",
            ])
            out = studio3d.execute_step_headless(
                step_code,
                glb_path=t / "out.glb",
                blend_path=t / "scene.blend",
                open_existing_blend=False,
                on_live_event=events.append,
            )
            self.assertTrue(out.get("ok"))
            self.assertTrue((t / "out.glb").is_file())
            self.assertTrue(any(e.get("kind") == "object" and e.get("name") == "Pagoda_Test_Cube" for e in events))
            self.assertTrue(any(e.get("kind") == "material" and e.get("name") == "GlowTuple" for e in events))

            # Verify cross-step state bridge: Step 2 can reference `mat` and `cube` defined in Step 1!
            step2_code = "\n".join([
                "bpy.ops.mesh.primitive_plane_add(size=12.0, location=(0, 0, 0))",
                "floor = bpy.context.active_object",
                "floor.name = 'Pavimento_Studio'",
                "studio_link(floor)",
                "studio_assign_material(floor, mat)",
                "studio_ensure_camera()",
            ])
            out2 = studio3d.execute_step_headless(
                step2_code,
                glb_path=t / "out2.glb",
                blend_path=t / "scene.blend",
                open_existing_blend=True,
            )
            self.assertTrue(out2.get("ok"))
            self.assertTrue((t / "out2.glb").is_file())

    def test_headless_cancellation_releases_gpu_lease_and_kills_worker(self) -> None:
        blender_bin = studio3d.find_blender_executable()
        if blender_bin is None:
            self.skipTest("Blender executable not installed on test host")

        with tempfile.TemporaryDirectory() as tmp:
            old_env = os.environ.get("PRISM_DATA_DIR")
            os.environ["PRISM_DATA_DIR"] = tmp
            try:
                import time
                orch = studio3d.Studio3DOrchestrator()
                plan = studio3d.build_procedural_plan("Cubo CAD test", style="cad", mode="box")
                job = orch.start_job(
                    prompt="Cubo CAD test",
                    style="cad",
                    mode="box",
                    skill_id="box-hardsurface",
                    transport="headless",
                    steps=plan["steps"],
                    render_final=True,
                    render_samples=16,
                )
                # Exclusive GPU lease must reject a second concurrent job with RuntimeError
                with self.assertRaises(RuntimeError):
                    orch.start_job(
                        prompt="Second concurrent job",
                        style="cad",
                        mode="box",
                        skill_id="box-hardsurface",
                        transport="headless",
                        steps=plan["steps"],
                    )
                time.sleep(0.4)
                cancel_res = orch.cancel_job(job.job_id)
                self.assertTrue(cancel_res["cancelled"])

                deadline = time.monotonic() + 20.0
                snap = orch.get_job(job.job_id)
                while snap and snap["status"] in ("queued", "running") and time.monotonic() < deadline:
                    time.sleep(0.2)
                    snap = orch.get_job(job.job_id)

                assert snap is not None
                self.assertEqual(snap["status"], "cancelled")
                self.assertEqual(snap["gpu_lease"], "VRAM libera")
                # Verify GPU lease was cleanly released in finally!
                self.assertTrue(orch._gpu_lease_lock.acquire(blocking=False))
                orch._gpu_lease_lock.release()
            finally:
                if old_env is None:
                    os.environ.pop("PRISM_DATA_DIR", None)
                else:
                    os.environ["PRISM_DATA_DIR"] = old_env


if __name__ == "__main__":
    unittest.main()
