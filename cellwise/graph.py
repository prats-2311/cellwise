"""The only module that talks to Relate: load a workbook graph, ask what a cell feeds."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import uuid
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import relate

from cellwise.ingest import WorkbookDoc, load_any
from cellwise.recalc import EvalError, Unsupported, evaluate
from cellwise.refs import col_to_num, parse_formula, to_r1c1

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
    values: dict[str, float] = field(default_factory=dict)


@dataclass
class ApplyResult:
    sim: SimResult
    edit_id: str          # "e-" + 8 hex
    backup: str           # path of the saved original, relative to the store directory


@dataclass
class Smell:
    name: str
    kind: str          # name with "-" -> "_"
    title: str
    order: int
    query: str
    text: str
    cites: list[dict]  # [{"name", "title", "year", "url", ...}] from the CITES links, sorted by name


class Stale(Exception):
    """The workbook behind the graph changed or vanished and the graph can't be refreshed."""


class Blocked(Exception):
    def __init__(self, decision: dict):
        super().__init__(decision.get("note", ""))
        self.decision = decision


class SmellError(Exception):
    def __init__(self, smell: str, message: str):
        super().__init__(message)
        self.smell = smell
        self.message = message


_VAULT_MANIFEST = json.dumps({
    "codec": "markdown",
    "checkpoint_lsn": 0,
    "commit_ts": 0,
    "bodies": {"default": ["text"], "per_label": {}},
})


@contextmanager
def _vault_conn(vault: str | Path, subdirs: tuple[str, ...] | None = None):
    vault_path = Path(vault)
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        if subdirs is None:
            for md in vault_path.rglob("*.md"):
                dst = tmp_path / md.relative_to(vault_path)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(md, dst)
        else:
            for sub in subdirs:
                sub_dir = vault_path / sub
                if not sub_dir.exists():
                    continue
                for md in sub_dir.rglob("*.md"):
                    dst = tmp_path / md.relative_to(vault_path)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(md, dst)
        (tmp_path / ".relate").mkdir(parents=True, exist_ok=True)
        (tmp_path / ".relate" / "manifest.json").write_text(_VAULT_MANIFEST)
        conn = relate.connect(str(tmp_path))
        try:
            yield conn
        finally:
            conn.close()


def query_vault(vault: str | Path, query: str, params: dict | None = None) -> list[dict]:
    """Run one read query against a Relate markdown vault via a temporary copy."""
    with _vault_conn(vault) as conn:
        return [dict(r) for r in conn.execute(query, params or {})]


def load_smells(vault: str | Path) -> list[Smell]:
    """Read smell queries and citations from a Relate markdown vault via a temporary copy."""
    vault_path = Path(vault)
    if not any((vault_path / "Smell").glob("*.md")):
        raise FileNotFoundError(f"no smell vault at {vault_path} (expected Smell/*.md files there)")
    with _vault_conn(vault_path, subdirs=("Smell", "Research")) as conn:
        rows = [dict(r) for r in conn.execute(
            "MATCH (s:Smell) OPTIONAL MATCH (s)-[:CITES]->(r:Research) "
            "RETURN s.name AS name, s.title AS title, s.order AS order, s.query AS query, s.text AS text, "
            "r.name AS r_name, r.title AS r_title, r.authors AS r_authors, r.venue AS r_venue, "
            "r.year AS r_year, r.url AS r_url"
        )]

    by_name: dict[str, Smell] = {}
    for row in rows:
        name = row["name"]
        if name not in by_name:
            by_name[name] = Smell(
                name=name,
                kind=name.replace("-", "_"),
                title=row["title"] or "",
                order=int(row["order"]) if row["order"] is not None else 0,
                query=row["query"] or "",
                text=(row["text"] or "").strip(),
                cites=[],
            )
        if row["r_name"] is not None:
            by_name[name].cites.append({
                "name": row["r_name"],
                "title": row["r_title"],
                "authors": row["r_authors"],
                "venue": row["r_venue"],
                "year": row["r_year"],
                "url": row["r_url"],
            })
    for s in by_name.values():
        s.cites.sort(key=lambda c: c["name"])
    return sorted(by_name.values(), key=lambda s: (s.order, s.name))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _label(row_label, col_label, key) -> str:
    return " · ".join(p for p in (row_label, col_label) if p) or key.split("!")[-1]


