# in-memory spreadsheet for FakeCalcVM: A1 parsing, the pilot formula subset, calc_ops op semantics, xlsx save with cached values (C-2)
"""The workbook behind ``FakeCalcVM`` (harness C-2: "formula values computed for the pilot subset so saved
files carry values").

Semantics follow ``vm/calc_ops.py`` 2.0 for the cells an op touches:

- ``write_range``: rows split on newlines, cells on tabs; ``=`` starts a formula in Excel syntax; a
 number-looking cell is a number; ``'x`` is the text ``x``; ``""`` clears the cell.
- ``fill_down``: Ctrl+D (FillMode SIMPLE): the first cell gets the formula and every cell below gets it
 with its relative row references moved by the row offset.
- ``sort_range``: rows move with their formulas, and a formula's relative references move with its row
 (Excel semantics, ``UpdateReferenceOnSort`` false).
- Values are computed for numbers, cell and range references (also on other sheets), ``+ - * / ^``,
 unary minus, parentheses, quoted strings, and ``SUM``, ``SUMIF``, ``AVERAGE``, ``MIN``, ``MAX``,
 ``COUNT``, ``ROUND``, ``ABS``. A syntax error is an op failure with nothing written, as in calc_ops.

Numbers are kept as Python ``int`` when integral and ``float`` otherwise, so a saved file and the gold
compare equal under pandas.
"""

from __future__ import annotations

import copy
import io
import math
import re
import zipfile
from dataclasses import dataclass
from typing import Any, Iterable, Optional, Union

import openpyxl

__all__ = [
    "FormulaError",
    "OpError",
    "col2idx",
    "idx2col",
    "a1",
    "a1_range",
    "split_sheet",
    "parse_range",
    "Workbook",
]

Number = Union[int, float]
CellValue = Union[Number, str]

MAX_WRITE_CELLS = 2000
MAX_FILL_CELLS = 2000
FILL_SLACK_ROWS = 200
MAX_SORT_CELLS = 20000
MAX_READ_CELLS = 200
GRADED = {"Orders": "A1:F13", "Summary": "A1:B5"}

_NUM_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
_CELL_RE = re.compile(r"^\$?([A-Za-z]{1,3})\$?([0-9]+)$")
_COLONLY_RE = re.compile(r"^\$?([A-Za-z]{1,3})$")
_BAD_SHEET_CHARS = set("[]*?:/\\")


class OpError(Exception):
    """An op failure: the reply is ``{ok: false, error: <message>}`` (calc_ops ``OpError``)."""

    def __init__(self, msg: str, **extra: Any) -> None:
        super().__init__(msg)
        self.extra = extra


class FormulaError(Exception):
    """A formula that does not parse (calc_ops reports ``formula syntax error``)."""


# ============================================================================================ A1


