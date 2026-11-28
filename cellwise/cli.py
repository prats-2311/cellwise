"""cellwise: see every total a spreadsheet cell feeds, before anyone (or any agent) edits it.

Exit codes: 0 ok · 1 runtime error · 2 usage error (bad arguments, unknown cell)
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from importlib.resources import files
from pathlib import Path

from cellwise.graph import Store
from cellwise.ingest import load_any

EXIT_OK, EXIT_RUNTIME, EXIT_USAGE = 0, 1, 2
EXAMPLE = "el-paso.cells.json"


def _emit(as_json: bool, payload: dict, human: str) -> None:
    print(json.dumps(payload, indent=None if not sys.stdout.isatty() else 2) if as_json else human)


def _fail(as_json: bool, kind: str, message: str, code: int) -> int:
    if as_json:
        print(json.dumps({"error": {"kind": kind, "message": message, "exit_code": code}}))
    else:
        print(f"error: {message}", file=sys.stderr)
    return code


def _resolve_cell(store: Store, ref: str) -> str:
    """Accept 'Sheet!A1', or 'A1' when the workbook has one sheet."""
    if "!" in ref:
        return ref
    sheets = store.workbook().get("sheets") or []
    if len(sheets) == 1:
        return f"{sheets[0]}!{ref.upper()}"
    raise KeyError(ref)


def _cell_info(store: Store, key: str) -> dict:
    rows = store._rows(
        "MATCH (c:Cell {key: $key}) RETURN c.key AS key, c.formula AS formula, c.num AS value, "
        "c.lits AS typed_numbers, c.row_label AS row_label, c.col_label AS col_label",
        {"key": key},
    )
    info = rows[0]
    info["label"] = " · ".join(p for p in (info.pop("row_label"), info.pop("col_label")) if p) or key.split("!")[-1]
    return info


def _impact_payload(store: Store, key: str) -> dict:
    totals = store.impact(key)
    return {
        "cell": _cell_info(store, key),
        "totals": [
            {"key": t.key, "label": t.label, "value": t.value, "hops": len(t.path) - 1, "path": t.path}
            for t in totals
        ],
    }


def _money(v) -> str:
    return f"{v:,.0f}" if isinstance(v, (int, float)) else "n/a"


def _impact_human(payload: dict) -> str:
    c = payload["cell"]
    lines = [f"{c['key']}  ({c['label']})  ={c['formula'] or c['value']}"]
    if c.get("typed_numbers"):
        lines.append(f"  typed-in numbers in this formula: {', '.join(str(n) for n in c['typed_numbers'])}")
    if not payload["totals"]:
        lines.append("  feeds no other cell: this is a final total")
    else:
        lines.append(f"  feeds {len(payload['totals'])} final total(s):")
        for t in payload["totals"]:
            route = " → ".join(k.split("!")[-1] for k in t["path"])
            lines.append(f"  • {t['label']}  {_money(t['value'])}   ({t['hops']} steps: {route})")
    return "\n".join(lines)


def cmd_load(args) -> int:
    try:
        doc = load_any(args.workbook)
    except (ValueError, FileNotFoundError) as e:
        return _fail(args.json, "unsupported_input", str(e), EXIT_USAGE)
    with Store(args.store) as s:
        s.load(doc)
        counts, wb = s.counts(), s.workbook()
    payload = {"workbook": wb, **counts, "store": str(args.store), "capped_ranges": doc.capped_ranges}
    _emit(args.json, payload, f"loaded {wb['name']}: {counts['cells']} cells, {counts['feeds']} links → {args.store}")
    return EXIT_OK


def cmd_impact(args) -> int:
    with Store(args.store) as s:
        try:
            key = _resolve_cell(s, args.cell)
            payload = _impact_payload(s, key)
        except KeyError:
            return _fail(args.json, "unknown_cell", f"no cell {args.cell!r} in this workbook", EXIT_USAGE)
    _emit(args.json, payload, _impact_human(payload))
    return EXIT_OK


def cmd_demo(args) -> int:
    doc = load_any(Path(str(files("cellwise.examples").joinpath(EXAMPLE))))
    with tempfile.TemporaryDirectory() as tmp, Store(Path(tmp) / "el-paso") as s:
        s.load(doc)
        wb = s.workbook()
        payload = {"workbook": wb, "impact": _impact_payload(s, f"{doc.sheets[0]}!L14")}
    human = (
        "Example: a real Enron workbook, 'El Paso Window Rock: Estimated Costs of Facilities' (2001)\n"
        "Question: what does the pipeline cost cell L14 feed?\n\n" + _impact_human(payload["impact"])
    )
    _emit(args.json, payload, human)
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cellwise", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("load", help="build the graph for a workbook (.xlsx or cells.json)")
    p.add_argument("workbook")
    p.add_argument("--store", required=True, help="directory for the Relate store")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_load)

    p = sub.add_parser("impact", help="every final total a cell feeds, with the route")
    p.add_argument("cell", help="'Sheet!A1', or 'A1' for a one-sheet workbook")
    p.add_argument("--store", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_impact)

    p = sub.add_parser("demo", help="run the built-in example (no setup, no key)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_demo)

    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except Exception as e:  # last resort: still answer in the requested format
        return _fail(getattr(args, "json", False), "runtime_error", f"{type(e).__name__}: {e}", EXIT_RUNTIME)


if __name__ == "__main__":
    sys.exit(main())
