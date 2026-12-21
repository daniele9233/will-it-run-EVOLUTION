"""Isolated AI Runtime Manager & 15 GiB Disk-Safety Gate for Prism Studio 3D (Milestone 3).

Enforces all environment isolation, cross-platform capability, disk-safety, and licensing rules
from `STUDIO3D_SKILL.md` and `AGENTS.md`:
  - Each neural engine runs in its own isolated `uv` Python environment under
    `app_local_data_dir()/runtimes/studio3d/env-<pack_id>/` (never polluting Prism's sidecar or Blender).
  - Mandatory **15 GiB Disk-Safety Gate** before any runtime or checkpoint installation.
  - Explicit **License Consent Gate** (`Hunyuan3D-2.1` excludes EU/UK/South Korea; never pre-bundled).
  - Enforces **Apache-2.0** checkpoint (`facebook/map-anything-apache`) for MapAnything (blocks CC-BY-NC).
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from .paths import prism_local_dir, redact_text

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DEFAULT_DISK_RESERVE_GB = 15.0

RuntimePackId = Literal["mapanything", "hunyuan3d", "unirig"]

MAPANYTHING_ALLOWED_CHECKPOINT = "facebook/map-anything-apache"
MAPANYTHING_FORBIDDEN_CHECKPOINTS = frozenset({
    "facebook/map-anything",
    "facebook/map-anything-nc",
})


RUNTIME_PACK_SPECS: dict[str, dict[str, Any]] = {
    "mapanything": {
        "id": "mapanything",
        "name": "MapAnything · Ricostruzione Metrica 3D",
        "repo": "https://github.com/facebookresearch/map-anything",
        "milestone": 3,
        "available_to_install": True,
        "python_version": "3.12",
        "env_dir_name": "env-mapanything",
        "override_env_var": "PRISM_STUDIO3D_MAPANYTHING_PYTHON",
        "checkpoint": MAPANYTHING_ALLOWED_CHECKPOINT,
        "license_id": "Apache-2.0",
        "license_commercial_safe": True,
        "requires_license_consent": False,
        "license_notice": (
            "Codice e checkpoint `facebook/map-anything-apache` sotto licenza Apache-2.0 (uso commerciale consentito). "
            "Il checkpoint non-commerciale CC-BY-NC-4.0 è bloccato per impostazione predefinita."
        ),
        "estimated_disk_gb": 4.2,
        "min_vram_gb": 6.0,
        "recommended_vram_gb": 12.0,
        "supports_cuda": True,
        "supports_mps": True,
        "supports_cpu_fallback": True,
        "fallback_description": "Blender Camera Match + modellazione parametrica/procedurale.",
        "install_packages_cuda": [
            "torch>=2.5.0",
            "torchvision",
            "trimesh",
            "pillow",
            "numpy>=1.26,<3",
            "huggingface-hub",
            "git+https://github.com/facebookresearch/map-anything.git",
        ],
        "install_packages_mps": [
            "torch>=2.5.0",
            "torchvision",
            "trimesh",
            "pillow",
            "numpy>=1.26,<3",
            "huggingface-hub",
            "git+https://github.com/facebookresearch/map-anything.git",
        ],
    },
    "hunyuan3d": {
        "id": "hunyuan3d",
        "name": "Hunyuan3D-2.1 · Generazione 3D + PBR (Opzionale)",
        "repo": "https://github.com/Tencent-Hunyuan/Hunyuan3D-2.1",
        "milestone": 3,
        "available_to_install": True,
        "python_version": "3.10",
        "env_dir_name": "env-hunyuan3d",
        "override_env_var": "PRISM_STUDIO3D_HUNYUAN3D_PYTHON",
        "checkpoint": "tencent/Hunyuan3D-2.1",
        "license_id": "Tencent Hunyuan Community License",
        "license_commercial_safe": False,
        "requires_license_consent": True,
        "license_notice": (
            "PACK OPZIONALE NON INCLUSO IN PRISM: la Tencent Hunyuan Community License ESCLUDE espressamente "
            "Unione Europea, Regno Unito e Corea del Sud. Installando questo pack dichiari di aver verificato "
            "l'idoneità d'uso (es. ricerca/personale o licenza commerciale dedicata Tencent). "
            "Su GPU da 16 GiB (es. RTX 4080 SUPER) Prism forza l'esecuzione sequenziale 2-Stage (Shape → exit → Paint low-VRAM)."
        ),
        "estimated_disk_gb": 16.0,
        "min_vram_gb": 10.0,
        "recommended_vram_gb": 24.0,
        "low_vram_threshold_gb": 22.0,
        "supports_cuda": True,
        "supports_mps": False,
        "supports_cpu_fallback": False,
        "fallback_description": "Blender Sculpting Organico / generatore Apache-2.0 pluggabile via MeshGenAdapter.",
        "install_packages_cuda": [
            "torch==2.5.1",
            "torchvision==0.20.1",
            "numpy==1.24.4",
            "transformers==4.46.0",
            "diffusers==0.30.0",
            "accelerate==1.1.1",
            "safetensors==0.4.4",
            "trimesh==4.4.7",
            "xatlas==0.0.9",
            "pygltflib==1.16.3",
            "rembg==2.0.65",
            "huggingface-hub",
        ],
        "torch_cuda_index_url": "https://download.pytorch.org/whl/cu124",
    },
    "unirig": {
        "id": "unirig",
        "name": "UniRig · Auto-Rigging & Skinning (MIT)",
        "repo": "https://github.com/VAST-AI-Research/UniRig",
        "milestone": 4,
        "available_to_install": True,
        "python_version": "3.11",
        "env_dir_name": "env-unirig",
        "override_env_var": "PRISM_STUDIO3D_UNIRIG_PYTHON",
        "checkpoint": "VAST-AI/UniRig",
        "license_id": "MIT",
        "license_commercial_safe": True,
        "requires_license_consent": False,
        "license_notice": (
            "Framework UniRig (SIGGRAPH 2025) sotto licenza MIT. Su Windows usa PyTorch SDPA nativo "
            "per evitare errori di compilazione di flash-attn; su macOS Apple Silicon usa automaticamente Blender Auto-Rig."
        ),
        "estimated_disk_gb": 5.5,
        "min_vram_gb": 8.0,
        "recommended_vram_gb": 12.0,
        "supports_cuda": True,
        "supports_mps": False,
        "supports_cpu_fallback": False,
        "fallback_description": "Blender 5.3 Auto-Rig (armatura bipede/prop + skinning automatico + clip NLA + FBX).",
        "install_packages_cuda": [
            "torch==2.5.1",
            "torchvision==0.20.1",
            "numpy==1.26.4",
            "spconv-cu124",
            "trimesh",
            "einops",
            "omegaconf",
            "huggingface-hub",
        ],
        "torch_cuda_index_url": "https://download.pytorch.org/whl/cu124",
    },
}


def runtimes_root() -> Path:
    root = prism_local_dir() / "runtimes" / "studio3d"
    root.mkdir(parents=True, exist_ok=True)
    return root


def pack_env_dir(pack_id: str) -> Path:
    spec = RUNTIME_PACK_SPECS.get(pack_id)
    if spec is None:
        raise ValueError(f"Runtime pack Studio 3D sconosciuto: '{pack_id}'.")
    return runtimes_root() / str(spec["env_dir_name"])


def venv_python_path(env_dir: Path) -> Path:
    if os.name == "nt":
        return env_dir / "Scripts" / "python.exe"
    return env_dir / "bin" / "python"


def find_uv_binary() -> Path | None:
    env_uv = (os.environ.get("PRISM_UV_BIN") or "").strip()
    if env_uv:
        p = Path(env_uv).expanduser()
        if p.is_file():
            return p.resolve()
    on_path = shutil.which("uv")
    if on_path:
        return Path(on_path).resolve()
    exe = "uv.exe" if os.name == "nt" else "uv"
    candidates = [
        prism_local_dir() / "tools" / "uv" / exe,
        Path.home() / ".local" / "bin" / exe,
        Path.home() / ".cargo" / "bin" / exe,
    ]
    for cand in candidates:
        if cand.is_file():
            return cand.resolve()
    return None


def resolve_pack_python(pack_id: str) -> Path | None:
    """Resolve isolated Python executable for a pack (override env var OR isolated venv)."""
    spec = RUNTIME_PACK_SPECS.get(pack_id)
    if spec is None:
        return None
    override_var = str(spec.get("override_env_var") or "")
    override_val = (os.environ.get(override_var) or "").strip() if override_var else ""
    if override_val:
        p = Path(override_val).expanduser()
        if p.is_file():
            return p.resolve()
    py = venv_python_path(pack_env_dir(pack_id))
    if py.is_file():
        return py.resolve()
    return None


# ---------------------------------------------------------------------------
# Mandatory 15 GiB Disk-Safety Gate
# ---------------------------------------------------------------------------

def check_disk_safety_gate(
    target_dir: str | Path,
    required_gb: float,
    *,
    reserve_gb: float = DEFAULT_DISK_RESERVE_GB,
    free_bytes_override: int | None = None,
) -> dict[str, Any]:
    """Enforce Prism's mandatory >= 15 GiB free space reserve before installing any runtime pack."""
    path = Path(target_dir).expanduser()
    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    if free_bytes_override is not None:
        free_b = max(0, int(free_bytes_override))
    else:
        usage = shutil.disk_usage(str(probe))
        free_b = int(usage.free)

    free_gb = round(free_b / (1024**3), 2)
    req_gb = round(max(0.0, float(required_gb)), 2)
    res_gb = round(max(DEFAULT_DISK_RESERVE_GB, float(reserve_gb)), 2)
    free_after = round(free_gb - req_gb, 2)
    allowed = free_after >= res_gb
    max_safe = round(max(0.0, free_gb - res_gb), 2)

    if allowed:
        reason = f"Spazio sufficiente: {free_after:.1f} GiB liberi dopo installazione (riserva minima {res_gb:.0f} GiB)."
    else:
        reason = (
            f"Disk-Safety Gate bloccato: servono {req_gb:.1f} GiB + {res_gb:.0f} GiB di riserva obbligatoria, "
            f"ma resterebbero solo {max(0.0, free_after):.1f} GiB liberi (disponibili {free_gb:.1f} GiB)."
        )
    return {
        "allowed": allowed,
        "target_dir": str(path),
        "drive": str(probe.drive or "/"),
        "free_gb": free_gb,
        "required_gb": req_gb,
        "reserve_gb": res_gb,
        "free_after_gb": free_after,
        "max_safe_install_gb": max_safe,
        "reason": reason,
    }


