"""Parse an Excel formula into the cells it reads and the numbers typed into it."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

RANGE_CAP = 5000  # expanding a bigger range would bloat the graph; flag it instead

_REF = re.compile(
    r"(?:(?:'(?P<qsheet>[^']+)'|(?P<sheet>[A-Za-z0-9_.\[\]]+))!)?"
    r"\$?(?P<c1>[A-Z]{1,3})\$?(?P<r1>\d+)"
    r"(?::\$?(?P<c2>[A-Z]{1,3})\$?(?P<r2>\d+))?"
    r"(?![A-Za-z0-9_(])"  # not part of a longer name or a function call like LOG10(
)
_FUNC = re.compile(r"[A-Z][A-Z0-9.]*\(")
# A typed number used in arithmetic: an operator on at least one side
_LITERAL = re.compile(r"(?<=[*/+\-^])\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?=[*/+\-^])")


@dataclass
class Parsed:
    refs: list[tuple[str, str]] = field(default_factory=list)
    literals: list[float] = field(default_factory=list)
    capped: bool = False


def col_to_num(col: str) -> int:
    n = 0
    for ch in col:
        n = n * 26 + ord(ch) - 64
    return n


def num_to_col(n: int) -> str:
    s = ""
    while n:
        n, m = divmod(n - 1, 26)
        s = chr(65 + m) + s
    return s


def parse_formula(formula: str, sheet: str, sheets: set[str]) -> Parsed:
    out = Parsed()
    text = re.sub(r'"[^"]*"', '""', formula)  # drop string literals
    blanked = list(text)
    for m in _REF.finditer(text):
        if m.start() > 0 and (text[m.start() - 1].isalnum() or text[m.start() - 1] == "_"):
            continue  # inside a longer identifier
        ref_sheet = m.group("qsheet") or m.group("sheet")
        for i in range(m.start(), m.end()):
            blanked[i] = " "
        if ref_sheet is not None and ref_sheet not in sheets:
            continue  # external workbook or unknown sheet: never invent an edge
        target = ref_sheet or sheet
        c1, r1 = col_to_num(m.group("c1")), int(m.group("r1"))
        if m.group("c2"):
            c2, r2 = col_to_num(m.group("c2")), int(m.group("r2"))
            size = (abs(c2 - c1) + 1) * (abs(r2 - r1) + 1)
            if size > RANGE_CAP:
                out.capped = True
                continue
            for c in range(min(c1, c2), max(c1, c2) + 1):
                for r in range(min(r1, r2), max(r1, r2) + 1):
                    out.refs.append((target, f"{num_to_col(c)}{r}"))
        else:
            out.refs.append((target, f"{m.group('c1')}{m.group('r1')}"))
    rest = _FUNC.sub(lambda m: " " * len(m.group(0)), "".join(blanked))
    for m in _LITERAL.finditer(rest):
        out.literals.append(float(m.group(1) or m.group(2)))
    return out
