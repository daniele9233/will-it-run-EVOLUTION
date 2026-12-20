"""Milestone 4 tests: UniRig (Python 3.11 + SDPA fallback), Real Blender 5.3 Auto-Rigging
(15-bone biped + glTF skins/animations + FBX export), Vision Critic cap/patch, and Sistema D+ Memory.

Executable both with `pytest` and pure Python stdlib `unittest`.
"""

from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from prism_core import rigging_3d, studio3d, studio3d_runtimes


def _parse_glb_json(glb_path: Path) -> dict:
    raw = glb_path.read_bytes()
    if raw[:4] != b"glTF":
        raise AssertionError(f"Invalid GLB header in {glb_path}")
    chunk_len, chunk_type = struct.unpack("<II", raw[12:20])
    if chunk_type != 0x4E4F534A:
        raise AssertionError("First GLB chunk is not JSON")
    return json.loads(raw[20 : 20 + chunk_len].decode("utf-8"))


def _write_mock_unirig_worker(path: Path, audit_file: Path) -> None:
    code = textwrap.dedent(f'''
        import argparse, json, os, shutil, sys
        from pathlib import Path

        AUDIT = Path({json.dumps(str(audit_file))})

        def main():
            ap = argparse.ArgumentParser()
            ap.add_argument("--input-mesh", required=True)
            ap.add_argument("--output-glb", required=True)
            ap.add_argument("--output-fbx", default=None)
            ap.add_argument("--use-sdpa", action="store_true")
            args = ap.parse_args()

            assert Path(args.input_mesh).is_file()
            Path(args.output_glb).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(args.input_mesh, args.output_glb)
            if args.output_fbx:
                Path(args.output_fbx).parent.mkdir(parents=True, exist_ok=True)
                Path(args.output_fbx).write_bytes(b"Kaydara FBX Binary  \\x00\\x1a\\x00MOCK_UNIRIG")
            AUDIT.write_text(json.dumps({{"pid": os.getpid(), "use_sdpa": bool(args.use_sdpa)}}), encoding="utf-8")
            print(json.dumps({{
                "event": "done",
                "ok": True,
                "bone_count": 24,
                "animation_names": ["TPose", "Idle_Breath"],
                "triangles": 3200,
                "bounds_m": [1.2, 1.78, 0.45],
            }}))
            return 0

        if __name__ == "__main__":
            raise SystemExit(main())
    ''').strip() + "\n"
    path.write_text(code, encoding="utf-8")


class _MockMemoryEngine:
    def __init__(self) -> None:
        self.scope_id = "studio3d"
        self.storage = SimpleNamespace(max_turn_id=lambda scope: len(self.ingested))
        self.ingested: list[dict] = []

    def retrieve(self, *, query: str, token_budget: int = 400):
        del query, token_budget
        return SimpleNamespace(
            core_memory="Stile preferito utente: animazione 3D con luci calde e silhouette pulita.",
            retrieved_memory="",
        )

    def ingest(self, *, turn_id: int, role: str, content: str, metadata: dict, background: bool = True) -> None:
        self.ingested.append({
            "turn_id": turn_id,
            "role": role,
            "content": content,
            "metadata": metadata,
            "background": background,
        })


class _MockMemoryPool:
    def __init__(self) -> None:
        self.engine = _MockMemoryEngine()

    def get(self, session_id: str, *, project_key: str = "studio3d"):
        del session_id, project_key
        return self.engine


