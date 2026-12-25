"""Map of a project's code: what each file defines, where, and who uses it.

Built on its own the first time a project needs it and kept in memory only: each use looks at
file times and re-reads what changed, so it is never out of date and there is nothing to manage.
Standard library only.
"""

from __future__ import annotations

import fnmatch
import math
import os
import re
import sys
import threading
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Iterator

from .file_search import SKIPPED_DIRS, decoded

MAX_FILES = 3000
MAX_FOLDERS = 4_000  # a whole drive opened as a project must not keep the chat waiting
MAX_FILE_BYTES = 400_000
SHOWN_WITH_CODE = 2  # the first results carry their code, so often no file needs opening
MAX_EXCERPT_LINES = 40
MAX_EXCERPT_CHARS = 2_000
OUTLINE_SYMBOLS = 60
_BODY_LINES = 40
_BODY_WORDS = 60
_OTHER_AREA = "…"

_CODE = frozenset(
    ".py .ts .tsx .js .jsx .mjs .cjs .vue .svelte .rs .go .java .kt .cs .c .h .cc .cpp .hpp .swift .php .rb .sh .ps1 "
    ".sql .css .html .md .toml .yaml .yml".split()
)
_DOCS = frozenset(".md .css .html .toml .yaml .yml".split())
_BUILT_DIRS = SKIPPED_DIRS | {"dist", "build", "out", "vendor", "venv", "coverage", "bin", "obj"}
_TEST_PATH = re.compile(r"(^|/)(tests?|specs?|__tests__)/|\.(test|spec)\.|(^|/)test_|_test\.")

_MODIFIERS = (
    r"(?:(?:export|default|pub(?:\([^)\n]*\))?|async|unsafe|public|private|protected|internal|static|final|abstract|override|inline|open|data|sealed)[ \t]+)*"
)
_DEFINITION = re.compile(
    r"^[ \t]*" + _MODIFIERS
    + r"(?:def|class|function\*?|interface|enum|struct|trait|fn|func(?:[ \t]*\([^)\n]*\))?|fun|record|namespace|type)[ \t]+(?:self\.)?([A-Za-z_$][\w$]*)"
    r"|^(?:export[ \t]+)?(?:pub[ \t]+)?(?:const|let|var|static)[ \t]+([A-Za-z_$][\w$]*)"
    r"|^([A-Z][A-Z0-9_]{3,})[ \t]*(?::[^=\n]+)?=",
    re.MULTILINE,
)
# Methods without a keyword of their own: `int total(Cart c) {`, `async render() {`
_METHOD = re.compile(r"^[ \t]*(?:[\w<>\[\],.*&:?]+[ \t]+){0,6}[*&]?((?:[A-Za-z_]\w*::)?~?[A-Za-z_$][\w$]*)[ \t]*\([^;\n]*(?:\{[ \t]*|\))$", re.MULTILINE)
_METHOD_FILES = frozenset(".ts .tsx .js .jsx .mjs .cjs .vue .svelte .java .cs .c .h .cc .cpp .hpp".split())
_NOT_A_METHOD = re.compile(r"^[ \t]*(?:if|for|while|switch|catch|return|else|new|throw|await|do|try|function|constructor|super|using|lock|foreach)\b|=>|=(?!=)")
_HEADING = re.compile(r"^#{1,3}[ \t]+(.+)$", re.MULTILINE)
_IDENTIFIER = re.compile(r"[A-Za-z_]\w{3,}")
_WORD = re.compile(r"[a-zà-ú0-9]{2,}")
_CAMEL = re.compile(r"([a-z0-9])([A-Z])")
_ENDING = re.compile(r"(ing|ed|es|s|e|er|ion)$")
_STOP = frozenset(
    "the and for from with before when where how what who is are of to in on "
    "dove come quale cosa chi viene vengono sono della delle degli dello dell nella nel con per una uno gli che non piu parte codice file quando".split()
)


@lru_cache(maxsize=50_000)
def _stem(word: str) -> str:
    return sys.intern(_ENDING.sub("", word) if len(word) > 4 else word)


