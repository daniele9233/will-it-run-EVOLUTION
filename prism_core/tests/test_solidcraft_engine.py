"""Unit & real Blender 5.3 handoff integration tests for SolidCraft CAD Engine (Milestone 2).

Executable both with `pytest` and with pure Python stdlib `unittest`.
"""

from __future__ import annotations

import json
import os
import struct
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

from prism_core import solidcraft_engine, studio3d


def _write_mock_solidcraft_cli(path: Path) -> None:
    """Create a cross-platform Python shim speaking real SolidCraft CLI (`run`) & MCP (`mcp`) protocols.

    Produces a 100% spec-compliant glTF 2.0 binary (`.glb`) cube (Y-up meters) so real Blender 5.3
    can import it natively with `bpy.ops.import_scene.gltf`, plus valid `.step` and binary `.stl`.
    """
    shim = textwrap.dedent(r'''
        import json
        import os
        import struct
        import sys
        from pathlib import Path


        def make_valid_cube_glb(scale_m=0.14):
            # Spec-compliant glTF 2.0 binary (.glb) containing a grounded Y-up cube mesh (12 tris, 8 verts)
            h = scale_m * 0.5
            verts = [
                (-h, 0.0, -h), (h, 0.0, -h), (h, scale_m, -h), (-h, scale_m, -h),
                (-h, 0.0,  h), (h, 0.0,  h), (h, scale_m,  h), (-h, scale_m,  h),
            ]
            indices = [
                0, 2, 1, 0, 3, 2,
                4, 5, 6, 4, 6, 7,
                0, 1, 5, 0, 5, 4,
                2, 3, 7, 2, 7, 6,
                1, 2, 6, 1, 6, 5,
                3, 0, 4, 3, 4, 7,
            ]
            pos_bytes = b"".join(struct.pack("<fff", *v) for v in verts)
            idx_bytes = b"".join(struct.pack("<H", i) for i in indices)
            bin_blob = pos_bytes + idx_bytes
            while len(bin_blob) % 4 != 0:
                bin_blob += b"\x00"

            gltf = {
                "asset": {"version": "2.0", "generator": "SolidCraft-Mock-CLI"},
                "scene": 0,
                "scenes": [{"nodes": [0]}],
                "nodes": [{"name": "SolidCraft_Part", "mesh": 0}],
                "meshes": [{
                    "name": "SolidCraft_Body",
                    "primitives": [{
                        "attributes": {"POSITION": 0},
                        "indices": 1,
                        "mode": 4,
                    }],
                }],
                "buffers": [{"byteLength": len(bin_blob)}],
                "bufferViews": [
                    {"buffer": 0, "byteOffset": 0, "byteLength": len(pos_bytes), "target": 34962},
                    {"buffer": 0, "byteOffset": len(pos_bytes), "byteLength": len(idx_bytes), "target": 34963},
                ],
                "accessors": [
                    {
                        "bufferView": 0, "componentType": 5126, "count": 8, "type": "VEC3",
                        "min": [-h, 0.0, -h], "max": [h, scale_m, h],
                    },
                    {
                        "bufferView": 1, "componentType": 5123, "count": len(indices), "type": "SCALAR",
                    },
                ],
            }
            json_bytes = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
            while len(json_bytes) % 4 != 0:
                json_bytes += b" "

            total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_blob)
            header = struct.pack("<III", 0x46546C67, 2, total_len)
            chunk0 = struct.pack("<II", len(json_bytes), 0x4E4F534A) + json_bytes
            chunk1 = struct.pack("<II", len(bin_blob), 0x004E4942) + bin_blob
            return header + chunk0 + chunk1


        def write_export(target_path):
            p = Path(target_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            ext = p.suffix.lower()
            if ext == ".glb":
                p.write_bytes(make_valid_cube_glb())
            elif ext in (".step", ".stp"):
                p.write_text(
                    "ISO-10303-21;\nHEADER;\nFILE_NAME('part.step','2026-12-20',('Prism'),('SolidCraft'),'','','');\n"
                    "ENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n",
                    encoding="utf-8",
                )
            elif ext == ".stl":
                # Valid 84-byte binary STL header + 1 dummy facet
                hdr = b"SolidCraft Binary STL".ljust(80, b" ")
                facet = struct.pack("<12fH", 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0)
                p.write_bytes(hdr + struct.pack("<I", 1) + facet)


        def handle_commands(cmds):
            for entry in cmds:
                cmd = entry.get("command", "")
                params = entry.get("params") or {}
                if cmd in ("file.export", "export.glb", "export.step", "export.stl") and params.get("path"):
                    write_export(params["path"])


        def main():
            args = sys.argv[1:]
            if not args or args[0] == "--version":
                print("solidcraft-cli 0.9.0-test")
                return 0
            if args[0] == "run":
                script_path = Path(args[1])
                data = json.loads(script_path.read_text(encoding="utf-8"))
                handle_commands(data.get("commands") or [])
                if "--out" in args:
                    out_idx = args.index("--out") + 1
                    if out_idx < len(args) and not Path(args[out_idx]).is_file():
                        write_export(args[out_idx])
                print(json.dumps({"triangles": 12, "volume_cm3": 274.4, "area_cm2": 117.6, "bounds_m": [0.14, 0.14, 0.14]}))
                return 0
            if args[0] == "mcp":
                for line in sys.stdin:
                    line = line.strip()
                    if not line:
                        continue
                    msg = json.loads(line)
                    mid = msg.get("id")
                    method = msg.get("method")
                    if method == "initialize":
                        reply = {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2025-06-18", "capabilities": {}}}
                    elif method == "notifications/initialized":
                        continue
                    elif method == "tools/call":
                        params = msg.get("params") or {}
                        name = params.get("name")
                        arguments = params.get("arguments") or {}
                        if name == "batch":
                            handle_commands(arguments.get("commands") or [])
                            reply = {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": "ok"}]}}
                        elif name == "measure":
                            reply = {
                                "jsonrpc": "2.0",
                                "id": mid,
                                "result": {
                                    "structuredContent": {
                                        "triangles": 12,
                                        "volume_cm3": 274.4,
                                        "area_cm2": 117.6,
                                        "bounds_m": [0.14, 0.14, 0.14],
                                    }
                                },
                            }
                        else:
                            reply = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Unknown tool {name}"}}
                    else:
                        reply = {"jsonrpc": "2.0", "id": mid, "result": {}}
                    sys.stdout.write(json.dumps(reply) + "\n")
                    sys.stdout.flush()
                return 0
            return 1


        if __name__ == "__main__":
            raise SystemExit(main())
    ''').strip() + "\n"
    path.write_text(shim, encoding="utf-8")


