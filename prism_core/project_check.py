"""What a change broke in the rest of the project, told at once by the project's own compiler.

The project is looked at before the first change of a request: only what is there in addition afterwards is the model's doing.
Runs code that belongs to the project (its TypeScript, its `build.rs`), exactly as the `run_tests` tool does.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .file_search import decoded
from .tools import run_to_end

LIMIT_FIRST, LIMIT_LAST = 40, 120  # seconds for the look before the first change, and for the one before the answer
QUICK = 5.0  # a check this fast is repeated after every reply that changes files; a slower one waits for the end of the work
MOST_SHOWN, MOST_PLACES = 8, 40

Found = tuple[str, int, str, str]  # file, line, code, message, as the compiler writes them
Mistake = list[Any]  # file from the project folder, line, code, message, text of the line. A list: it is saved as JSON

_TS_RE = re.compile(r"^(?:(.+?)\((\d+),\d+\): )?error (TS\d+): (.+)$", re.MULTILINE)
_RUST_RE = re.compile(r"^(.+?):(\d+):\d+: error(?:\[(E\d+)\])?: (.+)$", re.MULTILINE)
_RUST_WHOLE_RE = re.compile(r"^error(?:\[(E\d+)\])?: (?!could not compile|aborting due to)(.+)$", re.MULTILINE)
_NOT_JSON_RE = re.compile(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/', re.DOTALL)
_LAST_COMMA_RE = re.compile(r'("(?:\\.|[^"\\])*")|,(?=\s*[}\]])')
_OTHER_COMPILERS = ("vue-tsc", "svelte-check", "@astrojs/check")  # their files mean nothing to plain `tsc`


def typescript_mistakes(printed: str) -> list[Found]:
    return [(file, int(line or 0), code, text.strip()) for file, line, code, text in _TS_RE.findall(printed)]


def rust_mistakes(printed: str) -> list[Found]:
    found = [(file, int(line), code, text.strip()) for file, line, code, text in _RUST_RE.findall(printed)]
    return found or [("", 0, code, text.strip()) for code, text in _RUST_WHOLE_RE.findall(printed)]


@dataclass(frozen=True)
class _Check:
    name: str
    root: Path
    commands: list[list[str]]
    read: Callable[[str], list[Found]]


def _settings(path: Path) -> dict[str, Any]:
    """A tsconfig: JSON with notes and a comma too many."""
    try:
        text = decoded(path.read_bytes())[0]
        for pattern in (_NOT_JSON_RE, _LAST_COMMA_RE):
            text = pattern.sub(lambda found: found.group(1) or "", text)
        value = json.loads(text)
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _typescript(root: Path, workspace: Path) -> list[list[str]]:
    node = shutil.which("node")
    homes = [folder / "node_modules" for folder in (root, *root.parents) if folder == workspace or workspace in folder.parents]
    home = next((home / "typescript" for home in homes if (home / "typescript" / "package.json").is_file()), None)
    if not node or home is None or any((folder / name).exists() for folder in homes for name in _OTHER_COMPILERS):
        return []
    program = home / str((_settings(home / "package.json").get("bin") or {}).get("tsc") or "bin/tsc")
    if not program.is_file():
        return []
    main = root / "tsconfig.json"
    settings = _settings(main)
    configs = [main]
    if settings.get("files") == [] and not settings.get("include"):  # it only names the parts of the project: checked alone it is always right
        parts = [root / str(part.get("path")) for part in settings.get("references") or [] if isinstance(part, dict) and part.get("path")]
        configs = [part / "tsconfig.json" if part.is_dir() else part for part in parts]
    memory = Path(tempfile.gettempdir()) / "prism-check"
    return [
        [node, str(program), "--noEmit", "--pretty", "false", "--incremental", "--tsBuildInfoFile",
         str(memory / f"{hashlib.sha256(str(config).encode()).hexdigest()[:24]}.tsbuildinfo"), "-p", str(config)]
        for config in configs if config.is_file()
    ]


def _rust(_root: Path, _workspace: Path) -> list[list[str]]:
    cargo = shutil.which("cargo") or shutil.which("cargo", path=str(Path.home() / ".cargo" / "bin"))
    return [[cargo, "check", "--workspace", "--offline", "--message-format=short"]] if cargo else []


_KINDS = (
    ("TypeScript", frozenset({".ts", ".tsx", ".mts", ".cts"}), "tsconfig.json", _typescript, typescript_mistakes),
    ("Rust", frozenset({".rs"}), "Cargo.toml", _rust, rust_mistakes),
)
_ENV = {"CARGO_TERM_COLOR": "never", "NO_COLOR": "1"}


def _find(workspace: Path, path: Path) -> _Check | None:
    """How to check the part of the project a file belongs to. None when it cannot be checked."""
    for name, suffixes, settings, commands, read in _KINDS:
        if path.suffix.lower() in suffixes and workspace in path.parents:
            root = next((folder for folder in path.parents if (folder == workspace or workspace in folder.parents) and (folder / settings).is_file()), None)
            found = commands(root, workspace) if root else []
            return _Check(name, root, found, read) if root and found else None
    return None


def _placed(check: _Check, workspace: Path, found: Iterable[Found]) -> list[Mistake]:
    """The same mistakes with the file as the model knows it, and the text of the line."""
    texts: dict[Path, list[str]] = {}
    placed = []
    for file, line, code, message in dict.fromkeys(found):
        name = shown = ""
        if file:
            file = file.replace("\\", os.sep)
            # cargo writes names from the folder of the whole workspace, which may be above
            path = next((base / file for base in (check.root, *check.root.parents) if (base / file).is_file()), check.root / file).resolve()
            name = path.relative_to(workspace).as_posix() if workspace in path.parents else path.as_posix()
            if path not in texts:
                try:
                    texts[path] = decoded(path.read_bytes())[0].split("\n")
                except OSError:
                    texts[path] = []
            shown = texts[path][line - 1].strip()[:160] if 0 < line <= len(texts[path]) else ""
        placed.append([name, line, code, message[:300], shown])
    return placed


def _look(check: _Check, workspace: Path, limit: float, cancelled: Callable[[], bool]) -> list[Mistake] | str:
    """The mistakes in the project now, or why it was not possible to know them."""
    until, found = time.perf_counter() + limit, []
    for command in check.commands:
        try:
            code, stopped, out, err = run_to_end(command, check.root, max(1.0, until - time.perf_counter()), cancelled, _ENV)
        except OSError:
            return "non parte"
        if stopped:
            return f"dura più di {limit:g} s"
        mistakes = check.read(f"{out}\n{err}")
        if code and not mistakes:
            return "non è riuscito"
        found += mistakes
    return _placed(check, workspace, found)


def _added(before: list[Mistake], now: list[Mistake], written: set[str]) -> list[Mistake]:
    """What there is now and was not there before. A mistake is the same when its line has only moved."""
    if any(not file for file, *_ in before):  # the project as a whole could not be checked: what is elsewhere may be old
        now = [mistake for mistake in now if not mistake[0] or mistake[0] in written]
    old: dict[tuple[str, str, str], list[str]] = {}
    for file, _, code, message, shown in before:
        old.setdefault((file, code, message), []).append(shown)
    new: dict[tuple[str, str, str], list[Mistake]] = {}
    for mistake in now:
        new.setdefault((mistake[0], mistake[2], mistake[3]), []).append(mistake)
    added = []
    for same, mistakes in new.items():
        known = old.get(same, [])
        # One more of the same: the one on a line that was not there is the new one.
        added += sorted(mistakes, key=lambda m: m[4] in known)[: max(0, len(mistakes) - len(known))]
    return sorted(added, key=lambda m: (m[0] not in written, m[0], m[1]))


def _kinds(mistakes: list[Mistake]) -> dict[tuple[str, str, str], list[Mistake]]:
    """The same mistake on several lines of a file needs only one explanation."""
    kinds: dict[tuple[str, str, str], list[Mistake]] = {}
    for mistake in mistakes:
        kinds.setdefault((mistake[0], mistake[2], mistake[3]), []).append(mistake)
    return kinds


def _listed(mistakes: list[Mistake], told: list[list[str]]) -> str:
    """Explains the mistakes that are not in `told`, which grows, and says where the others are."""
    kinds = _kinds(mistakes)
    told[:] = [same for same in told if tuple(same) in kinds]  # one that went away and comes back is explained again
    fresh = [same for same in kinds if [*same] not in told][:MOST_SHOWN]
    rows = []
    for file, code, message in fresh:
        same = kinds[file, code, message]
        where = f"{file}:{', '.join(str(line) for _, line, *_ in same)} " if file else ""
        rows.append(f"- {where}{f'{code} ' if code else ''}{message[:200]}{f' → {same[0][4]}' if same[0][4] else ''}")
    places: dict[str, list[int]] = {}
    for file, line, code, message, _ in [m for m in mistakes if (m[0], m[2], m[3]) not in fresh][:MOST_PLACES]:
        places.setdefault(file or "tutto il progetto", []).append(line)
    if places:
        more = len(mistakes) - sum(len(kinds[same]) for same in fresh) - sum(map(len, places.values()))
        rows.append(("Anche in: " if fresh else "Già spiegati, ancora in: ") + "; ".join(f"{file}:{', '.join(map(str, lines))}" if any(lines) else file for file, lines in places.items())
                    + (f" e altri {more}" if more > 0 else ""))
    told += [[*same] for same in fresh]
    return "\n".join(rows)


def _how_many(count: int) -> str:
    return "1 errore in più" if count == 1 else f"{count} errori in più"


# --- For the agent. `state` belongs to one request and is saved with it -------------------------------------------


def before(state: dict[str, Any], workspace: Path, path: Path, written: set[str], cancelled: Callable[[], bool], telling: Callable[[str], None]) -> None:
    """To be called before a file changes: the first time, remembers the mistakes the project already has."""
    check = _find(workspace, path)
    if check is None or (key := f"{check.name}|{check.root}") in state:
        return
    telling(check.name)
    started = time.perf_counter()
    found = _look(check, workspace, LIMIT_FIRST, cancelled)
    if cancelled():
        return
    if isinstance(found, str):
        state[key] = {"off": f"\nControllo {check.name} saltato: {found}."}
        return
    # Files already changed in this request (the compiler may have been installed halfway) have no old mistakes.
    state[key] = {"before": [m for m in found if m[0] not in written], "seconds": time.perf_counter() - started, "left": [], "told": [], "due": "", "file": str(path)}


def changed(state: dict[str, Any], workspace: Path, path: Path) -> None:
    """To be called after a file has changed."""
    check = _find(workspace, path)
    if check is None:  # a setting, a list of packages, data: it may matter to every part
        something_changed(state)
    elif "before" in (mine := state.get(f"{check.name}|{check.root}", {})):
        mine["due"] = "now"


def news(state: dict[str, Any], workspace: Path, written: set[str], cancelled: Callable[[], bool], telling: Callable[[str], None]) -> str:
    """To be called when the changes of one reply are all made: words for the model, or nothing when there is no news."""
    said = ""
    for key, mine in state.items():
        if "off" in mine:
            said, mine["off"] = said + mine["off"], ""
            continue
        check = _find(workspace, Path(mine["file"])) if mine["due"] == "now" and mine["seconds"] <= QUICK else None
        if check is None:
            continue
        telling(check.name)
        had = bool(mine["left"])
        if not _again(mine, check, workspace, written, LIMIT_FIRST, cancelled):
            continue
        listed = _listed(mine["left"], mine["told"])
        if mine["left"]:
            said += (f"\nCONTROLLO {check.name}: {_how_many(len(mine['left']))} rispetto a prima delle tue modifiche.\n{listed}\n"
                     "Correggi adesso, a meno che non dipenda da una parte che devi ancora scrivere.")
        elif had:
            said += f"\nCONTROLLO {check.name}: gli errori segnalati prima non ci sono più e non ce ne sono altri in più. Il controllo è appena stato fatto: non serve rilanciarlo."
    return said


def _again(mine: dict[str, Any], check: _Check, workspace: Path, written: set[str], limit: float, cancelled: Callable[[], bool]) -> bool:
    started = time.perf_counter()
    found = _look(check, workspace, limit, cancelled)
    if isinstance(found, str):
        mine["seconds"] = max(mine["seconds"], time.perf_counter() - started)
        return False
    mine.update(left=_added(mine["before"], found, written), seconds=time.perf_counter() - started, due="")
    return True


def something_changed(state: dict[str, Any]) -> None:
    """After a command, or a change to a file no compiler owns, every part has to be looked at again."""
    for mine in state.values():
        if "before" in mine:
            mine["due"] = mine["due"] or "end"


def forgotten(state: dict[str, Any]) -> None:
    """The model can no longer read the explanations it was given."""
    for mine in state.values():
        mine["told"] = []


def clean(state: dict[str, Any]) -> list[str]:
    """The compilers that have seen the work as it is now and found nothing more than before."""
    return sorted({key.split("|")[0] for key, mine in state.items() if "before" in mine and not mine["due"] and not mine["left"]})


def at_the_end(state: dict[str, Any], workspace: Path, written: set[str], cancelled: Callable[[], bool], telling: Callable[[str], None]) -> str:
    """The mistakes this request leaves in the project, looked for again where something may have changed."""
    remain = []
    for mine in state.values():
        if "before" not in mine:
            continue
        check = _find(workspace, Path(mine["file"])) if mine["due"] else None
        if check is not None:
            telling(check.name)
            _again(mine, check, workspace, written, LIMIT_LAST, cancelled)
        remain += mine["left"]
    return f"{_how_many(len(remain))} rispetto a prima:\n{_listed(remain, [])}" if remain else ""
