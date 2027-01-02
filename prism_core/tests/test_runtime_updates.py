"""Unit tests for 24-hour read-only runtime update checks (llama.cpp, Strata, Basalt)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from memory_engine.server import create_app
from prism_core import runtime_updates as ru


def _touch(path: Path, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _make_fake_runtimes(tmp_path: Path, *, llama_build: int = 13799, strata_ver: str = "0.2.45", basalt_ver: str = "0.3.19", basalt_rtx40: bool = True) -> dict[str, Path]:
    llama_exe_name = "llama-server.exe" if os.name == "nt" else "llama-server"
    strata_exe_name = "strata-nemochonk.exe" if os.name == "nt" else "strata-nemochonk"
    basalt_exe_name = "basalt.exe" if os.name == "nt" else "basalt"

    llama_bin = _touch(tmp_path / f"runtime-b{llama_build}" / llama_exe_name)

    strata_root = tmp_path / f"Strata-{strata_ver}"
    _touch(strata_root / "control-0.1.97" / "serve" / "server.py", "# control")
    _touch(strata_root / "nemochonk-0.1.97" / strata_exe_name)

    if basalt_rtx40:
        basalt_base = tmp_path / "Basalt-RTX40"
        basalt_root = basalt_base / f"basalt-rtx40-v{basalt_ver}-windows-x64"
    else:
        basalt_base = tmp_path / "Basalt"
        basalt_root = basalt_base / f"basalt-v{basalt_ver}-linux-x64"
    _touch(basalt_root / "bin" / basalt_exe_name)
    _touch(basalt_root / "serve" / "server.py", "# basalt")

    return {
        "llama_bin": llama_bin,
        "strata_root": strata_root,
        "basalt_base": basalt_base,
    }


def test_version_parsers_and_github_release_selection():
    assert ru._parse_llama_version_output("version: 1.2.0-dev (build 13799, commit 4855beff5)\n") == "b13799"
    assert ru._parse_llama_version_output("version: 13494 (22089e2be)") == "b13494"
    assert ru.is_newer_version("b13799", "b13801", kind="llama_build") is True
    assert ru.is_newer_version("b13801", "b13801", kind="llama_build") is False
    assert ru.is_newer_version("v0.2.45", "v0.2.46", kind="semver") is True
    assert ru.is_newer_version("v0.2.9", "v0.2.10", kind="semver") is True
    assert ru.is_newer_version("v0.3.20", "v0.3.19", kind="semver") is False

    llama_releases = [
        {"tag_name": "v1.2.0", "draft": False, "prerelease": False, "html_url": "https://example/v1.2.0"},
        {"tag_name": "b13805", "draft": True, "prerelease": True, "html_url": "https://example/draft"},
        {"tag_name": "b13801", "draft": False, "prerelease": True, "html_url": "https://example/b13801", "published_at": "2026-12-29T13:35:55Z"},
        {"tag_name": "b13799", "draft": False, "prerelease": True, "html_url": "https://example/b13799"},
    ]
    parsed_llama = ru._parse_github_releases("ggml-org/llama.cpp", llama_releases, kind="llama_build")
    assert parsed_llama == {
        "latest_version": "b13801",
        "release_url": "https://example/b13801",
        "published_at": "2026-12-29T13:35:55Z",
    }

    basalt_releases = [
        {"tag_name": "Basalt-RTX40-v0.3.21-rc1", "draft": False, "prerelease": True, "html_url": "https://example/rc"},
        {"tag_name": "Basalt-RTX40-v0.3.20", "draft": False, "prerelease": False, "html_url": "https://example/v0.3.20", "published_at": "2026-12-28T05:33:01Z"},
        {"tag_name": "Basalt-RTX40-v0.3.19", "draft": False, "prerelease": False, "html_url": "https://example/v0.3.19"},
    ]
    parsed_basalt = ru._parse_github_releases("FahadAlAlawi/Basalt-RTX40", basalt_releases, kind="semver")
    assert parsed_basalt == {
        "latest_version": "v0.3.20",
        "release_url": "https://example/v0.3.20",
        "published_at": "2026-12-28T05:33:01Z",
    }


def test_a_llama_build_without_this_computers_files_is_not_offered_yet(monkeypatch: pytest.MonkeyPatch) -> None:
    def build(number: int, *files: str) -> dict[str, Any]:
        names = ["cudart-llama-bin-win-cuda-13.5-x64.zip", *(f"llama-b{number}-bin-{name}" for name in files)]
        return {"tag_name": f"b{number}", "html_url": f"https://example/b{number}", "assets": [{"name": name} for name in names]}

    # GitHub shows a build as soon as it is tagged; its files arrive over the next hour.
    releases = [
        build(13909, "macos-arm64.tar.gz", "win-cpu-x64.zip"),
        build(13908, "macos-arm64.tar.gz", "win-cpu-x64.zip", "win-cuda-13.5-x64.zip", "win-vulkan-x64.zip"),
    ]
    for system, offered in (("win32", "b13908"), ("darwin", "b13909")):
        monkeypatch.setattr(sys, "platform", system)
        found = ru._parse_github_releases("ggml-org/llama.cpp", releases, kind="llama_build")
        assert found is not None and found["latest_version"] == offered


def test_24h_throttle_local_upgrade_clearance_and_basalt_variant(tmp_path: Path, monkeypatch):
    paths = _make_fake_runtimes(tmp_path, llama_build=13799, strata_ver="0.2.45", basalt_ver="0.3.19", basalt_rtx40=True)
    monkeypatch.setenv("PRISM_LLAMA_SERVER", str(paths["llama_bin"]))
    monkeypatch.setenv("PRISM_STRATA_RUNTIME_DIR", str(paths["strata_root"]))
    monkeypatch.setenv("PRISM_BASALT_RUNTIME_DIR", str(paths["basalt_base"]))

    calls: list[tuple[str, str]] = []
    remote_map: dict[str, dict[str, Any]] = {
        "ggml-org/llama.cpp": {
            "latest_version": "b13801",
            "release_url": "https://github.com/ggml-org/llama.cpp/releases/tag/b13801",
            "published_at": "2026-12-29T13:35:55Z",
        },
        "Niko1221/Strata": {
            "latest_version": "v0.2.45",
            "release_url": "https://github.com/Niko1221/Strata/releases/tag/v0.2.45",
            "published_at": "2026-12-29T11:55:40Z",
        },
        "FahadAlAlawi/Basalt-RTX40": {
            "latest_version": "v0.3.20",
            "release_url": "https://github.com/FahadAlAlawi/Basalt-RTX40/releases/tag/Basalt-RTX40-v0.3.20",
            "published_at": "2026-12-28T05:33:01Z",
        },
    }

    def fake_fetcher(repo: str, kind: str) -> dict[str, Any] | None:
        calls.append((repo, kind))
        return remote_map.get(repo)

    cache_file = tmp_path / "runtime_updates_cache.json"
    t0 = 1_800_000_000.0

    # 1. First check fetches all 3 installed runtimes.
    res1 = ru.check_runtime_updates(cache_path=cache_file, now=t0, fetcher=fake_fetcher)
    assert res1.from_cache is False
    assert len(calls) == 3
    assert [u.id for u in res1.updates] == ["llama.cpp", "basalt"]
    by_id = {r.id: r for r in res1.runtimes}
    assert by_id["llama.cpp"].installed_version == "b13799"
    assert by_id["strata"].installed_version == "v0.2.45"
    assert by_id["strata"].update_available is False
    assert by_id["basalt"].name == "Basalt-RTX40"
    assert by_id["basalt"].installed_version == "v0.3.19"

    # 2. Second check 12 hours later uses cache (ZERO network calls).
    res2 = ru.check_runtime_updates(cache_path=cache_file, now=t0 + 12 * 3600, fetcher=fake_fetcher)
    assert res2.from_cache is True
    assert len(calls) == 3
    assert [u.id for u in res2.updates] == ["llama.cpp", "basalt"]

    # 3. User manually upgrades Basalt to v0.3.20 locally -> notice disappears immediately even within 24h!
    upgraded = _make_fake_runtimes(tmp_path / "upgraded", llama_build=13801, strata_ver="0.2.45", basalt_ver="0.3.20", basalt_rtx40=True)
    monkeypatch.setenv("PRISM_LLAMA_SERVER", str(upgraded["llama_bin"]))
    monkeypatch.setenv("PRISM_BASALT_RUNTIME_DIR", str(upgraded["basalt_base"]))
    res3 = ru.check_runtime_updates(cache_path=cache_file, now=t0 + 13 * 3600, fetcher=fake_fetcher)
    assert res3.from_cache is True
    assert len(calls) == 3
    assert res3.updates == []

    # 4. After 24 hours, checker queries upstream again and spots Strata v0.2.46.
    remote_map["Niko1221/Strata"]["latest_version"] = "v0.2.46"
    res4 = ru.check_runtime_updates(cache_path=cache_file, now=t0 + 86_401.0, fetcher=fake_fetcher)
    assert res4.from_cache is False
    assert len(calls) == 6
    assert [u.id for u in res4.updates] == ["strata"]
    assert res4.updates[0].latest_version == "v0.2.46"


def test_offline_failure_is_graceful_and_upstream_basalt_is_detected(tmp_path: Path, monkeypatch):
    paths = _make_fake_runtimes(tmp_path, llama_build=13799, strata_ver="0.2.45", basalt_ver="0.11.0", basalt_rtx40=False)
    monkeypatch.setenv("PRISM_LLAMA_SERVER", str(paths["llama_bin"]))
    monkeypatch.setenv("PRISM_STRATA_RUNTIME_DIR", str(paths["strata_root"]))
    monkeypatch.setenv("PRISM_BASALT_RUNTIME_DIR", str(paths["basalt_base"]))

    cache_file = tmp_path / "offline_cache.json"
    t0 = 1_800_100_000.0
    attempts = 0

    def offline_fetcher(repo: str, kind: str) -> None:
        nonlocal attempts
        attempts += 1
        return None

    res = ru.check_runtime_updates(cache_path=cache_file, now=t0, fetcher=offline_fetcher)
    assert res.updates == []
    assert attempts == 3
    by_id = {r.id: r for r in res.runtimes}
    assert by_id["basalt"].name == "Basalt"
    assert by_id["basalt"].repo == "jesdga95/basalt"

    # Immediate retry within offline backoff does not hammer network.
    res_again = ru.check_runtime_updates(cache_path=cache_file, now=t0 + 60.0, fetcher=offline_fetcher)
    assert res_again.updates == []
    assert attempts == 3


def test_runtimes_updates_route_mounted_with_auth(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(
        "prism_core.routes.check_runtime_updates",
        lambda force=False: ru.RuntimeUpdatesResponse(
            checked_at=1_800_000_000.0,
            next_check_at=1_800_086_400.0,
            from_cache=not force,
            runtimes=[
                ru.RuntimeUpdateItem(
                    id="llama.cpp",
                    name="llama.cpp",
                    repo="ggml-org/llama.cpp",
                    installed=True,
                    installed_version="b13799",
                    latest_version="b13801",
                    update_available=True,
                    release_url="https://github.com/ggml-org/llama.cpp/releases/tag/b13801",
                )
            ],
            updates=[
                ru.RuntimeUpdateItem(
                    id="llama.cpp",
                    name="llama.cpp",
                    repo="ggml-org/llama.cpp",
                    installed=True,
                    installed_version="b13799",
                    latest_version="b13801",
                    update_available=True,
                    release_url="https://github.com/ggml-org/llama.cpp/releases/tag/b13801",
                )
            ],
        ),
    )

    app = create_app(db_path=tmp_path / "memory.sqlite3", api_token="test-tok")
    with TestClient(app) as client:
        unauth = client.get("/v1/runtimes/updates")
        assert unauth.status_code == 401
        ok = client.get("/v1/runtimes/updates", headers={"Authorization": "Bearer test-tok"})
        assert ok.status_code == 200
        body = ok.json()
        assert body["interval_seconds"] == 86_400
        assert len(body["updates"]) == 1
        assert body["updates"][0]["latest_version"] == "b13801"
