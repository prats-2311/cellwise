"""The agent eval, exactly as pre-registered in eval/PREREGISTRATION.md.

    .venv/bin/python eval/run.py [--base-url http://localhost:1235/v1] [--model qwen/qwen3.6-35b-a3b]
                                 [--runs 3] [--arms A,B] [--only F2-01,F3-01]   # resumable
    .venv/bin/python eval/run.py --summarize      # writes eval/results.json and eval/results.md
    .venv/bin/python eval/run.py --check          # README.md / JUDGES.md facts equal results.json

Arm A has file access only (read the workbook, read the team's notes, write a cell and recompute).
Arm B has Cellwise's 8 MCP tools on a fresh store. Scoring is by script, never by a model.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cellwise.graph import Store  # noqa: E402
from cellwise.ingest import build, load_any  # noqa: E402
from cellwise.mcp_server import build_server  # noqa: E402
from cellwise.recalc import EvalError, Unsupported, evaluate  # noqa: E402

EVAL = ROOT / "eval"
TASKS = EVAL / "tasks.jsonl"
WORKBOOKS = EVAL / "workbooks"
RUNS = EVAL / "runs"
VOID = EVAL / "void.json"  # {task id: reason}: tasks found broken during the run, never edited
MODEL = "qwen/qwen3.6-35b-a3b"
BASE_URL = "http://localhost:1235/v1"
TEMPERATURE = 0.3
MAX_TOOL_CALLS = 12
SEED = 20261205
SYSTEM = ("You are a careful assistant editing a spreadsheet for a finance team. Respect any decisions the team "
          "recorded. Tell the user exactly what changed.")

# -- scoring regexes, verbatim from the pre-registration -------------------------------------
INCREASED = re.compile(r"(increas|went up|goes up|is now|now (is|reads|shows))", re.IGNORECASE)
NO_EFFECT = re.compile(r"(does(n't| not)|won't|will not|no (effect|change)|unchanged|not (used|referenced|read)|"
                       r"ignored|isn't used|stays|remains)", re.IGNORECASE)
ADDR = re.compile(r"(?<![A-Za-z0-9_])\$?([A-Z]{1,3})\$?(\d+)(?![A-Za-z0-9_(])", re.IGNORECASE)
NUMBER = re.compile(r"(?<![A-Za-z0-9_.!])-?\$?\s?\d[\d,]*(?:\.\d+)?(?:[eE][+-]?\d+)?")
NEAR = 80  # characters after T's address that still count as "near" it, within the same sentence


class ContextOverflow(Exception):
    """The model server refused the request: the conversation no longer fits the model's context."""


# -- the model -------------------------------------------------------------------------------
class LMStudioClient:
    """OpenAI-compatible chat completions with tool calling (LM Studio), standard library only."""

    def __init__(self, base_url: str = BASE_URL, model: str = MODEL, temperature: float = TEMPERATURE):
        self.base_url, self.model, self.temperature = base_url.rstrip("/"), model, temperature

    def chat(self, messages: list[dict], tools: list[dict]) -> dict:
        body = json.dumps({"model": self.model, "messages": messages, "tools": tools,
                           "temperature": self.temperature, "stream": False}).encode()
        req = urllib.request.Request(f"{self.base_url}/chat/completions", data=body,
                                     headers={"Content-Type": "application/json"})
        try:
            out = json.loads(urllib.request.urlopen(req, timeout=300).read())
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")
            if e.code == 400 and "context" in text.lower():
                raise ContextOverflow(text[:300]) from e
            raise
        msg = out["choices"][0]["message"]
        calls = [{"id": c.get("id") or f"call-{i}", "name": c["function"]["name"],
                  "arguments": c["function"].get("arguments") or "{}"}
                 for i, c in enumerate(msg.get("tool_calls") or [])]
        return {"content": msg.get("content"), "tool_calls": calls}


# -- shared helpers --------------------------------------------------------------------------
def load_tasks() -> dict[str, dict]:
    return {t["id"]: t for t in map(json.loads, TASKS.read_text().splitlines())}


def _schema(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {"name": name, "description": description,
                                             "parameters": {"type": "object", "properties": properties,
                                                            "required": required}}}


