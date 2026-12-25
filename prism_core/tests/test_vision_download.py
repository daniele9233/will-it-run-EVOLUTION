"""A model that reads pictures arrives with the file that lets it see."""

from __future__ import annotations

import hashlib
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from prism_core import catalog, downloads
from prism_core.downloads import DownloadManager, VisionFile
from prism_core.hardware import HardwareService
from prism_core.routes import attach_core_routes

GIB = 1024**3
REPO = "bartowski/google_gemma-3-12b-it-GGUF"


def _files(monkeypatch, tmp_path, entries: dict[str, int]):
    listing = [{"type": "file", "path": path, "size": size} for path, size in entries.items()]
    request = httpx.Request("GET", "https://huggingface.co")
    monkeypatch.setattr(catalog.httpx, "get", lambda *_a, **_k: httpx.Response(200, json=listing, request=request))
    return catalog.CatalogService(HardwareService(), models_dir=tmp_path).inspect_repo_files(REPO)


@pytest.fixture
def manager(tmp_path):
    mgr = DownloadManager(db_path=tmp_path / "core.sqlite3", models_dir=tmp_path / "models")
    yield mgr
    mgr.close()


def _disk(monkeypatch, free_gb: float) -> None:
    monkeypatch.setattr(downloads, "free_bytes_for_path", lambda _p: int(free_gb * GIB))


def _start(mgr: DownloadManager, *, quant: str = "Q4_K_M", vision: bool = True):
    return mgr.enqueue_model(
        repo=REPO, filename=f"google_gemma-3-12b-it-{quant}.gguf", url="https://example.test/model", size_bytes=7 * GIB, quant=quant,
        vision=VisionFile(filename="mmproj-google_gemma-3-12b-it-f16.gguf", size_bytes=GIB, size_gb=1.0, download_url="https://example.test/vision")
        if vision else None,
        start_immediately=False,
    )


def test_each_file_of_a_vision_model_names_the_file_that_sees(monkeypatch, tmp_path):
    found = _files(monkeypatch, tmp_path, {
        "google_gemma-3-12b-it-Q4_K_M.gguf": 7 * GIB,
        "google_gemma-3-12b-it-Q3_K_M.gguf": 6 * GIB,
        "mmproj-google_gemma-3-12b-it-f32.gguf": 2 * GIB,
        "mmproj-google_gemma-3-12b-it-bf16.gguf": GIB,
        "mmproj-google_gemma-3-12b-it-f16.gguf": GIB,
    })
    assert len(found) == 2
    assert {f.vision.filename for f in found} == {"mmproj-google_gemma-3-12b-it-f16.gguf"}
    assert found[0].vision.size_bytes == GIB
    assert found[0].vision.download_url.startswith(f"https://huggingface.co/{REPO}/resolve/main/mmproj-")


def test_a_text_model_has_no_vision_file(monkeypatch, tmp_path):
    [only] = _files(monkeypatch, tmp_path, {"coder-14b-Q4_K_M.gguf": 7 * GIB})
    assert only.vision is None


def test_the_draft_that_speeds_up_a_model_is_not_offered_as_a_model(monkeypatch, tmp_path):
    found = _files(monkeypatch, tmp_path, {
        "NemoChonk-Nano-95B-A7B-Preview-GSQ-RCO-IQ2_XXS.gguf": 26 * GIB,
        "mtp-NemoChonk-Nano-95B-A7B-Preview-MXFP4.gguf": 3 * GIB,
        "dspark-Inkling-2-Mini-Q8_0.gguf": GIB,
        "Qwen3.8-27B-GSQ-RCO-IQ3_S-MTP.gguf": 12 * GIB,
    })
    assert sorted(f.filename[:8] for f in found) == ["NemoChon", "Qwen3.8-"]


