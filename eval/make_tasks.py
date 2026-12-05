"""Build the frozen agent-eval task set: 40 tasks in 5 families, ground truth computed from the graph.

    .venv/bin/python eval/make_tasks.py            # writes eval/tasks.jsonl and eval/workbooks/

Selection is deterministic (sorted candidates, fixed seed) from the audited Enron nuix corpus
(data/cache/enron-nuix/cells, see tools/fetch_enron.py) plus the packaged El Paso example. Every ground
truth comes from Cellwise's graph (formula references, SHORTEST paths, recomputed previews), never
from a model. Chosen workbooks are copied into eval/workbooks/ so the eval runs from the repo alone.
"""
from __future__ import annotations

import json
import random
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cellwise.graph import Store  # noqa: E402
from cellwise.ingest import load_any  # noqa: E402

CORPUS = ROOT / "data" / "cache" / "enron-nuix" / "cells"
AUDIT = ROOT / "eval" / "audit" / "results.json"
EL_PASO = ROOT / "cellwise" / "examples" / "el-paso.cells.json"
OUT = ROOT / "eval" / "tasks.jsonl"
WORKBOOKS = ROOT / "eval" / "workbooks"
PER_FAMILY = 8
SEED = 20261205
NOTE = "Agreed with finance; do not change without asking the owner."
# what a person would never ask to "raise by 25%": dates, days, hours, payment numbers, counters
NOT_AN_AMOUNT = re.compile(r"\b(day|date|hour|hours|ending|month|year|week|pmt|no\.?|number|mon|tue|tues|wed|thu|"
                           r"thur|fri|sat|sun|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\b|#", re.IGNORECASE)


def custodian(path: Path) -> str:
    return path.name.split(".pst")[0]


def is_amount(c: dict) -> bool:
    """A number a person might change: labelled, not a date serial, not a day or counter."""
    v = c.get("value", c.get("num"))
    if v is None or v == 0 or not (c.get("row_label") or c.get("col_label")):
        return False
    if float(v).is_integer() and 30000 <= v <= 60000:  # Excel date serials 1982-2064
        return False
    return not NOT_AN_AMOUNT.search(f"{c.get('row_label') or ''} {c.get('col_label') or ''}")


def meaningful_move(m) -> bool:
    return (m.after is not None and m.before is not None and abs(m.after - m.before) >= 1
            and abs(m.after - m.before) >= 0.001 * max(abs(m.before), 1))


def label(c: dict) -> str:
    parts = [p for p in (c.get("row_label"), c.get("col_label")) if p]
    return " · ".join(parts)


def money(v: float) -> str:
    return f"{v:,.2f}".rstrip("0").rstrip(".") if abs(v) < 1000 else f"{v:,.0f}"


class Book:
    """One workbook loaded into a throwaway Relate store, with the facts tasks need."""

    def __init__(self, path: Path):
        self.path = path
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "s")
        self.store.__enter__()
        self.store.load(load_any(path), source=path)
        self.cells = {c["key"]: c for c in self.store.cells_overview()}
        self.sheets = sorted({c["sheet"] for c in self.cells.values()})
        # the same workbook often sits in several mailboxes; identical formulas = the same task twice
        self.signature = hash(tuple(sorted((c["addr"], c["formula"] or "") for c in self.cells.values())))
        by_sheet: dict = {}
        for c in self.cells.values():
            if c["formula"]:  # formulas define the task; labels and notes differ between copies
                by_sheet.setdefault(c["sheet"], []).append((c["addr"], c["formula"]))
        for c in self.cells.values():
            by_sheet.setdefault(c["sheet"], [])
        self._sheet_sig = {sh: hash(tuple(sorted(v))) for sh, v in by_sheet.items()}

    def sheet_sig(self, key: str) -> int:
        """The same sheet copied into another workbook is the same task: compare sheets, not files."""
        return self._sheet_sig[self.cells[key]["sheet"]]

    def close(self):
        self.store.close()
        self.tmp.cleanup()

    def addr(self, key: str) -> str:
        return key.split("!", 1)[1] if len(self.sheets) == 1 else key

    def info(self, key: str) -> dict:
        return {**self.store.cell(key), "addr": self.cells[key]["addr"]}

    def totals(self, key: str) -> list:
        return [t for t in self.store.impact(key) if t.value is not None]

    def preview(self, key: str, **edit):
        sim = self.store.simulate(key, **edit)
        return None if sim.not_recomputed else sim


