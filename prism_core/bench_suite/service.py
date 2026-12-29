"""BenchSuiteService — High-level orchestration for Prism's unified Benchmark Suite."""

from __future__ import annotations

import base64
import json
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from .. import blender_headless
from ..benchmark import BenchmarkStore, MeasuredBenchmark
from ..cloud import CloudVault
from ..hardware import HardwareService
from .harnesses_3d import find_node_executable, find_three_cjs_path, run_threejs_benchmark
from .models import (
    PACK_INFO,
    PILLAR_INFO,
    PILLAR_ORDER,
    BenchCompareReq,
    BenchExecuteReq,
    BenchSessionCreateReq,
    BenchTaskDef,
    BenchTaskResult,
    BenchVisual3DReq,
    BenchVoteReq,
    CheckDetail,
    ExportFormat,
)
from .runners import _is_cloud_thinking_model, call_model, execute_task
from .scoring import build_duel, build_quant_analysis, build_report, compute_effective_score, export_report
from .store import BenchStore
from .tasks import build_all_tasks, select_tasks

SUITE_VERSION = "3.0.0"


class BenchSuiteService:
    def __init__(
        self,
        *,
        db_path: Path | None = None,
        hardware: HardwareService | None = None,
        cloud_vault: CloudVault | None = None,
        speed_benchmarks: BenchmarkStore | None = None,
    ) -> None:
        self.store = BenchStore(db_path=db_path)
        self.hardware = hardware
        self.cloud_vault = cloud_vault
        self.speed_benchmarks = speed_benchmarks

    def close(self) -> None:
        self.store.close()

    def tool_readiness(self) -> dict[str, Any]:
        bl_exe = blender_headless.find_blender_executable()
        bl_ver = blender_headless.blender_version(bl_exe)
        node_exe = find_node_executable()
        three_cjs = find_three_cjs_path()
        gpu_name = None
        vram_gb = 0.0
        if self.hardware is not None:
            try:
                prof = self.hardware.detect(force=False)
                gpu_name = prof.budget.primary_gpu_name
                vram_gb = prof.budget.usable_vram_gb
            except Exception:
                pass
        from ..computer_use import discover_chromium_browser

        chrome_info = discover_chromium_browser()
        return {
            "blender": {"available": bl_exe is not None, "executable": str(bl_exe) if bl_exe else None, "version": bl_ver},
            "node": {"available": node_exe is not None, "executable": str(node_exe) if node_exe else None},
            "threejs": {"available": (node_exe is not None and three_cjs is not None), "bundle": str(three_cjs) if three_cjs else None},
            "chrome_cdp": {"available": bool(chrome_info.get("available")), "executable": chrome_info.get("path")},
            "python": {"available": True, "version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"},
            "hardware": {"gpu_name": gpu_name, "usable_vram_gb": round(vram_gb, 1)},
        }

    def overview(self, seed: int = 42, ctx_size: int = 16384) -> dict[str, Any]:
        tools = self.tool_readiness()
        vram = float(tools.get("hardware", {}).get("usable_vram_gb") or 0.0)
        canonical_ctx = 32768 if vram >= 12.0 else (16384 if vram >= 7.0 or vram <= 0.0 else 8192)
        tasks = build_all_tasks(seed=seed, ctx_size=ctx_size)
        return {
            "suite_version": SUITE_VERSION,
            "canonical": {
                "pack": "full",
                "seed": 42,
                "ctx_size": canonical_ctx,
                "temperature": 0.0,
                "max_tokens": 6144,
                "repeats": 1,
                "task_count": len(tasks),
            },
            "pillars": [PILLAR_INFO[p] for p in PILLAR_ORDER],
            "packs": [PACK_INFO[k] for k in ("quick", "standard", "full", "custom")],  # type: ignore[index]
            "tasks": [
                {
                    "task_id": t.task_id,
                    "pillar": t.pillar,
                    "title_it": t.title_it,
                    "title_en": t.title_en,
                    "difficulty": t.difficulty,
                    "kind": t.kind,
                    "in_quick": t.in_quick,
                    "in_standard": t.in_standard,
                    "requires_tool": t.requires_tool,
                    "requires_vision": t.requires_vision,
                    "supports_human_vote": t.supports_human_vote,
                    "reference_hint": t.reference_hint,
                }
                for t in tasks
            ],
            "tools": tools,
            "cloud_models": self.cloud_vault.status().get("models", []) if self.cloud_vault else [],
        }

    def create_session(self, req: BenchSessionCreateReq) -> dict[str, Any]:
        if not req.models:
            raise ValueError("Seleziona almeno un modello per avviare il benchmark.")
        tasks, suite_hash = select_tasks(
            seed=req.seed,
            pack=req.pack,
            pillars=req.pillars or None,
            task_ids=req.task_ids or None,
            ctx_size=req.ctx_size,
        )
        if not tasks:
            raise ValueError("Nessun task selezionato.")
        sid = self.store.create_session(
            title=req.title,
            pack=req.pack,
            seed=req.seed,
            ctx_size=req.ctx_size,
            temperature=req.temperature,
            max_tokens=req.max_tokens,
            repeats=req.repeats,
            suite_version=SUITE_VERSION,
            suite_hash=suite_hash,
            models=req.models,
            tasks=tasks,
            meta={"tools_snapshot": self.tool_readiness()},
        )
        return self.get_report(sid)

    def list_sessions(self, *, include_comparisons: bool = False) -> list[dict[str, Any]]:
        return self.store.list_sessions(include_comparisons=include_comparisons)

    def get_global_report(self, profile: str = "auto") -> dict[str, Any] | None:
        gb = self.store.build_global_bundle(profile=profile)
        if not gb:
            return None
        session, models, tasks, results, available_profiles = gb
        rep = build_report(session, models, tasks, results)
        rep["available_profiles"] = available_profiles
        return rep

    def get_report(self, session_id: str) -> dict[str, Any]:
        if session_id.startswith("global:"):
            prof = session_id.split(":", 1)[1] or "auto"
            rep = self.get_global_report(profile=prof)
            if not rep:
                raise KeyError("Nessuna scansione trovata per la classifica unificata.")
            return rep
        bundle = self.store.get_session_bundle(session_id)
        if not bundle:
            raise KeyError(f"Sessione benchmark non trovata: {session_id}")
        session, models, tasks, results = bundle
        return build_report(session, models, tasks, results)

    def execute_single(self, session_id: str, req: BenchExecuteReq) -> dict[str, Any]:
        bundle = self.store.get_session_bundle(session_id)
        if not bundle:
            raise KeyError(f"Sessione non trovata: {session_id}")
        session, models, tasks, _ = bundle
        task_dict = next((t for t in tasks if t["task_id"] == req.task_id), None)
        model_dict = next((m for m in models if m["model_key"] == req.model_key), None)
        if not task_dict:
            raise ValueError(f"Task '{req.task_id}' non presente nella sessione.")
        if not model_dict:
            raise ValueError(f"Modello '{req.model_key}' non presente nella sessione.")

        task = BenchTaskDef(**task_dict)
        self.store.patch_session(session_id, status="running")
        attempt_dir = self.store.attempt_dir(session_id, req.model_key, req.task_id, req.repeat_idx)

        try:
            raw = execute_task(
                task=task,
                runtime=req.runtime,
                attempt_dir=attempt_dir,
                temperature=float(session["temperature"]),
                max_tokens_override=int(session["max_tokens"]),
                seed=int(session["seed"]) + req.repeat_idx * 1000,
                cloud_vault=self.cloud_vault,
                hardware=self.hardware,
            )
            eff = compute_effective_score(raw["auto_score"], None)
            res = BenchTaskResult(
                session_id=session_id,
                model_key=req.model_key,
                task_id=req.task_id,
                repeat_idx=req.repeat_idx,
                pillar=task.pillar,
                status=raw["status"],
                auto_score=raw["auto_score"],
                effective_score=eff,
                failure_kind=raw["failure_kind"],
                summary=raw["summary"],
                checks=raw["checks"],
                raw_output=raw["raw_output"],
                reasoning_output=raw["reasoning_output"],
                extracted_code=raw["extracted_code"],
                duration_ms=raw["duration_ms"],
                ttft_ms=raw["ttft_ms"],
                decode_tps=raw["decode_tps"],
                prefill_tps=raw["prefill_tps"],
                prompt_tokens=raw["prompt_tokens"],
                output_tokens=raw["output_tokens"],
                vram_used_mib=raw["vram_used_mib"],
                spill_mib=raw["spill_mib"],
                cost_usd=raw["cost_usd"],
                artifacts=raw["artifacts"],
                created_at=time.time(),
            )
        except Exception as exc:
            res = BenchTaskResult(
                session_id=session_id,
                model_key=req.model_key,
                task_id=req.task_id,
                repeat_idx=req.repeat_idx,
                pillar=task.pillar,
                status="error",
                auto_score=None,
                effective_score=None,
                failure_kind="model_error",
                summary=f"Errore runtime: {str(exc)[:220]}",
                checks=[CheckDetail(name="execution", passed=False, detail=str(exc)[:300])],
                created_at=time.time(),
            )

        self.store.save_result(res)

        # Persist real measured decode tok/s into Prism's shared `model_benchmarks` table!
        if (
            self.speed_benchmarks is not None
            and model_dict.get("kind") == "local"
            and res.decode_tps is not None
            and res.decode_tps > 0.5
            and res.output_tokens >= 16
        ):
            try:
                self.speed_benchmarks.record(
                    MeasuredBenchmark(
                        model_id=str(model_dict.get("local_id") or model_dict["model_key"]),
                        model_name=str(model_dict["display_name"]),
                        measured_tps=float(res.decode_tps),
                        ttft_ms=res.ttft_ms,
                        prefill_tps=res.prefill_tps,
                        prompt_tokens=res.prompt_tokens,
                        output_tokens=res.output_tokens,
                        ctx_size=int(req.runtime.ctx_size or session["ctx_size"]),
                        vram_used_mib=res.vram_used_mib,
                        spill_mib=res.spill_mib,
                        engine=str(req.runtime.engine or model_dict.get("engine") or "llama.cpp"),
                        source="benchmark",
                        measured_at=time.time(),
                    )
                )
            except Exception:
                pass

        return {"result": res.model_dump(), "report": self.get_report(session_id)}

    def vote(self, session_id: str, req: BenchVoteReq) -> dict[str, Any]:
        target_sid = session_id
        if session_id.startswith("global:"):
            rep = self.get_report(session_id)
            cell = rep["matrix"].get(req.task_id, {}).get(req.model_key) or {}
            src = cell.get("source_session_id")
            if not src:
                raise ValueError("Risultato sorgente non trovato per questo voto.")
            target_sid = str(src)
        ok = self.store.set_vote(target_sid, req.model_key, req.task_id, req.stars, req.note)
        if not ok:
            raise ValueError("Risultato non trovato per questo voto.")
        return self.get_report(session_id)

    def patch_session(self, session_id: str, *, status: str | None = None, title: str | None = None) -> dict[str, Any]:
        if not self.store.patch_session(session_id, status=status, title=title):
            raise KeyError(f"Sessione non trovata: {session_id}")
        return self.get_report(session_id)

    def delete_session(self, session_id: str) -> dict[str, Any]:
        ok = self.store.delete_session(session_id)
        return {"ok": ok, "session_id": session_id}

    def compare_sessions(self, req: BenchCompareReq) -> dict[str, Any]:
        new_sid = self.store.merge_sessions(req.session_ids, title=req.title)
        return self.get_report(new_sid)

    def duel(self, session_id: str, model_a: str, model_b: str) -> dict[str, Any]:
        rep = self.get_report(session_id)
        d = build_duel(model_a, model_b, rep["leaderboard"], rep["tasks"], rep["matrix"])
        if not d:
            raise ValueError("Modelli non trovati nella sessione.")
        return d

    def quant_analysis(self, session_id: str, reference_key: str | None = None) -> dict[str, Any]:
        rep = self.get_report(session_id)
        return build_quant_analysis(
            rep["leaderboard"],
            rep["tasks"],
            rep["matrix"],
            seed=int(rep["session"]["seed"]),
            reference_key=reference_key,
        )

    def get_artifact_payload(self, session_id: str, model_key: str, task_id: str) -> dict[str, Any]:
        """Return inline-renderable artifact media (Blender PNG data URLs, Three.js scene JSON, UI PNG)."""
        rep = self.get_report(session_id)
        cell = rep["matrix"].get(task_id, {}).get(model_key)
        if not cell:
            raise KeyError("Risultato non trovato.")
        art = dict(cell.get("artifacts") or {})
        out: dict[str, Any] = {"kind": art.get("kind", "none"), "stats": art.get("stats", {})}

        def read_png_url(p_str: str | None) -> str | None:
            if not p_str:
                return None
            p = Path(p_str)
            if not p.is_file():
                return None
            return "data:image/png;base64," + base64.b64encode(p.read_bytes()).decode("ascii")

        if art.get("kind") == "blender_3d":
            out["hero_url"] = read_png_url(art.get("hero_png"))
            out["top_url"] = read_png_url(art.get("top_png"))
            out["wire_url"] = read_png_url(art.get("wire_png"))
            out["blend_path"] = art.get("blend_path")
            out["hero_contrast"] = art.get("hero_contrast")
            out["render_ms"] = art.get("render_ms")
        elif art.get("kind") == "threejs":
            sp = Path(art["scene_json_path"]) if art.get("scene_json_path") else None
            if sp and sp.is_file():
                out["scene_bundle"] = json.loads(sp.read_text(encoding="utf-8"))
            hp = Path(art["html_path"]) if art.get("html_path") else None
            if hp and hp.is_file():
                out["html"] = hp.read_text(encoding="utf-8")
                out["html_path"] = str(hp)
        elif art.get("kind") == "ui_grounding":
            out["screen_url"] = read_png_url(art.get("screen_png"))
            out["canvas_w"] = art.get("canvas_w", 800)
            out["canvas_h"] = art.get("canvas_h", 500)
            out["expected_bbox"] = art.get("expected_bbox")
            out["predicted_bbox"] = art.get("predicted_bbox")
            out["click_xy"] = art.get("click_xy")
            out["iou"] = art.get("iou")
        elif art.get("kind") == "web_cdp":
            out["screen_url"] = read_png_url(art.get("screen_png"))
            out["frame0_url"] = read_png_url(art.get("frame0_png"))
            out["frame1_url"] = read_png_url(art.get("frame1_png"))
            out["mode"] = art.get("mode", "interactive_website")
            hp = Path(art["html_path"]) if art.get("html_path") else None
            if hp and hp.is_file():
                out["html"] = hp.read_text(encoding="utf-8")
                out["html_path"] = str(hp)
        elif art.get("kind") == "agent_timeline":
            out["steps"] = art.get("steps", [])
            out["final_config"] = art.get("final_config")
            out["wizard_state"] = art.get("wizard_state")
        return out

    def open_blender_artifact(self, session_id: str, model_key: str, task_id: str) -> dict[str, Any]:
        rep = self.get_report(session_id)
        cell = rep["matrix"].get(task_id, {}).get(model_key)
        blend = (cell or {}).get("artifacts", {}).get("blend_path")
        if not blend or not Path(blend).is_file():
            raise ValueError("File Scene.blend non trovato per questo risultato.")
        exe = blender_headless.find_blender_executable()
        if exe is None:
            raise ValueError("Blender non trovato su questo PC.")
        subprocess.Popen([str(exe), str(blend)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True, "blend_path": blend}

    def export(self, session_id: str, fmt: ExportFormat) -> dict[str, Any]:
        rep = self.get_report(session_id)
        content, filename = export_report(rep, fmt)
        return {"filename": filename, "format": fmt, "content": content}

    def export_save(self, session_id: str, fmt: ExportFormat, target_path: str | None = None) -> dict[str, Any]:
        rep = self.get_report(session_id)
        content, filename = export_report(rep, fmt)
        return self.save_text_file(filename=filename, content=content, target_path=target_path)

    def save_text_file(self, *, filename: str, content: str, target_path: str | None = None) -> dict[str, Any]:
        safe_name = "".join(c if c.isalnum() or c in "._- " else "_" for c in (filename or "benchmark_report.txt")).strip() or "benchmark_report.txt"
        if target_path and target_path.strip():
            dest = Path(target_path.strip()).expanduser().resolve()
        else:
            dl = Path.home() / "Downloads"
            base = dl if dl.is_dir() else (Path.home() / "Documents")
            out_dir = base / "Kikkoderiso-Benchmarks"
            out_dir.mkdir(parents=True, exist_ok=True)
            dest = (out_dir / safe_name).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        raw = content.encode("utf-8")
        dest.write_bytes(raw)
        return {"ok": True, "path": str(dest), "filename": dest.name, "bytes": len(raw)}

    def run_visual_3d(self, req: BenchVisual3DReq) -> dict[str, Any]:
        """Run a standalone visual 3D Three.js live scene challenge (with optional reference photo)."""
        if req.reference_image:
            if not re.fullmatch(r"data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+", req.reference_image):
                raise ValueError("Formato immagine di riferimento non valido (usa PNG, JPEG o WebP).")
            if not req.runtime.vision:
                raise ValueError("Il modello selezionato non supporta la visione: scegli un modello con Visione per usare una foto di riferimento.")

        system_prompt = (
            "You are a Principal Three.js / WebGL Creative Technologist (Three.js r180+).\n"
            "Write ONE self-contained JavaScript snippet inside a single ```javascript``` code block defining:\n"
            "```js\n"
            "function buildScene(THREE, scene, camera) {\n"
            "  // Construct rich 3D meshes, groups, PBR materials, lights, and position `camera` + `camera.lookAt(...)`.\n"
            "  // Return an animation callback `function animate(t) { ... }` where `t` is elapsed seconds.\n"
            "  return function animate(t) { /* update rotations/positions cleanly */ };\n"
            "}\n"
            "```\n"
            "Strict rules:\n"
            "- Do NOT access `window`, `document`, `fetch`, external URLs, or external textures/fonts — use 100% procedural Three.js geometries, materials, and lighting.\n"
            "- Use real `THREE.MeshStandardMaterial` / `THREE.MeshPhysicalMaterial` / `THREE.PointsMaterial` / `THREE.LineBasicMaterial` and real lights (`DirectionalLight`, `PointLight`, `HemisphereLight`).\n"
            "- Build rich, detailed, recognizable geometry with clear silhouette, grounded proportions, and multiple distinct PBR materials (NEVER empty primitive boxes!).\n"
            "- Position `camera` cleanly so the entire subject fills the frame nicely.\n"
            "- If motion or animation is requested, ensure `animate(t)` visibly animates scene objects deterministically as a function of `t` (zero NaN).\n"
            "- Keep the code clean and complete (~90-180 lines, minimal comments) so it finishes cleanly without truncation."
        )

        user_text = req.prompt.strip()
        if req.reference_image:
            user_text += (
                "\n\nREFERENCE IMAGE ATTACHED: Study the reference photo carefully and reconstruct the subject's silhouette, "
                "structural proportions, openings, colors, materials, and lighting as a detailed 3D Three.js scene. "
                "Add a gentle turntable or subtle ambient animation in `animate(t)` unless another motion is requested."
            )
            user_content: Any = [
                {"type": "text", "text": user_text},
                {"type": "image_url", "image_url": {"url": req.reference_image}},
            ]
        else:
            user_content = user_text

        req_max = max(2048, int(req.max_tokens))
        if _is_cloud_thinking_model(req.runtime):
            effective_v3d_max = max(req_max, 65536)
            v3d_timeout = 240.0
        else:
            ctx_budget = max(4096, int(req.runtime.ctx_size or 16384) - 4096)
            effective_v3d_max = min(16384, ctx_budget, max(req_max, 8192))
            v3d_timeout = 240.0

        met = call_model(
            runtime=req.runtime,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            temperature=req.temperature,
            max_tokens=effective_v3d_max,
            seed=int(req.seed),
            timeout_s=v3d_timeout,
            cloud_vault=self.cloud_vault,
            hardware=self.hardware,
        )

        attempt_dir = self.store.artifacts_root / "visual3d_lab" / f"v3d_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        check_spec = {
            "min_meshes": 5,
            "min_triangles": 400,
            "min_lights": 2,
            "min_materials": 2,
            "require_points": False,
            "require_motion": False,
            "min_animated_objects": 1,
        }
        score, checks, artifacts, code, fk = run_threejs_benchmark(
            met["content"],
            check_spec,
            attempt_dir,
            title=req.title or "Laboratorio 3D Prism",
            timeout_s=30.0,
        )

        scene_bundle = None
        html_str = None
        if artifacts.get("scene_json_path"):
            sp = Path(artifacts["scene_json_path"])
            if sp.is_file():
                scene_bundle = json.loads(sp.read_text(encoding="utf-8"))
        if artifacts.get("html_path"):
            hp = Path(artifacts["html_path"])
            if hp.is_file():
                html_str = hp.read_text(encoding="utf-8")

        return {
            "ok": scene_bundle is not None,
            "score": round(score * 100.0, 1),
            "failure_kind": fk,
            "checks": [c.model_dump() for c in checks],
            "stats": artifacts.get("stats", {}),
            "scene_bundle": scene_bundle,
            "html": html_str,
            "extracted_code": code,
            "raw_output": str(met.get("content", ""))[:18000],
            "decode_tps": met.get("decode_tps"),
            "ttft_ms": met.get("ttft_ms"),
            "duration_ms": met.get("duration_ms"),
            "output_tokens": met.get("output_tokens", 0),
        }

    def open_or_reveal_file(self, path: str, *, reveal: bool = False) -> dict[str, Any]:
        p = Path(path).expanduser().resolve()
        if not p.is_file():
            raise ValueError(f"File non trovato: {p}")
        if sys.platform == "win32":
            if reveal:
                subprocess.Popen(["explorer.exe", f"/select,{p}"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                import os
                os.startfile(str(p))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            cmd = ["open", "-R", str(p)] if reveal else ["open", str(p)]
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            cmd = ["xdg-open", str(p.parent if reveal else p)]
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True, "path": str(p)}
