"""Guides of a project (Agent Skills, `SKILL.md`): finding them, telling the model what each is for, opening one, importing them.

The prompt holds only names and descriptions: the model opens the guide it needs with `use_skill`.
A guide that the person names is there from the start.
"""

from __future__ import annotations

import io
import os
import re
import stat
import threading
import zipfile
from collections.abc import Iterator
from itertools import islice
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel

_CONTAINERS = (".agents/skills", ".claude/skills", ".codex/skills", ".skills", "skills")
_SKIP = {"assets", "build", "dist", "node_modules", "public", "references", "scripts", "vendor", "target", ".git"}
_GENERIC = {"agent", "claude", "codex", "skill", "skills", "graphics", "motion", "video"}
LIST_CHARS = 4_000
GUIDE_CHARS = 12_000
_MAX_GUIDES = 256
_MAX_PROMPT = 10_000
_MAX_ARCHIVE = 24 * 1024 * 1024
_MAX_GUIDE = 128 * 1024
_IMPORT_LOCK = threading.Lock()


class WorkspaceSkillInfo(BaseModel):
    name: str
    path: str
    description: str = ""
    matched: bool = False


def _words(value: str) -> str:
    return " ".join(re.findall(r"\w+", value.casefold().replace("_", " ")))


def _inside(path: Path, root: Path) -> bool:
    try:
        return path.resolve().is_relative_to(root.resolve())
    except (OSError, RuntimeError):
        return False


def _io_path(path: Path) -> Path:
    if os.name != "nt":
        return path
    value = str(path)
    if value.startswith("\\\\?\\"):
        return path
    if value.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + value[2:])
    return Path("\\\\?\\" + value)


def _directories(path: Path, root: Path) -> Iterator[Path]:
    if not _inside(path, root) or not path.is_dir():
        return
    try:
        for child in islice(path.iterdir(), _MAX_GUIDES):
            if not child.name.startswith(".") and child.name.casefold() not in _SKIP and child.is_dir() and _inside(child, root):
                yield child
    except OSError:
        return


def _candidates(root: Path) -> Iterator[Path]:
    yield root / "SKILL.md"
    for folder in (root, *_directories(root, root)):
        if folder != root:
            yield folder / "SKILL.md"
        for rel in _CONTAINERS:
            for pack in _directories(folder / rel, root):
                yield pack / "SKILL.md"
                for guide in _directories(pack, root):
                    yield guide / "SKILL.md"
        if folder != root:
            for guide in _directories(folder, root):
                yield guide / "SKILL.md"


def _field(header: str, key: str) -> str:
    """A field of the heading, also when its text goes on over more lines."""
    found = re.search(rf"^{key}:[ \t]*(.*(?:\n[ \t]+.*)*)", header, re.MULTILINE)
    return " ".join(re.sub(r"^[>|][+-]?\d?[ \t]*\n", "", found[1]).split()).strip("\"'") if found else ""


def _guides(root: Path) -> Iterator[tuple[WorkspaceSkillInfo, str]]:
    """Every guide of the project with its text, heading included."""
    seen: set[Path] = set()
    for path in _candidates(root):
        if path in seen or not _inside(path, root) or not path.is_file():
            continue
        seen.add(path)
        try:
            content = path.read_text(encoding="utf-8-sig", errors="replace")[:_MAX_GUIDE].strip()
        except OSError:
            continue
        header = content.split("\n---", 1)[0] if content.startswith("---\n") else ""
        yield WorkspaceSkillInfo(name=_field(header, "name")[:100] or path.parent.name, path=path.relative_to(root).as_posix(), description=_field(header, "description")), content
        if len(seen) >= _MAX_GUIDES:
            return


def _named(query: str, guide: WorkspaceSkillInfo) -> bool:
    """The person wrote the name of the guide."""
    names = {_words(guide.name), _words(PurePosixPath(guide.path).parent.name)}
    return any(name and name not in _GENERIC and f" {name} " in query for name in names)


