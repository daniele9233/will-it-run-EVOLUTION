"""Spreadsheet formulas: put into the form Excel stores, and worked out so that a wrong one is found before the person opens the file."""

from __future__ import annotations

import datetime
import math
import re
import statistics
from decimal import ROUND_DOWN, ROUND_HALF_UP, ROUND_UP, Decimal
from typing import Any, Callable, Iterator

# Excel files always store the English names, whatever language Excel speaks.
_ITALIAN = {
    "SOMMA": "SUM", "MEDIA": "AVERAGE", "MEDIANA": "MEDIAN", "CONTA.NUMERI": "COUNT", "CONTA.VALORI": "COUNTA", "CONTA.VUOTE": "COUNTBLANK",
    "SE": "IF", "SE.ERRORE": "IFERROR", "E": "AND", "O": "OR", "NON": "NOT", "SOMMA.SE": "SUMIF", "SOMMA.PIÙ.SE": "SUMIFS", "CONTA.SE": "COUNTIF",
    "CONTA.PIÙ.SE": "COUNTIFS", "MEDIA.SE": "AVERAGEIF", "MEDIA.PIÙ.SE": "AVERAGEIFS", "MATR.SOMMA.PRODOTTO": "SUMPRODUCT", "PRODOTTO": "PRODUCT",
    "ARROTONDA": "ROUND", "ARROTONDA.PER.ECC": "ROUNDUP", "ARROTONDA.PER.DIF": "ROUNDDOWN", "ASS": "ABS", "RESTO": "MOD", "RADQ": "SQRT", "POTENZA": "POWER",
    "CERCA.VERT": "VLOOKUP", "CERCA.ORIZZ": "HLOOKUP", "CERCA.X": "XLOOKUP", "INDICE": "INDEX", "CONFRONTA": "MATCH", "OGGI": "TODAY", "ADESSO": "NOW",
    "DATA": "DATE", "ANNO": "YEAR", "MESE": "MONTH", "GIORNO": "DAY", "GIORNO.SETTIMANA": "WEEKDAY", "DATA.MESE": "EDATE", "FINE.MESE": "EOMONTH",
    "GIORNI.LAVORATIVI.TOT": "NETWORKDAYS", "CONCATENA": "CONCATENATE", "TESTO": "TEXT", "SINISTRA": "LEFT", "DESTRA": "RIGHT", "STRINGA.ESTRAI": "MID",
    "LUNGHEZZA": "LEN", "MAIUSC": "UPPER", "MINUSC": "LOWER", "ANNULLA.SPAZI": "TRIM", "VALORE": "VALUE", "RATA": "PMT", "RANGO": "RANK", "INT": "INT",
}
_NEWER = {
    "XLOOKUP", "XMATCH", "FILTER", "UNIQUE", "SORT", "SORTBY", "SEQUENCE", "LET", "TEXTJOIN", "CONCAT", "IFS", "SWITCH", "MAXIFS", "MINIFS", "IFNA", "DAYS",
    "TEXTSPLIT", "TEXTBEFORE", "TEXTAFTER", "VSTACK", "HSTACK", "TAKE", "DROP", "ISOWEEKNUM", "NUMBERVALUE", "RANK.EQ", "RANK.AVG", "STDEV.S", "STDEV.P", "VAR.S", "VAR.P",
    "PERCENTILE.INC", "QUARTILE.INC", "MODE.SNGL", "CEILING.MATH", "FLOOR.MATH", "FORECAST.LINEAR", "NETWORKDAYS.INTL", "WORKDAY.INTL", "AGGREGATE",
}
_TOKEN_RE = re.compile(
    r"""(?P<space>\s+)|(?P<text>"(?:[^"]|"")*")"""
    r"""|(?P<ref>(?:(?:'(?:[^']|'')+'|[^\W\d][\w.]*)!)?(?:\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?|\$?[A-Za-z]{1,3}:\$?[A-Za-z]{1,3})(?![\w(.]))"""
    r"""|(?P<number>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|\.\d+)|(?P<name>[^\W\d][\w.]*)|(?P<op><>|<=|>=|[-+*/^&=<>%(),;{}])""",
)
_EPOCH = datetime.datetime(1899, 12, 30)
_COMPARE: dict[str, Callable[[Any, Any], bool]] = {
    "=": lambda a, b: a == b, "<>": lambda a, b: a != b, "<": lambda a, b: a < b, ">": lambda a, b: a > b, "<=": lambda a, b: a <= b, ">=": lambda a, b: a >= b,
}


