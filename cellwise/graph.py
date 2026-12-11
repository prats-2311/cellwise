"""The only module that talks to Relate: load a workbook graph, ask what a cell feeds."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import uuid
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import relate

from cellwise.ingest import WorkbookDoc, load_any
from cellwise.recalc import EvalError, Unsupported, evaluate
from cellwise.refs import col_to_num, parse_formula, replace_literal, to_r1c1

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

# Every property Cellwise writes, per label, so a query can be checked before the first Decision or Edit exists.
SCHEMA = {
    "Cell": {"key", "sheet", "addr", "row", "col", "formula", "num", "text", "lits", "row_label", "col_label",
             "sig", "msig"},
    "Workbook": {"name", "source_sha256", "sheets", "built_at", "input_path", "input_sha256"},
    "Decision": {"id", "seq", "verdict", "note", "by", "at", "status", "reason", "changed_upstream_json",
                 "anchor_key", "anchor_sheet", "anchor_sig", "anchor_row_label", "anchor_col_label",
                 "anchor_upstream"},
    "Edit": {"id", "seq", "tseq", "cell", "by", "at", "override_reason", "before_formula", "before_value",
             "after_formula", "after_value", "totals_json"},
    "ChangeSet": {"id", "tseq", "at", "by", "sha_before", "sha_after", "cells_added", "cells_changed",
                  "cells_removed", "totals_json", "truncated"},
    "Change": {"changeset", "cell", "before_formula", "before_value", "after_formula", "after_value"},
    "Scenario": {"id", "seq", "name", "note", "by", "at", "cell", "edit_value", "edit_formula", "totals_json",
                 "workbook_sha"},
}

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


def _parse_iso(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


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

    def load(self, doc: WorkbookDoc, source: str | Path | None = None, built_at: str | None = None) -> None:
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
            try:
                # with "/" on every OS, so a store written on Windows is the same file as one written elsewhere
                src_rel = os.path.relpath(src, self.path.resolve()).replace(os.sep, "/")
            except ValueError:  # Windows: on another drive there is no relative path, so keep the full one
                src_rel = str(src)
            src_sha = _sha256(src)
        self.conn.execute(
            "CREATE (:Workbook {name: $name, source_sha256: $sha, sheets: $sheets, built_at: $at, "
            "input_path: $ipath, input_sha256: $isha})",
            {"name": doc.name, "sha": doc.source_sha256, "sheets": doc.sheets,
             "at": built_at or datetime.now(timezone.utc).isoformat(timespec="seconds"), "ipath": src_rel, "isha": src_sha},
        )
        self._reanchor()
        # saved scenarios outlive a reload: link each back to its cell by key
        self.conn.execute("MATCH (sc:Scenario) MATCH (c:Cell {key: sc.cell}) CREATE (sc)-[:TRIES]->(c)")

    def workbook(self) -> dict:
        rows = self._rows("MATCH (w:Workbook) RETURN w.name AS name, w.source_sha256 AS source_sha256, "
                          "w.sheets AS sheets, w.built_at AS built_at, w.input_path AS input_path, "
                          "w.input_sha256 AS input_sha256")
        return rows[0] if rows else {}

    def counts(self) -> dict:
        cells = self._rows("MATCH (c:Cell) RETURN count(c) AS n")[0]["n"]
        feeds = self._rows("MATCH (:Cell)-[r:FEEDS]->(:Cell) RETURN count(r) AS n")[0]["n"]
        return {"cells": cells, "feeds": feeds}

    def read_query(self, query: str, params: dict | None = None) -> list[dict]:
        """Run one caller-supplied query and always roll it back, so nothing it does can persist."""
        self.conn.autocommit = False
        try:
            return self._rows(query, params)
        finally:
            self.conn.rollback()
            self.conn.autocommit = True

    def distances(self, key: str) -> dict[str, dict[str, int]]:
        """Shortest step count from every cell upstream of `key`, and to every cell downstream."""
        up = self._rows("MATCH p = SHORTEST 1 (u:Cell)-[:FEEDS]->+(c:Cell {key: $k}) "
                        "RETURN u.key AS k, length(p) AS d", {"k": key})
        down = self._rows("MATCH p = SHORTEST 1 (c:Cell {key: $k})-[:FEEDS]->+(t:Cell) "
                          "RETURN t.key AS k, length(p) AS d", {"k": key})
        return {"upstream": {r["k"]: r["d"] for r in up}, "downstream": {r["k"]: r["d"] for r in down}}

    def upstream(self, key: str, limit: int = 200) -> list[dict]:
        """Every cell that feeds `key`, directly or indirectly, nearest first."""
        if not self.has_cell(key):
            raise KeyError(key)
        rows = self._rows(
            "MATCH p = SHORTEST 1 (u:Cell)-[:FEEDS]->+(c:Cell {key: $key}) "
            "RETURN u.key AS key, u.num AS value, u.formula AS formula, u.row_label AS row_label, "
            "u.col_label AS col_label, length(p) AS hops ORDER BY hops, key", {"key": key})
        return [{"key": r["key"], "label": _label(r["row_label"], r["col_label"], r["key"]), "value": r["value"],
                 "formula": r["formula"] or None, "hops": r["hops"]} for r in rows]

    def property_names(self) -> dict[str, set[str]]:
        """Each label's properties: everything Cellwise writes, plus anything else already in the graph."""
        names = {label: set(props) for label, props in SCHEMA.items()}
        for r in self._rows("MATCH (n) UNWIND labels(n) AS l UNWIND keys(n) AS k RETURN DISTINCT l, k"):
            names.setdefault(r["l"], set()).add(r["k"])
        return names

    # -- saved scenarios ----------------------------------------------------------------------
    def save_scenario(self, key: str, sim: "SimResult", *, value=None, formula: str | None = None, name: str,
                      note: str = "", by: str = "human") -> dict:
        """Keep a preview as a named scenario: the edit tried, every total before and after, and why."""
        seq = (self._rows("MATCH (sc:Scenario) RETURN max(sc.seq) AS m")[0]["m"] or 0) + 1
        row = {"id": f"sc-{uuid.uuid4().hex[:8]}", "seq": seq, "name": name, "note": note, "by": by,
               "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "cell": key,
               "edit_value": None if value is None else float(value), "edit_formula": formula,
               "totals_json": json.dumps([{"key": t.key, "label": t.label, "before": t.before, "after": t.after}
                                          for t in sim.totals]),
               "workbook_sha": self.workbook().get("input_sha256")}
        self.conn.execute(
            "MATCH (c:Cell {key: $cell}) CREATE (sc:Scenario {id: $id, seq: $seq, name: $name, note: $note, "
            "by: $by, at: $at, cell: $cell, edit_value: $edit_value, edit_formula: $edit_formula, "
            "totals_json: $totals_json, workbook_sha: $workbook_sha})-[:TRIES]->(c)", row)
        return self._unpack_scenario(row)

    @staticmethod
    def _unpack_scenario(row: dict) -> dict:
        return {"id": row["id"], "seq": row["seq"], "name": row["name"], "note": row["note"], "by": row["by"],
                "at": row["at"], "cell": row["cell"],
                "edit": {"value": row["edit_value"], "formula": row["edit_formula"]},
                "totals": json.loads(row["totals_json"] or "[]"), "workbook_sha": row["workbook_sha"]}

    def scenarios(self) -> list[dict]:
        rows = self._rows("MATCH (sc:Scenario) RETURN sc.id AS id, sc.seq AS seq, sc.name AS name, sc.note AS note, "
                          "sc.by AS by, sc.at AS at, sc.cell AS cell, sc.edit_value AS edit_value, "
                          "sc.edit_formula AS edit_formula, sc.totals_json AS totals_json, "
                          "sc.workbook_sha AS workbook_sha ORDER BY seq")
        return [self._unpack_scenario(r) for r in rows]

    def sheets_with_cells(self) -> list[str]:
        return sorted(r["s"] for r in self._rows("MATCH (c:Cell) RETURN DISTINCT c.sheet AS s"))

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

    def final_totals(self, sheet: str | None = None) -> list[str]:
        """Sorted keys of formula cells that feed nothing (optionally on one sheet)."""
        if sheet is not None:
            rows = self._rows(
                "MATCH (c:Cell {sheet: $sheet}) WHERE c.formula IS NOT NULL AND c.formula <> '' "
                "AND NOT (c)-[:FEEDS]->() RETURN c.key AS key ORDER BY c.key",
                {"sheet": sheet},
            )
        else:
            rows = self._rows(
                "MATCH (c:Cell) WHERE c.formula IS NOT NULL AND c.formula <> '' "
                "AND NOT (c)-[:FEEDS]->() RETURN c.key AS key ORDER BY c.key"
            )
        return [r["key"] for r in rows]

    # -- decisions --------------------------------------------------------------------------
    def _upstream_for(self, keys: list[str]) -> dict[str, list[dict]]:
        if not keys:
            return {}
        rows = self._rows(
            "MATCH p = SHORTEST 1 (u:Cell)-[:FEEDS]->+(c:Cell) "
            "WHERE c.key IN $keys "
            "RETURN c.key AS key, collect(DISTINCT {key: u.key, sig: u.sig}) AS up",
            {"keys": list(keys)},
        )
        return {r["key"]: r["up"] for r in rows}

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
        up = self._upstream_for([key]).get(key, [])
        anchor_upstream = json.dumps(sorted(x["sig"] for x in up))
        seq = (self._rows("MATCH (d:Decision) RETURN max(d.seq) AS m")[0]["m"] or 0) + 1
        did = f"d-{uuid.uuid4().hex[:8]}"
        at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        params = {
            "id": did, "seq": seq, "verdict": verdict, "note": note, "by": by, "at": at,
            "anchor_key": c["key"], "anchor_sheet": c["sheet"],
            "anchor_row_label": c["row_label"], "anchor_col_label": c["col_label"],
            "anchor_sig": c["sig"], "anchor_upstream": anchor_upstream,
            "status": "current", "reason": None, "changed_upstream_json": "[]",
        }
        self.conn.execute(
            "MATCH (c:Cell {key: $anchor_key}) "
            "CREATE (d:Decision {id: $id, seq: $seq, verdict: $verdict, note: $note, by: $by, at: $at, "
            "anchor_key: $anchor_key, anchor_sheet: $anchor_sheet, anchor_row_label: $anchor_row_label, "
            "anchor_col_label: $anchor_col_label, anchor_sig: $anchor_sig, anchor_upstream: $anchor_upstream, "
            "status: $status, reason: $reason, changed_upstream_json: $changed_upstream_json})-[:ABOUT]->(c)",
            params,
        )
        return {
            "id": did, "seq": seq, "cell": c["key"], "anchor_key": c["key"],
            "verdict": verdict, "note": note, "by": by, "at": at, "status": "current",
            "reason": None, "changed_upstream": [],
        }

    @staticmethod
    def _unpack_decision(row: dict) -> dict:
        row["changed_upstream"] = json.loads(row.pop("changed_upstream_json") or "[]")
        return row

    def decisions(self) -> list[dict]:
        rows = self._rows(
            "MATCH (d:Decision) OPTIONAL MATCH (d)-[:ABOUT]->(c:Cell) "
            "RETURN d.id AS id, d.seq AS seq, c.key AS cell, d.anchor_key AS anchor_key, "
            "d.verdict AS verdict, d.note AS note, d.by AS by, d.at AS at, d.status AS status, "
            "d.reason AS reason, d.changed_upstream_json AS changed_upstream_json "
            "ORDER BY d.seq"
        )
        return [self._unpack_decision(r) for r in rows]

    def decision_for(self, key: str) -> dict | None:
        rows = self._rows(
            "MATCH (d:Decision)-[:ABOUT]->(c:Cell {key: $key}) "
            "RETURN d.id AS id, d.seq AS seq, c.key AS cell, d.anchor_key AS anchor_key, "
            "d.verdict AS verdict, d.note AS note, d.by AS by, d.at AS at, d.status AS status, "
            "d.reason AS reason, d.changed_upstream_json AS changed_upstream_json "
            "ORDER BY d.seq DESC LIMIT 1",
            {"key": key},
        )
        return self._unpack_decision(rows[0]) if rows else None

    def decisions_for(self, keys: list[str]) -> dict[str, dict]:
        if not keys:
            return {}
        rows = self._rows(
            "MATCH (d:Decision)-[:ABOUT]->(c:Cell) WHERE c.key IN $keys "
            "RETURN c.key AS cell, d.id AS id, d.verdict AS verdict, d.note AS note, d.by AS by, "
            "d.status AS status, d.reason AS reason, d.changed_upstream_json AS changed_upstream_json "
            "ORDER BY d.seq DESC",
            {"keys": list(keys)},
        )
        out: dict[str, dict] = {}
        for r in rows:
            cell_key = r.pop("cell")
            if cell_key not in out:
                out[cell_key] = self._unpack_decision(r)
        return out

    def _attach_decision(
        self,
        did: str,
        status: str,
        cell_key: str | None,
        reason: str | None,
        changed_upstream: list[str],
    ) -> None:
        params = {
            "id": did,
            "key": cell_key,
            "status": status,
            "reason": reason,
            "changed_upstream_json": json.dumps(changed_upstream),
        }
        if cell_key is not None:
            self.conn.execute(
                "MATCH (d:Decision {id: $id}), (c:Cell {key: $key}) "
                "SET d.status = $status, d.reason = $reason, d.changed_upstream_json = $changed_upstream_json "
                "CREATE (d)-[:ABOUT]->(c)",
                params,
            )
        else:
            self.conn.execute(
                "MATCH (d:Decision {id: $id}) "
                "SET d.status = $status, d.reason = $reason, d.changed_upstream_json = $changed_upstream_json",
                params,
            )

    def _reanchor(self) -> None:
        self.conn.execute("MATCH (:Decision)-[r:ABOUT]->(:Cell) DELETE r")
        decisions = self._rows(
            "MATCH (d:Decision) RETURN d.id AS id, d.seq AS seq, d.anchor_key AS anchor_key, "
            "d.anchor_sheet AS anchor_sheet, d.anchor_row_label AS anchor_row_label, "
            "d.anchor_col_label AS anchor_col_label, d.anchor_sig AS anchor_sig, "
            "d.anchor_upstream AS anchor_upstream ORDER BY d.seq"
        )
        picked: list[tuple[dict, str, str | None, str | None]] = []
        check_keys: list[str] = []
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
                    picked.append((d, "current", best["key"], None))
                    if d.get("anchor_upstream") is not None:
                        check_keys.append(best["key"])
                    continue
            m = self._rows(
                "MATCH (c:Cell {key: $key, sig: $sig}) RETURN c.key AS key",
                {"key": d["anchor_key"], "sig": d["anchor_sig"]},
            )
            if m:
                picked.append((d, "current", m[0]["key"], None))
                if d.get("anchor_upstream") is not None:
                    check_keys.append(m[0]["key"])
                continue
            if has_labels:
                m = self._rows(
                    "MATCH (c:Cell {sheet: $sheet, row_label: $rl, col_label: $cl}) RETURN c.key AS key",
                    {"sheet": d["anchor_sheet"], "rl": d["anchor_row_label"], "cl": d["anchor_col_label"]},
                )
                if len(m) == 1:
                    picked.append((d, "needs_re_review", m[0]["key"], "formula_changed"))
                    continue
            else:
                m = self._rows("MATCH (c:Cell {key: $key}) RETURN c.key AS key", {"key": d["anchor_key"]})
                if m:
                    picked.append((d, "needs_re_review", m[0]["key"], "formula_changed"))
                    continue
            picked.append((d, "orphaned", None, "not_found"))

        up_map = self._upstream_for(sorted(set(check_keys)))
        for d, status, cell_key, reason in picked:
            changed_upstream: list[str] = []
            if status == "current" and cell_key is not None and d.get("anchor_upstream") is not None:
                expected = json.loads(d["anchor_upstream"])
                current_up = up_map.get(cell_key, [])
                if sorted(x["sig"] for x in current_up) != expected:
                    avail = Counter(expected)
                    for item in sorted(current_up, key=lambda x: x["key"]):
                        sig = item["sig"]
                        if avail[sig] > 0:
                            avail[sig] -= 1
                        else:
                            changed_upstream.append(item["key"])
                    status = "needs_re_review"
                    reason = "upstream_changed"
            self._attach_decision(d["id"], status, cell_key, reason, changed_upstream)

        self.conn.execute("MATCH (:Edit)-[r:ON]->(:Cell) DELETE r")
        self.conn.execute("MATCH (e:Edit), (c:Cell) WHERE e.cell = c.key CREATE (e)-[:ON]->(c)")
        self.conn.execute("MATCH (:Change)-[r:ON]->(:Cell) DELETE r")
        self.conn.execute("MATCH (ch:Change), (c:Cell) WHERE ch.cell = c.key CREATE (ch)-[:ON]->(c)")

    # -- freshness & outside changes --------------------------------------------------------
    def _next_tseq(self) -> int:
        e_max = self._rows("MATCH (e:Edit) RETURN max(coalesce(e.tseq, e.seq)) AS m")[0]["m"] or 0
        c_max = self._rows("MATCH (c:ChangeSet) RETURN max(c.tseq) AS m")[0]["m"] or 0
        return max(e_max, c_max) + 1

    def _snapshot_cells(self) -> list[dict]:
        return self._rows(
            "MATCH (c:Cell) OPTIONAL MATCH (c)-[r:FEEDS]->() "
            "RETURN c.key AS key, c.sheet AS sheet, c.formula AS formula, c.num AS num, c.text AS text, "
            "c.sig AS sig, c.row_label AS row_label, c.col_label AS col_label, count(r) = 0 AS is_sink"
        )

    def _record_changeset(self, sha_before: str, sha_after: str, old_cells: list[dict], new_cells: list[dict]) -> None:
        old_by_lbl: dict[tuple, list[dict]] = defaultdict(list)
        new_by_lbl: dict[tuple, list[dict]] = defaultdict(list)
        for o in old_cells:
            if o["row_label"] is not None and o["col_label"] is not None:
                old_by_lbl[(o["sheet"], o["row_label"], o["col_label"])].append(o)
        for n in new_cells:
            if n["row_label"] is not None and n["col_label"] is not None:
                new_by_lbl[(n["sheet"], n["row_label"], n["col_label"])].append(n)

        matched: list[tuple[dict, dict]] = []
        used_old: set[str] = set()
        used_new: set[str] = set()
        for triple, olds in old_by_lbl.items():
            news = new_by_lbl.get(triple)
            if news and len(olds) == 1 and len(news) == 1:
                o, n = olds[0], news[0]
                matched.append((o, n))
                used_old.add(o["key"])
                used_new.add(n["key"])

        new_by_key = {n["key"]: n for n in new_cells if n["key"] not in used_new}
        for o in old_cells:
            if o["key"] in used_old:
                continue
            n = new_by_key.get(o["key"])
            if n is not None:
                matched.append((o, n))
                used_old.add(o["key"])
                used_new.add(n["key"])

        cells_removed = sum(1 for o in old_cells if o["key"] not in used_old)
        cells_added = sum(1 for n in new_cells if n["key"] not in used_new)

        changed_rows = []
        totals_changed = []
        for o, n in matched:
            if o["formula"] or n["formula"]:
                is_changed = (bool(o["formula"]) != bool(n["formula"])) or (o["sig"] != n["sig"])
            else:
                is_changed = (o["num"] != n["num"]) or (o["text"] != n["text"])
            if is_changed:
                changed_rows.append({
                    "cell": n["key"],
                    "before_formula": o["formula"] or None,
                    "before_value": o["num"] if o["num"] is not None else o["text"],
                    "after_formula": n["formula"] or None,
                    "after_value": n["num"] if n["num"] is not None else n["text"],
                })
            if n["formula"] and n["is_sink"] and o["num"] != n["num"]:
                totals_changed.append({"key": n["key"], "before": o["num"], "after": n["num"]})

        changed_rows.sort(key=lambda r: r["cell"])
        totals_changed.sort(key=lambda r: r["key"])
        if not changed_rows and cells_added == 0 and cells_removed == 0 and not totals_changed:
            return

        cs_id = f"c-{uuid.uuid4().hex[:8]}"
        tseq = self._next_tseq()
        at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        truncated = len(changed_rows) > 500
        self.conn.execute(
            "CREATE (:ChangeSet {id: $id, tseq: $tseq, at: $at, by: $by, sha_before: $sha_before, "
            "sha_after: $sha_after, cells_changed: $cells_changed, cells_added: $cells_added, "
            "cells_removed: $cells_removed, totals_json: $totals_json, truncated: $truncated})",
            {
                "id": cs_id, "tseq": tseq, "at": at, "by": "outside Cellwise",
                "sha_before": sha_before, "sha_after": sha_after,
                "cells_changed": len(changed_rows), "cells_added": cells_added, "cells_removed": cells_removed,
                "totals_json": json.dumps(totals_changed), "truncated": truncated,
            },
        )
        kept_changes = [{**r, "changeset": cs_id} for r in changed_rows[:500]]
        for i in range(0, len(kept_changes), BATCH):
            self.conn.execute(
                "UNWIND $rows AS r "
                "MATCH (cs:ChangeSet {id: r.changeset}) "
                "CREATE (ch:Change {changeset: r.changeset, cell: r.cell, before_formula: r.before_formula, "
                "before_value: r.before_value, after_formula: r.after_formula, after_value: r.after_value})-[:PART_OF]->(cs) "
                "WITH ch, r OPTIONAL MATCH (c:Cell {key: r.cell}) "
                "FOREACH (_ IN CASE WHEN c IS NULL THEN [] ELSE [1] END | CREATE (ch)-[:ON]->(c))",
                {"rows": kept_changes[i:i + BATCH]},
            )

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
        sha_before = wb["input_sha256"]
        old_cells = self._snapshot_cells()
        self.load(doc, source=src)
        sha_after = self.workbook().get("input_sha256")
        new_cells = self._snapshot_cells()
        self._record_changeset(sha_before, sha_after, old_cells, new_cells)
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
        overrode_id = None
        if decision and decision["verdict"] == "intentional" and decision["status"] == "current":
            if not (override_reason or "").strip():
                raise Blocked(decision)
            overrode_id = decision["id"]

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
        tseq = self._next_tseq()
        at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        totals_json = json.dumps([{"key": t.key, "before": t.before, "after": t.after} for t in sim.totals])
        self.conn.execute(
            "CREATE (e:Edit {id: $id, seq: $seq, tseq: $tseq, cell: $cell, by: $by, at: $at, "
            "override_reason: $override_reason, before_formula: $before_formula, "
            "before_value: $before_value, after_formula: $after_formula, "
            "after_value: $after_value, totals_json: $totals_json}) "
            "WITH e OPTIONAL MATCH (c:Cell {key: $cell}) FOREACH (_ IN CASE WHEN c IS NULL THEN [] ELSE [1] END | "
            "CREATE (e)-[:ON]->(c)) "
            "WITH e OPTIONAL MATCH (d:Decision {id: $overrode_id}) FOREACH (_ IN CASE WHEN d IS NULL THEN [] ELSE [1] END | "
            "CREATE (e)-[:OVERRODE]->(d))",
            {
                "id": edit_id,
                "seq": seq,
                "tseq": tseq,
                "cell": key,
                "by": by,
                "at": at,
                "override_reason": override_reason or None,
                "overrode_id": overrode_id,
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
            "MATCH (e:Edit) OPTIONAL MATCH (e)-[:ON]->(c:Cell) OPTIONAL MATCH (e)-[:OVERRODE]->(d:Decision) "
            "RETURN e.id AS id, e.seq AS seq, coalesce(e.tseq, e.seq) AS tseq, e.cell AS cell, "
            "c.key AS linked_cell, e.by AS by, e.at AS at, e.override_reason AS override_reason, "
            "d.id AS overrode, e.before_formula AS before_formula, e.before_value AS before_value, "
            "e.after_formula AS after_formula, e.after_value AS after_value, e.totals_json AS totals_json "
            "ORDER BY coalesce(e.tseq, e.seq), e.seq"
        )
        out = []
        for r in rows:
            totals_raw = r.pop("totals_json") or "[]"
            r["totals"] = json.loads(totals_raw)
            out.append(r)
        return out

    def changes(self) -> list[dict]:
        sets = self._rows(
            "MATCH (cs:ChangeSet) RETURN cs.id AS id, cs.tseq AS tseq, cs.at AS at, cs.by AS by, "
            "cs.cells_changed AS cells_changed, cs.cells_added AS cells_added, cs.cells_removed AS cells_removed, "
            "cs.truncated AS truncated, cs.totals_json AS totals_json ORDER BY cs.tseq"
        )
        if not sets:
            return []
        ch_rows = self._rows(
            "MATCH (ch:Change)-[:PART_OF]->(cs:ChangeSet) "
            "RETURN cs.id AS cs_id, ch.cell AS cell, ch.before_formula AS before_formula, "
            "ch.before_value AS before_value, ch.after_formula AS after_formula, ch.after_value AS after_value "
            "ORDER BY ch.cell"
        )
        by_cs: dict[str, list[dict]] = defaultdict(list)
        for ch in ch_rows:
            cs_id = ch.pop("cs_id")
            by_cs[cs_id].append(ch)
        out = []
        for s in sets:
            totals_raw = s.pop("totals_json") or "[]"
            s["cells"] = by_cs.get(s["id"], [])
            s["totals"] = json.loads(totals_raw)
            out.append(s)
        return out

    # -- report -----------------------------------------------------------------------------
    def report(
        self,
        keys: list[str],
        since: str | None = None,
        *,
        risks_list: list[dict] | None = None,
    ) -> list[dict]:
        """Build read-only provenance, assumptions, decisions, problems, and timeline per total."""
        req_keys = sorted(set(keys))
        if not req_keys:
            return []
        since_dt = _parse_iso(since) if since is not None else None

        target_rows = self._rows(
            "MATCH (t:Cell) WHERE t.key IN $keys "
            "RETURN t.key AS key, t.formula AS formula, t.num AS num, t.text AS text, "
            "t.lits AS lits, t.row_label AS row_label, t.col_label AS col_label",
            {"keys": req_keys},
        )
        targets = {r["key"]: r for r in target_rows}
        for k in req_keys:
            if k not in targets:
                raise KeyError(k)

        up_rows = self._rows(
            "MATCH p = SHORTEST 1 (u:Cell)-[:FEEDS]->+(t:Cell) "
            "WHERE t.key IN $keys "
            "RETURN t.key AS key, "
            "collect(DISTINCT {key: u.key, formula: u.formula, num: u.num, text: u.text, "
            "lits: u.lits, row_label: u.row_label, col_label: u.col_label, hops: size(nodes(p)) - 1}) AS up",
            {"keys": req_keys},
        )
        up_by_target: dict[str, list[dict]] = {k: [] for k in req_keys}
        for r in up_rows:
            by_u: dict[str, dict] = {}
            for u in r["up"]:
                uk = u["key"]
                if uk not in by_u or u["hops"] < by_u[uk]["hops"]:
                    by_u[uk] = u
            up_by_target[r["key"]] = sorted(by_u.values(), key=lambda x: x["key"])

        scope_by_target = {k: {k, *(u["key"] for u in up_by_target[k])} for k in req_keys}
        all_scope_keys = sorted({ck for sc in scope_by_target.values() for ck in sc})

        decs_map = self.decisions_for(all_scope_keys)
        risks_list = risks_list or []  # api.report passes the classified risks; graph.py never imports checks

        edit_rows = self._rows(
            "MATCH (e:Edit)-[:ON]->(c:Cell) WHERE c.key IN $keys "
            "OPTIONAL MATCH (e)-[:OVERRODE]->(d:Decision) "
            "RETURN DISTINCT e.id AS id, coalesce(e.tseq, e.seq) AS tseq, e.at AS at, e.by AS by, "
            "e.cell AS cell, e.override_reason AS override_reason, d.id AS overrode, "
            "e.totals_json AS totals_json "
            "ORDER BY tseq",
            {"keys": all_scope_keys},
        )
        cs_rows = self._rows(
            "MATCH (cs:ChangeSet)<-[:PART_OF]-(ch:Change)-[:ON]->(c:Cell) WHERE c.key IN $keys "
            "RETURN cs.id AS id, cs.tseq AS tseq, cs.at AS at, cs.by AS by, "
            "cs.totals_json AS totals_json, collect(DISTINCT ch.cell) AS cells "
            "ORDER BY tseq",
            {"keys": all_scope_keys},
        )

        parsed_edits = [
            {
                **r,
                "totals_map": {x["key"]: x for x in json.loads(r["totals_json"] or "[]")},
                "at_dt": _parse_iso(r["at"]),
            }
            for r in edit_rows
        ]
        parsed_cs = [
            {
                **r,
                "totals_map": {x["key"]: x for x in json.loads(r["totals_json"] or "[]")},
                "at_dt": _parse_iso(r["at"]),
            }
            for r in cs_rows
        ]

        out = []
        for k in req_keys:
            t = targets[k]
            up = up_by_target[k]
            scope = scope_by_target[k]

            inputs = [
                {
                    "cell": u["key"],
                    "label": _label(u["row_label"], u["col_label"], u["key"]),
                    "value": u["num"],
                }
                for u in up
                if not u["formula"] and u["num"] is not None
            ]
            empty_inputs = [
                u["key"]
                for u in up
                if not u["formula"] and u["num"] is None and not u.get("text")
            ]

            typed_numbers = []
            for c in sorted([*up, t], key=lambda x: x["key"]):
                if not c["formula"]:
                    continue
                nums = [float(n) for n in (c["lits"] or []) if n not in (0, 1)]
                if nums:
                    typed_numbers.append({
                        "cell": c["key"],
                        "label": _label(c["row_label"], c["col_label"], c["key"]),
                        "numbers": nums,
                    })

            decisions = []
            for ck in sorted(scope):
                if ck in decs_map:
                    d = decs_map[ck]
                    decisions.append({
                        "id": d["id"],
                        "cell": ck,
                        "verdict": d["verdict"],
                        "note": d["note"],
                        "by": d["by"],
                        "status": d["status"],
                        "reason": d["reason"],
                        "changed_upstream": d["changed_upstream"],
                    })

            open_probs = []
            ack_probs = []
            for r in risks_list:
                in_scope = r["cell"] in scope or (
                    r["kind"] == "input_ignored" and r["evidence"].get("used_instead_in") in scope
                )
                if not in_scope:
                    continue
                item = {"kind": r["kind"], "cell": r["cell"], "detail": r["detail"]}
                if r["status"] == "acknowledged":
                    ack_probs.append(item)
                else:
                    open_probs.append(item)

            timeline = []
            for e in parsed_edits:
                if e["cell"] not in scope:
                    continue
                if since_dt is not None and e["at_dt"] < since_dt:
                    continue
                mv = e["totals_map"].get(k)
                delta = (
                    mv["after"] - mv["before"]
                    if mv is not None and mv.get("before") is not None and mv.get("after") is not None
                    else None
                )
                timeline.append({
                    "tseq": e["tseq"],
                    "at": e["at"],
                    "kind": "edit",
                    "by": e["by"],
                    "cells": [e["cell"]],
                    "override_reason": e["override_reason"],
                    "overrode": e["overrode"],
                    "delta": delta,
                })
            for cs in parsed_cs:
                touched = sorted(ck for ck in cs["cells"] if ck in scope)
                if not touched:
                    continue
                if since_dt is not None and cs["at_dt"] < since_dt:
                    continue
                mv = cs["totals_map"].get(k)
                delta = (
                    mv["after"] - mv["before"]
                    if mv is not None and mv.get("before") is not None and mv.get("after") is not None
                    else None
                )
                timeline.append({
                    "tseq": cs["tseq"],
                    "at": cs["at"],
                    "kind": "outside",
                    "by": cs["by"],
                    "cells": touched,
                    "override_reason": None,
                    "overrode": None,
                    "delta": delta,
                })
            timeline.sort(key=lambda item: (item["tseq"], 0 if item["kind"] == "edit" else 1))

            out.append({
                "key": k,
                "label": _label(t["row_label"], t["col_label"], k),
                "value": t["num"] if t["num"] is not None else t["text"],
                "built_from": {
                    "cells": len(up),
                    "max_hops": max((u["hops"] for u in up), default=0),
                },
                "inputs": inputs,
                "empty_inputs": empty_inputs,
                "typed_numbers": typed_numbers,
                "decisions": decisions,
                "problems": {"open": open_probs, "acknowledged": ack_probs},
                "timeline": timeline,
                "last_changed": timeline[-1] if timeline else None,
            })
        return out

    # -- drivers ----------------------------------------------------------------------------
    def drivers(self, key: str, step: float = 0.1, limit: int = 200) -> dict:
        """Preview every numeric input and typed-in number behind `key` moving ±step."""
        if step <= 0:
            raise ValueError("step must be positive")
        if limit < 0:
            raise ValueError("limit must be non-negative")

        t_rows = self._rows(
            "MATCH (t:Cell {key: $key}) "
            "RETURN t.key AS key, t.formula AS formula, t.num AS num, t.lits AS lits, "
            "t.row_label AS row_label, t.col_label AS col_label",
            {"key": key},
        )
        if not t_rows:
            raise KeyError(key)
        t = t_rows[0]

        up_rows = self._rows(
            "MATCH p = SHORTEST 1 (u:Cell)-[:FEEDS]->+(t:Cell) "
            "WHERE t.key IN $keys "
            "RETURN t.key AS key, "
            "collect(DISTINCT {key: u.key, formula: u.formula, num: u.num, lits: u.lits, "
            "row_label: u.row_label, col_label: u.col_label}) AS up",
            {"keys": [key]},
        )
        up = list({u["key"]: u for r in up_rows for u in r["up"]}.values())

        raw_assumptions = []
        for u in up:
            if not u["formula"] and u["num"] is not None:
                raw_assumptions.append({
                    "kind": "input",
                    "cell": u["key"],
                    "label": _label(u["row_label"], u["col_label"], u["key"]),
                    "index": None,
                    "number": float(u["num"]),
                    "_formula": None,
                })

        for c in {c["key"]: c for c in [*up, t]}.values():
            if not c["formula"]:
                continue
            c_label = _label(c["row_label"], c["col_label"], c["key"])
            for idx, num in enumerate(c["lits"] or ()):
                if num not in (0, 1):
                    raw_assumptions.append({
                        "kind": "typed",
                        "cell": c["key"],
                        "label": c_label,
                        "index": idx,
                        "number": float(num),
                        "_formula": c["formula"],
                    })

        raw_assumptions.sort(key=lambda a: (a["cell"], -1 if a["index"] is None else a["index"]))
        count = len(raw_assumptions)
        truncated = count > limit
        to_preview = raw_assumptions[:limit]

        def _delta(sim: SimResult) -> tuple[float | None, bool]:
            if key in sim.not_recomputed or t["num"] is None:
                return None, True
            for mv in sim.totals:
                if mv.key == key:
                    if mv.after is None or mv.before is None:
                        return None, True
                    return mv.after - mv.before, False
            if key in sim.values:
                return sim.values[key] - t["num"], False
            return None, True

        assumptions = []
        for a in to_preview:
            if a["kind"] == "input":
                sim_up = self.simulate(a["cell"], value=a["number"] * (1.0 + step))
                sim_dn = self.simulate(a["cell"], value=a["number"] * (1.0 - step))
            else:
                sim_up = self.simulate(a["cell"], formula=replace_literal(a["_formula"], a["index"], a["number"] * (1.0 + step)))
                sim_dn = self.simulate(a["cell"], formula=replace_literal(a["_formula"], a["index"], a["number"] * (1.0 - step)))
            up_d, nr_up = _delta(sim_up)
            dn_d, nr_dn = _delta(sim_dn)
            nr = nr_up or nr_dn
            assumptions.append({
                "kind": a["kind"],
                "cell": a["cell"],
                "label": a["label"],
                "index": a["index"],
                "number": a["number"],
                "up": None if nr else up_d,
                "down": None if nr else dn_d,
                "not_recomputed": nr,
            })

        assumptions.sort(
            key=lambda a: (
                1 if a["not_recomputed"] else 0,
                -round(abs(a["up"]), 6) if not a["not_recomputed"] and a["up"] is not None else 0.0,
                a["cell"],
                -1 if a["index"] is None else a["index"],
            )
        )

        return {
            "total": key,
            "label": _label(t["row_label"], t["col_label"], key),
            "value": t["num"],
            "step": step,
            "count": count,
            "truncated": truncated,
            "assumptions": assumptions,
        }
