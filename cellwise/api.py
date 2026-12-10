"""Shared application layer for CLI and MCP: returns plain dicts and raises ApiError."""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
from dataclasses import asdict
from datetime import datetime
from importlib.resources import as_file, files
from pathlib import Path

from cellwise.audit import audit_corpus
from cellwise import cypher_guard
from cellwise.checks import risks as find_risks, suggest_fix
from cellwise.graph import Blocked, SmellError, Stale, Store, _cell_sig, _mask_numbers, _pos, load_smells
from cellwise.ingest import load_any
from cellwise.resources import vault_dir


class ApiError(Exception):
    def __init__(self, kind: str, message: str, exit_code: int):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.exit_code = exit_code


class UnknownCell(ApiError):
    def __init__(self, cell: str, message: str | None = None):
        super().__init__("unknown_cell", message or f"no cell {cell!r} in this workbook", 2)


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


class BadSmell(ApiError):
    def __init__(self, smell: str, message: str):
        super().__init__("bad_smell", f"smell {smell} (vault/Smell/{smell}.md) failed: {message}", 1)


def open_store(path) -> Store:
    """Open an existing graph; never create an empty one by accident."""
    if not (Path(path) / "manifest.json").exists():
        raise NoGraph(path)
    return Store(path)


class UnsafeQuery(ApiError):
    def __init__(self, reason: str):
        super().__init__("unsafe_query", f"{reason}. Use instead:\n{cypher_guard.RECIPE}", 2)


def _fresh(store: Store) -> str:
    try:
        return store.ensure_fresh()
    except Stale as e:
        raise StaleGraph(f"{e}; refusing to answer from an old graph") from e


def _resolve_cell(store: Store, ref: str) -> str:
    """Accept 'Sheet!A1', or 'A1' when the workbook has one sheet (or only one sheet holds cells)."""
    if "!" in ref:
        return ref
    sheets = store.workbook().get("sheets") or []
    if len(sheets) != 1:
        sheets = store.sheets_with_cells()
    if len(sheets) == 1:
        return f"{sheets[0]}!{ref.upper()}"
    raise UnknownCell(ref, f"{ref!r} needs a sheet name, like 'Sheet!{ref}': this workbook has several sheets "
                           f"({', '.join(sheets)})")


def _graph_stamp(store: Store) -> dict:
    wb = store.workbook()
    return {"workbook_sha": wb.get("input_sha256"), "built_at": wb.get("built_at")}


def impact_payload(store: Store, key: str, limit: int | None = None) -> dict:
    all_totals = store.impact(key, limit=10_000)
    total_count = len(all_totals)
    truncated = limit is not None and total_count > limit
    shown = all_totals[:limit] if limit is not None else all_totals
    return {
        "cell": store.cell_info(key),
        "totals": [
            {"key": t.key, "label": t.label, "value": t.value, "hops": len(t.path) - 1, "path": t.path}
            for t in shown
        ],
        "truncated": truncated,
        "total_count": total_count,
    }


def untraced_formulas(store: Store) -> list[dict]:
    """Formulas whose references Cellwise cannot turn into links (names, INDIRECT, other workbooks...)."""
    from cellwise.refs import untraced
    sheets = set(store.workbook().get("sheets") or [])
    rows = store.read_query("MATCH (c:Cell) WHERE c.formula <> '' RETURN c.key AS cell, c.formula AS formula ORDER BY c.key")
    out = []
    for r in rows:
        reasons = untraced(r["formula"], sheets)
        if reasons:
            out.append({"cell": r["cell"], "formula": r["formula"], "reasons": reasons})
    return out


def _with_coverage(store: Store, payload: dict) -> dict:
    blind = untraced_formulas(store)
    if not blind:
        return payload
    n = len(blind)
    return {**payload, "untraced": blind, "warning": (
        f"{n} formula{'s' if n > 1 else ''} in this file read{'' if n > 1 else 's'} cells through names, INDIRECT, OFFSET or links "
        "Cellwise can't trace, so totals or inputs that go through them may be missing from this answer.")}


def impact(store: Store, cell: str, limit: int | None = None, direction: str = "downstream") -> dict:
    """downstream: every final total the cell feeds. upstream: every cell that feeds it."""
    if limit is not None and limit < 0:
        raise Usage("limit must be non-negative")
    if direction not in ("downstream", "upstream"):
        raise Usage("direction must be 'downstream' (what the cell feeds) or 'upstream' (what feeds it)")
    status = _fresh(store)
    try:
        key = _resolve_cell(store, cell)
        if direction == "upstream":
            feeders = store.upstream(key)
            shown = feeders[:limit] if limit is not None else feeders
            payload = {"cell": store.cell_info(key), "direction": "upstream", "feeders": shown,
                       "truncated": len(shown) < len(feeders), "total_count": len(feeders)}
        else:
            payload = {**impact_payload(store, key, limit=limit), "direction": "downstream"}
        return _with_coverage(store, {**payload, "graph": _graph_stamp(store), "freshness": status})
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
    return {**_sim_payload(info, val, clean_formula, r, status), "graph": _graph_stamp(store),
            "note": "Preview only: nothing was written. To make this change, call apply_edit "
                    "(CLI: cellwise apply) with the same cell and value or formula."}