def evaluate_pack_hardware_support(
    pack_id: str,
    *,
    cuda_available: bool,
    mps_available: bool,
    vram_total_gb: float,
) -> dict[str, Any]:
    """Compute cross-platform capability & low-VRAM policy for a Studio 3D neural runtime pack."""
    spec = RUNTIME_PACK_SPECS[pack_id]
    min_vram = float(spec["min_vram_gb"])
    low_vram_thresh = float(spec.get("low_vram_threshold_gb") or 0.0)

    if cuda_available and spec["supports_cuda"]:
        if vram_total_gb > 0 and vram_total_gb < min_vram:
            return {
                "supported": False,
                "backend": "cuda",
                "low_vram_mode": True,
                "reason": f"Richiede almeno {min_vram:.0f} GiB VRAM (rilevati {vram_total_gb:.1f} GiB).",
            }
        low_vram = bool(low_vram_thresh > 0 and (vram_total_gb == 0 or vram_total_gb < low_vram_thresh))
        return {
            "supported": True,
            "backend": "cuda",
            "low_vram_mode": low_vram,
            "reason": (
                "CUDA pronto (modalità 2-Stage low-VRAM attiva per GPU < 22 GiB)."
                if low_vram
                else "CUDA pronto a piena velocità."
            ),
        }

    if mps_available:
        if spec["supports_mps"]:
            return {
                "supported": True,
                "backend": "mps",
                "low_vram_mode": True,
                "reason": "Apple Silicon MPS supportato (con PYTORCH_ENABLE_MPS_FALLBACK=1).",
            }
        return {
            "supported": False,
            "backend": "unsupported_mps",
            "low_vram_mode": True,
            "reason": f"Solo NVIDIA CUDA su Windows/Linux; su macOS Apple Silicon usa fallback: {spec['fallback_description']}",
        }

    if spec["supports_cpu_fallback"]:
        return {
            "supported": True,
            "backend": "cpu",
            "low_vram_mode": True,
            "reason": "Modalità CPU lenta (nessuna GPU CUDA/MPS rilevata).",
        }
    return {
        "supported": False,
        "backend": "unsupported_cpu",
        "low_vram_mode": True,
        "reason": f"Richiede GPU NVIDIA CUDA >= {min_vram:.0f} GiB VRAM. Fallback: {spec['fallback_description']}",
    }


