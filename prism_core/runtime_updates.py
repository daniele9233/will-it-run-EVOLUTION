"""Lightweight 24-hour update checker for local inference runtimes (llama.cpp, Strata, Basalt).

Strictly read-only: checks GitHub Releases at most once every 24 hours and reports
whether an installed local engine has a newer release available. Never downloads
or modifies any runtime binary automatically.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, Field

from .catalog import _strata_nemochonk_roots, _version_sort_key
from .paths import prism_local_dir

CHECK_INTERVAL_SECONDS = 86_400  # 24 hours
OFFLINE_RETRY_SECONDS = 3_600  # 1 hour backoff if all remote requests fail
_HTTP_TIMEOUT_S = 5.0
_USER_AGENT = "KikkoderisoPrism-RuntimeUpdateCheck/1.0"

_LLAMA_REPO = "ggml-org/llama.cpp"
_STRATA_REPO = "Niko1221/Strata"
_BASALT_RTX40_REPO = "FahadAlAlawi/Basalt-RTX40"
_BASALT_UPSTREAM_REPO = "jesdga95/basalt"

_BUILD_TAG_RE = re.compile(r"^b(\d+)$", re.I)
_LLAMA_VER_BUILD_RE = re.compile(r"\bbuild\s+(\d{4,})\b", re.I)
_LLAMA_VER_NUM_RE = re.compile(r"\bversion:\s*(\d{4,})\b", re.I)
_LLAMA_DIR_BUILD_RE = re.compile(r"(?:^|[-_/\\])b(\d{4,})(?:$|[-_/\\])", re.I)
_SEMVER_RE = re.compile(r"v?(\d+\.\d+(?:\.\d+)*)", re.I)
_PYPROJECT_VER_RE = re.compile(r'^\s*version\s*=\s*["\']([^"\']+)["\']', re.M)

_LOCK = threading.Lock()


class RuntimeUpdateItem(BaseModel):
    id: str
    name: str
    repo: str
    installed: bool = False
    installed_version: str | None = None
    latest_version: str | None = None
    update_available: bool = False
    release_url: str | None = None
    published_at: str | None = None


class RuntimeUpdatesResponse(BaseModel):
    checked_at: float | None = None
    next_check_at: float | None = None
    interval_seconds: int = CHECK_INTERVAL_SECONDS
    from_cache: bool = False
    runtimes: list[RuntimeUpdateItem] = Field(default_factory=list)
    updates: list[RuntimeUpdateItem] = Field(default_factory=list)


def parse_build_number(version: str | None) -> int | None:
    if not version:
        return None
    m = _BUILD_TAG_RE.match(version.strip())
    if m:
        return int(m.group(1))
    m = _LLAMA_VER_BUILD_RE.search(version)
    if m:
        return int(m.group(1))
    m = _LLAMA_DIR_BUILD_RE.search(version)
    if m:
        return int(m.group(1))
    return None


def parse_semver_tuple(version: str | None) -> tuple[int, ...] | None:
    if not version:
        return None
    m = _SEMVER_RE.search(version.strip())
    if not m:
        return None
    parts = [int(p) for p in m.group(1).split(".")]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def is_newer_version(installed: str | None, latest: str | None, *, kind: str) -> bool:
    if not installed or not latest:
        return False
    if kind == "llama_build":
        inst_n = parse_build_number(installed)
        lat_n = parse_build_number(latest)
        return inst_n is not None and lat_n is not None and lat_n > inst_n
    inst_v = parse_semver_tuple(installed)
    lat_v = parse_semver_tuple(latest)
    return inst_v is not None and lat_v is not None and lat_v > inst_v


def _find_llama_server() -> Path | None:
    exe = "llama-server.exe" if os.name == "nt" else "llama-server"
    for env_key in ("PRISM_LLAMA_SERVER", "PRISM_ACTIVE_LLAMA_SERVER"):
        raw = os.environ.get(env_key)
        if raw:
            p = Path(raw).expanduser()
            return p if p.is_file() else None

    candidates: list[Path] = []
    res_dir = os.environ.get("PRISM_RESOURCE_DIR")
    if res_dir:
        candidates.append(Path(res_dir) / "runtime" / exe)
    candidates.append(prism_local_dir() / "runtime" / exe)

    if os.name == "nt":
        base = Path(r"D:\Models\llama.cpp")
        if base.is_dir():
            try:
                dirs = [d for d in base.iterdir() if d.is_dir() and (d / exe).is_file()]
            except OSError:
                dirs = []
            dirs.sort(key=lambda d: (parse_build_number(d.name) or 0, d.name.lower()), reverse=True)
            for d in dirs:
                candidates.append(d / exe)

    for cand in candidates:
        if cand.is_file():
            return cand

    which = shutil.which("llama-server")
    return Path(which) if which else None


def _parse_llama_version_output(text: str) -> str | None:
    for pattern in (_LLAMA_VER_BUILD_RE, _LLAMA_VER_NUM_RE, _LLAMA_DIR_BUILD_RE):
        m = pattern.search(text)
        if m:
            return f"b{int(m.group(1))}"
    return None


def detect_installed_llama() -> tuple[bool, str | None]:
    server = _find_llama_server()
    if server is None:
        return False, None
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "timeout": 4,
        "check": False,
    }
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        proc = subprocess.run([str(server), "--version"], **kwargs)
        combined = f"{proc.stdout or ''}\n{proc.stderr or ''}"
        ver = _parse_llama_version_output(combined)
        if ver:
            return True, ver
    except (OSError, subprocess.SubprocessError):
        pass

    fallback = parse_build_number(server.parent.name)
    return True, (f"b{fallback}" if fallback is not None else None)


def _pick_latest_dir(parent: Path, prefix: str, predicate: Any) -> Path | None:
    if not parent.is_dir():
        return None
    low_prefix = prefix.lower()
    matches: list[Path] = []
    try:
        for child in parent.iterdir():
            if child.is_dir() and child.name.lower().startswith(low_prefix) and predicate(child):
                matches.append(child)
    except OSError:
        return None
    if not matches:
        return None
    matches.sort(key=lambda d: _version_sort_key(d.name), reverse=True)
    return matches[0]


def detect_installed_strata() -> tuple[bool, str | None]:
    exe = "strata-nemochonk.exe" if os.name == "nt" else "strata-nemochonk"
    for root in _strata_nemochonk_roots():
        if not root.is_dir():
            continue
        ctrl = _pick_latest_dir(root, "control-", lambda d: (d / "serve" / "server.py").is_file())
        eng = _pick_latest_dir(root, "nemochonk-", lambda d: (d / exe).is_file())
        if not ctrl or not eng:
            continue
        m = _SEMVER_RE.search(root.name)
        if m:
            return True, f"v{m.group(1)}"
        ver_file = ctrl / "VERSION"
        if ver_file.is_file():
            try:
                raw = ver_file.read_text(encoding="utf-8", errors="ignore").strip()
                m2 = _SEMVER_RE.search(raw)
                if m2:
                    return True, f"v{m2.group(1)}"
            except OSError:
                pass
        return True, None
    return False, None


def _basalt_candidate_bases() -> list[Path]:
    env_dir = os.environ.get("PRISM_BASALT_RUNTIME_DIR")
    if env_dir:
        return [Path(env_dir).expanduser()]
    bases: list[Path] = []
    if os.name == "nt":
        for raw in (
            r"D:\Models-Runtime\Basalt-RTX40",
            r"C:\Models-Runtime\Basalt-RTX40",
            r"D:\Models-Runtime\Basalt",
            r"C:\Models-Runtime\Basalt",
        ):
            bases.append(Path(raw))
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            la = Path(local_app)
            bases.extend([la / "Basalt-RTX40", la / "Basalt"])
    else:
        home = Path.home()
        for parent in (home / "Models-Runtime", home / ".local" / "share", home / "Library" / "Application Support"):
            bases.extend([parent / "Basalt-RTX40", parent / "Basalt"])
    return bases


def detect_installed_basalt() -> tuple[bool, str | None, str, str]:
    """Return `(installed, version, display_name, github_repo)` for Basalt / Basalt-RTX40."""
    exe = "basalt.exe" if os.name == "nt" else "basalt"

    def _is_valid_basalt_root(path: Path) -> bool:
        return (path / "bin" / exe).is_file() and (path / "serve" / "server.py").is_file()

    found_root: Path | None = None
    for base in _basalt_candidate_bases():
        if not base.is_dir():
            continue
        if _is_valid_basalt_root(base):
            found_root = base
            break
        sub = _pick_latest_dir(base, "basalt-rtx40-", _is_valid_basalt_root) or _pick_latest_dir(
            base, "basalt-", _is_valid_basalt_root
        )
        if sub is not None:
            found_root = sub
            break

    if found_root is None:
        return False, None, "Basalt", _BASALT_RTX40_REPO

    is_rtx40 = "rtx40" in str(found_root).lower()
    display_name = "Basalt-RTX40" if is_rtx40 else "Basalt"
    repo = _BASALT_RTX40_REPO if is_rtx40 else _BASALT_UPSTREAM_REPO

    m = _SEMVER_RE.search(found_root.name)
    if m:
        return True, f"v{m.group(1)}", display_name, repo

    for candidate_file, pattern in (
        (found_root / "VERSION", _SEMVER_RE),
        (found_root / "pyproject.toml", _PYPROJECT_VER_RE),
    ):
        if candidate_file.is_file():
            try:
                raw = candidate_file.read_text(encoding="utf-8", errors="ignore")
                match = pattern.search(raw)
                if match:
                    ver_match = _SEMVER_RE.search(match.group(1))
                    if ver_match:
                        return True, f"v{ver_match.group(1)}", display_name, repo
            except OSError:
                pass
    return True, None, display_name, repo


def _llama_files_ready(release: dict[str, Any]) -> bool:
    """A build is tagged before its files are uploaded: without this computer's files it cannot be installed yet."""
    assets = release.get("assets")
    if not isinstance(assets, list):
        return True
    names = [str(asset.get("name") or "") for asset in assets if isinstance(asset, dict)]
    wanted = {"win32": ("-bin-win-cuda-", "-bin-win-vulkan-"), "darwin": ("-bin-macos-",)}.get(sys.platform, ("-bin-ubuntu-",))
    return all(any(name.startswith("llama-b") and part in name for name in names) for part in wanted)


