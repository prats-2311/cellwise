"""Parse an Excel formula into the cells it reads and the numbers typed into it."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

RANGE_CAP = 5000  # expanding a bigger range would bloat the graph; flag it instead

_REF = re.compile(
    r"(?:(?:'(?P<qsheet>[^']+)'|(?P<sheet>[A-Za-z0-9_.\[\]]+))!)?"
    r"(?P<ac1>\$?)(?P<c1>[A-Z]{1,3})(?P<ar1>\$?)(?P<r1>\d+)"
    r"(?::(?P<ac2>\$?)(?P<c2>[A-Z]{1,3})(?P<ar2>\$?)(?P<r2>\d+))?"
    r"(?![A-Za-z0-9_(])"  # not part of a longer name or a function call like LOG10(
)
_FUNC = re.compile(r"[A-Z][A-Z0-9.]*\(")
# A typed number used in arithmetic: an operator on at least one side
_LITERAL = re.compile(r"(?<=[*/+\-^])\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?=[*/+\-^])")
_CELL_ADDR = re.compile(r"\$?([A-Z]{1,3})\$?(\d+)$")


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


def literal_spans(formula: str) -> list[tuple[int, int]]:
    """Character (start, end) spans of typed-in numbers in `formula`, matching parse_formula."""
    text = re.sub(r'"[^"]*"', lambda m: '"' + " " * (len(m.group(0)) - 2) + '"', formula)
    blanked = list(text)
    for m in _REF.finditer(text):
        if m.start() > 0 and (text[m.start() - 1].isalnum() or text[m.start() - 1] == "_"):
            continue
        for i in range(m.start(), m.end()):
            blanked[i] = " "
    rest = _FUNC.sub(lambda m: " " * len(m.group(0)), "".join(blanked))
    spans: list[tuple[int, int]] = []
    for m in _LITERAL.finditer(rest):
        grp = 1 if m.group(1) is not None else 2
        spans.append((m.start(grp), m.end(grp)))
    return spans


def replace_literal(formula: str, index: int, new: float | str) -> str:
    """Replace the `index`-th typed-in number literal in `formula`."""
    start, end = literal_spans(formula)[index]
    rep = new if isinstance(new, str) else format(float(new), ".10g")
    return formula[:start] + rep + formula[end:]


def _rc_part(col_str: str, row_str: str, abs_c: bool, abs_r: bool, base_col: int, base_row: int) -> str:
    r, c = int(row_str), col_to_num(col_str)
    r_part = f"R{r}" if abs_r else ("R" if r == base_row else f"R[{r - base_row}]")
    c_part = f"C{c}" if abs_c else ("C" if c == base_col else f"C[{c - base_col}]")
    return f"{r_part}{c_part}"


def to_r1c1(formula: str, addr: str) -> str:
    """Rewrite A1 references in `formula` relative to `addr` in R1C1 notation."""
    m_addr = _CELL_ADDR.match(addr)
    if not m_addr:
        raise ValueError(f"invalid cell address: {addr!r}")
    base_col, base_row = col_to_num(m_addr.group(1)), int(m_addr.group(2))
    masked = re.sub(r'"[^"]*"', lambda m: '"' + " " * (len(m.group(0)) - 2) + '"', formula)
    parts: list[str] = []
    pos = 0
    for m in _REF.finditer(masked):
        if m.start() > 0 and (masked[m.start() - 1].isalnum() or masked[m.start() - 1] == "_"):
            continue
        parts.append(formula[pos:m.start()])
        if m.group("qsheet") is not None:
            prefix = f"'{m.group('qsheet')}'!"
        elif m.group("sheet") is not None:
            prefix = f"{m.group('sheet')}!"
        else:
            prefix = ""
        start_rc = _rc_part(m.group("c1"), m.group("r1"), bool(m.group("ac1")), bool(m.group("ar1")), base_col, base_row)
        if m.group("c2"):
            end_rc = _rc_part(m.group("c2"), m.group("r2"), bool(m.group("ac2")), bool(m.group("ar2")), base_col, base_row)
            parts.append(f"{prefix}{start_rc}:{end_rc}")
        else:
            parts.append(f"{prefix}{start_rc}")
        pos = m.end()
    parts.append(formula[pos:])
    return "".join(parts)


_APOS_SHEET = re.compile(r"'([^'!]*'[^!]*?)'!\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?")
_DYNAMIC = re.compile(r"\b(INDIRECT|OFFSET)\(", re.I)
_WHOLE = re.compile(r"(?<![A-Za-z0-9_$])\$?[A-Z]{1,3}:\$?[A-Z]{1,3}(?![A-Za-z0-9_(])|(?<![A-Za-z0-9_$])\$?\d+:\$?\d+(?![0-9])")
_NAME = re.compile(r"(?<![A-Za-z0-9_.$#\\])[A-Za-z_\\][A-Za-z0-9_.]*(?![A-Za-z0-9_.(!])")


def untraced(formula: str, sheets: set[str]) -> list[str]:
    """What in a formula Cellwise cannot turn into a link: the reason it would miss what the formula reads."""
    text = re.sub(r'"[^"]*"', '""', formula or "")
    out: list[str] = []
    for m in _APOS_SHEET.finditer(text):  # 'Edison Int'l '!Q8: the parser cannot read a sheet name with an apostrophe
        out.append(f"the sheet '{m.group(1)}', whose name has an apostrophe")
        text = text[:m.start()] + " " * (m.end() - m.start()) + text[m.end():]
    if "#REF!" in text.upper():
        out.append("a broken reference (#REF!)")
    for m in _DYNAMIC.finditer(text):
        out.append(f"{m.group(1).upper()}, which picks its cells only when Excel runs it")
    blanked = list(text)
    for m in _WHOLE.finditer(text):
        out.append(f"the whole-{'column' if m.group(0).lstrip('$')[0].isalpha() else 'row'} range {m.group(0)}")
        blanked[m.start():m.end()] = " " * (m.end() - m.start())
    text = "".join(blanked)
    for m in _REF.finditer(text):
        if m.start() > 0 and (text[m.start() - 1].isalnum() or text[m.start() - 1] == "_"):
            continue
        ref_sheet = m.group("qsheet") or m.group("sheet")
        if ref_sheet is not None and ref_sheet not in sheets:
            out.append(f"another workbook ({ref_sheet})" if "[" in ref_sheet else f"a sheet that is not in this file ({ref_sheet})")
        blanked[m.start():m.end()] = " " * (m.end() - m.start())
    rest = _FUNC.sub(lambda m: " " * len(m.group(0)), "".join(blanked))
    rest = re.sub(r"'[^']*'!|[A-Za-z0-9_.\[\]]+!", " ", rest)  # sheet prefixes already judged above
    for m in _NAME.finditer(rest):
        word = m.group(0)
        if word.upper() in ("TRUE", "FALSE") or re.fullmatch(r"[Ee]", word):
            continue
        out.append(f"the name {word}, defined elsewhere in the workbook")
    return list(dict.fromkeys(out))