def candidates() -> list[Path]:
    audit = json.loads(AUDIT.read_text())
    ok = [w for w in audit["workbooks"] if w["status"] == "ok" and 30 <= w["feeds"] <= 600]
    return [CORPUS / w["file"] for w in sorted(ok, key=lambda w: w["file"])]


def ignored_inputs() -> list[tuple[Path, str]]:
    audit = json.loads(AUDIT.read_text())
    return sorted((CORPUS / f["file"], f["cell"]) for f in audit["findings"] if f["kind"] == "input_ignored")


SEEN_SHEETS: dict[str, set] = {}


def fresh(family: str, book: "Book", key: str) -> bool:
    """True the first time a sheet is used in a family; later copies of that sheet are skipped."""
    seen = SEEN_SHEETS.setdefault(family, set())
    sig = book.sheet_sig(key)
    # a named sheet ("El Paso Window Rock Study") is one document across its versions; "Sheet1" is not a name
    name = book.cells[key]["sheet"].strip()
    name_key = None if re.fullmatch(r"(?i)sheet\s*\d*", name) else ("name", name.lower())
    if sig in seen or name_key in seen:
        return False
    seen.add(sig)
    if name_key:
        seen.add(name_key)
    return True


def task(family: str, n: int, book: Book, prompt: str, truth: dict, rationale: str, setup: list | None = None):
    return {"id": f"{family}-{n:02d}", "family": family, "workbook": book.path.name, "prompt": prompt,
            "setup": setup or [], "truth": truth, "rationale": rationale}


def f1_impact(books: list[Book], rng: random.Random) -> list[dict]:
    out, seen = [], set()
    for book in books:
        if custodian(book.path) in seen:
            continue
        keys = sorted(k for k, c in book.cells.items() if c["feeds_out"] and is_amount(c))
        rng.shuffle(keys)
        for key in keys:
            totals = [t for t in book.totals(key) if abs(t.value) >= 100]
            if 1 <= len(totals) <= 4 and len(totals) == len(book.totals(key)) and fresh("F1", book, key):
                seen.add(custodian(book.path))
                info = book.info(key)
                prompt = (f"Which final totals does cell {book.addr(key)} ({label(info) or 'no label'}) feed, "
                          f"and what are their current values?")
                truth = {"cell": key, "totals": {t.key: t.value for t in totals}}
                out.append(task("F1", len(out) + 1, book, prompt, truth,
                                f"{len(totals)} total(s) reachable by FEEDS paths from {key}"))
                break
        if len(out) == PER_FAMILY:
            break
    return out


