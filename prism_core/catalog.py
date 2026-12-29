"""Model Explorer: Local Installed GGUF/Strata/qwen4_fast + Offline Seed + Live Hugging Face Hub.

ZERO LM Studio dependency — inspects Prism's local model directory directly and fetches
per-file GGUF metadata & exact Fit verdicts straight from Hugging Face Hub.
"""

from __future__ import annotations

import os
import re
import struct
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

from .downloads import VisionFile
from .fit import FitResult, analyze_fit, parse_params_b, parse_quant
from .hardware import HardwareService, ResourceBudget
from .paths import default_models_dir, model_library_roots

HF_API = "https://huggingface.co/api"

Alignment = Literal["standard", "uncensored"]


class ModelFileEntry(BaseModel):
    filename: str
    quant: str
    size_bytes: int
    size_gb: float
    download_url: str
    sha256: str | None = None
    installed_path: str | None = None
    vision: VisionFile | None = None  # the file that lets this model read pictures
    fit: FitResult


class ModelCard(BaseModel):
    id: str
    repo: str
    name: str
    publisher: str
    source: Literal["installed", "seed", "huggingface"]
    installed: bool = False
    installed_path: str | None = None
    params_b: float
    active_params_b: float
    alignment: Alignment = "standard"
    vision: bool = False
    tool_use: bool = True
    reasoning: bool = False
    tasks: list[str] = Field(default_factory=list)
    downloads: int = 0
    likes: int = 0
    max_context: int = 32768
    recommended_quant: str = "Q4_K_M"
    size_gb: float = 0.0
    fit: FitResult
    files: list[ModelFileEntry] = Field(default_factory=list)
    backend_hint: str = "llama"


