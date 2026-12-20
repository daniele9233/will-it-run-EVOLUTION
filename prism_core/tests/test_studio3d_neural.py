"""Milestone 3 tests: Isolated Runtime Manager, 15 GiB Disk-Safety Gate, License Guards,
OpenCV->Blender Camera Math, MapAnything (Apache-2.0), and Hunyuan3D-2.1 2-Stage + Blender 5.3 E2E.

Executable both with `pytest` and pure Python stdlib `unittest`.
"""

from __future__ import annotations

import base64
import json
import math
import os
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

from prism_core import neural_3d, studio3d, studio3d_runtimes


_TINY_PNG_B64 = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)

_GLB_HELPER_SRC = r'''
import json, struct
from pathlib import Path

def write_cube_glb(path, size_m=0.6):
    h = size_m * 0.5
    verts = [
        (-h, 0.0, -h), (h, 0.0, -h), (h, size_m, -h), (-h, size_m, -h),
        (-h, 0.0,  h), (h, 0.0,  h), (h, size_m,  h), (-h, size_m,  h),
    ]
    indices = [
        0, 2, 1, 0, 3, 2,  4, 5, 6, 4, 6, 7,
        0, 1, 5, 0, 5, 4,  2, 3, 7, 2, 7, 6,
        1, 2, 6, 1, 6, 5,  3, 0, 4, 3, 4, 7,
    ]
    pos_b = b"".join(struct.pack("<fff", *v) for v in verts)
    idx_b = b"".join(struct.pack("<H", i) for i in indices)
    blob = pos_b + idx_b
    while len(blob) % 4 != 0:
        blob += b"\x00"
    gltf = {
        "asset": {"version": "2.0", "generator": "Prism-Neural-Mock"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": "Neural_Mesh", "mesh": 0}],
        "meshes": [{"name": "Mesh", "primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "mode": 4}]}],
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(pos_b), "target": 34962},
            {"buffer": 0, "byteOffset": len(pos_b), "byteLength": len(idx_b), "target": 34963},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 8, "type": "VEC3", "min": [-h, 0.0, -h], "max": [h, size_m, h]},
            {"bufferView": 1, "componentType": 5123, "count": len(indices), "type": "SCALAR"},
        ],
    }
    jb = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    while len(jb) % 4 != 0:
        jb += b" "
    total = 12 + 8 + len(jb) + 8 + len(blob)
    out = struct.pack("<III", 0x46546C67, 2, total)
    out += struct.pack("<II", len(jb), 0x4E4F534A) + jb
    out += struct.pack("<II", len(blob), 0x004E4942) + blob
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(out)
'''


def _write_mock_mapanything_worker(path: Path) -> None:
    code = _GLB_HELPER_SRC + textwrap.dedent(r'''
        import argparse, os, sys

        def main():
            ap = argparse.ArgumentParser()
            ap.add_argument("--checkpoint", required=True)
            ap.add_argument("--output-glb", required=True)
            ap.add_argument("--output-poses", required=True)
            ap.add_argument("--stride", type=int, default=2)
            ap.add_argument("--images", nargs="+", required=True)
            args = ap.parse_args()

            assert os.environ.get("PYTORCH_ENABLE_MPS_FALLBACK") == "1"
            assert args.checkpoint == "facebook/map-anything-apache"
            for img in args.images:
                assert Path(img).is_file()

            write_cube_glb(args.output_glb, size_m=0.8)
            # OpenCV camera placed 2.4m back along -Z looking toward +Z origin (with slight Y-up offset)
            poses = {
                "checkpoint": args.checkpoint,
                "cameras": [
                    {
                        "index": 0,
                        "fov_deg": 48.0,
                        "c2w_opencv": [
                            [1.0, 0.0, 0.0, 0.0],
                            [0.0, 1.0, 0.0, -0.5],
                            [0.0, 0.0, 1.0, -2.4],
                            [0.0, 0.0, 0.0, 1.0],
                        ],
                    }
                ],
            }
            Path(args.output_poses).write_text(json.dumps(poses, indent=2), encoding="utf-8")
            print(json.dumps({"event": "done", "ok": True, "device": "cuda", "triangles": 12, "bounds_m": [0.8, 0.8, 0.8]}))
            return 0

        if __name__ == "__main__":
            raise SystemExit(main())
    ''')
    path.write_text(code, encoding="utf-8")


