# C05, the bridges' published figures, read from docs/research/bridges.md (the one place they live)
"""``load`` reads every figure of ``docs/research/bridges.md``: each row of its tables whose first cell is an id in
backticks (``| `bb.west.main_span` |... |``) is one figure, with its value as published, its unit, and its value in
metres (or a count, or a colour) in the ``use`` column. The build takes its figures from here and the tests take
their expected values from here, so a figure is written once, beside its sources, and nothing in the code repeats it.

 facts = load
 facts.m("bb.west.main_span") # 704.1 (metres)
 facts.n("bb.west.towers") # 4 (a count)
 facts.colour("bb.west.colour") # "#8d9399"
 facts.get("bb.west.main_span") # the whole row: figure, value, unit, use, sources, note
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from californiaworld import config

DOC = config.ROOT / "docs" / "research" / "bridges.md"
ROW = re.compile(r"^\|\s*`([a-z0-9_.]+)`\s*\|(.*)\|\s*$")
COLUMNS = ("figure", "value", "unit", "use", "source", "second", "note")


@dataclass(frozen=True)
class Fact:
    id: str
    figure: str
    value: str
    unit: str
    use: str
    source: str
    second: str
    note: str


class Facts:
    def __init__(self, rows: dict[str, Fact]):
        self.rows = rows

    def get(self, key: str) -> Fact:
        if key not in self.rows:
            raise KeyError(f"{key}: not a figure of docs/research/bridges.md")
        return self.rows[key]

    def __contains__(self, key: str) -> bool:
        return key in self.rows

    def m(self, key: str) -> float:
        """A length or height in metres (the ``use`` column)."""
        use = self.get(key).use.replace(",", "")
        try:
            return float(use)
        except ValueError:
            raise ValueError(f"{key}: its use column ({use!r}) is not a number of metres") from None

    def n(self, key: str) -> int:
        """A count (the ``use`` column)."""
        use = self.get(key).use.replace(",", "")
        try:
            return int(round(float(use)))
        except ValueError:
            raise ValueError(f"{key}: its use column ({use!r}) is not a count") from None

    def colour(self, key: str) -> str:
        """A colour, as #rrggbb (the ``use`` column)."""
        use = self.get(key).use.strip()
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", use):
            raise ValueError(f"{key}: its use column ({use!r}) is not a #rrggbb colour")
        return use.lower()


def parse(text: str) -> Facts:
    rows: dict[str, Fact] = {}
    for line in text.splitlines():
        m = ROW.match(line.strip())
        if not m:
            continue
        cells = [c.strip() for c in m.group(2).split("|")]
        cells += [""] * (len(COLUMNS) - len(cells))
        key = m.group(1)
        if key in rows:
            raise ValueError(f"{key}: written twice in docs/research/bridges.md")
        rows[key] = Fact(key, *cells[:len(COLUMNS)])
    return Facts(rows)


def load(path: Path = DOC) -> Facts:
    return parse(path.read_text(encoding="utf-8"))
