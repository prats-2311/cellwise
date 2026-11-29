"""Shared application layer for CLI and MCP: returns plain dicts and raises ApiError."""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

from cellwise.checks import risks as find_risks
from cellwise.graph import Blocked, Stale, Store


class ApiError(Exception):
    def __init__(self, kind: str, message: str, exit_code: int):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.exit_code = exit_code


class UnknownCell(ApiError):
    def __init__(self, cell: str):
        super().__init__("unknown_cell", f"no cell {cell!r} in this workbook", 2)


class Usage(ApiError):
    def __init__(self, message: str):
        super().__init__("usage", message, 2)


class StaleGraph(ApiError):
    def __init__(self, message: str):
        super().__init__("stale_graph", message, 3)


class NoGraph(ApiError):
    def __init__(self, path):
        super().__init__("no_graph", f"no graph at {path}; run `cellwise load <workbook> --store {path}` first", 2)


class BlockedByDecision(ApiError):
    def __init__(self, cell: str, decision: dict):
        addr = cell.split("!")[-1]
        msg = (
            f"a person marked {addr} as {decision['verdict']} "
            f'("{decision["note"]}"); pass an override reason to change it anyway'
        )
        super().__init__("blocked_by_decision", msg, 4)
        self.decision = decision


def open_store(path) -> Store:
    """Open an existing graph; never create an empty one by accident."""
    if not (Path(path) / "manifest.json").exists():
        raise NoGraph(path)
    return Store(path)


def _fresh(store: Store) -> str:
    try:
        return store.ensure_fresh()
    except Stale as e:
        raise StaleGraph(f"{e}; refusing to answer from an old graph") from e


def _resolve_cell(store: Store, ref: str) -> str:
    """Accept 'Sheet!A1', or 'A1' when the workbook has one sheet."""
    if "!" in ref:
        return ref
    sheets = store.workbook().get("sheets") or []
    if len(sheets) == 1:
        return f"{sheets[0]}!{ref.upper()}"
    raise UnknownCell(ref)


def impact_payload(store: Store, key: str) -> dict:
    totals = store.impact(key)
    return {
        "cell": store.cell_info(key),
        "totals": [
            {"key": t.key, "label": t.label, "value": t.value, "hops": len(t.path) - 1, "path": t.path}
            for t in totals
        ],
    }


def impact(store: Store, cell: str) -> dict:
    status = _fresh(store)
    try:
        key = _resolve_cell(store, cell)
        return {**impact_payload(store, key), "freshness": status}
    except KeyError:
        raise UnknownCell(cell) from None


def _sim_payload(info: dict, val, clean_formula: str | None, r, status: str) -> dict:
    return {
        "cell": info,
        "edit": {"value": val, "formula": clean_formula},
        "totals": [
            {
                "key": t.key,
                "label": t.label,
                "before": t.before,
                "after": t.after,
                "delta": None if t.after is None or t.before is None else t.after - t.before,
                "path": t.path,
            }
            for t in r.totals
        ],
        "cells_affected": r.affected,
        "not_recomputed": r.not_recomputed,
        "new_inputs": r.new_inputs,
        "new_input_totals": r.new_input_totals,
        "written": False,
        "freshness": status,
    }


def simulate(store: Store, cell: str, value=None, formula: str | None = None) -> dict:
    if (value is None) == (formula is None):
        raise Usage("give exactly one of --value or --formula")
    status = _fresh(store)
    try:
        key = _resolve_cell(store, cell)
        info = store.cell_info(key)
        val = float(value) if value is not None else None
        clean_formula = formula.lstrip("=") if formula else None
        r = store.simulate(key, value=val, formula=clean_formula)
    except KeyError:
        raise UnknownCell(cell) from None
    except ValueError as e:
        raise Usage(str(e)) from e
    return _sim_payload(info, val, clean_formula, r, status)


def apply(
    store: Store,
    cell: str,
    value=None,
    formula: str | None = None,
    override_reason: str | None = None,
    by: str = "human",
) -> dict:
    if (value is None) == (formula is None):
        raise Usage("give exactly one of --value or --formula")
    status = _fresh(store)
    try:
        key = _resolve_cell(store, cell)
        info = store.cell_info(key)
        val = float(value) if value is not None else None
        clean_formula = formula.lstrip("=") if formula else None
        res = store.apply(key, value=val, formula=clean_formula, override_reason=override_reason, by=by)
    except Blocked as e:
        raise BlockedByDecision(cell, e.decision) from e
    except KeyError:
        raise UnknownCell(cell) from None
    except ValueError as e:
        raise Usage(str(e)) from e
    return {
        **_sim_payload(info, val, clean_formula, res.sim, status),
        "written": True,
        "edit_id": res.edit_id,
        "backup": res.backup,
    }


def history(store: Store) -> dict:
    status = _fresh(store)
    return {"edits": store.edits(), "freshness": status}


def risks(store: Store) -> dict:
    status = _fresh(store)
    found = find_risks(store)
    counts = {"input_ignored": 0, "hardcoded_on_path": 0}
    for r in found:
        counts[r.kind] = counts.get(r.kind, 0) + 1
    decs = store.decisions_for(sorted({r.cell for r in found}))
    risk_dicts = [{**asdict(r), "decision": decs.get(r.cell)} for r in found]
    return {
        "risks": risk_dicts,
        "counts": counts,
        "labels": store.labels(sorted({t for r in found for t in r.totals})),
        "freshness": status,
    }


def decide(store: Store, cell: str, verdict: str, note: str = "", by: str = "human") -> dict:
    status = _fresh(store)
    try:
        key = _resolve_cell(store, cell)
        d = store.decide(key, verdict, note, by=by)
    except KeyError:
        raise UnknownCell(cell) from None
    except ValueError as e:
        raise Usage(str(e)) from e
    return {**d, "freshness": status}


def decisions(store: Store) -> dict:
    status = _fresh(store)
    return {"decisions": store.decisions(), "freshness": status}