class TestSolidCraftMilestone2(unittest.TestCase):
    def test_command_allowlist_and_security_gate(self) -> None:
        valid = [
            {"command": "sketch.create", "params": {"plane": "XY"}},
            {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": [40, 30]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "solid.extrude", "params": {"distance": 18}},
            {"command": "solid.fillet", "params": {"radius": 2.5}},
        ]
        self.assertEqual(len(solidcraft_engine.validate_solidcraft_commands(valid)), 5)

        forbidden_batches = [
            [],
            [{"command": "file.insert_step", "params": {"path": "C:/Windows/win.ini"}}],
            [{"command": "file.export", "params": {"path": "../../escape.step"}}],
            [{"command": "export.step", "params": {"path": "x.step"}}],
            [{"command": "shell.exec", "params": {"cmd": "calc"}}],
            [{"command": "solid.extrude", "params": {"distance": float("nan")}}],
            [{"command": "INVALID CMD", "params": {}}],
        ]
        for bad in forbidden_batches:
            with self.assertRaises(solidcraft_engine.SolidCraftSafetyError, msg=f"Should reject {bad}"):
                solidcraft_engine.validate_solidcraft_commands(bad)

    def test_smart_geometry_engine_routing(self) -> None:
        self.assertEqual(
            studio3d.resolve_geometry_engine("auto", mode="box", style="cad", skill_id="cad-engineering", solidcraft_available=True),
            "solidcraft",
        )
        # Graceful fallback to Blender when SolidCraft binary is not installed
        self.assertEqual(
            studio3d.resolve_geometry_engine("auto", mode="box", style="cad", skill_id="cad-engineering", solidcraft_available=False),
            "blender",
        )
        # Sculpting tasks stay on Blender even when SolidCraft is installed
        self.assertEqual(
            studio3d.resolve_geometry_engine("auto", mode="sculpt", style="cycles", skill_id="sculpt-organic", solidcraft_available=True),
            "blender",
        )
        # Explicit solidcraft request without binary raises clean actionable error
        with self.assertRaises(RuntimeError):
            studio3d.resolve_geometry_engine("solidcraft", mode="box", style="cad", skill_id="cad-engineering", solidcraft_available=False)

    def test_cli_and_mcp_transports_plus_zero_vram_parallel_build(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mock_cli = tmp_path / "mock_solidcraft_cli.py"
            _write_mock_solidcraft_cli(mock_cli)

            old_data = os.environ.get("PRISM_DATA_DIR")
            old_sc = os.environ.get("PRISM_SOLIDCRAFT_BIN")
            os.environ["PRISM_DATA_DIR"] = str(tmp_path / "data")
            os.environ["PRISM_SOLIDCRAFT_BIN"] = str(mock_cli)
            solidcraft_engine.clear_solidcraft_cache()
            try:
                status = solidcraft_engine.get_solidcraft_status()
                self.assertTrue(status["available"])
                self.assertIn("0.9.0-test", status["version"] or "")
                self.assertEqual(status["vram_gb"], 0.0)

                cmds = solidcraft_engine.build_solidcraft_cad_steps("Flangia cilindrica meccanica")[0]["commands"]

                # 1. Test CLI `run` transport
                cli_out = solidcraft_engine.execute_solidcraft_cli(
                    cmds,
                    glb_path=tmp_path / "cli_out.glb",
                    step_path=tmp_path / "cli_out.step",
                    stl_path=tmp_path / "cli_out.stl",
                )
                self.assertTrue(cli_out["ok"])
                self.assertEqual(cli_out["transport"], "cli")
                self.assertEqual((tmp_path / "cli_out.glb").read_bytes()[:4], b"glTF")
                self.assertIn("ISO-10303-21", (tmp_path / "cli_out.step").read_text(encoding="utf-8"))
                self.assertGreater((tmp_path / "cli_out.stl").stat().st_size, 84)
                self.assertAlmostEqual(cli_out["metrics"]["volume_cm3"], 274.4)

                # 2. Test MCP stdio JSON-RPC 2.0 transport (`initialize` -> `batch` -> `measure`)
                mcp_out = solidcraft_engine.execute_solidcraft_mcp(
                    cmds,
                    glb_path=tmp_path / "mcp_out.glb",
                    step_path=tmp_path / "mcp_out.step",
                    stl_path=tmp_path / "mcp_out.stl",
                )
                self.assertTrue(mcp_out["ok"])
                self.assertEqual(mcp_out["transport"], "mcp")
                self.assertEqual((tmp_path / "mcp_out.glb").read_bytes()[:4], b"glTF")
                self.assertAlmostEqual(mcp_out["metrics"]["volume_cm3"], 274.4)

                # 3. Prove 0-VRAM Parallel Execution: SolidCraft CAD runs EVEN WHILE GPU Lease is locked!
                orch = studio3d.Studio3DOrchestrator()
                self.assertTrue(orch._gpu_lease_lock.acquire(blocking=False))
                try:
                    fast = orch.build_cad_fast(prompt="Staffa a L con fori M5", style="cad")
                    self.assertTrue(fast["ok"])
                    self.assertFalse(fast["uses_gpu"])
                    self.assertIsNotNone(fast["step_path"])
                    self.assertIsNotNone(fast["stl_path"])

                    plan_no_gpu = studio3d.build_procedural_plan(
                        "Custodia elettronica alluminio",
                        style="cad",
                        mode="box",
                        skill_id="cad-engineering",
                        engine="solidcraft",
                        include_blender_lookdev=False,
                    )
                    self.assertFalse(plan_no_gpu["uses_gpu"])
                    self.assertEqual(len(plan_no_gpu["steps"]), 2)
                    cad_job = orch.start_job(
                        prompt="Custodia elettronica alluminio",
                        style="cad",
                        mode="box",
                        skill_id="cad-engineering",
                        engine="solidcraft",
                        transport="auto",
                        steps=plan_no_gpu["steps"],
                        render_final=False,
                    )
                    deadline = time.monotonic() + 20.0
                    snap = orch.get_job(cad_job.job_id)
                    while snap and snap["status"] in ("queued", "running") and time.monotonic() < deadline:
                        time.sleep(0.1)
                        snap = orch.get_job(cad_job.job_id)
                    assert snap is not None
                    self.assertEqual(snap["status"], "completed", msg=f"CAD job failed: {snap.get('error')}")
                    self.assertFalse(snap["uses_gpu"])
                    self.assertEqual(snap["step_rel_path"], "master/part.step")
                    self.assertEqual(snap["stl_rel_path"], "master/part.stl")
                finally:
                    orch._gpu_lease_lock.release()
            finally:
                solidcraft_engine.clear_solidcraft_cache()
                if old_data is None:
                    os.environ.pop("PRISM_DATA_DIR", None)
                else:
                    os.environ["PRISM_DATA_DIR"] = old_data
                if old_sc is None:
                    os.environ.pop("PRISM_SOLIDCRAFT_BIN", None)
                else:
                    os.environ["PRISM_SOLIDCRAFT_BIN"] = old_sc

    def test_solidcraft_to_blender53_lookdev_handoff_e2e(self) -> None:
        blender_bin = studio3d.find_blender_executable()
        if blender_bin is None:
            self.skipTest("Blender executable not installed on test host")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mock_cli = tmp_path / "mock_solidcraft_cli.py"
            _write_mock_solidcraft_cli(mock_cli)

            old_data = os.environ.get("PRISM_DATA_DIR")
            old_sc = os.environ.get("PRISM_SOLIDCRAFT_BIN")
            os.environ["PRISM_DATA_DIR"] = str(tmp_path / "data")
            os.environ["PRISM_SOLIDCRAFT_BIN"] = str(mock_cli)
            solidcraft_engine.clear_solidcraft_cache()
            try:
                plan = studio3d.build_procedural_plan(
                    "Chassis meccanico in alluminio anodizzato",
                    style="cad",
                    mode="box",
                    skill_id="cad-engineering",
                    engine="solidcraft",
                    include_blender_lookdev=True,
                )
                self.assertEqual(plan["resolved_engine"], "solidcraft")
                self.assertTrue(plan["uses_gpu"])
                self.assertEqual([s["kind"] for s in plan["steps"]], ["solidcraft", "solidcraft", "blender", "blender"])

                orch = studio3d.Studio3DOrchestrator()
                job = orch.start_job(
                    prompt="Chassis meccanico in alluminio anodizzato",
                    style="cad",
                    mode="box",
                    skill_id="cad-engineering",
                    engine="solidcraft",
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
                self.assertEqual(snap["status"], "completed", msg=f"Handoff failed: {snap.get('error')}")
                self.assertEqual(snap["engine"], "solidcraft")
                self.assertEqual(snap["step_rel_path"], "master/part.step")
                self.assertEqual(snap["stl_rel_path"], "master/part.stl")
                self.assertEqual(snap["blend_rel_path"], "master/scene.blend")
                self.assertIsNotNone(snap["latest_render"])

                pdir = studio3d.project_dir(snap["project_id"])
                for st in snap["steps"]:
                    self.assertEqual(st["status"], "done")
                    glb = pdir / st["glb_path"]
                    self.assertTrue(glb.is_file())
                    self.assertEqual(glb.read_bytes()[:4], b"glTF")
                self.assertTrue((pdir / "master" / "part.step").is_file())
                self.assertTrue((pdir / "master" / "part.stl").is_file())
                self.assertTrue((pdir / "master" / "scene.blend").is_file())
                hero = pdir / snap["latest_render"]
                self.assertTrue(hero.is_file())
                self.assertEqual(hero.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            finally:
                solidcraft_engine.clear_solidcraft_cache()
                if old_data is None:
                    os.environ.pop("PRISM_DATA_DIR", None)
                else:
                    os.environ["PRISM_DATA_DIR"] = old_data
                if old_sc is None:
                    os.environ.pop("PRISM_SOLIDCRAFT_BIN", None)
                else:
                    os.environ["PRISM_SOLIDCRAFT_BIN"] = old_sc


if __name__ == "__main__":
    unittest.main()
