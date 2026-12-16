"""Workspace `SKILL.md` Auto-Discovery & Curated ECC Guide Installer (zero LM Studio).

1. Automatically discovers Agent Skills (`SKILL.md`) inside the active workspace
   (`.agents/skills`, `.claude/skills`, `.codex/skills`, `.skills`, `skills`, root) and
   selects only guides relevant to the user's current request (strictly confined inside root).
2. Curated ECC Guide catalog (`affaan-m/ECC` pinned commit, MIT) with safe `git archive`
   download, path-traversal/symlink guards, Italian descriptions, and prompt injection builder.
"""

from __future__ import annotations

import io
import re
import stat
import subprocess
import threading
import zipfile
from collections.abc import Iterator
from itertools import islice
from pathlib import Path, PurePosixPath
from typing import Any

from pydantic import BaseModel, Field

from .paths import prism_local_dir

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_CONTAINERS = (".agents/skills", ".claude/skills", ".codex/skills", ".skills", "skills")
_SKIP = {"assets", "build", "dist", "node_modules", "public", "references", "scripts", "vendor", "target", ".git"}
_GENERIC = {"agent", "claude", "codex", "skill", "skills", "graphics", "motion", "video"}
_MAX_GUIDES = 64
_MAX_PROMPT = 10_000
_NAME_RE = re.compile(r"^name:[ \t]*([^\n]+)", re.MULTILINE)
_DESC_RE = re.compile(r"^description:[ \t]*([^\n]+)", re.MULTILINE)

ECC_REPOSITORY = "https://github.com/affaan-m/ECC"
ECC_REVISION = "4adeee6732a12d1540f49a4d50a38ce8c97f9a53"
_GUIDE_BYTES = 192_000
_TEXT_SUFFIXES = {".md", ".txt", ".json", ".yaml", ".yml", ".toml"}
_ECC_LOCK = threading.Lock()

# (id, category, name_en, name_it, repo_path, desc_it)
ECC_ITEMS: tuple[tuple[str, str, str, str, str, str], ...] = (
    ("coding-standards", "core", "Coding Standards", "Standard di Codice", "skills/coding-standards/SKILL.md", "Convenzioni pulite, naming, leggibilita, immutabilita e code review."),
    ("tdd-workflow", "workflow", "TDD Workflow", "Workflow TDD", "skills/tdd-workflow/SKILL.md", "Sviluppo guidato dai test: prima test rosso, poi implementazione minima verde."),
    ("verification-loop", "workflow", "Verification Loop", "Ciclo di Verifica", "skills/verification-loop/SKILL.md", "Verifica in 6 fasi: build, typecheck, lint, test, sicurezza e diff review."),
    ("blueprint", "workflow", "Blueprint", "Piano Architetturale", "skills/blueprint/SKILL.md", "Trasforma un obiettivo complesso in un piano a step con dipendenze chiare."),
    ("strategic-compact", "core", "Strategic Compact", "Compattazione Strategica", "skills/strategic-compact/SKILL.md", "Compatta il contesto ai confini di fase senza perdere stato critico."),
    ("agentic-engineering", "ai-agent", "Agentic Engineering", "Ingegneria Agente", "skills/agentic-engineering/SKILL.md", "Decomposizione eval-first, routing e orchestrazione di agenti AI."),
    ("prompt-optimizer", "ai-agent", "Prompt Optimizer", "Ottimizzatore Prompt", "skills/prompt-optimizer/SKILL.md", "Analizza e migliora bozze di prompt rilevando ambiguita e contesto mancante."),
    ("security-review", "security", "Security Review", "Audit Sicurezza", "skills/security-review/SKILL.md", "Checklist OWASP per auth, validazione input, segreti, endpoint e comandi."),
    ("frontend-patterns", "frontend", "Frontend Patterns", "Pattern Frontend React", "skills/frontend-patterns/SKILL.md", "Architettura React/TypeScript, state management, accessibilita e performance."),
    ("backend-patterns", "backend", "Backend Patterns", "Pattern Backend", "skills/backend-patterns/SKILL.md", "Design API resilienti, database, caching e separazione dei layer."),
    ("api-design", "backend", "API Design", "Design API REST", "skills/api-design/SKILL.md", "Contratti REST, paginazione, codici errore, versioning e idempotenza."),
    ("postgres-patterns", "backend", "Postgres Patterns", "Pattern PostgreSQL", "skills/postgres-patterns/SKILL.md", "Indici, query plan, migrazioni zero-downtime e tuning PostgreSQL."),
    ("database-migrations", "workflow", "Database Migrations", "Migrazioni Database", "skills/database-migrations/SKILL.md", "Migrazioni forward-only sicure, expand-contract e backfill."),
    ("python-patterns", "python", "Python Patterns", "Pattern Python", "skills/python-patterns/SKILL.md", "Python moderno tipizzato, idiomi puliti, asyncio e gestione errori."),
    ("python-testing", "python", "Python Testing", "Testing Python (pytest)", "skills/python-testing/SKILL.md", "Strategie pytest, fixture, mock puliti e test di integrazione."),
    ("docker-patterns", "workflow", "Docker Patterns", "Pattern Docker", "skills/docker-patterns/SKILL.md", "Dockerfile multi-stage sicuri, Compose locale e volumi persistenti."),
    ("deep-research", "research", "Deep Research", "Ricerca Approfondita", "skills/deep-research/SKILL.md", "Scomposizione in sotto-domande, sintesi strutturata con fonti verificate."),
    ("search-first", "research", "Search First", "Ricerca Prima del Codice", "skills/search-first/SKILL.md", "Verifica librerie e codice gia esistente nel repo prima di reinventare."),
    ("iterative-retrieval", "research", "Iterative Retrieval", "Recupero Iterativo", "skills/iterative-retrieval/SKILL.md", "Raffina progressivamente le query di ricerca nel codebase su contesti stretti."),
    ("cost-aware-llm-pipeline", "ai-agent", "Cost-Aware LLM Pipeline", "Pipeline LLM Ottimizzata", "skills/cost-aware-llm-pipeline/SKILL.md", "Routing tra modelli locali e cloud, caching del prompt e budget token."),
)