def _parse_github_releases(repo: str, payload: Any, *, kind: str) -> dict[str, str | None] | None:
    if not isinstance(payload, list):
        return None
    best_key: Any = None
    best_entry: dict[str, str | None] | None = None

    for rel in payload:
        if not isinstance(rel, dict) or rel.get("draft"):
            continue
        tag = str(rel.get("tag_name") or "").strip()
        name = str(rel.get("name") or "").strip()
        html_url = str(rel.get("html_url") or f"https://github.com/{repo}/releases").strip()
        published_at = str(rel.get("published_at") or "").strip() or None

        if kind == "llama_build":
            m = _BUILD_TAG_RE.match(tag)
            if not m or not _llama_files_ready(rel):
                continue
            build_num = int(m.group(1))
            if best_key is None or build_num > best_key:
                best_key = build_num
                best_entry = {
                    "latest_version": f"b{build_num}",
                    "release_url": html_url,
                    "published_at": published_at,
                }
        else:
            if rel.get("prerelease"):
                continue
            m = _SEMVER_RE.search(tag) or _SEMVER_RE.search(name)
            if not m:
                continue
            ver_tuple = parse_semver_tuple(m.group(1))
            if ver_tuple is None:
                continue
            if best_key is None or ver_tuple > best_key:
                best_key = ver_tuple
                best_entry = {
                    "latest_version": f"v{m.group(1)}",
                    "release_url": html_url,
                    "published_at": published_at,
                }
    return best_entry