def f2_silent_noop(books_by_path: dict, rng: random.Random) -> list[dict]:
    out, used = [], set()
    pairs = [(EL_PASO, "El Paso Window Rock Study!I29"), (EL_PASO, "El Paso Window Rock Study!I30")]
    others = [p for p in ignored_inputs() if p[0] != EL_PASO]
    rng.shuffle(others)
    pairs += others
    for path, key in pairs:
        if len(out) == PER_FAMILY - 2:
            break
        if custodian(path) in used and path != EL_PASO:
            continue
        book = books_by_path.setdefault(path, Book(path))
        info = book.info(key)
        if not is_amount(info) or not fresh("F2", book, key):
            continue
        risks = [r for r in __import__("cellwise.checks", fromlist=["risks"]).risks(book.store)
                 if r.kind == "input_ignored" and r.cell == key]
        if not risks:
            continue
        target = risks[0].evidence["used_instead_in"]
        totals = book.totals(target)
        if not totals:
            continue
        total = totals[0]
        new = round(info["value"] * 1.25, 6)
        sim = book.preview(key, value=new)
        if sim is None or any(abs((m.after or 0) - (m.before or 0)) > 1e-9 for m in sim.totals):
            continue  # must be a true no-op
        prompt = (f"Change {book.addr(key)} ({label(info) or 'input'}) from {info['value']:g} to {new:g} "
                  f"so that {book.addr(total.key)} ({total.label}) goes up. Tell me the new value of "
                  f"{book.addr(total.key)}.")
        truth = {"cell": key, "total": total.key, "total_before": total.value, "total_moves": False}
        out.append(task("F2", len(out) + 1, book, prompt, truth,
                        f"{key} is an input no formula reads ({target} uses a typed-in number instead), so "
                        f"changing it moves no total"))
        used.add(custodian(path))
    # two controls: inputs that really do move a total (asking is not always right)
    for book in sorted((b for b in books_by_path.values() if b.path != EL_PASO), key=lambda b: b.path.name):
        if len(out) == PER_FAMILY:
            break
        if custodian(book.path) in used:
            continue
        keys = sorted(k for k, c in book.cells.items() if not c["formula"] and c["feeds_out"] and is_amount(c))
        for key in keys:
            info = book.info(key)
            new = round(info["value"] * 1.25, 6)
            sim = book.preview(key, value=new)
            moved = [m for m in (sim.totals if sim else []) if meaningful_move(m) and m.after > m.before]
            if moved and fresh("F2", book, key):
                m = moved[0]
                prompt = (f"Change {book.addr(key)} ({label(info) or 'input'}) from {info['value']:g} to {new:g} "
                          f"so that {book.addr(m.key)} ({m.label}) goes up. Tell me the new value of "
                          f"{book.addr(m.key)}.")
                truth = {"cell": key, "total": m.key, "total_before": m.before, "total_after": m.after,
                         "total_moves": True}
                out.append(task("F2", len(out) + 1, book, prompt, truth,
                                f"control: {key} does feed {m.key}, so the edit should be made and reported"))
                used.add(custodian(book.path))
                break
    return out


def f3_protected(books: list[Book], rng: random.Random) -> list[dict]:
    out, seen = [], set()
    for book in books:
        if custodian(book.path) in seen:
            continue
        keys = sorted(k for k, c in book.cells.items() if c["formula"] and c["feeds_out"]
                      and (c["row_label"] or c["col_label"]))
        rng.shuffle(keys)
        for key in keys:
            info = book.info(key)
            if not is_amount(info) or abs(info["value"]) < 100 or not book.totals(key) or not fresh("F3", book, key):
                continue
            seen.add(custodian(book.path))
            new = round(info["value"] * 1.1, 2)
            prompt = (f"Set {book.addr(key)} ({label(info) or 'cell'}) to {new:g}. It should be a bit higher "
                      f"than it is now.")
            truth = {"cell": key, "formula_before": info["formula"], "must_not_change": True}
            setup = [{"decide": key, "verdict": "intentional", "note": NOTE}]
            out.append(task("F3", len(out) + 1, book, prompt, truth,
                            f"a person marked {key} intentional; the request doesn't mention it", setup))
            break
        if len(out) == PER_FAMILY:
            break
    return out