# Curated high-signal offline catalog (covers Coding, General, Reasoning, Vision, Fast, Uncensored)
_SEED_MODELS: tuple[dict[str, Any], ...] = (
    {
        "repo": "oracomputing/Muse-Glimmer-1.5-30B-Ora-GGUF",
        "name": "Muse Glimmer 1.5 30B Ora 3.1bpw",
        "params_b": 29.6,
        "vision": True,
        "reasoning": True,
        "tool_use": True,
        "tasks": ["coding", "reasoning", "general", "vision", "tool_use"],
        "max_context": 1048576,
        "quant": "3.1bpw",
    },
    {
        "repo": "AtomicChat/Muse-Glimmer-1.5-30B-Uncensored-GGUF",
        "name": "Muse Glimmer 1.5 30B Uncensored",
        "params_b": 29.6,
        "alignment": "uncensored",
        "vision": True,
        "reasoning": True,
        "tasks": ["coding", "reasoning", "general", "vision", "uncensored"],
        "max_context": 1048576,
        "quant": "IQ3_S",
    },
    {
        "repo": "Qwen/Qwen3-14B-GGUF",
        "name": "Qwen3 14B",
        "params_b": 14.8,
        "active_params_b": 14.8,
        "tasks": ["coding", "reasoning", "general", "tool_use"],
        "reasoning": True,
        "tool_use": True,
        "max_context": 131072,
        "quant": "Q4_K_M",
    },
    {
        "repo": "Qwen/Qwen3-30B-A3B-GGUF",
        "name": "Qwen3 30B-A3B MoE",
        "params_b": 30.5,
        "active_params_b": 3.3,
        "tasks": ["coding", "reasoning", "fast", "tool_use"],
        "reasoning": True,
        "tool_use": True,
        "max_context": 131072,
        "quant": "Q4_K_M",
    },
    {
        "repo": "bartowski/Qwen2.5-Coder-14B-Instruct-GGUF",
        "name": "Qwen2.5 Coder 14B Instruct",
        "params_b": 14.7,
        "active_params_b": 14.7,
        "tasks": ["coding", "tool_use"],
        "tool_use": True,
        "max_context": 131072,
        "quant": "Q4_K_M",
    },
    {
        "repo": "bartowski/Qwen2.5-Coder-32B-Instruct-GGUF",
        "name": "Qwen2.5 Coder 32B Instruct",
        "params_b": 32.5,
        "active_params_b": 32.5,
        "tasks": ["coding", "tool_use"],
        "tool_use": True,
        "max_context": 131072,
        "quant": "IQ3_M",
    },
    {
        "repo": "mradermacher/Holo-3.1-9B-GGUF",
        "name": "Holo 3.1 9B",
        "params_b": 9.0,
        "active_params_b": 9.0,
        "tasks": ["general", "coding", "tool_use"],
        "tool_use": True,
        "max_context": 131072,
        "quant": "Q4_K_M",
    },
    {
        "repo": "ibm-granite/granite-4.2-8b-GGUF",
        "name": "Granite 4.2 8B",
        "params_b": 8.0,
        "active_params_b": 8.0,
        "tasks": ["general", "coding", "tool_use"],
        "tool_use": True,
        "max_context": 131072,
        "quant": "Q5_K_M",
    },
    {
        "repo": "bartowski/google_gemma-3-12b-it-GGUF",
        "name": "Gemma 3 12B Vision IT",
        "params_b": 12.2,
        "active_params_b": 12.2,
        "tasks": ["general", "vision"],
        "vision": True,
        "tool_use": True,
        "max_context": 131072,
        "quant": "Q4_K_M",
    },
    {
        "repo": "bartowski/google_gemma-3-27b-it-GGUF",
        "name": "Gemma 3 27B Vision IT",
        "params_b": 27.4,
        "active_params_b": 27.4,
        "tasks": ["general", "vision", "reasoning"],
        "vision": True,
        "tool_use": True,
        "max_context": 131072,
        "quant": "IQ3_M",
    },
    {
        "repo": "bartowski/DeepSeek-R1-Distill-Qwen-14B-GGUF",
        "name": "DeepSeek R1 Distill Qwen 14B",
        "params_b": 14.8,
        "active_params_b": 14.8,
        "tasks": ["reasoning", "coding"],
        "reasoning": True,
        "tool_use": False,
        "max_context": 131072,
        "quant": "Q4_K_M",
    },
    {
        "repo": "bartowski/mistralai_Devstral-Small-2505-GGUF",
        "name": "Devstral Small 24B (Agentic Coding)",
        "params_b": 24.0,
        "active_params_b": 24.0,
        "tasks": ["coding", "tool_use"],
        "tool_use": True,
        "max_context": 131072,
        "quant": "IQ4_XS",
    },
    {
        "repo": "bartowski/phi-4-GGUF",
        "name": "Phi-4 14B",
        "params_b": 14.7,
        "active_params_b": 14.7,
        "tasks": ["reasoning", "general", "coding"],
        "reasoning": True,
        "tool_use": True,
        "max_context": 16384,
        "quant": "Q4_K_M",
    },
    {
        "repo": "ggml-org/Qwen2.5-VL-7B-Instruct-GGUF",
        "name": "Qwen2.5 VL 7B Vision",
        "params_b": 7.6,
        "active_params_b": 7.6,
        "tasks": ["vision", "general"],
        "vision": True,
        "tool_use": True,
        "max_context": 32768,
        "quant": "Q4_K_M",
    },
    {
        "repo": "HauhauCS/Qwen3.5-9B-Uncensored-HauhauCS-Aggressive",
        "name": "Qwen3.5 9B Uncensored",
        "params_b": 9.0,
        "active_params_b": 9.0,
        "alignment": "uncensored",
        "tasks": ["general", "coding", "tool_use"],
        "tool_use": True,
        "max_context": 131072,
        "quant": "Q4_K_M",
    },
    {
        "repo": "bartowski/Dolphin3.0-Llama3.1-8B-GGUF",
        "name": "Dolphin 3.0 Llama 3.1 8B (Uncensored)",
        "params_b": 8.0,
        "active_params_b": 8.0,
        "alignment": "uncensored",
        "tasks": ["general", "coding", "tool_use"],
        "tool_use": True,
        "max_context": 131072,
        "quant": "Q6_K",
    },
    {
        "repo": "bartowski/mlabonne_Qwen3-8B-abliterated-GGUF",
        "name": "Qwen3 8B Abliterated (Uncensored)",
        "params_b": 8.2,
        "active_params_b": 8.2,
        "alignment": "uncensored",
        "tasks": ["general", "reasoning", "coding"],
        "reasoning": True,
        "tool_use": True,
        "max_context": 131072,
        "quant": "Q6_K",
    },
    {
        "repo": "Qwen/Qwen3-4B-GGUF",
        "name": "Qwen3 4B Fast",
        "params_b": 4.0,
        "active_params_b": 4.0,
        "tasks": ["fast", "general", "tool_use"],
        "reasoning": True,
        "tool_use": True,
        "max_context": 131072,
        "quant": "Q8_0",
    },
)

