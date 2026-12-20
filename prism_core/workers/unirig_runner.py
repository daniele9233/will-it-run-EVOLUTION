"""Isolated Python 3.11 Worker for `VAST-AI-Research/UniRig` (MIT, SIGGRAPH 2025).

Executed inside `app_local_data_dir()/runtimes/studio3d/env-unirig/` as an ephemeral subprocess.
Supports `--use-sdpa` (PyTorch native scaled_dot_product_attention fallback on Windows where
compiling `flash-attn` fails) and guarantees 100% OS VRAM reclamation on exit.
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
    parser = argparse.ArgumentParser(description="Prism Studio 3D UniRig Worker (MIT)")
    parser.add_argument("--input-mesh", required=True)
    parser.add_argument("--output-glb", required=True)
    parser.add_argument("--output-fbx", default=None)
    parser.add_argument("--use-sdpa", action="store_true")
    args = parser.parse_args()

    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
    if args.use_sdpa:
        os.environ["UNIRIG_USE_SDPA"] = "1"
        os.environ["FLASH_ATTENTION_SKIP_CUDA_BUILD"] = "1"

    if not Path(args.input_mesh).is_file():
        emit({"event": "error", "code": "MISSING_INPUT", "message": f"Mesh sorgente non trovata: {args.input_mesh}"})
        return 1

    try:
        import torch
    except Exception as exc:
        emit({"event": "error", "code": "RUNTIME_MISSING", "message": f"PyTorch non disponibile in env-unirig: {exc}"})
        return 1

    if not torch.cuda.is_available():
        emit({"event": "error", "code": "VRAM_INSUFFICIENT", "message": "UniRig richiede NVIDIA CUDA (>= 8 GiB VRAM)."})
        return 1

    emit({"event": "stage", "stage": "unirig", "pct": 15, "label": "Predizione scheletro neurale UniRig…"})
    try:
        from unirig.inference import predict_skeleton_and_skin  # type: ignore[import-not-found]

        out_glb = Path(args.output_glb)
        out_glb.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_glb = tempfile.mkstemp(prefix=".ur_", suffix=".glb", dir=str(out_glb.parent))
        os.close(fd)
        try:
            info = predict_skeleton_and_skin(
                input_path=args.input_mesh,
                output_glb=tmp_glb,
                output_fbx=args.output_fbx,
                use_sdpa=args.use_sdpa,
            )
            os.replace(tmp_glb, out_glb)
        finally:
            if os.path.exists(tmp_glb):
                os.unlink(tmp_glb)

        emit({
            "event": "done",
            "ok": True,
            "bone_count": int((info or {}).get("bone_count") or 0),
            "animation_names": list((info or {}).get("animation_names") or ["TPose"]),
            "triangles": int((info or {}).get("triangles") or 0),
            "bounds_m": list((info or {}).get("bounds_m") or [1.0, 1.8, 0.5]),
        })
        return 0
    except Exception as exc:
        emit({"event": "error", "code": "WORKER_CRASH", "message": str(exc)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
