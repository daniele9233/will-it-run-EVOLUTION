"""Isolated Python 3.10 2-Stage Worker for `Tencent-Hunyuan/Hunyuan3D-2.1` (Optional CUDA Pack).

CRITICAL 16 GiB VRAM HYGIENE:
  - Never loads Shape (~10 GiB) and Paint (~21 GiB) in the same process!
  - Run `--stage shape` -> exports atomic `steps/001_hunyuan_shape.glb` -> exits (OS reclaims 100% VRAM).
  - Run `--stage paint --low-vram` -> fresh process with CPU offload / FP16 -> exports `steps/002_hunyuan_paint.glb` -> exits.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path


def emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    parser = argparse.ArgumentParser(description="Prism Studio 3D Hunyuan3D-2.1 2-Stage Worker")
    parser.add_argument("--stage", choices=("shape", "paint"), required=True)
    parser.add_argument("--prompt", default="")
    parser.add_argument("--image", default=None)
    parser.add_argument("--input-mesh", default=None)
    parser.add_argument("--output-glb", required=True)
    parser.add_argument("--low-vram", action="store_true")
    args = parser.parse_args()

    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

    try:
        import torch
    except Exception as exc:
        emit({"event": "error", "code": "RUNTIME_MISSING", "message": f"PyTorch non disponibile in env-hunyuan3d: {exc}"})
        return 1

    if not torch.cuda.is_available():
        emit({"event": "error", "code": "VRAM_INSUFFICIENT", "message": "Hunyuan3D-2.1 richiede NVIDIA CUDA."})
        return 1

    out_glb = Path(args.output_glb)
    out_glb.parent.mkdir(parents=True, exist_ok=True)

    try:
        if args.stage == "shape":
            emit({"event": "stage", "stage": "hunyuan3d_shape", "pct": 15, "label": "Caricamento Hunyuan3D-DiT Shape (~10 GiB)…"})
            from hy3dshape.pipelines import Hunyuan3DDiTFlowMatchingPipeline

            pipeline = Hunyuan3DDiTFlowMatchingPipeline.from_pretrained("tencent/Hunyuan3D-2.1")
            if args.low_vram and hasattr(pipeline, "enable_model_cpu_offload"):
                pipeline.enable_model_cpu_offload()
            else:
                pipeline = pipeline.to("cuda")

            emit({"event": "progress", "stage": "hunyuan3d_shape", "pct": 55, "label": "Generazione geometria neurale 3D…"})
            mesh = pipeline(image=args.image)[0] if args.image else pipeline(prompt=args.prompt)[0]

            fd, tmp_glb = tempfile.mkstemp(prefix=".hy_shape_", suffix=".glb", dir=str(out_glb.parent))
            os.close(fd)
            try:
                mesh.export(tmp_glb)
                os.replace(tmp_glb, out_glb)
            finally:
                if os.path.exists(tmp_glb):
                    os.unlink(tmp_glb)

            tris = int(len(getattr(mesh, "faces", [])))
            extents = [round(float(v), 4) for v in getattr(mesh, "extents", [1.0, 1.0, 1.0])]
            emit({"event": "done", "ok": True, "stage": "shape", "triangles": tris, "bounds_m": extents})
            return 0

        # Stage 2: PBR Paint in a fresh isolated process!
        if not args.input_mesh or not Path(args.input_mesh).is_file():
            emit({"event": "error", "code": "MISSING_INPUT", "message": "Mesh intermedia Stage 1 mancante per Paint PBR."})
            return 1

        emit({"event": "stage", "stage": "hunyuan3d_paint", "pct": 15, "label": "Caricamento Hunyuan3D-Paint PBR (Stage 2/2)…"})
        from hy3dpaint.textureGenPipeline import Hunyuan3DPaintConfig, Hunyuan3DPaintPipeline

        cfg = Hunyuan3DPaintConfig(max_num_view=4 if args.low_vram else 6, resolution=512 if args.low_vram else 768)
        paint_pipe = Hunyuan3DPaintPipeline(cfg)
        if args.low_vram and hasattr(paint_pipe, "enable_model_cpu_offload"):
            paint_pipe.enable_model_cpu_offload()

        emit({"event": "progress", "stage": "hunyuan3d_paint", "pct": 55, "label": "Sintesi texture PBR multi-vista…"})
        fd, tmp_glb = tempfile.mkstemp(prefix=".hy_paint_", suffix=".glb", dir=str(out_glb.parent))
        os.close(fd)
        try:
            paint_pipe(mesh_path=args.input_mesh, image_path=args.image, output_mesh_path=tmp_glb)
            os.replace(tmp_glb, out_glb)
        finally:
            if os.path.exists(tmp_glb):
                os.unlink(tmp_glb)

        import trimesh
        loaded = trimesh.load(str(out_glb), force="mesh")
        tris = int(len(getattr(loaded, "faces", [])))
        extents = [round(float(v), 4) for v in getattr(loaded, "extents", [1.0, 1.0, 1.0])]
        emit({"event": "done", "ok": True, "stage": "paint", "triangles": tris, "bounds_m": extents})
        return 0
    except Exception as exc:
        emit({"event": "error", "code": "WORKER_CRASH", "message": str(exc)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