def save_scenario(store: Store, cell: str, value=None, formula: str | None = None, *, name: str,
                  note: str = "", by: str = "human") -> dict:
    """Preview an edit and keep it as a named scenario in the graph; the workbook is never written."""
    if (value is None) == (formula is None):
        raise Usage("give exactly one of --value or --formula")
    if not (name or "").strip():
        raise Usage("a scenario needs a name")
    status = _fresh(store)
    try:
        key = _resolve_cell(store, cell)
        clean_formula = formula.lstrip("=") if formula else None
        val = float(value) if value is not None else None
        r = store.simulate(key, value=val, formula=clean_formula)
        sc = store.save_scenario(key, r, value=val, formula=clean_formula, name=name.strip(), note=note or "", by=by)
    except KeyError:
        raise UnknownCell(cell) from None
    except ValueError as e:
        raise Usage(str(e)) from e
    return {**sc, "written": False, "graph": _graph_stamp(store), "freshness": status}


def scenarios(store: Store) -> dict:
    status = _fresh(store)
    now = store.workbook().get("input_sha256")
    return {"scenarios": [{**sc, "workbook_changed": sc["workbook_sha"] != now} for sc in store.scenarios()],
            "graph": _graph_stamp(store), "freshness": status}


def rerun_scenario(store: Store, scenario_id: str) -> dict:
    """The same edit on today's workbook, next to what it showed when it was saved."""
    status = _fresh(store)
    sc = next((x for x in store.scenarios() if x["id"] == scenario_id), None)
    if sc is None:
        raise Usage(f"no scenario {scenario_id!r}; list them with `cellwise scenario list`")
    try:
        r = store.simulate(sc["cell"], value=sc["edit"]["value"], formula=sc["edit"]["formula"])
    except KeyError:
        raise UnknownCell(sc["cell"]) from None
    then = {t["key"]: t for t in sc["totals"]}
    now = {t.key: t for t in r.totals}
    rows = []
    for k in sorted(set(then) | set(now)):
        a, b = then.get(k, {}), now.get(k)
        rows.append({"key": k, "label": (b.label if b else a.get("label")),
                     "then_before": a.get("before"), "then_after": a.get("after"),
                     "now_before": b.before if b else None, "now_after": b.after if b else None})
    return {"scenario": {k: v for k, v in sc.items() if k != "totals"}, "totals": rows,
            "workbook_changed": sc["workbook_sha"] != store.workbook().get("input_sha256"),
            "written": False, "graph": _graph_stamp(store), "freshness": status}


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
        "graph": _graph_stamp(store),
    }


def history(store: Store) -> dict:
    status = _fresh(store)
    return {
        "edits": store.edits(),
        "changes": store.changes(),
        "graph": _graph_stamp(store),
        "freshness": status,
    }


def _load_smells(vault: str | Path | None):
    try:
        return load_smells(vault or vault_dir())
    except FileNotFoundError as e:
        raise Usage(str(e)) from None


def risks(store: Store, vault: str | Path | None = None, limit: int | None = None) -> dict:
    if limit is not None and limit < 0:
        raise Usage("limit must be non-negative")
    status = _fresh(store)
    smells_list = _load_smells(vault)
    try:
        found = find_risks(store, vault=vault, smells=smells_list)
    except SmellError as e:
        raise BadSmell(e.smell, e.message) from e

    counts = {s.kind: 0 for s in smells_list}
    open_counts = {s.kind: 0 for s in smells_list}
    ack_counts = {s.kind: 0 for s in smells_list}
    decs = store.decisions_for(sorted({r.cell for r in found}))
    all_pairs = []
    for r in found:
        d = decs.get(r.cell)
        is_ack = bool(d and d["verdict"] == "intentional" and d["status"] == "current")
        r_status = "acknowledged" if is_ack else "open"
        counts[r.kind] = counts.get(r.kind, 0) + 1
        if is_ack:
            ack_counts[r.kind] = ack_counts.get(r.kind, 0) + 1
        else:
            open_counts[r.kind] = open_counts.get(r.kind, 0) + 1
        all_pairs.append((r, {**asdict(r), "decision": d, "status": r_status}))

    truncated: dict[str, int] = {}
    if limit is not None:
        kept_pairs = []
        per_kind: dict[str, int] = {}
        for r, item in all_pairs:
            k = item["kind"]
            n = per_kind.get(k, 0)
            if n < limit:
                kept_pairs.append((r, item))
                per_kind[k] = n + 1
            else:
                truncated[k] = truncated.get(k, 0) + 1
    else:
        kept_pairs = all_pairs

    risk_dicts = [{**item, "fix": suggest_fix(store, r)} for r, item in kept_pairs]

    return {
        "risks": risk_dicts,
        "counts": counts,
        "open": open_counts,
        "acknowledged": ack_counts,
        "truncated": truncated,
        "labels": store.labels(sorted({t for r in risk_dicts for t in r["totals"]})),
        "smells": [{"name": s.name, "kind": s.kind, "title": s.title, "cites": s.cites} for s in smells_list],
        "graph": _graph_stamp(store),
        "freshness": status,
    }


