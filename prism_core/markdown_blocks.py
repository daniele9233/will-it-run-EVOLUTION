"""Markdown as Prism's PDF and Word writers read it, and texts that arrive in several parts."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterator, Literal

_TABLE_RULE_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$")
_ORDERED_RE = re.compile(r"^(\d+)[.)]\s+(.*)$")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*$")
_RULES = ("---", "***", "___")
_INLINE_RE = re.compile(
    r"(?P<tick>`+)(?P<code>.+?)(?P=tick)(?!`)"
    r"|!\[(?P<alt>[^\]]*)\]\([^)]*\)"
    r"|\[(?P<label>[^\]]+)\]\((?P<href>[^)\s]+)(?:\s+\"[^\"]*\")?\)"
    r"|\*\*(?P<bold>(?!\s).+?(?<!\s))\*\*(?!\*)"
    r"|(?<!\w)__(?P<bold2>(?!\s).+?(?<!\s))__(?!\w)"
    r"|(?<!\*)\*(?P<italic>(?![\s*])[^*\n]+?(?<!\s))\*(?!\*)"
    r"|(?<!\w)_(?P<italic2>(?![\s_])[^_\n]+?(?<!\s))_(?!\w)"
    r"|<br\s*/?>"
)
_PICKUP_RE = re.compile(r"(?:certo|ok|ecco|bene)?\W{0,3}(?:continuo|proseguo|riprendo|continuazione|continuing|resuming)\b[^\n]{0,120}[:.…]\s*", re.IGNORECASE)


@dataclass
class Block:
    kind: Literal["space", "heading", "paragraph", "item", "code", "table", "quote", "rule"]
    text: str = ""
    level: int = 0  # heading level from 1, nesting of a list item from 0
    marker: str = ""  # "•", or the number of an ordered item
    lines: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)  # a table: its header first, every row as wide as the header


@dataclass
class Span:
    text: str
    bold: bool = False
    italic: bool = False
    code: bool = False
    href: str = ""


def spans(text: str, bold: bool = False, italic: bool = False) -> list[Span]:
    """The pieces of a line with their inline marks. Nothing inside `code` is read as a mark."""
    found: list[Span] = []
    at = 0
    for m in _INLINE_RE.finditer(text):
        if m.start() > at:
            found.append(Span(text[at : m.start()], bold, italic))
        at = m.end()
        if m["code"] is not None:
            found.append(Span(m["code"], bold, italic, code=True))
        elif m["alt"] is not None:
            found.append(Span(m["alt"], bold, italic))
        elif m["label"] is not None:
            found.extend(Span(s.text, s.bold, s.italic, s.code, m["href"]) for s in spans(m["label"], bold, italic))
        elif m["bold"] or m["bold2"]:
            found.extend(spans(m["bold"] or m["bold2"], True, italic))
        elif m["italic"] or m["italic2"]:
            found.extend(spans(m["italic"] or m["italic2"], bold, True))
        else:
            found.append(Span("\n"))
    if at < len(text):
        found.append(Span(text[at:], bold, italic))
    return found


def plain(text: str) -> str:
    """The text without its marks; a link keeps its address in brackets."""
    out = ""
    pieces = spans(text)
    for i, s in enumerate(pieces):
        out += " " if s.text == "\n" else s.text
        last_of_link = s.href and (i + 1 == len(pieces) or pieces[i + 1].href != s.href)
        if last_of_link and s.href != s.text:
            out += f" ({s.href})"
    return out


def table_row(line: str, columns: int = 0) -> list[str]:
    """The cells of a row. `\\|` and a `|` inside `code` are text; what exceeds the header stays in the last cell."""
    raw = line.strip().removeprefix("|")
    if raw.endswith("|") and not raw.endswith("\\|"):
        raw = raw[:-1]
    in_code = {i for m in re.finditer(r"(`+)(?!`).*?(?<!`)\1(?!`)", raw) for i in range(*m.span())}

    def split(skip: set[int]) -> list[str]:
        cells, start = [], 0
        for m in re.finditer(r"(?<!\\)\|", raw):
            if m.start() not in skip:
                cells.append(raw[start : m.start()])
                start = m.end()
        return [cell.replace("\\|", "|").strip() for cell in [*cells, raw[start:]]]

    cells = split(in_code)
    if not columns:
        return cells
    if len(cells) < columns and len(split(set())) == columns:
        cells = split(set())  # a lone backtick in two cells is not code
    if len(cells) > columns:
        cells = [*cells[: columns - 1], " | ".join(cells[columns - 1 :])]
    return cells + [""] * (columns - len(cells))


def column_widths(rows: list[list[str]], total: float, char: float, padding: float) -> list[float]:
    """Share the width of a table: first every column's longest word, then the room its text would like. The first row is bold: wider."""
    columns = list(zip(*rows))
    head = [max((len(word) for word in cell.split()), default=1) * 1.25 for cell in rows[0]]
    least = [
        min(max([bold, *(len(word) for cell in col for word in cell.split())]), 34) * char + padding for bold, col in zip(head, columns)
    ]
    need = [max(low, min(max(len(cell) for cell in col), 70) * char + padding) for low, col in zip(least, columns)]
    if sum(need) <= total:
        return [w * total / sum(need) for w in need]
    if sum(least) >= total:
        return [w * total / sum(least) for w in least]
    wish = [n - s for n, s in zip(need, least)]
    return [s + (total - sum(least)) * w / sum(wish) for s, w in zip(least, wish)]