class Fault(Exception):
    """An error value of Excel, such as #DIV/0!."""


class Unknown(Exception):
    """A formula only Excel can work out."""


def _outside_text(formula: str) -> Iterator[tuple[str, bool]]:
    for i, piece in enumerate(re.split(r'("(?:[^"]|"")*")', formula)):
        yield piece, i % 2 == 0


def english(formula: str) -> str:
    """The formula with English names, `,` between arguments and `.` for decimals."""
    local = any(";" in piece for piece, code in _outside_text(formula) if code)
    out, depth = [], 0
    for piece, code in _outside_text(formula):
        if not code:
            out.append(piece)
            continue
        if local:
            piece = re.sub(r"(?<=\d),(?=\d)", ".", piece).replace(";", ",")
        chars = []
        for i, ch in enumerate(piece):
            depth += (ch == "(") - (ch == ")")
            inside = piece[i - 1 : i].isdigit() and piece[i + 1 : i + 2].isdigit()
            chars.append("." if ch == "," and depth <= 0 and inside else ch)
        piece = re.sub(r"(?<![\w.!'])([^\W\d][\w.]*)(?=\()", lambda m: _ITALIAN.get(m[1].upper(), m[1].upper()), "".join(chars))
        out.append(re.sub(r"(?<![\w.!'])(VERO|FALSO)(?![\w.(!])", lambda m: {"VERO": "TRUE", "FALSO": "FALSE"}[m[1].upper()], piece, flags=re.IGNORECASE))
    return "".join(out)


def _tokens(formula: str) -> list[tuple[str, str]]:
    found, at = [], 1
    while at < len(formula):
        match = _TOKEN_RE.match(formula, at)
        if not match:
            raise SyntaxError(f"non capisco «{formula[at:at + 10]}»")
        at = match.end()
        if match.lastgroup != "space":
            found.append((match.lastgroup or "", match[0]))
    return found


def _column(letters: str) -> int:
    number = 0
    for ch in letters.upper():
        number = number * 26 + ord(ch) - 64
    return number


def cell_name(row: int, column: int) -> str:
    letters = ""
    while column:
        column, rest = divmod(column - 1, 26)
        letters = chr(65 + rest) + letters
    return f"{letters}{row}"


def references(formula: str) -> list[tuple[str, int, int]]:
    """The single cells a formula names: sheet ("" for its own), row, column."""
    try:
        refs = [text for kind, text in _tokens(formula) if kind == "ref"]
    except SyntaxError:
        return []
    out = []
    for ref in refs:
        sheet, _, cells = ref.rpartition("!")
        match = re.match(r"([A-Za-z]+)(\d+)", cells.replace("$", ""))
        if match:
            out.append((sheet.strip("'").replace("''", "'"), int(match[2]), _column(match[1])))
    return out


def _serial(value: Any) -> Any:
    if isinstance(value, datetime.datetime):
        return (value - _EPOCH) / datetime.timedelta(days=1)
    if isinstance(value, datetime.date):
        return float((value - _EPOCH.date()).days)
    if isinstance(value, datetime.time):
        return (value.hour * 3600 + value.minute * 60 + value.second) / 86400
    return value


def _one(value: Any) -> Any:
    if isinstance(value, list):
        if len(value) == 1 and len(value[0]) == 1:
            return value[0][0]
        raise Unknown
    return value


def _number(value: Any) -> float:
    value = _one(value)
    if value is None:
        return 0.0
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            raise Fault("#VALUE!") from None
    return float(value)


