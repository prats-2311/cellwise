"""The only module that talks to Relate: load a workbook graph, ask what a cell feeds."""
from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import relate

from cellwise.ingest import WorkbookDoc, load_any
from cellwise.recalc import EvalError, Unsupported, evaluate
from cellwise.refs import parse_formula, to_r1c1

BATCH = 2000
# Bounded downstream reach. Relate refuses bounds at or above its 1,000-hop safety limit
# (TraversalDepthExceeded); the deepest chain seen in Enron workbooks is 36.
MAX_DEPTH = 500

# Shortest route from a cell to every final total it feeds. A path selector is required:
# enumerating every path explodes on dense workbooks (302 s vs 2 ms in the spike).
IMPACT = """
MATCH p = SHORTEST 1 (c:Cell {key: $key})-[:FEEDS]->+(t:Cell)
WHERE NOT (t)-[:FEEDS]->()
RETURN t.key AS key, t.num AS value, t.row_label AS row_label, t.col_label AS col_label,
       [n IN nodes(p) | n.key] AS path
ORDER BY size(path) DESC, key
LIMIT $limit
"""

# The same route, batched: every final total each of many cells feeds, in one query.
TOTALS_FOR = """
MATCH p = SHORTEST 1 (f:Cell)-[:FEEDS]->+(t:Cell)
WHERE f.key IN $keys AND NOT (t)-[:FEEDS]->()
RETURN f.key AS key, collect(DISTINCT t.key) AS totals
"""

# Directory store with the JSON codec: graph.json is readable and diffable, and read-only
# opens work beside the writer (a single .rl file refuses them).
_JSON_MANIFEST = {"codec": "json", "checkpoint_lsn": 0, "commit_ts": 0,
                  "query_engine": "in-memory", "write_engine": "local"}


@dataclass
class Total:
    key: str
    value: float | None
    label: str
    path: list[str]


@dataclass
class Move:
    key: str
    label: str
    before: float | None
    after: float | None  # None: not recomputed (unsupported function upstream)
    path: list[str] = field(default_factory=list)


@dataclass
class SimResult:
    cell: str
    totals: list[Move]
    affected: int
    not_recomputed: list[str]
    new_inputs: list[str]
    new_input_totals: dict[str, list[str]] = field(default_factory=dict)  # what each new input now feeds


class Stale(Exception):
    """The workbook behind the graph changed or vanished and the graph can't be refreshed."""


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _label(row_label, col_label, key) -> str:
    return " · ".join(p for p in (row_label, col_label) if p) or key.split("!")[-1]


def _row_num(addr_or_key: str) -> int:
    m = re.search(r"(\d+)$", addr_or_key)
    return int(m.group(1)) if m else 0


def _cell_sig(formula: str | None, addr: str, num: float | None) -> str:
    if formula:
        return to_r1c1(formula, addr)
    if num is not None:
        return "=" + repr(float(num))
    return ""