def _listing(guides: list[WorkspaceSkillInfo]) -> str:
    """One line for each guide. When they are many their descriptions get shorter, but no guide disappears."""
    room = max(0, (LIST_CHARS - sum(len(guide.name) + 5 for guide in guides)) // len(guides))
    rows = []
    for guide in guides:
        text = guide.description if len(guide.description) <= room else guide.description[: max(0, room - 1)].rstrip() + "…"
        rows.append(f"- {guide.name}" + (f": {text}" if room > 20 and text else ""))
    return (
        "[WORKSPACE_SKILLS]\nGuide di questo progetto. Se la richiesta rientra in ciò che una descrive, prima di lavorare aprila con use_skill e seguila.\n"
        + "\n".join(rows) + "\n[/WORKSPACE_SKILLS]"
    )


def discover_workspace_skills(workspace: Path, request: str = "") -> dict[str, Any]:
    """The guides of the project: their list for the prompt, and the text of the ones the person names."""
    empty = {"skills": [], "matched_count": 0, "listing": "", "named": "", "prompt_block": ""}
    if not workspace.is_dir():
        return empty
    query = f" {_words(re.sub(r'https?://\S+', '', request))} "
    found = list(_guides(_io_path(workspace.resolve())))
    if not found:
        return empty
    sections: list[str] = []
    remaining, used, matched = _MAX_PROMPT, set(), 0
    for guide, content in found:
        guide.matched = _named(query, guide)
        if not guide.matched:
            continue
        matched += 1
        heading = f"### {guide.name} ({guide.path})\n"
        limit = min(remaining - len(heading) - 60, 7000)
        if guide.name.casefold() in used or limit < 500:
            continue
        used.add(guide.name.casefold())
        sections.append(heading + content[:limit] + ("\n[Guida troncata: aprila con use_skill]" if len(content) > limit else ""))
        remaining -= len(sections[-1]) + 2
    listing = _listing([guide for guide, _ in found])
    named = "[WORKSPACE_SKILL_GUIDES]\n" + "\n\n".join(sections) + "\n[/WORKSPACE_SKILL_GUIDES]" if sections else ""
    return {
        "skills": [guide.model_dump() for guide, _ in found], "matched_count": matched,
        "listing": listing, "named": named, "prompt_block": "\n\n".join(filter(None, (listing, named))),
    }


def read_guide(workspace: Path, name: str) -> str:
    """The text of a guide for the model, and the files that come with it."""
    root, wanted = _io_path(workspace.resolve()), _words(name)
    found = list(_guides(root))
    match = next((item for item in found if wanted and wanted in (_words(item[0].name), _words(PurePosixPath(item[0].path).parent.name))), None)
    if match is None:
        raise ValueError(f"Non c'è una guida con questo nome. Ci sono: {', '.join(guide.name for guide, _ in found)[:1500] or 'nessuna'}.")
    guide, content = match
    body = content.split("\n---", 1)[1].lstrip("-").strip() if content.startswith("---\n") and "\n---" in content else content
    text = f"[Guida «{guide.name}», {guide.path}]\n{body[:GUIDE_CHARS]}"
    if len(body) > GUIDE_CHARS:
        text += f"\n[Continua: read_file {guide.path} con offset={len(content) - len(body) + GUIDE_CHARS}]"
    folder = (root / guide.path).parent
    others = [] if folder == root else sorted(
        path.relative_to(root).as_posix() for path in islice(folder.rglob("*"), 400) if path.is_file() and path.name != "SKILL.md" and _inside(path, root)
    )
    if others:
        text += "\n[Altri file della guida, da aprire con read_file solo se servono: " + ", ".join(others[:25]) + (f" e altri {len(others) - 25}" if len(others) > 25 else "") + "]"
    return text


def _github_slug(url: str) -> tuple[str, str]:
    parsed = urlsplit(url.strip())
    parts = parsed.path.rstrip("/").removesuffix(".git").split("/")
    if (
        parsed.scheme != "https" or parsed.netloc.lower() != "github.com"
        or parsed.query or parsed.fragment or len(parts) != 3 or parts[0]
        or any(not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,99}", part) for part in parts[1:])
    ):
        raise ValueError("Usa un URL HTTPS di un repository pubblico GitHub.")
    return parts[1], parts[2]


def _read_archive(owner: str, repo: str) -> tuple[bytes, str]:
    with httpx.Client(timeout=35, headers={"User-Agent": "Prism-Workspace-Skills"}) as client:
        metadata = client.get(f"https://api.github.com/repos/{owner}/{repo}/commits/HEAD")
        metadata.raise_for_status()
        revision = metadata.json().get("sha", "")
        if not re.fullmatch(r"[a-f0-9]{40}", revision):
            raise ValueError("GitHub non ha restituito un commit valido.")
        data = bytearray()
        with client.stream("GET", f"https://codeload.github.com/{owner}/{repo}/zip/{revision}") as response:
            response.raise_for_status()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data) > _MAX_ARCHIVE:
                    raise ValueError("Il pacchetto di skill supera 24 MiB.")
    return bytes(data), revision


