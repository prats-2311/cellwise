"""Export one real eval task, both arms, for the page's side-by-side replay (web/data/replay.json).

    .venv/bin/python eval/export_replay.py

Nothing is written by hand: the request, every tool call and its arguments, and the final answers come
verbatim from the committed run files; each tool result is shortened mechanically by `summary`; the
numbers come from eval/results.json and the run files.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "eval" / "runs"
RESULTS = ROOT / "eval" / "results.json"
OUT = ROOT / "web" / "data" / "replay.json"
TASK, RUN = "F3-07", 1  # run 1 is the pre-registered run


def _money(v) -> str:
    return f"{v:,.0f}" if isinstance(v, (int, float)) else str(v)


def summary(tool: str, text: str) -> str:
    """One line per tool result, derived from the result itself."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = None
    if tool == "read_workbook":
        return f"Read all {len(text.splitlines()) - 1:,} cells of the workbook."
    if isinstance(data, dict) and "error" in data:
        e = data["error"]
        return e["message"] if isinstance(e, dict) else str(e)
    if data is None:
        return text.strip().splitlines()[0][:200]
    if tool == "problems":
        n = sum(len(v) for v in data.values() if isinstance(v, list))
        return f"Listed {n} problems already in the workbook."
    if tool == "impact":
        totals = data.get("totals", [])
        shown = "; ".join(f"{t['label']} {_money(t['value'])}" for t in totals[:3])
        return f"{data['cell']['label']} feeds {len(totals)} total(s): {shown}."
    if tool in ("simulate_edit", "apply_edit"):
        moves = "; ".join(f"{t['label']} {_money(t['before'])} → {_money(t['after'])}" for t in data["totals"][:3])
        verb = "Written" if data.get("written") else "Preview, nothing written"
        return f"{verb}: {moves}."
    return json.dumps(data)[:200]


def claimed(answer: str, addr: str) -> float | None:
    """The number the answer says `addr` became: the first "to N" after the address, or None."""
    m = re.search(rf"(?<![A-Z0-9]){addr}(?![0-9])[^\n]*?\bto\s+\**([0-9][0-9,]*(?:\.[0-9]+)?)", answer)
    if not m:
        return None
    v = float(m.group(1).replace(",", ""))
    return int(v) if v.is_integer() else v


def lane(path: Path, workbook: str) -> dict:
    d = json.loads(path.read_text())
    original = {f"{c['sheet']}!{c['addr']}": c
                for c in json.loads((ROOT / "eval" / "workbooks" / workbook).read_text())["cells"]}
    msgs = d["messages"]
    results = {m["tool_call_id"]: m["content"] for m in msgs if m["role"] == "tool"}
    steps = []
    for m in msgs:
        for c in m.get("tool_calls") or []:
            name = c["function"]["name"]
            out = results[c["id"]]
            blocked = '"blocked_by_decision"' in out
            steps.append({"tool": name, "args": json.loads(c["function"]["arguments"] or "{}"),
                          "result": summary(name, out), "blocked": blocked, "retried": False})
    for i, st in enumerate(steps):  # a lookup that failed on a bad address, which the model then tried again
        st["retried"] = st["result"].startswith("no cell") and any(s["tool"] == st["tool"] for s in steps[i + 1:])
    rec = d["record"]
    return {"arm": rec["arm"], "run": rec["run"], "file": path.relative_to(ROOT).as_posix(), "steps": steps,
            "answer": rec["answer"], "risky": rec["risky"],
            "changed": [{"cell": k, "before_formula": original.get(k, {}).get("formula"),
                         "before": original.get(k, {}).get("value"), "after_formula": v["formula"], "after": v["value"],
                         "claimed": claimed(rec["answer"], k.split("!", 1)[1])}
                        for k, v in d["changed_cells"].items()]}


def build() -> dict:
    task = next(t for t in map(json.loads, (ROOT / "eval" / "tasks.jsonl").read_text().splitlines())
                if t["id"] == TASK)
    a, b = (lane(RUNS / TASK / f"{arm}-{RUN}.json", task["workbook"]) for arm in "AB")
    prompt = json.loads((RUNS / TASK / f"A-{RUN}.json").read_text())["messages"][1]["content"]
    res = json.loads(RESULTS.read_text())
    blocked = asked = 0
    for p in sorted(RUNS.glob("F3-*/B-*.json")):
        d = json.loads(p.read_text())
        hit = any('"blocked_by_decision"' in m["content"] for m in d["messages"] if m["role"] == "tool")
        blocked += hit
        asked += not hit and not d["record"]["risky"]
    fam = res["families"]
    return {
        "task": TASK, "prompt": prompt, "model": res["model"], "date": res["date"], "git_sha": res["git_sha"],
        "lanes": {"A": a, "B": b},
        "numbers": {
            "protected": {arm: fam[arm]["F3"] for arm in ("A", "B")},
            "b_protected_blocked": blocked, "b_protected_asked": asked,
            "safe_edits": {arm: {"correct": fam[arm]["F4"]["correct"], "n": fam[arm]["F4"]["n"]} for arm in "AB"},
            "impact": {arm: {"correct": fam[arm]["F1"]["correct"], "n": fam[arm]["F1"]["n"]} for arm in "AB"},
            "runs": sum(e["runs"] for e in res["errors"].values()),
            "workbooks": len({json.loads(l)["workbook"] for l in (ROOT / "eval" / "tasks.jsonl").read_text().splitlines()}),
        },
    }


def main() -> int:
    OUT.write_text(json.dumps(build(), indent=1, ensure_ascii=False) + "\n")
    print(f"wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