class Store:
    def __init__(self, path: str | Path, read_only: bool = False):
        self.path = Path(path)
        self.read_only = read_only
        self.conn = None

    def __enter__(self) -> "Store":
        if not self.read_only and not (self.path / "manifest.json").exists():
            self.path.mkdir(parents=True, exist_ok=True)
            (self.path / "manifest.json").write_text(json.dumps(_JSON_MANIFEST, indent=2))
        self.conn = relate.connect(str(self.path), read_only=self.read_only)
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def _rows(self, query: str, params: dict | None = None) -> list[dict]:
        return [dict(r) for r in self.conn.execute(query, params or {})]

    def load(self, doc: WorkbookDoc, source: str | Path | None = None) -> None:
        """Replace the store's contents with this workbook. `source` enables the freshness check."""
        self.conn.execute("MATCH (n:Cell) DETACH DELETE n")
        self.conn.execute("MATCH (n:Workbook) DETACH DELETE n")
        self.conn.execute("CREATE INDEX cell_key IF NOT EXISTS FOR (c:Cell) ON (c.key)")
        cells = []
        for c in doc.cells.values():
            num = float(c.value) if isinstance(c.value, (int, float)) and not isinstance(c.value, bool) else None
            cells.append({
                "key": c.key, "sheet": c.sheet, "addr": c.addr, "formula": c.formula or "",
                "num": num, "text": c.value if isinstance(c.value, str) else None,
                "lits": c.literals, "row_label": c.row_label, "col_label": c.col_label,
                "sig": _cell_sig(c.formula, c.addr, num),
            })
        for i in range(0, len(cells), BATCH):
            self.conn.execute(
                "UNWIND $rows AS r CREATE (:Cell {key: r.key, sheet: r.sheet, addr: r.addr, formula: r.formula, "
                "num: r.num, text: r.text, lits: r.lits, row_label: r.row_label, col_label: r.col_label, sig: r.sig})",
                {"rows": cells[i:i + BATCH]},
            )
        edges = [{"src": s, "dst": d} for s, d in doc.edges]
        for i in range(0, len(edges), BATCH):
            self.conn.execute(
                "UNWIND $rows AS r MATCH (a:Cell {key: r.src}), (b:Cell {key: r.dst}) CREATE (a)-[:FEEDS]->(b)",
                {"rows": edges[i:i + BATCH]},
            )
        src_rel, src_sha = None, None
        if source is not None:
            src = Path(source).resolve()
            src_rel, src_sha = os.path.relpath(src, self.path.resolve()), _sha256(src)
        self.conn.execute(
            "CREATE (:Workbook {name: $name, source_sha256: $sha, sheets: $sheets, built_at: $at, "
            "input_path: $ipath, input_sha256: $isha})",
            {"name": doc.name, "sha": doc.source_sha256, "sheets": doc.sheets,
             "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "ipath": src_rel, "isha": src_sha},
        )
        self._reanchor()

    def workbook(self) -> dict:
        rows = self._rows("MATCH (w:Workbook) RETURN w.name AS name, w.source_sha256 AS source_sha256, "
                          "w.sheets AS sheets, w.built_at AS built_at, w.input_path AS input_path, "
                          "w.input_sha256 AS input_sha256")
        return rows[0] if rows else {}

    def counts(self) -> dict:
        cells = self._rows("MATCH (c:Cell) RETURN count(c) AS n")[0]["n"]
        feeds = self._rows("MATCH (:Cell)-[r:FEEDS]->(:Cell) RETURN count(r) AS n")[0]["n"]
        return {"cells": cells, "feeds": feeds}

    def has_cell(self, key: str) -> bool:
        return bool(self._rows("MATCH (c:Cell {key: $key}) RETURN c.key AS k", {"key": key}))

    def impact(self, key: str, limit: int = 200) -> list[Total]:
        if not self.has_cell(key):
            raise KeyError(key)
        out = []
        for r in self._rows(IMPACT, {"key": key, "limit": limit}):
            label = " · ".join(p for p in (r["row_label"], r["col_label"]) if p) or r["key"].split("!")[-1]
            out.append(Total(r["key"], r["value"], label, r["path"]))
        return out

    def cell(self, key: str) -> dict:
        rows = self._rows(
            "MATCH (c:Cell {key: $key}) RETURN c.key AS key, c.sheet AS sheet, c.formula AS formula, "
            "c.num AS value, c.lits AS typed_numbers, c.row_label AS row_label, c.col_label AS col_label",
            {"key": key},
        )
        if not rows:
            raise KeyError(key)
        return rows[0]

    def cell_info(self, key: str) -> dict:
        rows = self._rows(
            "MATCH (c:Cell {key: $key}) RETURN c.key AS key, c.formula AS formula, c.num AS value, "
            "c.lits AS typed_numbers, c.row_label AS row_label, c.col_label AS col_label",
            {"key": key},
        )
        if not rows:
            raise KeyError(key)
        info = rows[0]
        info["label"] = _label(info.pop("row_label"), info.pop("col_label"), key)
        return info

    def cells_overview(self) -> list[dict]:
        return self._rows(
            "MATCH (c:Cell) OPTIONAL MATCH (c)-[r:FEEDS]->() "
            "RETURN c.key AS key, c.sheet AS sheet, c.addr AS addr, c.formula AS formula, "
            "c.num AS num, c.lits AS lits, c.row_label AS row_label, c.col_label AS col_label, "
            "count(r) > 0 AS feeds_out"
        )

    def labels(self, keys: list[str]) -> dict[str, str]:
        rows = self._rows("MATCH (c:Cell) WHERE c.key IN $keys RETURN c.key AS k, c.row_label AS r, c.col_label AS c",
                          {"keys": list(keys)})
        return {x["k"]: _label(x["r"], x["c"], x["k"]) for x in rows}

    def totals_for(self, keys: list[str]) -> dict[str, list[str]]:
        """Sorted final totals each cell feeds; a cell that is itself a total maps to [itself]."""
        out = {k: [] for k in keys}
        for r in self._rows(TOTALS_FOR, {"keys": list(keys)}):
            out[r["key"]] = sorted(r["totals"])
        sinks = {r["k"] for r in self._rows(
            "MATCH (c:Cell) WHERE c.key IN $keys AND NOT (c)-[:FEEDS]->() RETURN c.key AS k", {"keys": list(keys)})}
        return {k: [k] if k in sinks else v for k, v in out.items()}

    # -- decisions --------------------------------------------------------------------------
    def decide(self, key: str, verdict: str, note: str, by: str = "human") -> dict:
        if verdict not in ("intentional", "accidental"):
            raise ValueError(f"verdict must be 'intentional' or 'accidental', got {verdict!r}")
        rows = self._rows(
            "MATCH (c:Cell {key: $key}) RETURN c.key AS key, c.sheet AS sheet, "
            "c.row_label AS row_label, c.col_label AS col_label, c.sig AS sig",
            {"key": key},
        )
        if not rows:
            raise KeyError(key)
        c = rows[0]
        seq = (self._rows("MATCH (d:Decision) RETURN max(d.seq) AS m")[0]["m"] or 0) + 1
        did = f"d-{uuid.uuid4().hex[:8]}"
        at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        params = {
            "id": did, "seq": seq, "verdict": verdict, "note": note, "by": by, "at": at,
            "anchor_key": c["key"], "anchor_sheet": c["sheet"],
            "anchor_row_label": c["row_label"], "anchor_col_label": c["col_label"],
            "anchor_sig": c["sig"], "status": "current",
        }
        self.conn.execute(
            "MATCH (c:Cell {key: $anchor_key}) "
            "CREATE (d:Decision {id: $id, seq: $seq, verdict: $verdict, note: $note, by: $by, at: $at, "
            "anchor_key: $anchor_key, anchor_sheet: $anchor_sheet, anchor_row_label: $anchor_row_label, "
            "anchor_col_label: $anchor_col_label, anchor_sig: $anchor_sig, status: $status})-[:ABOUT]->(c)",
            params,
        )
        return {
            "id": did, "seq": seq, "cell": c["key"], "anchor_key": c["key"],
            "verdict": verdict, "note": note, "by": by, "at": at, "status": "current",
        }

    def decisions(self) -> list[dict]:
        return self._rows(
            "MATCH (d:Decision) OPTIONAL MATCH (d)-[:ABOUT]->(c:Cell) "
            "RETURN d.id AS id, d.seq AS seq, c.key AS cell, d.anchor_key AS anchor_key, "
            "d.verdict AS verdict, d.note AS note, d.by AS by, d.at AS at, d.status AS status "
            "ORDER BY d.seq"
        )

    def decision_for(self, key: str) -> dict | None:
        rows = self._rows(
            "MATCH (d:Decision)-[:ABOUT]->(c:Cell {key: $key}) "
            "RETURN d.id AS id, d.seq AS seq, c.key AS cell, d.anchor_key AS anchor_key, "
            "d.verdict AS verdict, d.note AS note, d.by AS by, d.at AS at, d.status AS status "
            "ORDER BY d.seq DESC LIMIT 1",
            {"key": key},
        )
        return rows[0] if rows else None

    def decisions_for(self, keys: list[str]) -> dict[str, dict]:
        if not keys:
            return {}
        rows = self._rows(
            "MATCH (d:Decision)-[:ABOUT]->(c:Cell) WHERE c.key IN $keys "
            "RETURN c.key AS cell, d.id AS id, d.verdict AS verdict, d.note AS note, d.status AS status "
            "ORDER BY d.seq DESC",
            {"keys": list(keys)},
        )
        out: dict[str, dict] = {}
        for r in rows:
            cell_key = r.pop("cell")
            out.setdefault(cell_key, r)
        return out

    def _attach_decision(self, did: str, status: str, cell_key: str | None) -> None:
        if cell_key is not None:
            self.conn.execute(
                "MATCH (d:Decision {id: $id}), (c:Cell {key: $key}) "
                "SET d.status = $status CREATE (d)-[:ABOUT]->(c)",
                {"id": did, "key": cell_key, "status": status},
            )
        else:
            self.conn.execute("MATCH (d:Decision {id: $id}) SET d.status = $status", {"id": did, "status": status})

    def _reanchor(self) -> None:
        self.conn.execute("MATCH (:Decision)-[r:ABOUT]->(:Cell) DELETE r")
        decisions = self._rows(
            "MATCH (d:Decision) RETURN d.id AS id, d.seq AS seq, d.anchor_key AS anchor_key, "
            "d.anchor_sheet AS anchor_sheet, d.anchor_row_label AS anchor_row_label, "
            "d.anchor_col_label AS anchor_col_label, d.anchor_sig AS anchor_sig ORDER BY d.seq"
        )
        for d in decisions:
            has_labels = d["anchor_row_label"] is not None and d["anchor_col_label"] is not None
            anchor_row = _row_num(d["anchor_key"])
            if has_labels:
                m = self._rows(
                    "MATCH (c:Cell {sheet: $sheet, row_label: $rl, col_label: $cl, sig: $sig}) "
                    "RETURN c.key AS key, c.addr AS addr",
                    {"sheet": d["anchor_sheet"], "rl": d["anchor_row_label"],
                     "cl": d["anchor_col_label"], "sig": d["anchor_sig"]},
                )
                if m:
                    best = min(m, key=lambda r: (abs(_row_num(r["addr"]) - anchor_row), _row_num(r["addr"]), r["key"]))
                    self._attach_decision(d["id"], "current", best["key"])
                    continue
            m = self._rows(
                "MATCH (c:Cell {key: $key, sig: $sig}) RETURN c.key AS key",
                {"key": d["anchor_key"], "sig": d["anchor_sig"]},
            )
            if m:
                self._attach_decision(d["id"], "current", m[0]["key"])
                continue
            if has_labels:
                m = self._rows(
                    "MATCH (c:Cell {sheet: $sheet, row_label: $rl, col_label: $cl}) RETURN c.key AS key",
                    {"sheet": d["anchor_sheet"], "rl": d["anchor_row_label"], "cl": d["anchor_col_label"]},
                )
                if len(m) == 1:
                    self._attach_decision(d["id"], "needs_re_review", m[0]["key"])
                    continue
            else:
                m = self._rows("MATCH (c:Cell {key: $key}) RETURN c.key AS key", {"key": d["anchor_key"]})
                if m:
                    self._attach_decision(d["id"], "needs_re_review", m[0]["key"])
                    continue
            self._attach_decision(d["id"], "orphaned", None)

    # -- freshness --------------------------------------------------------------------------
    def ensure_fresh(self) -> str:
        """'fresh', 'reloaded' or 'untracked'; raises Stale when the source can't be checked."""
        wb = self.workbook()
        if not wb.get("input_path"):
            return "untracked"
        src = (self.path / wb["input_path"]).resolve()
        if not src.exists():
            raise Stale(f"the workbook behind this graph is missing: {src}")
        if _sha256(src) == wb["input_sha256"]:
            return "fresh"
        try:
            doc = load_any(src)
        except Exception as e:  # can't re-read it: refuse rather than answer from an old graph
            raise Stale(f"the workbook changed and couldn't be re-read: {e}") from e
        self.load(doc, source=src)
        return "reloaded"

    # -- what-if ----------------------------------------------------------------------------
    def simulate(self, key: str, *, value=None, formula: str | None = None) -> SimResult:
        """Apply an edit inside a Relate transaction, recompute what it feeds, then roll back."""
        if (value is None) == (formula is None):
            raise ValueError("give exactly one of value= or formula=")
        target = self.cell(key)
        sheets = set(self.workbook().get("sheets") or [])
        before_totals = {t.key: t for t in self.impact(key)}
        old_inputs = {r["k"] for r in self._rows(
            "MATCH (a:Cell)-[:FEEDS]->(:Cell {key: $key}) RETURN a.key AS k", {"key": key})}

        self.conn.autocommit = False
        try:
            # 1. rewire the graph for the edit (inside the transaction)
            self.conn.execute("MATCH (:Cell)-[r:FEEDS]->(:Cell {key: $key}) DELETE r", {"key": key})
            new_refs: list[str] = []
            added: list[str] = []
            new_input_totals: dict[str, list[str]] = {}
            if formula is not None:
                for s, a in parse_formula(formula, target["sheet"], sheets).refs:
                    ref = f"{s}!{a}"
                    if ref not in new_refs:
                        new_refs.append(ref)
                self.conn.execute(
                    "UNWIND $refs AS ref MERGE (a:Cell {key: ref.key}) ON CREATE SET a.sheet = ref.sheet, "
                    "a.addr = ref.addr, a.formula = '' WITH a MATCH (c:Cell {key: $key}) CREATE (a)-[:FEEDS]->(c)",
                    {"key": key, "refs": [{"key": r, "sheet": r.split("!")[0], "addr": r.split("!")[1]}
                                          for r in new_refs]},
                )
                self.conn.execute("MATCH (c:Cell {key: $key}) SET c.formula = $f", {"key": key, "f": formula})
            else:
                self.conn.execute("MATCH (c:Cell {key: $key}) SET c.formula = '', c.num = $v",
                                  {"key": key, "v": float(value)})

            # 2. what the edited cell, and any newly wired input, now feeds: read from the uncommitted graph
            after_totals = {t.key: t for t in self.impact(key)}
            added = [r for r in new_refs if r not in old_inputs]
            new_input_totals = {r: [t.key for t in self.impact(r)] for r in added}
            down = [r["k"] for r in self._rows(
                f"MATCH (:Cell {{key: $key}})-[:FEEDS]->{{1,{MAX_DEPTH}}}(d:Cell) RETURN DISTINCT d.key AS k", {"key": key})]
            scope = [key, *down]
            edges = self._rows("MATCH (a:Cell)-[:FEEDS]->(b:Cell) WHERE b.key IN $keys RETURN a.key AS a, b.key AS b",
                               {"keys": scope})
            cells = {r["key"]: r for r in self._rows(
                "MATCH (c:Cell) RETURN c.key AS key, c.sheet AS sheet, c.formula AS formula, c.num AS num")}
        finally:
            self.conn.rollback()
            self.conn.autocommit = True

        # 3. recompute in dependency order
        values = {k: c["num"] for k, c in cells.items()}
        inbound, outbound = defaultdict(set), defaultdict(set)
        for e in edges:
            inbound[e["b"]].add(e["a"])
            outbound[e["a"]].add(e["b"])
        in_scope = set(scope)
        ready = [k for k in scope if not (inbound[k] & in_scope)]
        order, seen = [], set()
        while ready:
            k = ready.pop()
            if k in seen:
                continue
            seen.add(k)
            order.append(k)
            for nxt in outbound[k]:
                if nxt in in_scope and inbound[nxt] & in_scope <= seen:
                    ready.append(nxt)
        tainted: set[str] = set()
        for k in order:
            c = cells[k]
            if k == key and value is not None:
                values[k] = float(value)
                continue
            if not c["formula"]:
                continue
            if inbound[k] & tainted:
                tainted.add(k)
                continue
            try:
                v = evaluate(c["formula"], c["sheet"], lambda s, a: values.get(f"{s}!{a}"), sheets)
                values[k] = v if isinstance(v, (int, float)) and not isinstance(v, bool) else values.get(k)
            except (Unsupported, EvalError):
                tainted.add(k)

        moves = []
        for k in sorted(set(before_totals) | set(after_totals)):
            t = after_totals.get(k) or before_totals[k]
            moves.append(Move(k, t.label, cells[k]["num"], None if k in tainted else values.get(k), t.path))
        return SimResult(key, moves, len(down), sorted(tainted), added, new_input_totals)