def _kill_process_tree(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=6,
                creationflags=NO_WINDOW,
                check=False,
            )
        else:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except Exception:
                    proc.kill()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        proc.wait(timeout=2.0)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Background Isolated Installer Manager (`uv venv` + `uv pip install`)
# ---------------------------------------------------------------------------

@dataclass
class RuntimeInstallJob:
    job_id: str
    pack_id: str
    backend: str
    status: Literal["running", "completed", "failed", "cancelled"] = "running"
    progress_pct: float = 0.0
    stage: str = "Verifica prerequisiti…"
    error: str | None = None
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)
    active_proc: subprocess.Popen[Any] | None = field(default=None, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "pack_id": self.pack_id,
            "backend": self.backend,
            "status": self.status,
            "progress_pct": round(self.progress_pct, 1),
            "stage": self.stage,
            "error": self.error,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


class StudioRuntimeManager:
    """Manages isolated Studio 3D Python environments under `app_local_data_dir()/runtimes/studio3d/`."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._jobs: dict[str, RuntimeInstallJob] = {}

    def list_runtimes(
        self,
        *,
        cuda_available: bool,
        mps_available: bool,
        vram_total_gb: float,
        free_bytes_override: int | None = None,
    ) -> dict[str, Any]:
        root = runtimes_root()
        disk_base = check_disk_safety_gate(root, 0.0, free_bytes_override=free_bytes_override)
        uv_bin = find_uv_binary()
        packs: list[dict[str, Any]] = []

        for pack_id, spec in RUNTIME_PACK_SPECS.items():
            py_bin = resolve_pack_python(pack_id)
            env_dir = pack_env_dir(pack_id)
            meta_file = env_dir / "prism_runtime_meta.json"
            installed_meta: dict[str, Any] = {}
            if meta_file.is_file():
                try:
                    installed_meta = json.loads(meta_file.read_text(encoding="utf-8"))
                except Exception:
                    installed_meta = {}
            hw = evaluate_pack_hardware_support(
                pack_id,
                cuda_available=cuda_available,
                mps_available=mps_available,
                vram_total_gb=vram_total_gb,
            )
            disk = check_disk_safety_gate(
                root,
                float(spec["estimated_disk_gb"]),
                free_bytes_override=free_bytes_override,
            )
            with self._lock:
                active_install = next(
                    (j.to_dict() for j in self._jobs.values() if j.pack_id == pack_id and j.status == "running"),
                    None,
                )
            packs.append({
                "id": pack_id,
                "name": spec["name"],
                "repo": spec["repo"],
                "milestone": spec["milestone"],
                "available_to_install": spec["available_to_install"],
                "installed": py_bin is not None,
                "python_path": str(py_bin) if py_bin else None,
                "python_version": spec["python_version"],
                "checkpoint": spec["checkpoint"],
                "license_id": spec["license_id"],
                "license_commercial_safe": spec["license_commercial_safe"],
                "requires_license_consent": spec["requires_license_consent"],
                "license_notice": spec["license_notice"],
                "estimated_disk_gb": spec["estimated_disk_gb"],
                "min_vram_gb": spec["min_vram_gb"],
                "recommended_vram_gb": spec["recommended_vram_gb"],
                "hardware": hw,
                "disk_gate": disk,
                "installed_meta": installed_meta or None,
                "active_install": active_install,
            })

        return {
            "runtimes_root": str(root),
            "uv_available": uv_bin is not None,
            "uv_path": str(uv_bin) if uv_bin else None,
            "disk_free_gb": disk_base["free_gb"],
            "disk_reserve_gb": DEFAULT_DISK_RESERVE_GB,
            "packs": packs,
        }

    def start_install(
        self,
        pack_id: str,
        *,
        license_accepted: bool,
        cuda_available: bool,
        mps_available: bool,
        vram_total_gb: float,
        free_bytes_override: int | None = None,
    ) -> RuntimeInstallJob:
        spec = RUNTIME_PACK_SPECS.get(pack_id)
        if spec is None:
            raise ValueError(f"Pack runtime sconosciuto: '{pack_id}'.")
        if not spec.get("available_to_install"):
            raise RuntimeError(f"Il pack '{spec['name']}' sarà attivato nella Milestone {spec['milestone']}.")
        if spec["requires_license_consent"] and not license_accepted:
            raise ValueError(
                f"È richiesta l'accettazione esplicita della licenza ({spec['license_id']}) prima di installare {pack_id}."
            )

        hw = evaluate_pack_hardware_support(
            pack_id,
            cuda_available=cuda_available,
            mps_available=mps_available,
            vram_total_gb=vram_total_gb,
        )
        if not hw["supported"]:
            raise RuntimeError(f"Hardware non compatibile per {pack_id}: {hw['reason']}")

        disk = check_disk_safety_gate(
            runtimes_root(),
            float(spec["estimated_disk_gb"]),
            free_bytes_override=free_bytes_override,
        )
        if not disk["allowed"]:
            raise RuntimeError(disk["reason"])

        uv_bin = find_uv_binary()
        if uv_bin is None:
            raise RuntimeError(
                "Strumento `uv` non rilevato. Installa Astral `uv` (o imposta PRISM_UV_BIN) per creare ambienti Python 3.10/3.12 isolati senza dipendere dal Python di sistema."
            )

        with self._lock:
            existing = next((j for j in self._jobs.values() if j.pack_id == pack_id and j.status == "running"), None)
            if existing is not None:
                raise RuntimeError(f"Installazione di '{pack_id}' già in corso (job {existing.job_id}).")
            job = RuntimeInstallJob(
                job_id=uuid4().hex,
                pack_id=pack_id,
                backend=str(hw["backend"]),
                progress_pct=5.0,
                stage=f"Creazione ambiente isolato Python {spec['python_version']}…",
            )
            self._jobs[job.job_id] = job

        worker = threading.Thread(
            target=self._run_install_thread,
            args=(job, spec, uv_bin),
            daemon=True,
            name=f"studio3d-rtm-{pack_id}",
        )
        worker.start()
        return job

    def _run_cmd(self, job: RuntimeInstallJob, cmd: list[str], timeout_s: float = 900.0) -> None:
        popen_kwargs: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = NO_WINDOW
        else:
            popen_kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, **popen_kwargs)
        with self._lock:
            job.active_proc = proc
        out_chunks: list[str] = []
        err_chunks: list[str] = []

        def _drain(stream: Any, sink: list[str]) -> None:
            if stream is None:
                return
            try:
                for line in stream:
                    sink.append(line)
            except Exception:
                pass

        t_out = threading.Thread(target=_drain, args=(proc.stdout, out_chunks), daemon=True)
        t_err = threading.Thread(target=_drain, args=(proc.stderr, err_chunks), daemon=True)
        t_out.start()
        t_err.start()
        try:
            deadline = time.monotonic() + timeout_s
            while proc.poll() is None:
                if job.cancel_event.is_set():
                    _kill_process_tree(proc)
                    raise InterruptedError("Installazione runtime annullata dall'utente.")
                if time.monotonic() > deadline:
                    _kill_process_tree(proc)
                    raise TimeoutError("Timeout durante l'installazione del runtime isolato.")
                time.sleep(0.15)
            t_out.join(timeout=5.0)
            t_err.join(timeout=5.0)
            stdout = "".join(out_chunks)
            stderr = "".join(err_chunks)
            if proc.returncode != 0:
                tail = redact_text(((stderr or "") + "\n" + (stdout or "")).strip()[-1400:])
                raise RuntimeError(f"Comando fallito ({proc.returncode}): {tail}")
        finally:
            _kill_process_tree(proc)
            for pipe in (proc.stdout, proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except Exception:
                        pass
            with self._lock:
                job.active_proc = None

    def _run_install_thread(self, job: RuntimeInstallJob, spec: dict[str, Any], uv_bin: Path) -> None:
        env_dir = pack_env_dir(job.pack_id)
        try:
            env_dir.parent.mkdir(parents=True, exist_ok=True)
            with self._lock:
                job.progress_pct = 15.0
                job.stage = f"Creazione venv isolato Python {spec['python_version']}…"
            self._run_cmd(job, [str(uv_bin), "venv", "--python", str(spec["python_version"]), str(env_dir)], timeout_s=300.0)

            py_bin = venv_python_path(env_dir)
            if not py_bin.is_file():
                raise RuntimeError("Python dell'ambiente isolato non trovato dopo `uv venv`.")

            with self._lock:
                job.progress_pct = 45.0
                job.stage = f"Installazione dipendenze isolate ({job.backend.upper()})…"
            pkgs = list(spec.get("install_packages_mps") if job.backend == "mps" else spec.get("install_packages_cuda") or [])
            pip_cmd = [str(uv_bin), "pip", "install", "--python", str(py_bin)]
            if job.backend == "cuda" and spec.get("torch_cuda_index_url"):
                pip_cmd.extend(["--extra-index-url", str(spec["torch_cuda_index_url"])])
            pip_cmd.extend(pkgs)
            self._run_cmd(job, pip_cmd, timeout_s=1200.0)

            meta = {
                "pack_id": job.pack_id,
                "python_version": spec["python_version"],
                "backend": job.backend,
                "checkpoint": spec["checkpoint"],
                "license_id": spec["license_id"],
                "installed_at": round(time.time(), 3),
            }
            (env_dir / "prism_runtime_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

            with self._lock:
                job.status = "completed"
                job.progress_pct = 100.0
                job.stage = "Runtime isolato pronto"
                job.finished_at = time.time()
        except InterruptedError as exc:
            with self._lock:
                job.status = "cancelled"
                job.error = str(exc)
                job.stage = "Installazione annullata"
                job.finished_at = time.time()
            shutil.rmtree(env_dir, ignore_errors=True)
        except Exception as exc:
            with self._lock:
                job.status = "failed"
                job.error = redact_text(str(exc))
                job.stage = "Errore installazione"
                job.finished_at = time.time()

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.to_dict() if job else None

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return {"cancelled": False, "found": False}
            job.cancel_event.set()
            proc = job.active_proc
        if proc is not None:
            _kill_process_tree(proc)
        return {"cancelled": True, "found": True}

    def uninstall_runtime(self, pack_id: str) -> dict[str, Any]:
        with self._lock:
            if any(j.pack_id == pack_id and j.status == "running" for j in self._jobs.values()):
                raise RuntimeError("Impossibile rimuovere un runtime mentre è in corso l'installazione.")
        env_dir = pack_env_dir(pack_id)
        existed = env_dir.exists()
        if existed:
            shutil.rmtree(env_dir, ignore_errors=True)
        return {"ok": True, "pack_id": pack_id, "removed": existed}
