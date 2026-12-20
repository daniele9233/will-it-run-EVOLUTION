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