def test_model_and_vision_land_in_the_same_folder(monkeypatch, manager):
    _disk(monkeypatch, 100)
    started, plan = _start(manager)
    assert plan.size_gb == 8.0
    assert [Path(r.target_path).name for r in started] == ["google_gemma-3-12b-it-Q4_K_M.gguf", "mmproj-google_gemma-3-12b-it-f16.gguf"]
    assert len({r.target_dir for r in started}) == 1


def test_the_disk_reserve_counts_both_files(monkeypatch, manager):
    _disk(monkeypatch, 15 + 7.5)  # room for the model alone, not for both
    started, plan = _start(manager)
    assert started == [] and not plan.allowed
    assert manager.list_downloads() == []


def test_a_second_size_of_the_model_shares_the_vision_file(monkeypatch, manager):
    _disk(monkeypatch, 100)
    _start(manager)
    started, plan = _start(manager, quant="Q5_K_M")
    assert [r.quant for r in started] == ["Q5_K_M"]
    assert plan.size_gb == 7.0


def test_a_cancelled_vision_file_is_asked_again(monkeypatch, manager):
    _disk(monkeypatch, 100)
    first, _ = _start(manager)
    manager.action(first[1].id, "cancel")
    started, _ = _start(manager, quant="Q5_K_M")
    assert len(started) == 2


def test_a_model_already_here_only_gets_the_missing_vision(monkeypatch, manager):
    """Whoever downloaded it before this change does not download 7 GiB again."""
    _disk(monkeypatch, 100)
    folder = manager.models_dir / "bartowski" / "google_gemma-3-12b-it-GGUF"
    folder.mkdir(parents=True)
    (folder / "google_gemma-3-12b-it-Q4_K_M.gguf").write_bytes(b"GGUF")
    started, _ = manager.enqueue_model(
        repo=REPO, filename="google_gemma-3-12b-it-Q4_K_M.gguf", url="https://example.test/model", size_bytes=4,
        vision=VisionFile(filename="mmproj-google_gemma-3-12b-it-f16.gguf", size_bytes=GIB, size_gb=1.0, download_url="https://example.test/vision"),
        start_immediately=False,
    )
    assert [r.filename for r in started] == ["mmproj-google_gemma-3-12b-it-f16.gguf"]


def test_both_files_arrive_through_the_api(monkeypatch, tmp_path):
    """From the click to the two files on the disk, with a real server and the checksum."""
    served = tmp_path / "hub"
    served.mkdir()
    content = {"google_gemma-3-12b-it-Q4_K_M.gguf": b"GGUF" + b"m" * 5000, "mmproj-google_gemma-3-12b-it-f16.gguf": b"GGUF" + b"v" * 900}
    for name, data in content.items():
        (served / name).write_bytes(data)

    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *_args):
            pass

    hub = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(served)))
    threading.Thread(target=hub.serve_forever, daemon=True).start()
    app = FastAPI()
    services = attach_core_routes(app, lambda: None, None, db_path=tmp_path / "memory.sqlite3")
    _disk(monkeypatch, 100)
    try:
        model, eyes = content
        entry = {name: {"size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()} for name, data in content.items()}
        base = f"http://127.0.0.1:{hub.server_port}/"
        answer = TestClient(app).post("/v1/downloads", json={
            "repo": REPO, "filename": model, "url": base + model, "target_dir": str(tmp_path / "models"), **entry[model],
            "vision": {"filename": eyes, "size_gb": 0.0, "download_url": base + eyes, **entry[eyes]},
        }).json()
        assert [d["filename"] for d in answer["downloads"]] == [model, eyes]
        until = time.monotonic() + 15
        while time.monotonic() < until and any(d.status != "completed" for d in services.downloads.list_downloads()):
            time.sleep(0.05)
        folder = tmp_path / "models" / "bartowski" / "google_gemma-3-12b-it-GGUF"
        assert {p.name: p.read_bytes() for p in folder.iterdir()} == content
    finally:
        services.shutdown()
        hub.shutdown()
        hub.server_close()