def _text(value: Any) -> str:
    value = _one(value)
    if isinstance(value, bool):
        return str(value).upper()
    return "" if value is None else f"{value:.15g}" if isinstance(value, (int, float)) else str(value)


def _flat(args: tuple[Any, ...]) -> Iterator[tuple[Any, bool]]:
    """Every value with whether it comes from a range, where text and blanks do not count as numbers."""
    for arg in args:
        if isinstance(arg, list):
            yield from ((cell, True) for row in arg for cell in row)
        else:
            yield arg, False


def _numbers(*args: Any) -> list[float]:
    return [_number(v) for v, ranged in _flat(args) if not ranged or (isinstance(v, (int, float)) and not isinstance(v, bool))]


def _some(values: list[float]) -> list[float]:
    if not values:
        raise Fault("#DIV/0!")
    return values


def _matches(wanted: Any) -> Callable[[Any], bool]:
    wanted = _one(wanted)
    op, text = "=", wanted
    if isinstance(wanted, str):
        found = re.match(r"(<>|<=|>=|=|<|>)?(.*)", wanted, re.DOTALL)
        op, text = found[1] or "=", found[2]  # type: ignore[index]
        try:
            text = float(text)
        except ValueError:
            pass
    if isinstance(text, str):
        shape = re.compile("".join({"*": ".*", "?": "."}.get(ch, re.escape(ch)) for ch in text), re.IGNORECASE | re.DOTALL)
        return lambda v: (isinstance(v, str) and shape.fullmatch(v) is not None) is (op != "<>") if op in ("=", "<>") else isinstance(v, str) and _COMPARE[op](v.lower(), text.lower())
    return lambda v: isinstance(v, (int, float)) and _COMPARE[op](v, text) or (op == "<>" and not isinstance(v, (int, float)))


def _chosen(values: Any, tests: tuple[Any, ...]) -> list[float]:
    picks = [(list(_flat((area,))), _matches(want)) for area, want in zip(tests[::2], tests[1::2])]
    cells = [v for v, _ in _flat((values,))]
    if any(len(area) != len(cells) for area, _ in picks):
        raise Unknown
    return [v for i, v in enumerate(cells) if isinstance(v, (int, float)) and all(test(area[i][0]) for area, test in picks)]


def _rounded(how: str) -> Callable[..., float]:
    def work(value: Any, digits: Any = 0) -> float:
        return float(Decimal(repr(_number(value))).quantize(Decimal(1).scaleb(-int(_number(digits))), rounding=how))
    return work


def _match(value: Any, area: Any, kind: Any = 1) -> int:
    if _number(kind) != 0:
        raise Unknown
    test = _matches(value)
    for i, (cell, _) in enumerate(_flat((area,)), 1):
        if test(cell):
            return i
    raise Fault("#N/A")


def _vlookup(value: Any, area: Any, column: Any, near: Any = True) -> Any:
    if _one(near):
        raise Unknown
    row = area[_match(value, [[r[0]] for r in area], 0) - 1]
    if not 1 <= _number(column) <= len(row):
        raise Fault("#REF!")
    return row[int(_number(column)) - 1]


def _index(area: Any, row: Any, column: Any = 1) -> Any:
    r, c = int(_number(row)), int(_number(column))
    if len(area) == 1 and column == 1:
        r, c = 1, r
    if not (1 <= r <= len(area) and 1 <= c <= len(area[0])):
        raise Fault("#REF!")
    return area[r - 1][c - 1]


def _date(value: Any) -> datetime.datetime:
    return _EPOCH + datetime.timedelta(days=_number(value))