def _words(text: str) -> list[str]:
    plain = _CAMEL.sub(r"\1 \2", text).replace("_", " ").lower()
    return [_stem(word) for word in _WORD.findall(plain) if word not in _STOP]


def _distinctive(name: str) -> bool:
    """`cart_total` elsewhere is the same thing; `items` elsewhere is just another variable."""
    return len(name) > 3 and (not name.islower() or "_" in name.strip("_"))


@dataclass(slots=True)
class _Symbol:
    name: str
    line: int
    source: str
    name_words: frozenset[str]
    body_words: frozenset[str]


@dataclass(slots=True)
class _File:
    stamp: tuple[int, int]
    weight: float
    path_words: frozenset[str]
    symbols: list[_Symbol]  # the first one stands for the file itself
    mentions: frozenset[str]


def _definitions(suffix: str, text: str) -> list[tuple[int, str]]:
    found = {}
    if suffix in _METHOD_FILES:
        for match in _METHOD.finditer(text):
            if not _NOT_A_METHOD.search(match.group(0)):
                found[match.start(1)] = match.group(1)
    for match in (_HEADING if suffix == ".md" else _DEFINITION).finditer(text):
        group = next(i for i, value in enumerate(match.groups(), 1) if value)
        found[match.start(group)] = match.group(group).strip()
    return sorted(found.items())


def _read(path: Path, rel: str, stamp: tuple[int, int]) -> _File | None:
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in raw[:4096]:
        return None
    text = decoded(raw)[0].replace("\r\n", "\n")
    lines = text.split("\n")
    if len(text) > 5000 and len(text) / len(lines) > 400:  # minified
        return None
    suffix = path.suffix.lower()
    places: list[tuple[str, int]] = []
    at = line = 0
    for offset, name in _definitions(suffix, text):
        line += text.count("\n", at, offset)
        at = offset
        places.append((name, line))
    symbols = []
    for index, (name, line) in enumerate([(path.name, 0), *places]):
        end = places[index][1] if index < len(places) else len(lines)
        body = Counter(_words("\n".join(lines[line:min(max(end, line + 1), line + _BODY_LINES)])))
        symbols.append(_Symbol(
            name=name, line=line + 1, source=lines[line].strip()[:140],
            name_words=frozenset(_words(name)), body_words=frozenset(word for word, _ in body.most_common(_BODY_WORDS)),
        ))
    return _File(
        stamp=stamp,
        weight=0.45 if _TEST_PATH.search(rel) else 0.5 if suffix in _DOCS else 1.0,
        path_words=frozenset(_words(rel.replace("/", " ").replace(".", " ").replace("-", " "))),
        symbols=symbols,
        mentions=frozenset(sys.intern(name) for name in set(_IDENTIFIER.findall(text)) if _distinctive(name)),
    )


def _ignore_rules(root: Path) -> Callable[[str, str, bool], bool]:
    """The project's own top-level .gitignore: plain patterns, folders, and exact `!` exceptions."""
    try:
        lines = [line.strip() for line in (root / ".gitignore").read_text(encoding="utf-8", errors="replace").splitlines()]
    except OSError:
        lines = []
    kept = {line[1:].strip("/") for line in lines if line.startswith("!")}
    rules = [(line.strip("/"), line.endswith("/"), "/" in line.rstrip("/")) for line in lines if line and line[0] not in "#!"]

    def ignored(rel: str, name: str, is_dir: bool) -> bool:
        if rel in kept or name in kept:
            return False
        return any((is_dir or not only_dirs) and fnmatch.fnmatch(rel if anchored else name, pattern) for pattern, only_dirs, anchored in rules)

    return ignored