def smells(vault: str | Path | None = None) -> dict:
    return {"smells": [asdict(s) for s in _load_smells(vault)]}


def audit(
    directory: str | Path,
    *,
    out: str | Path | None = None,
    write_vault: str | Path | None = None,
    timeout: float = 120.0,
    jobs: int | None = None,
    source_note: str | None = None,
) -> dict:
    try:
        return audit_corpus(
            directory,
            out=out,
            write_vault=write_vault,
            timeout=timeout,
            jobs=jobs,
            source_note=source_note,
        )
    except ValueError as e:
        raise Usage(str(e)) from e


def decide(store: Store, cell: str, verdict: str, note: str = "", by: str = "human") -> dict:
    status = _fresh(store)
    try:
        key = _resolve_cell(store, cell)
        d = store.decide(key, verdict, note, by=by)
    except KeyError:
        raise UnknownCell(cell) from None
    except ValueError as e:
        raise Usage(str(e)) from e
    return {**d, "graph": _graph_stamp(store), "freshness": status}


def decisions(store: Store) -> dict:
    status = _fresh(store)
    return {"decisions": store.decisions(), "graph": _graph_stamp(store), "freshness": status}


def report(
    store: Store,
    total: str | None = None,
    sheet: str | None = None,
    since: str | None = None,
) -> dict:
    if total is not None and sheet is not None:
        raise Usage("give at most one of --total or --sheet")
    if since is not None:
        try:
            datetime.fromisoformat(since)
        except ValueError as e:
            raise Usage(f"invalid --since date {since!r}: {e}") from e

    status = _fresh(store)
    if total is not None:
        keys = [_resolve_cell(store, total)]
    elif sheet is not None:
        sheets = store.workbook().get("sheets") or []
        if sheet not in sheets:
            raise Usage(f"unknown sheet {sheet!r}")
        keys = store.final_totals(sheet=sheet)
    else:
        keys = store.final_totals()

    smells_list = _load_smells(None)
    try:
        found = find_risks(store, vault=None, smells=smells_list)
    except SmellError as e:
        raise BadSmell(e.smell, e.message) from e
    decs = store.decisions_for(sorted({r.cell for r in found}))
    risks_list = [
        {
            "kind": r.kind,
            "cell": r.cell,
            "detail": r.detail,
            "evidence": r.evidence,
            "status": (
                "acknowledged"
                if (d := decs.get(r.cell)) and d["verdict"] == "intentional" and d["status"] == "current"
                else "open"
            ),
        }
        for r in found
    ]

    try:
        totals = store.report(keys, since=since, risks_list=risks_list)
    except KeyError:
        raise UnknownCell(total or "") from None
    except ValueError as e:
        raise Usage(str(e)) from e

    saved = store.scenarios()
    for t in totals:
        t["scenarios"] = [
            {"id": sc["id"], "name": sc["name"], "note": sc["note"], "by": sc["by"], "at": sc["at"],
             "cell": sc["cell"], "edit": sc["edit"], "before": m["before"], "after": m["after"]}
            for sc in saved for m in sc["totals"] if m["key"] == t["key"]
        ]
    return {
        "totals": totals,
        "since": since,
        "graph": _graph_stamp(store),
        "freshness": status,
    }


def drivers(store: Store, total: str, step: float = 0.1, limit: int = 200) -> dict:
    if step <= 0:
        raise Usage("step must be positive")
    if limit < 0:
        raise Usage("limit must be non-negative")
    status = _fresh(store)
    try:
        key = _resolve_cell(store, total)
        res = store.drivers(key, step=step, limit=limit)
    except KeyError:
        raise UnknownCell(total) from None
    except ValueError as e:
        raise Usage(str(e)) from e
    return {**res, "graph": _graph_stamp(store), "freshness": status}