_ECC_BY_ID = {item[0]: item for item in ECC_ITEMS}


class WorkspaceSkillInfo(BaseModel):
    name: str
    path: str
    description: str = ""
    matched: bool = False


class EccGuideInfo(BaseModel):
    id: str
    category: str
    name: str
    description: str
    path: str
    installed: bool


def _words(value: str) -> str:
    return " ".join(re.findall(r"\w+", value.casefold().replace("_", " ")))


def _inside(path: Path, root: Path) -> bool:
    try:
        return path.resolve().is_relative_to(root)
    except (OSError, RuntimeError):
        return False


def _directories(path: Path, root: Path) -> Iterator[Path]:
    if not _inside(path, root) or not path.is_dir():
        return
    try:
        for child in islice(path.iterdir(), 128):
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


def _score(query: str, *names: str) -> int:
    phrases = [_words(name) for name in names if name]
    if any(p and p not in _GENERIC and f" {p} " in query for p in phrases):
        return 2
    for p in phrases:
        w = p.split()
        if w and len(w[0]) >= 4 and w[0] not in _GENERIC and f" {w[0]} " in query:
            return 1
    return 0


def discover_workspace_skills(workspace: Path, request: str = "") -> dict[str, Any]:
    """Scan workspace for `SKILL.md` guides and build matched context injection."""
    if not workspace.is_dir():
        return {"skills": [], "matched_count": 0, "prompt_block": ""}
    root = workspace.resolve()
    query = f" {_words(request)} "
    seen: set[Path] = set()
    catalog: list[WorkspaceSkillInfo] = []
    matches: list[tuple[int, str, str, str]] = []

    for path in _candidates(root):
        if path in seen or not _inside(path, root) or not path.is_file():
            continue
        seen.add(path)
        try:
            content = path.read_text(encoding="utf-8-sig", errors="replace")[:32_768].strip()
        except OSError:
            continue
        rel = path.relative_to(root).as_posix()
        header = content.split("\n---", 1)[0] if content.startswith("---\n") else ""
        fm_name = _NAME_RE.search(header)
        fm_desc = _DESC_RE.search(header)
        name = (fm_name.group(1).strip(" \"'")[:100] if fm_name else "") or path.parent.name
        desc = (fm_desc.group(1).strip(" \"'")[:200] if fm_desc else "")
        pack = path.relative_to(root).parts[0] if path.parent != root and not path.relative_to(root).parts[0].startswith(".") else ""
        sc = _score(query, name, path.parent.name, pack) if request.strip() else 0
        catalog.append(WorkspaceSkillInfo(name=name, path=rel, description=desc, matched=sc > 0))
        if sc > 0 and content:
            matches.append((-sc, rel, name, content))
        if len(catalog) >= _MAX_GUIDES:
            break

    if not catalog:
        return {"skills": [], "matched_count": 0, "prompt_block": ""}

    if not matches:
        listing = "\n".join(f"- {s.name}: {s.path}" for s in catalog[:12])
        block = f"[WORKSPACE_SKILLS]\nUsa read_file per leggere una guida se pertinente:\n{listing}\n[/WORKSPACE_SKILLS]"
    else:
        sections: list[str] = []
        remaining = _MAX_PROMPT
        used: set[str] = set()
        for _, rel, name, content in sorted(matches):
            if name.casefold() in used:
                continue
            used.add(name.casefold())
            heading = f"### {name} ({rel})\n"
            limit = min(remaining - len(heading) - 60, 7000)
            if limit < 500:
                break
            body = content[:limit] + ("\n[Guida troncata]" if len(content) > limit else "")
            sections.append(heading + body)
            remaining -= len(sections[-1]) + 2
        block = "[WORKSPACE_SKILL_GUIDES]\n" + "\n\n".join(sections) + "\n[/WORKSPACE_SKILL_GUIDES]"

    return {
        "skills": [s.model_dump() for s in catalog],
        "matched_count": len(matches),
        "prompt_block": block,
    }