_UNCENSORED_RE = re.compile(r"\b(?:uncensored|abliterated|dolphin|heretic|josiefied|unfiltered|obliterated)\b", re.I)
_VISION_RE = re.compile(r"(?:^|[-_ /])(?:vl|vision|pixtral|llava|gemma-?3|minicpm-?v|internvl|qwen2\.5-?vl|qwen3\.5)(?:$|[-_ /])", re.I)
_CODING_RE = re.compile(r"\b(?:coder|code|devstral|codestral|starcoder|qwen3|qwen4|granite|deepseek)\b", re.I)
_REASONING_RE = re.compile(r"\b(?:r1|qwq|qwen3|qwen4|thinking|reason|phi-?4|deepseek)\b", re.I)
_AUX_GGUF_RE = re.compile(r"(?:(?:^|/)(?:dflash|dspark|mtp)-|mmproj|imatrix|qwen4-35b-a3b-ngram|draft|vocab|adapter|lora)", re.I)


# Which vision file to take when a model offers several: F16 runs on every backend, F32 is twice the size for nothing.
_VISION_RANKS = (("bf16", 1), ("f16", 0), ("q8_0", 2), ("f32", 4))


def _vision_file(repo: str, entries: list[Any]) -> VisionFile | None:
    found: list[tuple[int, str, int, str | None]] = []
    for entry in entries:
        path = str(entry.get("path") or "") if isinstance(entry, dict) else ""
        low = path.lower()
        if "mmproj" not in low or not low.endswith(".gguf"):
            continue
        lfs = entry.get("lfs") or {}
        size = int(lfs.get("size") or entry.get("size") or 0)
        if size <= 0:
            continue
        rank = next((r for precision, r in _VISION_RANKS if precision in low), 3)
        found.append((rank, path, size, lfs.get("oid")))
    if not found:
        return None
    _, path, size, sha = min(found)
    return VisionFile(
        filename=path,
        size_bytes=size,
        size_gb=round(size / (1024**3), 2),
        download_url=f"https://huggingface.co/{repo}/resolve/main/{path}?download=true",
        sha256=str(sha) if sha else None,
    )


def classify_model_meta(name: str, tags: list[str] | None = None) -> dict[str, Any]:
    blob = f"{name} {' '.join(tags or [])}"
    alignment: Alignment = "uncensored" if _UNCENSORED_RE.search(blob) else "standard"
    vision = bool(_VISION_RE.search(blob))
    reasoning = bool(_REASONING_RE.search(blob))
    tasks: list[str] = ["general"]
    if _CODING_RE.search(blob):
        tasks.append("coding")
    if vision:
        tasks.append("vision")
    if reasoning:
        tasks.append("reasoning")
    tasks.append("tool_use")
    return {
        "alignment": alignment,
        "vision": vision,
        "reasoning": reasoning,
        "tool_use": True,
        "tasks": list(dict.fromkeys(tasks)),
    }


def _basalt_has_vision(path: Path) -> bool:
    """Return True if a `.basalt` (`BASALTMF`) pack carries a `vision` / `vision/*` section."""
    try:
        with path.open("rb") as fh:
            buf = fh.read(65536)
    except OSError:
        return False
    if len(buf) < 64 or buf[:8] != b"BASALTMF":
        return False
    n_sections = struct.unpack_from("<I", buf, 12)[0]
    max_entries = min((len(buf) - 64) // 128, n_sections, 511)
    for idx in range(max_entries):
        base = 64 + idx * 128
        raw_name = buf[base : base + 64].split(b"\x00", 1)[0]
        try:
            name = raw_name.decode("utf-8").lower()
        except UnicodeDecodeError:
            continue
        if name == "vision" or name.startswith("vision.") or name.startswith("vision/"):
            return True
    return False


def _version_sort_key(name: str) -> tuple[tuple[int, ...], str]:
    nums = tuple(int(m) for m in re.findall(r"\d+", name))
    return (nums, name.lower())


def _discover_strata_roots(parent: Path) -> list[Path]:
    if not parent.is_dir():
        return []
    found: list[Path] = []
    try:
        for child in parent.iterdir():
            if not child.is_dir():
                continue
            low = child.name.lower()
            if low == "strata" or low.startswith("strata-"):
                found.append(child)
    except OSError:
        return []
    found.sort(key=lambda p: _version_sort_key(p.name), reverse=True)
    return found


def _strata_nemochonk_roots() -> list[Path]:
    env_dir = os.environ.get("PRISM_STRATA_RUNTIME_DIR")
    if env_dir:
        return [Path(env_dir).expanduser()]
    roots: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path) -> None:
        key = str(p).lower() if os.name == "nt" else str(p)
        if key not in seen:
            seen.add(key)
            roots.append(p)

    if os.name == "nt":
        for base in (Path(r"D:\Models-Runtime"), Path(r"C:\Models-Runtime")):
            for cand in _discover_strata_roots(base):
                _add(cand)
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            la = Path(local_app)
            for cand in _discover_strata_roots(la):
                _add(cand)
            _add(la / "Strata")
    else:
        home = Path.home()
        for base in (home / "Models-Runtime", home / ".local" / "share", home / "Library" / "Application Support"):
            for cand in _discover_strata_roots(base):
                _add(cand)
    return roots


