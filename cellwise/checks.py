"""Workbook checks: run named Cypher smell queries from the Relate vault."""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from cellwise.graph import Smell, Store, load_smells
from cellwise.refs import replace_literal
from cellwise.resources import vault_dir

_REL_ORDER = {"x": 0, "1+x": 1, "1-x": 2, "x*100": 3, "x/100": 4}
_DIR_ORDER = {"row": 0, "column": 1}


@dataclass
class Risk:
    kind: str            # smell name with "-" replaced by "_"
    cell: str            # "Sheet!A1"
    label: str           # same label rules as impact (row label · column label, else the address)
    detail: str          # one plain-English sentence
    evidence: dict
    totals: list[str]    # keys of the final totals involved, sorted


def _num_key(n: float) -> str:
    f = float(n)
    return str(int(f)) if math.isfinite(f) and f.is_integer() else repr(f)


def _format_ignored(rows: list[dict], meta: dict[str, dict], totals: dict[str, list[str]]) -> list[Risk]:
    by_cell: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_cell[r["cell"]].append(r)
    out = []
    for cell_key, candidates in by_cell.items():
        best = min(
            candidates,
            key=lambda r: (
                r["evidence"].get("col", 0),
                r["evidence"].get("lit_idx", 0),
                _REL_ORDER.get(r["evidence"].get("relation", ""), 99),
            ),
        )
        ev = best["evidence"]
        clean_ev = {
            "value": float(ev["value"]),
            "typed_number": float(ev["typed_number"]),
            "relation": ev["relation"],
            "used_instead_in": ev["used_instead_in"],
        }
        c_addr = meta[cell_key]["addr"]
        f_addr = clean_ev["used_instead_in"].split("!")[-1]
        out.append(
            Risk(
                kind="input_ignored",
                cell=cell_key,
                label=meta[cell_key]["label"],
                detail=(
                    f"{c_addr} holds {_num_key(clean_ev['value'])}, but {f_addr} uses a typed-in "
                    f"{_num_key(clean_ev['typed_number'])} ({clean_ev['relation']}) instead, "
                    f"so changing {c_addr} moves nothing"
                ),
                evidence=clean_ev,
                totals=totals.get(clean_ev["used_instead_in"], []),
            )
        )
    return out


def _format_hardcoded(rows: list[dict], meta: dict[str, dict], totals: dict[str, list[str]]) -> list[Risk]:
    lit_index: dict[str, set[str]] = defaultdict(set)
    for r in rows:
        for n in r["evidence"].get("typed_numbers") or ():
            lit_index[_num_key(n)].add(r["cell"])
    lit_sorted = {nk: sorted(ks) for nk, ks in lit_index.items()}

    seen: set[str] = set()
    out = []
    for r in rows:
        cell_key = r["cell"]
        if cell_key in seen:
            continue
        seen.add(cell_key)
        f_totals = totals.get(cell_key, [])
        if not f_totals:
            continue
        non_trivial = [float(n) for n in (r["evidence"].get("typed_numbers") or ())]
        also_in: dict[str, list[str]] = {}
        for n in non_trivial:
            nk = _num_key(n)
            if nk in also_in:
                continue
            others = [k for k in lit_sorted[nk] if k != cell_key]
            if others:
                also_in[nk] = others
        f_addr = meta[cell_key]["addr"]
        nums = ", ".join(_num_key(n) for n in non_trivial)
        if meta[cell_key]["feeds_out"]:
            targets = ", ".join(t.split("!")[-1] for t in f_totals)
            detail = f"{f_addr} has typed-in {nums} on the way to {targets}"
        else:
            detail = f"{f_addr} is a total with typed-in {nums}"
        out.append(
            Risk(
                kind="hardcoded_on_path",
                cell=cell_key,
                label=meta[cell_key]["label"],
                detail=detail,
                evidence={"typed_numbers": non_trivial, "also_in": also_in},
                totals=f_totals,
            )
        )
    return out