class TestStudio3DMilestone4(unittest.TestCase):
    def test_unirig_runtime_unlocked_and_macos_fallback(self) -> None:
        spec = studio3d_runtimes.RUNTIME_PACK_SPECS["unirig"]
        self.assertTrue(spec["available_to_install"])
        self.assertEqual(spec["python_version"], "3.11")
        self.assertEqual(spec["license_id"], "MIT")

        win_cuda = studio3d_runtimes.evaluate_pack_hardware_support(
            "unirig", cuda_available=True, mps_available=False, vram_total_gb=16.0
        )
        self.assertTrue(win_cuda["supported"])
        self.assertEqual(win_cuda["backend"], "cuda")

        mac_mps = studio3d_runtimes.evaluate_pack_hardware_support(
            "unirig", cuda_available=False, mps_available=True, vram_total_gb=32.0
        )
        self.assertFalse(mac_mps["supported"])
        self.assertIn("Blender", mac_mps["reason"])

    def test_unirig_adapter_isolated_worker_with_sdpa_and_fbx(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mock_worker = tmp_path / "mock_unirig.py"
            audit = tmp_path / "unirig_audit.json"
            _write_mock_unirig_worker(mock_worker, audit)

            src_glb = tmp_path / "input.glb"
            src_glb.write_bytes(b"glTF\x02\x00\x00\x00MOCK")
            out_glb = tmp_path / "rigged.glb"
            out_fbx = tmp_path / "rigged.fbx"

            old_py = os.environ.get("PRISM_STUDIO3D_UNIRIG_PYTHON")
            old_allow = os.environ.get("PRISM_STUDIO3D_UNIRIG_ALLOW_NON_CUDA")
            os.environ["PRISM_STUDIO3D_UNIRIG_PYTHON"] = sys.executable
            os.environ["PRISM_STUDIO3D_UNIRIG_ALLOW_NON_CUDA"] = "1"
            try:
                adapter = rigging_3d.UniRigAdapter(worker_script=mock_worker)
                res = adapter.rig_mesh(
                    input_mesh_glb=src_glb,
                    output_glb=out_glb,
                    output_fbx=out_fbx,
                    use_sdpa_fallback=True,
                    cuda_available=True,
                )
                self.assertTrue(res["ok"])
                self.assertEqual(res["bone_count"], 24)
                self.assertEqual(res["animation_names"], ["TPose", "Idle_Breath"])
                self.assertTrue(res["sdpa_fallback"])
                self.assertTrue(out_glb.is_file())
                self.assertTrue(out_fbx.is_file())
                self.assertTrue(out_fbx.read_bytes().startswith(b"Kaydara FBX Binary"))

                audit_data = json.loads(audit.read_text(encoding="utf-8"))
                self.assertTrue(audit_data["use_sdpa"])
                self.assertNotEqual(audit_data["pid"], os.getpid())
            finally:
                if old_py is None:
                    os.environ.pop("PRISM_STUDIO3D_UNIRIG_PYTHON", None)
                else:
                    os.environ["PRISM_STUDIO3D_UNIRIG_PYTHON"] = old_py
                if old_allow is None:
                    os.environ.pop("PRISM_STUDIO3D_UNIRIG_ALLOW_NON_CUDA", None)
                else:
                    os.environ["PRISM_STUDIO3D_UNIRIG_ALLOW_NON_CUDA"] = old_allow

    def test_vision_critic_pass_cap_and_sistema_d_plus_bridge(self) -> None:
        pool = _MockMemoryPool()
        orch = studio3d.Studio3DOrchestrator(memory_pool=pool)

        hints = orch.retrieve_memory_hints("Costruisci un personaggio")
        self.assertIn("animazione 3D", hints)

        # Vision Critic MUST enforce MAX_CRITIC_PASSES = 2
        with self.assertRaises(ValueError):
            orch.critique_project(
                "proj_dummy",
                runtime={"endpoint": "http://127.0.0.1:8080", "model": "vlm", "vision": True},
                prompt="test",
                pass_number=3,
            )
        with self.assertRaises(ValueError):
            orch.apply_critique_patch("proj_dummy", patch_code="pass", pass_number=3)
        with self.assertRaises(studio3d.ScriptSafetyError):
            orch.apply_critique_patch("proj_dummy", patch_code="import os\nos.system('calc')", pass_number=1)

    def test_real_blender53_character_autorig_skins_animations_fbx_and_patch_e2e(self) -> None:
        blender_bin = studio3d.find_blender_executable()
        if blender_bin is None:
            self.skipTest("Blender executable not installed on test host")

        with tempfile.TemporaryDirectory() as tmp:
            old_data = os.environ.get("PRISM_DATA_DIR")
            os.environ["PRISM_DATA_DIR"] = tmp
            try:
                pool = _MockMemoryPool()
                orch = studio3d.Studio3DOrchestrator(memory_pool=pool)

                # Force Blender Auto-Rig path (cross-platform Windows + macOS fallback!)
                plan = studio3d.build_procedural_plan(
                    "Personaggio robot futuristico animabile",
                    style="animation",
                    mode="sculpt",
                    skill_id="character-rig",
                    auto_rig=True,
                    unirig_available=False,
                )
                self.assertTrue(plan["auto_rig"])
                self.assertEqual([s["id"] for s in plan["steps"]], ["blockout", "rigging", "materials", "lighting"])

                job = orch.start_job(
                    prompt="Personaggio robot futuristico animabile",
                    style="animation",
                    mode="sculpt",
                    skill_id="character-rig",
                    transport="headless",
                    steps=plan["steps"],
                    render_final=True,
                    render_samples=8,
                )
                deadline = time.monotonic() + 180.0
                snap = orch.get_job(job.job_id)
                while snap and snap["status"] in ("queued", "running") and time.monotonic() < deadline:
                    time.sleep(0.25)
                    snap = orch.get_job(job.job_id)

                assert snap is not None
                self.assertEqual(snap["status"], "completed", msg=f"Auto-Rig job failed: {snap.get('error')}")
                self.assertEqual(snap["bone_count"], 15)
                self.assertEqual(snap["rig_engine"], "blender_autorig")
                self.assertIn("TPose", snap["animation_names"])
                self.assertIn("Idle_Breath", snap["animation_names"])
                self.assertEqual(snap["fbx_rel_path"], "master/rigged.fbx")
                self.assertTrue(snap["memory_saved"])
                self.assertEqual(len(pool.engine.ingested), 1)
                self.assertTrue(pool.engine.ingested[0]["background"])

                # Inspect the ACTUAL exported GLB JSON to prove glTF 2.0 `skins` + `animations` exist for Three.js!
                pdir = studio3d.project_dir(snap["project_id"])
                final_glb = pdir / snap["latest_glb"]
                gltf_json = _parse_glb_json(final_glb)
                self.assertGreaterEqual(len(gltf_json.get("skins") or []), 1)
                exported_anim_names = {a.get("name") for a in (gltf_json.get("animations") or [])}
                self.assertTrue({"TPose", "Idle_Breath"} <= exported_anim_names, msg=f"Found anims: {exported_anim_names}")

                # Verify real FBX binary export & hero PNG
                fbx_file = pdir / "master" / "rigged.fbx"
                self.assertTrue(fbx_file.is_file())
                self.assertTrue(fbx_file.read_bytes().startswith(b"Kaydara FBX Binary"))
                self.assertEqual((pdir / snap["latest_render"]).read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

                # Verify Vision Critic patch application updates scene.blend + produces new GLB & hero PNG!
                patch_out = orch.apply_critique_patch(
                    snap["project_id"],
                    patch_code=(
                        "mat = bpy.data.materials.get('Char_Accent')\n"
                        "if mat and mat.use_nodes:\n"
                        "    bsdf = mat.node_tree.nodes.get('Principled BSDF')\n"
                        "    if bsdf: bsdf.inputs['Metallic'].default_value = 0.75\n"
                    ),
                    pass_number=1,
                    style="animation",
                    samples=8,
                )
                self.assertTrue(patch_out["ok"])
                self.assertTrue((pdir / patch_out["glb_path"]).is_file())
                self.assertEqual((pdir / patch_out["render_path"]).read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            finally:
                if old_data is None:
                    os.environ.pop("PRISM_DATA_DIR", None)
                else:
                    os.environ["PRISM_DATA_DIR"] = old_data


if __name__ == "__main__":
    unittest.main()