def _make_date(year: Any, month: Any, day: Any) -> float:
    y, m = int(_number(year)), int(_number(month)) - 1
    return _serial(datetime.datetime(y + m // 12, m % 12 + 1, 1)) + int(_number(day)) - 1


def _edate(value: Any, months: Any, end: bool = False) -> float:
    day = _date(value)
    first = _make_date(day.year, day.month + int(_number(months)), 1)
    last = _make_date(day.year, day.month + int(_number(months)) + 1, 1) - 1
    return last if end else min(first + day.day - 1, last)


def _divide(a: float, b: float) -> float:
    if not b:
        raise Fault("#DIV/0!")
    return a / b


def _product(*areas: Any) -> float:
    columns = [[v if isinstance(v, (int, float)) else 0 for v, _ in _flat((area,))] for area in areas]
    if len({len(column) for column in columns}) != 1:
        raise Fault("#VALUE!")
    return sum(math.prod(row) for row in zip(*columns))


_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "SUM": lambda *a: math.fsum(_numbers(*a)), "AVERAGE": lambda *a: statistics.fmean(_some(_numbers(*a))), "MEDIAN": lambda *a: statistics.median(_some(_numbers(*a))),
    "MIN": lambda *a: min(_numbers(*a) or [0]), "MAX": lambda *a: max(_numbers(*a) or [0]), "PRODUCT": lambda *a: math.prod(_numbers(*a)),
    "COUNT": lambda *a: len(_numbers(*a)), "COUNTA": lambda *a: sum(v is not None for v, _ in _flat(a)), "COUNTBLANK": lambda *a: sum(v in (None, "") for v, _ in _flat(a)),
    "SUMPRODUCT": _product, "ABS": lambda v: abs(_number(v)), "INT": lambda v: math.floor(_number(v)), "SQRT": lambda v: _number(v) ** 0.5 if _number(v) >= 0 else math.nan,
    "MOD": lambda a, b: _number(a) - _number(b) * math.floor(_divide(_number(a), _number(b))), "POWER": lambda a, b: _number(a) ** _number(b),
    "ROUND": _rounded(ROUND_HALF_UP), "ROUNDUP": _rounded(ROUND_UP), "ROUNDDOWN": _rounded(ROUND_DOWN),
    "AND": lambda *a: all(v for v, _ in _flat(a) if v is not None), "OR": lambda *a: any(v for v, _ in _flat(a)), "NOT": lambda v: not _one(v),
    "SUMIF": lambda area, want, values=None: math.fsum(_chosen(area if values is None else values, (area, want))),
    "AVERAGEIF": lambda area, want, values=None: statistics.fmean(_some(_chosen(area if values is None else values, (area, want)))),
    "SUMIFS": lambda values, *tests: math.fsum(_chosen(values, tests)), "AVERAGEIFS": lambda values, *tests: statistics.fmean(_some(_chosen(values, tests))),
    "COUNTIF": lambda area, want: sum(map(_matches(want), (v for v, _ in _flat((area,))))),
    "COUNTIFS": lambda *tests: len(_chosen([[1] * len(row) for row in tests[0]], tests)),
    "VLOOKUP": _vlookup, "MATCH": _match, "INDEX": _index, "DATE": _make_date, "YEAR": lambda v: _date(v).year, "MONTH": lambda v: _date(v).month, "DAY": lambda v: _date(v).day,
    "EDATE": _edate, "EOMONTH": lambda v, m: _edate(v, m, True), "DAYS": lambda a, b: _number(a) - _number(b),
    "CONCATENATE": lambda *a: "".join(map(_text, a)), "CONCAT": lambda *a: "".join(_text(v) for v, _ in _flat(a)), "LEN": lambda v: len(_text(v)),
    "LEFT": lambda v, n=1: _text(v)[: int(_number(n))], "RIGHT": lambda v, n=1: _text(v)[-int(_number(n)) :] if _number(n) else "",
    "MID": lambda v, s, n: _text(v)[int(_number(s)) - 1 :][: int(_number(n))], "UPPER": lambda v: _text(v).upper(), "LOWER": lambda v: _text(v).lower(),
    "TRIM": lambda v: " ".join(_text(v).split()), "TRUE": lambda: True, "FALSE": lambda: False,
}


def _known(name: str) -> bool:
    if name in _FUNCTIONS or name in _NEWER or name in ("IF", "IFERROR"):
        return True
    from openpyxl.utils import FORMULAE
    return name in FORMULAE


class _Reader:
    """Reads one formula and works it out at the same time."""

    def __init__(self, formula: str, get: Callable[[str, int, int, int, int], list[list[Any]]]) -> None:
        self.tokens = _tokens(formula)
        self.at = 0
        self.get = get

    def next(self) -> tuple[str, str]:
        return self.tokens[self.at] if self.at < len(self.tokens) else ("end", "")

    def take(self, *ops: str) -> str:
        kind, text = self.next()
        if kind == "op" and text in ops:
            self.at += 1
            return text
        return ""

    def whole(self) -> Any:
        work = self.compare()
        if self.next()[0] != "end":
            raise SyntaxError(f"«{self.next()[1]}» è di troppo")
        return work()

    # Each level gives back a function, so that IF works out only the branch it needs.
    def compare(self) -> Callable[[], Any]:
        left = self.join()
        while op := self.take("=", "<>", "<=", ">=", "<", ">"):
            left = self._compared(op, left, self.join())
        return left

    @staticmethod
    def _compared(op: str, a: Callable[[], Any], b: Callable[[], Any]) -> Callable[[], Any]:
        def work() -> bool:
            x, y = _one(a()), _one(b())
            x, y = ("" if isinstance(y, str) else 0) if x is None else x, ("" if isinstance(x, str) else 0) if y is None else y
            if isinstance(x, str) != isinstance(y, str):
                return _COMPARE[op](isinstance(x, str), isinstance(y, str))  # any text comes after any number
            return _COMPARE[op](x.lower(), y.lower()) if isinstance(x, str) else _COMPARE[op](x, y)
        return work

    def join(self) -> Callable[[], Any]:
        left = self.add()
        while self.take("&"):
            left = (lambda a, b: lambda: _text(a()) + _text(b()))(left, self.add())
        return left

    def add(self) -> Callable[[], Any]:
        left = self.multiply()
        while op := self.take("+", "-"):
            left = (lambda a, b, s: lambda: _number(a()) + s * _number(b()))(left, self.multiply(), 1 if op == "+" else -1)
        return left

    def multiply(self) -> Callable[[], Any]:
        left = self.power()
        while op := self.take("*", "/"):
            right = self.power()
            left = (lambda a, b: lambda: _number(a()) * _number(b()))(left, right) if op == "*" else (lambda a, b: lambda: _divide(_number(a()), _number(b())))(left, right)
        return left

    def power(self) -> Callable[[], Any]:
        left = self.sign()
        while self.take("^"):
            left = (lambda a, b: lambda: _number(a()) ** _number(b()))(left, self.sign())
        return left

    def sign(self) -> Callable[[], Any]:
        if op := self.take("-", "+"):
            inner = self.sign()
            return (lambda: -_number(inner())) if op == "-" else inner
        value = self.value()
        while self.take("%"):
            value = (lambda a: lambda: _number(a()) / 100)(value)
        return value

    def value(self) -> Callable[[], Any]:
        kind, text = self.next()
        self.at += 1
        if kind == "number":
            return lambda: float(text)
        if kind == "text":
            return lambda: text[1:-1].replace('""', '"')
        if kind == "ref":
            return self.reference(text)
        if kind == "op" and text == "(":
            inner = self.compare()
            if not self.take(")"):
                raise SyntaxError("manca una parentesi chiusa")
            return inner
        if kind == "op" and text == "{":
            raise Unknown
        if kind == "name" and self.take("("):
            return self.call(text.upper())
        if kind == "name":
            if text.upper() in ("TRUE", "FALSE"):
                return lambda: text.upper() == "TRUE"
            raise SyntaxError(f"«{text}» non è una cella né una funzione")
        raise SyntaxError("è incompleta" if kind == "end" else f"«{text}» è fuori posto")

    def call(self, name: str) -> Callable[[], Any]:
        args: list[Callable[[], Any]] = []
        if not self.take(")"):
            while True:
                args.append((lambda: None) if self.next() in (("op", ","), ("op", ")")) else self.compare())
                if self.take(")"):
                    break
                if not self.take(","):
                    raise SyntaxError("manca una parentesi chiusa")
        if not _known(name):
            raise SyntaxError(f"la funzione {name} non esiste in Excel")
        if name == "IF":
            return lambda: args[1]() if _one(args[0]()) else args[2]() if len(args) > 2 else False
        if name == "IFERROR":
            return lambda: self._or_else(args[0], args[1])
        work = _FUNCTIONS.get(name)
        if work is None:
            return self._only_excel

        def run() -> Any:
            values = [arg() for arg in args]
            try:
                return work(*values)
            except (TypeError, OverflowError, ValueError, AttributeError):
                raise Fault("#VALUE!") from None
        return run

    @staticmethod
    def _only_excel() -> Any:
        raise Unknown

    @staticmethod
    def _or_else(first: Callable[[], Any], other: Callable[[], Any]) -> Any:
        try:
            return first()
        except Fault:
            return other()

    def reference(self, text: str) -> Callable[[], Any]:
        sheet, _, cells = text.rpartition("!")
        ends = [re.fullmatch(r"([A-Za-z]+)(\d*)", part) for part in cells.replace("$", "").split(":")]
        columns = sorted(_column(m[1]) for m in ends)  # type: ignore[index]
        rows = sorted(int(m[2] or 0) for m in ends)  # type: ignore[index]
        area = lambda: self.get(sheet.strip("'").replace("''", "'"), rows[0], columns[0], rows[-1], columns[-1])  # noqa: E731
        return area if ":" in cells else lambda: area()[0][0]


def evaluate(sheets: dict[str, dict[tuple[int, int], Any]]) -> dict[tuple[str, int, int], Any]:
    """The value of every formula (texts that start with "="). A `Fault` or `SyntaxError` for a wrong one, `Unknown` for one only Excel can work out."""
    done: dict[tuple[str, int, int], Any] = {}
    busy: set[tuple[str, int, int]] = set()
    names = {name.lower(): name for name in sheets}
    last_row = {name: max((row for row, _ in cells), default=1) for name, cells in sheets.items()}

    def value(sheet: str, row: int, column: int) -> Any:
        raw = sheets[sheet].get((row, column))
        if not (isinstance(raw, str) and raw.startswith("=")):
            return _serial(raw)
        key = (sheet, row, column)
        if key in busy:
            raise Fault("riferimento circolare")
        if key not in done:
            busy.add(key)

            def get(other: str, top: int, left: int, bottom: int, right: int) -> list[list[Any]]:
                name = names.get(other.lower()) if other else sheet
                if name is None:
                    raise Fault(f"#REF! (il foglio «{other}» non c'è)")
                if not top:
                    top, bottom = 1, last_row[name]  # a whole column
                return [[value(name, r, c) for c in range(left, right + 1)] for r in range(top, min(bottom, max(top, last_row[name])) + 1)]
            try:
                found = _one(_Reader(raw, get).whole())
                done[key] = Fault("#NUM!") if isinstance(found, complex) or (isinstance(found, float) and not math.isfinite(found)) else found
            except (Fault, SyntaxError, Unknown) as exc:
                done[key] = exc
            except (OverflowError, ZeroDivisionError, RecursionError):
                done[key] = Fault("#NUM!")
            finally:
                busy.discard(key)
        if isinstance(done[key], (Fault, SyntaxError, Unknown)):
            raise done[key] if isinstance(done[key], (Fault, Unknown)) else Fault("#NAME?")
        return done[key]

    for sheet, cells in sheets.items():
        for (row, column), raw in cells.items():
            if isinstance(raw, str) and raw.startswith("="):
                try:
                    value(sheet, row, column)
                except (Fault, Unknown):
                    pass
    return done