def blocks(text: str) -> Iterator[Block]:
    lines = text.splitlines()
    n, i = len(lines), 0

    def starts_table(at: int) -> bool:
        return "|" in lines[at] and at + 1 < n and bool(_TABLE_RULE_RE.match(lines[at + 1]))

    while i < n:
        raw = lines[i]
        line = raw.strip()
        if not line:
            yield Block("space")
            i += 1
        elif line.startswith("<!--") and line.endswith("-->"):
            i += 1
        elif line.startswith("```"):
            code: list[str] = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1
            yield Block("code", text=line[3:].strip(), lines=code)
        elif starts_table(i):
            header = table_row(line)
            rows = [header]
            i += 2
            while i < n and "|" in lines[i] and lines[i].strip():
                rows.append(table_row(lines[i], len(header)))
                i += 1
            yield Block("table", rows=rows)
        elif line.startswith(">"):
            quote: list[str] = []
            while i < n and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip().lstrip(">").strip())
                i += 1
            yield Block("quote", lines=quote)
        elif line in _RULES:
            yield Block("rule")
            i += 1
        elif heading := _HEADING_RE.match(line):
            yield Block("heading", text=heading[2], level=len(heading[1]))
            i += 1
        elif line.startswith(("- ", "* ", "+ ")):
            yield Block("item", text=line[2:].strip(), marker="\u2022", level=(len(raw) - len(raw.lstrip(" "))) // 2)
            i += 1
        elif ordered := _ORDERED_RE.match(line):
            yield Block("item", text=ordered[2].strip(), marker=f"{ordered[1]}.", level=(len(raw) - len(raw.lstrip(" "))) // 2)
            i += 1
        else:
            parts = [line]
            i += 1
            while i < n:
                more = lines[i].strip()
                if (
                    not more or more.startswith(("#", "```", ">", "- ", "* ", "+ ", "<!--"))
                    or more in _RULES or _ORDERED_RE.match(more) or starts_table(i)
                ):
                    break
                parts.append(more)
                i += 1
            yield Block("paragraph", text=" ".join(parts))


def join_parts(before: str, after: str) -> str:
    """Put together a text that came in parts, without the lines the model repeats to pick up the thread."""
    if not before:
        return after
    old, new = before.splitlines(), after.splitlines()
    while new and (not new[0].strip() or _PICKUP_RE.fullmatch(new[0].strip())):
        new.pop(0)
    if not new:
        return before
    end = "\n" if after.endswith("\n") else ""
    if sum(line.lstrip().startswith("```") for line in old) % 2 and re.match(r"\s*```\w", new[0]):
        new.pop(0)  # still inside the code block: this is not its end
    first = next((line.strip() for line in old if line.strip()), "")
    if new and first.startswith("# ") and new[0].strip() == first:
        return "\n".join(new) + end  # the model started over
    tail = [line.strip() for line in before.rstrip().splitlines()]
    for count in range(min(len(tail), len(new), 60), 0, -1):
        lines = [line.strip() for line in new[:count]]
        if lines == tail[-count:] and any(re.search(r"\w{2}", line) for line in lines):
            new = new[count:]
            break
    return before + ("" if before.endswith("\n") else "\n") + "\n".join(new) + (end if new else "")