def _format_inconsistent(rows: list[dict], meta: dict[str, dict], totals: dict[str, list[str]]) -> list[Risk]:
    by_cell: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_cell[r["cell"]].append(r)
    out = []
    for cell_key, candidates in by_cell.items():
        best = min(candidates, key=lambda r: _DIR_ORDER.get(r["evidence"].get("direction", ""), 99))
        ev = dict(best["evidence"])
        c_addr = meta[cell_key]["addr"]
        a_addr, b_addr = (k.split("!")[-1] for k in ev["neighbours"])
        where = "on either side" if ev["direction"] == "row" else "above and below"
        nf = ev["neighbour_formulas"]
        out.append(
            Risk(
                kind="inconsistent_formula",
                cell=cell_key,
                label=meta[cell_key]["label"],
                detail=f"{c_addr} is {ev['formula']}, but {a_addr} and {b_addr} {where} both follow {nf[0]} / {nf[1]}",
                evidence=ev,
                totals=totals.get(cell_key, []),
            )
        )
    return out


def _format_near_miss(rows: list[dict], meta: dict[str, dict], totals: dict[str, list[str]]) -> list[Risk]:
    by_cell: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_cell[r["cell"]].append(r)
    out = []
    for cell_key, candidates in by_cell.items():
        ev = dict(min(candidates, key=lambda r: _DIR_ORDER.get(r["evidence"].get("direction", ""), 99))["evidence"])
        a_addr, b_addr = (k.split("!")[-1] for k in ev["neighbours"])
        where = "on either side" if ev["direction"] == "row" else "above and below"
        fa, fb = ev["neighbour_formulas"]
        out.append(
            Risk(
                kind="near_miss_number",
                cell=cell_key,
                label=meta[cell_key]["label"],
                detail=(
                    f"{meta[cell_key]['addr']} uses {_num_key(ev['used'])} where {a_addr} and {b_addr} {where} "
                    f"both use {_num_key(ev['expected'])} ({fa} / {fb})"
                ),
                evidence=ev,
                totals=totals.get(cell_key, []),
            )
        )
    return out


def _skipped_run(ev: dict) -> list[str]:
    """The unread numbers running on from either end of the range, nearest first, with no gap."""
    rows = {o["row"]: o["key"] for o in ev.get("outside") or ()}
    below, r = [], ev["bottom_row"] + 1
    while r in rows:
        below.append(rows[r]); r += 1
    above, r = [], ev["top_row"] - 1
    while r in rows:
        above.append(rows[r]); r -= 1
    return list(reversed(above)) + below


def _format_range_short(rows: list[dict], meta: dict[str, dict], totals: dict[str, list[str]]) -> list[Risk]:
    out, seen = [], set()
    for r in rows:
        ev = r["evidence"]
        top, bottom = ev["top"].split("!")[-1], ev["bottom"].split("!")[-1]
        rng = f"{top}:{bottom}"
        skipped = _skipped_run(ev)
        if not skipped or rng not in (ev["formula"] or "").replace("$", "") or (r["cell"], rng) in seen:
            continue  # the formula reads those cells one by one, not as this range
        seen.add((r["cell"], rng))
        first, last = skipped[0].split("!")[-1], skipped[-1].split("!")[-1]
        span, verb = (first, "holds a number") if first == last else (f"{first}:{last}", "hold numbers")
        out.append(Risk(
            kind="range_stops_short",
            cell=r["cell"],
            label=meta[r["cell"]]["label"],
            detail=f"={ev['formula']} reads {rng}, but {span} next to it {verb} no formula reads",
            evidence={"formula": ev["formula"], "range": rng, "skipped": skipped},
            totals=totals.get(r["cell"], []),
        ))
    return out


def _format_generic(smell: Smell, rows: list[dict], meta: dict[str, dict], totals: dict[str, list[str]]) -> list[Risk]:
    seen: set[str] = set()
    out = []
    for r in rows:
        cell_key = r["cell"]
        if cell_key in seen:
            continue
        seen.add(cell_key)
        out.append(
            Risk(
                kind=smell.kind,
                cell=cell_key,
                label=meta[cell_key]["label"],
                detail=smell.title,
                evidence=dict(r.get("evidence") or {}),
                totals=totals.get(cell_key, []),
            )
        )
    return out