def _write_mock_hunyuan_worker(path: Path, audit_log: Path) -> None:
    code = _GLB_HELPER_SRC + textwrap.dedent(f'''
        import argparse, os, sys

        AUDIT_LOG = Path({json.dumps(str(audit_log))})

        def main():
            ap = argparse.ArgumentParser()
            ap.add_argument("--stage", choices=("shape", "paint"), required=True)
            ap.add_argument("--prompt", default="")
            ap.add_argument("--image", default=None)
            ap.add_argument("--input-mesh", default=None)
            ap.add_argument("--output-glb", required=True)
            ap.add_argument("--low-vram", action="store_true")
            args = ap.parse_args()

            if args.stage == "paint":
                assert args.input_mesh and Path(args.input_mesh).is_file()

            write_cube_glb(args.output_glb, size_m=0.7 if args.stage == "shape" else 0.72)
            with AUDIT_LOG.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({{
                    "stage": args.stage,
                    "pid": os.getpid(),
                    "low_vram": bool(args.low_vram),
                    "input_mesh": args.input_mesh,
                }}) + "\\n")
            print(json.dumps({{"event": "done", "ok": True, "stage": args.stage, "triangles": 12, "bounds_m": [0.7, 0.7, 0.7]}}))
            return 0

        if __name__ == "__main__":
            raise SystemExit(main())
    ''')
    path.write_text(code, encoding="utf-8")