def export_web(
    workbook: str | Path | None = None,
    out: str | Path | None = None,
    vault: str | Path | None = None,
) -> dict:
    """Export a workbook graph and vault smell queries as deterministic JSON for the static web page."""
    el_paso_res = files("cellwise.examples").joinpath("el-paso.cells.json")
    el_paso_sha = hashlib.sha256(el_paso_res.read_bytes()).hexdigest()

    if workbook is None:
        is_example = True
        with as_file(el_paso_res) as example_path:
            doc = load_any(example_path)
    else:
        wb_path = Path(workbook)
        try:
            raw_sha = hashlib.sha256(wb_path.read_bytes()).hexdigest()
            doc = load_any(wb_path)
        except (OSError, ValueError) as e:
            raise Usage(str(e)) from e
        is_example = raw_sha == el_paso_sha

    cells = []
    for c in doc.cells.values():
        num = float(c.value) if isinstance(c.value, (int, float)) and not isinstance(c.value, bool) else None
        row, col = _pos(c.addr)
        sig = _cell_sig(c.formula, c.addr, num)
        cells.append({
            "key": c.key,
            "sheet": c.sheet,
            "addr": c.addr,
            "row": row,
            "col": col,
            "formula": c.formula or "",
            "num": num,
            "text": c.value if isinstance(c.value, str) else None,
            "lits": [float(x) for x in c.literals],
            "sig": sig,
            "msig": _mask_numbers(sig) if c.formula else "",
            "row_label": c.row_label,
            "col_label": c.col_label,
        })
    cells.sort(key=lambda item: item["key"])
    edges = sorted(({"src": s, "dst": d} for s, d in doc.edges), key=lambda e: (e["src"], e["dst"]))
    smells_list = [asdict(s) for s in _load_smells(vault)]

    try:
        ver = importlib.metadata.version("cellwise")
    except importlib.metadata.PackageNotFoundError:
        ver = "0.1.0"

    example = (
        {
            "title": "El Paso Window Rock: Estimated Costs of Facilities",
            "note": "A real Enron workbook (2001), from the public Enron spreadsheet corpus.",
        }
        if is_example
        else None
    )
    payload = {
        "workbook": {
            "name": doc.name,
            "sheets": doc.sheets,
            "source_sha256": doc.source_sha256,
            "exported_by": f"cellwise {ver}",
        },
        "example": example,
        "cells": cells,
        "edges": edges,
        "smells": smells_list,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    out_path = Path(out) if out is not None else None
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(encoded, encoding="utf-8")
    return {
        "out": str(out_path) if out_path is not None else None,
        "workbook": payload["workbook"],
        "cells": len(cells),
        "edges": len(edges),
        "smells": len(smells_list),
    }


READ_CYPHER_ROWS = 500


def read_cypher(store: Store, query: str, params: dict | None = None) -> dict:
    """Run an agent's own read-only Cypher, refusing the traps that hang or write and naming what a step limit missed."""
    verdict = cypher_guard.check(query)
    if verdict.refusal:
        raise UnsafeQuery(verdict.refusal)
    status = _fresh(store)
    try:
        rows = store.read_query(query, params)
    except Exception as e:  # a Cypher error is the agent's to fix: report it, don't crash
        raise Usage(f"the query failed: {e}") from None
    warnings, missed = [], {}
    unknown = cypher_guard.unknown_properties(query, store.property_names())
    if unknown:
        names = ", ".join(f"{label or 'node'}.{p}" for label, p in unknown)
        warnings.append({"kind": "unknown_property", "properties": [p for _, p in unknown],
                         "message": f"No node in this graph has {names}, so the query can't match it. Cells are "
                                    "matched by key, like (c:Cell {key: 'Sheet!A1'}); their other properties are "
                                    "sheet, addr, formula, num (the value), row_label and col_label."})
    if verdict.bound is not None:
        for key in dict.fromkeys(k for k in verdict.strings if store.has_cell(k)):
            dist = store.distances(key)
            beyond = {side: sorted(k for k, d in dist[side].items() if d > verdict.bound) for side in dist}
            if beyond["upstream"] or beyond["downstream"]:
                missed[key] = beyond
        cells = sorted({k.split("!")[-1] for m in missed.values() for side in m.values() for k in side})
        if cells:
            message = (f"This query stops at {verdict.bound} steps and missed {len(cells)} cells "
                       f"({', '.join(cells)}) that are further away. Use a SHORTEST path instead.")
        else:
            message = (f"This query stops at {verdict.bound} steps, so it can miss cells further away. "
                       "Use a SHORTEST path instead.")
        warnings.append({"kind": "bounded_path", "bound": verdict.bound, "message": message})
    return {
        "rows": rows[:READ_CYPHER_ROWS],
        "truncated": len(rows) > READ_CYPHER_ROWS,
        "warnings": warnings,
        "missed": missed,
        "recipe": cypher_guard.RECIPE if warnings else None,
        "graph": _graph_stamp(store),
        "freshness": status,
    }
