"""Workbook checks: surface ignored inputs and hardcoded numbers before editing."""
from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass

from cellwise.graph import Store
from cellwise.refs import col_to_num

_ADDR = re.compile(r"^([A-Z]+)(\d+)$")


@dataclass
class Risk:
    kind: str            # "input_ignored" | "hardcoded_on_path"
    cell: str            # "Sheet!A1"
    label: str           # same label rules as impact (row label · column label, else the address)
    detail: str          # one plain-English sentence
    evidence: dict
    totals: list[str]    # keys of the final totals involved, sorted


def _pos(addr: str) -> tuple[int, int]:
    m = _ADDR.match(addr)
    return (int(m.group(2)), col_to_num(m.group(1))) if m else (0, 0)


def _label(cell: dict) -> str:
    return " · ".join(p for p in (cell["row_label"], cell["col_label"]) if p) or cell["addr"]


def _num_key(n: float) -> str:
    f = float(n)
    return str(int(f)) if math.isfinite(f) and f.is_integer() else repr(f)


def _find_ignored_match(v: float, row_formulas: list[dict]):
    targets = (
        ("x", v),
        ("1+x", 1.0 + v),
        ("1-x", 1.0 - v),
        ("x*100", v * 100.0),
        ("x/100", v / 100.0),
    )
    for f in row_formulas:
        for lit in f["lits"] or ():
            for rel, target in targets:
                if abs(lit - target) <= 1e-9:
                    return f, lit, rel
    return None


def risks(store: Store) -> list[Risk]:
    """Return workbook risks ordered by input_ignored first, then hardcoded_on_path, each by position."""
    cells = store.cells_overview()
    # the graph walk happens in Relate: one batched SHORTEST query for every formula cell
    totals = store.totals_for([c["key"] for c in cells if c["formula"]])
    totals_for = totals.__getitem__

    pos_by_key = {c["key"]: _pos(c["addr"]) for c in cells}
    ordered = sorted(cells, key=lambda c: (c["sheet"], *pos_by_key[c["key"]]))

    formulas_by_row: dict[tuple[str, int], list[dict]] = defaultdict(list)
    lit_index: dict[str, set[str]] = defaultdict(set)
    for c in ordered:
        if not c["formula"]:
            continue
        row, _ = pos_by_key[c["key"]]
        formulas_by_row[(c["sheet"], row)].append(c)
        for n in c["lits"] or ():
            if n not in (0, 1):
                lit_index[_num_key(n)].add(c["key"])

    ignored: list[Risk] = []
    hardcoded: list[Risk] = []

    for c in ordered:
        if not c["formula"] and c["num"] is not None and c["num"] not in (0, 1) and not c["feeds_out"]:
            v = float(c["num"])
            row, _ = pos_by_key[c["key"]]
            match = _find_ignored_match(v, formulas_by_row.get((c["sheet"], row), []))
            if match is not None:
                f, lit, rel = match
                ignored.append(
                    Risk(
                        kind="input_ignored",
                        cell=c["key"],
                        label=_label(c),
                        detail=(
                            f"{c['addr']} holds {_num_key(v)}, but {f['addr']} uses a typed-in "
                            f"{_num_key(lit)} ({rel}) instead, so changing {c['addr']} moves nothing"
                        ),
                        evidence={
                            "value": v,
                            "typed_number": float(lit),
                            "relation": rel,
                            "used_instead_in": f["key"],
                        },
                        totals=totals_for(f["key"]),
                    )
                )

    lit_sorted = {nk: sorted(ks) for nk, ks in lit_index.items()}

    for f in ordered:
        if not f["formula"]:
            continue
        non_trivial = [n for n in (f["lits"] or ()) if n not in (0, 1)]
        if not non_trivial:
            continue
        f_totals = totals_for(f["key"])
        if not f_totals:
            continue
        also_in: dict[str, list[str]] = {}
        for n in non_trivial:
            nk = _num_key(n)
            if nk in also_in:
                continue
            others = [k for k in lit_sorted[nk] if k != f["key"]]
            if others:
                also_in[nk] = others
        nums = ", ".join(_num_key(n) for n in non_trivial)
        if f["feeds_out"]:
            targets = ", ".join(t.split("!")[-1] for t in f_totals)
            detail = f"{f['addr']} has typed-in {nums} on the way to {targets}"
        else:
            detail = f"{f['addr']} is a total with typed-in {nums}"
        hardcoded.append(
            Risk(
                kind="hardcoded_on_path",
                cell=f["key"],
                label=_label(f),
                detail=detail,
                evidence={"typed_numbers": non_trivial, "also_in": also_in},
                totals=f_totals,
            )
        )

    return ignored + hardcoded
