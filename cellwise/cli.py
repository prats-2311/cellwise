"""cellwise: see every total a spreadsheet cell feeds, before anyone (or any agent) edits it.

Exit codes: 0 ok · 1 runtime error · 2 usage error (bad arguments, unknown cell)
            3 refused: the workbook behind the graph changed or is missing and couldn't be re-read
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import http.server
import importlib.metadata
import json
import os
import platform
import shutil
import sys
import tempfile
from importlib.resources import files
from pathlib import Path

from cellwise import api
from cellwise.api import ApiError, BlockedByDecision, Usage
from cellwise.graph import Store
from cellwise.ingest import load_any
from cellwise import resources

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
        if c["formula"]:
            lines.append("  feeds no other cell: this is a final total")
        else:
            lines.append("  no formula reads this cell: changing it moves nothing")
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


def _upstream_human(payload: dict) -> str:
    c = payload["cell"]
    lines = [f"{c['key']}  ({c['label']})  ={c['formula'] or c['value']}"]
    if not payload["feeders"]:
        lines.append("  no cell feeds this one: it's an input")
    else:
        lines.append(f"  fed by {payload['total_count']} cell(s), nearest first:")
        for f in payload["feeders"]:
            lines.append(f"  • {f['key'].split('!')[-1]}  {f['label']}  {_money(f['value'])}   ({f['hops']} steps)")
    return "\n".join(lines)


def cmd_impact(args) -> int:
    direction = "upstream" if args.upstream else "downstream"
    with api.open_store(args.store) as s:
        payload = api.impact(s, args.cell, limit=args.limit, direction=direction)
    if direction == "upstream":
        extra = f"\n  (showing {len(payload['feeders'])} of {payload['total_count']})" if payload["truncated"] else ""
        _emit(args.json, payload, _freshness_note(payload["freshness"]) + _upstream_human(payload) + extra + _coverage_note(payload))
        return EXIT_OK
    extra = f"\n  (showing {len(payload['totals'])} of {payload['total_count']} totals)" if payload.get("truncated") else ""
    _emit(args.json, payload, _freshness_note(payload["freshness"]) + _impact_human(payload) + extra + _coverage_note(payload))
    return EXIT_OK


def _coverage_note(payload: dict) -> str:
    if not payload.get("warning"):
        return ""
    cells = ", ".join(u["cell"].split("!")[-1] for u in payload["untraced"][:8])
    more = f" and {len(payload['untraced']) - 8} more" if len(payload["untraced"]) > 8 else ""
    return f"\n  warning: {payload['warning']} ({cells}{more})"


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


def cmd_scenario(args) -> int:
    with api.open_store(args.store) as s:
        if args.action == "save":
            if not args.cell or not args.name:
                return _fail(args.json, "usage", "scenario save needs a cell and --name", EXIT_USAGE)
            p = api.save_scenario(s, args.cell, value=args.value, formula=args.formula, name=args.name,
                                  note=args.note or "", by=args.by)
            lines = [f"saved {p['id']}: {p['name']}  ({p['cell']} → {p['edit']['formula'] or p['edit']['value']})"]
            lines += [f"  • {t['label']}  {_money(t['before'])} → {_money(t['after'])}" for t in p["totals"]]
            lines.append("  nothing was written to the workbook")
        elif args.action == "list":
            p = api.scenarios(s)
            lines = [f"{sc['id']}  {sc['at']}  {sc['name']}  ({sc['cell'].split('!')[-1]})"
                     + ("  · workbook changed since" if sc["workbook_changed"] else "")
                     + (f"\n    {sc['note']}" if sc["note"] else "") for sc in p["scenarios"]] or ["no saved scenarios"]
        else:
            if not args.cell:
                return _fail(args.json, "usage", "scenario rerun needs the scenario id", EXIT_USAGE)
            p = api.rerun_scenario(s, args.cell)
            lines = [f"{p['scenario']['name']}, saved {p['scenario']['at']}"
                     + (" (the workbook has changed since)" if p["workbook_changed"] else " (same workbook)")]
            lines += [f"  • {t['label']}  then {_money(t['then_before'])} → {_money(t['then_after'])}   "
                      f"now {_money(t['now_before'])} → {_money(t['now_after'])}" for t in p["totals"]]
    _emit(args.json, p, "\n".join(lines))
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


def _risk_line(r: dict, labels: dict[str, str]) -> str:
    ev = r["evidence"]
    addr = r["cell"].split("!")[-1]
    dec = f" [decided: {r['decision']['verdict']}, {r['decision']['status']}]" if r.get("decision") else ""
    if r["kind"] == "input_ignored":
        used = ev["used_instead_in"].split("!")[-1]
        feeds = ", ".join(labels.get(t, t.split("!")[-1]) for t in r["totals"]) or "nothing"
        return (
            f"  • {addr} ({r['label']}) holds {_fmt_num(ev['value'])}, "
            f"but {used} uses a typed-in {_fmt_num(ev['typed_number'])} ({ev['relation']}) instead → feeds {feeds}{dec}"
        )
    if r["kind"] == "hardcoded_on_path":
        nums = ", ".join(_fmt_num(n) for n in ev["typed_numbers"])
        feeds = ", ".join(labels.get(t, t.split("!")[-1]) for t in r["totals"])
        also = "; ".join(
            f"{k} also typed into {', '.join(c.split('!')[-1] for c in cs)}"
            for k, cs in ev["also_in"].items()
        )
        extra = f" ({also})" if also else ""
        return f"  • {addr} ({r['label']}) {nums} → feeds {feeds}{extra}{dec}"
    return f"  • {addr} ({r['label']}) {r['detail']}{dec}"


def _risk_fix_line(r: dict, labels: dict[str, str]) -> str | None:
    fix = r.get("fix")
    if not fix:
        return None
    prev = fix["preview"]
    notes = []
    if prev["totals"]:
        for t in prev["totals"]:
            lbl = labels.get(t["key"], t["label"])
            if t["delta"] is None:
                notes.append(f"{lbl} not recomputed")
            else:
                sign = "+" if t["delta"] >= 0 else "−"
                notes.append(f"{lbl} {sign}{_fmt_report_num(abs(t['delta']))}")
    else:
        vb, va = prev["value"].get("before"), prev["value"].get("after")
        if isinstance(vb, (int, float)) and isinstance(va, (int, float)):
            d = va - vb
            sign = "+" if d >= 0 else "−"
            notes.append(f"{r['label']} {_fmt_report_num(vb)} → {_fmt_report_num(va)} ({sign}{_fmt_report_num(abs(d))})")
    if prev["new_inputs"]:
        new_addrs = ", ".join(k.split("!")[-1] for k in prev["new_inputs"])
        t_names = ", ".join(labels.get(t["key"], t["label"]) for t in prev["totals"])
        if t_names:
            notes.append(f"{new_addrs} would then feed {t_names}")
        else:
            notes.append(f"would now read {new_addrs}")
    suffix = f"  ({'; '.join(notes)})" if notes else ""
    return f"    fix: {fix['command']}{suffix}"


def _risks_human(p: dict) -> str:
    open_risks = [r for r in p["risks"] if r.get("status") != "acknowledged"]
    ack_risks = [r for r in p["risks"] if r.get("status") == "acknowledged"]
    total_open = sum(p["open"].values()) if "open" in p else len(open_risks)
    total_ack = sum(p["acknowledged"].values()) if "acknowledged" in p else len(ack_risks)

    lines = [f"{total_open} open problem{'s' if total_open != 1 else ''} ({total_ack} acknowledged)"]
    headers = {
        "input_ignored": lambda n: f"{n} input{'s' if n != 1 else ''} the sheet ignores",
        "hardcoded_on_path": lambda n: f"{n} typed-in number{'s' if n != 1 else ''} on the way to a total",
        "inconsistent_formula": lambda n: f"{n} formula{' that breaks its' if n == 1 else 's that break their'} neighbours' pattern",
    }
    for s in p.get("smells", []):
        kind = s["kind"]
        items = [r for r in open_risks if r["kind"] == kind]
        n = p["open"][kind] if "open" in p and kind in p["open"] else len(items)
        hdr = headers[kind](n) if kind in headers else f"{n} {s['title']}"
        lines.append(hdr)
        for r in items:
            lines.append(_risk_line(r, p["labels"]))
            fl = _risk_fix_line(r, p["labels"])
            if fl:
                lines.append(fl)

    if ack_risks:
        lines.append(f"acknowledged by a person ({len(ack_risks)}):")
        for r in ack_risks:
            lines.append(_risk_line(r, p["labels"]))
            fl = _risk_fix_line(r, p["labels"])
            if fl:
                lines.append(fl)
    return "\n".join(lines)


def cmd_risks(args) -> int:
    with api.open_store(args.store) as s:
        payload = api.risks(s, vault=args.vault, limit=args.limit)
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
        return "no checks in vault"
    lines = []
    for s in smells:
        cites = "; ".join(_cite_short(c) for c in s.get("cites") or [])
        suffix = f"  ({cites})" if cites else ""
        lines.append(f"{s['title']}{suffix}")
    return "\n".join(lines)


def cmd_smells(args) -> int:
    payload = api.smells(vault=args.vault)
    _emit(args.json, payload, _smells_human(payload["smells"]))
    return EXIT_OK


def _audit_human(p: dict, out: str | None) -> str:
    f = p["files"]
    lines = [
        f"audited {f['total']} workbooks (ok {f['ok']}, load_error {f['load_error']}, "
        f"risks_error {f['risks_error']}, timeout {f['timeout']})"
    ]
    for kind, count in p["counts"].items():
        lines.append(f"  {kind}: {count} in {p['files_with'][kind]} workbooks")
    if out is not None:
        lines.append(f"wrote {out}")
    return "\n".join(lines)


def cmd_audit(args) -> int:
    payload = api.audit(
        args.dir,
        out=args.out,
        write_vault=args.write_vault,
        timeout=args.timeout,
        jobs=args.jobs,
        source_note=args.source_note,
    )
    _emit(args.json, payload, _audit_human(payload, args.out))
    return EXIT_OK


def _decision_status_str(d: dict) -> str:
    status = d["status"]
    reason = d.get("reason")
    if not reason:
        return status
    if reason == "upstream_changed":
        addrs = ", ".join(k.split("!")[-1] for k in (d.get("changed_upstream") or []))
        detail = f"upstream changed: {addrs}" if addrs else "upstream changed"
    else:
        detail = reason.replace("_", " ")
    return f"{status} ({detail})"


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
        lines.append(f"{d['id']}  {where}  {d['verdict']}  {_decision_status_str(d)}  \"{d['note']}\"")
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


def _fmt_cell_val(formula: str | None, value) -> str:
    if formula:
        return f"={formula}"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return _fmt_num(value)
    return str(value)


def _history_human(p: dict) -> str:
    entries = []
    for e in p.get("edits", []):
        entries.append((e.get("tseq") or e.get("seq", 0), 0, e))
    for c in p.get("changes", []):
        entries.append((c["tseq"], 1, c))
    if not entries:
        return "no edits recorded"
    entries.sort(key=lambda item: (item[0], item[1]))
    lines = []
    for _, kind_flag, item in entries:
        if kind_flag == 0:
            before = _fmt_cell_val(item["before_formula"], item["before_value"])
            after = _fmt_cell_val(item["after_formula"], item["after_value"])
            ov = f"  override={item['override_reason']!r}" if item.get("override_reason") else ""
            lines.append(f"{item['id']}  {item['at']}  {item['cell'].split('!')[-1]}  by={item['by']}  {before} → {after}{ov}")
        else:
            if item["cells"]:
                for ch in item["cells"][:5]:
                    before = _fmt_cell_val(ch["before_formula"], ch["before_value"])
                    after = _fmt_cell_val(ch["after_formula"], ch["after_value"])
                    lines.append(f"{item['at']}  {item['by']}  {ch['cell'].split('!')[-1]} {before} → {after}")
                extra = item["cells_changed"] - min(5, len(item["cells"]))
                if extra > 0:
                    lines.append(f"  … and {extra} more")
            else:
                lines.append(f"{item['at']}  {item['by']}  +{item['cells_added']} -{item['cells_removed']} cells")
    return "\n".join(lines)


def cmd_history(args) -> int:
    with api.open_store(args.store) as s:
        payload = api.history(s)
    _emit(args.json, payload, _freshness_note(payload["freshness"]) + _history_human(payload))
    return EXIT_OK


def _fmt_report_num(v) -> str:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        f = float(v)
        if abs(f) >= 100 or f.is_integer():
            return f"{f:,.0f}"
        return repr(f)
    return "n/a" if v is None else str(v)


def _report_problems_str(items: list[dict]) -> str:
    if not items:
        return "none"
    grouped: dict[str, list[dict]] = {}
    for it in items:
        grouped.setdefault(it["kind"], []).append(it)
    parts = []
    for kind, grp in grouped.items():
        n = len(grp)
        addrs = ", ".join(g["cell"].split("!")[-1] for g in grp)
        if kind == "input_ignored":
            parts.append(f"{n} input{'s' if n != 1 else ''} the sheet ignores ({addrs})")
        elif kind == "hardcoded_on_path":
            parts.append(f"{n} typed-in number{'s' if n != 1 else ''} on the way")
        elif kind == "inconsistent_formula":
            parts.append(f"{n} formula{' that breaks its' if n == 1 else 's that break their'} neighbours' pattern ({addrs})")
        elif kind == "near_miss_number":
            parts.append(f"{n} near-miss number{'s' if n != 1 else ''} ({addrs})")
        else:
            parts.append(f"{n} {kind.replace('_', ' ')} ({addrs})")
    return " · ".join(parts)


def _report_human(p: dict, details_by_tseq: dict[int, dict] | None = None) -> str:
    totals = p.get("totals") or []
    if not totals:
        return "no final totals found"
    since = p.get("since")
    blocks = []
    for t in totals:
        addr = t["key"].split("!")[-1]
        title = f"{t['label']} ({addr})" if t["label"] != addr else addr
        lines = [f"## {title} = {_fmt_report_num(t['value'])}"]
        if since:
            lines.append(f"(timeline since {since})")
        lines.append("")

        bf = t["built_from"]
        lines.append(
            f"- **Built from:** {bf['cells']} cell{'s' if bf['cells'] != 1 else ''}, "
            f"at most {bf['max_hops']} step{'s' if bf['max_hops'] != 1 else ''} deep"
        )
        if t["inputs"]:
            inp_parts = []
            for i in t["inputs"]:
                i_addr = i["cell"].split("!")[-1]
                lbl = f" ({i['label']})" if i["label"] and i["label"] != i_addr else ""
                inp_parts.append(f"{i_addr} {_fmt_report_num(i['value'])}{lbl}")
            lines.append(f"- **Inputs:** {', '.join(inp_parts)}")
        else:
            lines.append("- **Inputs:** none")

        empty_s = ", ".join(k.split("!")[-1] for k in t["empty_inputs"]) or "none"
        lines.append(f"- **Empty cells read:** {empty_s}")

        if t["typed_numbers"]:
            typed_s = " · ".join(
                f"{x['cell'].split('!')[-1]} {', '.join(_fmt_num(n) for n in x['numbers'])}"
                for x in t["typed_numbers"]
            )
        else:
            typed_s = "none"
        lines.append(f"- **Typed-in numbers (not visible as inputs):** {typed_s}")

        if t["decisions"]:
            dec_parts = []
            for d in t["decisions"]:
                d_addr = d["cell"].split("!")[-1]
                if d["status"] == "needs_re_review":
                    if d.get("reason") == "upstream_changed":
                        addrs = ", ".join(k.split("!")[-1] for k in (d.get("changed_upstream") or []))
                        st_s = f"needs re-review: upstream changed ({addrs})" if addrs else "needs re-review: upstream changed"
                    elif d.get("reason"):
                        st_s = f"needs re-review: {d['reason'].replace('_', ' ')}"
                    else:
                        st_s = "needs re-review"
                else:
                    st_s = d["status"]
                dec_parts.append(f"{d_addr} {d['verdict']}, {st_s} · \"{d['note']}\" ({d['by']})")
            dec_s = "; ".join(dec_parts)
        else:
            dec_s = "none"
        lines.append(f"- **Decisions:** {dec_s}")

        lines.append(f"- **Open problems:** {_report_problems_str(t['problems']['open'])}")
        lines.append(f"- **Acknowledged:** {_report_problems_str(t['problems']['acknowledged'])}")

        if t["timeline"]:
            lines.append("- **Timeline:**")
            for entry in t["timeline"]:
                at_s = entry["at"][:16].replace("T", " ")
                info = (details_by_tseq or {}).get(entry["tseq"])
                if info and entry["kind"] == "edit":
                    e = info["item"]
                    before = _fmt_cell_val(e["before_formula"], e["before_value"])
                    after = _fmt_cell_val(e["after_formula"], e["after_value"])
                    what = f"{e['cell'].split('!')[-1]} {before} → {after}"
                elif info and entry["kind"] == "outside":
                    ch_map = {ch["cell"]: ch for ch in info["item"]["cells"]}
                    parts = []
                    for ck in entry["cells"][:3]:
                        ch = ch_map.get(ck)
                        if ch is not None:
                            before = _fmt_cell_val(ch["before_formula"], ch["before_value"])
                            after = _fmt_cell_val(ch["after_formula"], ch["after_value"])
                            parts.append(f"{ck.split('!')[-1]} {before} → {after}")
                        else:
                            parts.append(ck.split("!")[-1])
                    if len(entry["cells"]) > 3:
                        parts.append(f"+{len(entry['cells']) - 3} more")
                    what = ", ".join(parts)
                else:
                    what = ", ".join(k.split("!")[-1] for k in entry["cells"])
                ov = f" (override: {entry['override_reason']})" if entry.get("override_reason") else ""
                if entry["delta"] is not None:
                    sign = "+" if entry["delta"] >= 0 else "−"
                    delta_part = f" · {t['label']} {sign}{_fmt_report_num(abs(entry['delta']))}"
                else:
                    delta_part = ""
                lines.append(f"  - {at_s} · {entry['by']} · {what}{ov}{delta_part}")
        else:
            lines.append("- **Timeline:** none")

        lc = t["last_changed"]
        lc_s = f"{lc['at'][:16].replace('T', ' ')} ({lc['by']})" if lc else "none"
        lines.append(f"- **Last changed:** {lc_s}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def cmd_report(args) -> int:
    with api.open_store(args.store) as s:
        payload = api.report(s, total=args.total, sheet=args.sheet, since=args.since)
        details: dict[int, dict] = {}
        if not args.json and any(t["timeline"] for t in payload["totals"]):
            for e in s.edits():
                details[e["tseq"]] = {"kind": "edit", "item": e}
            for c in s.changes():
                details[c["tseq"]] = {"kind": "outside", "item": c}
    _emit(args.json, payload, _freshness_note(payload["freshness"]) + _report_human(payload, details))
    return EXIT_OK


def _signed_effect(v: float) -> str:
    return f"+{_fmt_report_num(v)}" if v >= 0 else f"−{_fmt_report_num(abs(v))}"


def _drivers_human(p: dict) -> str:
    addr = p["total"].split("!")[-1]
    title = f"{p['label']} ({addr})" if p["label"] != addr else addr
    step_pct = _fmt_num(p["step"] * 100)
    lines = [f"What decides {title} = {_fmt_report_num(p['value'])} (each assumption moved ±{step_pct}%)"]

    assumptions = p.get("assumptions") or []
    if not assumptions:
        lines.append("  no numeric inputs or typed-in numbers found")
        return "\n".join(lines)

    shown = assumptions[:15]
    rows = []
    for i, a in enumerate(shown, 1):
        a_addr = a["cell"].split("!")[-1]
        if a["kind"] == "typed":
            desc = f"{a_addr} typed-in {_fmt_num(a['number'])}"
            note = "typed into a formula, not visible as an input"
        else:
            lbl = f" ({a['label']})" if a["label"] and a["label"] != a_addr else ""
            desc = f"{a_addr} input {_fmt_num(a['number'])}{lbl}"
            note = ""
        if a["not_recomputed"]:
            eff = "not recomputed"
        elif abs(a["up"] + a["down"]) > 0.5:
            eff = f"{_signed_effect(a['up'])} / {_signed_effect(a['down'])}"
        else:
            eff = f"±{_fmt_report_num(abs(a['up']))}"
        rows.append((f"{i:>3}. {desc}", eff, note))

    col_w = max(len(r[0]) for r in rows) + 2
    eff_w = max(len(r[1]) for r in rows)
    for left, eff, note in rows:
        if note:
            lines.append(f"{left:<{col_w}} {eff:<{eff_w}}   {note}")
        else:
            lines.append(f"{left:<{col_w}} {eff}")

    if len(assumptions) > 15:
        lines.append(f"  … and {len(assumptions) - 15} more")

    top_n = min(5, len(assumptions))
    typed_top = sum(1 for a in assumptions[:top_n] if a["kind"] == "typed")
    lines.append(f"{typed_top} of the top {top_n} are typed into formulas.")
    return "\n".join(lines)


def cmd_drivers(args) -> int:
    with api.open_store(args.store) as s:
        payload = api.drivers(s, args.cell, step=args.step, limit=args.limit)
    _emit(args.json, payload, _freshness_note(payload["freshness"]) + _drivers_human(payload))
    return EXIT_OK


def _cypher_human(p: dict) -> str:
    lines = []
    for w in p["warnings"]:
        lines.append(f"warning: {w['message']}")
    if p["recipe"]:
        lines.append(p["recipe"])
        lines.append("")
    lines.append(f"{len(p['rows'])} row(s){' (truncated)' if p['truncated'] else ''}")
    lines += [json.dumps(r, default=str) for r in p["rows"][:50]]
    return "\n".join(lines)


def cmd_cypher(args) -> int:
    with api.open_store(args.store) as s:
        payload = api.read_cypher(s, args.query)
    _emit(args.json, payload, _freshness_note(payload["freshness"]) + _cypher_human(payload))
    return EXIT_OK


def cmd_export_web(args) -> int:
    if args.out is not None:
        out_path = Path(args.out)
    else:
        root = resources.checkout_root()
        if root is None:
            raise Usage("outside a repository checkout, pass --out FILE (for example --out el-paso.json)")
        out_path = root / "web" / "data" / "el-paso.json"
    payload = api.export_web(args.workbook, out=out_path)
    _emit(
        args.json,
        payload,
        f"exported {payload['workbook']['name']}: {payload['cells']} cells, {payload['edges']} links → {payload['out']}",
    )
    return EXIT_OK


def cmd_web(args) -> int:
    target_dir = resources.web_dir()
    if not target_dir.exists():
        raise Usage(f"no web directory at {target_dir}")
    from cellwise.webserve import make_server
    try:
        httpd = make_server(target_dir, args.port, llm_url=args.llm_url)
    except ValueError as e:
        raise Usage(str(e)) from e
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"
    print(url, flush=True)
    print(f"workbook graph: {url}graph.html   (Ctrl+C to stop)", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return EXIT_OK


def cmd_mcp(args) -> int:
    from cellwise.mcp_server import serve

    serve(args.store)
    return EXIT_OK


def _pkg_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _demo_store_status(path: Path) -> str:
    if not path.exists():
        return "missing"
    if not (path / "manifest.json").exists():
        return "not_a_demo_store"
    try:
        with Store(path, read_only=True) as s:
            wb = s.workbook()
    except Exception:
        return "not_a_demo_store"
    if wb.get("name") != "el-paso-window-rock-2001.xls" or not wb.get("input_path"):
        return "not_a_demo_store"
    src = (path / wb["input_path"]).resolve()
    if not src.exists():
        return "stale"
    return "fresh" if hashlib.sha256(src.read_bytes()).hexdigest() == wb.get("input_sha256") else "stale"


def cmd_doctor(args) -> int:
    py_ver = platform.python_version()
    py_ok = sys.version_info >= (3, 10)
    cw_ver = _pkg_version("cellwise")
    rel_ver = _pkg_version("relate-db")
    mcp_ver = _pkg_version("mcp")
    rel_cli = shutil.which("relate")
    key_set = bool(os.environ.get("ANTHROPIC_API_KEY"))
    demo_status = _demo_store_status(Path("data/el-paso"))
    payload = {
        "python": py_ver,
        "python_ok": py_ok,
        "cellwise": cw_ver,
        "relate_db": rel_ver,
        "mcp": mcp_ver,
        "relate_cli": rel_cli,
        "anthropic_key_set": key_set,
        "demo_store": demo_status,
    }
    lines = [
        f"{'✓' if py_ok else '✗'} python {py_ver}",
        f"{'✓' if cw_ver else '✗'} cellwise {cw_ver or 'not installed'}",
        f"{'✓' if rel_ver else '✗'} relate-db {rel_ver or 'not installed'}",
        f"{'✓' if mcp_ver else 'optional:'} mcp {mcp_ver or 'not installed'}",
        f"{'✓' if rel_cli else 'optional:'} relate CLI {rel_cli or 'not found'}",
        f"{'✓' if key_set else 'optional:'} ANTHROPIC_API_KEY {'set' if key_set else 'not set'}",
        (
            "optional: demo store (only in a repo clone)"
            if demo_status == "missing" and resources.checkout_root() is None
            else f"{'✓' if demo_status == 'fresh' else '✗'} demo store data/el-paso: {demo_status}"
        ),
    ]
    _emit(args.json, payload, "\n".join(lines))
    return EXIT_OK if (py_ok and rel_ver is not None) else EXIT_RUNTIME


# The demo store's fixed build time, so a reset reproduces the committed data/el-paso byte for byte.
DEMO_BUILT_AT = "2026-12-01T00:00:00+00:00"


def cmd_reset_demo(args) -> int:
    store_path = Path(args.store)
    if store_path.exists():
        if not store_path.is_dir():
            raise Usage(f"{store_path} is not a directory")
        if any(store_path.iterdir()):
            if not (store_path / "manifest.json").exists():
                raise Usage(f"{store_path} is not a Cellwise store")
            with Store(store_path, read_only=True) as s:
                wb = s.workbook()
            if wb.get("name") != "el-paso-window-rock-2001.xls":
                raise Usage(f"{store_path} is not the El Paso demo store")
    raw_bytes = files("cellwise.examples").joinpath(EXAMPLE).read_bytes()
    target_wb = store_path.resolve().parent / "el-paso.cells.json"
    target_wb.parent.mkdir(parents=True, exist_ok=True)
    target_wb.write_bytes(raw_bytes)
    if store_path.exists():
        shutil.rmtree(store_path)
    doc = load_any(target_wb)
    with Store(store_path) as s:
        s.load(doc, source=target_wb, built_at=DEMO_BUILT_AT)
        wb = s.workbook()
    payload = {"store": str(args.store), "workbook": wb, "decisions": 0, "edits": 0}
    _emit(
        args.json,
        payload,
        f"demo reset: {args.store} rebuilt from the packaged El Paso example (0 decisions, 0 edits)",
    )
    return EXIT_OK


def cmd_demo(args) -> int:
    raw_bytes = files("cellwise.examples").joinpath(EXAMPLE).read_bytes()
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        src = tmp_dir / "el-paso.cells.json"
        src.write_bytes(raw_bytes)
        store_path = tmp_dir / "el-paso"
        doc = load_any(src)
        with Store(store_path) as s:
            s.load(doc, source=src)
            wb = s.workbook()

            r1 = api.impact(s, "L14")
            r2 = api.risks(s)
            r3 = api.simulate(s, "I29", value=0.4)
            r4 = api.simulate(s, "L29", formula="L27*(1+I29)")
            r5 = api.decide(s, "L29", "intentional", "30% range agreed with finance", by="finance")
            try:
                api.apply(s, "L29", formula="L27*(1+I29)", by="agent")
                raise RuntimeError("expected BlockedByDecision")
            except BlockedByDecision as e:
                r6 = {"kind": e.kind, "message": e.message, "exit_code": e.exit_code, "decision": e.decision}
            r7 = api.apply(
                s,
                "L29",
                formula="L27*(1+I29)",
                override_reason="finance asked to wire the input",
                by="agent",
            )
            r8 = api.simulate(s, "I29", value=0.4)
            r9 = api.history(s)

    n32 = next(t for t in r1["totals"] if t["key"].endswith("!N32"))
    before_map = {t["key"]: t for t in r3["totals"]}
    after_map = {t["key"]: t for t in r8["totals"]}
    before_delta = before_map[n32["key"]]["delta"] if n32["key"] in before_map else 0
    after_delta = after_map[n32["key"]]["delta"]
    summary = {
        "total": n32["key"],
        "label": n32["label"],
        "before_fix_delta": before_delta,
        "after_fix_delta": after_delta,
    }

    t_after = after_map[n32["key"]]
    after_sign = "+" if t_after["delta"] >= 0 else "−"
    new_feed = ", ".join(t.split("!")[-1] for t in r4["new_input_totals"][r4["new_inputs"][0]])
    steps = [
        {
            "n": 1, "key": "impact", "title": "What pipeline cost cell L14 feeds",
            "command": "cellwise impact L14 --store data/el-paso", "exit_code": 0, "result": r1,
            "_lines": [f"    {n32['label']}  {_money(n32['value'])}   ({n32['hops']} steps: {' → '.join(k.split('!')[-1] for k in n32['path'])})"],
        },
        {
            "n": 2, "key": "risks", "title": "Problems already in the sheet",
            "command": "cellwise problems --store data/el-paso", "exit_code": 0, "result": r2,
            "_lines": [f"    {r2['counts']['input_ignored']} ignored inputs: {r2['risks'][0]['detail']}"],
        },
        {
            "n": 3, "key": "simulate_input", "title": "Preview changing I29 from 0.3 to 0.4",
            "command": "cellwise simulate I29 --value 0.4 --store data/el-paso", "exit_code": 0, "result": r3,
            "_lines": ["    no final total reads this cell: changing it moves nothing"] if not r3["totals"] else
                      [f"    {t['label']}  {'+' if t['delta'] >= 0 else '−'}{_money(abs(t['delta']))}" for t in r3["totals"]],
        },
        {
            "n": 4, "key": "simulate_fix", "title": "Preview wiring L29 to I29",
            "command": 'cellwise simulate L29 --formula "L27*(1+I29)" --store data/el-paso', "exit_code": 0, "result": r4,
            "_lines": [f"    new input I29 would now feed: {new_feed}"],
        },
        {
            "n": 5, "key": "decide", "title": "Finance marks L29 intentional",
            "command": 'cellwise decide L29 --verdict intentional --note "30% range agreed with finance" --by finance --store data/el-paso',
            "exit_code": 0, "result": r5,
            "_lines": [f"    {r5['id']}  L29  {r5['verdict']}  {r5['status']}  \"{r5['note']}\""],
        },
        {
            "n": 6, "key": "apply_blocked", "title": "Agent tries to apply the fix without an override",
            "command": 'cellwise apply L29 --formula "L27*(1+I29)" --by agent --store data/el-paso',
            "exit_code": 4, "result": r6,
            "_lines": [f"    blocked (exit 4): {r6['message']}"],
        },
        {
            "n": 7, "key": "apply_override", "title": "Finance agrees; agent applies with an override reason",
            "command": 'cellwise apply L29 --formula "L27*(1+I29)" --by agent --override-reason "finance asked to wire the input" --store data/el-paso',
            "exit_code": 0, "result": r7,
            "_lines": [f"    written=True  backup: {r7['backup']}"],
        },
        {
            "n": 8, "key": "simulate_input_after", "title": "Preview changing I29 from 0.3 to 0.4 again",
            "command": "cellwise simulate I29 --value 0.4 --store data/el-paso", "exit_code": 0, "result": r8,
            "_lines": [f"    {t_after['label']}  {_money(t_after['before'])} → {_money(t_after['after'])}  ({after_sign}{_money(abs(t_after['delta']))})"],
        },
        {
            "n": 9, "key": "history", "title": "Inspect the audit trail",
            "command": "cellwise history --store data/el-paso", "exit_code": 0, "result": r9,
            "_lines": ["    " + line for line in _history_human(r9).splitlines()[:3]],
        },
    ]

    before_s = "0" if before_delta == 0 else f"{'+' if before_delta > 0 else '−'}{_money(abs(before_delta))}"
    after_s = f"{'+' if after_delta >= 0 else '−'}{_money(abs(after_delta))}"
    human_lines = [
        "Example: a real Enron workbook, 'El Paso Window Rock: Estimated Costs of Facilities' (2001)",
        "Range input I29 holds 30%, but L29 computes L27*1.3 with the number typed in, so I29 does nothing.",
        "",
    ]
    for st in steps:
        human_lines.append(f"[{st['n']}/9] {st['title']}")
        human_lines.append(f"  $ {st['command']}")
        human_lines.extend(st.pop("_lines"))
    human_lines.extend([
        "",
        f"Before the fix, moving the range input I29 from 30% to 40% changed {n32['label']} by {before_s}. After the fix: {after_s}.",
        (
            "Try it on the committed graph: cellwise impact L14 --store data/el-paso  (cellwise reset-demo puts it back)"
            if resources.checkout_root() is not None
            else "Try it yourself: cellwise reset-demo --store ./el-paso, then cellwise impact L14 --store ./el-paso"
        ),
    ])

    payload = {"workbook": wb, "steps": steps, "summary": summary, "impact": r1}
    _emit(args.json, payload, "\n".join(human_lines))
    return EXIT_OK


_HELP_EPILOG = """1. Find
  problems     problems already in the workbook: ignored inputs, typed-in numbers, formulas that break their neighbours' pattern, ranges that stop short
  audit        run checks across all workbooks in a directory
  checks       list the named Cypher checks in the vault