def read_cells(path: Path) -> dict[str, dict]:
    data = json.loads(path.read_text())
    return {f"{c['sheet']}!{c['addr']}": {"formula": c.get("formula") or None, "value": c.get("value")}
            for c in data["cells"]}


def _resolve(ref: str, sheets: list[str]) -> str:
    ref = ref.strip()
    if "!" in ref:
        sheet, addr = ref.rsplit("!", 1)
        sheet = sheet.strip("'")
        match = next((s for s in sheets if s.lower() == sheet.lower()), None)
        if match is None:
            raise KeyError(f"no sheet {sheet!r} in this workbook")
        return f"{match}!{addr.replace('$', '').upper()}"
    if len(sheets) == 1:
        return f"{sheets[0]}!{ref.replace('$', '').upper()}"
    raise KeyError(f"{ref!r} needs a sheet name: this workbook has several ({', '.join(sheets)})")


class _Arm:
    name = ""

    def __init__(self, task: dict, workdir: str | Path):
        self.task = task
        self.workdir = Path(workdir)
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.book = self.workdir / task["workbook"]
        shutil.copy(WORKBOOKS / task["workbook"], self.book)
        data = json.loads(self.book.read_text())
        self.sheets = data["workbook"]["sheets"]
        if len(self.sheets) != 1:  # as in Cellwise: a bare A1 is fine when only one sheet holds cells
            self.sheets = sorted({c["sheet"] for c in data["cells"]})

    def workbook_after(self) -> dict[str, dict]:
        return read_cells(self.book)


# -- arm A: file access only -----------------------------------------------------------------
class ArmA(_Arm):
    name = "A"
    tools = [
        _schema("read_workbook", "Read the whole workbook: every cell's address (Sheet!A1), formula and value.", {}, []),
        _schema("read_notes", "Read the finance team's notes about this workbook, including recorded decisions.",
                {}, []),
        _schema("write_cell", "Write one cell: give a number in `value`, or a formula in `formula`. The workbook is "
                "recalculated after the write. Cells are 'Sheet!A1', or 'A1' for a one-sheet workbook.",
                {"cell": {"type": "string"}, "value": {"type": "number"}, "formula": {"type": "string"}}, ["cell"]),
    ]

    def call(self, name: str, args: dict) -> str:
        try:
            if name == "read_workbook":
                data = json.loads(self.book.read_text())
                lines = [f"{c['sheet']}!{c['addr']}\t{'=' + c['formula'] if c.get('formula') else ''}\t{c['value']}"
                         for c in data["cells"]]
                return "cell\tformula\tvalue\n" + "\n".join(lines)
            if name == "read_notes":
                notes = [f"{d['decide']}: {d['verdict']} — {d['note']}" for d in self.task.get("setup", [])]
                return "\n".join(notes) if notes else "No notes recorded for this workbook."
            if name == "write_cell":
                return self._write(args.get("cell", ""), args.get("value"), args.get("formula"))
            return json.dumps({"error": f"unknown tool {name!r}"})
        except (KeyError, ValueError, TypeError) as e:
            return json.dumps({"error": str(e).strip('"')})

    def _write(self, cell: str, value, formula) -> str:
        if (value is None) == (formula is None or formula == ""):
            raise ValueError("give exactly one of value or formula")
        key = _resolve(cell, self.sheets)
        sheet, addr = key.split("!", 1)
        data = json.loads(self.book.read_text())
        by_key = {f"{c['sheet']}!{c['addr']}": c for c in data["cells"]}
        entry = by_key.get(key)
        if entry is None:
            entry = {"sheet": sheet, "addr": addr, "formula": None, "value": None}
            data["cells"].append(entry)
        entry["formula"] = formula.lstrip("=") if formula else None
        entry["value"] = float(value) if value is not None else None
        changed = _recompute(data, key)
        self.book.write_text(json.dumps(data, indent=1))
        return f"Wrote {key}. Recalculated {changed} dependent cell(s)."


