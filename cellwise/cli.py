"""cellwise: see every total a spreadsheet cell feeds, before anyone (or any agent) edits it.

Exit codes: 0 ok · 1 runtime error · 2 usage error (bad arguments, unknown cell)
            3 refused: the workbook behind the graph changed or is missing and couldn't be re-read
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from importlib.resources import files
from pathlib import Path

from cellwise import api
from cellwise.api import ApiError, BlockedByDecision
from cellwise.graph import Store
from cellwise.ingest import load_any

EXIT_OK, EXIT_RUNTIME, EXIT_USAGE = 0, 1, 2
EXAMPLE = "el-paso.cells.json"


def _emit(as_json: bool, payload: dict, human: str) -> None:
    print(json.dumps(payload, indent=None if not sys.stdout.isatty() else 2) if as_json else human)


def _fail(as_json: bool, kind: str, message: str, code: int, extra: dict | None = None) -> int:
    if as_json:
        err = {"kind": kind, "message": message, "exit_code": code, **(extra or {})}
        print(json.dumps({"error": err}))
    else:
        print(f"error: {message}", file=sys.stderr)
    return code


def _money(v) -> str:
    return f"{v:,.0f}" if isinstance(v, (int, float)) else "n/a"


def _fmt_num(n: float) -> str:
    return str(int(n)) if isinstance(n, (int, float)) and float(n).is_integer() else repr(float(n))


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
        s.load(doc, source=args.workbook)
        counts, wb = s.counts(), s.workbook()
    payload = {"workbook": wb, **counts, "store": str(args.store), "capped_ranges": doc.capped_ranges}
    _emit(args.json, payload, f"loaded {wb['name']}: {counts['cells']} cells, {counts['feeds']} links → {args.store}")
    return EXIT_OK


def _freshness_note(status: str) -> str:
    return "note: the workbook changed since the graph was built; graph rebuilt first\n" if status == "reloaded" else ""


def cmd_impact(args) -> int:
    with api.open_store(args.store) as s:
        payload = api.impact(s, args.cell)
    _emit(args.json, payload, _freshness_note(payload["freshness"]) + _impact_human(payload))
    return EXIT_OK


def _simulate_human(p: dict, header: str = "Preview:", note_line: str | None = "  (applied inside a Relate transaction, then rolled back: nothing was written)") -> str:
    c = p["cell"]
    edit = f"={p['edit']['formula']}" if p["edit"]["formula"] is not None else str(p["edit"]["value"])
    lines = [f"{header} {c['key']} ({c['label']})  {('=' + c['formula']) if c['formula'] else c['value']}  →  {edit}"]
    if note_line:
        lines.append(note_line)
    if not p["totals"]:
        lines.append("  no final total reads this cell: changing it moves nothing")
    for t in p["totals"]:
        if t["after"] is None:
            lines.append(f"  • {t['label']}  {_money(t['before'])} → not recomputed (unsupported function upstream)")
        else:
            sign = "+" if t["delta"] >= 0 else "−"
            lines.append(f"  • {t['label']}  {_money(t['before'])} → {_money(t['after'])}  ({sign}{_money(abs(t['delta']))})")
    for inp, reach in p["new_input_totals"].items():
        names = ", ".join(r.split("!")[-1] for r in reach) or "nothing"
        lines.append(f"  new input {inp.split('!')[-1]} {'now feeds' if p.get('written') else 'would now feed'}: {names}")
    return "\n".join(lines)


def cmd_simulate(args) -> int:
    with api.open_store(args.store) as s:
        payload = api.simulate(s, args.cell, value=args.value, formula=args.formula)
    _emit(args.json, payload, _freshness_note(payload["freshness"]) + _simulate_human(payload))
    return EXIT_OK


def cmd_apply(args) -> int:
    with api.open_store(args.store) as s:
        payload = api.apply(
            s,
            args.cell,
            value=args.value,
            formula=args.formula,
            override_reason=args.override_reason,
            by=args.by,
        )
    human = _freshness_note(payload["freshness"]) + _simulate_human(payload, header="Applied:", note_line=None) + f"\n  backup: {payload['backup']}"
    _emit(args.json, payload, human)
    return EXIT_OK


def _risks_human(p: dict) -> str:
    ign = [r for r in p["risks"] if r["kind"] == "input_ignored"]
    hard = [r for r in p["risks"] if r["kind"] == "hardcoded_on_path"]
    lines = [f"{len(ign)} input{'s' if len(ign) != 1 else ''} the sheet ignores"]
    for r in ign:
        ev = r["evidence"]
        addr = r["cell"].split("!")[-1]
        used = ev["used_instead_in"].split("!")[-1]
        feeds = ", ".join(p["labels"].get(t, t.split("!")[-1]) for t in r["totals"]) or "nothing"
        dec = f" [decided: {r['decision']['verdict']}, {r['decision']['status']}]" if r.get("decision") else ""
        lines.append(
            f"  • {addr} ({r['label']}) holds {_fmt_num(ev['value'])}, "
            f"but {used} uses a typed-in {_fmt_num(ev['typed_number'])} ({ev['relation']}) instead → feeds {feeds}{dec}"
        )
    lines.append(f"{len(hard)} typed-in number{'s' if len(hard) != 1 else ''} on the way to a total")
    for r in hard:
        ev = r["evidence"]
        addr = r["cell"].split("!")[-1]
        nums = ", ".join(_fmt_num(n) for n in ev["typed_numbers"])
        feeds = ", ".join(p["labels"].get(t, t.split("!")[-1]) for t in r["totals"])
        also = "; ".join(
            f"{k} also typed into {', '.join(c.split('!')[-1] for c in cs)}"
            for k, cs in ev["also_in"].items()
        )
        extra = f" ({also})" if also else ""
        dec = f" [decided: {r['decision']['verdict']}, {r['decision']['status']}]" if r.get("decision") else ""
        lines.append(f"  • {addr} ({r['label']}) {nums} → feeds {feeds}{extra}{dec}")

    inc = [r for r in p["risks"] if r["kind"] == "inconsistent_formula"]
    if "inconsistent_formula" in p["counts"]:
        lines.append(
            f"{len(inc)} formula{' that breaks its' if len(inc) == 1 else 's that break their'} neighbours' pattern"
        )
        for r in inc:
            addr = r["cell"].split("!")[-1]
            dec = f" [decided: {r['decision']['verdict']}, {r['decision']['status']}]" if r.get("decision") else ""
            lines.append(f"  • {addr} ({r['label']}) {r['detail']}{dec}")

    known = {"input_ignored", "hardcoded_on_path", "inconsistent_formula"}
    for s in p.get("smells", []):
        if s["kind"] in known:
            continue
        items = [r for r in p["risks"] if r["kind"] == s["kind"]]
        lines.append(f"{len(items)} {s['title']}")
        for r in items:
            addr = r["cell"].split("!")[-1]
            dec = f" [decided: {r['decision']['verdict']}, {r['decision']['status']}]" if r.get("decision") else ""
            lines.append(f"  • {addr} ({r['label']}) {r['detail']}{dec}")
    return "\n".join(lines)


def cmd_risks(args) -> int:
    with api.open_store(args.store) as s:
        payload = api.risks(s, vault=args.vault)
    _emit(args.json, payload, _freshness_note(payload["freshness"]) + _risks_human(payload))
    return EXIT_OK


def _cite_short(c: dict) -> str:
    authors = [a.strip() for a in (c.get("authors") or "").split(",") if a.strip()]
    if len(authors) >= 3:
        who = f"{authors[0].split()[-1]} et al."
    elif len(authors) == 2:
        who = f"{authors[0].split()[-1]} & {authors[1].split()[-1]}"
    elif len(authors) == 1:
        who = authors[0].split()[-1]
    else:
        who = c.get("title", "")
    parts = [f"{who} {c['year']}".strip()]
    if c.get("venue"):
        parts.append(c["venue"])
    return ", ".join(parts)


def _smells_human(smells: list[dict]) -> str:
    if not smells:
        return "no smells in vault"
    lines = []
    for s in smells:
        cites = "; ".join(_cite_short(c) for c in s.get("cites") or [])
        suffix = f"  ({cites})" if cites else ""
        lines.append(f"{s['name']}  {s['title']}{suffix}")
    return "\n".join(lines)


def cmd_smells(args) -> int:
    payload = api.smells(vault=args.vault)
    _emit(args.json, payload, _smells_human(payload["smells"]))
    return EXIT_OK


def _decisions_human(rows: list[dict], labels: dict[str, str]) -> str:
    if not rows:
        return "no decisions recorded"
    lines = []
    for d in rows:
        if d["cell"]:
            addr = d["cell"].split("!")[-1]
            lbl = labels.get(d["cell"], addr)
            where = f"{addr} ({lbl})"
        else:
            where = f"{d['anchor_key'].split('!')[-1]} (orphaned)"
        lines.append(f"{d['id']}  {where}  {d['verdict']}  {d['status']}  \"{d['note']}\"")
    return "\n".join(lines)


def cmd_decide(args) -> int:
    with api.open_store(args.store) as s:
        payload = api.decide(s, args.cell, args.verdict, args.note, by=args.by)
        labels = s.labels([payload["cell"]]) if payload.get("cell") else {}
    _emit(args.json, payload, _freshness_note(payload["freshness"]) + _decisions_human([payload], labels))
    return EXIT_OK


def cmd_decisions(args) -> int:
    with api.open_store(args.store) as s:
        payload = api.decisions(s)
        labels = s.labels([d["cell"] for d in payload["decisions"] if d["cell"]])
    _emit(args.json, payload, _freshness_note(payload["freshness"]) + _decisions_human(payload["decisions"], labels))
    return EXIT_OK


def _history_human(edits: list[dict]) -> str:
    if not edits:
        return "no edits recorded"
    lines = []
    for e in edits:
        before = f"={e['before_formula']}" if e["before_formula"] else str(e["before_value"])
        after = f"={e['after_formula']}" if e["after_formula"] else str(e["after_value"])
        ov = f"  override={e['override_reason']!r}" if e.get("override_reason") else ""
        lines.append(f"{e['id']}  {e['at']}  {e['cell'].split('!')[-1]}  by={e['by']}  {before} → {after}{ov}")
    return "\n".join(lines)


def cmd_history(args) -> int:
    with api.open_store(args.store) as s:
        payload = api.history(s)
    _emit(args.json, payload, _freshness_note(payload["freshness"]) + _history_human(payload["edits"]))
    return EXIT_OK


def cmd_mcp(args) -> int:
    from cellwise.mcp_server import serve

    serve(args.store)
    return EXIT_OK


def cmd_demo(args) -> int:
    doc = load_any(Path(str(files("cellwise.examples").joinpath(EXAMPLE))))
    with tempfile.TemporaryDirectory() as tmp, Store(Path(tmp) / "el-paso") as s:
        s.load(doc)
        wb = s.workbook()
        payload = {"workbook": wb, "impact": api.impact_payload(s, f"{doc.sheets[0]}!L14")}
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

    p = sub.add_parser("simulate", help="preview an edit: which totals move and by how much (nothing is written)")
    p.add_argument("cell")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--value", help="new constant value")
    g.add_argument("--formula", help="new formula, with or without the leading =")
    p.add_argument("--store", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_simulate)

    p = sub.add_parser("apply", help="write an edit to the workbook, back up the original, and rebuild the graph")
    p.add_argument("cell")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--value", help="new constant value")
    g.add_argument("--formula", help="new formula, with or without the leading =")
    p.add_argument("--override-reason", default=None)
    p.add_argument("--by", default="human")
    p.add_argument("--store", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_apply)

    p = sub.add_parser("risks", help="find ignored inputs and typed-in numbers on the way to totals")
    p.add_argument("--store", required=True)
    p.add_argument("--vault", default=None, help="directory of the smell pack vault")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_risks)

    p = sub.add_parser("smells", help="list the named Cypher checks in the smell pack vault")
    p.add_argument("--vault", default=None, help="directory of the smell pack vault")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_smells)

    p = sub.add_parser("decide", help="record a decision (intentional or accidental) on a cell")
    p.add_argument("cell")
    p.add_argument("--verdict", required=True)
    p.add_argument("--note", default="")
    p.add_argument("--by", default="human")
    p.add_argument("--store", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_decide)

    p = sub.add_parser("decisions", help="list recorded decisions and their current status")
    p.add_argument("--store", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_decisions)

    p = sub.add_parser("history", help="list applied edits recorded in the graph")
    p.add_argument("--store", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_history)

    p = sub.add_parser("mcp", help="run the Cellwise MCP server on stdio")
    p.add_argument("--store", required=True)
    p.set_defaults(fn=cmd_mcp)

    p = sub.add_parser("demo", help="run the built-in example (no setup, no key)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_demo)

    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except ApiError as e:
        extra = {"decision": e.decision} if isinstance(e, BlockedByDecision) else None
        return _fail(getattr(args, "json", False), e.kind, e.message, e.exit_code, extra=extra)
    except Exception as e:  # last resort: still answer in the requested format
        return _fail(getattr(args, "json", False), "runtime_error", f"{type(e).__name__}: {e}", EXIT_RUNTIME)


if __name__ == "__main__":
    sys.exit(main())