class CodeMap:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.partial = False
        self._files: dict[str, _File] = {}
        self._spread: Counter[str] = Counter()  # in how many symbols each word appears
        self._symbols = 0
        self._body_size = 1.0
        self._graph: tuple[int, dict[str, Any]] | None = None
        self._lock = threading.RLock()

    @property
    def file_count(self) -> int:
        return len(self._files)

    def _walk(self) -> Iterator[tuple[Path, str, tuple[int, int]]]:
        ignored = _ignore_rules(self.root)
        for visited, (folder, dirs, names) in enumerate(os.walk(self.root)):
            if visited == MAX_FOLDERS:
                self.partial = True
                return
            here = Path(folder)
            prefix = "" if here == self.root else here.relative_to(self.root).as_posix() + "/"
            dirs[:] = sorted(
                name for name in dirs
                if not name.startswith(".") and name not in _BUILT_DIRS and not ignored(prefix + name, name, True)
                and self.root in (here / name).resolve().parents
            )
            for name in sorted(names):
                path = here / name
                if path.suffix.lower() not in _CODE or ignored(prefix + name, name, False) or path.is_symlink():
                    continue
                try:
                    info = path.stat()
                except OSError:
                    continue
                if info.st_size <= MAX_FILE_BYTES:
                    yield path, prefix + name, (info.st_mtime_ns, info.st_size)

    def refresh(self) -> None:
        with self._lock:
            seen: dict[str, _File] = {}
            changed = self.partial = False
            for path, rel, stamp in self._walk():
                if len(seen) == MAX_FILES:
                    self.partial = True
                    break
                known = self._files.get(rel)
                if known is None or known.stamp != stamp:
                    changed = True
                    known = _read(path, rel, stamp) or _File(stamp, 0.0, frozenset(), [], frozenset())
                seen[rel] = known
            if not changed and len(seen) == len(self._files):
                return
            self._files = seen
            self._graph = None
            self._spread = Counter()
            self._symbols = total = 0
            for file in seen.values():
                self._symbols += len(file.symbols)
                for symbol in file.symbols:
                    self._spread.update(symbol.name_words | file.path_words | symbol.body_words)
                    total += len(symbol.body_words)
            self._body_size = max(1.0, total / max(1, self._symbols))

    def search(self, query: str, limit: int = 6) -> list[dict[str, Any]]:
        """Best files for a few words, each with the symbols that matched and the files using them."""
        words = set(_words(query))
        if not words:
            return []
        with self._lock:
            self.refresh()
            rarity = {word: math.log(1 + (self._symbols - self._spread[word] + 0.5) / (self._spread[word] + 0.5)) for word in words}
            exact = set(_IDENTIFIER.findall(query))
            ranked = []
            for rel, file in self._files.items():
                in_path = words & file.path_words
                scored = []
                for symbol in file.symbols:
                    in_name, in_body = words & symbol.name_words, words & symbol.body_words
                    hits = in_path | in_name | in_body
                    if not hits:
                        continue
                    from_body = 1 / (0.4 + 0.6 * len(symbol.body_words) / self._body_size)
                    score = 0.0
                    for word in hits:
                        strength = 5 * (word in in_name) + 2.5 * (word in in_path) + from_body * (word in in_body)
                        score += rarity[word] * strength * 2.2 / (strength + 1.2)
                    scored.append((score * file.weight * (1 + 0.35 * len(hits)) * (3 if symbol.name in exact else 1), symbol))
                if scored:
                    scored.sort(key=lambda pair: -pair[0])
                    ranked.append((scored[0][0], rel, file, scored))
            ranked.sort(key=lambda row: (-row[0], row[1]))
            results = []
            for best, rel, file, scored in ranked[:limit]:
                close = [symbol for score, symbol in scored[:4] if symbol is not file.symbols[0] and score > best / 3]
                top = next((symbol for _, symbol in scored if symbol is not file.symbols[0]), None)
                shown = top is not None and len(results) < SHOWN_WITH_CODE
                results.append({"path": rel, "line": top.line if shown else 0, "code": self._excerpt(rel, file, top) if shown else "", "symbols": [
                    {"name": symbol.name, "line": symbol.line, "source": symbol.source, "used_by": self._users(rel, symbol.name)}
                    for symbol in sorted(close, key=lambda symbol: symbol.line)
                ]})
            return results

    def outline(self, paths: list[str]) -> str:
        """What these files really define: every function or class with its line and who uses it."""
        with self._lock:
            self.refresh()
            known = [(rel, self._files[rel].symbols[1:]) for rel in paths if rel in self._files]
            lines = []
            for rel, symbols in known:
                shown = max(5, OUTLINE_SYMBOLS // len(known))
                lines += [rel, *(_symbol_line(symbol.line, symbol.source, self._users(rel, symbol.name)) for symbol in symbols[:shown])]
                if len(symbols) > shown:
                    lines.append(f"  … {len(symbols) - shown} more")
            return "\n".join(lines)

    def _excerpt(self, rel: str, file: _File, symbol: _Symbol) -> str:
        """The code of a symbol, up to the next one."""
        following = min((other.line for other in file.symbols[1:] if other.line > symbol.line), default=symbol.line + MAX_EXCERPT_LINES)
        try:
            with (self.root / rel).open("rb") as handle:
                lines = decoded(handle.read())[0].replace("\r\n", "\n").split("\n")
        except OSError:
            return ""
        return "\n".join(lines[symbol.line - 1 : min(following - 1, symbol.line - 1 + MAX_EXCERPT_LINES)]).rstrip()[:MAX_EXCERPT_CHARS]

    def _users(self, defined_in: str, name: str, limit: int = 4) -> list[str]:
        if not _distinctive(name):
            return []
        users = [rel for rel, file in self._files.items() if rel != defined_in and name in file.mentions]
        users.sort(key=lambda rel: (-self._files[rel].weight, rel))
        return users[:limit]

    def graph(self, limit: int = 120) -> dict[str, Any]:
        """The most connected files, and an edge from each file to the ones whose code it uses."""
        with self._lock:
            self.refresh()
            if self._graph is not None and self._graph[0] == limit:
                return self._graph[1]
            homes: dict[str, set[str]] = {}
            for rel, file in self._files.items():
                for symbol in file.symbols[1:]:
                    if _distinctive(symbol.name):
                        homes.setdefault(symbol.name, set()).add(rel)
            links: dict[tuple[str, str], list[str]] = {}
            for rel, file in self._files.items():
                for name in file.mentions:
                    home = homes.get(name)
                    if home and len(home) == 1 and rel not in home:
                        links.setdefault((rel, next(iter(home))), []).append(name)
            degree: Counter[str] = Counter()
            for pair in links:
                degree.update(pair)
            shown = [rel for rel, _ in sorted(degree.items(), key=lambda item: (-item[1], item[0]))[:limit]]
            areas = {rel: rel.rpartition("/")[0] or self.root.name for rel in shown}
            largest = {area for area, _ in Counter(areas.values()).most_common(8)}
            drawn = {
                "nodes": [{
                    "path": rel, "area": areas[rel] if areas[rel] in largest else _OTHER_AREA, "links": degree[rel],
                    "defines": [symbol.name for symbol in self._files[rel].symbols[1:9]],
                } for rel in shown],
                "edges": [{"source": user, "target": home, "names": sorted(names)[:6]}
                          for (user, home), names in sorted(links.items()) if user in areas and home in areas],
            }
            self._graph = (limit, drawn)
            return drawn


_maps: dict[Path, CodeMap] = {}
_maps_lock = threading.Lock()


def for_project(root: Path) -> CodeMap:
    key = root.resolve()
    with _maps_lock:
        if key not in _maps:
            while len(_maps) >= 4:  # the projects used longest ago are mapped again when needed
                _maps.pop(next(iter(_maps)))
        found = _maps.pop(key, None) or CodeMap(key)
        _maps[key] = found
        return found


def _symbol_line(line: int, source: str, used_by: list[str]) -> str:
    return f"  {line}: {source}{f'   <- used by {', '.join(used_by)}' if used_by else ''}"


def describe(results: list[dict[str, Any]]) -> str:
    """Search results as the model reads them: a path to open, then line, code and who uses it."""
    lines = []
    for entry in results:
        lines.append(entry["path"])
        lines += [_symbol_line(symbol["line"], symbol["source"], symbol["used_by"]) for symbol in entry["symbols"]]
    for entry in results:
        if entry["code"]:
            lines += ["", f"--- {entry['path']}:{entry['line']} ---", entry["code"]]
    return "\n".join(lines)