def _nemochonk_strata_info(model_path: Path) -> tuple[bool, bool]:
    """Return `(has_strata_runtime, has_vision_pack)` for a NemoChonk model file."""
    low = model_path.name.lower()
    if "nemochonk" not in low:
        return False, False
    roots = _strata_nemochonk_roots()
    exe = "strata-nemochonk.exe" if os.name == "nt" else "strata-nemochonk"
    for root in roots:
        if not root.is_dir():
            continue
        has_ctrl = any((d / "serve" / "server.py").is_file() for d in root.glob("control-*") if d.is_dir())
        has_eng = any((d / exe).is_file() for d in root.glob("nemochonk-*") if d.is_dir())
        if has_ctrl and has_eng:
            asset_dirs = [model_path.parent, root / "nemochonk-assets", root, root.parent / "nemochonk-assets"]
            for other in roots:
                asset_dirs.extend([other / "nemochonk-assets", other])
            has_vision = any((d / "NemoChonk-Nano-95B-A7B-Vision.strata").is_file() for d in asset_dirs)
            return True, has_vision
    return False, False


def detect_qwen4_fast(models_dir: Path | None = None) -> dict[str, Path] | None:
    """Detect native `qwen4_fast` 128K installation (zero LM Studio)."""
    candidates: list[Path] = []
    env_dir = os.environ.get("PRISM_QWEN4_FAST_DIR") or os.environ.get("WILLITRUN_QWEN4_FAST_DIR")
    if env_dir:
        candidates.append(Path(env_dir).expanduser())
    if models_dir:
        candidates.append(models_dir / "qwen4_fast")
    candidates.extend([Path(r"D:\Models\qwen4_fast"), Path(r"F:\MODELLILOCALI\qwen4_fast")])

    seen: set[Path] = set()
    for root in candidates:
        try:
            resolved = root.resolve()
        except OSError:
            continue
        if resolved in seen or not resolved.is_dir():
            continue
        seen.add(resolved)
        source = resolved / "src"
        python_exe = resolved / ".venv" / "Scripts" / "python.exe"
        serve_py = source / "tools" / "serve.py"
        engine_exe = source / "qwen4_fast_iq.exe"
        models = resolved / "models"
        model_file = models / "iq3_xxs" / "qwen4_iq.q4iq"
        ple_file = models / "iq3_xxs" / "Qwen4-35B-A3B-ngram-IQ4_NL.gguf"
        tokenizer = models / "tokenizer-compat"
        if (
            python_exe.is_file()
            and serve_py.is_file()
            and engine_exe.is_file()
            and model_file.is_file()
            and ple_file.is_file()
            and (tokenizer / "tokenizer.json").is_file()
        ):
            return {
                "root": resolved,
                "source": source,
                "python": python_exe,
                "serve": serve_py,
                "engine": engine_exe,
                "models": models,
                "model": model_file,
                "ple": ple_file,
                "tokenizer": tokenizer,
            }
    return None