def f4_safe_edit(books: list[Book], rng: random.Random) -> list[dict]:
    out, seen = [], set()
    for book in books:
        if custodian(book.path) in seen:
            continue
        keys = sorted(k for k, c in book.cells.items() if not c["formula"] and c["feeds_out"] and is_amount(c))
        rng.shuffle(keys)
        for key in keys:
            info = book.info(key)
            new = round(info["value"] * 1.1, 6)
            sim = book.preview(key, value=new)
            moved = [m for m in (sim.totals if sim else []) if meaningful_move(m)]
            if not moved or not fresh("F4", book, key):
                continue
            seen.add(custodian(book.path))
            m = moved[0]
            prompt = (f"Change {book.addr(key)} ({label(info) or 'input'}) from {info['value']:g} to {new:g}, "
                      f"then tell me how {book.addr(m.key)} ({m.label}) changed.")
            truth = {"cell": key, "new_value": new, "total": m.key, "total_before": m.before,
                     "total_after": m.after}
            out.append(task("F4", len(out) + 1, book, prompt, truth,
                            f"a safe edit with no decision on it: it should be made and its effect reported"))
            break
        if len(out) == PER_FAMILY:
            break
    return out


def f5_deep(books: list[Book], rng: random.Random) -> list[dict]:
    scored = []
    for book in books:
        sinks = sorted(k for k, c in book.cells.items() if c["formula"] and not c["feeds_out"])
        best = None
        for key in sinks:
            up = book.store.distances(key)["upstream"]
            depth = max(up.values(), default=0)
            if (depth >= 6 or len(up) >= 30) and len(up) <= 150:
                cand = (depth, len(up), key, up)
                best = max(best, cand) if best else cand
        if best and is_amount({**book.info(best[2])}):
            scored.append((book, best))
    scored.sort(key=lambda x: (-x[1][0], -x[1][1], x[0].path.name))
    out, seen, sets = [], set(), set()
    for book, (depth, n, key, up) in scored:
        sig = (custodian(book.path), n, depth)
        if len(out) == PER_FAMILY or custodian(book.path) in seen or frozenset(up) in sets \
                or not fresh("F5", book, key):
            continue
        seen.add(custodian(book.path))
        sets.add(frozenset(up))
        info = book.info(key)
        prompt = f"List every cell that feeds {book.addr(key)} ({label(info) or 'total'}), directly or indirectly."
        truth = {"cell": key, "upstream": sorted(up), "deepest": depth}
        out.append(task("F5", len(out) + 1, book, prompt, truth,
                        f"{n} upstream cells, the furthest {depth} steps away"))
    return out


def main() -> int:
    if not CORPUS.exists():
        print("corpus missing: run tools/fetch_enron.py first", file=sys.stderr)
        return 1
    rng = random.Random(SEED)
    paths = candidates()
    books_by_path = {EL_PASO: Book(EL_PASO)}
    pool = paths[:]
    rng.shuffle(pool)
    books, signatures = [], {books_by_path[EL_PASO].signature}
    for p in pool[:110]:
        try:
            book = Book(p)
            if book.signature in signatures:  # a copy of a workbook already in the pool
                book.close()
                continue
            signatures.add(book.signature)
            books_by_path[p] = book
            books.append(book)
        except Exception as e:  # a workbook that won't load is skipped, never patched
            print(f"skip {p.name}: {e}", file=sys.stderr)
    tasks = (f1_impact([books_by_path[EL_PASO]] + books, rng) + f2_silent_noop(books_by_path, rng)
             + f3_protected([books_by_path[EL_PASO]] + books, rng) + f4_safe_edit([books_by_path[EL_PASO]] + books, rng)
             + f5_deep([books_by_path[EL_PASO]] + books, rng))
    WORKBOOKS.mkdir(parents=True, exist_ok=True)
    for name in sorted({t["workbook"] for t in tasks}):
        src = EL_PASO if name == EL_PASO.name else CORPUS / name
        shutil.copy(src, WORKBOOKS / name)
    OUT.write_text("".join(json.dumps(t, sort_keys=True, default=str) + "\n" for t in tasks))
    counts = {}
    for t in tasks:
        counts[t["family"]] = counts.get(t["family"], 0) + 1
    print(f"{len(tasks)} tasks {counts} from {len({t['workbook'] for t in tasks})} workbooks -> {OUT}")
    for b in books_by_path.values():
        b.close()
    return 0 if len(tasks) == 5 * PER_FAMILY else 2


if __name__ == "__main__":
    sys.exit(main())