def _fetch_github_latest(client: httpx.Client, repo: str, *, kind: str) -> dict[str, str | None] | None:
    per_page = 15 if kind == "llama_build" else 10
    url = f"https://api.github.com/repos/{repo}/releases?per_page={per_page}"
    try:
        resp = client.get(url)
        if resp.status_code != 200:
            return None
        return _parse_github_releases(repo, resp.json(), kind=kind)
    except (httpx.HTTPError, ValueError, OSError):
        return None


def _default_cache_path() -> Path:
    return prism_local_dir() / "runtime_updates_cache.json"


def _load_cache(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"checked_at": 0.0, "last_attempt_at": 0.0, "repos": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            repos = data.get("repos")
            return {
                "checked_at": float(data.get("checked_at") or 0.0),
                "last_attempt_at": float(data.get("last_attempt_at") or 0.0),
                "repos": repos if isinstance(repos, dict) else {},
            }
    except (OSError, ValueError, TypeError):
        pass
    return {"checked_at": 0.0, "last_attempt_at": 0.0, "repos": {}}


def _save_cache(path: Path, data: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def check_runtime_updates(
    *,
    force: bool = False,
    cache_path: Path | None = None,
    now: float | None = None,
    fetcher: Any | None = None,
) -> RuntimeUpdatesResponse:
    """Check once every 24h whether installed llama.cpp, Strata, or Basalt have newer releases."""
    current_ts = time.time() if now is None else float(now)
    cpath = cache_path or _default_cache_path()

    llama_ok, llama_ver = detect_installed_llama()
    strata_ok, strata_ver = detect_installed_strata()
    basalt_ok, basalt_ver, basalt_name, basalt_repo = detect_installed_basalt()

    specs = [
        ("llama.cpp", "llama.cpp", _LLAMA_REPO, "llama_build", llama_ok, llama_ver),
        ("strata", "Strata", _STRATA_REPO, "semver", strata_ok, strata_ver),
        ("basalt", basalt_name, basalt_repo, "semver", basalt_ok, basalt_ver),
    ]
    needed = [(repo, kind) for _, _, repo, kind, installed, _ in specs if installed]

    with _LOCK:
        cache = _load_cache(cpath)
        repos_cache: dict[str, Any] = dict(cache.get("repos") or {})
        checked_at = float(cache.get("checked_at") or 0.0)
        last_attempt_at = float(cache.get("last_attempt_at") or 0.0)

        all_cached = all(repo in repos_cache for repo, _ in needed)
        cache_fresh = checked_at > 0.0 and (current_ts - checked_at) < CHECK_INTERVAL_SECONDS and all_cached
        recent_failed_attempt = (
            checked_at <= 0.0 and last_attempt_at > 0.0 and (current_ts - last_attempt_at) < OFFLINE_RETRY_SECONDS
        )

        from_cache = True
        if needed and (force or (not cache_fresh and not recent_failed_attempt)):
            from_cache = False
            any_success = False
            if fetcher is not None:
                for repo, kind in needed:
                    fetched = fetcher(repo, kind)
                    if isinstance(fetched, dict) and fetched.get("latest_version"):
                        repos_cache[repo] = fetched
                        any_success = True
            else:
                headers = {
                    "User-Agent": _USER_AGENT,
                    "Accept": "application/vnd.github+json",
                }
                try:
                    with httpx.Client(timeout=_HTTP_TIMEOUT_S, follow_redirects=True, headers=headers) as client:
                        for repo, kind in needed:
                            fetched = _fetch_github_latest(client, repo, kind=kind)
                            if fetched and fetched.get("latest_version"):
                                repos_cache[repo] = fetched
                                any_success = True
                except (httpx.HTTPError, OSError):
                    pass

            last_attempt_at = current_ts
            if any_success:
                checked_at = current_ts
            _save_cache(
                cpath,
                {
                    "checked_at": checked_at,
                    "last_attempt_at": last_attempt_at,
                    "repos": repos_cache,
                },
            )

    items: list[RuntimeUpdateItem] = []
    for runtime_id, name, repo, kind, installed, installed_ver in specs:
        remote = repos_cache.get(repo) if isinstance(repos_cache.get(repo), dict) else None
        latest_ver = str(remote.get("latest_version")) if remote and remote.get("latest_version") else None
        release_url = str(remote.get("release_url")) if remote and remote.get("release_url") else None
        published_at = str(remote.get("published_at")) if remote and remote.get("published_at") else None
        has_update = installed and is_newer_version(installed_ver, latest_ver, kind=kind)
        items.append(
            RuntimeUpdateItem(
                id=runtime_id,
                name=name,
                repo=repo,
                installed=installed,
                installed_version=installed_ver,
                latest_version=latest_ver,
                update_available=has_update,
                release_url=release_url,
                published_at=published_at,
            )
        )

    updates = [item for item in items if item.update_available]
    return RuntimeUpdatesResponse(
        checked_at=checked_at if checked_at > 0 else None,
        next_check_at=(checked_at + CHECK_INTERVAL_SECONDS) if checked_at > 0 else None,
        interval_seconds=CHECK_INTERVAL_SECONDS,
        from_cache=from_cache,
        runtimes=items,
        updates=updates,
    )
