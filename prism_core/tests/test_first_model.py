"""What a new user meets on the way to the first model: only downloads that end in a model that starts."""

from __future__ import annotations

import httpx

from prism_core import catalog
from prism_core.hardware import HardwareService


def _files(monkeypatch, tmp_path, entries: dict[str, int]) -> list[str]:
    listing = [{"type": "file", "path": path, "size": size} for path, size in entries.items()]
    request = httpx.Request("GET", "https://huggingface.co")
    monkeypatch.setattr(catalog.httpx, "get", lambda *_a, **_k: httpx.Response(200, json=listing, request=request))
    service = catalog.CatalogService(HardwareService(), models_dir=tmp_path)
    return [f.filename for f in service.inspect_repo_files("someone/Coder-14B-GGUF")]


def test_a_model_in_several_files_is_not_offered(monkeypatch, tmp_path):
    """Prism downloads one file: with the first part alone the model would never start."""
    found = _files(monkeypatch, tmp_path, {
        "coder-14b-q4_k_m-00001-of-00002.gguf": 7_500_000_000,
        "coder-14b-q4_k_m-00002-of-00002.gguf": 1_400_000_000,
        "Q8_0/coder-14b-Q8_0-00001-of-00012.gguf": 7_500_000_000,
        "Q8_0/coder-14b-Q8_0-00011-of-00012.gguf": 7_500_000_000,
        "coder-14b-q3_k_m.gguf": 6_800_000_000,
    })
    assert found == ["coder-14b-q3_k_m.gguf"]


def test_the_suggested_models_do_not_point_to_pages_that_do_not_exist():
    """Checked on Hugging Face on 2026-12-25: these answered 401, so the first click of a new user was an error."""
    gone = {
        "Qwen/Qwen2.5-VL-7B-Instruct-GGUF",
        "bartowski/Qwen3-8B-abliterated-GGUF",
        "bartowski/deepseek-ai_DeepSeek-R1-Distill-Qwen-14B-GGUF",
        "bartowski/microsoft_phi-4-GGUF",
    }
    assert not gone & {str(seed["repo"]) for seed in catalog._SEED_MODELS}
