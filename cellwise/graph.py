"""The only module that talks to Relate: load a workbook graph, ask what a cell feeds."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import relate

from cellwise.ingest import WorkbookDoc

BATCH = 2000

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
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def _rows(self, query: str, params: dict | None = None) -> list[dict]:
        return [dict(r) for r in self.conn.execute(query, params or {})]

    def load(self, doc: WorkbookDoc) -> None:
        """Replace the store's contents with this workbook."""
        self.conn.execute("MATCH (n) DETACH DELETE n")
        self.conn.execute("CREATE INDEX cell_key IF NOT EXISTS FOR (c:Cell) ON (c.key)")
        cells = [
            {
                "key": c.key, "sheet": c.sheet, "addr": c.addr, "formula": c.formula or "",
                "num": float(c.value) if isinstance(c.value, (int, float)) and not isinstance(c.value, bool) else None,
                "text": c.value if isinstance(c.value, str) else None,
                "lits": c.literals, "row_label": c.row_label, "col_label": c.col_label,
            }
            for c in doc.cells.values()
        ]
        for i in range(0, len(cells), BATCH):
            self.conn.execute(
                "UNWIND $rows AS r CREATE (:Cell {key: r.key, sheet: r.sheet, addr: r.addr, formula: r.formula, "
                "num: r.num, text: r.text, lits: r.lits, row_label: r.row_label, col_label: r.col_label})",
                {"rows": cells[i:i + BATCH]},
            )
        edges = [{"src": s, "dst": d} for s, d in doc.edges]
        for i in range(0, len(edges), BATCH):
            self.conn.execute(
                "UNWIND $rows AS r MATCH (a:Cell {key: r.src}), (b:Cell {key: r.dst}) CREATE (a)-[:FEEDS]->(b)",
                {"rows": edges[i:i + BATCH]},
            )
        self.conn.execute(
            "CREATE (:Workbook {name: $name, source_sha256: $sha, sheets: $sheets, built_at: $at})",
            {"name": doc.name, "sha": doc.source_sha256, "sheets": doc.sheets,
             "at": datetime.now(timezone.utc).isoformat(timespec="seconds")},
        )

    def workbook(self) -> dict:
        rows = self._rows("MATCH (w:Workbook) RETURN w.name AS name, w.source_sha256 AS source_sha256, "
                          "w.sheets AS sheets, w.built_at AS built_at")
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