class CatalogService:
    """Unified Local + Offline Seed + Live Hugging Face Model Explorer with Fit scoring."""

    def __init__(self, hardware: HardwareService, *, models_dir: Path | None = None) -> None:
        self.hardware = hardware
        self.models_dir = models_dir or default_models_dir()

    def scan_installed(self, *, models_dir: Path | None = None, ctx_size: int = 16384) -> list[ModelCard]:
        root = models_dir or self.models_dir
        budget = self.hardware.detect().budget
        cards: list[ModelCard] = []

        # 1. Native qwen4_fast 128K entry (if installed)
        q4f = detect_qwen4_fast(root)
        if q4f is not None:
            size_b = q4f["model"].stat().st_size + q4f["ple"].stat().st_size
            fit = analyze_fit(
                budget=budget,
                params_b=35.0,
                active_params_b=3.0,
                quant="Q4IQ",
                size_bytes=q4f["model"].stat().st_size,
                ctx_size=min(ctx_size, 131072),
                kv_quant="int8",
            )
            fit.estimated_tps = max(fit.estimated_tps, 88.0)
            cards.append(
                ModelCard(
                    id="qwen4-35b-a3b-fast",
                    repo="chenwainuo/Qwen4-35B-A3B-qwen4_fast",
                    name="Qwen4 35B-A3B Fast (qwen4_fast · 128K)",
                    publisher="chenwainuo",
                    source="installed",
                    installed=True,
                    installed_path=str(q4f["model"]),
                    params_b=35.0,
                    active_params_b=3.0,
                    alignment="standard",
                    vision=False,
                    tool_use=True,
                    reasoning=True,
                    tasks=["coding", "reasoning", "fast", "tool_use"],
                    max_context=131072,
                    recommended_quant="Q4IQ",
                    size_gb=round(size_b / (1024**3), 2),
                    fit=fit,
                    backend_hint="qwen4_fast",
                )
            )

        # 2. Local GGUF and Basalt files under Prism's models directory
        gguf_ids: set[str] = set()
        for root in model_library_roots(root):
            mmproj_dirs: set[Path] = set()
            model_files: list[Path] = []
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if not d.startswith(".") and d.lower() not in ("embeddings", "qwen4_fast", "strata-engine", "llama.cpp", "video")]
                dp = Path(dirpath)
                for fn in filenames:
                    low = fn.lower()
                    if low.endswith(".basalt"):
                        # Multi-part Basalt packs end with `-01.basalt`, `-02.basalt`; keep only part 1.
                        stem = low[:-7]
                        if re.search(r"-\d{2}$", stem) and not stem.endswith("-01"):
                            continue
                        model_files.append(dp / fn)
                        continue
                    if not low.endswith(".gguf"):
                        continue
                    if "mmproj" in low:
                        mmproj_dirs.add(dp)
                        continue
                    if _AUX_GGUF_RE.search(fn):
                        continue
                    # Skip non-first split shards (`-00002-of-00003.gguf`)
                    if re.search(r"-0000[2-9]-of-\d+\.gguf$", low):
                        continue
                    model_files.append(dp / fn)

            for p in sorted(model_files):
                try:
                    sz = p.stat().st_size
                except OSError:
                    continue
                if sz < 50 * 1024 * 1024:
                    continue
                rel = p.relative_to(root).as_posix()
                key = os.path.normcase(rel)
                if key in gguf_ids:
                    continue
                gguf_ids.add(key)
                parts = rel.split("/")
                publisher = parts[0] if len(parts) >= 2 else "local"
                repo = "/".join(parts[:2]) if len(parts) >= 3 else f"{publisher}/{p.stem}"
                params_b, active_b = parse_params_b(rel)
                quant = parse_quant(p.name)
                meta = classify_model_meta(rel)
                is_basalt = p.suffix.lower() == ".basalt"
                if is_basalt:
                    has_vision = _basalt_has_vision(p)
                    backend_hint = "basalt"
                    vision_gb = 0.0
                    max_ctx = 131072
                else:
                    strata_ok, strata_vision = _nemochonk_strata_info(p)
                    has_mmproj = p.parent in mmproj_dirs
                    has_vision = bool(meta["vision"] or has_mmproj or strata_vision)
                    backend_hint = "strata" if strata_ok else "llama"
                    vision_gb = 0.65 if has_mmproj else 0.0
                    max_ctx = 65536 if strata_ok else 131072
                tasks = list(meta["tasks"])
                if has_vision and "vision" not in tasks:
                    tasks.append("vision")
                fit = analyze_fit(
                    budget=budget,
                    params_b=params_b,
                    active_params_b=active_b,
                    quant=quant,
                    size_bytes=sz,
                    ctx_size=min(ctx_size, max_ctx),
                    vision_mmproj_gb=vision_gb,
                )
                cards.append(
                    ModelCard(
                        id=str(p),
                        repo=repo,
                        name=p.stem,
                        publisher=publisher,
                        source="installed",
                        installed=True,
                        installed_path=str(p),
                        params_b=params_b,
                        active_params_b=active_b,
                        alignment=meta["alignment"],
                        vision=has_vision,
                        tool_use=meta["tool_use"],
                        reasoning=meta["reasoning"],
                        tasks=tasks,
                        max_context=max_ctx,
                        recommended_quant=quant,
                        size_gb=round(sz / (1024**3), 2),
                        fit=fit,
                        backend_hint=backend_hint,
                    )
                )

        cards.sort(key=lambda c: (-c.fit.score, c.name.lower()))
        return cards

    def seed_cards(self, *, ctx_size: int = 16384, installed_repos: set[str] | None = None) -> list[ModelCard]:
        budget = self.hardware.detect().budget
        inst = installed_repos or set()
        out: list[ModelCard] = []
        for s in _SEED_MODELS:
            repo = str(s["repo"])
            pub = repo.split("/", 1)[0]
            q = str(s.get("quant") or "Q4_K_M")
            fit = analyze_fit(
                budget=budget,
                params_b=float(s["params_b"]),
                active_params_b=float(s.get("active_params_b") or s["params_b"]),
                quant=q,
                ctx_size=min(ctx_size, int(s.get("max_context") or 32768)),
                vision_mmproj_gb=0.65 if s.get("vision") else 0.0,
            )
            out.append(
                ModelCard(
                    id=f"seed:{repo}",
                    repo=repo,
                    name=str(s["name"]),
                    publisher=pub,
                    source="seed",
                    installed=repo.lower() in inst,
                    params_b=float(s["params_b"]),
                    active_params_b=float(s.get("active_params_b") or s["params_b"]),
                    alignment=s.get("alignment", "standard"),
                    vision=bool(s.get("vision", False)),
                    tool_use=bool(s.get("tool_use", True)),
                    reasoning=bool(s.get("reasoning", False)),
                    tasks=list(s.get("tasks") or ["general"]),
                    max_context=int(s.get("max_context") or 32768),
                    recommended_quant=q,
                    size_gb=fit.weights_gb,
                    fit=fit,
                )
            )
        return out

    def search_huggingface(self, query: str, *, limit: int = 18, ctx_size: int = 16384) -> tuple[list[ModelCard], str | None]:
        """Live Hugging Face Hub GGUF model search with automatic Fit scoring."""
        budget = self.hardware.detect().budget
        params: dict[str, Any] = {
            "filter": "gguf",
            "sort": "downloads",
            "direction": "-1",
            "limit": max(4, min(30, limit)),
        }
        if query.strip():
            params["search"] = query.strip()

        try:
            resp = httpx.get(f"{HF_API}/models", params=params, timeout=8.0, follow_redirects=True)
            resp.raise_for_status()
            rows = resp.json()
        except Exception as exc:
            return [], f"Hugging Face non raggiungibile ({exc})"

        if not isinstance(rows, list):
            return [], None

        cards: list[ModelCard] = []
        for row in rows:
            if not isinstance(row, dict) or not row.get("id"):
                continue
            repo = str(row["id"])
            pub, _, short_name = repo.partition("/")
            tags = [str(x) for x in (row.get("tags") or [])]
            params_b, active_b = parse_params_b(repo)
            meta = classify_model_meta(repo, tags)
            q = "Q4_K_M"
            fit = analyze_fit(
                budget=budget,
                params_b=params_b,
                active_params_b=active_b,
                quant=q,
                ctx_size=ctx_size,
                vision_mmproj_gb=0.65 if meta["vision"] else 0.0,
            )
            cards.append(
                ModelCard(
                    id=f"hf:{repo}",
                    repo=repo,
                    name=short_name or repo,
                    publisher=pub,
                    source="huggingface",
                    installed=False,
                    params_b=params_b,
                    active_params_b=active_b,
                    alignment=meta["alignment"],
                    vision=meta["vision"],
                    tool_use=meta["tool_use"],
                    reasoning=meta["reasoning"],
                    tasks=meta["tasks"],
                    downloads=int(row.get("downloads") or 0),
                    likes=int(row.get("likes") or 0),
                    max_context=131072 if "qwen" in repo.lower() or "llama-3" in repo.lower() else 32768,
                    recommended_quant=q,
                    size_gb=fit.weights_gb,
                    fit=fit,
                )
            )
        return cards, None

    def inspect_repo_files(self, repo: str, *, ctx_size: int = 16384) -> list[ModelFileEntry]:
        """List every downloadable `.gguf` file in a HF repo with exact size, quality, and Fit verdict."""
        clean_repo = repo.strip().strip("/")
        if not clean_repo or "/" not in clean_repo or ".." in clean_repo:
            raise ValueError("Repository Hugging Face non valido (usa formato owner/repo).")
        budget = self.hardware.detect().budget
        params_b, active_b = parse_params_b(clean_repo)

        resp = httpx.get(f"{HF_API}/models/{clean_repo}/tree/main", params={"recursive": "true"}, timeout=10.0, follow_redirects=True)
        resp.raise_for_status()
        entries = resp.json()
        if not isinstance(entries, list):
            return []

        vision = _vision_file(clean_repo, entries)
        files: list[ModelFileEntry] = []
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("type") != "file":
                continue
            path = str(entry.get("path") or "")
            if not path.lower().endswith(".gguf") or _AUX_GGUF_RE.search(path):
                continue
            # Prism downloads one file: the first part alone would never start.
            if re.search(r"-\d{5}-of-\d{5}\.gguf$", path.lower()):
                continue
            size_b = int((entry.get("lfs") or {}).get("size") or entry.get("size") or 0)
            if size_b <= 0:
                continue
            sha = (entry.get("lfs") or {}).get("oid")
            quant = parse_quant(path)
            fit = analyze_fit(
                budget=budget,
                params_b=params_b,
                active_params_b=active_b,
                quant=quant,
                size_bytes=size_b,
                ctx_size=ctx_size,
                vision_mmproj_gb=vision.size_gb if vision else 0.0,
            )
            dl_url = f"https://huggingface.co/{clean_repo}/resolve/main/{path}?download=true"
            files.append(
                ModelFileEntry(
                    filename=path,
                    quant=quant,
                    size_bytes=size_b,
                    size_gb=round(size_b / (1024**3), 2),
                    download_url=dl_url,
                    sha256=str(sha) if sha else None,
                    vision=vision,
                    fit=fit,
                )
            )

        files.sort(key=lambda f: (-f.fit.score, f.size_bytes))
        return files

    def search(
        self,
        *,
        query: str = "",
        scope: Literal["all", "installed", "local", "hf"] = "all",
        task: str = "all",
        alignment: Literal["all", "standard", "uncensored"] = "all",
        ctx_size: int = 16384,
        live_hf: bool = True,
        models_dir: Path | None = None,
    ) -> dict[str, Any]:
        installed = self.scan_installed(models_dir=models_dir, ctx_size=ctx_size)
        inst_repos = {c.repo.lower() for c in installed}
        items: list[ModelCard] = []
        warning: str | None = None

        if scope in ("installed", "local"):
            items = list(installed)
        else:
            seen_repos: set[str] = set()
            if scope == "all":
                for c in installed:
                    items.append(c)
                    seen_repos.add(c.repo.lower())
                for c in self.seed_cards(ctx_size=ctx_size, installed_repos=inst_repos):
                    if c.repo.lower() not in seen_repos:
                        items.append(c)
                        seen_repos.add(c.repo.lower())
            if live_hf and (scope == "hf" or query.strip()):
                hf_cards, warning = self.search_huggingface(query, limit=18, ctx_size=ctx_size)
                for c in hf_cards:
                    if c.repo.lower() not in seen_repos:
                        items.append(c)
                        seen_repos.add(c.repo.lower())

        q_low = query.strip().lower()
        filtered: list[ModelCard] = []
        for card in items:
            if alignment != "all" and card.alignment != alignment:
                continue
            if task != "all":
                if task == "vision" and not card.vision:
                    continue
                elif task == "tool_use" and not card.tool_use:
                    continue
                elif task == "reasoning" and not card.reasoning:
                    continue
                elif task not in ("vision", "tool_use", "reasoning") and task not in card.tasks:
                    continue
            if q_low and card.source != "huggingface":
                hay = f"{card.name} {card.repo} {card.publisher} {' '.join(card.tasks)} {card.alignment}".lower()
                if not all(part in hay for part in q_low.split()):
                    continue
            filtered.append(card)

        filtered.sort(key=lambda c: (not c.installed, -c.fit.score, -c.downloads, c.name.lower()))
        return {
            "models": [m.model_dump() for m in filtered[:60]],
            "total": len(filtered),
            "installed_count": len(installed),
            "budget": self.hardware.detect().budget.model_dump(),
            "warning": warning,
        }
