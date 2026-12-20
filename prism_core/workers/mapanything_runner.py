"""Isolated Python 3.12 Worker for `facebookresearch/map-anything` (`facebook/map-anything-apache`).

Executed inside `app_local_data_dir()/runtimes/studio3d/env-mapanything/` as an ephemeral subprocess.
Emits NDJSON events to `stdout` and releases 100% of GPU/MPS memory upon process exit.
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
    parser = argparse.ArgumentParser(description="Prism Studio 3D MapAnything Worker (Apache-2.0)")
    parser.add_argument("--checkpoint", default="facebook/map-anything-apache")
    parser.add_argument("--output-glb", required=True)
    parser.add_argument("--output-poses", required=True)
    parser.add_argument("--stride", type=int, default=2)
    parser.add_argument("--images", nargs="+", required=True)
    args = parser.parse_args()

    if args.checkpoint.strip().lower() in ("facebook/map-anything", "facebook/map-anything-nc"):
        emit({"event": "error", "code": "LICENSE_BLOCKED", "message": "Checkpoint CC-BY-NC-4.0 vietato; usa facebook/map-anything-apache."})
        return 2

    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
    os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")

    try:
        import torch
        from mapanything.models import MapAnything
        from mapanything.utils.image import load_images
    except Exception as exc:
        emit({"event": "error", "code": "RUNTIME_MISSING", "message": f"Dipendenze MapAnything non disponibili: {exc}"})
        return 1

    if torch.cuda.is_available():
        device = torch.device("cuda")
    elif getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        device = torch.device("mps")
    else:
        device = torch.device("cpu")

    emit({"event": "stage", "stage": "mapanything", "pct": 15, "device": str(device), "label": f"Caricamento MapAnything Apache-2.0 ({device})…"})
    try:
        model = MapAnything.from_pretrained(args.checkpoint).to(device)
        model.eval()

        emit({"event": "progress", "stage": "mapanything", "pct": 45, "label": f"Ricostruzione metrica da {len(args.images)} immagini…"})
        views = load_images(args.images)
        with torch.inference_mode():
            predictions = model.infer(views, memory_efficient_inference=True)

        emit({"event": "progress", "stage": "mapanything", "pct": 78, "label": "Esportazione mesh metrica .glb e pose camera…"})
        out_glb = Path(args.output_glb)
        out_poses = Path(args.output_poses)
        out_glb.parent.mkdir(parents=True, exist_ok=True)
        out_poses.parent.mkdir(parents=True, exist_ok=True)

        import numpy as np
        import trimesh

        cameras = []
        cloud_pts = []
        cloud_cols = []
        for idx, pred in enumerate(predictions):
            pose = pred.get("camera_poses")
            if pose is not None:
                c2w = pose[0].detach().cpu().numpy().tolist()
                cameras.append({"index": idx, "c2w_opencv": c2w, "fov_deg": 50.0})
            pts = pred.get("pts3d")
            img = pred.get("img_no_norm")
            if pts is not None:
                p_arr = pts[0].detach().cpu().numpy()[:: args.stride, :: args.stride].reshape(-1, 3)
                # OpenCV (+Y down, +Z forward) -> glTF Y-up (+Y up, -Z forward)
                p_gltf = np.stack([p_arr[:, 0], -p_arr[:, 1], -p_arr[:, 2]], axis=-1)
                cloud_pts.append(p_gltf)
                if img is not None:
                    c_arr = img[0].detach().cpu().numpy()[:: args.stride, :: args.stride].reshape(-1, 3)
                    c_u8 = np.clip(c_arr * (255.0 if c_arr.max() <= 1.5 else 1.0), 0, 255).astype(np.uint8)
                    cloud_cols.append(c_u8)

        all_pts = np.concatenate(cloud_pts, axis=0) if cloud_pts else np.zeros((1, 3), dtype=np.float32)
        all_cols = np.concatenate(cloud_cols, axis=0) if cloud_cols else None
        scene = trimesh.Scene()
        scene.add_geometry(trimesh.points.PointCloud(all_pts, colors=all_cols), node_name="MapAnything_MetricCloud")

        fd, tmp_glb = tempfile.mkstemp(prefix=".ma_", suffix=".glb", dir=str(out_glb.parent))
        os.close(fd)
        try:
            scene.export(tmp_glb, file_type="glb")
            os.replace(tmp_glb, out_glb)
        finally:
            if os.path.exists(tmp_glb):
                os.unlink(tmp_glb)

        bounds = (all_pts.max(axis=0) - all_pts.min(axis=0)).tolist() if len(all_pts) > 1 else [0.0, 0.0, 0.0]
        out_poses.write_text(json.dumps({"checkpoint": args.checkpoint, "cameras": cameras}, indent=2), encoding="utf-8")

        emit({
            "event": "done",
            "ok": True,
            "device": str(device),
            "triangles": int(len(all_pts)),
            "bounds_m": [round(float(v), 4) for v in bounds],
            "cameras": len(cameras),
        })
        return 0
    except Exception as exc:
        emit({"event": "error", "code": "WORKER_CRASH", "message": str(exc)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