def _ecc_root() -> Path:
    return prism_local_dir() / "chat-skills" / "ecc"


def _ecc_guides_dir() -> Path:
    return _ecc_root() / ECC_REVISION


def list_ecc_catalog(*, lang: str = "it") -> dict[str, Any]:
    gdir = _ecc_guides_dir()
    items = [
        EccGuideInfo(
            id=slug,
            category=cat,
            name=name_it if lang == "it" else name_en,
            description=desc_it,
            path=rel,
            installed=(gdir / rel).is_file(),
        ).model_dump()
        for slug, cat, name_en, name_it, rel, desc_it in ECC_ITEMS
    ]
    return {"revision": ECC_REVISION, "items": items}


def _run_git(folder: Path, *args: str) -> bytes:
    proc = subprocess.run(
        ["git", "-c", "core.longpaths=true", *args],
        cwd=str(folder),
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=180,
        creationflags=NO_WINDOW,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip().splitlines()
        raise RuntimeError(f"Errore git ECC: {err[-1] if err else proc.returncode}")
    return proc.stdout


def install_ecc_guides(ids: list[str], *, lang: str = "it") -> dict[str, Any]:
    selected = []
    for slug in dict.fromkeys(ids):
        row = _ECC_BY_ID.get(slug)
        if row is None:
            raise ValueError(f"Guida ECC sconosciuta: {slug}")
        selected.append(row)

    with _ECC_LOCK:
        gdir = _ecc_guides_dir()
        missing = [PurePosixPath(row[4]) for row in selected if not (gdir / row[4]).is_file()]
        if missing:
            repo = _ecc_root() / "source.git"
            repo.mkdir(parents=True, exist_ok=True)
            if not (repo / "HEAD").is_file():
                _run_git(repo, "init", "--bare", "--template=")
            try:
                _run_git(repo, "cat-file", "-e", ECC_REVISION + "^{commit}")
            except RuntimeError:
                _run_git(repo, "fetch", "--depth=1", "--no-tags", ECC_REPOSITORY, ECC_REVISION)
            includes = list(dict.fromkeys([*(str(p.parent if p.name == "SKILL.md" else p) for p in missing), "LICENSE"]))
            archive = _run_git(repo, "archive", "--format=zip", ECC_REVISION, "--", *includes)
            gdir.mkdir(parents=True, exist_ok=True)
            gdir_resolved = gdir.resolve()
            with zipfile.ZipFile(io.BytesIO(archive)) as zf:
                for entry in zf.infolist():
                    p = PurePosixPath(entry.filename)
                    is_text = p.name == "LICENSE" or p.suffix.casefold() in _TEXT_SUFFIXES
                    if (
                        entry.is_dir()
                        or not is_text
                        or entry.file_size > _GUIDE_BYTES
                        or p.is_absolute()
                        or ".." in p.parts
                        or "\\" in entry.filename
                        or ":" in entry.filename
                    ):
                        continue
                    target = gdir.joinpath(*p.parts)
                    if stat.S_ISLNK(entry.external_attr >> 16) or not target.resolve().is_relative_to(gdir_resolved):
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    tmp = target.with_suffix(target.suffix + ".tmp")
                    tmp.write_bytes(zf.read(entry))
                    tmp.replace(target)
    return list_ecc_catalog(lang=lang)


def build_ecc_context(ids: list[str], *, max_chars: int = 9000) -> str:
    if not ids:
        return ""
    gdir = _ecc_guides_dir().resolve()
    parts: list[str] = []
    remaining = max_chars
    for slug in dict.fromkeys(ids):
        row = _ECC_BY_ID.get(slug)
        if row is None:
            continue
        f = gdir / row[4]
        if not f.resolve().is_relative_to(gdir) or not f.is_file():
            continue
        txt = f.read_text(encoding="utf-8", errors="replace").strip()
        heading = f"### ECC · {row[3]}\n"
        cap = min(remaining - len(heading) - 40, 4000)
        if cap < 300:
            break
        parts.append(heading + txt[:cap])
        remaining -= len(parts[-1]) + 2
    if not parts:
        return ""
    return "[ECC_GUIDES]\n" + "\n\n".join(parts) + "\n[/ECC_GUIDES]"