def risks(store: Store, vault: str | Path | None = None, *, smells: list[Smell] | None = None) -> list[Risk]:
    """Run every smell query in the vault and return formatted risks ordered by smell then position."""
    smells_list = smells if smells is not None else load_smells(vault or vault_dir())
    raw_by_smell = [(s, store.smell_rows(s)) for s in smells_list]

    meta_keys: set[str] = set()
    total_keys: set[str] = set()
    for smell, rows in raw_by_smell:
        for r in rows:
            meta_keys.add(r["cell"])
            if smell.kind == "input_ignored":
                total_keys.add(r["evidence"]["used_instead_in"])
            else:
                total_keys.add(r["cell"])

    meta = store.cell_meta(sorted(meta_keys))
    totals = store.totals_for(sorted(total_keys))

    out: list[Risk] = []
    for smell, rows in raw_by_smell:
        if smell.kind == "input_ignored":
            formatted = _format_ignored(rows, meta, totals)
        elif smell.kind == "hardcoded_on_path":
            formatted = _format_hardcoded(rows, meta, totals)
        elif smell.kind == "inconsistent_formula":
            formatted = _format_inconsistent(rows, meta, totals)
        elif smell.kind == "near_miss_number":
            formatted = _format_near_miss(rows, meta, totals)
        elif smell.kind == "range_stops_short":
            formatted = _format_range_short(rows, meta, totals)
        else:
            formatted = _format_generic(smell, rows, meta, totals)
        formatted.sort(key=lambda r: (meta[r.cell]["sheet"], meta[r.cell]["row"], meta[r.cell]["col"]))
        out.extend(formatted)
    return out


def suggest_fix(store: Store, risk: Risk | dict) -> dict | None:
    """Suggest an exact formula fix and rolled-back preview for fixable risk kinds."""
    kind = risk["kind"] if isinstance(risk, dict) else risk.kind
    cell_key = risk["cell"] if isinstance(risk, dict) else risk.cell
    ev = risk["evidence"] if isinstance(risk, dict) else risk.evidence

    if kind == "input_ignored":
        target_key = ev["used_instead_in"]
        target_cell = store.cell(target_key)
        formula = target_cell["formula"]
        wanted = float(ev["typed_number"])
        idx = next((i for i, lit in enumerate(target_cell["typed_numbers"] or ()) if abs(float(lit) - wanted) <= 1e-9), None)
        if idx is None or not formula:
            return None
        in_sheet, in_addr = cell_key.split("!", 1)
        ref = in_addr if in_sheet == target_cell["sheet"] else f"'{in_sheet}'!{in_addr}"
        rel_map = {"x": ref, "1+x": f"(1+{ref})", "1-x": f"(1-{ref})", "x*100": f"({ref}*100)", "x/100": f"({ref}/100)"}
        rep = rel_map.get(ev.get("relation"))
        if rep is None:
            return None
        new_formula = replace_literal(formula, idx, rep)
    elif kind == "near_miss_number":
        target_key = cell_key
        target_cell = store.cell(target_key)
        formula = target_cell["formula"]
        wanted = float(ev["used"])
        idx = next((i for i, lit in enumerate(target_cell["typed_numbers"] or ()) if abs(float(lit) - wanted) <= 1e-9), None)
        if idx is None or not formula:
            return None
        new_formula = replace_literal(formula, idx, float(ev["expected"]))
    else:
        return None

    sheets = store.workbook().get("sheets") or []
    target_addr = target_key.split("!", 1)[1]
    cmd_target = target_addr if len(sheets) == 1 else f'"{target_key}"'
    command = f'cellwise apply {cmd_target} --formula "{new_formula}"'

    sim = store.simulate(target_key, formula=new_formula)
    preview = {
        "totals": [
            {
                "key": t.key,
                "label": t.label,
                "before": t.before,
                "after": t.after,
                "delta": None if t.after is None or t.before is None else t.after - t.before,
            }
            for t in sim.totals
        ],
        "value": {"before": target_cell["value"], "after": sim.values.get(target_key)},
        "new_inputs": sim.new_inputs,
    }
    return {"cell": target_key, "formula": new_formula, "command": command, "preview": preview}
