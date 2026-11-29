"""Turn a workbook into cells and FEEDS edges (a cell feeds every formula that reads it)."""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path

from cellwise.recalc import EvalError, Unsupported, evaluate
from cellwise.refs import col_to_num, parse_formula

_ADDR = re.compile(r"([A-Z]+)(\d+)$")


@dataclass
class Cell:
    key: str
    sheet: str
    addr: str
    formula: str | None = None
    value: float | str | bool | None = None
    literals: list[float] = field(default_factory=list)
    row_label: str | None = None
    col_label: str | None = None

    @property
    def label(self) -> str:
        parts = [p for p in (self.row_label, self.col_label) if p]
        return " · ".join(parts) if parts else self.addr


@dataclass
class WorkbookDoc:
    name: str
    source_sha256: str
    sheets: list[str]
    cells: dict[str, Cell]
    edges: list[tuple[str, str]]
    capped_ranges: list[str] = field(default_factory=list)
    computed: list[str] = field(default_factory=list)


def _is_label(value) -> bool:
    return isinstance(value, str) and len(value.strip()) >= 2 and any(ch.isalpha() for ch in value)


def _rowcol(addr: str) -> tuple[int, int]:
    m = _ADDR.match(addr)
    return int(m.group(2)), col_to_num(m.group(1))


def build(name: str, source_sha256: str, sheets: list[str], raw: list[dict]) -> WorkbookDoc:
    sheet_set = set(sheets)
    cells: dict[str, Cell] = {}
    for c in raw:
        key = f"{c['sheet']}!{c['addr']}"
        formula = c.get("formula") or None
        cells[key] = Cell(key=key, sheet=c["sheet"], addr=c["addr"], formula=formula, value=c.get("value"))

    edges: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    capped: list[str] = []
    for cell in list(cells.values()):
        if not cell.formula:
            continue
        parsed = parse_formula(cell.formula, cell.sheet, sheet_set)
        cell.literals = parsed.literals
        if parsed.capped:
            capped.append(cell.key)
        for ref_sheet, ref_addr in parsed.refs:
            src = f"{ref_sheet}!{ref_addr}"
            if src not in cells:  # referenced but empty: still part of the graph
                cells[src] = Cell(key=src, sheet=ref_sheet, addr=ref_addr)
            edge = (src, cell.key)
            if edge not in seen:
                seen.add(edge)
                edges.append(edge)

    _attach_labels(cells)
    return WorkbookDoc(name, source_sha256, sheets, cells, edges, capped)


def _attach_labels(cells: dict[str, Cell]) -> None:
    """Row label: nearest text to the left; column label: nearest text above."""
    by_sheet: dict[str, dict[tuple[int, int], Cell]] = {}
    for cell in cells.values():
        by_sheet.setdefault(cell.sheet, {})[_rowcol(cell.addr)] = cell
    for grid in by_sheet.values():
        texts = {pos: c.value for pos, c in grid.items() if not c.formula and _is_label(c.value)}
        for (row, col), cell in grid.items():
            left = [(c, v) for (r, c), v in texts.items() if r == row and c < col]
            above = [(r, v) for (r, c), v in texts.items() if c == col and r < row]
            cell.row_label = max(left)[1].strip() if left else None
            cell.col_label = max(above)[1].strip() if above else None


def load_cells_json(path: str | Path) -> WorkbookDoc:
    doc = json.loads(Path(path).read_text())
    wb = doc["workbook"]
    return build(wb["name"], wb["source_sha256"], wb["sheets"], doc["cells"])


def load_xlsx(path: str | Path) -> WorkbookDoc:
    import openpyxl  # only needed for .xlsx input

    path = Path(path)
    data = path.read_bytes()
    formulas = openpyxl.load_workbook(path, data_only=False)
    values = openpyxl.load_workbook(path, data_only=True)
    raw = []
    for ws in formulas.worksheets:
        vs = values[ws.title]
        for row in ws.iter_rows():
            for c in row:
                if c.value is None:
                    continue
                is_formula = isinstance(c.value, str) and c.value.startswith("=")
                cached = vs[c.coordinate].value
                raw.append({
                    "sheet": ws.title,
                    "addr": c.coordinate,
                    "formula": c.value[1:] if is_formula else None,
                    "value": cached if isinstance(cached, (int, float, str, bool)) else None,
                })
    doc = build(path.name, hashlib.sha256(data).hexdigest(), formulas.sheetnames, raw)
    _fill_computed(doc)
    return doc


def _fill_computed(doc: WorkbookDoc) -> None:
    inbound: dict[str, set[str]] = defaultdict(set)
    outbound: dict[str, set[str]] = defaultdict(set)
    for src, dst in doc.edges:
        inbound[dst].add(src)
        outbound[src].add(dst)
    in_deg = {k: len(inbound[k]) for k in doc.cells}
    q = deque(k for k, d in in_deg.items() if d == 0)
    values = {k: c.value for k, c in doc.cells.items()}
    sheets = set(doc.sheets)
    tainted: set[str] = set()
    while q:
        k = q.popleft()
        c = doc.cells[k]
        if c.formula:
            if inbound[k] & tainted:
                tainted.add(k)
            elif c.value is None:
                try:
                    v = evaluate(c.formula, c.sheet, lambda s, a: values.get(f"{s}!{a}"), sheets)
                    c.value = v
                    values[k] = v
                    doc.computed.append(k)
                except (Unsupported, EvalError):
                    tainted.add(k)
        for nxt in outbound[k]:
            in_deg[nxt] -= 1
            if in_deg[nxt] == 0:
                q.append(nxt)


def load_any(path: str | Path) -> WorkbookDoc:
    p = Path(path)
    if p.suffix.lower() == ".json":
        return load_cells_json(p)
    if p.suffix.lower() in (".xlsx", ".xlsm"):
        return load_xlsx(p)
    raise ValueError(
        f"{p.suffix} isn't supported directly; convert legacy .xls with "
        "`node tools/xls_to_cells.mjs <file> <out.json>` or open it in the browser page"
    )