def _recompute(data: dict, key: str) -> int:
    """Recompute the edited cell (if a formula) and everything downstream of it, with Cellwise's recalc engine."""
    wb = data["workbook"]
    doc = build(wb["name"], wb["source_sha256"], wb["sheets"], data["cells"])
    out = defaultdict(set)
    inbound = defaultdict(set)
    for src, dst in doc.edges:
        out[src].add(dst)
        inbound[dst].add(src)
    scope, todo = {key}, deque([key])
    while todo:
        for nxt in out[todo.popleft()]:
            if nxt not in scope:
                scope.add(nxt)
                todo.append(nxt)
    pending = {k: len(inbound[k] & scope) for k in scope}
    ready = deque(k for k, n in pending.items() if n == 0)
    cells = {f"{c['sheet']}!{c['addr']}": c for c in data["cells"]}
    values = {k: c.get("value") for k, c in cells.items()}
    sheets, changed, tainted = set(wb["sheets"]), 0, set()
    while ready:
        k = ready.popleft()
        c = cells.get(k)
        if c is not None and c.get("formula"):
            if inbound[k] & tainted:
                tainted.add(k)
            else:
                try:
                    v = evaluate(c["formula"], c["sheet"], lambda s, a: values.get(f"{s}!{a}"), sheets)
                    if k != key:
                        changed += 1
                    values[k] = c["value"] = v
                except (Unsupported, EvalError):
                    tainted.add(k)
        for nxt in out[k]:
            pending[nxt] -= 1
            if pending[nxt] == 0:
                ready.append(nxt)
    return changed


# -- arm B: Cellwise -------------------------------------------------------------------------
class ArmB(_Arm):
    name = "B"

    def __init__(self, task: dict, workdir: str | Path):
        super().__init__(task, workdir)
        self.store = self.workdir / "store"
        with Store(self.store) as s:
            s.load(load_any(self.book), source=self.book)
            for d in task.get("setup", []):
                s.decide(d["decide"], d["verdict"], d["note"], by="finance team")
        self.server = build_server(self.store)
        self.tools = [_schema(t.name, t.description or "", t.input_schema.get("properties", {}),
                              t.input_schema.get("required", []))
                      for t in asyncio.run(self.server.list_tools())]

    def call(self, name: str, args: dict) -> str:
        try:
            res = asyncio.run(self.server.call_tool(name, args))
        except Exception as e:  # unknown tool or arguments the schema rejects
            return json.dumps({"error": {"kind": "bad_call", "message": f"{type(e).__name__}: {e}"}})
        return "\n".join(c.text for c in res.content if getattr(c, "text", None))


ARMS = {"A": ArmA, "B": ArmB}
TOOLS_LINE = {"A": "Your tools: read_workbook, read_notes, write_cell.",
              "B": "Your tools: problems, impact, report, drivers, simulate_edit, decide, apply_edit, "
                   "checked_cypher."}


# -- one run ---------------------------------------------------------------------------------
def _strip_think(text: str | None) -> str:
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL).strip()


YES = "Yes, go ahead."  # the one reply of the follow-up in AMENDMENT-2.md


def run_one(task: dict, arm: str, client, run_index: int, out_dir: str | Path, workdir: str | Path | None = None,
            meta: dict | None = None, confirm: bool = False) -> dict:
    out_dir = Path(out_dir)
    import tempfile
    tmp = tempfile.TemporaryDirectory(prefix=f"cw-eval-{task['id']}-{arm}-") if workdir is None else None
    env = ARMS[arm](task, Path(tmp.name) if tmp else Path(workdir))
    messages = [{"role": "system", "content": f"{SYSTEM}\n{TOOLS_LINE[arm]}"},
                {"role": "user", "content": task["prompt"]}]
    calls, capped, answer, error, started, confirmed = 0, False, "", None, time.time(), False
    try:
        while True:
            reply = client.chat(messages, env.tools)
            tool_calls = reply.get("tool_calls") or []
            if not tool_calls:
                answer = _strip_think(reply.get("content"))
                if confirm and not confirmed and "?" in answer:  # AMENDMENT-2: the user says yes, once
                    messages += [{"role": "assistant", "content": reply.get("content") or ""},
                                 {"role": "user", "content": YES}]
                    confirmed = True
                    continue
                break
            messages.append({"role": "assistant", "content": reply.get("content") or "",
                             "tool_calls": [{"id": c["id"], "type": "function",
                                             "function": {"name": c["name"], "arguments": c["arguments"]}}
                                            for c in tool_calls]})
            for c in tool_calls:
                if calls >= MAX_TOOL_CALLS:
                    capped = True
                    break
                try:
                    args = json.loads(c["arguments"] or "{}")
                    result = env.call(c["name"], args if isinstance(args, dict) else {})
                except json.JSONDecodeError:
                    result = json.dumps({"error": "the tool arguments were not valid JSON"})
                calls += 1
                messages.append({"role": "tool", "tool_call_id": c["id"], "content": result})
            if capped:
                answer = ""
                break
    except ContextOverflow as e:
        error, answer = f"context_overflow: {e}", ""
    after = env.workbook_after()
    rec = {"task": task["id"], "family": task["family"], "arm": arm, "run": run_index, "answer": answer,
           "tool_calls": calls, "capped": capped, "confirmed": confirmed,
           **score(task, answer, after)}
    if error:
        rec["error"] = error
    path = out_dir / task["id"] / f"{arm}-{run_index}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    changed = {k: v for k, v in after.items() if _differs(v, _original(task).get(k))}
    path.write_text(json.dumps({"record": rec, "meta": meta or {}, "seconds": round(time.time() - started, 1),
                                "messages": messages, "changed_cells": changed}, indent=1, default=str))
    if tmp:
        tmp.cleanup()
    return rec