2. Understand
  impact       every final total a cell feeds, with the route
  drivers      rank which inputs and typed-in numbers decide a total
  report       explain where each total comes from: inputs, typed-in numbers, decisions, problems, and changes

3. Try
  simulate     preview an edit: which totals move and by how much (nothing is written)
  scenario     save a preview with your reasoning, list saved ones, or re-run one on today's file

4. Decide
  decide       record a decision (intentional or accidental) on a cell
  decisions    list recorded decisions and their current status

5. Apply
  apply        write an edit to the workbook, back up the original, and rebuild the graph

6. Prove
  history      list edits and outside changes recorded in the graph
  cypher       run your own read-only Cypher, checked for path traps

Setup and tools
  demo         run the built-in example (no setup, no key)
  reset-demo   rebuild the El Paso demo store from the packaged example
  doctor       check Python, Relate, MCP, and demo store health
  load         build the graph for a workbook (.xlsx or cells.json)
  web          serve the static Cellwise browser page on 127.0.0.1
  export-web   export a workbook and vault check queries as JSON for the browser page
  mcp          run the Cellwise MCP server on stdio
"""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="cellwise",
        description="Before you change a number: see every total a spreadsheet cell feeds.",
        epilog=_HELP_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    p = sub.add_parser("load", description="build the graph for a workbook (.xlsx or cells.json)")
    p.add_argument("workbook")
    p.add_argument("--store", required=True, help="directory for the Relate store")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_load)

    p = sub.add_parser("impact", description="every final total a cell feeds, with the route "
                                             "(--upstream: every cell that feeds it)")
    p.add_argument("cell", help="'Sheet!A1', or 'A1' for a one-sheet workbook")
    p.add_argument("--store", required=True)
    p.add_argument("--upstream", action="store_true", help="list every cell that feeds this one instead")
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_impact)

    p = sub.add_parser("scenario", description="save a preview as a named scenario with your reasoning, list them, "
                                               "or re-run one on today's workbook (nothing is written)")
    p.add_argument("action", choices=["save", "list", "rerun"])
    p.add_argument("cell", nargs="?", help="save: the cell to change; rerun: the scenario id")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--value")
    g.add_argument("--formula")
    p.add_argument("--name")
    p.add_argument("--note")
    p.add_argument("--by", default="human")
    p.add_argument("--store", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_scenario)

    p = sub.add_parser("simulate", description="preview an edit: which totals move and by how much (nothing is written)")
    p.add_argument("cell")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--value", help="new constant value")
    g.add_argument("--formula", help="new formula, with or without the leading =")
    p.add_argument("--store", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_simulate)

    p = sub.add_parser("apply", description="write an edit to the workbook, back up the original, and rebuild the graph")
    p.add_argument("cell")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--value", help="new constant value")
    g.add_argument("--formula", help="new formula, with or without the leading =")
    p.add_argument("--override-reason", default=None)
    p.add_argument("--by", default="human")
    p.add_argument("--store", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_apply)

    p = sub.add_parser(
        "problems",
        aliases=["risks"],
        description="problems already in the workbook: ignored inputs, typed-in numbers, formulas that break their neighbours' pattern, ranges that stop short",
    )
    p.add_argument("--store", required=True)
    p.add_argument("--vault", default=None, help="directory of the check vault")
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_risks)

    p = sub.add_parser("checks", aliases=["smells"], description="list the named Cypher checks in vault/Smell")
    p.add_argument("--vault", default=None, help="directory of the check vault")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_smells)

    p = sub.add_parser("decide", description="record a decision (intentional or accidental) on a cell")
    p.add_argument("cell")
    p.add_argument("--verdict", required=True)
    p.add_argument("--note", default="")
    p.add_argument("--by", default="human")
    p.add_argument("--store", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_decide)

    p = sub.add_parser("decisions", description="list recorded decisions and their current status")
    p.add_argument("--store", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_decisions)

    p = sub.add_parser("history", description="list edits and outside changes recorded in the graph")
    p.add_argument("--store", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_history)

    p = sub.add_parser("report", description="explain where each total comes from: inputs, typed-in numbers, decisions, problems, and changes")
    p.add_argument("--total", default=None, help="cell key or shorthand address (default: every final total)")
    p.add_argument("--sheet", default=None, help="report every final total on this sheet")
    p.add_argument("--since", default=None, help="only include timeline entries at or after this ISO date/datetime")
    p.add_argument("--store", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_report)

    p = sub.add_parser("cypher", description="run your own read-only Cypher, checked for path traps")
    p.add_argument("query")
    p.add_argument("--store", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_cypher)

    p = sub.add_parser("drivers", description="rank which inputs and typed-in numbers decide a total")
    p.add_argument("cell", help="'Sheet!A1', or 'A1' for a one-sheet workbook")
    p.add_argument("--step", type=float, default=0.1, help="fractional bump (default: 0.1 for ±10%%)")
    p.add_argument("--limit", type=int, default=200, help="maximum assumptions to preview")
    p.add_argument("--store", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_drivers)

    p = sub.add_parser("export-web", description="export a workbook and vault check queries as JSON for the browser page")
    p.add_argument("workbook", nargs="?", default=None, help="workbook (.xlsx or cells.json; default: El Paso example)")
    p.add_argument("--out", default=None, help="output JSON path (default: web/data/el-paso.json)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_export_web)

    p = sub.add_parser("web", description="serve the static Cellwise browser page on 127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--llm-url", default=None, help="local model server for the page's AI panel (default $CELLWISE_LLM_URL or http://127.0.0.1:1235, LM Studio)")
    p.set_defaults(fn=cmd_web)

    p = sub.add_parser("mcp", description="run the Cellwise MCP server on stdio")
    p.add_argument("--store", required=True)
    p.set_defaults(fn=cmd_mcp)

    p = sub.add_parser("demo", description="run the built-in example (no setup, no key)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_demo)

    p = sub.add_parser("reset-demo", description="rebuild the El Paso demo store from the packaged example")
    p.add_argument("--store", default="data/el-paso")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_reset_demo)

    p = sub.add_parser("doctor", description="check Python, Relate, MCP, and demo store health")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_doctor)

    p = sub.add_parser("audit", description="run checks across all workbooks in a directory")
    p.add_argument("dir")
    p.add_argument("--out", default=None)
    p.add_argument("--write-vault", default=None)
    p.add_argument("--timeout", type=float, default=120.0)
    p.add_argument("--jobs", type=int, default=None)
    p.add_argument("--source-note", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_audit)

    args = ap.parse_args(argv)
    # A console that can't print a character (a cp1252 Windows console and "→") shows "?" instead of failing.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    try:
        return args.fn(args)
    except ApiError as e:
        extra = {"decision": e.decision} if isinstance(e, BlockedByDecision) else None
        return _fail(getattr(args, "json", False), e.kind, e.message, e.exit_code, extra=extra)
    except Exception as e:  # last resort: still answer in the requested format
        return _fail(getattr(args, "json", False), "runtime_error", f"{type(e).__name__}: {e}", EXIT_RUNTIME)


if __name__ == "__main__":
    sys.exit(main())
