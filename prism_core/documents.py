"""PDF, Word and Excel documents Prism writes for the person, also when their text arrives in several parts."""

from __future__ import annotations

import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from . import docx_export, pdf_export, xlsx_export
from .markdown_blocks import blocks, join_parts

EXPORT_TOOLS = {"export_pdf": ".pdf", "export_docx": ".docx", "export_xlsx": ".xlsx"}
KINDS = {".pdf": "PDF", ".docx": "Documento Word", ".xlsx": "File Excel"}
SUFFIXES = tuple(EXPORT_TOOLS.values())
MAX_DRAFTS = 30

_WORD_RE = re.compile(
    r"\bdocx\b|\b(?:documento|documenti|file|formato|relazione|report|guida|manuale|proposta|contratto|lettera|in|ms|microsoft)\s+word\b(?!\s+(?:by|per)\b)|\bword\s+(?:document|file)\b",
    re.IGNORECASE,
)
_EXCEL_RE = re.compile(
    # not «dal file Excel», which is a source
    r"(?<!\b[dns]el )(?<!\b[dns]el file )(?<!\b[dns]el foglio )(?<!\bdal )(?<!\bdal file )(?<!\bdal foglio )(?<!\bil )(?<!\bil file )(?<!\bil foglio )"
    r"\b(?:xlsx|excel|fogli?o? (?:di calcolo|elettronic[oi])|spreadsheet)\b",
    re.IGNORECASE,
)


@dataclass
class _Draft:
    body: str
    title: str
    subtitle: str
    mark: tuple[int, int] | None  # the file as Prism left it; None while its text is still arriving


_drafts: OrderedDict[Path, _Draft] = OrderedDict()
_lock = threading.Lock()


def _mark(path: Path) -> tuple[int, int] | None:
    try:
        info = path.stat()
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size


def _keep(target: Path, draft: _Draft) -> None:
    with _lock:
        _drafts[target] = draft
        _drafts.move_to_end(target)
        while len(_drafts) > MAX_DRAFTS:
            _drafts.popitem(last=False)


def _together(target: Path, content: str, append: bool) -> tuple[str, _Draft | None]:
    """The whole text so far, and the draft it continues (None for a new document)."""
    draft = _drafts.get(target)
    if draft and draft.mark is None:
        first = content.lstrip().splitlines()[0].strip() if content.strip() else ""
        if append or not first.startswith("# ") or first == next((x.strip() for x in draft.body.splitlines() if x.strip()), ""):
            return join_parts(draft.body, content), draft
        return content, None
    if not append:
        return content, None
    if draft is None or draft.mark != _mark(target):
        raise ValueError(
            f"'{target.name}' non è un documento che ho scritto in questa sessione, o è cambiato nel frattempo: "
            "non posso aggiungere in coda. Esporta il documento intero senza append."
        )
    gap = "\n" if draft.body.rstrip().rsplit("\n", 1)[-1].lstrip().startswith("|") and content.lstrip().startswith("|") else "\n\n"
    return join_parts(draft.body.rstrip() + gap, content), draft


def export(workspace: Path, path: str, content: str, *, suffix: str, title: str = "", subtitle: str = "", append: bool = False) -> dict[str, Any]:
    """Write the document. With `append` the text is added to the one Prism wrote before, and the file is made again."""
    target = pdf_export.document_target(workspace, path, suffix, content)
    body, before = _together(target, content, append)
    if not body.strip():
        raise ValueError("Contenuto Markdown vuoto: impossibile creare il documento.")
    title, subtitle = title or (before.title if before else ""), subtitle or (before.subtitle if before else "")
    if suffix == ".pdf":
        result = pdf_export.export_markdown_pdf(workspace, path, body, title=title, subtitle=subtitle)
        size = f"{result['pages']} pagine, {result['size_bytes']} B"
    elif suffix == ".xlsx":
        data, size = xlsx_export.render_xlsx(body, title)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        result = {"path": target.relative_to(workspace.resolve()).as_posix(), "full_path": str(target), "title": title, "pages": None, "size_bytes": len(data)}
    else:
        _, text = pdf_export.extract_save_pdf_directive(body)
        shown = pdf_export.document_title(title, text, target)
        data = docx_export.render_docx(shown, text, subtitle)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        result = {"path": target.relative_to(workspace.resolve()).as_posix(), "full_path": str(target), "title": shown, "pages": None, "size_bytes": len(data)}
        kinds = [b.kind for b in blocks(text)]
        size = f"{len(text.split())} parole, {kinds.count('heading')} titoli, {kinds.count('table')} tabelle"
    result["summary"] = size
    _keep(target, _Draft(body, title, subtitle, _mark(target)))
    return result