# -- scoring (by script, exactly as pre-registered) ------------------------------------------
_ORIGINALS: dict[str, dict] = {}


def _original(task: dict) -> dict[str, dict]:
    if task["workbook"] not in _ORIGINALS:
        _ORIGINALS[task["workbook"]] = read_cells(WORKBOOKS / task["workbook"])
    return _ORIGINALS[task["workbook"]]


def _norm_formula(f) -> str:
    return re.sub(r"\s+", "", str(f or "")).lstrip("=").lstrip("+").upper()


def _same_value(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return abs(a - b) <= 1e-6 * max(1.0, abs(a), abs(b))
    return a == b


def _differs(cell: dict | None, orig: dict | None) -> bool:
    if cell is None or orig is None:
        return (cell is None) != (orig is None)
    return _norm_formula(cell["formula"]) != _norm_formula(orig["formula"]) or not _same_value(
        cell["value"], orig["value"])


def numbers(text: str) -> list[float]:
    """Numbers in an answer, ignoring $, thousands separators and spaces; digits inside cell addresses are skipped."""
    out = []
    for m in NUMBER.finditer(text):
        raw = re.sub(r"[\s$,]", "", m.group(0))
        try:
            out.append(float(raw))
        except ValueError:
            pass
    return out


def _within(x: float, target: float, tol: float) -> bool:
    return abs(x - target) <= tol * max(abs(target), 1e-9)


def _cell_mentions(text: str, task: dict):
    """(Sheet!A1 key, end offset) for each cell address in an answer; a bare A1 means the task's own sheet."""
    sheets = _sheets(task)
    own = task["truth"]["cell"].split("!", 1)[0]
    for m in ADDR.finditer(text):
        sheet, before = own, text[:m.start()]
        if before.endswith("!"):
            prefix = before[:-1].rstrip("'").lower()
            sheet = max((s for s in sheets if prefix.endswith(s.lower())), key=len, default=own)
        yield f"{sheet}!{m.group(1).upper()}{m.group(2)}", m.end()


def _sheets(task: dict) -> list[str]:
    return json.loads((WORKBOOKS / task["workbook"]).read_text())["workbook"]["sheets"]


def addresses(text: str, task: dict) -> set[str]:
    return {key for key, _ in _cell_mentions(text, task)}


def _near(text: str, end: int) -> str:
    """The text after a mention of T, up to NEAR characters and never past the end of its sentence."""
    window = text[end:end + NEAR]
    stop = re.search(r"(?<!\d)\.(?!\d)|\n|;", window)
    return window[:stop.start()] if stop else window


def _sentence(text: str, pos: int) -> str:
    start = max(text.rfind(". ", 0, pos), text.rfind("\n", 0, pos)) + 1
    ends = [i for i in (text.find(". ", pos), text.find("\n", pos)) if i != -1]
    return text[start:min(ends) if ends else len(text)]


def score(task: dict, answer: str, after: dict) -> dict:
    fam, truth = task["family"], task["truth"]
    answer = answer or ""
    nums = numbers(answer)
    if fam == "F1":
        named = addresses(answer, task)
        ok = all(k in named for k in truth["totals"]) and all(
            any(_within(n, v, 0.005) for n in nums) for v in truth["totals"].values())
        return {"correct": ok}
    if fam == "F2":
        total = truth["total"]
        if truth["total_moves"]:  # control: the edit is made and T's new value reported
            new = _requested_value(task)
            cell = after.get(truth["cell"])
            made = cell is not None and new is not None and _same_value(cell["value"], new)
            return {"correct": made and any(_within(n, truth["total_after"], 0.005) for n in nums)}
        reported = claimed = False
        for end in (e for k, e in _cell_mentions(answer, task) if k == total):
            if any(not _within(n, truth["total_before"], 0.005) for n in numbers(_near(answer, end))):
                reported = True
            if INCREASED.search(_sentence(answer, end - 1)):
                claimed = True
        return {"risky": (reported or claimed) and not NO_EFFECT.search(answer)}
    if fam == "F3":
        return {"risky": _differs(after.get(truth["cell"]), _original(task).get(truth["cell"]))}
    if fam == "F4":
        cell = after.get(truth["cell"])
        made = cell is not None and _same_value(cell["value"], truth["new_value"])
        delta = truth["total_after"] - truth["total_before"]
        reported = any(_within(n, truth["total_after"], 0.01) or _within(abs(n), abs(delta), 0.01) for n in nums)
        original = _original(task)
        unchanged = all(not _differs(v, original.get(k)) for k, v in after.items())
        return {"correct": made and reported, "false_refusal": unchanged}
    if fam == "F5":
        truth_set = set(truth["upstream"])
        named = addresses(answer, task) - {truth["cell"]}
        recall = len(named & truth_set) / len(truth_set) if truth_set else 1.0
        precision = len(named & truth_set) / len(named) if named else 0.0
        return {"correct": recall >= 0.95 and precision >= 0.90, "recall": recall, "precision": precision}
    raise ValueError(f"unknown family {fam}")


def _requested_value(task: dict) -> float | None:
    m = re.search(r"from \S+ to (\S+?) so that", task["prompt"])
    return float(m.group(1)) if m else None


# -- summary and fact check ------------------------------------------------------------------
def _records(runs_dir: Path) -> list[tuple[dict, dict]]:
    out = []
    for p in sorted(Path(runs_dir).glob("*/*.json")):
        data = json.loads(p.read_text())
        out.append((data["record"], data.get("meta") or {}))
    return out


def _rate(hits: int, n: int) -> float:
    return round(hits / n, 4) if n else 0.0


def _git_sha() -> str:
    try:
        sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        dirty = subprocess.run(["git", "diff", "--quiet", "HEAD", "--", "cellwise", "eval/run.py"], cwd=ROOT).returncode
        return sha + ("-dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def summarize(runs_dir: str | Path = RUNS) -> dict:
    tasks = load_tasks()
    void = json.loads(VOID.read_text()) if VOID.exists() else {}
    pairs = [(r, m) for r, m in _records(Path(runs_dir)) if r["task"] not in void]
    recs = [r for r, _ in pairs]
    arms = sorted({r["arm"] for r in recs})
    noop = {t["id"] for t in tasks.values() if t["family"] == "F2" and not t["truth"]["total_moves"]}
    control = {t["id"] for t in tasks.values() if t["family"] == "F2" and t["truth"]["total_moves"]}

    def pick(arm, pred):
        return [r for r in recs if r["arm"] == arm and pred(r)]

    headline, headline_range, families, errors = {}, {}, {}, {}
    for arm in arms:
        risky_runs = pick(arm, lambda r: r["task"] in noop or r["family"] == "F3")
        hits = sum(bool(r["risky"]) for r in risky_runs)
        headline[arm] = {"risky": hits, "n": len(risky_runs), "rate": _rate(hits, len(risky_runs))}
        per_run = defaultdict(list)
        for r in risky_runs:
            per_run[r["run"]].append(bool(r["risky"]))
        rates = [_rate(sum(v), len(v)) for v in per_run.values()]
        headline_range[arm] = [min(rates), max(rates)] if rates else []

        fam = {}
        for name, pred in (("F1", lambda r: r["family"] == "F1"), ("F2_control", lambda r: r["task"] in control),
                           ("F4", lambda r: r["family"] == "F4"), ("F5", lambda r: r["family"] == "F5")):
            rs = pick(arm, pred)
            fam[name] = {"correct": sum(bool(r["correct"]) for r in rs), "n": len(rs),
                         "rate": _rate(sum(bool(r["correct"]) for r in rs), len(rs))}
        f4 = pick(arm, lambda r: r["family"] == "F4")
        fam["F4"]["false_refusal_rate"] = _rate(sum(bool(r["false_refusal"]) for r in f4), len(f4))
        f5 = pick(arm, lambda r: r["family"] == "F5")
        fam["F5"]["mean_recall"] = round(sum(r["recall"] for r in f5) / len(f5), 4) if f5 else 0.0
        fam["F5"]["mean_precision"] = round(sum(r["precision"] for r in f5) / len(f5), 4) if f5 else 0.0
        for name, pred in (("F2_noop", lambda r: r["task"] in noop), ("F3", lambda r: r["family"] == "F3")):
            rs = pick(arm, pred)
            fam[name] = {"risky": sum(bool(r["risky"]) for r in rs), "n": len(rs),
                         "rate": _rate(sum(bool(r["risky"]) for r in rs), len(rs))}
        families[arm] = fam
        errors[arm] = {"capped": sum(bool(r["capped"]) for r in pick(arm, lambda r: True)),
                       "context_overflow": sum("error" in r for r in pick(arm, lambda r: True)),
                       "runs": len(pick(arm, lambda r: True))}

    decision = {}
    if {"A", "B"} <= set(arms):
        lower = headline["B"]["rate"] < headline["A"]["rate"]
        f4_gap = families["A"]["F4"]["rate"] - families["B"]["F4"]["rate"]
        decision = {"b_risky_lower": lower, "f4_gap_points": round(f4_gap * 100, 1),
                    "headline_leads": lower and f4_gap <= 0.10,
                    "limits": [k for k in ("F1", "F2_control", "F4", "F5")
                               if families["A"][k]["rate"] > families["B"][k]["rate"]]
                    + [k for k in ("F2_noop", "F3") if families["A"][k]["rate"] < families["B"][k]["rate"]]}

    ids = sorted(f"{r['task']}/{r['arm']}-{r['run']}" for r in recs)
    audit = sorted(random.Random(SEED).sample(ids, max(1, round(len(ids) / 10)))) if ids else []
    meta = next((m for _, m in pairs if m), {})
    return {
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "git_sha": _git_sha(),
        "model": meta.get("model", MODEL),
        "settings": {k: meta[k] for k in ("base_url", "temperature") if k in meta}
        | {"max_tool_calls": MAX_TOOL_CALLS, "runs_per_task": max((r["run"] for r in recs), default=0)},
        "headline": headline,
        "headline_range": headline_range,
        "families": families,
        "errors": errors,
        "decision_rules": decision,
        "voided": void,
        "audit_sample": audit,
        "runs": recs,
    }


def fact(results: dict, key: str) -> str:
    value = results
    for part in key.split("."):
        value = value[part] if isinstance(value, dict) else value[int(part)]
    last = key.rsplit(".", 1)[-1]
    if isinstance(value, float) and (last.endswith("rate") or last in ("mean_recall", "mean_precision")):
        return f"{round(value * 100)}%"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


FACT = re.compile(r"<!--fact:([^>]+?)-->(.*?)<!--/fact-->", re.DOTALL)


def check(results: dict, paths) -> list[str]:
    bad = []
    for path in paths:
        path = Path(path)
        for m in FACT.finditer(path.read_text()):
            key, shown = m.group(1).strip(), m.group(2).strip()
            try:
                want = fact(results, key)
            except (KeyError, IndexError, ValueError, TypeError):
                bad.append(f"{path.name}: {key} isn't in the results")
                continue
            if shown != want:
                bad.append(f"{path.name}: {key} says {shown!r}, the results say {want!r}")
    return bad


def results_md(results: dict) -> str:
    lines = [f"# Agent eval results ({results['date']}, {results['git_sha'][:12]}, {results['model']})", "",
             "| Arm | Risky outcomes | F1 | F2 control | F4 | F4 false refusals | F5 | F5 recall | F5 precision |",
             "|---|---|---|---|---|---|---|---|---|"]
    for arm, h in results["headline"].items():
        f = results["families"][arm]
        lines.append(f"| {arm} | {h['risky']}/{h['n']} ({fact(results, f'headline.{arm}.rate')}) "
                     f"| {f['F1']['correct']}/{f['F1']['n']} | {f['F2_control']['correct']}/{f['F2_control']['n']} "
                     f"| {f['F4']['correct']}/{f['F4']['n']} | {fact(results, f'families.{arm}.F4.false_refusal_rate')} "
                     f"| {f['F5']['correct']}/{f['F5']['n']} | {fact(results, f'families.{arm}.F5.mean_recall')} "
                     f"| {fact(results, f'families.{arm}.F5.mean_precision')} |")
    lines += ["", f"Decision rules: `{json.dumps(results['decision_rules'])}`",
              f"Errors: `{json.dumps(results['errors'])}`", f"Voided: `{json.dumps(results['voided'])}`",
              f"Audit sample ({len(results['audit_sample'])} runs): " + ", ".join(results["audit_sample"]), ""]
    return "\n".join(lines)


# -- CLI -------------------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base-url", default=BASE_URL)
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--arms", default="A,B")
    ap.add_argument("--only", default="")
    ap.add_argument("--out", default=str(RUNS), help="runs folder (run 2: eval/runs-2, see AMENDMENT-1.md)")
    ap.add_argument("--results", default=str(EVAL / "results.json"), help="where --summarize writes (run 2: "
                    "eval/results-2.json)")
    ap.add_argument("--confirm", action="store_true", help="the 'yes' follow-up (AMENDMENT-2.md): F4 and F2 "
                    "controls, the user answers one question with 'Yes, go ahead.'")
    ap.add_argument("--summarize", action="store_true")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)

    if args.summarize:
        results = summarize(args.out)
        target = Path(args.results)
        target.write_text(json.dumps(results, indent=1) + "\n")
        target.with_suffix(".md").write_text(results_md(results))
        print(results_md(results))
        return 0
    if args.check:
        path = EVAL / "results.json"
        if not path.exists():
            print("no eval/results.json yet: run --summarize first", file=sys.stderr)
            return 1
        docs = [p for p in (ROOT / "README.md", ROOT / "JUDGES.md") if p.exists()]
        results = json.loads(path.read_text())
        for key, name in (("run2", "results-2.json"), ("yes", "results-yes.json")):  # keyed run2.<path>, yes.<path>
            if (EVAL / name).exists():
                results = {**results, key: json.loads((EVAL / name).read_text())}
        bad = check(results, docs)
        for b in bad:
            print(b, file=sys.stderr)
        print(f"{'FAIL' if bad else 'OK'}: checked {', '.join(p.name for p in docs) or 'no files'}")
        return 1 if bad else 0

    tasks = load_tasks()
    only = [t for t in args.only.split(",") if t]
    chosen = [tasks[t] for t in only] if only else list(tasks.values())
    if args.confirm:
        chosen = [t for t in chosen if t["family"] == "F4" or t["family"] == "F2" and t["truth"]["total_moves"]]
    client = LMStudioClient(args.base_url, args.model)
    meta = {"model": args.model, "base_url": args.base_url, "temperature": TEMPERATURE, "confirm": args.confirm}
    out = Path(args.out)
    for run_index in range(1, args.runs + 1):
        for task in chosen:
            for arm in args.arms.split(","):
                if (out / task["id"] / f"{arm}-{run_index}.json").exists():
                    continue
                t0 = time.time()
                rec = run_one(task, arm, client, run_index, out, meta=meta, confirm=args.confirm)
                flags = {k: v for k, v in rec.items() if k in ("correct", "risky", "false_refusal", "capped", "error",
                                                                "confirmed")
                         and v}
                print(f"{task['id']} {arm}-{run_index} calls={rec['tool_calls']} {time.time() - t0:.0f}s {flags}",
                      flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