class TestStudio3DMilestone3(unittest.TestCase):
    def test_disk_safety_gate_enforces_15_gib_reserve(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # 25 GiB free, needs 16 GiB -> 9 GiB left (< 15 GiB reserve) => BLOCKED!
            blocked = studio3d_runtimes.check_disk_safety_gate(
                tmp, 16.0, free_bytes_override=int(25 * 1024**3)
            )
            self.assertFalse(blocked["allowed"])
            self.assertEqual(blocked["reserve_gb"], 15.0)
            self.assertIn("Disk-Safety Gate", blocked["reason"])

            # 40 GiB free, needs 16 GiB -> 24 GiB left (>= 15 GiB reserve) => ALLOWED!
            ok = studio3d_runtimes.check_disk_safety_gate(
                tmp, 16.0, free_bytes_override=int(40 * 1024**3)
            )
            self.assertTrue(ok["allowed"])
            self.assertEqual(ok["free_after_gb"], 24.0)

    def test_license_guards_and_cross_platform_capability_matrix(self) -> None:
        # 1. MapAnything MUST block non-commercial CC-BY-NC-4.0 checkpoint
        with self.assertRaises(neural_3d.NeuralLicenseError):
            neural_3d.validate_mapanything_checkpoint("facebook/map-anything")
        self.assertEqual(
            neural_3d.validate_mapanything_checkpoint(None),
            "facebook/map-anything-apache",
        )

        # 2. Hunyuan3D install MUST reject without explicit license_accepted=True
        rtm = studio3d_runtimes.StudioRuntimeManager()
        with self.assertRaises(ValueError):
            rtm.start_install(
                "hunyuan3d",
                license_accepted=False,
                cuda_available=True,
                mps_available=False,
                vram_total_gb=16.0,
                free_bytes_override=int(100 * 1024**3),
            )

        # 3. Cross-platform hardware policy: 16 GiB RTX 4080 SUPER vs macOS Apple Silicon MPS
        hy_win16 = studio3d_runtimes.evaluate_pack_hardware_support(
            "hunyuan3d", cuda_available=True, mps_available=False, vram_total_gb=16.0
        )
        self.assertTrue(hy_win16["supported"])
        self.assertEqual(hy_win16["backend"], "cuda")
        self.assertTrue(hy_win16["low_vram_mode"])  # Auto 2-Stage low-VRAM on 16 GiB GPU!

        hy_mac = studio3d_runtimes.evaluate_pack_hardware_support(
            "hunyuan3d", cuda_available=False, mps_available=True, vram_total_gb=32.0
        )
        self.assertFalse(hy_mac["supported"])
        self.assertEqual(hy_mac["backend"], "unsupported_mps")

        ma_mac = studio3d_runtimes.evaluate_pack_hardware_support(
            "mapanything", cuda_available=False, mps_available=True, vram_total_gb=16.0
        )
        self.assertTrue(ma_mac["supported"])
        self.assertEqual(ma_mac["backend"], "mps")

    def test_opencv_to_blender_camera_matrix_math(self) -> None:
        # Identity OpenCV camera at origin looking along +Z (down is +Y, right is +X)
        eye = [
            [1.0, 0.0, 0.0, 0.0],
            [0.0, 1.0, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0],
            [0.0, 0.0, 0.0, 1.0],
        ]
        bl = neural_3d.opencv_c2w_to_blender_matrix(eye)
        # Verify determinant = +1 (right-handed rigid rotation, no mirroring)
        self.assertAlmostEqual(neural_3d._mat3_det(bl), 1.0, places=5)
        # Camera local +X -> Blender +X; local +Y (up) -> Blender +Z; local -Z (look dir) -> Blender +Y!
        look_dir_world = [-bl[0][2], -bl[1][2], -bl[2][2]]
        up_dir_world = [bl[0][1], bl[1][1], bl[2][1]]
        self.assertEqual([round(v, 4) for v in look_dir_world], [0.0, 1.0, 0.0])
        self.assertEqual([round(v, 4) for v in up_dir_world], [0.0, 0.0, 1.0])

        # Verify a translated OpenCV camera at (2, -1, 0) [2m right, 1m UP in OpenCV Y-down]:
        # in glTF Y-up -> (2, +1, 0), in Blender Z-up -> (2, 0, +1)!
        moved = [
            [1.0, 0.0, 0.0, 2.0],
            [0.0, 1.0, 0.0, -1.0],
            [0.0, 0.0, 1.0, 0.0],
            [0.0, 0.0, 0.0, 1.0],
        ]
        bl_moved = neural_3d.opencv_c2w_to_blender_matrix(moved)
        pos_bl = [bl_moved[0][3], bl_moved[1][3], bl_moved[2][3]]
        self.assertEqual([round(v, 4) for v in pos_bl], [2.0, 0.0, 1.0])

    def test_mapanything_and_hunyuan_2stage_e2e_with_real_blender53(self) -> None:
        blender_bin = studio3d.find_blender_executable()
        if blender_bin is None:
            self.skipTest("Blender executable not installed on test host")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ma_worker = tmp_path / "mock_ma.py"
            hy_worker = tmp_path / "mock_hy.py"
            hy_audit = tmp_path / "hy_audit.jsonl"
            _write_mock_mapanything_worker(ma_worker)
            _write_mock_hunyuan_worker(hy_worker, hy_audit)

            saved_env = {
                k: os.environ.get(k)
                for k in (
                    "PRISM_DATA_DIR",
                    "PRISM_STUDIO3D_MAPANYTHING_PYTHON",
                    "PRISM_STUDIO3D_HUNYUAN3D_PYTHON",
                    "PRISM_STUDIO3D_HUNYUAN3D_ALLOW_NON_CUDA",
                )
            }
            os.environ["PRISM_DATA_DIR"] = str(tmp_path / "data")
            os.environ["PRISM_STUDIO3D_MAPANYTHING_PYTHON"] = sys.executable
            os.environ["PRISM_STUDIO3D_HUNYUAN3D_PYTHON"] = sys.executable
            os.environ["PRISM_STUDIO3D_HUNYUAN3D_ALLOW_NON_CUDA"] = "1"
            try:
                orch = studio3d.Studio3DOrchestrator(
                    mapanything=neural_3d.MapAnythingAdapter(worker_script=ma_worker),
                    meshgen=neural_3d.Hunyuan3DAdapter(worker_script=hy_worker),
                )

                # --- 1. MapAnything (Apache-2.0) + Blender 5.3 Metric Camera Match & Cycles Render ---
                ma_plan = studio3d.build_procedural_plan(
                    "Ricostruzione fontana da foto",
                    style="cycles",
                    mode="box",
                    skill_id="photo-reconstruct",
                    engine="mapanything",
                    include_blender_lookdev=True,
                )
                self.assertEqual(ma_plan["resolved_engine"], "mapanything")
                self.assertEqual([s["kind"] for s in ma_plan["steps"]], ["mapanything", "blender", "blender"])

                ma_job = orch.start_job(
                    prompt="Ricostruzione fontana da foto",
                    style="cycles",
                    mode="box",
                    skill_id="photo-reconstruct",
                    engine="mapanything",
                    transport="headless",
                    references=[_TINY_PNG_B64, _TINY_PNG_B64],
                    steps=ma_plan["steps"],
                    render_final=True,
                    render_samples=8,
                )
                deadline = time.monotonic() + 180.0
                snap = orch.get_job(ma_job.job_id)
                while snap and snap["status"] in ("queued", "running") and time.monotonic() < deadline:
                    time.sleep(0.2)
                    snap = orch.get_job(ma_job.job_id)
                assert snap is not None
                self.assertEqual(snap["status"], "completed", msg=f"MapAnything job failed: {snap.get('error')}")
                self.assertEqual(snap["poses_rel_path"], "cameras/poses.json")
                pdir_ma = studio3d.project_dir(snap["project_id"])
                poses = json.loads((pdir_ma / "cameras" / "poses.json").read_text(encoding="utf-8"))
                self.assertIn("matrix_blender", poses["cameras"][0])
                self.assertTrue((pdir_ma / snap["latest_render"]).is_file())
                self.assertEqual((pdir_ma / snap["latest_render"]).read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

                # --- 2. Hunyuan3D-2.1 Strict 2-Stage (PID A != PID B, auto --low-vram) + Blender 5.3 Cycles ---
                hy_plan = studio3d.build_procedural_plan(
                    "Statua organica in bronzo",
                    style="cycles",
                    mode="sculpt",
                    skill_id="neural-sculpt",
                    engine="hunyuan3d",
                    include_blender_lookdev=True,
                )
                self.assertEqual(hy_plan["resolved_engine"], "hunyuan3d")
                self.assertEqual(
                    [s["kind"] for s in hy_plan["steps"]],
                    ["hunyuan3d_shape", "hunyuan3d_paint", "blender", "blender"],
                )

                hy_job = orch.start_job(
                    prompt="Statua organica in bronzo",
                    style="cycles",
                    mode="sculpt",
                    skill_id="neural-sculpt",
                    engine="hunyuan3d",
                    transport="headless",
                    references=[_TINY_PNG_B64],
                    steps=hy_plan["steps"],
                    render_final=True,
                    render_samples=8,
                )
                deadline = time.monotonic() + 180.0
                snap2 = orch.get_job(hy_job.job_id)
                while snap2 and snap2["status"] in ("queued", "running") and time.monotonic() < deadline:
                    time.sleep(0.2)
                    snap2 = orch.get_job(hy_job.job_id)
                assert snap2 is not None
                self.assertEqual(snap2["status"], "completed", msg=f"Hunyuan3D job failed: {snap2.get('error')}")

                # Verify STRICT 2-Stage Process Isolation: Stage 1 PID != Stage 2 PID & --low-vram active!
                audit_rows = [json.loads(line) for line in hy_audit.read_text(encoding="utf-8").splitlines() if line.strip()]
                self.assertEqual([r["stage"] for r in audit_rows], ["shape", "paint"])
                self.assertNotEqual(audit_rows[0]["pid"], audit_rows[1]["pid"])
                self.assertTrue(audit_rows[0]["low_vram"])
                self.assertTrue(audit_rows[1]["low_vram"])
                self.assertTrue(Path(audit_rows[1]["input_mesh"]).is_file())

                pdir_hy = studio3d.project_dir(snap2["project_id"])
                self.assertTrue((pdir_hy / "master" / "scene.blend").is_file())
                self.assertEqual((pdir_hy / snap2["latest_render"]).read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            finally:
                for k, v in saved_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
