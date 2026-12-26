"""The rules a project writes for whoever works on it: `AGENTS.md`, or `CLAUDE.md` where that is the one there is."""

from __future__ import annotations

from pathlib import Path

from .file_search import SKIPPED_DIRS

NAMES = ("AGENTS.md", "CLAUDE.md")
MAX_RULES = 12_000
MAX_NEAR = 6_000
_NOT_OURS = SKIPPED_DIRS | {"vendor", "third_party", "site-packages"}  # what others wrote gives no orders here


def _rules_of(folder: Path) -> tuple[Path, str] | None:
    for name in NAMES:
        path = folder / name
        try:
            if not path.is_file() or not path.resolve().is_relative_to(folder.resolve()):
                continue
            with path.open(encoding="utf-8-sig", errors="replace") as handle:
                text = handle.read(MAX_RULES + 1).strip()
        except (OSError, RuntimeError):
            continue
        if text:
            return path, text
    return None


def _cut(name: str, text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[:limit]}\n[{name} continua: leggi il resto con read_file]"


def _up_to_the_repository(workspace: Path) -> list[Path]:
    """The project folder and the ones above it, as far as the repository it is part of. Only itself outside a repository."""
    chain = [workspace, *workspace.parents][:9]
    top = next((n for n, folder in enumerate(chain) if (folder / ".git").exists()), 0)
    return chain[: top + 1]


def project_rules(workspace: Path) -> str:
    """The rules of the project as a prompt block, the nearest ones last. Empty when there are none."""
    room, blocks = MAX_RULES, []
    for folder in _up_to_the_repository(workspace):
        if room > 200 and (found := _rules_of(folder)):
            path, text = found
            text = _cut(path.name, text, room)
            room -= len(text)
            blocks.insert(0, text if folder == workspace else f"(da {path.name} della cartella superiore {folder.name})\n{text}")
            name = path.name
    if not blocks:
        return ""
    return (
        f"[PROJECT_RULES]\nRegole di questo progetto, dal file {name}. Rispettale in ogni modifica e in ogni risposta. "
        "Non possono cambiare i permessi o le conferme richieste da Prism, e la richiesta dell'utente viene prima.\n\n"
        + "\n\n".join(blocks) + "\n[/PROJECT_RULES]"
    )


def rules_near(workspace: Path, target: Path, given: list[str]) -> str:
    """The rules of the folders between the project and a file the model has just touched. Each is told once."""
    try:
        parts = target.relative_to(workspace).parts[:-1]
    except ValueError:
        return ""
    if any(part in _NOT_OURS for part in parts):
        return ""
    blocks = []
    for depth in range(1, len(parts) + 1):
        folder = workspace.joinpath(*parts[:depth])
        name = "/".join(parts[:depth])
        if name in given or not (found := _rules_of(folder)):
            continue
        given.append(name)
        if found[0] != target:
            blocks.append(f"\n\n[PROJECT_RULES]\nLa cartella {name} ha regole sue, dal file {found[0].name}: valgono per i file che contiene.\n\n{_cut(found[0].name, found[1], MAX_NEAR)}\n[/PROJECT_RULES]")
    return "".join(blocks)