def col2idx(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def idx2col(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, rem = divmod(i - 1, 26)
        s = chr(65 + rem) + s
    return s


def a1(c: int, r: int) -> str:
    return f"{idx2col(c)}{r + 1}"


def a1_range(c0: int, r0: int, c1: int, r1: int) -> str:
    return a1(c0, r0) if (c0, r0) == (c1, r1) else f"{a1(c0, r0)}:{a1(c1, r1)}"


def split_sheet(ref: str) -> tuple[Optional[str], str]:
    ref = ref.strip()
    if "!" in ref:
        sheet, rest = ref.rsplit("!", 1)
        sheet = sheet.strip()
        if len(sheet) >= 2 and sheet[0] == "'" and sheet[-1] == "'":
            sheet = sheet[1:-1].replace("''", "'")
        return sheet, rest.strip()
    return None, ref


def parse_range(ref: str) -> tuple[Optional[str], int, int, int, int]:
    """``[Sheet!]A1[:B2]`` (also whole columns ``F:F`` limited to 1048576 rows) -> (sheet, c0, r0, c1, r1)."""
    sheet, rest = split_sheet(ref)
    parts = rest.split(":")
    if len(parts) > 2 or not parts[0]:
        raise OpError(f"bad_argument: not an A1 range: {ref!r}")

    def cell(p: str) -> tuple[int, Optional[int]]:
        m = _CELL_RE.match(p.strip())
        if m:
            return col2idx(m.group(1)), int(m.group(2)) - 1
        m = _COLONLY_RE.match(p.strip())
        if m:
            return col2idx(m.group(1)), None
        raise OpError(f"bad_argument: not an A1 range: {ref!r}")

    c0, r0 = cell(parts[0])
    c1, r1 = cell(parts[1]) if len(parts) == 2 else (c0, r0)
    if r0 is None or r1 is None:
        r0, r1 = 0, 1048575
    if c1 < c0:
        c0, c1 = c1, c0
    if r1 < r0:
        r0, r1 = r1, r0
    return sheet, c0, r0, c1, r1


def qsheet(name: str) -> str:
    return name if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name) else "'%s'" % name.replace("'", "''")


def _num(text: str) -> Number:
    v = float(text)
    return int(v) if v.is_integer() and "e" not in text.lower() and "." not in text else v


def _clean(v: Any) -> Any:
    """Integral floats become int (the xlsx and pandas see the same type the gold has)."""
    if isinstance(v, float) and math.isfinite(v) and v.is_integer():
        return int(v)
    return v


def display(v: Any) -> str:
    """Calc's ``getString`` of a value."""
    if v is None or v == "":
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        v = _clean(v)
        if isinstance(v, int):
            return str(v)
        return ("%.10g" % v)
    return str(v)


# ============================================================================================ formulas

_TOKEN_RE = re.compile(
    r"""\s*(?:
        (?P<num>\d+(?:\.\d*)?(?:[eE][+-]?\d+)?|\.\d+)
      | (?P<str>"(?:[^"]|"")*")
      | (?P<ref>(?:(?:'(?:[^']|'')+'|[A-Za-z_][A-Za-z0-9_]*)!)?\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?)
      | (?P<func>[A-Za-z][A-Za-z0-9.]*)\s*\(
      | (?P<op><=|>=|<>|[-+*/^(),:=<>&])
    )""",
    re.VERBOSE,
)

_FUNCS = {"SUM", "SUMIF", "AVERAGE", "MIN", "MAX", "COUNT", "ROUND", "ABS"}


@dataclass(frozen=True)
class _Tok:
    kind: str
    text: str
    pos: int


def _tokenize(src: str) -> list[_Tok]:
    out: list[_Tok] = []
    pos = 0
    while pos < len(src):
        if src[pos:].strip() == "":
            break
        m = _TOKEN_RE.match(src, pos)
        if not m or m.end() == pos:
            raise FormulaError(f"unexpected character at {pos}: {src[pos:pos + 10]!r}")
        kind = m.lastgroup or ""
        text = m.group(kind)
        out.append(_Tok(kind, text, m.start(kind)))
        pos = m.end()
    return out


class _Range:
    def __init__(self, sheet: Optional[str], c0: int, r0: int, c1: int, r1: int) -> None:
        self.sheet, self.c0, self.r0, self.c1, self.r1 = sheet, c0, r0, c1, r1

    def cells(self) -> Iterable[tuple[int, int]]:
        for r in range(self.r0, self.r1 + 1):
            for c in range(self.c0, self.c1 + 1):
                yield c, r

    def shape(self) -> tuple[int, int]:
        return self.r1 - self.r0 + 1, self.c1 - self.c0 + 1


class _Parser:
    """Recursive descent over the token list; evaluation reads cells through the workbook."""

    def __init__(self, wb: "Workbook", sheet: str, src: str, depth: int) -> None:
        self.wb, self.sheet, self.depth = wb, sheet, depth
        self.toks = _tokenize(src)
        self.i = 0

    def peek(self) -> Optional[_Tok]:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def take(self, text: Optional[str] = None) -> _Tok:
        t = self.peek()
        if t is None or (text is not None and t.text != text):
            raise FormulaError(f"expected {text!r}")
        self.i += 1
        return t

    def parse(self) -> Any:
        v = self.expr()
        if self.peek() is not None:
            raise FormulaError(f"unexpected {self.peek().text!r}")
        return v

    def expr(self) -> Any:
        v = self.term()
        while (t := self.peek()) is not None and t.text in ("+", "-"):
            self.i += 1
            r = self.term()
            v = _arith(v, r, t.text)
        return v

    def term(self) -> Any:
        v = self.power()
        while (t := self.peek()) is not None and t.text in ("*", "/"):
            self.i += 1
            r = self.power()
            v = _arith(v, r, t.text)
        return v

    def power(self) -> Any:
        v = self.unary()
        while (t := self.peek()) is not None and t.text == "^":
            self.i += 1
            v = _arith(v, self.unary(), "^")
        return v

    def unary(self) -> Any:
        t = self.peek()
        if t is not None and t.text in ("-", "+"):
            self.i += 1
            v = self.unary()
            return _arith(0, v, t.text)
        return self.atom()

    def atom(self) -> Any:
        t = self.peek()
        if t is None:
            raise FormulaError("unexpected end of formula")
        if t.kind == "num":
            self.i += 1
            return float(t.text)
        if t.kind == "str":
            self.i += 1
            return t.text[1:-1].replace('""', '"')
        if t.kind == "ref":
            self.i += 1
            return self.ref(t.text)
        if t.kind == "func":
            self.i += 1
            name = t.text.upper()
            if name not in _FUNCS:
                raise FormulaError(f"unknown function {name}")
            args: list[Any] = []
            if self.peek() is not None and self.peek().text == ")":
                self.i += 1
            else:
                while True:
                    args.append(self.expr())
                    nxt = self.take()
                    if nxt.text == ")":
                        break
                    if nxt.text != ",":
                        raise FormulaError(f"expected ',' or ')' in {name}, got {nxt.text!r} (use ',' between arguments: Excel syntax)")
            return self.call(name, args)
        if t.text == "(":
            self.i += 1
            v = self.expr()
            self.take(")")
            return v
        raise FormulaError(f"unexpected {t.text!r}")

    def ref(self, text: str) -> Any:
        sheet, c0, r0, c1, r1 = parse_range(text)
        sheet = self.wb.canonical(sheet) if sheet else self.sheet
        if sheet is None:
            raise FormulaError(f"no sheet named {text.split('!')[0]!r}")
        rng = _Range(sheet, c0, r0, c1, r1)
        if (c0, r0) == (c1, r1):
            return self.wb.value(sheet, c0, r0, self.depth + 1)
        return rng

    def values(self, x: Any) -> list[Any]:
        if isinstance(x, _Range):
            return [self.wb.value(x.sheet, c, r, self.depth + 1) for c, r in x.cells()]
        return [x]

    def call(self, name: str, args: list[Any]) -> Any:
        def nums(xs: Iterable[Any]) -> list[float]:
            out = []
            for a in xs:
                for v in self.values(a):
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        out.append(float(v))
            return out

        if name == "SUM":
            return float(sum(nums(args)))
        if name == "AVERAGE":
            ns = nums(args)
            return sum(ns) / len(ns) if ns else "#DIV/0!"
        if name == "MIN":
            ns = nums(args)
            return min(ns) if ns else 0.0
        if name == "MAX":
            ns = nums(args)
            return max(ns) if ns else 0.0
        if name == "COUNT":
            return float(len(nums(args)))
        if name == "ABS":
            if len(args) != 1:
                raise FormulaError("ABS takes one argument")
            return abs(_as_num(args[0]))
        if name == "ROUND":
            if len(args) not in (1, 2):
                raise FormulaError("ROUND takes one or two arguments")
            digits = int(_as_num(args[1])) if len(args) == 2 else 0
            return float(round(_as_num(args[0]), digits))
        if name == "SUMIF":
            if len(args) not in (2, 3):
                raise FormulaError("SUMIF takes two or three arguments")
            crit_rng, crit = args[0], args[1]
            sum_rng = args[2] if len(args) == 3 else crit_rng
            if not isinstance(crit_rng, _Range) or not isinstance(sum_rng, _Range):
                raise FormulaError("SUMIF needs ranges")
            if crit_rng.shape() != sum_rng.shape():
                return "#VALUE!"
            total = 0.0
            for (c, r), (sc, sr) in zip(crit_rng.cells(), sum_rng.cells()):
                v = self.wb.value(crit_rng.sheet, c, r, self.depth + 1)
                if _criterion(v, crit):
                    s = self.wb.value(sum_rng.sheet, sc, sr, self.depth + 1)
                    if isinstance(s, (int, float)) and not isinstance(s, bool):
                        total += float(s)
            return total
        raise FormulaError(f"unknown function {name}")


def _as_num(v: Any) -> float:
    if isinstance(v, _Range):
        raise FormulaError("a range where a number is needed")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    if v == "" or v is None:
        return 0.0
    if isinstance(v, str) and _NUM_RE.match(v.strip()):
        return float(v)
    raise ValueError("#VALUE!")


def _arith(a: Any, b: Any, op: str) -> Any:
    try:
        x, y = _as_num(a), _as_num(b)
    except ValueError:
        return "#VALUE!"
    if isinstance(a, str) and a.startswith("#"):
        return a
    if isinstance(b, str) and b.startswith("#"):
        return b
    if op == "+":
        return x + y
    if op == "-":
        return x - y
    if op == "*":
        return x * y
    if op == "/":
        return "#DIV/0!" if y == 0 else x / y
    if op == "^":
        return x**y
    raise FormulaError(f"bad operator {op}")


def _criterion(v: Any, crit: Any) -> bool:
    if isinstance(crit, (int, float)):
        return isinstance(v, (int, float)) and float(v) == float(crit)
    text = str(crit)
    m = re.match(r"^(<=|>=|<>|<|>|=)(.*)$", text)
    if m:
        op, rhs = m.groups()
        try:
            rv: Any = float(rhs)
            lv: Any = float(v) if isinstance(v, (int, float)) else None
        except ValueError:
            rv, lv = rhs.lower(), str(v).lower()
        if lv is None:
            return False
        return {
            "=": lv == rv,
            "<>": lv != rv,
            "<": lv < rv,
            ">": lv > rv,
            "<=": lv <= rv,
            ">=": lv >= rv,
        }[op]
    if isinstance(v, (int, float)):
        try:
            return float(v) == float(text)
        except ValueError:
            return False
    return str(v).strip().lower() == text.strip().lower()


_REF_IN_FORMULA = re.compile(
    r"""(?P<str>"(?:[^"]|"")*")|(?P<ref>(?:(?:'(?:[^']|'')+'|[A-Za-z_][A-Za-z0-9_]*)!)?(?P<cd>\$?)(?P<c>[A-Za-z]{1,3})(?P<rd>\$?)(?P<r>\d+)(?![A-Za-z0-9_(]))"""
)


def shift_formula(formula: str, drow: int) -> str:
    """Move the relative row references of a formula by ``drow`` (fill down, sort with rows)."""
    if drow == 0:
        return formula

    def sub(m: re.Match) -> str:
        if m.group("str"):
            return m.group("str")
        text = m.group("ref")
        if m.group("rd"):
            return text
        row = int(m.group("r")) + drow
        if row < 1:
            return "#REF!"
        head = text[: m.start("r") - m.start("ref")]
        return f"{head}{row}"

    return _REF_IN_FORMULA.sub(sub, formula)


# ============================================================================================ workbook


@dataclass
class Sheet:
    name: str
    cells: dict[tuple[int, int], CellValue]


class Workbook:
    """Sheets in order; a cell holds a number, a text or a formula string starting with ``=``."""

    def __init__(self) -> None:
        self.sheets: list[Sheet] = []
        self.active: str = ""
        self.modified = False
        self._cache: dict[tuple[str, int, int], Any] = {}

    # ------------------------------------------------------------------ load and save
    @classmethod
    def from_xlsx(cls, data: bytes) -> "Workbook":
        wb = cls()
        book = openpyxl.load_workbook(io.BytesIO(data))
        for ws in book.worksheets:
            sh = Sheet(ws.title, {})
            for row in ws.iter_rows():
                for cell in row:
                    v = cell.value
                    if v is None or v == "":
                        continue
                    if isinstance(v, bool):
                        v = int(v)
                    if isinstance(v, (int, float)):
                        sh.cells[(cell.column - 1, cell.row - 1)] = _clean(v)
                    else:
                        sh.cells[(cell.column - 1, cell.row - 1)] = str(v)
            wb.sheets.append(sh)
        wb.active = book.active.title if book.active is not None else wb.sheets[0].name
        wb.modified = False
        return wb

    def to_xlsx(self) -> bytes:
        """xlsx bytes with formulas and their cached values, so data_only readers see the values."""
        book = openpyxl.Workbook()
        book.remove(book.active)
        formula_values: list[dict[str, Any]] = []
        for sh in self.sheets:
            ws = book.create_sheet(sh.name)
            fvals: dict[str, Any] = {}
            for (c, r), v in sorted(sh.cells.items(), key=lambda kv: (kv[0][1], kv[0][0])):
                ref = a1(c, r)
                if isinstance(v, str) and v.startswith("=") and len(v) > 1:
                    ws[ref] = v
                    fvals[ref] = self.value(sh.name, c, r)
                else:
                    ws[ref] = v
            formula_values.append(fvals)
        book.active = [s.name for s in self.sheets].index(self.active)
        buf = io.BytesIO()
        book.save(buf)
        return _inject_cached_values(buf.getvalue(), formula_values)

    # ------------------------------------------------------------------ lookup
    def names(self) -> list[str]:
        return [s.name for s in self.sheets]

    def canonical(self, name: Optional[str]) -> Optional[str]:
        if name is None:
            return None
        for s in self.sheets:
            if s.name == name:
                return s.name
        for s in self.sheets:
            if s.name.lower() == name.lower():
                return s.name
        return None

    def sheet(self, name: Optional[str]) -> Sheet:
        canon = self.canonical(name) if name else self.active
        for s in self.sheets:
            if s.name == canon:
                return s
        raise OpError(f"no sheet named {name!r}; sheets: {self.names()}")

    def resolve(self, sheet_arg: Optional[str], ref: str) -> tuple[str, Sheet, int, int, int, int]:
        sheet_in_ref, c0, r0, c1, r1 = parse_range(ref)
        name = sheet_in_ref or sheet_arg
        sh = self.sheet(name)
        return sh.name, sh, c0, r0, c1, r1

    def used_area(self, sh: Sheet) -> tuple[int, int, int, int]:
        if not sh.cells:
            return 0, 0, 0, 0
        cs = [c for c, _ in sh.cells]
        rs = [r for _, r in sh.cells]
        return min(cs), min(rs), max(cs), max(rs)

    def raw(self, sheet: str, c: int, r: int) -> CellValue:
        return self.sheet(sheet).cells.get((c, r), "")

    def value(self, sheet: str, c: int, r: int, depth: int = 0) -> Any:
        """The computed value of a cell ("" when empty); formulas are evaluated with a cache."""
        key = (sheet, c, r)
        if key in self._cache:
            return self._cache[key]
        if depth > 64:
            return "#CIRC!"
        v = self.sheet(sheet).cells.get((c, r), "")
        if isinstance(v, str) and v.startswith("=") and len(v) > 1:
            try:
                out = _Parser(self, sheet, v[1:], depth).parse()
            except FormulaError:
                out = "#NAME?"
            except RecursionError:
                out = "#CIRC!"
            if isinstance(out, _Range):
                out = "#VALUE!"
            v = _clean(out) if isinstance(out, float) else out
        self._cache[key] = v
        return v

    def invalidate(self) -> None:
        self._cache.clear()

    def check_formula(self, sheet: str, formula: str) -> Optional[str]:
        """None if the formula parses, else the syntax error text."""
        try:
            _Parser(self, sheet, formula[1:], 0).parse()
        except FormulaError as e:
            return str(e)
        return None

    def formula_text(self, sheet: str, c: int, r: int) -> str:
        v = self.raw(sheet, c, r)
        if v == "":
            return ""
        if isinstance(v, (int, float)):
            return display(v)
        return str(v)

    # ------------------------------------------------------------------ edits
    def put(self, sh: Sheet, c: int, r: int, text: str) -> str:
        """One typed cell; returns its kind (text, number, formula, empty) like calc_ops ``put``."""
        self.invalidate()
        if text == "":
            sh.cells.pop((c, r), None)
            return "empty"
        if text.startswith("'"):
            sh.cells[(c, r)] = text[1:]
            return "text"
        if text.startswith("=") and len(text) > 1:
            sh.cells[(c, r)] = text
            return "formula"
        if _NUM_RE.match(text.strip()):
            sh.cells[(c, r)] = _num(text.strip())
            return "number"
        sh.cells[(c, r)] = text
        return "text"

    def grid(self, sh: Sheet, c0: int, r0: int, c1: int, r1: int) -> list[list[str]]:
        return [[self.formula_text(sh.name, c, r) for c in range(c0, c1 + 1)] for r in range(r0, r1 + 1)]

    def snapshot(self) -> list[Sheet]:
        return copy.deepcopy(self.sheets)

    def restore(self, sheets: list[Sheet], active: str) -> None:
        self.sheets = sheets
        self.active = active
        self.invalidate()

    # ------------------------------------------------------------------ calc_ops ops
    def op_write_range(self, a: dict) -> dict:
        sheet_name, sh, c0, r0, _, _ = self.resolve(a.get("sheet"), a["top_left"])
        tsv = a.get("tsv", "")
        if not isinstance(tsv, str):
            raise OpError("bad_argument: tsv must be a string")
        tsv = tsv.replace("\r\n", "\n").replace("\r", "\n")
        if tsv.endswith("\n"):
            tsv = tsv[:-1]
        rows = [line.split("\t") for line in tsv.split("\n")]
        width = max(len(r) for r in rows)
        n = sum(len(r) for r in rows)
        if width * len(rows) > MAX_WRITE_CELLS:
            raise OpError("too_large: %d cells (max %d per write_range)" % (width * len(rows), MAX_WRITE_CELLS))
        before = self.grid(sh, c0, r0, c0 + width - 1, r0 + len(rows) - 1)
        saved = self.snapshot()
        kinds = {"text": 0, "number": 0, "formula": 0, "empty": 0}
        syn = []
        for i, row in enumerate(rows):
            for j, txt in enumerate(row):
                k = self.put(sh, c0 + j, r0 + i, txt)
                kinds[k] += 1
                if k == "formula":
                    err = self.check_formula(sheet_name, txt)
                    if err:
                        hint = " (use ',' between arguments: Excel syntax)" if ";" in re.sub(r'"[^"]*"', "", txt) else ""
                        syn.append("%s!%s Err:501 (invalid character) in %s%s" % (qsheet(sheet_name), a1(c0 + j, r0 + i), txt, hint))
        if syn:
            self.restore(saved, self.active)
            raise OpError("formula syntax error: %s; nothing written" % "; ".join(syn[:3]), syntax_errors=syn, restored=True)
        after = self.grid(sh, c0, r0, c0 + width - 1, r0 + len(rows) - 1)
        changed = _diff(sheet_name, before, after, c0, r0)
        if changed:
            self.modified = True
        note = self._activate(sh, a)
        desc = ", ".join("%d %s" % (v, k) for k, v in kinds.items() if v)
        target = "%s!%s" % (qsheet(sheet_name), a1_range(c0, r0, c0 + width - 1, r0 + len(rows) - 1))
        return {"summary": "Wrote %d cell(s) at %s (%s).%s" % (n, target, desc, note), "cells_changed": changed, "warnings": []}

    def op_fill_down(self, a: dict) -> dict:
        sheet_name, sh, c0, r0, c1, r1 = self.resolve(a.get("sheet"), a["range"])
        if c0 != c1:
            raise OpError("bad_argument: fill_down needs a single-column range, got %s" % a["range"])
        formula = a.get("formula")
        if formula is None or str(formula) == "":
            raise OpError("bad_argument: fill_down needs 'formula'")
        formula = str(formula)
        last_used = self.used_area(sh)[3]
        if r1 - r0 + 1 > MAX_FILL_CELLS or r1 > last_used + FILL_SLACK_ROWS:
            raise OpError("too_large: fill_down over %d rows to row %d" % (r1 - r0 + 1, r1 + 1))
        if formula.startswith("=") and len(formula) > 1:
            err = self.check_formula(sheet_name, formula)
            if err:
                raise OpError("formula syntax error: %s!%s Err:501 (invalid character) in %s; nothing written" % (qsheet(sheet_name), a1(c0, r0), formula), restored=True)
        before = self.grid(sh, c0, r0, c1, r1)
        for i, r in enumerate(range(r0, r1 + 1)):
            text = shift_formula(formula, i) if formula.startswith("=") else formula
            self.put(sh, c0, r, text)
        changed = _diff(sheet_name, before, self.grid(sh, c0, r0, c1, r1), c0, r0)
        if changed:
            self.modified = True
        note = self._activate(sh, a)
        tgt = "%s!%s" % (qsheet(sheet_name), a1_range(c0, r0, c1, r1))
        return {"summary": "Filled %s down %s (%d cells).%s" % (formula, tgt, r1 - r0 + 1, note), "cells_changed": changed, "warnings": []}

    def op_sort_range(self, a: dict) -> dict:
        sheet_name, sh, c0, r0, c1, r1 = self.resolve(a.get("sheet"), a["range"])
        has_header = _bool_arg(a, "has_header", True)
        order = str(a.get("order", "ascending")).strip().lower()
        orders = {"ascending": True, "asc": True, "a-z": True, "a to z": True, "descending": False, "desc": False, "z-a": False, "z to a": False}
        if order not in orders:
            raise OpError("bad_argument: order must be 'ascending' or 'descending', got %r" % a.get("order"))
        if r1 - r0 < (2 if has_header else 1):
            raise OpError("bad_argument: range %s has too few rows to sort" % a["range"])
        if (c1 - c0 + 1) * (r1 - r0 + 1) > MAX_SORT_CELLS:
            raise OpError("too_large: sort over %d cells (max %d)" % ((c1 - c0 + 1) * (r1 - r0 + 1), MAX_SORT_CELLS))
        key = a.get("key_column", "")
        field: Optional[int] = None
        if (isinstance(key, int) and not isinstance(key, bool)) or (isinstance(key, str) and key.strip().isdigit()):
            k = int(key)
            if 1 <= k <= c1 - c0 + 1:
                field = k - 1
        else:
            key = str(key).strip()
            m = re.match(r"^\$?([A-Za-z]{1,3})\$?$", key)
            if m and c0 <= col2idx(m.group(1)) <= c1:
                field = col2idx(m.group(1)) - c0
            elif has_header:
                for j in range(c1 - c0 + 1):
                    if display(self.value(sheet_name, c0 + j, r0)).strip().lower() == key.lower():
                        field = j
                        break
        if field is None:
            raise OpError("bad_argument: key_column %r is not a column of %s" % (key, a["range"]))
        start = r0 + 1 if has_header else r0
        before = self.grid(sh, c0, r0, c1, r1)
        rows = list(range(start, r1 + 1))

        def sort_key(r: int) -> tuple:
            v = self.value(sheet_name, c0 + field, r)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                return (0, float(v), "")
            if v == "":
                return (2, 0.0, "")
            return (1, 0.0, str(v).lower())

        asc = orders[order]
        keyed = [(sort_key(r), i, r) for i, r in enumerate(rows)]
        filled = [k for k in keyed if k[0][0] != 2]
        empty = [k for k in keyed if k[0][0] == 2]
        filled.sort(key=lambda k: (k[0], k[1]), reverse=not asc)
        if not asc:  # a stable descending sort keeps equal keys in their original order
            groups: dict[tuple, list] = {}
            for k in filled:
                groups.setdefault(k[0], []).append(k)
            filled = [x for kk in sorted(groups, reverse=True) for x in sorted(groups[kk], key=lambda k: k[1])]
        order_rows = [k[2] for k in filled + empty]
        old = {(c, r): sh.cells.get((c, r)) for c in range(c0, c1 + 1) for r in rows}
        for c in range(c0, c1 + 1):
            for r in rows:
                sh.cells.pop((c, r), None)
        for new_r, old_r in zip(rows, order_rows):
            for c in range(c0, c1 + 1):
                v = old[(c, old_r)]
                if v is None:
                    continue
                if isinstance(v, str) and v.startswith("=") and len(v) > 1:
                    v = shift_formula(v, new_r - old_r)
                sh.cells[(c, new_r)] = v
        self.invalidate()
        changed = _diff(sheet_name, before, self.grid(sh, c0, r0, c1, r1), c0, r0)
        if changed:
            self.modified = True
        note = self._activate(sh, a)
        hdr = display(self.value(sheet_name, c0 + field, r0)) if has_header else ""
        s = "Sorted %s!%s by column %s%s, %s%s." % (
            qsheet(sheet_name), a1_range(c0, r0, c1, r1), idx2col(c0 + field), (" (%s)" % hdr) if hdr else "",
            "ascending" if asc else "descending", ", header kept" if has_header else "")
        return {"summary": s + note, "cells_changed": changed}

    def check_sheet_name(self, name: str, ignore: Optional[str] = None) -> None:
        if not name.strip() or len(name) > 31 or any(ch in _BAD_SHEET_CHARS for ch in name) or name.startswith("'") or name.endswith("'"):
            raise OpError("bad_argument: invalid sheet name %r (1-31 chars, none of []*?:/\\ , no leading/trailing ')" % name)
        clash = [s for s in self.names() if s.lower() == name.lower() and s != ignore]
        if clash:
            raise OpError("bad_argument: a sheet named %r already exists" % clash[0])

    def op_add_sheet(self, a: dict) -> dict:
        name = str(a.get("name", ""))
        self.check_sheet_name(name)
        self.sheets.append(Sheet(name, {}))
        self.active = name
        self.modified = True
        self.invalidate()
        n = len(self.sheets)
        return {"summary": "Added sheet %s at position %d of %d; it is now the visible sheet." % (name, n, n), "cells_changed": [], "sheets": self.names()}

    def op_rename_sheet(self, a: dict) -> dict:
        old, new = str(a.get("old", "")), str(a.get("new", ""))
        sh = self.sheet(old)
        old = sh.name
        if old == new:
            return {"summary": "Sheet %s already has that name." % old, "cells_changed": []}
        self.check_sheet_name(new, ignore=old)
        sh.name = new
        if self.active == old:
            self.active = new
        self.modified = True
        self.invalidate()
        return {"summary": "Renamed sheet %s to %s." % (old, new), "cells_changed": [], "sheets": self.names()}

    def op_show_sheet(self, a: dict) -> dict:
        sh = self.sheet(str(a.get("name", "")))
        if self.active == sh.name:
            return {"summary": "Sheet %s is already the visible sheet." % sh.name, "cells_changed": [], "sheet": sh.name}
        self.active = sh.name
        return {"summary": "Switched the view to sheet %s." % sh.name, "cells_changed": [], "sheet": sh.name}

    def _activate(self, sh: Sheet, a: dict) -> str:
        if a.get("activate", True) and self.active != sh.name:
            self.active = sh.name
            return " View switched to sheet %s." % sh.name
        return ""

    def graded_state(self, graded: Optional[dict] = None) -> dict:
        """calc_ops ``_graded_state``: values (UNO doubles for numbers) and formulas of the graded ranges."""
        graded = graded or GRADED
        out: dict[str, Any] = {"sheets": self.names(), "active_sheet": self.active, "modified": self.modified, "ranges": {}}
        for want, ref in graded.items():
            name = self.canonical(want)
            if name is None:
                out["ranges"][want] = None
                continue
            sh = self.sheet(name)
            _, c0, r0, c1, r1 = parse_range(ref)
            vals, forms = [], []
            for r in range(r0, r1 + 1):
                vrow, frow = [], []
                for c in range(c0, c1 + 1):
                    v = self.value(name, c, r)
                    vrow.append(float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else ("" if v is None else v))
                    frow.append(self.formula_text(name, c, r))
                vals.append(vrow)
                forms.append(frow)
            uc0, ur0, uc1, ur1 = self.used_area(sh)
            out["ranges"][want] = {"sheet": name, "range": ref, "values": vals, "formulas": forms, "used": a1_range(uc0, ur0, uc1, ur1)}
        return out

    def state_snapshot(self) -> dict:
        sheets = []
        for sh in self.sheets:
            cells = {}
            for (c, r) in sorted(sh.cells, key=lambda k: (k[1], k[0])):
                raw = sh.cells[(c, r)]
                v = self.value(sh.name, c, r)
                rec: dict[str, Any] = {"v": float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v, "d": display(v)}
                if isinstance(raw, str) and raw.startswith("=") and len(raw) > 1:
                    rec["t"] = "formula"
                    rec["f"] = raw
                    if isinstance(v, str) and v.startswith("#"):
                        rec["err"] = 504
                else:
                    rec["t"] = "number" if isinstance(raw, (int, float)) else "text"
                cells[a1(c, r)] = rec
            uc0, ur0, uc1, ur1 = self.used_area(sh)
            sheets.append({"name": sh.name, "used": a1_range(uc0, ur0, uc1, ur1) if cells else None, "cells": cells, "truncated": False})
        return {"sheets": sheets, "active_sheet": self.active, "modified": self.modified, "url": "file:///home/user/Orders.xlsx"}


def _bool_arg(a: dict, name: str, default: bool) -> bool:
    v = a.get(name, default)
    if isinstance(v, bool):
        return v
    if isinstance(v, str) and v.strip().lower() in ("true", "false"):
        return v.strip().lower() == "true"
    raise OpError("bad_argument: %s must be true or false, got %r" % (name, v))


def _diff(sheet_name: str, before: list[list[str]], after: list[list[str]], c0: int, r0: int) -> list[str]:
    out = []
    for i, (rb, ra) in enumerate(zip(before, after)):
        for j, (b, x) in enumerate(zip(rb, ra)):
            if b != x:
                out.append("%s!%s" % (qsheet(sheet_name), a1(c0 + j, r0 + i)))
    return out


_FORMULA_CELL = re.compile(r'<c r="(?P<ref>[A-Z]+[0-9]+)"(?P<attrs>[^>]*)><f>(?P<f>.*?)</f><v\s*/?>(?:</v>)?</c>')


def _xml_escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _inject_cached_values(data: bytes, per_sheet: list[dict[str, Any]]) -> bytes:
    """openpyxl writes formula cells with an empty ``<v>``; fill in the computed values."""
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            raw = src.read(info.filename)
            m = re.match(r"xl/worksheets/sheet(\d+)\.xml$", info.filename)
            if m and int(m.group(1)) - 1 < len(per_sheet):
                values = per_sheet[int(m.group(1)) - 1]
                text = raw.decode("utf-8")

                def sub(mm: re.Match) -> str:
                    v = values.get(mm.group("ref"), "")
                    attrs = re.sub(r'\s+t="[^"]*"', "", mm.group("attrs"))
                    if isinstance(v, bool):
                        return f'<c r="{mm.group("ref")}"{attrs} t="b"><f>{mm.group("f")}</f><v>{int(v)}</v></c>'
                    if isinstance(v, (int, float)):
                        return f'<c r="{mm.group("ref")}"{attrs}><f>{mm.group("f")}</f><v>{display(v)}</v></c>'
                    if isinstance(v, str) and v.startswith("#"):
                        return f'<c r="{mm.group("ref")}"{attrs} t="e"><f>{mm.group("f")}</f><v>{_xml_escape(v)}</v></c>'
                    return f'<c r="{mm.group("ref")}"{attrs} t="str"><f>{mm.group("f")}</f><v>{_xml_escape(str(v))}</v></c>'

                raw = _FORMULA_CELL.sub(sub, text).encode("utf-8")
            if info.filename == "docProps/core.xml":
                # openpyxl stamps the save time; a fixed stamp keeps saved bytes reproducible (V3.8)
                raw = _CORE_DATES.sub(lambda mm: f"{mm.group(1)}{_FIXED_W3CDTF}{mm.group(3)}", raw.decode("utf-8")).encode("utf-8")
            fixed = zipfile.ZipInfo(info.filename, date_time=_FIXED_ZIP_TIME)
            fixed.compress_type = zipfile.ZIP_DEFLATED
            fixed.external_attr = info.external_attr
            dst.writestr(fixed, raw)
    return out.getvalue()


_FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)
_FIXED_W3CDTF = "2026-01-01T00:00:00Z"
_CORE_DATES = re.compile(r"(<dcterms:(?:created|modified)[^>]*>)([^<]*)(</dcterms:(?:created|modified)>)")