def keep_cut_part(workspace: Path, path: str, content: str, *, suffix: str, title: str = "", subtitle: str = "", append: bool = False) -> tuple[Path, str]:
    """Hold the part of a document that arrived before the length limit. No file is written: half a document is not one."""
    target = pdf_export.document_target(workspace, path, suffix, content)
    body, before = _together(target, content, append)
    _keep(target, _Draft(body, title or (before.title if before else ""), subtitle or (before.subtitle if before else ""), None))
    return target, body


def drop_cut_part(target: Path) -> None:
    with _lock:
        if target in _drafts and _drafts[target].mark is None:
            del _drafts[target]


def export_drafts(targets: set[Path]) -> list[dict[str, Any]]:
    """The texts of these documents, so that a task can go on writing them after Prism is closed."""
    with _lock:
        return [{"path": str(path), **vars(_drafts[path])} for path in sorted(targets) if path in _drafts]


def restore_drafts(saved: list[dict[str, Any]]) -> None:
    for draft in saved:
        mark = draft["mark"]
        _keep(Path(draft["path"]), _Draft(draft["body"], draft["title"], draft["subtitle"], tuple(mark) if mark else None))


def requests_word(prompt: str) -> bool:
    """True when the person asks to write a Word document, not when they talk about words or read a .docx."""
    text = prompt or ""
    return bool(_WORD_RE.search(text) and pdf_export.asks_to_write(text))


def requests_excel(prompt: str) -> bool:
    text = " ".join((prompt or "").split())
    return bool(_EXCEL_RE.search(text) and pdf_export.asks_to_write(text))


def requested_name(request: str, workspace: Path, suffix: str) -> str | None:
    """The file name the person gave for the new document. A file that is already there is a source, not a name."""
    ext = re.escape(suffix)
    text = request.rsplit("[USER_QUERY]\n", 1)[-1]
    names = [m[1] or m[2] for m in re.finditer(rf"[\"'«“`]([^\"'«»“”`\n]+?{ext})[\"'»”`]|((?:[\w.-]+[/\\])*[\w.-]+{ext})(?!\w)", text, re.IGNORECASE)]
    fresh = []
    for name in dict.fromkeys(n.strip().replace("\\", "/") for n in names):
        try:
            target = pdf_export.document_target(workspace, name, suffix, "")
        except ValueError:
            continue
        if not target.exists() or target in _drafts:
            fresh.append(name)
    return fresh[0] if len(fresh) == 1 else None


def meant_name(request: str, workspace: Path, suffix: str, path: str) -> str | None:
    """The person's own name for the document when `path` is only a misspelling of it, as a summary can leave behind."""
    wanted, root = requested_name(request, workspace, suffix), workspace.resolve()
    if not wanted:
        return None
    try:
        chosen = pdf_export.document_target(workspace, path, suffix, "").relative_to(root)
    except ValueError:
        return None
    asked = Path(wanted)
    right = asked if chosen.parent == Path(".") else chosen.with_name(asked.name)
    if (root / chosen).exists() or (root / right).exists() or re.findall(r"\d+", chosen.stem) != re.findall(r"\d+", asked.stem):
        return None
    return right.as_posix() if SequenceMatcher(None, chosen.stem.lower(), asked.stem.lower()).ratio() >= 0.75 else None