def _row_num(addr_or_key: str) -> int:
    m = re.search(r"(\d+)$", addr_or_key)
    return int(m.group(1)) if m else 0


def _pos(addr: str) -> tuple[int, int]:
    m = re.match(r"^([A-Z]+)(\d+)$", addr)
    return (int(m.group(2)), col_to_num(m.group(1))) if m else (0, 0)


_NUM_IN_SIG = re.compile(r"(?<![A-Za-z\]\[])\d+(?:\.\d+)?")


def _mask_numbers(sig: str) -> str:
    """The R1C1 signature with typed-in numbers replaced by '#': same shape, any constants."""
    return _NUM_IN_SIG.sub("#", sig)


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
            row, col = _pos(c.addr)
            cells.append({
                "key": c.key, "sheet": c.sheet, "addr": c.addr, "row": row, "col": col, "formula": c.formula or "",
                "num": num, "text": c.value if isinstance(c.value, str) else None,
                "lits": c.literals, "row_label": c.row_label, "col_label": c.col_label,
                "sig": _cell_sig(c.formula, c.addr, num),
            })
            cells[-1]["msig"] = _mask_numbers(cells[-1]["sig"]) if c.formula else ""
        for i in range(0, len(cells), BATCH):
            self.conn.execute(
                "UNWIND $rows AS r CREATE (:Cell {key: r.key, sheet: r.sheet, addr: r.addr, row: r.row, col: r.col, "
                "formula: r.formula, num: r.num, text: r.text, lits: r.lits, row_label: r.row_label, "
                "col_label: r.col_label, sig: r.sig, msig: r.msig})",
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
            "MATCH (c:Cell {key: $key}) RETURN c.key AS key, c.sheet AS sheet, c.row AS row, c.col AS col, "
            "c.formula AS formula, c.num AS value, c.lits AS typed_numbers, c.row_label AS row_label, "
            "c.col_label AS col_label",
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

    def cell_meta(self, keys: list[str]) -> dict[str, dict]:
        if not keys:
            return {}
        rows = self._rows(
            "MATCH (c:Cell) WHERE c.key IN $keys OPTIONAL MATCH (c)-[r:FEEDS]->() "
            "RETURN c.key AS key, c.sheet AS sheet, c.addr AS addr, c.row AS row, c.col AS col, "
            "c.row_label AS row_label, c.col_label AS col_label, count(r) > 0 AS feeds_out",
            {"keys": list(keys)},
        )
        return {
            x["key"]: {
                "sheet": x["sheet"],
                "addr": x["addr"],
                "row": x["row"],
                "col": x["col"],
                "label": _label(x["row_label"], x["col_label"], x["key"]),
                "feeds_out": x["feeds_out"],
            }
            for x in rows
        }

    def smell_rows(self, smell: Smell) -> list[dict]:
        try:
            return self._rows(smell.query)
        except Exception as e:
            raise SmellError(smell.name, str(e)) from e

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
        self.conn.execute("MATCH (:Edit)-[r:ON]->(:Cell) DELETE r")
        self.conn.execute("MATCH (e:Edit), (c:Cell) WHERE e.cell = c.key CREATE (e)-[:ON]->(c)")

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
        recomputed = {
            k: values[k]
            for k in order
            if k not in tainted and isinstance(values.get(k), (int, float))
        }
        return SimResult(key, moves, len(down), sorted(tainted), added, new_input_totals, recomputed)

    # -- apply & audit trail ----------------------------------------------------------------
    def apply(
        self,
        key: str,
        *,
        value=None,
        formula: str | None = None,
        override_reason: str | None = None,
        by: str = "human",
    ) -> ApplyResult:
        """Gate on freshness & decisions, back up, write workbook, rebuild graph, record Edit."""
        self.ensure_fresh()
        decision = self.decision_for(key)
        if decision and decision["verdict"] == "intentional" and decision["status"] == "current":
            if not (override_reason or "").strip():
                raise Blocked(decision)

        clean_formula = formula.lstrip("=") if formula else None
        before_cell = self.cell(key)
        sim = self.simulate(key, value=value, formula=clean_formula)

        wb = self.workbook()
        if not wb.get("input_path"):
            raise ValueError("this graph has no source workbook to write")
        src = (self.path / wb["input_path"]).resolve()
        suffix = src.suffix.lower()
        if suffix == ".xls":
            raise ValueError("legacy .xls files can't be written directly; convert to .xlsx or .cells.json first")
        if suffix not in (".json", ".xlsx", ".xlsm"):
            raise ValueError(f"unsupported workbook format for writing: {src.suffix}")

        edit_id = f"e-{uuid.uuid4().hex[:8]}"
        backup_rel = Path("edits") / edit_id / src.name
        backup_abs = self.path / backup_rel
        backup_abs.parent.mkdir(parents=True, exist_ok=True)
        backup_abs.write_bytes(src.read_bytes())

        sheet, addr = key.split("!", 1)
        if suffix == ".json":
            data = json.loads(src.read_text())
            by_key = {(c["sheet"], c["addr"]): c for c in data["cells"]}
            new_val = sim.values.get(key)
            if (sheet, addr) in by_key:
                entry = by_key[(sheet, addr)]
                entry["formula"] = clean_formula
                entry["value"] = new_val
            else:
                entry = {"sheet": sheet, "addr": addr, "formula": clean_formula, "value": new_val}
                data["cells"].append(entry)
                by_key[(sheet, addr)] = entry
            for k, v in sim.values.items():
                sk, ak = k.split("!", 1)
                if (sk, ak) in by_key:
                    by_key[(sk, ak)]["value"] = v
            src.write_text(json.dumps(data, indent=2))
        else:
            import openpyxl

            wb_xl = openpyxl.load_workbook(src, keep_vba=(suffix == ".xlsm"))
            wb_xl[sheet][addr].value = f"={clean_formula}" if clean_formula is not None else float(value)
            wb_xl.save(src)

        self.load(load_any(src), source=src)

        seq = (self._rows("MATCH (e:Edit) RETURN max(e.seq) AS m")[0]["m"] or 0) + 1
        at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        totals_json = json.dumps([{"key": t.key, "before": t.before, "after": t.after} for t in sim.totals])
        self.conn.execute(
            "CREATE (e:Edit {id: $id, seq: $seq, cell: $cell, by: $by, at: $at, "
            "override_reason: $override_reason, before_formula: $before_formula, "
            "before_value: $before_value, after_formula: $after_formula, "
            "after_value: $after_value, totals_json: $totals_json}) "
            "WITH e OPTIONAL MATCH (c:Cell {key: $cell}) FOREACH (_ IN CASE WHEN c IS NULL THEN [] ELSE [1] END | "
            "CREATE (e)-[:ON]->(c))",
            {
                "id": edit_id,
                "seq": seq,
                "cell": key,
                "by": by,
                "at": at,
                "override_reason": override_reason or None,
                "before_formula": before_cell["formula"] or None,
                "before_value": before_cell["value"],
                "after_formula": clean_formula,
                "after_value": sim.values.get(key),
                "totals_json": totals_json,
            },
        )
        return ApplyResult(sim=sim, edit_id=edit_id, backup=backup_rel.as_posix())

    def edits(self) -> list[dict]:
        rows = self._rows(
            "MATCH (e:Edit) OPTIONAL MATCH (e)-[:ON]->(c:Cell) "
            "RETURN e.id AS id, e.seq AS seq, e.cell AS cell, c.key AS linked_cell, e.by AS by, e.at AS at, "
            "e.override_reason AS override_reason, e.before_formula AS before_formula, "
            "e.before_value AS before_value, e.after_formula AS after_formula, "
            "e.after_value AS after_value, e.totals_json AS totals_json ORDER BY e.seq"
        )
        out = []
        for r in rows:
            totals_raw = r.pop("totals_json") or "[]"
            r["totals"] = json.loads(totals_raw)
            out.append(r)
        return out