def _store_document(root: Path, destination: Path, contents: bytes) -> None:
    if not _inside(destination, root):
        raise ValueError("Un documento della skill è fuori dal workspace.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with destination.open("xb") as file:
            file.write(contents)
    except FileExistsError:
        pass


def import_github_skills(workspace: Path, url: str) -> dict[str, Any]:
    owner, repo = _github_slug(url)
    if not workspace.is_absolute() or not workspace.is_dir():
        raise ValueError("Seleziona un workspace locale.")
    root = _io_path(workspace.resolve())
    parent = root / ".agents" / "skills"
    target = parent / f"{owner.lower()}--{repo.lower()}"
    receipt = target / "SOURCE.txt"
    origin = f"https://github.com/{owner}/{repo}/tree/"
    if not _inside(target, root) or not _inside(receipt, root):
        raise ValueError("La destinazione delle skill è fuori dal workspace.")
    with _IMPORT_LOCK:
        if receipt.is_file() and receipt.read_text(encoding="utf-8").strip().casefold().startswith(origin.casefold()):
            return {"repository": f"{owner}/{repo}", "path": str(target), "count": len(list(target.glob("*/SKILL.md")))}
        data, revision = _read_archive(owner, repo)
        names: set[str] = set()
        folders: dict[PurePosixPath, Path] = {}
        documents: dict[Path, bytes] = {}
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for member in sorted(archive.infolist(), key=lambda entry: (entry.filename.count("/"), entry.filename)):
                path = PurePosixPath(member.filename)
                if (
                    path.name != "SKILL.md" or path.is_absolute() or ".." in path.parts
                    or len(path.parts) < 2 or stat.S_ISLNK(member.external_attr >> 16)
                    or member.file_size > _MAX_GUIDE
                ):
                    continue
                name = re.sub(r"[^a-z0-9_-]", "-", path.parent.name.lower()).strip("-")[:70] or "guide"
                if name in names:
                    name += f"-{len(names) + 1}"
                contents = archive.read(member)
                if not contents.strip():
                    continue
                contents.decode("utf-8-sig")
                folder = target / name
                documents[folder / "SKILL.md"] = contents
                names.add(name)
                folders[path.parent] = folder
                if len(names) >= _MAX_GUIDES:
                    break
            if not names:
                raise ValueError("Non ho trovato guide SKILL.md nel repository.")

            reference_bytes = 0
            for member in archive.infolist():
                path = PurePosixPath(member.filename)
                folder = folders.get(path.parent.parent)
                if (
                    folder is None or path.parent.name != "references" or path.suffix.casefold() != ".md"
                    or not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*\.md", path.name)
                    or stat.S_ISLNK(member.external_attr >> 16) or member.file_size > _MAX_GUIDE
                    or reference_bytes + member.file_size > _MAX_ARCHIVE
                ):
                    continue
                documents[folder / "references" / path.name] = archive.read(member)
                reference_bytes += member.file_size
            for filename in ("LICENSE", "NOTICE"):
                notice = next((entry for entry in archive.infolist()
                               if entry.filename.count("/") == 1 and PurePosixPath(entry.filename).name == filename
                               and entry.file_size <= _MAX_GUIDE and not stat.S_ISLNK(entry.external_attr >> 16)), None)
                if notice:
                    documents[target / filename] = archive.read(notice)
        for destination, contents in documents.items():
            _store_document(root, destination, contents)
        _store_document(root, receipt, (origin + revision + "\n").encode())
    return {"repository": f"{owner}/{repo}", "path": str(target), "count": len(names), "revision": revision}
